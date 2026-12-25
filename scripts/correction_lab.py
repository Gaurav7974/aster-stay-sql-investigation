"""Rehearse one audited correction in the dedicated Aster Stay training database."""

import argparse
from decimal import Decimal

from app import config, db

DATABASE = "hotel_lab_correction"
REFERENCE = "AST-1044990"
TICKET = "COR-001"
REASON = "Restore the tax-inclusive total verified against payment and gateway charge."


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def stage(cur) -> None:
    cur.execute("SELECT COUNT(*) AS n FROM tickets")
    require(cur.fetchone()["n"] == 0, "Use a fresh correction lab with no tickets.")
    cur.execute(
        """UPDATE reservations SET total_amount = 7500.00
           WHERE booking_ref = %s AND id = 44990 AND status = 'CONFIRMED'
             AND total_amount = 8400.00 AND nightly_rate = 2500.00
             AND check_in = '2026-12-27' AND check_out = '2026-12-30'""",
        (REFERENCE,),
    )
    require(cur.rowcount == 1, "Expected the original fixed seed booking.")
    cur.execute(
        """INSERT INTO tickets
           (ticket_ref, title, description, reporter, reservation_id, category, priority, status)
           VALUES (%s, 'Booking total differs from payment', 'Synthetic missing tax exercise',
                   'Lab operator', 44990, 'Billing', 'P2', 'IN_PROGRESS')""",
        (TICKET,),
    )


def correct(cur) -> None:
    cur.execute(
        """SELECT id FROM tickets WHERE ticket_ref = %s AND reservation_id = 44990
           AND status = 'IN_PROGRESS' FOR UPDATE""",
        (TICKET,),
    )
    ticket = cur.fetchone()
    require(ticket is not None, "No open correction ticket. Nothing to apply.")
    cur.execute(
        """SELECT id, total_amount, ROUND(DATEDIFF(check_out, check_in)
                  * nightly_rate * 1.12, 2) AS expected
           FROM reservations WHERE booking_ref = %s AND id = 44990
             AND status = 'CONFIRMED' FOR UPDATE""",
        (REFERENCE,),
    )
    booking = cur.fetchone()
    require(booking is not None, "Booking identity or status changed.")
    old, new = booking["total_amount"], booking["expected"]
    require(old == Decimal("7500.00") and new == Decimal("8400.00"), "Stale amounts.")
    cur.execute(
        """SELECT p.id, p.amount, g.amount AS settled, g.gateway_ref
           FROM payments p LEFT JOIN gateway_transactions g
             ON g.gateway_ref = p.gateway_txn_id AND g.type = 'CHARGE'
             AND g.idempotency_key = p.idempotency_key AND g.status = 'SUCCESS'
           WHERE p.reservation_id = %s AND p.status = 'SUCCESS' FOR UPDATE""",
        (booking["id"],),
    )
    rows = cur.fetchall()
    require(len(rows) == 1, "Expected one successful payment.")
    payment = rows[0]
    require(payment["amount"] == payment["settled"] == new, "Settlement mismatch.")
    cur.execute(
        "SELECT id FROM refunds WHERE reservation_id = %s FOR UPDATE", (booking["id"],)
    )
    require(not cur.fetchall(), "Unexpected refund.")
    cur.execute(
        """UPDATE reservations SET total_amount = %s
           WHERE id = %s AND status = 'CONFIRMED' AND total_amount = %s""",
        (new, booking["id"], old),
    )
    require(cur.rowcount == 1, "Expected exactly one corrected booking.")
    cur.execute(
        """INSERT INTO data_corrections
           (ticket_id, table_name, record_id, before_json, after_json, reason, performed_by)
           VALUES (%s, 'reservations', %s, JSON_OBJECT('total_amount', %s),
                   JSON_OBJECT('total_amount', %s), %s, CURRENT_USER())""",
        (ticket["id"], booking["id"], old, new, REASON),
    )
    cur.execute(
        """UPDATE tickets SET status = 'RESOLVED', first_response_at = UTC_TIMESTAMP(),
                  resolved_at = UTC_TIMESTAMP(), root_cause = 'Tax omitted in lab fixture',
                  resolution = %s WHERE id = %s AND status = 'IN_PROGRESS'""",
        (REASON, ticket["id"]),
    )
    require(cur.rowcount == 1, "Ticket changed.")
    print("Matched payment", payment["id"], payment["gateway_ref"], old, "->", new)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "rehearse", "apply"))
    action = parser.parse_args().action
    require(
        config.db_config()["database"] == DATABASE,
        "Dedicated correction database required.",
    )
    with db.connect() as conn, conn.cursor() as cur:
        conn.begin()
        try:
            if action == "stage":
                stage(cur)
            else:
                correct(cur)
            if action == "rehearse":
                conn.rollback()
                print("Rehearsal rolled back.")
            else:
                conn.commit()
                print(action, "committed.")
        except Exception:
            conn.rollback()
            raise


if __name__ == "__main__":
    main()
