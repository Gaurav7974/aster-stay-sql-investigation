"""Pricing, tax, refund-boundary and IST boundary unit tests (no DB needed
for the pure functions; DB-backed IST report test lives in test_refunds_revenue.py)."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.services import pricing
from app.services.sla import compute_ticket_sla


def test_total_applies_tax_and_rounds_to_two_places():
    assert pricing.calculate_total(3, Decimal("3333.33")) == Decimal("11199.99")
    assert pricing.calculate_total(1, Decimal("2500.00")) == Decimal("2800.00")
    assert pricing.calculate_total(2, Decimal("1000.00")) == Decimal("2240.00")


def test_money_rounds_half_up():
    assert pricing.money("1.005") == Decimal("1.01")
    assert pricing.money("2.675") == Decimal("2.68")
    assert pricing.money("1.004") == Decimal("1.00")


def test_calculate_total_rejects_non_positive_nights():
    with pytest.raises(ValueError):
        pricing.calculate_total(0, Decimal("100.00"))


def test_checkin_datetime_is_1400_ist_in_utc():
    # 14:00 IST == 08:30 UTC on the same calendar date.
    assert pricing.checkin_datetime_utc(date(2027, 1, 10)) == datetime(
        2027, 1, 10, 8, 30
    )


def test_refund_exactly_48h_before_checkin_is_full():
    check_in = date(2027, 1, 10)
    cutoff = pricing.checkin_datetime_utc(check_in) - timedelta(hours=48)
    amount, _reason = pricing.calculate_refund(
        check_in, cutoff, Decimal("5600.00"), Decimal("2500.00")
    )
    assert amount == Decimal("5600.00")


def test_refund_one_second_inside_48h_is_partial():
    check_in = date(2027, 1, 10)
    cutoff = pricing.checkin_datetime_utc(check_in) - timedelta(hours=48)
    amount, reason = pricing.calculate_refund(
        check_in, cutoff + timedelta(seconds=1), Decimal("8400.00"), Decimal("2500.00")
    )
    # Paid minus one night including tax: 8400 - 2500*1.12 = 5600.
    assert amount == Decimal("5600.00")
    assert "48 hours" in reason


def test_refund_never_below_zero_for_one_night_stay():
    check_in = date(2027, 1, 10)
    amount, _ = pricing.calculate_refund(
        check_in,
        pricing.checkin_datetime_utc(check_in),
        Decimal("2800.00"),
        Decimal("2500.00"),
    )
    assert amount == Decimal("0.00")


def test_ist_day_bounds():
    start, end = pricing.ist_day_bounds_utc(date(2026, 12, 22))
    assert start == datetime(2026, 12, 21, 18, 30)
    assert end == datetime(2026, 12, 22, 18, 30)


def test_sla_states():
    created = datetime(2026, 12, 21, 10, 0)
    base = {
        "priority": "P1",
        "status": "NEW",
        "created_at": created,
        "first_response_at": None,
        "resolved_at": None,
        "closed_at": None,
    }
    fresh = compute_ticket_sla(base, now=created + timedelta(minutes=5))
    assert fresh["overall_state"] == "on_track"

    at_risk = compute_ticket_sla(base, now=created + timedelta(minutes=12))
    assert at_risk["response_state"] == "at_risk"  # 12/15 = 80% >= 75%

    breached = compute_ticket_sla(base, now=created + timedelta(minutes=16))
    assert breached["response_state"] == "breached"
    assert breached["overall_state"] == "breached"

    resolved_late = dict(
        base,
        status="RESOLVED",
        first_response_at=created + timedelta(minutes=10),
        resolved_at=created + timedelta(hours=5),  # P1 resolution target is 4h
    )
    result = compute_ticket_sla(resolved_late, now=created + timedelta(days=1))
    assert result["overall_state"] == "breached"

    resolved_on_time = dict(
        base,
        status="RESOLVED",
        first_response_at=created + timedelta(minutes=10),
        resolved_at=created + timedelta(hours=3),
    )
    result = compute_ticket_sla(resolved_on_time, now=created + timedelta(days=1))
    assert result["overall_state"] == "met"
