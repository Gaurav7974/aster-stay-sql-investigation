from fastapi import APIRouter, Query, Request

from ...errors import AppError
from ...services import pricing, revenue
from ...templating import render
from ..api import parse_required_date

router = APIRouter(prefix="/reports", include_in_schema=False)


@router.get("/daily-revenue")
def daily_revenue_page(request: Request, date: str | None = Query(None, alias="date")):
    today = pricing.ist_today()
    date_value = (date or "").strip() or today.isoformat()
    report = None
    error = None
    status_code = 200
    try:
        day = parse_required_date(date_value, "date")
        report = revenue.daily_revenue(day)
    except AppError as exc:
        error = exc
        status_code = exc.status_code
    return render(
        request,
        "revenue.html",
        status_code=status_code,
        date_value=date_value,
        report=report,
        error=error,
        today=today,
    )
