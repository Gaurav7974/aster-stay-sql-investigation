"""Reservation creation, availability boundaries, concurrency and transitions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.errors import AppError
from app.services import reservations as reservation_service
from tests.conftest import db_conn, insert_reservation, query_one


def _attempt_create(clean_db, room_number, check_in, check_out):
    room_id = clean_db["rooms"][room_number]
    try:
        created = reservation_service.create_reservation(
            clean_db["guest1"], room_id, check_in, check_out
        )
        return ("ok", created["id"])
    except AppError as exc:
        return (exc.code, None)


def test_create_reservation_pending_with_copied_rate_and_tax(clean_db):
    check_in = date(2027, 3, 1)
    created = reservation_service.create_reservation(
        clean_db["guest1"],
        clean_db["rooms"]["101"],
        check_in,
        check_in + timedelta(days=2),
    )
    assert created["status"] == "PENDING"
    assert created["nightly_rate"] == Decimal("2500.00")
    assert created["total_amount"] == Decimal("5600.00")  # 2 * 2500 * 1.12
    assert created["booking_ref"].startswith("AST-")


def test_invalid_dates_and_missing_records(clean_db):
    room_id = clean_db["rooms"]["101"]
    with pytest.raises(AppError) as err:
        reservation_service.create_reservation(
            clean_db["guest1"], room_id, date(2027, 3, 10), date(2027, 3, 10)
        )
    assert err.value.status_code == 400

    with pytest.raises(AppError) as err:
        reservation_service.create_reservation(
            clean_db["guest1"], 999999, date(2027, 3, 1), date(2027, 3, 2)
        )
    assert err.value.status_code == 404

    with pytest.raises(AppError) as err:
        reservation_service.create_reservation(
            999999, room_id, date(2027, 3, 1), date(2027, 3, 2)
        )
    assert err.value.status_code == 404


def test_back_to_back_allowed_and_overlap_rejected(clean_db):
    room_id = clean_db["rooms"]["101"]
    conn = db_conn()
    try:
        insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=room_id,
            check_in=date(2027, 3, 10),
            check_out=date(2027, 3, 12),
            status="CONFIRMED",
            booking_ref="AST-BASE001",
        )
    finally:
        conn.close()

    # Check in on the day the previous guest checks out, and vice versa.
    after = reservation_service.create_reservation(
        clean_db["guest2"], room_id, date(2027, 3, 12), date(2027, 3, 13)
    )
    before = reservation_service.create_reservation(
        clean_db["guest2"], room_id, date(2027, 3, 9), date(2027, 3, 10)
    )
    assert after["id"] != before["id"]

    for overlapping in (
        (date(2027, 3, 9), date(2027, 3, 11)),
        (date(2027, 3, 11), date(2027, 3, 13)),
        (date(2027, 3, 10), date(2027, 3, 12)),
        (date(2027, 3, 11), date(2027, 3, 12)),
    ):
        with pytest.raises(AppError) as err:
            reservation_service.create_reservation(
                clean_db["guest1"], room_id, *overlapping
            )
        assert err.value.code == "ROOM_UNAVAILABLE"


def test_cancelled_and_checked_out_stays_do_not_block(clean_db):
    room_id = clean_db["rooms"]["102"]
    conn = db_conn()
    try:
        insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=room_id,
            check_in=date(2027, 4, 1),
            check_out=date(2027, 4, 3),
            status="CANCELLED",
            booking_ref="AST-CANC001",
            cancelled_at="2027-03-01 10:00:00",
        )
        insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=room_id,
            check_in=date(2027, 4, 3),
            check_out=date(2027, 4, 5),
            status="CHECKED_OUT",
            booking_ref="AST-OUT0001",
        )
    finally:
        conn.close()

    created = reservation_service.create_reservation(
        clean_db["guest2"], room_id, date(2027, 4, 1), date(2027, 4, 5)
    )
    assert created["status"] == "PENDING"


def test_two_simultaneous_bookings_only_one_succeeds(clean_db):
    check_in, check_out = date(2027, 5, 1), date(2027, 5, 4)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_attempt_create, clean_db, "101", check_in, check_out)
            for _ in range(2)
        ]
        results = [f.result() for f in futures]
    outcomes = sorted(result[0] for result in results)
    assert outcomes == ["ROOM_UNAVAILABLE", "ok"]
    row = query_one(
        "SELECT COUNT(*) AS n FROM reservations WHERE room_id = %s",
        (clean_db["rooms"]["101"],),
    )
    assert row["n"] == 1


def test_invalid_status_transitions_rejected(clean_db):
    conn = db_conn()
    try:
        pending_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["101"],
            check_in=date(2027, 6, 1),
            check_out=date(2027, 6, 2),
            booking_ref="AST-PEND001",
        )
        confirmed_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["102"],
            check_in=date(2027, 6, 1),
            check_out=date(2027, 6, 2),
            status="CONFIRMED",
            booking_ref="AST-CONF001",
        )
    finally:
        conn.close()

    with pytest.raises(AppError) as err:
        reservation_service.transition_reservation(pending_id, "CHECKED_IN")
    assert err.value.status_code == 409

    with pytest.raises(AppError):
        reservation_service.transition_reservation(confirmed_id, "CHECKED_OUT")

    with pytest.raises(AppError) as err:
        reservation_service.transition_reservation(999999, "CHECKED_IN")
    assert err.value.status_code == 404

    # Happy path still works.
    reservation_service.transition_reservation(confirmed_id, "CHECKED_IN")
    done = reservation_service.transition_reservation(confirmed_id, "CHECKED_OUT")
    assert done["status"] == "CHECKED_OUT"
    with pytest.raises(AppError):
        reservation_service.transition_reservation(confirmed_id, "CHECKED_IN")


def test_search_filters_and_pagination(clean_db):
    conn = db_conn()
    try:
        insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["101"],
            check_in=date(2027, 7, 1),
            check_out=date(2027, 7, 2),
            booking_ref="AST-SRCH001",
        )
        insert_reservation(
            conn,
            guest_id=clean_db["guest2"],
            room_id=clean_db["rooms"]["102"],
            check_in=date(2027, 7, 5),
            check_out=date(2027, 7, 6),
            status="CONFIRMED",
            booking_ref="AST-SRCH002",
        )
        insert_reservation(
            conn,
            guest_id=clean_db["guest2"],
            room_id=clean_db["rooms"]["103"],
            check_in=date(2027, 8, 1),
            check_out=date(2027, 8, 2),
            booking_ref="AST-SRCH003",
        )
    finally:
        conn.close()

    by_ref = reservation_service.search_reservations(ref="SRCH002")
    assert by_ref["total"] == 1
    assert by_ref["items"][0]["booking_ref"] == "AST-SRCH002"

    by_phone = reservation_service.search_reservations(phone="9000000001")
    assert by_phone["total"] == 1

    by_name = reservation_service.search_reservations(last_name="deshmukh")
    assert by_name["total"] == 2

    ranged = reservation_service.search_reservations(
        from_date=date(2027, 7, 1), to_date=date(2027, 7, 31)
    )
    assert ranged["total"] == 2

    page1 = reservation_service.search_reservations(page=1, page_size=2)
    page2 = reservation_service.search_reservations(page=2, page_size=2)
    assert page1["total"] == 3 and page1["total_pages"] == 2
    assert len(page1["items"]) == 2 and len(page2["items"]) == 1
    assert {r["id"] for r in page1["items"]}.isdisjoint(
        {r["id"] for r in page2["items"]}
    )

    with pytest.raises(AppError) as err:
        reservation_service.search_reservations(page_size=101)
    assert err.value.status_code == 400
    with pytest.raises(AppError):
        reservation_service.search_reservations(
            from_date=date(2027, 8, 1), to_date=date(2027, 7, 1)
        )
