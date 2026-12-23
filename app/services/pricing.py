from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from .. import config

TWO_PLACES = Decimal("0.01")
CHECK_IN_TIME_IST = time(14, 0)
CANCELLATION_CUTOFF = timedelta(hours=48)

REFUND_REASON_FULL = "Cancelled at least 48 hours before check-in (full refund)"
REFUND_REASON_LATE = (
    "Cancelled within 48 hours of check-in (one night including tax retained)"
)


def money(value) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def nights_between(check_in: date, check_out: date) -> int:
    return (check_out - check_in).days


def calculate_total(nights: int, nightly_rate) -> Decimal:
    if nights <= 0:
        raise ValueError("nights must be positive")
    rate = Decimal(nightly_rate)
    return money(Decimal(nights) * rate * (Decimal(1) + config.TAX_RATE))


def one_night_with_tax(nightly_rate) -> Decimal:
    return money(Decimal(nightly_rate) * (Decimal(1) + config.TAX_RATE))


def ist_to_utc_naive(dt_ist: datetime) -> datetime:
    return dt_ist.astimezone(timezone.utc).replace(tzinfo=None)


def utc_naive_to_ist(dt_utc: datetime) -> datetime:
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(config.IST)


def now_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def ist_today() -> date:
    return utc_naive_to_ist(now_utc_naive()).date()


def checkin_datetime_utc(check_in: date) -> datetime:
    """Check-in is 14:00 IST on the check-in date, returned as naive UTC."""
    ist_dt = datetime.combine(check_in, CHECK_IN_TIME_IST, tzinfo=config.IST)
    return ist_to_utc_naive(ist_dt)


def ist_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    start_ist = datetime.combine(day, time(0, 0), tzinfo=config.IST)
    end_ist = start_ist + timedelta(days=1)
    return ist_to_utc_naive(start_ist), ist_to_utc_naive(end_ist)


def calculate_refund(
    check_in: date, cancelled_at_utc: datetime, paid_amount, nightly_rate
) -> tuple[Decimal, str]:
    """Refund rule: full refund when cancelled at least 48 hours before 14:00 IST
    check-in; otherwise paid amount minus one night including tax, never below 0."""
    paid = money(paid_amount)
    cutoff_utc = checkin_datetime_utc(check_in) - CANCELLATION_CUTOFF
    if cancelled_at_utc <= cutoff_utc:
        return paid, REFUND_REASON_FULL
    refund = max(Decimal("0.00"), money(paid - one_night_with_tax(nightly_rate)))
    return refund, REFUND_REASON_LATE
