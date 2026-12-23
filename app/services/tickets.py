import math
import secrets

import pymysql

from .. import db
from ..errors import AppError
from . import sla
from .common import transaction, validate_pagination

TICKET_STATUSES = (
    "NEW",
    "IN_PROGRESS",
    "WAITING_ON_CUSTOMER",
    "ESCALATED",
    "RESOLVED",
    "CLOSED",
)
PRIORITIES = ("P1", "P2", "P3", "P4")

_TICKET_COLUMNS = """
t.id, t.ticket_ref, t.title, t.description, t.reporter, t.reservation_id, t.category,
t.priority, t.status, t.created_at, t.first_response_at, t.resolved_at, t.closed_at,
t.root_cause, t.resolution
"""


def _clean_text(
    data: dict, field: str, *, required: bool, max_len: int | None = None
) -> str | None:
    value = data.get(field)
    if value is None:
        if required:
            raise AppError(400, "VALIDATION_ERROR", f"{field} is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise AppError(400, "VALIDATION_ERROR", f"{field} must be a non-empty string")
    value = value.strip()
    if max_len is not None and len(value) > max_len:
        raise AppError(
            400, "VALIDATION_ERROR", f"{field} must be at most {max_len} characters"
        )
    return value


def _validate_priority(priority) -> str:
    if priority not in PRIORITIES:
        raise AppError(
            400, "VALIDATION_ERROR", f"priority must be one of {', '.join(PRIORITIES)}"
        )
    return priority


def _validate_status(status) -> str:
    if status not in TICKET_STATUSES:
        raise AppError(
            400,
            "VALIDATION_ERROR",
            f"status must be one of {', '.join(TICKET_STATUSES)}",
        )
    return status


def _attach_sla(ticket: dict, now=None) -> dict:
    ticket["sla"] = sla.compute_ticket_sla(ticket, now)
    return ticket


def create_ticket(data: dict) -> dict:
    title = _clean_text(data, "title", required=True, max_len=200)
    description = _clean_text(data, "description", required=True)
    reporter = _clean_text(data, "reporter", required=True, max_len=120)
    category = _clean_text(data, "category", required=True, max_len=60)
    priority = _validate_priority(data.get("priority"))
    reservation_id = data.get("reservation_id")
    if reservation_id is not None and (
        isinstance(reservation_id, bool)
        or not isinstance(reservation_id, int)
        or reservation_id <= 0
    ):
        raise AppError(
            400, "VALIDATION_ERROR", "reservation_id must be a positive integer"
        )
    with transaction("Ticket creation failed") as cur:
        if reservation_id is not None:
            cur.execute("SELECT id FROM reservations WHERE id = %s", (reservation_id,))
            if cur.fetchone() is None:
                raise AppError(
                    400,
                    "RESERVATION_NOT_FOUND",
                    f"Reservation {reservation_id} was not found",
                )
        ticket_id = None
        for attempt in range(5):
            ticket_ref = "TKT-" + secrets.token_hex(3).upper()
            try:
                cur.execute(
                    """
                    INSERT INTO tickets
                        (ticket_ref, title, description, reporter, reservation_id, category, priority,
                         status, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'NEW', UTC_TIMESTAMP())
                    """,
                    (
                        ticket_ref,
                        title,
                        description,
                        reporter,
                        reservation_id,
                        category,
                        priority,
                    ),
                )
                ticket_id = cur.lastrowid
                break
            except pymysql.err.IntegrityError as exc:
                if exc.args and exc.args[0] == 1062 and attempt < 4:
                    continue
                raise
        if ticket_id is None:
            raise RuntimeError("Could not generate a unique ticket reference")
        cur.execute(
            """
            INSERT INTO ticket_events (ticket_id, author, event_type, note, created_at)
            VALUES (%s, %s, 'created', %s, UTC_TIMESTAMP())
            """,
            (ticket_id, reporter, "Ticket created"),
        )
    return get_ticket(ticket_id)


def get_ticket(ticket_id: int) -> dict:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_TICKET_COLUMNS} FROM tickets t WHERE t.id = %s", (ticket_id,)
            )
            ticket = cur.fetchone()
            if ticket is None:
                raise AppError(
                    404, "TICKET_NOT_FOUND", f"Ticket {ticket_id} was not found"
                )
            cur.execute(
                """
                SELECT id, ticket_id, author, event_type, note, created_at
                FROM ticket_events WHERE ticket_id = %s ORDER BY created_at, id
                """,
                (ticket_id,),
            )
            events = cur.fetchall()
            linked_reservation = None
            if ticket["reservation_id"] is not None:
                cur.execute(
                    """
                    SELECT res.id, res.booking_ref, res.status, res.check_in, res.check_out,
                           g.first_name, g.last_name
                    FROM reservations res JOIN guests g ON g.id = res.guest_id
                    WHERE res.id = %s
                    """,
                    (ticket["reservation_id"],),
                )
                linked_reservation = cur.fetchone()
    finally:
        conn.close()
    ticket["events"] = events
    ticket["linked_reservation"] = linked_reservation
    return _attach_sla(ticket)


