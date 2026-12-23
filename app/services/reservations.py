import math
import secrets
from datetime import date

import pymysql

from .. import db
from ..errors import AppError
from ..logging_setup import log_event
from . import pricing
from .common import (
    PAYMENT_COLUMNS,
    lock_reservation,
    transaction,
    validate_pagination,
)
from .guests import insert_guest, validate_guest_input
from .rooms import validate_stay_dates

_LIST_SELECT = """
SELECT res.id, res.booking_ref, res.guest_id, res.room_id, res.check_in, res.check_out,
       res.nightly_rate, res.total_amount, res.status, res.created_at, res.updated_at, res.cancelled_at,
       g.first_name AS guest_first_name, g.last_name AS guest_last_name,
       g.email AS guest_email, g.phone AS guest_phone,
       r.room_number AS room_number, r.room_type AS room_type
FROM reservations res
JOIN guests g ON g.id = res.guest_id
JOIN rooms r ON r.id = res.room_id
"""

_TRANSITIONS = {
    "CHECKED_IN": {"CONFIRMED"},
    "CHECKED_OUT": {"CHECKED_IN"},
}


def _from_list_row(row: dict) -> dict:
    return {
        "id": row["id"],
        "booking_ref": row["booking_ref"],
        "guest_id": row["guest_id"],
        "room_id": row["room_id"],
        "check_in": row["check_in"],
        "check_out": row["check_out"],
        "nightly_rate": row["nightly_rate"],
        "total_amount": row["total_amount"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "cancelled_at": row["cancelled_at"],
        "guest": {
            "id": row["guest_id"],
            "first_name": row["guest_first_name"],
            "last_name": row["guest_last_name"],
            "email": row["guest_email"],
            "phone": row["guest_phone"],
        },
        "room": {
            "id": row["room_id"],
            "room_number": row["room_number"],
            "room_type": row["room_type"],
        },
    }


def get_reservation(reservation_id: int) -> dict:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT res.id AS id, res.booking_ref, res.guest_id, res.room_id,
                       res.check_in, res.check_out, res.nightly_rate, res.total_amount,
                       res.status, res.created_at, res.updated_at, res.cancelled_at,
                       g.id AS g_id, g.first_name, g.last_name, g.email, g.phone,
                       g.created_at AS g_created_at,
                       r.room_number, r.room_type, r.nightly_rate AS r_nightly_rate
                FROM reservations res
                JOIN guests g ON g.id = res.guest_id
                JOIN rooms r ON r.id = res.room_id
                WHERE res.id = %s
                """,
                (reservation_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(
                    404,
                    "RESERVATION_NOT_FOUND",
                    f"Reservation {reservation_id} was not found",
                )
            cur.execute(
                f"SELECT {PAYMENT_COLUMNS} FROM payments WHERE reservation_id = %s ORDER BY id",
                (reservation_id,),
            )
            payments = cur.fetchall()
            cur.execute(
                """
                SELECT id, reservation_id, payment_id, amount, status, reason,
                       gateway_refund_id, created_at, processed_at
                FROM refunds WHERE reservation_id = %s ORDER BY id
                """,
                (reservation_id,),
            )
            refunds = cur.fetchall()
            cur.execute(
                """
                SELECT id, ticket_ref, title, priority, status, created_at, first_response_at,
                       resolved_at, closed_at
                FROM tickets WHERE reservation_id = %s ORDER BY id DESC
                """,
                (reservation_id,),
            )
            tickets = cur.fetchall()
        return {
            "id": row["id"],
            "booking_ref": row["booking_ref"],
            "guest_id": row["guest_id"],
            "room_id": row["room_id"],
            "check_in": row["check_in"],
            "check_out": row["check_out"],
            "nightly_rate": row["nightly_rate"],
            "total_amount": row["total_amount"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "cancelled_at": row["cancelled_at"],
            "guest": {
                "id": row["g_id"],
                "first_name": row["first_name"],
                "last_name": row["last_name"],
                "email": row["email"],
                "phone": row["phone"],
                "created_at": row["g_created_at"],
            },
            "room": {
                "id": row["room_id"],
                "room_number": row["room_number"],
                "room_type": row["room_type"],
                "nightly_rate": row["r_nightly_rate"],
            },
            "payments": payments,
            "refunds": refunds,
            "tickets": tickets,
        }
    finally:
        conn.close()


def create_reservation(
    guest_id: int | None,
    room_id: int,
    check_in: date,
    check_out: date,
    *,
    new_guest: dict | None = None,
) -> dict:
    nights = validate_stay_dates(check_in, check_out)
    if isinstance(room_id, bool) or not isinstance(room_id, int):
        raise AppError(400, "VALIDATION_ERROR", "guest_id and room_id must be integers")
    if new_guest is None and (
        isinstance(guest_id, bool) or not isinstance(guest_id, int)
    ):
        raise AppError(400, "VALIDATION_ERROR", "guest_id and room_id must be integers")
    guest = validate_guest_input(new_guest) if new_guest is not None else None

    with transaction("Reservation creation failed") as cur:
        # Lock the room row so concurrent bookings for the same room are serialised.
        cur.execute(
            "SELECT id, room_number, room_type, nightly_rate FROM rooms WHERE id = %s FOR UPDATE",
            (room_id,),
        )
        room = cur.fetchone()
        if room is None:
            raise AppError(404, "ROOM_NOT_FOUND", f"Room {room_id} was not found")
        if guest is None:
            cur.execute("SELECT id FROM guests WHERE id = %s", (guest_id,))
            if cur.fetchone() is None:
                raise AppError(
                    404, "GUEST_NOT_FOUND", f"Guest {guest_id} was not found"
                )
        cur.execute(
            """
            SELECT id FROM reservations
            WHERE room_id = %s
              AND status IN ('PENDING', 'CONFIRMED', 'CHECKED_IN')
              AND check_in < %s AND check_out > %s
            LIMIT 1
            """,
            (room_id, check_out, check_in),
        )
        if cur.fetchone() is not None:
            raise AppError(
                409,
                "ROOM_UNAVAILABLE",
                "Room is already booked for the selected dates",
            )
        if guest is not None:
            guest_id = insert_guest(cur, guest)

        total_amount = pricing.calculate_total(nights, room["nightly_rate"])
        for attempt in range(5):
            booking_ref = "AST-" + secrets.token_hex(4).upper()
            try:
                cur.execute(
                    """
                    INSERT INTO reservations
                        (booking_ref, guest_id, room_id, check_in, check_out, nightly_rate,
                         total_amount, status, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDING', UTC_TIMESTAMP(), UTC_TIMESTAMP())
                    """,
                    (
                        booking_ref,
                        guest_id,
                        room_id,
                        check_in,
                        check_out,
                        room["nightly_rate"],
                        total_amount,
                    ),
                )
                reservation_id = cur.lastrowid
                break
            except pymysql.err.IntegrityError as exc:
                if exc.args and exc.args[0] == 1062 and attempt < 4:
                    continue
                raise

    log_event("reservation_created", reservation_id=reservation_id)
    return get_reservation(reservation_id)


def search_reservations(
    *,
    ref: str | None = None,
    phone: str | None = None,
    last_name: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    validate_pagination(page, page_size)
    if from_date is not None and to_date is not None and from_date > to_date:
        raise AppError(400, "INVALID_DATES", "to must be on or after from")

    where = []
    params: list[object] = []
    if ref and ref.strip():
        where.append("res.booking_ref LIKE %s")
        params.append(f"%{ref.strip()}%")
    if phone and phone.strip():
        where.append("g.phone LIKE %s")
        params.append(f"%{phone.strip()}%")
    if last_name and last_name.strip():
        where.append("g.last_name LIKE %s")
        params.append(f"%{last_name.strip()}%")
    if from_date is not None:
        where.append("res.check_in >= %s")
        params.append(from_date)
    if to_date is not None:
        where.append("res.check_in <= %s")
        params.append(to_date)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*) AS total
                FROM reservations res
                JOIN guests g ON g.id = res.guest_id
                {where_sql}
                """,
                params,
            )
            total = cur.fetchone()["total"]
            offset = (page - 1) * page_size
            cur.execute(
                _LIST_SELECT
                + where_sql
                + " ORDER BY res.created_at DESC, res.id DESC LIMIT %s OFFSET %s",
                [*params, page_size, offset],
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    return {
        "items": [_from_list_row(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": math.ceil(total / page_size),
    }


def transition_reservation(reservation_id: int, target_status: str) -> dict:
    allowed_from = _TRANSITIONS.get(target_status)
    if allowed_from is None:
        raise AppError(
            400, "VALIDATION_ERROR", f"Unsupported target status {target_status}"
        )

    with transaction(
        "Reservation status update failed", reservation_id=reservation_id
    ) as cur:
        reservation = lock_reservation(cur, reservation_id)
        if reservation["status"] not in allowed_from:
            raise AppError(
                409,
                "INVALID_STATUS_TRANSITION",
                f"Cannot change reservation from {reservation['status']} to {target_status}",
            )
        cur.execute(
            "UPDATE reservations SET status = %s, updated_at = UTC_TIMESTAMP() WHERE id = %s",
            (target_status, reservation_id),
        )

    log_event(
        "reservation_updated",
        reservation_id=reservation_id,
        message=f"status={target_status}",
    )
    return get_reservation(reservation_id)


def list_arrivals(day: date, limit: int = 100) -> list[dict]:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                _LIST_SELECT
                + "WHERE res.check_in = %s AND res.status IN ('CONFIRMED', 'CHECKED_IN')"
                + " ORDER BY res.booking_ref LIMIT %s",
                (day, limit),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [_from_list_row(row) for row in rows]


def list_departures(day: date, limit: int = 100) -> list[dict]:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                _LIST_SELECT
                + "WHERE res.check_out = %s AND res.status = 'CHECKED_IN'"
                + " ORDER BY res.booking_ref LIMIT %s",
                (day, limit),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [_from_list_row(row) for row in rows]


def list_recent_pending(limit: int = 8) -> tuple[list[dict], int]:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS total FROM reservations WHERE status = 'PENDING'"
            )
            total = cur.fetchone()["total"]
            cur.execute(
                _LIST_SELECT
                + " WHERE res.status = 'PENDING' ORDER BY res.created_at DESC, res.id DESC LIMIT %s",
                (limit,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [_from_list_row(row) for row in rows], total
