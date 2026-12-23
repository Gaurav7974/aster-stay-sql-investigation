from fastapi import APIRouter, Query

from ...services import revenue
from . import json_response, parse_date_param

router = APIRouter(tags=["reports"])


@router.get("/reports/daily-revenue")
def daily_revenue(date: str | None = Query(None, alias="date")):
    day = parse_date_param(date, "date")
    return json_response(revenue.daily_revenue(day))
