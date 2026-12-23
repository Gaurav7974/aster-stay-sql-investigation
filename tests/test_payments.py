"""Payment idempotency, concurrency, timeout/verify and decline tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.errors import AppError
from app.services import payments as payment_service
from app.services import reservations as reservation_service
from tests.conftest import db_conn, insert_reservation, query_all, query_one


@pytest.fixture()
def pending_booking(clean_db):
    check_in = date.today() + timedelta(days=30)
    created = reservation_service.create_reservation(
        clean_db["guest1"],
        clean_db["rooms"]["101"],
        check_in,
        check_in + timedelta(days=2),
    )
    return created


def _gateway_charge_count(key=None):
    if key:
        row = query_one(
            "SELECT COUNT(*) AS n FROM gateway_transactions WHERE type = 'CHARGE' AND idempotency_key = %s",
            (key,),
        )
    else:
        row = query_one(
            "SELECT COUNT(*) AS n FROM gateway_transactions WHERE type = 'CHARGE'"
        )
    return row["n"]


def test_successful_payment_confirms_and_charges_once(pending_booking):
    result = payment_service.pay_reservation(pending_booking["id"], "pay-key-1")
    assert result["payment"]["status"] == "SUCCESS"
    assert result["payment"]["paid_at"] is not None
    assert result["reservation"]["status"] == "CONFIRMED"
    assert _gateway_charge_count("pay-key-1") == 1


def test_same_idempotency_key_twice_returns_same_result(pending_booking):
    first = payment_service.pay_reservation(pending_booking["id"], "pay-key-dup")
    second = payment_service.pay_reservation(pending_booking["id"], "pay-key-dup")
    assert second["payment"]["id"] == first["payment"]["id"]
    assert second["payment"]["gateway_txn_id"] == first["payment"]["gateway_txn_id"]
    assert _gateway_charge_count("pay-key-dup") == 1
    assert query_one("SELECT COUNT(*) AS n FROM payments")["n"] == 1


def test_missing_and_invalid_idempotency_key(pending_booking):
    for bad in (None, "", "   ", "has space", "x" * 129):
        with pytest.raises(AppError) as err:
            payment_service.pay_reservation(pending_booking["id"], bad)
        assert err.value.status_code == 400


def test_second_payment_with_new_key_rejected_after_success(pending_booking):
    payment_service.pay_reservation(pending_booking["id"], "pay-key-first")
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(pending_booking["id"], "pay-key-second")
    assert err.value.status_code == 409
    assert _gateway_charge_count() == 1


def test_key_reused_for_another_reservation_rejected(clean_db, pending_booking):
    check_in = date.today() + timedelta(days=40)
    other = reservation_service.create_reservation(
        clean_db["guest2"],
        clean_db["rooms"]["102"],
        check_in,
        check_in + timedelta(days=1),
    )
    payment_service.pay_reservation(pending_booking["id"], "shared-key")
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(other["id"], "shared-key")
    assert err.value.code == "IDEMPOTENCY_KEY_REUSED"


def test_two_simultaneous_payments_produce_one_charge(pending_booking, monkeypatch):
    monkeypatch.setenv("GATEWAY_MODE", "success")
    monkeypatch.setenv("GATEWAY_DELAY_MS", "400")

    def attempt(key):
        try:
            result = payment_service.pay_reservation(pending_booking["id"], key)
            return ("ok", result["payment"]["id"])
        except AppError as exc:
            return (exc.code, None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(attempt, "race-key-a"),
            pool.submit(attempt, "race-key-b"),
        ]
        results = [f.result() for f in futures]

    outcomes = sorted(r[0] for r in results)
    assert outcomes[1] == "ok"
    assert outcomes[0] in ("PAYMENT_IN_PROGRESS", "ALREADY_PAID")
    assert _gateway_charge_count() == 1
    assert query_one("SELECT COUNT(*) AS n FROM payments")["n"] == 1
    assert (
        query_one(
            "SELECT status FROM reservations WHERE id = %s", (pending_booking["id"],)
        )["status"]
        == "CONFIRMED"
    )


def test_declined_payment_then_retry_with_new_key(pending_booking, monkeypatch):
    monkeypatch.setenv("GATEWAY_MODE", "decline")
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(pending_booking["id"], "decline-key")
    assert err.value.status_code == 409

    row = query_one("SELECT status, gateway_txn_id FROM payments")
    assert row["status"] == "FAILED" and row["gateway_txn_id"]
    assert (
        query_one(
            "SELECT status FROM reservations WHERE id = %s", (pending_booking["id"],)
        )["status"]
        == "PENDING"
    )

    # Replaying the declined key returns the same decline, no new charge.
    with pytest.raises(AppError):
        payment_service.pay_reservation(pending_booking["id"], "decline-key")
    assert _gateway_charge_count("decline-key") == 1

    monkeypatch.setenv("GATEWAY_MODE", "success")
    result = payment_service.pay_reservation(pending_booking["id"], "retry-key")
    assert result["payment"]["status"] == "SUCCESS"
    assert result["reservation"]["status"] == "CONFIRMED"


def test_gateway_timeout_leaves_unknown_then_verify_confirms(
    pending_booking, monkeypatch
):
    monkeypatch.setenv("GATEWAY_MODE", "timeout_after_charge")
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(pending_booking["id"], "timeout-key")
    assert err.value.status_code == 504
    assert err.value.code == "GATEWAY_TIMEOUT"

    payment = query_one("SELECT id, status FROM payments")
    assert payment["status"] == "UNKNOWN"
    assert (
        query_one(
            "SELECT status FROM reservations WHERE id = %s", (pending_booking["id"],)
        )["status"]
        == "PENDING"
    )
    # The gateway did record the charge even though the response was lost.
    assert _gateway_charge_count("timeout-key") == 1

    # No blind retry: new key blocked, same key replays the timeout.
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(pending_booking["id"], "brand-new-key")
    assert err.value.status_code == 409
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(pending_booking["id"], "timeout-key")
    assert err.value.status_code == 504
    assert _gateway_charge_count() == 1

    monkeypatch.setenv("GATEWAY_MODE", "success")
    verified = payment_service.verify_payment(payment["id"])
    assert verified["payment"]["status"] == "SUCCESS"
    assert verified["payment"]["paid_at"] is not None
    assert verified["reservation"]["status"] == "CONFIRMED"

    # Verifying again is a harmless no-op returning the final state.
    again = payment_service.verify_payment(payment["id"])
    assert again["payment"]["status"] == "SUCCESS"
    assert _gateway_charge_count("timeout-key") == 1


def test_verify_unknown_with_no_gateway_record_marks_failed(clean_db):
    conn = db_conn()
    try:
        reservation_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["101"],
            check_in=date(2027, 9, 1),
            check_out=date(2027, 9, 2),
            booking_ref="AST-VERIF01",
        )
        from tests.conftest import execute

        payment_id = execute(
            """
            INSERT INTO payments (reservation_id, amount, status, idempotency_key, created_at)
            VALUES (%s, 2800.00, 'UNKNOWN', 'no-gateway-key', UTC_TIMESTAMP())
            """,
            (reservation_id,),
        )
    finally:
        conn.close()

    verified = payment_service.verify_payment(payment_id)
    assert verified["payment"]["status"] == "FAILED"
    assert verified["reservation"]["status"] == "PENDING"


def test_pay_not_found_and_not_payable(clean_db):
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(999999, "some-key")
    assert err.value.status_code == 404

    conn = db_conn()
    try:
        confirmed_id = insert_reservation(
            conn,
            guest_id=clean_db["guest1"],
            room_id=clean_db["rooms"]["101"],
            check_in=date(2027, 9, 10),
            check_out=date(2027, 9, 11),
            status="CONFIRMED",
            booking_ref="AST-NOPAY01",
        )
    finally:
        conn.close()
    with pytest.raises(AppError) as err:
        payment_service.pay_reservation(confirmed_id, "some-key")
    assert err.value.code == "RESERVATION_NOT_PAYABLE"

    with pytest.raises(AppError) as err:
        payment_service.verify_payment(999999)
    assert err.value.status_code == 404


def test_payment_amount_matches_total(pending_booking):
    result = payment_service.pay_reservation(pending_booking["id"], "amount-key")
    assert (
        result["payment"]["amount"]
        == pending_booking["total_amount"]
        == Decimal("5600.00")
    )
    assert query_all("SELECT amount, status FROM gateway_transactions") == [
        {"amount": Decimal("5600.00"), "status": "SUCCESS"}
    ]
