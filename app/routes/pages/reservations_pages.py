import uuid
from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import RedirectResponse

from ...errors import AppError
from ...services import payments, pricing, refunds, reservations, rooms
from ...templating import render
from ..api import parse_date_param, parse_required_date

router = APIRouter(prefix="/reservations", include_in_schema=False)

NOTICES = {
    "created": "Booking created as PENDING. Complete payment to confirm it.",
    "paid": "Payment received and the booking is confirmed.",
    "verified": "Payment verified with the gateway and the booking is confirmed.",
    "verified_failed": "Verification finished: no successful charge was found, so the payment is marked FAILED.",
    "verified_pending": "Verification finished: the gateway still shows no completed charge, so the payment stays PENDING.",
    "cancelled": "Booking cancelled.",
    "cancelled_refunded": "Booking cancelled and the refund was processed.",
    "cancelled_refund_failed": "Booking cancelled, but the refund failed. Review the refund record before retrying anything.",
    "checked_in": "Guest checked in.",
    "checked_out": "Guest checked out.",
}


def _render_list(
    request: Request,
    *,
    filters: dict,
    result=None,
    error: AppError | None = None,
    status_code: int = 200,
):
    page = result["page"] if result else 1
    base = {key: value for key, value in filters.items() if value not in (None, "")}
    prev_url = None
    next_url = None
    if result:
        if result["page"] > 1:
            prev_params = base.copy()
            prev_params["page"] = result["page"] - 1
            prev_url = "/reservations?" + urlencode(prev_params)
        if result["total_pages"] and result["page"] < result["total_pages"]:
            next_params = base.copy()
            next_params["page"] = result["page"] + 1
            next_url = "/reservations?" + urlencode(next_params)
    return render(
        request,
        "reservations_list.html",
        status_code=status_code,
        filters=filters,
        result=result,
        error=error,
        page=page,
        prev_url=prev_url,
        next_url=next_url,
    )


@router.get("")
def reservations_list(
    request: Request,
    ref: str | None = None,
    phone: str | None = None,
    last_name: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    page: str | None = None,
):
    filters = {
        "ref": (ref or "").strip(),
        "phone": (phone or "").strip(),
        "last_name": (last_name or "").strip(),
        "from": (from_ or "").strip(),
        "to": (to or "").strip(),
    }
    try:
        page_number = int(page) if page not in (None, "") else 1
        from_date = parse_date_param(filters["from"], "from", required=False)
        to_date = parse_date_param(filters["to"], "to", required=False)
        result = reservations.search_reservations(
            ref=filters["ref"] or None,
            phone=filters["phone"] or None,
            last_name=filters["last_name"] or None,
            from_date=from_date,
            to_date=to_date,
            page=page_number,
            page_size=20,
        )
    except ValueError:
        return _render_list(
            request,
            filters=filters,
            error=AppError(400, "VALIDATION_ERROR", "page must be an integer"),
            status_code=400,
        )
    except AppError as exc:
        return _render_list(
            request, filters=filters, error=exc, status_code=exc.status_code
        )
    return _render_list(request, filters=filters, result=result)


def _rooms_for_form(check_in_raw: str, check_out_raw: str):
    check_in = parse_required_date(check_in_raw, "check_in")
    check_out = parse_required_date(check_out_raw, "check_out")
    return rooms.available_rooms(check_in, check_out)


@router.get("/new")
def reservation_new_page(
    request: Request,
    check_in: str | None = None,
    check_out: str | None = None,
    room_id: str | None = None,
):
    today = pricing.ist_today()
    default_in = check_in if check_in not in (None, "") else today.isoformat()
    default_out = (
        check_out
        if check_out not in (None, "")
        else (today + timedelta(days=1)).isoformat()
    )
    form = {
        "first_name": "",
        "last_name": "",
        "email": "",
        "phone": "",
        "check_in": default_in,
        "check_out": default_out,
        "room_id": (room_id or "").strip(),
    }
    error = None
    availability = None
    try:
        availability = _rooms_for_form(default_in, default_out)
    except AppError as exc:
        error = exc
    return render(
        request,
        "reservation_new.html",
        status_code=error.status_code if error else 200,
        form=form,
        availability=availability,
        rooms=availability["rooms"] if availability else [],
        error=error,
    )


