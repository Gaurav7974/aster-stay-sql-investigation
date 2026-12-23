from fastapi import APIRouter, Request

from ...services import pricing, reservations, tickets
from ...templating import render

router = APIRouter(include_in_schema=False)


@router.get("/")
def dashboard(request: Request):
    today = pricing.ist_today()
    arrivals = reservations.list_arrivals(today)
    departures = reservations.list_departures(today)
    pending, pending_total = reservations.list_recent_pending(8)
    open_tickets = tickets.list_all_open_tickets()
    at_risk = []
    for ticket in open_tickets:
        if ticket["sla"]["overall_state"] in ("at_risk", "breached"):
            at_risk.append(ticket)
    at_risk.sort(
        key=lambda t: (
            0 if t["sla"]["overall_state"] == "breached" else 1,
            t["sla"]["resolution_due"],
        )
    )
    return render(
        request,
        "dashboard.html",
        today=today,
        arrivals=arrivals,
        departures=departures,
        pending=pending,
        pending_total=pending_total,
        open_tickets=open_tickets[:10],
        open_tickets_total=len(open_tickets),
        at_risk_tickets=at_risk[:10],
    )
