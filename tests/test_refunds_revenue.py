"""Cancellation/refund rules and IST daily revenue tests."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.errors import AppError
from app.services import pricing
from app.services import refunds as refund_service
from app.services import revenue as revenue_service
from tests.conftest import db_conn, insert_payment, insert_reservation, query_one


def _paid_reservation(clean_db, *, days_ahead, nights=3, ref_suffix="001", room="101"):
    check_in = pricing.ist_today() + timedelta(days=days_ahead)
    conn = db_conn()
    try:
        reservation_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"][room],
            check_in=check_in,
            check_out=check_in + timedelta(days=nights),
            status="CONFIRMED",
            booking_ref=f"AST-RFD{ref_suffix}",
        )
        total = pricing.calculate_total(nights, Decimal("2500.00"))
        # paid_at is five minutes ago (UTC) - inside any IST day we assert on.
        paid_at = pricing.now_utc_naive() - timedelta(minutes=5)
        payment_id = insert_payment(
            conn,
            reservation_id,
            amount=total,
            key=f"rfd-key-{ref_suffix}",
            paid_at=paid_at,
        )
    finally:
        conn.close()
    return reservation_id, total, payment_id


def test_early_cancellation_full_refund(clean_db):
    reservation_id, total, _pay = _paid_reservation(clean_db, days_ahead=30)
    result = refund_service.cancel_reservation(reservation_id)
    assert result["reservation"]["status"] == "CANCELLED"
    assert result["refund"]["status"] == "SUCCESS"
    assert result["refund"]["amount"] == total
    assert result["refund"]["processed_at"] is not None
    assert result["refund"]["gateway_refund_id"].startswith("GW-")


def test_late_cancellation_retains_one_night_with_tax(clean_db):
    reservation_id, total, _pay = _paid_reservation(clean_db, days_ahead=1)
    result = refund_service.cancel_reservation(reservation_id)
    expected = total - pricing.one_night_with_tax(Decimal("2500.00"))
    assert result["refund"]["amount"] == expected == Decimal("5600.00")  # 8400 - 2800
    assert "within 48 hours" in result["refund"]["reason"]


def test_unpaid_pending_cancellation_has_no_refund(clean_db):
    check_in = pricing.ist_today() + timedelta(days=10)
    conn = db_conn()
    try:
        reservation_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["102"],
            check_in=check_in,
            check_out=check_in + timedelta(days=1),
            booking_ref="AST-RFD200",
        )
    finally:
        conn.close()
    result = refund_service.cancel_reservation(reservation_id)
    assert result["refund"] is None
    assert result["reservation"]["status"] == "CANCELLED"
    assert query_one("SELECT COUNT(*) AS n FROM refunds")["n"] == 0


def test_double_cancel_gives_one_refund(clean_db):
    reservation_id, _total, _pay = _paid_reservation(
        clean_db, days_ahead=20, ref_suffix="300"
    )
    refund_service.cancel_reservation(reservation_id)
    with pytest.raises(AppError) as err:
        refund_service.cancel_reservation(reservation_id)
    assert err.value.status_code == 409
    assert query_one("SELECT COUNT(*) AS n FROM refunds")["n"] == 1
    assert (
        query_one(
            "SELECT COUNT(*) AS n FROM gateway_transactions WHERE type = 'REFUND'"
        )["n"]
        == 1
    )


def test_cancel_checked_in_rejected(clean_db):
    check_in = pricing.ist_today()
    conn = db_conn()
    try:
        reservation_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["103"],
            check_in=check_in,
            check_out=check_in + timedelta(days=2),
            status="CHECKED_IN",
            booking_ref="AST-RFD400",
        )
    finally:
        conn.close()
    with pytest.raises(AppError) as err:
        refund_service.cancel_reservation(reservation_id)
    assert err.value.status_code == 409


def test_cancel_not_found(clean_db):
    with pytest.raises(AppError) as err:
        refund_service.cancel_reservation(999999)
    assert err.value.status_code == 404


def test_revenue_ist_midnight_boundary(clean_db):
    """IST date 2026-12-22 runs 2026-12-21 18:30 UTC .. 2026-12-22 18:30 UTC."""
    conn = db_conn()
    try:
        rid = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["101"],
            check_in=date(2026, 12, 20),
            check_out=date(2026, 12, 23),
            status="CONFIRMED",
            booking_ref="AST-REV0001",
            nightly_rate="1000.00",
        )
        insert_payment(
            conn,
            rid,
            amount=Decimal("100.00"),
            key="rev-before",
            paid_at=datetime(2026, 12, 21, 18, 29, 59),
        )  # IST 21 Dec 23:59:59
        insert_payment(
            conn,
            rid,
            amount=Decimal("200.00"),
            key="rev-start",
            paid_at=datetime(2026, 12, 21, 18, 30, 0),
        )  # IST 22 Dec 00:00:00
        insert_payment(
            conn,
            rid,
            amount=Decimal("300.00"),
            key="rev-end-minus1",
            paid_at=datetime(2026, 12, 22, 18, 29, 59),
        )  # IST 22 Dec 23:59:59
        insert_payment(
            conn,
            rid,
            amount=Decimal("400.00"),
            key="rev-next-day",
            paid_at=datetime(2026, 12, 22, 18, 30, 0),
        )  # IST 23 Dec 00:00:00
        # A FAILED payment on the 22nd must not count.
        insert_payment(
            conn,
            rid,
            amount=Decimal("999.00"),
            status="FAILED",
            key="rev-failed",
            gateway_txn_id="GW-FAILED1",
            paid_at=None,
            created_at=datetime(2026, 12, 22, 10, 0, 0),
        )
    finally:
        conn.close()

    report = revenue_service.daily_revenue(date(2026, 12, 22))
    assert report["payments_count"] == 2
    assert report["payments_total"] == Decimal("500.00")
    assert report["net_total"] == Decimal("500.00")

    prev = revenue_service.daily_revenue(date(2026, 12, 21))
    assert prev["payments_total"] == Decimal("100.00")
    nxt = revenue_service.daily_revenue(date(2026, 12, 23))
    assert nxt["payments_total"] == Decimal("400.00")


def test_revenue_subtracts_refunds_on_processed_date(clean_db):
    reservation_id, total, payment_id = _paid_reservation(
        clean_db, days_ahead=30, ref_suffix="500"
    )
    result = refund_service.cancel_reservation(reservation_id)
    refund_row = result["refund"]
    ist_day = pricing.utc_naive_to_ist(refund_row["processed_at"]).date()

    report = revenue_service.daily_revenue(ist_day)
    assert report["refunds_count"] == 1
    assert report["refunds_total"] == total
    assert report["refunds"][0]["payment_id"] == payment_id
    # The seeded SUCCESS payment was paid minutes ago, on the same IST day.
    assert report["payments_total"] == total
    assert report["net_total"] == Decimal("0.00")
