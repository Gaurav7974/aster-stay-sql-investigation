"""Server-rendered page tests: every route renders, main flows work in HTML forms."""

import re
from datetime import date, timedelta
from urllib.parse import urlparse


def test_all_pages_render(client):
    today = date.today()
    paths = [
        "/",
        "/reservations",
        f"/reservations?last_name=Patil&from={today.isoformat()}",
        "/reservations/new",
        "/tickets",
        "/tickets/new",
        f"/reports/daily-revenue?date={today.isoformat()}",
        "/static/style.css",
        "/static/favicon.svg",
    ]
    for path in paths:
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert resp.headers["x-request-id"]


def test_dashboard_shows_synthetic_disclosure(client):
    resp = client.get("/")
    assert "synthetic" in resp.text.lower()
    assert "Today's arrivals" in resp.text


def test_create_booking_via_form_then_pay_and_cancel(client):
    check_in = (date.today() + timedelta(days=21)).isoformat()
    check_out = (date.today() + timedelta(days=23)).isoformat()
    resp = client.post(
        "/reservations/new",
        data={
            "first_name": "Form",
            "last_name": "Guest",
            "email": "form.guest@example.com",
            "phone": "+91-9000011111",
            "check_in": check_in,
            "check_out": check_out,
            "room_id": "",  # filled below from the rendered form
        },
        follow_redirects=False,
    )
    # Without a room the form must show a validation error, not create anything.
    assert resp.status_code == 400
    assert "Select a room" in resp.text

    form_page = client.get(
        "/reservations/new", params={"check_in": check_in, "check_out": check_out}
    )
    assert form_page.status_code == 200

    match = re.search(r'<option value="(\d+)"', form_page.text)
    assert match, "available room options should be rendered"
    room_id = match.group(1)

    created = client.post(
        "/reservations/new",
        data={
            "first_name": "Form",
            "last_name": "Guest",
            "email": "form.guest@example.com",
            "phone": "+91-9000011111",
            "check_in": check_in,
            "check_out": check_out,
            "room_id": room_id,
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    location = created.headers["location"]
    assert location.startswith("/reservations/")

    detail = client.get(location)
    assert detail.status_code == 200
    assert "Pending" in detail.text

    reservation_id = urlparse(location).path.rsplit("/", 1)[-1]
    paid = client.post(
        f"/reservations/{reservation_id}/pay",
        data={"idempotency_key": "form-pay-key-1"},
        follow_redirects=False,
    )
    assert paid.status_code == 303
    assert "notice=paid" in paid.headers["location"]

    confirmed = client.get(f"/reservations/{reservation_id}")
    assert "Confirmed" in confirmed.text
    assert "Success" in confirmed.text


def test_ticket_pages_flow(client):
    created = client.post(
        "/tickets/new",
        data={
            "title": "Wi-Fi complaint",
            "description": "Guest cannot connect in room 101.",
            "reporter": "Front desk",
            "category": "Facilities",
            "priority": "P4",
            "reservation_id": "",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303

    ticket_id = urlparse(created.headers["location"]).path.rsplit("/", 1)[-1]
    detail = client.get(f"/tickets/{ticket_id}")
    assert detail.status_code == 200
    assert "Wi-Fi complaint" in detail.text

    noted = client.post(
        f"/tickets/{ticket_id}/events",
        data={"author": "Support", "note": "Router restarted."},
        follow_redirects=False,
    )
    assert noted.status_code == 303
    assert "Router restarted." in client.get(f"/tickets/{ticket_id}").text


def test_revenue_page_and_error_page(client):
    today = date.today().isoformat()
    resp = client.get("/reports/daily-revenue", params={"date": today})
    assert resp.status_code == 200
    assert "Net revenue" in resp.text

    bad = client.get("/reports/daily-revenue", params={"date": "not-a-date"})
    assert bad.status_code == 400
    assert "Request ID" in bad.text
