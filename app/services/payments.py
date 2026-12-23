import re

import pymysql

from .. import db, gateway_mock
from ..errors import AppError
from ..logging_setup import log_event
from .common import PAYMENT_COLUMNS, lock_payment, lock_reservation, transaction
from .reservations import get_reservation

_IDEMPOTENCY_KEY_RE = re.compile(r"^[\x21-\x7e]{1,128}$")


def validate_idempotency_key(key) -> str:
    if not isinstance(key, str) or not key.strip():
        raise AppError(
            400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header is required"
        )
    key = key.strip()
    if not _IDEMPOTENCY_KEY_RE.match(key):
        raise AppError(
            400,
            "INVALID_IDEMPOTENCY_KEY",
            "Idempotency-Key must be 1 to 128 printable characters without spaces",
        )
    return key


def get_payment(payment_id: int) -> dict:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {PAYMENT_COLUMNS} FROM payments WHERE id = %s", (payment_id,)
            )
            payment = cur.fetchone()
    finally:
        conn.close()
    if payment is None:
        raise AppError(404, "PAYMENT_NOT_FOUND", f"Payment {payment_id} was not found")
    return payment


def _outcome(payment_id: int, reservation_id: int) -> dict:
    return {
        "payment": get_payment(payment_id),
        "reservation": get_reservation(reservation_id),
    }


def _replay_existing(payment: dict, reservation_id: int) -> dict:
    status = payment["status"]
    if status == "SUCCESS":
        return {"payment": payment, "reservation": get_reservation(reservation_id)}
    if status == "FAILED":
        raise AppError(409, "PAYMENT_DECLINED", "This payment attempt was declined")
    if status == "UNKNOWN":
        raise AppError(
            504,
            "GATEWAY_TIMEOUT",
            "Payment outcome is unknown. Verify the payment before retrying.",
        )
    if status == "PENDING":
        raise AppError(
            409,
            "PAYMENT_IN_PROGRESS",
            "A payment for this reservation is already in progress",
        )
    raise AppError(409, "PAYMENT_NOT_SUCCESSFUL", f"Payment is in status {status}")


def _insert_pending(cur, reservation: dict, key: str) -> int:
    cur.execute(
        """
        SELECT id, status FROM payments
        WHERE reservation_id = %s AND status IN ('PENDING', 'UNKNOWN', 'SUCCESS')
        ORDER BY id LIMIT 1
        """,
        (reservation["id"],),
    )
    blocking = cur.fetchone()
    if blocking is not None:
        if blocking["status"] == "SUCCESS":
            raise AppError(
                409,
                "ALREADY_PAID",
                "Reservation already has a successful payment",
            )
        if blocking["status"] == "UNKNOWN":
            raise AppError(
                409,
                "PAYMENT_UNKNOWN",
                "A previous payment has an unknown outcome. Verify it before retrying.",
            )
        raise AppError(
            409,
            "PAYMENT_IN_PROGRESS",
            "A payment for this reservation is already in progress",
        )
    if reservation["status"] != "PENDING":
        raise AppError(
            409,
            "RESERVATION_NOT_PAYABLE",
            f"Reservation with status {reservation['status']} cannot be paid",
        )
    cur.execute(
        """
        INSERT INTO payments
            (reservation_id, amount, status, idempotency_key, created_at)
        VALUES (%s, %s, 'PENDING', %s, UTC_TIMESTAMP())
        """,
        (reservation["id"], reservation["total_amount"], key),
    )
    return cur.lastrowid


