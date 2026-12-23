"""Seed dataset rules, schema constraints and logging hygiene tests."""

import json
from datetime import date, datetime

import pymysql
import pytest

from app import db as app_db
from tests.conftest import db_conn, query_one


def test_schema_constraints_enforced(clean_db):
    conn = db_conn()
    try:
        # CHECK violations surface as OperationalError (3819) in PyMySQL.
        with pytest.raises(pymysql.err.DatabaseError), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO reservations (booking_ref, guest_id, room_id, check_in, check_out,
                    nightly_rate, total_amount, status)
                VALUES ('AST-BAD0001', %s, %s, '2027-01-05', '2027-01-05', 1000, 1120, 'PENDING')
                """,
                (clean_db["guest1"], clean_db["rooms"]["101"]),
            )
        conn.rollback()

        with pytest.raises(pymysql.err.DatabaseError), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO payments (reservation_id, amount, status, idempotency_key)
                VALUES (%s, -5, 'PENDING', 'neg-key')
                """,
                (1,),
            )
        conn.rollback()

        with pytest.raises(pymysql.err.IntegrityError), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO reservations (booking_ref, guest_id, room_id, check_in, check_out,
                    nightly_rate, total_amount, status)
                VALUES ('AST-BAD0002', 999999, %s, '2027-01-05', '2027-01-06', 1000, 1120, 'PENDING')
                """,
                (clean_db["rooms"]["101"],),
            )
        conn.rollback()
    finally:
        conn.close()


def test_schema_types_and_deliberate_index_policy(clean_db):
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COLUMN_TYPE FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'payments' AND COLUMN_NAME = 'amount'
                """
            )
            assert cur.fetchone()["COLUMN_TYPE"].startswith("decimal")

            cur.execute("SHOW INDEX FROM payments")
            payment_indexes = {row["Key_name"] for row in cur.fetchall()}
            # Deliberate (SPEC section 6): no unique index on idempotency_key.
            assert "uq_payments_idempotency_key" not in payment_indexes

            cur.execute("SHOW INDEX FROM reservations")
            reservation_indexes = {row["Key_name"] for row in cur.fetchall()}
            assert "uq_reservations_booking_ref" in reservation_indexes

            cur.execute("SHOW INDEX FROM gateway_transactions")
            gateway_indexes = {row["Key_name"] for row in cur.fetchall()}
            assert "uq_gateway_transactions_gateway_ref" in gateway_indexes
            assert "uq_gateway_idempotency" not in gateway_indexes
    finally:
        conn.close()


def test_session_is_utc_and_read_committed(clean_db):
    row = query_one("SELECT @@session.time_zone AS tz, @@transaction_isolation AS iso")
    assert row["tz"] == "+00:00"
    assert row["iso"] == "READ-COMMITTED"


def test_build_dataset_is_deterministic_and_obeys_rules():
    from db.seed import build_dataset

    ref = date(2026, 12, 22)
    first = build_dataset(
        rooms_count=6,
        guests_count=30,
        reservations_count=240,
        seed=42,
        reference_date=ref,
    )
    second = build_dataset(
        rooms_count=6,
        guests_count=30,
        reservations_count=240,
        seed=42,
        reference_date=ref,
    )
    assert first["reservations"] == second["reservations"]
    assert first["payments"] == second["payments"]
    assert first["refunds"] == second["refunds"]
    assert first["gateway_transactions"] == second["gateway_transactions"]

    assert len(first["rooms"]) == 6
    assert len(first["guests"]) == 30
    assert len(first["reservations"]) == 240
    assert all(g[3].endswith("@example.com") for g in first["guests"])

    payments_by_reservation = {}
    for row in first["payments"]:
        payments_by_reservation.setdefault(row[1], []).append(row)
    for res in first["reservations"]:
        status = res[8]
        success = [
            p for p in payments_by_reservation.get(res[0], []) if p[3] == "SUCCESS"
        ]
        total = res[7]
        if status in ("CONFIRMED", "CHECKED_IN", "CHECKED_OUT"):
            assert sum(p[2] for p in success) == total, res
        if status == "PENDING":
            assert not success, res
        if status == "CANCELLED" and success:
            refund_rows = [r for r in first["refunds"] if r[1] == res[0]]
            assert sum(p[2] for p in success) >= sum(r[3] for r in refund_rows), res

    # Every payment/refund attempt has a matching gateway record.
    gw_charges = {
        (g[2], g[3], g[4], g[5])
        for g in first["gateway_transactions"]
        if g[3] == "CHARGE"
    }
    for p in first["payments"]:
        expected_status = "SUCCESS" if p[3] == "SUCCESS" else "DECLINED"
        assert (p[4], "CHARGE", p[2], expected_status) in gw_charges


def test_small_seeded_database_passes_clean_validation():
    from db.seed import reset_lab_tables, seed_database
    from db.validate_clean_data import validate_database

    conn = app_db.connect()
    try:
        reset_lab_tables(conn)
        seed_database(
            conn,
            rooms_count=8,
            guests_count=40,
            reservations_count=300,
            seed=7,
            reference_date=date(2026, 12, 22),
        )
        passed, results = validate_database(conn, reference_date=date(2026, 12, 22))
    finally:
        conn.close()
    failures = [r["name"] for r in results if not r["passed"]]
    assert passed, f"clean validation failures: {failures}"


def test_log_formatter_only_emits_allowed_fields(tmp_path, monkeypatch):
    from app import logging_setup

    monkeypatch.setenv("LOG_FILE", str(tmp_path / "app.log"))
    logging_setup.configure_logging()
    try:
        logging_setup.log_event(
            "payment_initiated",
            reservation_id=123,
            payment_id=456,
            message="status=SUCCESS",
            email="should.never.appear@example.com",
            phone="+91-0000000000",
        )
        lines = (tmp_path / "app.log").read_text(encoding="utf-8").strip().splitlines()
        record = json.loads(lines[-1])
    finally:
        logging_setup.configure_logging()

    assert record["event"] == "payment_initiated"
    assert record["reservation_id"] == 123
    assert record["payment_id"] == 456
    assert "email" not in record and "phone" not in record
    assert set(record) <= {
        "ts",
        "level",
        "request_id",
        "event",
        "method",
        "path",
        "http_status",
        "duration_ms",
        "reservation_id",
        "payment_id",
        "error_code",
        "message",
    }
    assert record["ts"].endswith("Z")
    datetime.strptime(record["ts"], "%Y-%m-%dT%H:%M:%S.%fZ")


def test_safe_reset_guard():
    from db.seed import is_safe_reset_database

    assert is_safe_reset_database("hotel_lab")
    assert is_safe_reset_database("hotel_lab_demo")
    assert not is_safe_reset_database("hotel_lab_test")
    assert not is_safe_reset_database("production")
    assert not is_safe_reset_database("hotel_lab; DROP TABLE guests")
