from fastapi import APIRouter
from pydantic import BaseModel

from ...services import tickets
from . import json_response

router = APIRouter(tags=["tickets"])


class TicketCreate(BaseModel):
    title: str
    description: str
    reporter: str
    category: str
    priority: str
    reservation_id: int | None = None


class TicketUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    category: str | None = None
    priority: str | None = None
    status: str | None = None
    root_cause: str | None = None
    resolution: str | None = None
    author: str | None = None


class TicketEventCreate(BaseModel):
    author: str
    note: str
    event_type: str | None = None


@router.post("/tickets", status_code=201)
def create_ticket(payload: TicketCreate):
    return json_response(tickets.create_ticket(payload.model_dump()), 201)


@router.get("/tickets")
def list_tickets(
    status: str | None = None,
    priority: str | None = None,
    page: int = 1,
    page_size: int = 20,
):
    return json_response(
        tickets.list_tickets(
            status=status, priority=priority, page=page, page_size=page_size
        )
    )


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int):
    return json_response(tickets.get_ticket(ticket_id))


@router.patch("/tickets/{ticket_id}")
def update_ticket(ticket_id: int, payload: TicketUpdate):
    return json_response(
        tickets.update_ticket(ticket_id, payload.model_dump(exclude_unset=True))
    )


@router.post("/tickets/{ticket_id}/events", status_code=201)
def add_ticket_event(ticket_id: int, payload: TicketEventCreate):
    data = payload.model_dump()
    return json_response(tickets.add_ticket_event(ticket_id, data), 201)
