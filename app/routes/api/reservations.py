from datetime import date

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ...services import refunds, reservations
from . import json_response, parse_date_param

router = APIRouter(tags=["reservations"])


class ReservationCreate(BaseModel):
    guest_id: int
    room_id: int
    check_in: date
    check_out: date


@router.post("/reservations", status_code=201)
def create_reservation(payload: ReservationCreate):
    created = reservations.create_reservation(
        payload.guest_id, payload.room_id, payload.check_in, payload.check_out
    )
    return json_response(created, 201)


@router.get("/reservations")
def search_reservations(
    ref: str | None = None,
    phone: str | None = None,
    last_name: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    page: int = 1,
    page_size: int = 20,
):
    from_date = parse_date_param(from_, "from", required=False)
    to_date = parse_date_param(to, "to", required=False)
    result = reservations.search_reservations(
        ref=ref,
        phone=phone,
        last_name=last_name,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )
    return json_response(result)


@router.get("/reservations/{reservation_id}")
def get_reservation(reservation_id: int):
    return json_response(reservations.get_reservation(reservation_id))


@router.post("/reservations/{reservation_id}/cancel")
def cancel_reservation(reservation_id: int):
    return json_response(refunds.cancel_reservation(reservation_id))


@router.post("/reservations/{reservation_id}/check-in")
def check_in(reservation_id: int):
    return json_response(
        reservations.transition_reservation(reservation_id, "CHECKED_IN")
    )


@router.post("/reservations/{reservation_id}/check-out")
def check_out(reservation_id: int):
    return json_response(
        reservations.transition_reservation(reservation_id, "CHECKED_OUT")
    )
