"""Revenue is by IST calendar date, not the UTC storage date."""

from datetime import date
from decimal import Decimal

from .. import db
from ..errors import AppError
from . import pricing


def daily_revenue(day: date) -> dict:
    if not isinstance(day, date):
        raise AppError(400, "INVALID_DATE", "date must be in YYYY-MM-DD format")
    start_utc, end_utc = pricing.ist_day_bounds_utc(day)
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.reservation_id, res.booking_ref, p.amount, p.paid_at, p.gateway_txn_id
                FROM payments p
                JOIN reservations res ON res.id = p.reservation_id
                WHERE p.status = 'SUCCESS' AND p.paid_at >= %s AND p.paid_at < %s
                ORDER BY p.paid_at, p.id
                """,
                (start_utc, end_utc),
            )
            payments = cur.fetchall()
            cur.execute(
                """
                SELECT rf.id, rf.reservation_id, res.booking_ref, rf.payment_id, rf.amount,
                       rf.processed_at, rf.gateway_refund_id
                FROM refunds rf
                JOIN reservations res ON res.id = rf.reservation_id
                WHERE rf.status = 'SUCCESS' AND rf.processed_at >= %s AND rf.processed_at < %s
                ORDER BY rf.processed_at, rf.id
                """,
                (start_utc, end_utc),
            )
            refunds = cur.fetchall()
    finally:
        conn.close()

    payments_total = Decimal("0.00")
    for row in payments:
        payments_total += row["amount"]
    refunds_total = Decimal("0.00")
    for row in refunds:
        refunds_total += row["amount"]
    return {
        "date": day,
        "timezone": "Asia/Kolkata (IST, UTC+05:30)",
        "payments_total": payments_total,
        "refunds_total": refunds_total,
        "net_total": payments_total - refunds_total,
        "payments_count": len(payments),
        "refunds_count": len(refunds),
        "payments": payments,
        "refunds": refunds,
    }
