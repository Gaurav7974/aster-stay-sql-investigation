"""Clock never pauses; at-risk at 75% of target consumed."""

from datetime import datetime, timedelta

from .pricing import now_utc_naive

SLA_TARGETS_MINUTES = {
    "P1": {"first_response": 15, "resolution": 240},
    "P2": {"first_response": 30, "resolution": 480},
    "P3": {"first_response": 240, "resolution": 4320},
    "P4": {"first_response": 1440, "resolution": 7200},
}

OPEN_STATUSES = ("NEW", "IN_PROGRESS", "WAITING_ON_CUSTOMER", "ESCALATED")
AT_RISK_RATIO = 0.75


def _state(
    created_at: datetime, target_minutes: int, done_at: datetime | None, now: datetime
) -> tuple[str, datetime, int]:
    due = created_at + timedelta(minutes=target_minutes)
    remaining = int((due - now).total_seconds() // 60)
    if done_at is not None:
        return ("met" if done_at <= due else "breached"), due, remaining
    if now > due:
        return "breached", due, remaining
    elapsed = (now - created_at).total_seconds()
    if elapsed >= AT_RISK_RATIO * target_minutes * 60:
        return "at_risk", due, remaining
    return "on_track", due, remaining


def compute_ticket_sla(ticket: dict, now: datetime | None = None) -> dict:
    now = now or now_utc_naive()
    priority = ticket["priority"]
    targets = SLA_TARGETS_MINUTES[priority]
    created_at = ticket["created_at"]
    first_response_at = ticket.get("first_response_at")
    resolved_done = ticket.get("resolved_at") or ticket.get("closed_at")

    response_state, response_due, response_remaining = _state(
        created_at, targets["first_response"], first_response_at, now
    )
    resolution_state, resolution_due, resolution_remaining = _state(
        created_at, targets["resolution"], resolved_done, now
    )
    is_open = ticket["status"] in OPEN_STATUSES
    if is_open:
        if "breached" in (response_state, resolution_state):
            overall = "breached"
        elif "at_risk" in (response_state, resolution_state):
            overall = "at_risk"
        else:
            overall = "on_track"
    else:
        overall = (
            "breached" if "breached" in (response_state, resolution_state) else "met"
        )

    return {
        "response_due": response_due,
        "resolution_due": resolution_due,
        "response_state": response_state,
        "resolution_state": resolution_state,
        "overall_state": overall,
        "response_remaining_minutes": response_remaining,
        "resolution_remaining_minutes": resolution_remaining,
        "is_open": is_open,
    }