def list_tickets(
    *,
    status: str | None = None,
    priority: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    if status:
        _validate_status(status)
    if priority:
        _validate_priority(priority)
    validate_pagination(page, page_size)
    where = []
    params = []
    if status:
        where.append("t.status = %s")
        params.append(status)
    if priority:
        where.append("t.priority = %s")
        params.append(priority)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS total FROM tickets t{where_sql}", params)
            total = cur.fetchone()["total"]
            cur.execute(
                f"""
                SELECT {_TICKET_COLUMNS}
                FROM tickets t{where_sql}
                ORDER BY
                    CASE t.priority WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 WHEN 'P3' THEN 3 ELSE 4 END,
                    t.created_at DESC, t.id DESC
                LIMIT %s OFFSET %s
                """,
                [*params, page_size, (page - 1) * page_size],
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return {
        "items": [_attach_sla(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": math.ceil(total / page_size),
    }


def list_all_open_tickets() -> list[dict]:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_TICKET_COLUMNS}
                FROM tickets t
                WHERE t.status NOT IN ('RESOLVED', 'CLOSED')
                ORDER BY t.created_at, t.id
                """
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    now = sla.now_utc_naive()
    return [_attach_sla(row, now) for row in rows]


def update_ticket(ticket_id: int, fields: dict) -> dict:
    allowed = {
        "title",
        "description",
        "category",
        "priority",
        "status",
        "root_cause",
        "resolution",
    }
    unknown = set(fields) - allowed - {"author"}
    if unknown:
        raise AppError(
            400,
            "VALIDATION_ERROR",
            f"Unsupported field(s): {', '.join(sorted(unknown))}",
        )
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        raise AppError(400, "VALIDATION_ERROR", "No updatable fields were provided")

    cleaned = {}
    for field, value in updates.items():
        if field == "title":
            cleaned[field] = _clean_text(updates, field, required=True, max_len=200)
        elif field == "description":
            cleaned[field] = _clean_text(updates, field, required=True)
        elif field in ("root_cause", "resolution"):
            cleaned[field] = _clean_text(updates, field, required=False)
        elif field == "category":
            cleaned[field] = _clean_text(updates, field, required=True, max_len=60)
        elif field == "priority":
            cleaned[field] = _validate_priority(value)
        elif field == "status":
            cleaned[field] = _validate_status(value)
    author = fields.get("author")
    author = author.strip() if isinstance(author, str) and author.strip() else "Staff"

    changes = []
    with transaction("Ticket update failed") as cur:
        cur.execute(
            f"SELECT {_TICKET_COLUMNS} FROM tickets t WHERE t.id = %s FOR UPDATE",
            (ticket_id,),
        )
        current = cur.fetchone()
        if current is None:
            raise AppError(404, "TICKET_NOT_FOUND", f"Ticket {ticket_id} was not found")

        set_parts = []
        params = []
        for field, value in cleaned.items():
            if current[field] == value:
                continue
            set_parts.append(f"{field} = %s")
            params.append(value)
            if field == "status":
                changes.append(
                    (
                        f"Status changed from {current['status']} to {value}",
                        "status_changed",
                    )
                )
            elif field == "priority":
                changes.append(
                    (
                        f"Priority changed from {current['priority']} to {value}",
                        "priority_changed",
                    )
                )
            else:
                changes.append(
                    (f"{field.replace('_', ' ').capitalize()} updated", "updated")
                )

        new_status = cleaned.get("status")
        if current["first_response_at"] is None:
            set_parts.append("first_response_at = UTC_TIMESTAMP()")
        if new_status == "RESOLVED" and current["resolved_at"] is None:
            set_parts.append("resolved_at = UTC_TIMESTAMP()")
        if new_status == "CLOSED":
            if current["closed_at"] is None:
                set_parts.append("closed_at = UTC_TIMESTAMP()")
            if current["resolved_at"] is None:
                set_parts.append("resolved_at = UTC_TIMESTAMP()")

        if set_parts:
            cur.execute(
                f"UPDATE tickets SET {', '.join(set_parts)} WHERE id = %s",
                [*params, ticket_id],
            )
        if changes:
            cur.executemany(
                """
                INSERT INTO ticket_events (ticket_id, author, event_type, note, created_at)
                VALUES (%s, %s, %s, %s, UTC_TIMESTAMP())
                """,
                [(ticket_id, author, event_type, note) for note, event_type in changes],
            )
    return get_ticket(ticket_id)


def add_ticket_event(ticket_id: int, data: dict) -> dict:
    author = _clean_text(data, "author", required=True, max_len=120)
    note = _clean_text(data, "note", required=True)
    event_type = _clean_text(data, "event_type", required=False, max_len=40) or "note"

    with transaction("Ticket event creation failed") as cur:
        cur.execute(
            "SELECT id, first_response_at FROM tickets WHERE id = %s FOR UPDATE",
            (ticket_id,),
        )
        ticket = cur.fetchone()
        if ticket is None:
            raise AppError(404, "TICKET_NOT_FOUND", f"Ticket {ticket_id} was not found")
        if ticket["first_response_at"] is None:
            cur.execute(
                "UPDATE tickets SET first_response_at = UTC_TIMESTAMP() WHERE id = %s",
                (ticket_id,),
            )
        cur.execute(
            """
            INSERT INTO ticket_events (ticket_id, author, event_type, note, created_at)
            VALUES (%s, %s, %s, %s, UTC_TIMESTAMP())
            """,
            (ticket_id, author, event_type, note),
        )
    return get_ticket(ticket_id)
