from contextlib import contextmanager

from .. import db
from ..errors import AppError
from ..logging_setup import log_event

PAYMENT_COLUMNS = (
    "id, reservation_id, amount, status, idempotency_key, gateway_txn_id,"
    " created_at, paid_at"
)


def log_rollback(label: str, **fields) -> None:
    log_event(
        "transaction_rollback",
        level="WARNING",
        message=fields.pop("message", label),
        **fields,
    )


@contextmanager
def transaction(label: str, **log_fields):
    """Yield a cursor; commit on success, roll back on error."""
    conn = db.connect()
    try:
        conn.begin()
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except AppError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        log_rollback(label, message=f"{label} ({type(exc).__name__})", **log_fields)
        raise
    finally:
        conn.close()


def lock_reservation(cur, reservation_id: int, columns: str = "id, status") -> dict:
    cur.execute(
        f"SELECT {columns} FROM reservations WHERE id = %s FOR UPDATE",
        (reservation_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise AppError(
            404,
            "RESERVATION_NOT_FOUND",
            f"Reservation {reservation_id} was not found",
        )
    return row


def lock_payment(cur, payment_id: int, columns: str = "id, status") -> dict:
    cur.execute(
        f"SELECT {columns} FROM payments WHERE id = %s FOR UPDATE", (payment_id,)
    )
    row = cur.fetchone()
    if row is None:
        raise AppError(404, "PAYMENT_NOT_FOUND", f"Payment {payment_id} was not found")
    return row


def validate_pagination(page, page_size) -> None:
    if not isinstance(page, int) or page < 1:
        raise AppError(
            400,
            "VALIDATION_ERROR",
            "page must be an integer greater than or equal to 1",
        )
    if not isinstance(page_size, int) or page_size < 1 or page_size > 100:
        raise AppError(
            400, "VALIDATION_ERROR", "page_size must be an integer between 1 and 100"
        )
