from decimal import Decimal

from .. import db, gateway_mock
from ..errors import AppError
from ..logging_setup import log_event
from . import pricing
from .common import lock_reservation, transaction
from .reservations import get_reservation


def get_refund(refund_id: int) -> dict | None:
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, reservation_id, payment_id, amount, status, reason,
                       gateway_refund_id, created_at, processed_at
                FROM refunds WHERE id = %s
                """,
                (refund_id,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def cancel_reservation(reservation_id: int) -> dict:
    refund_id = None
    refund_amount = None
    payment_id = None
    with transaction("Cancellation failed", reservation_id=reservation_id) as cur:
        reservation = lock_reservation(
            cur, reservation_id, "id, status, check_in, nightly_rate"
        )
        if reservation["status"] not in ("PENDING", "CONFIRMED"):
            raise AppError(
                409,
                "RESERVATION_NOT_CANCELLABLE",
                f"Reservation with status {reservation['status']} cannot be cancelled",
            )
        cur.execute(
            """
            SELECT id, status FROM payments
            WHERE reservation_id = %s AND status IN ('PENDING', 'UNKNOWN')
            ORDER BY id LIMIT 1
            """,
            (reservation_id,),
        )
        if cur.fetchone() is not None:
            raise AppError(
                409,
                "PAYMENT_IN_PROGRESS",
                "A payment is still pending or has an unknown outcome. Verify it before cancelling.",
            )

        cur.execute(
            """
            SELECT id, amount FROM payments
            WHERE reservation_id = %s AND status = 'SUCCESS'
            ORDER BY id
            """,
            (reservation_id,),
        )
        success_payments = cur.fetchall()
        paid = Decimal("0.00")
        for row in success_payments:
            paid += row["amount"]
        cur.execute(
            """
            SELECT COALESCE(SUM(amount), 0) AS already_refunded
            FROM refunds
            WHERE reservation_id = %s AND status IN ('PENDING', 'SUCCESS')
            """,
            (reservation_id,),
        )
        already_refunded = cur.fetchone()["already_refunded"] or Decimal("0.00")

        cur.execute("SELECT UTC_TIMESTAMP() AS now")
        now = cur.fetchone()["now"]
        if paid > 0:
            rule_amount, reason = pricing.calculate_refund(
                reservation["check_in"], now, paid, reservation["nightly_rate"]
            )
            remaining = max(Decimal("0.00"), paid - already_refunded)
            refund_amount = min(rule_amount, remaining)
            # One successful payment per reservation; link the latest.
            payment_id = success_payments[-1]["id"]
            if refund_amount > 0:
                cur.execute(
                    """
                    INSERT INTO refunds
                        (reservation_id, payment_id, amount, status, reason, created_at)
                    VALUES (%s, %s, %s, 'PENDING', %s, %s)
                    """,
                    (reservation_id, payment_id, refund_amount, reason, now),
                )
                refund_id = cur.lastrowid

        cur.execute(
            """
            UPDATE reservations
            SET status = 'CANCELLED', cancelled_at = %s, updated_at = %s
            WHERE id = %s
            """,
            (now, now, reservation_id),
        )

    log_event(
        "reservation_updated", reservation_id=reservation_id, message="status=CANCELLED"
    )

    refund = None
    if refund_id is not None:
        log_event(
            "refund_initiated",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message=f"refund_id={refund_id} amount={refund_amount}",
        )
        gateway_ref = None
        processed_at = None
        try:
            result = gateway_mock.refund(f"refund-{refund_id}", refund_amount)
        except Exception as exc:  # noqa: BLE001 - record FAILED instead of crashing mid-refund
            log_event(
                "gateway_response",
                level="ERROR",
                reservation_id=reservation_id,
                payment_id=payment_id,
                message=f"refund error ({type(exc).__name__})",
            )
            new_status = "FAILED"
        else:
            gateway_ref = result["gateway_ref"]
            processed_at = result["created_at"]
            new_status = "SUCCESS" if result["status"] == "SUCCESS" else "FAILED"
            log_event(
                "gateway_response",
                reservation_id=reservation_id,
                payment_id=payment_id,
                message=f"refund {result['status']} ({gateway_ref})",
            )

        try:
            with transaction(
                "Refund update failed after gateway response",
                reservation_id=reservation_id,
                payment_id=payment_id,
            ) as cur:
                cur.execute(
                    """
                    UPDATE refunds
                    SET status = %s, gateway_refund_id = %s, processed_at = COALESCE(%s, UTC_TIMESTAMP())
                    WHERE id = %s AND status = 'PENDING'
                    """,
                    (new_status, gateway_ref, processed_at, refund_id),
                )
        except Exception:  # noqa: BLE001 - avoid duplicate refund by surfacing clear recovery error
            raise AppError(
                500,
                "REFUND_UPDATE_FAILED",
                "The refund was processed but could not be recorded. Do not cancel again; check the booking.",
            )

        log_event(
            "refund_result",
            reservation_id=reservation_id,
            payment_id=payment_id,
            message=f"refund_id={refund_id} status={new_status}",
        )
        refund = get_refund(refund_id)

    return {"reservation": get_reservation(reservation_id), "refund": refund}
