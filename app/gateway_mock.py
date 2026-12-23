"""Settlement records use an independent connection/commit, like a real gateway."""

import time
import uuid
from decimal import Decimal

from . import config, db
from .services.pricing import money


class GatewayTimeout(Exception):
    def __init__(self, gateway_ref: str):
        super().__init__("Gateway timed out after recording the transaction")
        self.gateway_ref = gateway_ref


def _new_ref() -> str:
    return "GW-" + uuid.uuid4().hex[:16].upper()


def _find_existing(conn, idempotency_key: str, txn_type: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT gateway_ref, idempotency_key, type, amount, status, created_at
            FROM gateway_transactions
            WHERE idempotency_key = %s AND type = %s
            ORDER BY id LIMIT 1
            """,
            (idempotency_key, txn_type),
        )
        return cur.fetchone()


def _record(
    txn_type: str, idempotency_key: str, amount, *, timeout_after_charge: bool = False
) -> dict:
    mode = config.gateway_mode()
    amount = money(Decimal(amount))
    conn = db.connect()
    try:
        existing = _find_existing(conn, idempotency_key, txn_type)
        if existing is not None:
            conn.rollback()
            return existing
        delay = config.gateway_delay_ms()
        if delay:
            time.sleep(delay / 1000.0)
        status = "DECLINED" if mode == "decline" else "SUCCESS"
        gateway_ref = _new_ref()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO gateway_transactions
                    (gateway_ref, idempotency_key, type, amount, status, created_at)
                VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP())
                """,
                (gateway_ref, idempotency_key, txn_type, amount, status),
            )
        conn.commit()
        if (
            timeout_after_charge
            and txn_type == "CHARGE"
            and mode == "timeout_after_charge"
        ):
            raise GatewayTimeout(gateway_ref)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT gateway_ref, idempotency_key, type, amount, status, created_at
                FROM gateway_transactions WHERE gateway_ref = %s
                """,
                (gateway_ref,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def charge(idempotency_key: str, amount) -> dict:
    return _record("CHARGE", idempotency_key, amount, timeout_after_charge=True)


def refund(idempotency_key: str, amount) -> dict:
    # timeout_after_charge models a lost charge response; refunds still complete.
    return _record("REFUND", idempotency_key, amount)


def lookup_charge(idempotency_key: str) -> dict | None:
    conn = db.connect()
    try:
        existing = _find_existing(conn, idempotency_key, "CHARGE")
        conn.rollback()
        return existing
    finally:
        conn.close()
