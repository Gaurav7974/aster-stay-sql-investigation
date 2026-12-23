from datetime import date

from .. import db
from ..errors import AppError
from . import pricing


def validate_stay_dates(check_in, check_out) -> int:
    if not isinstance(check_in, date) or not isinstance(check_out, date):
        raise AppError(
            400,
            "INVALID_DATE",
            "check_in and check_out must be dates in YYYY-MM-DD format",
        )
    nights = pricing.nights_between(check_in, check_out)
    if nights <= 0:
        raise AppError(400, "INVALID_DATES", "check_out must be after check_in")
    return nights


def available_rooms(check_in: date, check_out: date) -> dict:
    nights = validate_stay_dates(check_in, check_out)
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.id, r.room_number, r.room_type, r.nightly_rate
                FROM rooms r
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM reservations res
                    WHERE res.room_id = r.id
                      AND res.status IN ('PENDING', 'CONFIRMED', 'CHECKED_IN')
                      AND res.check_in < %s
                      AND res.check_out > %s
                )
                ORDER BY r.room_number
                """,
                (check_out, check_in),
            )
            rooms = cur.fetchall()
    finally:
        conn.close()
    for room in rooms:
        room["total_amount"] = pricing.calculate_total(nights, room["nightly_rate"])
    return {
        "check_in": check_in,
        "check_out": check_out,
        "nights": nights,
        "rooms": rooms,
    }