@router.post("/new")
async def reservation_new_submit(request: Request):
    raw = await request.form()
    form = {
        "first_name": str(raw.get("first_name", "")).strip(),
        "last_name": str(raw.get("last_name", "")).strip(),
        "email": str(raw.get("email", "")).strip(),
        "phone": str(raw.get("phone", "")).strip(),
        "check_in": str(raw.get("check_in", "")).strip(),
        "check_out": str(raw.get("check_out", "")).strip(),
        "room_id": str(raw.get("room_id", "")).strip(),
    }
    availability = None
    try:
        check_in = parse_required_date(form["check_in"], "check_in")
        check_out = parse_required_date(form["check_out"], "check_out")
        rooms.validate_stay_dates(check_in, check_out)
        try:
            room_id = int(form["room_id"]) if form["room_id"] else 0
        except ValueError as exc:
            raise AppError(
                400, "VALIDATION_ERROR", "Select a room from the available list"
            ) from exc
        if room_id <= 0:
            raise AppError(
                400, "VALIDATION_ERROR", "Select a room from the available list"
            )
        created = reservations.create_reservation(
            None,
            room_id,
            check_in,
            check_out,
            new_guest={
                "first_name": form["first_name"],
                "last_name": form["last_name"],
                "email": form["email"],
                "phone": form["phone"],
            },
        )
        return RedirectResponse(
            f"/reservations/{created['id']}?notice=created", status_code=303
        )
    except AppError as exc:
        try:
            availability = _rooms_for_form(form["check_in"], form["check_out"])
        except AppError:
            availability = None
        return render(
            request,
            "reservation_new.html",
            status_code=exc.status_code,
            form=form,
            availability=availability,
            rooms=availability["rooms"] if availability else [],
            error=exc,
        )


def _render_detail(
    request: Request,
    reservation: dict,
    *,
    notice: str | None = None,
    error: AppError | None = None,
    status_code: int = 200,
):
    blocking_payment = None
    has_success = False
    for payment in reservation["payments"]:
        if payment["status"] in ("UNKNOWN", "PENDING") and blocking_payment is None:
            blocking_payment = payment
        if payment["status"] == "SUCCESS":
            has_success = True
    status = reservation["status"]
    flags = {
        "can_pay": status == "PENDING" and blocking_payment is None and not has_success,
        "blocking_payment": blocking_payment,
        "can_cancel": status in ("PENDING", "CONFIRMED") and blocking_payment is None,
        "can_check_in": status == "CONFIRMED",
        "can_check_out": status == "CHECKED_IN",
    }
    return render(
        request,
        "reservation_detail.html",
        status_code=status_code,
        reservation=reservation,
        notice=notice,
        error=error,
        pay_key=str(uuid.uuid4()),
        flags=flags,
    )


@router.get("/{reservation_id}")
def reservation_detail_page(
    request: Request, reservation_id: int, notice: str | None = None
):
    detail = reservations.get_reservation(reservation_id)
    return _render_detail(request, detail, notice=NOTICES.get(notice or ""))


@router.post("/{reservation_id}/pay")
async def reservation_pay(request: Request, reservation_id: int):
    raw = await request.form()
    key = str(raw.get("idempotency_key", "")).strip()
    try:
        payments.pay_reservation(reservation_id, key)
    except AppError as exc:
        detail = reservations.get_reservation(reservation_id)
        return _render_detail(request, detail, error=exc, status_code=exc.status_code)
    return RedirectResponse(
        f"/reservations/{reservation_id}?notice=paid", status_code=303
    )


@router.post("/{reservation_id}/verify")
async def reservation_verify(request: Request, reservation_id: int):
    raw = await request.form()
    try:
        payment_id = int(str(raw.get("payment_id", "")))
    except ValueError as exc:
        raise AppError(
            400, "VALIDATION_ERROR", "payment_id must be an integer"
        ) from exc
    result = payments.verify_payment(payment_id, expected_reservation_id=reservation_id)
    notice = {
        "SUCCESS": "verified",
        "FAILED": "verified_failed",
        "PENDING": "verified_pending",
    }.get(result["payment"]["status"], "verified")
    return RedirectResponse(
        f"/reservations/{reservation_id}?notice={notice}", status_code=303
    )


@router.post("/{reservation_id}/cancel")
def reservation_cancel(request: Request, reservation_id: int):
    try:
        result = refunds.cancel_reservation(reservation_id)
    except AppError as exc:
        detail = reservations.get_reservation(reservation_id)
        return _render_detail(request, detail, error=exc, status_code=exc.status_code)
    refund_row = result["refund"]
    if refund_row is None:
        notice = "cancelled"
    elif refund_row["status"] == "SUCCESS":
        notice = "cancelled_refunded"
    else:
        notice = "cancelled_refund_failed"
    return RedirectResponse(
        f"/reservations/{reservation_id}?notice={notice}", status_code=303
    )


@router.post("/{reservation_id}/check-in")
def reservation_check_in(request: Request, reservation_id: int):
    try:
        reservations.transition_reservation(reservation_id, "CHECKED_IN")
    except AppError as exc:
        detail = reservations.get_reservation(reservation_id)
        return _render_detail(request, detail, error=exc, status_code=exc.status_code)
    return RedirectResponse(
        f"/reservations/{reservation_id}?notice=checked_in", status_code=303
    )


@router.post("/{reservation_id}/check-out")
def reservation_check_out(request: Request, reservation_id: int):
    try:
        reservations.transition_reservation(reservation_id, "CHECKED_OUT")
    except AppError as exc:
        detail = reservations.get_reservation(reservation_id)
        return _render_detail(request, detail, error=exc, status_code=exc.status_code)
    return RedirectResponse(
        f"/reservations/{reservation_id}?notice=checked_out", status_code=303
    )
