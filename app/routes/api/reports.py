from fastapi import APIRouter, Query

from ...services import revenue
from . import json_response, parse_required_date

router = APIRouter(tags=["reports"])


@router.get("/reports/daily-revenue")
def daily_revenue(date: str | None = Query(None, alias="date")):
    day = parse_required_date(date, "date")
    return json_response(revenue.daily_revenue(day))
