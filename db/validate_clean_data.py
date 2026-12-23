"""Rule checks for clean seed data (SPEC.md sections 5 and 9).

Run:  python -m db.validate_clean_data
Exit code 0 means every check found zero violating rows.

Gateway matching checks are compared in Python with counters so validation does
not need indexes on idempotency_key (the schema deliberately has none).
"""

import argparse
import sys
from collections import Counter
from datetime import date, datetime
from datetime import time as dt_time

from app import config, db
from app.services import pricing

# Each entry: (name, description, sql).
# Queries return a single count `n`; the expected value is always 0.
SQL_CHECKS = [
    (
        "reservation_pricing",
        "total_amount equals round(nights * nightly_rate * 1.12, 2)",
        """
        SELECT COUNT(*) AS n FROM reservations
        WHERE total_amount <> ROUND(DATEDIFF(check_out, check_in) * nightly_rate * 1.12, 2)
           OR DATEDIFF(check_out, check_in) <= 0
        """,
    ),
    (
        "active_overlap",
        "no overlapping PENDING/CONFIRMED/CHECKED_IN stays for the same room",
        """
        SELECT COUNT(*) AS n
        FROM reservations a
        JOIN reservations b
          ON a.room_id = b.room_id
         AND a.id < b.id
         AND a.status IN ('PENDING', 'CONFIRMED', 'CHECKED_IN')
         AND b.status IN ('PENDING', 'CONFIRMED', 'CHECKED_IN')
         AND a.check_in < b.check_out
         AND a.check_out > b.check_in
        """,
    ),
    (
        "confirmed_paid_in_full",
        "CONFIRMED/CHECKED_IN/CHECKED_OUT have SUCCESS payments summing to total_amount",
        """
        SELECT COUNT(*) AS n
        FROM reservations r
        WHERE r.status IN ('CONFIRMED', 'CHECKED_IN', 'CHECKED_OUT')
          AND (
            COALESCE((SELECT SUM(p.amount) FROM payments p
                      WHERE p.reservation_id = r.id AND p.status = 'SUCCESS'), 0) <> r.total_amount
            OR NOT EXISTS (SELECT 1 FROM payments p
                           WHERE p.reservation_id = r.id AND p.status = 'SUCCESS')
          )
        """,
    ),
    (
        "pending_unpaid",
        "PENDING reservations have no SUCCESS payment",
        """
        SELECT COUNT(*) AS n
        FROM reservations r
        WHERE r.status = 'PENDING'
          AND EXISTS (SELECT 1 FROM payments p
                      WHERE p.reservation_id = r.id AND p.status = 'SUCCESS')
        """,
    ),
    (
        "refunds_within_payments",
        "total PENDING/SUCCESS refunds never exceed total SUCCESS payments per reservation",
        """
        SELECT COUNT(*) AS n FROM (
          SELECT r.id,
                 COALESCE((SELECT SUM(p.amount) FROM payments p
                           WHERE p.reservation_id = r.id AND p.status = 'SUCCESS'), 0) AS paid,
                 COALESCE((SELECT SUM(rf.amount) FROM refunds rf
                           WHERE rf.reservation_id = r.id AND rf.status IN ('PENDING', 'SUCCESS')), 0) AS refunded
          FROM reservations r
        ) totals
        WHERE totals.refunded > totals.paid
        """,
    ),
    (
        "refunds_only_for_cancelled",
        "refunds exist only for CANCELLED reservations",
        """
        SELECT COUNT(*) AS n
        FROM refunds rf JOIN reservations r ON r.id = rf.reservation_id
        WHERE r.status <> 'CANCELLED'
        """,
    ),
    (
        "refund_linked_to_success_payment",
        "every refund points to a SUCCESS payment of the same reservation",
        """
        SELECT COUNT(*) AS n
        FROM refunds rf
        LEFT JOIN payments p ON p.id = rf.payment_id
        WHERE p.id IS NULL OR p.status <> 'SUCCESS' OR p.reservation_id <> rf.reservation_id
        """,
    ),
    (
        "refund_policy_amount",
        "successful refunds equal the 48-hour rule amount (full or paid minus one night with tax)",
        """
        SELECT COUNT(*) AS n
        FROM refunds rf
        JOIN reservations r ON r.id = rf.reservation_id
        JOIN (
          SELECT reservation_id, SUM(amount) AS paid
          FROM payments WHERE status = 'SUCCESS' GROUP BY reservation_id
        ) p ON p.reservation_id = r.id
        WHERE rf.status = 'SUCCESS'
          AND (
            r.cancelled_at IS NULL
            OR rf.amount <> CASE
              WHEN r.cancelled_at <= TIMESTAMP(r.check_in, '08:30:00') - INTERVAL 48 HOUR THEN p.paid
              ELSE GREATEST(p.paid - ROUND(r.nightly_rate * 1.12, 2), 0)
            END
          )
        """,
    ),
    (
        "paid_cancelled_have_refund",
        "paid CANCELLED bookings have a SUCCESS refund (seed convention)",
        """
        SELECT COUNT(*) AS n
        FROM reservations r
        WHERE r.status = 'CANCELLED'
          AND EXISTS (SELECT 1 FROM payments p
                      WHERE p.reservation_id = r.id AND p.status = 'SUCCESS')
          AND NOT EXISTS (SELECT 1 FROM refunds rf
                          WHERE rf.reservation_id = r.id AND rf.status = 'SUCCESS')
        """,
    ),
    (
        "reservation_timestamps",
        "reservation timestamps are ordered and CANCELLED rows carry cancelled_at",
        """
        SELECT COUNT(*) AS n FROM reservations
        WHERE updated_at < created_at
           OR (status = 'CANCELLED' AND (cancelled_at IS NULL OR cancelled_at < created_at OR cancelled_at <> updated_at))
           OR (status <> 'CANCELLED' AND cancelled_at IS NOT NULL)
        """,
    ),
    (
        "payment_timestamps",
        "payment timestamps are ordered; SUCCESS has paid_at, FAILED does not",
        """
        SELECT COUNT(*) AS n
        FROM payments p JOIN reservations r ON r.id = p.reservation_id
        WHERE p.created_at < r.created_at
           OR (p.paid_at IS NOT NULL AND p.paid_at < p.created_at)
           OR (p.status = 'SUCCESS' AND p.paid_at IS NULL)
           OR (p.status = 'FAILED' AND p.paid_at IS NOT NULL)
           OR (p.status = 'SUCCESS' AND p.paid_at < r.created_at)
        """,
    ),
    (
        "refund_timestamps",
        "refund timestamps are ordered and not before the reservation",
        """
        SELECT COUNT(*) AS n
        FROM refunds rf JOIN reservations r ON r.id = rf.reservation_id
        WHERE rf.created_at < r.created_at
           OR (rf.status = 'SUCCESS' AND rf.processed_at IS NULL)
           OR (rf.processed_at IS NOT NULL AND rf.processed_at < rf.created_at)
        """,
    ),
    (
        "payment_gateway_reference",
        "payment.gateway_txn_id points at its CHARGE gateway record",
        """
        SELECT COUNT(*) AS n
        FROM payments p
        LEFT JOIN gateway_transactions g
          ON g.gateway_ref = p.gateway_txn_id AND g.type = 'CHARGE'
        WHERE p.gateway_txn_id IS NULL OR g.id IS NULL
           OR g.idempotency_key <> p.idempotency_key OR g.amount <> p.amount
        """,
    ),
    (
        "clean_idempotency_keys",
        "clean seed has unique payment keys and unique gateway (key, type) pairs",
        """
        SELECT
          (SELECT COUNT(*) FROM (
            SELECT idempotency_key FROM payments GROUP BY idempotency_key HAVING COUNT(*) > 1
          ) d1)
          +
          (SELECT COUNT(*) FROM (
            SELECT idempotency_key, type FROM gateway_transactions
            GROUP BY idempotency_key, type HAVING COUNT(*) > 1
          ) d2) AS n
        """,
    ),
    (
        "seed_payment_refund_statuses",
        "seed payments are SUCCESS/FAILED and seed refunds are SUCCESS (seed convention)",
        """
        SELECT
          (SELECT COUNT(*) FROM payments WHERE status NOT IN ('SUCCESS', 'FAILED'))
          + (SELECT COUNT(*) FROM refunds WHERE status <> 'SUCCESS') AS n
        """,
    ),
    (
        "timestamps_not_after_reference",
        "all stored timestamps are at or before the reference instant",
        """
        SELECT
          (SELECT COUNT(*) FROM guests WHERE created_at > %s)
          + (SELECT COUNT(*) FROM reservations
             WHERE created_at > %s OR updated_at > %s OR (cancelled_at IS NOT NULL AND cancelled_at > %s))
          + (SELECT COUNT(*) FROM payments
             WHERE created_at > %s OR (paid_at IS NOT NULL AND paid_at > %s))
          + (SELECT COUNT(*) FROM refunds
             WHERE created_at > %s OR (processed_at IS NOT NULL AND processed_at > %s))
          + (SELECT COUNT(*) FROM gateway_transactions WHERE created_at > %s) AS n
        """,
    ),
]


