import re

from ..errors import AppError
from .common import transaction

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+()\-\s]{5,30}$")
_FIELDS = (
    ("first_name", 100),
    ("last_name", 100),
    ("email", 255),
    ("phone", 30),
)


def validate_guest_input(data: dict) -> dict:
    cleaned = {}
    for field, max_len in _FIELDS:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise AppError(400, "VALIDATION_ERROR", f"{field} is required")
        value = value.strip()
        if len(value) > max_len:
            raise AppError(
                400, "VALIDATION_ERROR", f"{field} must be at most {max_len} characters"
            )
        cleaned[field] = value
    if not _EMAIL_RE.match(cleaned["email"]):
        raise AppError(400, "VALIDATION_ERROR", "email must be a valid email address")
    if not _PHONE_RE.match(cleaned["phone"]):
        raise AppError(
            400,
            "VALIDATION_ERROR",
            "phone must contain 5 to 30 digits or phone symbols",
        )
    return cleaned


def insert_guest(cur, guest: dict) -> int:
    cur.execute(
        """
        INSERT INTO guests (first_name, last_name, email, phone, created_at)
        VALUES (%s, %s, %s, %s, UTC_TIMESTAMP())
        """,
        (
            guest["first_name"],
            guest["last_name"],
            guest["email"],
            guest["phone"],
        ),
    )
    return cur.lastrowid


def create_guest(data: dict) -> dict:
    guest = validate_guest_input(data)
    with transaction("Guest creation failed") as cur:
        guest_id = insert_guest(cur, guest)
        cur.execute(
            "SELECT id, first_name, last_name, email, phone, created_at FROM guests WHERE id = %s",
            (guest_id,),
        )
        return cur.fetchone()
