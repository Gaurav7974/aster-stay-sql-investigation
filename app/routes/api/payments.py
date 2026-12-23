from fastapi import APIRouter, Header

from ...services import payments
from . import json_response

router = APIRouter(tags=["payments"])


@router.post("/reservations/{reservation_id}/payments")
def pay_reservation(
    reservation_id: int,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    return json_response(payments.pay_reservation(reservation_id, idempotency_key))


@router.post("/payments/{payment_id}/verify")
def verify_payment(payment_id: int):
    return json_response(payments.verify_payment(payment_id))
