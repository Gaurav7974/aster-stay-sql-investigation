"""HTTP API contract tests: status codes, error shape, request ids, demo mode."""

from datetime import date, timedelta

from app.services import reservations as reservation_service


def _guest_payload(**overrides):
    payload = {
        "first_name": "Meera",
        "last_name": "Kulkarni",
        "email": "meera.kulkarni@example.com",
        "phone": "+91-9812345678",
    }
    payload.update(overrides)
    return payload


def test_health_ok_and_request_id_echo(client):
    resp = client.get("/health", headers={"X-Request-ID": "trace-123"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.headers["x-request-id"] == "trace-123"


def test_error_shape_and_generated_request_id(client):
    resp = client.get("/api/reservations/999999")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "RESERVATION_NOT_FOUND"
    assert body["request_id"] == resp.headers["x-request-id"]
    assert len(body["request_id"]) >= 8


def test_validation_errors_are_400_not_422(client):
    # Missing required field.
    resp = client.post("/api/guests", json={"first_name": "Only"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"

    # Invalid email caught by the service layer.
    resp = client.post("/api/guests", json=_guest_payload(email="not-an-email"))
    assert resp.status_code == 400

    # Wrong JSON type.
    resp = client.post("/api/guests", json=_guest_payload(first_name=123))
    assert resp.status_code == 400


def test_unknown_route_is_json_404_for_api_and_html_for_pages(client):
    api_resp = client.get("/api/does-not-exist")
    assert api_resp.status_code == 404
    assert api_resp.json()["error"]["code"] == "NOT_FOUND"

    page_resp = client.get("/no-such-page")
    assert page_resp.status_code == 404
    assert "text/html" in page_resp.headers["content-type"]


def test_full_booking_flow_via_api(client, clean_db):
    guest = client.post("/api/guests", json=_guest_payload())
    assert guest.status_code == 201
    guest_id = guest.json()["id"]

    check_in = (date.today() + timedelta(days=14)).isoformat()
    check_out = (date.today() + timedelta(days=16)).isoformat()
    room_id = clean_db["rooms"]["101"]

    availability = client.get(
        "/api/rooms/availability", params={"check_in": check_in, "check_out": check_out}
    )
    assert availability.status_code == 200
    assert room_id in {r["id"] for r in availability.json()["rooms"]}

    created = client.post(
        "/api/reservations",
        json={
            "guest_id": guest_id,
            "room_id": room_id,
            "check_in": check_in,
            "check_out": check_out,
        },
    )
    assert created.status_code == 201
    reservation = created.json()
    assert reservation["status"] == "PENDING"
    assert reservation["total_amount"] == "5600.00"

    conflict = client.post(
        "/api/reservations",
        json={
            "guest_id": guest_id,
            "room_id": room_id,
            "check_in": check_in,
            "check_out": check_out,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "ROOM_UNAVAILABLE"

    # Payment requires the header.
    missing = client.post(f"/api/reservations/{reservation['id']}/payments")
    assert missing.status_code == 400

    paid = client.post(
        f"/api/reservations/{reservation['id']}/payments",
        headers={"Idempotency-Key": "api-pay-1"},
    )
    assert paid.status_code == 200
    assert paid.json()["payment"]["status"] == "SUCCESS"
    assert paid.json()["reservation"]["status"] == "CONFIRMED"

    checkin = client.post(f"/api/reservations/{reservation['id']}/check-in")
    assert checkin.status_code == 200
    assert checkin.json()["status"] == "CHECKED_IN"

    # Checked-in bookings cannot be cancelled.
    cancel = client.post(f"/api/reservations/{reservation['id']}/cancel")
    assert cancel.status_code == 409

    checkout = client.post(f"/api/reservations/{reservation['id']}/check-out")
    assert checkout.status_code == 200
    assert checkout.json()["status"] == "CHECKED_OUT"


def test_cancel_via_api_and_double_cancel(client, clean_db):
    check_in = date.today() + timedelta(days=20)
    created = reservation_service.create_reservation(
        clean_db["guest1"],
        clean_db["rooms"]["101"],
        check_in,
        check_in + timedelta(days=2),
    )
    resp = client.post(f"/api/reservations/{created['id']}/cancel")
    assert resp.status_code == 200
    assert resp.json()["reservation"]["status"] == "CANCELLED"
    assert resp.json()["refund"] is None  # unpaid pending booking

    again = client.post(f"/api/reservations/{created['id']}/cancel")
    assert again.status_code == 409


def test_availability_and_search_validation(client):
    assert client.get("/api/rooms/availability").status_code == 400
    bad = client.get(
        "/api/rooms/availability",
        params={"check_in": "2027-01-10", "check_out": "2027-01-10"},
    )
    assert bad.status_code == 400

    assert client.get("/api/reservations", params={"page_size": 101}).status_code == 400
    assert client.get("/api/reservations", params={"page": 0}).status_code == 400
    assert client.get("/api/reports/daily-revenue").status_code == 400
    assert (
        client.get(
            "/api/reports/daily-revenue", params={"date": "22-12-2026"}
        ).status_code
        == 400
    )


def test_tickets_api_flow(client, clean_db):
    created = client.post(
        "/api/tickets",
        json={
            "title": "Guest reports double charge",
            "description": "Guest says the card was charged twice for one booking.",
            "reporter": "Front desk",
            "category": "Payments",
            "priority": "P2",
            "reservation_id": None,
        },
    )
    assert created.status_code == 201
    ticket = created.json()
    assert ticket["status"] == "NEW"
    assert ticket["sla"]["overall_state"] == "on_track"

    listed = client.get("/api/tickets", params={"priority": "P2"})
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    event = client.post(
        f"/api/tickets/{ticket['id']}/events",
        json={"author": "Support", "note": "Investigating with finance."},
    )
    assert event.status_code == 201
    assert event.json()["first_response_at"] is not None

    updated = client.patch(
        f"/api/tickets/{ticket['id']}", json={"status": "RESOLVED", "priority": "P3"}
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "RESOLVED"
    assert updated.json()["resolved_at"] is not None

    assert client.get("/api/tickets/999999").status_code == 404
    bad_status = client.patch(f"/api/tickets/{ticket['id']}", json={"status": "NOPE"})
    assert bad_status.status_code == 400


def test_demo_mode_blocks_writes(client, monkeypatch):
    monkeypatch.setenv("APP_MODE", "demo")
    assert client.get("/health").status_code == 200
    assert client.get("/reservations").status_code == 200

    resp = client.post("/api/guests", json=_guest_payload())
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "DEMO_READ_ONLY"

    page_post = client.post("/reservations/new", data={})
    assert page_post.status_code == 403
