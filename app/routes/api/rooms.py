from fastapi import APIRouter

from ...services import rooms
from . import json_response, parse_date_param

router = APIRouter(tags=["rooms"])


@router.get("/rooms/availability")
def room_availability(check_in: str | None = None, check_out: str | None = None):
    check_in_date = parse_date_param(check_in, "check_in")
    check_out_date = parse_date_param(check_out, "check_out")
    return json_response(rooms.available_rooms(check_in_date, check_out_date))
