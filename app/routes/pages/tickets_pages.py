from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from ...errors import AppError
from ...services import reservations, tickets
from ...services.tickets import PRIORITIES, TICKET_STATUSES
from ...templating import render

router = APIRouter(prefix="/tickets", include_in_schema=False)

NOTICES = {
    "created": "Ticket created.",
    "note_added": "Work note added.",
    "updated": "Ticket updated.",
}


def _render_detail(
    request: Request,
    ticket: dict,
    *,
    notice: str | None = None,
    error: AppError | None = None,
    status_code: int = 200,
):
    return render(
        request,
        "ticket_detail.html",
        status_code=status_code,
        ticket=ticket,
        notice=notice,
        error=error,
        statuses=TICKET_STATUSES,
        priorities=PRIORITIES,
    )


@router.get("")
def tickets_list(
    request: Request,
    status: str | None = None,
    priority: str | None = None,
    page: str | None = None,
):
    filters = {"status": (status or "").strip(), "priority": (priority or "").strip()}
    result = None
    error = None
    status_code = 200
    try:
        page_number = int(page) if page not in (None, "") else 1
        result = tickets.list_tickets(
            status=filters["status"] or None,
            priority=filters["priority"] or None,
            page=page_number,
            page_size=20,
        )
    except ValueError:
        error = AppError(400, "VALIDATION_ERROR", "page must be an integer")
        status_code = 400
    except AppError as exc:
        error = exc
        status_code = exc.status_code
    base = {key: value for key, value in filters.items() if value}
    prev_url = None
    next_url = None
    if result:
        if result["page"] > 1:
            prev_params = base.copy()
            prev_params["page"] = result["page"] - 1
            prev_url = "/tickets?" + urlencode(prev_params)
        if result["total_pages"] and result["page"] < result["total_pages"]:
            next_params = base.copy()
            next_params["page"] = result["page"] + 1
            next_url = "/tickets?" + urlencode(next_params)
    return render(
        request,
        "tickets_list.html",
        status_code=status_code,
        filters=filters,
        result=result,
        error=error,
        prev_url=prev_url,
        next_url=next_url,
        statuses=TICKET_STATUSES,
        priorities=PRIORITIES,
    )


def _render_new(
    request: Request,
    form: dict,
    *,
    error: AppError | None = None,
    status_code: int = 200,
    linked_reservation=None,
):
    return render(
        request,
        "ticket_new.html",
        status_code=status_code,
        form=form,
        error=error,
        priorities=PRIORITIES,
        linked_reservation=linked_reservation,
    )


@router.get("/new")
def ticket_new_page(request: Request, reservation_id: str | None = None):
    form = {
        "title": "",
        "description": "",
        "reporter": "",
        "category": "",
        "priority": "P3",
        "reservation_id": (reservation_id or "").strip(),
    }
    linked_reservation = None
    error = None
    if form["reservation_id"]:
        try:
            res_id = int(form["reservation_id"])
            linked_reservation = reservations.get_reservation(res_id)
        except (ValueError, AppError):
            error = AppError(
                400, "RESERVATION_NOT_FOUND", "Linked reservation was not found"
            )
    return _render_new(
        request,
        form,
        error=error,
        status_code=error.status_code if error else 200,
        linked_reservation=linked_reservation,
    )


@router.post("/new")
async def ticket_new_submit(request: Request):
    raw = await request.form()
    form = {
        "title": str(raw.get("title", "")).strip(),
        "description": str(raw.get("description", "")).strip(),
        "reporter": str(raw.get("reporter", "")).strip(),
        "category": str(raw.get("category", "")).strip(),
        "priority": str(raw.get("priority", "")).strip(),
        "reservation_id": str(raw.get("reservation_id", "")).strip(),
    }
    linked_reservation = None
    try:
        reservation_id = None
        if form["reservation_id"]:
            try:
                reservation_id = int(form["reservation_id"])
            except ValueError as exc:
                raise AppError(
                    400, "VALIDATION_ERROR", "reservation_id must be an integer"
                ) from exc
        created = tickets.create_ticket(
            {
                "title": form["title"],
                "description": form["description"],
                "reporter": form["reporter"],
                "category": form["category"],
                "priority": form["priority"],
                "reservation_id": reservation_id,
            }
        )
        return RedirectResponse(
            f"/tickets/{created['id']}?notice=created", status_code=303
        )
    except AppError as exc:
        if form["reservation_id"]:
            try:
                linked_reservation = reservations.get_reservation(
                    int(form["reservation_id"])
                )
            except (ValueError, AppError):
                linked_reservation = None
        return _render_new(
            request,
            form,
            error=exc,
            status_code=exc.status_code,
            linked_reservation=linked_reservation,
        )


@router.get("/{ticket_id}")
def ticket_detail_page(request: Request, ticket_id: int, notice: str | None = None):
    ticket = tickets.get_ticket(ticket_id)
    return _render_detail(request, ticket, notice=NOTICES.get(notice or ""))


@router.post("/{ticket_id}/events")
async def ticket_add_event(request: Request, ticket_id: int):
    raw = await request.form()
    try:
        tickets.add_ticket_event(
            ticket_id,
            {
                "author": str(raw.get("author", "")),
                "note": str(raw.get("note", "")),
                "event_type": "note",
            },
        )
    except AppError as exc:
        ticket = tickets.get_ticket(ticket_id)
        return _render_detail(request, ticket, error=exc, status_code=exc.status_code)
    return RedirectResponse(f"/tickets/{ticket_id}?notice=note_added", status_code=303)


@router.post("/{ticket_id}/update")
async def ticket_update(request: Request, ticket_id: int):
    raw = await request.form()
    fields = {
        "status": str(raw.get("status", "")).strip(),
        "priority": str(raw.get("priority", "")).strip(),
        "author": "Staff",
    }
    try:
        tickets.update_ticket(ticket_id, fields)
    except AppError as exc:
        ticket = tickets.get_ticket(ticket_id)
        return _render_detail(request, ticket, error=exc, status_code=exc.status_code)
    return RedirectResponse(f"/tickets/{ticket_id}?notice=updated", status_code=303)
