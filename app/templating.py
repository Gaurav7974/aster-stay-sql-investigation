from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.templating import Jinja2Templates

from . import config
from .logging_setup import current_request_id
from .services import pricing

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

_BADGE_CLASSES = {
    "PENDING": "warning",
    "UNKNOWN": "warning",
    "WAITING_ON_CUSTOMER": "warning",
    "CONFIRMED": "info",
    "CHECKED_IN": "success",
    "IN_PROGRESS": "info",
    "NEW": "info",
    "CHECKED_OUT": "neutral",
    "CANCELLED": "neutral",
    "VOID_DUPLICATE": "neutral",
    "SUCCESS": "success",
    "MET": "success",
    "FAILED": "danger",
    "DECLINED": "danger",
    "ESCALATED": "danger",
    "P1": "danger",
    "P2": "warning",
    "P3": "info",
    "P4": "neutral",
    "AT_RISK": "warning",
    "BREACHED": "danger",
    "ON_TRACK": "info",
    "RESOLVED": "success",
    "CLOSED": "neutral",
    "PENDING_REFUND": "warning",
    "CANCELLED_REFUND_FAILED": "danger",
}


def badge_class(value) -> str:
    return _BADGE_CLASSES.get(str(value).upper(), "neutral")


def humanize(value) -> str:
    return str(value).replace("_", " ").capitalize() if value is not None else ""


def money_filter(value) -> str:
    if value is None:
        return "—"
    return f"{Decimal(value):,.2f}"


def date_filter(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    return str(value)


def datetime_ist_filter(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        ist = pricing.utc_naive_to_ist(value)
        return ist.strftime("%d %b %Y, %H:%M IST")
    return str(value)


def short_datetime_ist_filter(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        ist = pricing.utc_naive_to_ist(value)
        return ist.strftime("%d %b, %H:%M IST")
    return str(value)


def date_input_filter(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value)


templates.env.filters["money"] = money_filter
templates.env.filters["dt_ist"] = datetime_ist_filter
templates.env.filters["short_dt_ist"] = short_datetime_ist_filter
templates.env.filters["date_fmt"] = date_filter
templates.env.filters["date_input"] = date_input_filter
templates.env.filters["badge_class"] = badge_class
templates.env.filters["humanize"] = humanize


def _active_section(path: str) -> str:
    if path == "/":
        return "dashboard"
    if path.startswith("/reservations"):
        return "reservations"
    if path.startswith("/tickets"):
        return "tickets"
    if path.startswith("/reports"):
        return "revenue"
    return ""


def render(request, template_name: str, *, status_code: int = 200, **context):
    rid = current_request_id(request)
    payload = {
        "request": request,
        "app_name": config.APP_NAME,
        "read_only": config.is_demo(),
        "active": _active_section(request.url.path),
        "request_id": rid,
        "tax_percent": f"{config.TAX_RATE * 100:.0f}",
        **context,
    }
    return templates.TemplateResponse(
        request, template_name, payload, status_code=status_code
    )
