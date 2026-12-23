from fastapi import APIRouter
from pydantic import BaseModel

from ...services import guests
from . import json_response

router = APIRouter(tags=["guests"])


class GuestCreate(BaseModel):
    first_name: str
    last_name: str
    email: str
    phone: str


@router.post("/guests", status_code=201)
def create_guest(payload: GuestCreate):
    return json_response(guests.create_guest(payload.model_dump()), 201)
