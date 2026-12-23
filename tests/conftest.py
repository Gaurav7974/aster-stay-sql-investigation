"""Shared pytest fixtures.

All tests run against the isolated ``hotel_lab_test`` database and reseed a
tiny fixture dataset before every test, so tests never touch ``hotel_lab``
and never auto-drop anything.
"""

import os
from decimal import Decimal

import pytest

# Must be set before importing app modules (config loads .env on import).
os.environ["DB_NAME"] = os.environ.get("TEST_DB_NAME", "hotel_lab_test")
os.environ.setdefault("APP_MODE", "lab")
os.environ.pop("GATEWAY_MODE", None)
os.environ.pop("GATEWAY_DELAY_MS", None)

from app import db as app_db  # noqa: E402
from app.main import app  # noqa: E402
from db.init import init_database  # noqa: E402
from db.seed import reset_lab_tables  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _test_database():
    init_database(os.environ["DB_NAME"])
    yield


def _insert_fixtures(conn) -> dict:
    """Minimal predictable data: 2 guests, 3 rooms (ids captured, not assumed)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO guests (first_name, last_name, email, phone, created_at)
            VALUES (%s, %s, %s, %s, UTC_TIMESTAMP())
            """,
            ("Asha", "Patil", "asha.patil@example.com", "+91-9000000001"),
        )
        guest1 = cur.lastrowid
        cur.execute(
            """
            INSERT INTO guests (first_name, last_name, email, phone, created_at)
            VALUES (%s, %s, %s, %s, UTC_TIMESTAMP())
            """,
            ("Rahul", "Deshmukh", "rahul.deshmukh@example.com", "+91-9000000002"),
        )
        guest2 = cur.lastrowid
        rooms = {}
        for number, rate in (
            ("101", "2500.00"),
            ("102", "3800.00"),
            ("103", "5200.00"),
        ):
            cur.execute(
                """
                INSERT INTO rooms (room_number, room_type, nightly_rate)
                VALUES (%s, 'Standard', %s)
                """,
                (number, rate),
            )
            rooms[number] = cur.lastrowid
    conn.commit()
    return {"guest1": guest1, "guest2": guest2, "rooms": rooms}


@pytest.fixture(autouse=True)
def clean_db():
    conn = app_db.connect()
    try:
        reset_lab_tables(conn)
        data = _insert_fixtures(conn)
    finally:
        conn.close()
    return data


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def insert_reservation(
    conn,
    *,
    guest_id,
    room_id,
    check_in,
    check_out,
    status="PENDING",
    nightly_rate="2500.00",
    total_amount=None,
    booking_ref="AST-TEST0001",
    cancelled_at=None,
):
    from app.services import pricing

    if total_amount is None:
        nights = (check_out - check_in).days
        total_amount = pricing.calculate_total(nights, Decimal(nightly_rate))
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO reservations
                (booking_ref, guest_id, room_id, check_in, check_out, nightly_rate,
                 total_amount, status, created_at, updated_at, cancelled_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, UTC_TIMESTAMP(), UTC_TIMESTAMP(), %s)
            """,
            (
                booking_ref,
                guest_id,
                room_id,
                check_in,
                check_out,
                nightly_rate,
                total_amount,
                status,
                cancelled_at,
            ),
        )
        reservation_id = cur.lastrowid
    conn.commit()
    return reservation_id


def insert_payment(
    conn,
    reservation_id,
    *,
    amount,
    status="SUCCESS",
    key="test-pay-key",
    gateway_txn_id="GW-TEST0001",
    paid_at=None,
    created_at=None,
):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO payments
                (reservation_id, amount, status, idempotency_key, gateway_txn_id, created_at, paid_at)
            VALUES (%s, %s, %s, %s, %s, COALESCE(%s, UTC_TIMESTAMP()), %s)
            """,
            (reservation_id, amount, status, key, gateway_txn_id, created_at, paid_at),
        )
        payment_id = cur.lastrowid
    conn.commit()
    return payment_id


def db_conn():
    return app_db.connect()


def query_one(sql, params=()):
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()
    finally:
        conn.close()


def query_all(sql, params=()):
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, params=()):
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row_id = cur.lastrowid
        conn.commit()
        return row_id
    finally:
        conn.close()