def _reference_instant(reference_date: date | None) -> datetime:
    if reference_date is None:
        configured = config.seed_reference_date()
        reference_date = (
            date.fromisoformat(configured) if configured else pricing.ist_today()
        )
    return datetime.combine(reference_date, dt_time(0, 0))


def _gateway_charge_mismatches(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT idempotency_key, amount, status, COALESCE(paid_at, created_at) AS txn_time FROM payments"
        )
        payments = cur.fetchall()
        cur.execute(
            """
            SELECT idempotency_key, amount, status, created_at AS txn_time
            FROM gateway_transactions WHERE type = 'CHARGE'
            """
        )
        charges = cur.fetchall()
    expected = Counter(
        (
            row["idempotency_key"],
            row["amount"],
            "SUCCESS" if row["status"] == "SUCCESS" else "DECLINED",
            row["txn_time"],
        )
        for row in payments
    )
    actual = Counter(
        (row["idempotency_key"], row["amount"], row["status"], row["txn_time"])
        for row in charges
    )
    return sum((expected - actual).values()) + sum((actual - expected).values())


def _gateway_refund_mismatches(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT gateway_refund_id AS gateway_ref, amount, status,
                   COALESCE(processed_at, created_at) AS txn_time
            FROM refunds
            """
        )
        refunds = cur.fetchall()
        cur.execute(
            """
            SELECT gateway_ref, amount, status, created_at AS txn_time
            FROM gateway_transactions WHERE type = 'REFUND'
            """
        )
        gateway_refunds = cur.fetchall()
    expected = Counter(
        (
            row["gateway_ref"] or f"<missing:{index}>",
            row["amount"],
            "SUCCESS" if row["status"] == "SUCCESS" else "DECLINED",
            row["txn_time"],
        )
        for index, row in enumerate(refunds)
    )
    actual = Counter(
        (row["gateway_ref"], row["amount"], row["status"], row["txn_time"])
        for row in gateway_refunds
    )
    return sum((expected - actual).values()) + sum((actual - expected).values())


def validate_database(
    conn, reference_date: date | None = None
) -> tuple[bool, list[dict]]:
    ref_instant = _reference_instant(reference_date)
    results = []
    with conn.cursor() as cur:
        for name, description, sql in SQL_CHECKS:
            params = (
                (ref_instant,) * 9 if name == "timestamps_not_after_reference" else None
            )
            cur.execute(sql, params)
            violations = cur.fetchone()["n"] or 0
            results.append(
                {
                    "name": name,
                    "description": description,
                    "violations": int(violations),
                    "passed": int(violations) == 0,
                }
            )
    charge_mismatches = _gateway_charge_mismatches(conn)
    results.append(
        {
            "name": "gateway_charges_match_payments",
            "description": "every payment attempt has a matching CHARGE gateway record and vice versa",
            "violations": charge_mismatches,
            "passed": charge_mismatches == 0,
        }
    )
    refund_mismatches = _gateway_refund_mismatches(conn)
    results.append(
        {
            "name": "gateway_refunds_match_refunds",
            "description": "every refund has a matching REFUND gateway record and vice versa",
            "violations": refund_mismatches,
            "passed": refund_mismatches == 0,
        }
    )
    return all(item["passed"] for item in results), results


def table_counts(conn) -> dict:
    counts = {}
    with conn.cursor() as cur:
        for table in (
            "rooms",
            "guests",
            "reservations",
            "payments",
            "refunds",
            "gateway_transactions",
            "tickets",
            "ticket_events",
            "data_corrections",
        ):
            cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
            counts[table] = cur.fetchone()["n"]
    return counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate clean seed data against SPEC.md business rules."
    )
    parser.add_argument(
        "--reference-date",
        default=None,
        help="Reference date YYYY-MM-DD used for the seed",
    )
    args = parser.parse_args(argv)
    try:
        reference_date = (
            date.fromisoformat(args.reference_date) if args.reference_date else None
        )
    except ValueError:
        print("--reference-date must use YYYY-MM-DD", file=sys.stderr)
        return 2

    conn = db.connect()
    try:
        passed, results = validate_database(conn, reference_date=reference_date)
        counts = table_counts(conn)
    except Exception as exc:
        print(f"Validation could not run: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print("Table counts:")
    for table, count in counts.items():
        print(f"  {table:<20} {count:>8}")
    print("\nRule checks:")
    for item in results:
        status = "PASS" if item["passed"] else "FAIL"
        print(
            f"  [{status}] {item['name']}: {item['description']} (violations: {item['violations']})"
        )
    print(
        "\nOverall:",
        "PASS - clean seed obeys the rules"
        if passed
        else "FAIL - rule violations found",
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