def pay_reservation(reservation_id: int, idempotency_key: str | None) -> dict:
    key = validate_idempotency_key(idempotency_key)
    replay = None
    payment_id = None
    with transaction("Payment initiation failed", reservation_id=reservation_id) as cur:
        reservation = lock_reservation(cur, reservation_id, "id, status, total_amount")
        cur.execute(
            f"SELECT {PAYMENT_COLUMNS} FROM payments WHERE idempotency_key = %s ORDER BY id LIMIT 1",
            (key,),
        )
        existing_key = cur.fetchone()
        if existing_key is not None:
            if existing_key["reservation_id"] != reservation_id:
                raise AppError(
                    409,
                    "IDEMPOTENCY_KEY_REUSED",
                    "Idempotency-Key was already used for another reservation",
                )
            replay = existing_key
        else:
            payment_id = _insert_pending(cur, reservation, key)

    if replay is not None:
        return _replay_existing(replay, reservation_id)
    assert payment_id is not None

    log_event("payment_initiated", reservation_id=reservation_id, payment_id=payment_id)

    # Gateway call happens outside any database transaction.
    try:
        result = gateway_mock.charge(key, reservation["total_amount"])
    except gateway_mock.GatewayTimeout as exc:
        log_event(
            "gateway_response",
            level="WARNING",
            reservation_id=reservation_id,
            payment_id=payment_id,
            error_code="GATEWAY_TIMEOUT",
            message=f"Charge response timed out after gateway recorded {exc.gateway_ref}",
        )
        with transaction(
            "Marking timed-out payment UNKNOWN failed",
            reservation_id=reservation_id,
            payment_id=payment_id,
        ) as cur:
            cur.execute(
                """
                UPDATE payments SET status = 'UNKNOWN', gateway_txn_id = %s
                WHERE id = %s AND status = 'PENDING'
                """,
                (exc.gateway_ref, payment_id),
            )
        log_event(
            "payment_updated",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message="status=UNKNOWN",
        )
        raise AppError(
            504,
            "GATEWAY_TIMEOUT",
            "Payment outcome is unknown. Verify the payment before retrying.",
        )

    gateway_ref = result["gateway_ref"]
    gateway_status = result["status"]
    log_event(
        "gateway_response",
        reservation_id=reservation_id,
        payment_id=payment_id,
        message=f"charge {gateway_status} ({gateway_ref})",
    )

    changed = False
    confirmed = False
    try:
        with transaction(
            "Payment update failed after gateway response",
            reservation_id=reservation_id,
            payment_id=payment_id,
        ) as cur:
            # Same lock order as cancellation and verification: reservation, then payment.
            reservation = lock_reservation(cur, reservation_id)
            payment = lock_payment(cur, payment_id, "id, status, gateway_txn_id")

            expected_final = "SUCCESS" if gateway_status == "SUCCESS" else "FAILED"
            if payment["status"] == expected_final:
                pass  # verification may already have finalized this outcome
            elif payment["status"] != "PENDING":
                raise AppError(
                    409,
                    "PAYMENT_STATE_CHANGED",
                    "Payment state changed while the gateway call was in progress. Verify the payment.",
                )
            elif expected_final == "SUCCESS":
                if reservation["status"] != "PENDING":
                    raise AppError(
                        409,
                        "RESERVATION_NOT_PAYABLE",
                        f"Reservation is {reservation['status']} and cannot be confirmed",
                    )
                cur.execute(
                    """
                    UPDATE payments
                    SET status = 'SUCCESS', gateway_txn_id = %s, paid_at = UTC_TIMESTAMP()
                    WHERE id = %s AND status = 'PENDING'
                    """,
                    (gateway_ref, payment_id),
                )
                cur.execute(
                    """
                    UPDATE reservations
                    SET status = 'CONFIRMED', updated_at = UTC_TIMESTAMP()
                    WHERE id = %s AND status = 'PENDING'
                    """,
                    (reservation_id,),
                )
                changed = True
                confirmed = True
            else:
                cur.execute(
                    """
                    UPDATE payments
                    SET status = 'FAILED', gateway_txn_id = %s
                    WHERE id = %s AND status = 'PENDING'
                    """,
                    (gateway_ref, payment_id),
                )
                changed = True
    except pymysql.MySQLError:
        raise AppError(
            500,
            "PAYMENT_UPDATE_FAILED",
            "The payment was processed but could not be recorded. Verify the payment before retrying.",
        )

    if changed:
        log_event(
            "payment_updated",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message=f"status={expected_final}",
        )
    if confirmed:
        log_event(
            "reservation_updated",
            reservation_id=reservation_id,
            message="status=CONFIRMED",
        )

    if gateway_status != "SUCCESS":
        raise AppError(409, "PAYMENT_DECLINED", "Payment was declined by the gateway")
    return _outcome(payment_id, reservation_id)


def verify_payment(payment_id: int, expected_reservation_id: int | None = None) -> dict:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, reservation_id, status, idempotency_key FROM payments WHERE id = %s",
                (payment_id,),
            )
            payment = cur.fetchone()
    finally:
        conn.close()
    if payment is None:
        raise AppError(404, "PAYMENT_NOT_FOUND", f"Payment {payment_id} was not found")
    reservation_id = payment["reservation_id"]
    if (
        expected_reservation_id is not None
        and reservation_id != expected_reservation_id
    ):
        raise AppError(
            400, "VALIDATION_ERROR", "Payment does not belong to this reservation"
        )

    if payment["status"] not in ("PENDING", "UNKNOWN"):
        return _outcome(payment_id, reservation_id)

    gateway = gateway_mock.lookup_charge(payment["idempotency_key"])
    if gateway is None:
        log_event(
            "gateway_response",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message="lookup NOT_FOUND",
        )
    else:
        log_event(
            "gateway_response",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message=f"lookup {gateway['status']} ({gateway['gateway_ref']})",
        )

    updated_status = None
    confirmed = False
    with transaction(
        "Payment verification update failed",
        reservation_id=reservation_id,
        payment_id=payment_id,
    ) as cur:
        reservation = lock_reservation(cur, reservation_id)
        current = lock_payment(cur, payment_id)

        if current["status"] not in ("PENDING", "UNKNOWN"):
            pass  # already finalized concurrently
        elif gateway is not None and gateway["status"] == "SUCCESS":
            if reservation["status"] not in ("PENDING", "CONFIRMED"):
                raise AppError(
                    409,
                    "RECONCILIATION_CONFLICT",
                    "The gateway recorded a successful charge but the reservation can no longer be confirmed",
                )
            cur.execute(
                """
                UPDATE payments
                SET status = 'SUCCESS', gateway_txn_id = %s, paid_at = %s
                WHERE id = %s
                """,
                (gateway["gateway_ref"], gateway["created_at"], payment_id),
            )
            if reservation["status"] == "PENDING":
                cur.execute(
                    """
                    UPDATE reservations
                    SET status = 'CONFIRMED', updated_at = UTC_TIMESTAMP()
                    WHERE id = %s AND status = 'PENDING'
                    """,
                    (reservation_id,),
                )
                confirmed = True
            updated_status = "SUCCESS"
        elif gateway is not None and gateway["status"] == "DECLINED":
            cur.execute(
                "UPDATE payments SET status = 'FAILED', gateway_txn_id = %s WHERE id = %s",
                (gateway["gateway_ref"], payment_id),
            )
            updated_status = "FAILED"
        elif current["status"] == "UNKNOWN":
            # The timed-out call had finished and the gateway has no record: no money moved.
            cur.execute(
                "UPDATE payments SET status = 'FAILED' WHERE id = %s", (payment_id,)
            )
            updated_status = "FAILED"
        # PENDING with no gateway record: may still be in flight, leave unchanged.

    if updated_status:
        log_event(
            "payment_updated",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message=f"status={updated_status}",
        )
    if confirmed:
        log_event(
            "reservation_updated",
            reservation_id=reservation_id,
            message="status=CONFIRMED",
        )
    return _outcome(payment_id, reservation_id)
