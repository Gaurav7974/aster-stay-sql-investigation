"""Deterministic synthetic seed for Aster Stay Support Lab.

Usage:
    python -m db.seed                     # seed an empty database
    python -m db.seed --reset --yes       # clear lab tables, then seed
    python -m db.seed --reservations 1000 --rooms 20 --guests 50 --seed 7

Defaults (SPEC.md section 9): 300 rooms, 5,000 guests, 50,000 reservations over
the 730 days before the reference date plus 60 days ahead. All timestamps are
UTC and at or before the reference instant (reference date 00:00 UTC).
"""

import argparse
import random
import re
import sys
import time
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal

from faker import Faker

from app import config
from app.services import pricing

TABLES = (
    "data_corrections",
    "ticket_events",
    "tickets",
    "gateway_transactions",
    "refunds",
    "payments",
    "reservations",
    "guests",
    "rooms",
)
WINDOW_PAST_DAYS = 730
WINDOW_FUTURE_DAYS = 60
WINDOW_DAYS = WINDOW_PAST_DAYS + WINDOW_FUTURE_DAYS
CANCEL_RATE = 0.05
CANCEL_PAID_RATE = 0.65
PENDING_RATE = 0.10
PAID_FAILED_ATTEMPT_RATE = 0.025
PENDING_FAILED_ATTEMPT_RATE = 0.15
GUEST_COUNT_DEFAULT = 5000
ROOM_COUNT_DEFAULT = 300
RESERVATION_COUNT_DEFAULT = 50000

ROOM_TYPES = (
    ("Standard", Decimal("2500.00")),
    ("Deluxe", Decimal("3800.00")),
    ("Executive", Decimal("5200.00")),
    ("Suite", Decimal("7500.00")),
)

_SAFE_RESET_RE = re.compile(r"^hotel_lab(_[a-z0-9_]+)?$")


def is_safe_reset_database(name: str) -> bool:
    return bool(_SAFE_RESET_RE.match(name)) and not name.endswith("_test")


def _room_rows(count: int, rng: random.Random) -> list[tuple]:
    rows = []
    for i in range(count):
        floor = i // 20 + 1
        position = i % 20
        room_number = f"{floor}{position + 1:02d}"
        if position < 8:
            room_type, base_rate = ROOM_TYPES[0]
        elif position < 14:
            room_type, base_rate = ROOM_TYPES[1]
        elif position < 18:
            room_type, base_rate = ROOM_TYPES[2]
        else:
            room_type, base_rate = ROOM_TYPES[3]
        # Real rooms of one type are not all priced identically: vary each
        # room's rate a little around the type's base rate (nearest 10 INR).
        jittered = base_rate * Decimal(str(1 + rng.uniform(-0.12, 0.12)))
        rate = (jittered / 10).quantize(Decimal(1), rounding="ROUND_HALF_UP") * 10
        rows.append((i + 1, room_number, room_type, rate.quantize(Decimal("0.01"))))
    return rows


_NAME_TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "kumari"}


def _clean_name(raw: str) -> str:
    words = [
        w
        for w in " ".join(str(raw).split()).split()
        if w.lower().strip(".") not in _NAME_TITLES
    ]
    return " ".join(words).strip(" .")[:100]


def _guest_rows(count: int, seed: int, ref_instant: datetime) -> list[tuple]:
    fake = Faker("en_IN")
    fake.seed_instance(seed)
    rng = random.Random(seed ^ 0x5EED)
    rows = []
    used_emails: dict[str, int] = {}
    for i in range(1, count + 1):
        first = _clean_name(fake.first_name()) or "Guest"
        last = _clean_name(fake.last_name()) or "Guest"
        first_slug = re.sub(r"[^a-z0-9]+", "", first.lower())[:30] or "guest"
        last_slug = re.sub(r"[^a-z0-9]+", "", last.lower())[:30] or "guest"
        local = (
            f"{first_slug}.{last_slug}"
            if rng.random() < 0.6
            else f"{first_slug}{last_slug}"
        )
        seen = used_emails.get(local, 0)
        used_emails[local] = seen + 1
        if seen:
            local = f"{local}{seen + 1}"
        email = f"{local}@example.com"
        digits = "".join(str(rng.randrange(10)) for _ in range(9))
        phone = f"+91 {rng.choice('6789')}{digits[:4]} {digits[4:]}"
        created_at = ref_instant - timedelta(
            days=rng.randint(365, 1100), minutes=rng.randint(0, 23 * 60)
        )
        rows.append((i, first, last, email, phone, created_at))
    return rows


def _plan_nights(
    target: int, window_days: int, rng: random.Random
) -> tuple[list[int], list[int]]:
    """Return per-stay nights and per-stay trailing gaps fitting exactly in the window."""
    nights = [rng.randint(1, 6) for _ in range(target)]
    while sum(nights) > window_days:
        idx = rng.randrange(target)
        if nights[idx] > 1:
            nights[idx] -= 1

    slack = window_days - sum(nights)
    # Split the spare days into `target` gaps using sorted random cut points.
    cuts = []
    for _ in range(target - 1):
        cuts.append(rng.randint(0, slack))
    cuts.sort()

    if not cuts:
        return nights, [slack]

    gaps = [cuts[0]]
    for i in range(1, len(cuts)):
        gaps.append(cuts[i] - cuts[i - 1])
    gaps.append(slack - cuts[-1])
    return nights, gaps


def _failed_time(created_at: datetime, paid_at: datetime) -> datetime:
    gap = int((paid_at - created_at).total_seconds())
    offset = max(1, min(gap - 1, gap * 2 // 5))
    return created_at + timedelta(seconds=offset)


def build_dataset(
    *,
    rooms_count: int = ROOM_COUNT_DEFAULT,
    guests_count: int = GUEST_COUNT_DEFAULT,
    reservations_count: int = RESERVATION_COUNT_DEFAULT,
    seed: int = 20261222,
    reference_date: date | None = None,
) -> dict:
    for label, value in (
        ("rooms", rooms_count),
        ("guests", guests_count),
        ("reservations", reservations_count),
    ):
        if not isinstance(value, int) or value < 1:
            raise ValueError(f"{label} must be a positive integer")
    ref_date = reference_date or pricing.ist_today()
    ref_instant = datetime.combine(ref_date, dt_time(0, 0))  # 05:30 IST, stored as UTC
    rng = random.Random(seed)

    rooms = _room_rows(rooms_count, rng)
    guests = _guest_rows(guests_count, seed, ref_instant)

    reservations: list[tuple] = []
    payments: list[tuple] = []
    refunds: list[tuple] = []
    gateway: list[tuple] = []
    refund_id = 0

    def add_gateway(
        txn_type: str, key: str, amount: Decimal, status: str, created_at: datetime
    ) -> str:
        gw_id = len(gateway) + 1
        gateway_ref = f"GW-{gw_id:010d}"
        gateway.append((gw_id, gateway_ref, key, txn_type, amount, status, created_at))
        return gateway_ref

    def add_payment(
        res_id: int,
        amount: Decimal,
        status: str,
        key: str,
        created_at: datetime,
        paid_at,
    ) -> int:
        payment_id = len(payments) + 1
        gw_status = "SUCCESS" if status == "SUCCESS" else "DECLINED"
        gw_time = paid_at if paid_at is not None else created_at
        gateway_ref = add_gateway("CHARGE", key, amount, gw_status, gw_time)
        payments.append(
            (payment_id, res_id, amount, status, key, gateway_ref, created_at, paid_at)
        )
        return payment_id

    window_start = ref_date - timedelta(days=WINDOW_PAST_DAYS)
    base, extra = divmod(reservations_count, rooms_count)
    targets = []
    for room_idx in range(rooms_count):
        targets.append(base + 1 if room_idx < extra else base)
    stay_id = 0
    latest_created = ref_instant - timedelta(hours=3)
    latest_paid = ref_instant - timedelta(minutes=30)

    for room_index, target in enumerate(targets):
        if target == 0:
            continue
        room_id = room_index + 1
        _, _, _, nightly_rate = rooms[room_index]
        nights_list, gaps = _plan_nights(target, WINDOW_DAYS, rng)
        cursor = window_start
        for stay_index in range(target):
            cursor += timedelta(days=gaps[stay_index])
            check_in = cursor
            nights = nights_list[stay_index]
            check_out = check_in + timedelta(days=nights)
            cursor = check_out
            stay_id += 1
            checkin_utc = datetime.combine(check_in, dt_time(8, 30))
            checkout_utc = datetime.combine(check_out, dt_time(5, 30))
            cutoff = checkin_utc - timedelta(hours=48)

            total = pricing.calculate_total(nights, nightly_rate)
            cancelled = rng.random() < CANCEL_RATE
            guest_id = rng.randint(1, guests_count)
            status = None
            paid = False
            created_at = updated_at = cancelled_at = paid_at = None
            success_payment_id = None

            if cancelled:
                status = "CANCELLED"
                paid = rng.random() < CANCEL_PAID_RATE
                early = rng.random() < 0.6 or nights < 2
                cancelled_at = None
                if not early:
                    upper = min(
                        checkin_utc - timedelta(minutes=30),
                        ref_instant - timedelta(minutes=rng.randint(5, 120)),
                    )
                    window_seconds = int((upper - cutoff).total_seconds())
                    if window_seconds > 600:
                        cancelled_at = cutoff + timedelta(
                            seconds=rng.randint(1, window_seconds)
                        )
                if cancelled_at is None:
                    upper = min(
                        cutoff, ref_instant - timedelta(minutes=rng.randint(5, 120))
                    )
                    back = timedelta(seconds=rng.randint(60, 10 * 24 * 3600))
                    cancelled_at = upper - back
                created_at = cancelled_at - timedelta(hours=rng.randint(3, 240))
                updated_at = cancelled_at
                if paid:
                    paid_at = created_at + timedelta(minutes=rng.randint(2, 120))
                    if rng.random() < PAID_FAILED_ATTEMPT_RATE:
                        add_payment(
                            stay_id,
                            total,
                            "FAILED",
                            f"seed-{stay_id}-fail",
                            _failed_time(created_at, paid_at),
                            None,
                        )
                    success_payment_id = add_payment(
                        stay_id,
                        total,
                        "SUCCESS",
                        f"seed-{stay_id}-pay",
                        paid_at,
                        paid_at,
                    )
                    refund_amount, reason = pricing.calculate_refund(
                        check_in, cancelled_at, total, nightly_rate
                    )
                    if refund_amount > 0:
                        refund_id += 1
                        delta = timedelta(seconds=rng.randint(30, 900))
                        processed_at = max(
                            cancelled_at,
                            min(
                                cancelled_at + delta,
                                ref_instant - timedelta(seconds=30),
                            ),
                        )
                        gateway_refund_id = add_gateway(
                            "REFUND",
                            f"refund-seed-{stay_id}",
                            refund_amount,
                            "SUCCESS",
                            processed_at,
                        )
                        refunds.append(
                            (
                                refund_id,
                                stay_id,
                                success_payment_id,
                                refund_amount,
                                "SUCCESS",
                                reason,
                                gateway_refund_id,
                                cancelled_at,
                                processed_at,
                            )
                        )
            else:
                if check_out < ref_date:
                    status, paid = "CHECKED_OUT", True
                elif check_in < ref_date:
                    status, paid = "CHECKED_IN", True
                elif check_in == ref_date:
                    status, paid = "CONFIRMED", True
                else:
                    if rng.random() < PENDING_RATE:
                        status, paid = "PENDING", False
                    else:
                        status, paid = "CONFIRMED", True

                created_at = checkin_utc - timedelta(
                    days=rng.randint(1, 45), seconds=rng.randint(0, 86399)
                )
                if created_at > latest_created - timedelta(minutes=rng.randint(0, 60)):
                    created_at = latest_created - timedelta(
                        minutes=rng.randint(0, 60), seconds=rng.randint(0, 59)
                    )
                if paid:
                    paid_at = created_at + timedelta(
                        minutes=rng.randint(2, 120), seconds=rng.randint(0, 59)
                    )
                    if paid_at > latest_paid:
                        paid_at = min(latest_paid, created_at + timedelta(minutes=1))
                    if status == "CHECKED_OUT":
                        updated_at = checkout_utc
                    elif status == "CHECKED_IN":
                        updated_at = checkin_utc
                    else:
                        updated_at = paid_at
                    if rng.random() < PAID_FAILED_ATTEMPT_RATE:
                        add_payment(
                            stay_id,
                            total,
                            "FAILED",
                            f"seed-{stay_id}-fail",
                            _failed_time(created_at, paid_at),
                            None,
                        )
                    success_payment_id = add_payment(
                        stay_id,
                        total,
                        "SUCCESS",
                        f"seed-{stay_id}-pay",
                        paid_at,
                        paid_at,
                    )
                else:
                    updated_at = created_at
                    if (
                        status == "PENDING"
                        and rng.random() < PENDING_FAILED_ATTEMPT_RATE
                    ):
                        pending_failed_at = created_at + timedelta(
                            minutes=rng.randint(1, 45), seconds=rng.randint(0, 59)
                        )
                        pending_failed_at = min(
                            pending_failed_at, ref_instant - timedelta(minutes=5)
                        )
                        updated_at = max(updated_at, pending_failed_at)
                        add_payment(
                            stay_id,
                            total,
                            "FAILED",
                            f"seed-{stay_id}-fail",
                            pending_failed_at,
                            None,
                        )

            reservations.append(
                (
                    stay_id,
                    f"AST-{1000000 + stay_id}",
                    guest_id,
                    room_id,
                    check_in,
                    check_out,
                    nightly_rate,
                    total,
                    status,
                    created_at,
                    updated_at,
                    cancelled_at,
                )
            )

    # Sort reservations by (created_at, id) so ids grow with booking time.
    reservations.sort(key=lambda row: (row[9], row[0]))
    new_res_id = {}
    ordered_reservations = []
    for pos, row in enumerate(reservations, start=1):
        old_id, _old_ref, *rest = row
        new_res_id[old_id] = pos
        ordered_reservations.append((pos, f"AST-{1000000 + pos}", *rest))
    reservations = ordered_reservations

    # Sort payments by (created_at, id) and remap reservation_id and idempotency key.
    payments.sort(key=lambda row: (row[6], row[0]))
    new_pay_id = {}
    gw_ref_to_key = {}
    ordered_payments = []
    for pos, (
        old_id,
        old_res,
        amount,
        status,
        old_key,
        gw_ref,
        created_at,
        paid_at,
    ) in enumerate(payments, start=1):
        new_pay_id[old_id] = pos
        new_res = new_res_id[old_res]
        suffix = "-pay" if old_key.endswith("-pay") else "-fail"
        new_key = f"seed-{new_res}{suffix}"
        gw_ref_to_key[gw_ref] = new_key
        ordered_payments.append(
            (pos, new_res, amount, status, new_key, gw_ref, created_at, paid_at)
        )
    payments = ordered_payments

    refund_gw_ref_to_res = {}
    for row in refunds:
        old_res = row[1]
        gw_ref = row[6]
        if gw_ref is not None:
            refund_gw_ref_to_res[gw_ref] = new_res_id[old_res]

    # Sort refunds by (created_at, id).
    refunds.sort(key=lambda row: (row[7], row[0]))
    ordered_refunds = []
    for pos, (
        _old_id,
        old_res,
        old_pay,
        amount,
        status,
        reason,
        gw_ref,
        created_at,
        processed_at,
    ) in enumerate(refunds, start=1):
        ordered_refunds.append(
            (
                pos,
                new_res_id[old_res],
                new_pay_id[old_pay],
                amount,
                status,
                reason,
                gw_ref,
                created_at,
                processed_at,
            )
        )
    refunds = ordered_refunds

    # Sort gateway records by (created_at, id) and assign sequential GW references.
    gateway.sort(key=lambda row: (row[6], row[0]))
    old_ref_to_new_ref = {}
    ordered_gateway = []
    for pos, (
        _old_id,
        old_ref,
        _old_key,
        txn_type,
        amount,
        status,
        created_at,
    ) in enumerate(gateway, start=1):
        new_ref = f"GW-{pos:010d}"
        old_ref_to_new_ref[old_ref] = new_ref
        if txn_type == "CHARGE":
            key = gw_ref_to_key[old_ref]
        else:
            key = f"refund-seed-{refund_gw_ref_to_res[old_ref]}"
        ordered_gateway.append(
            (pos, new_ref, key, txn_type, amount, status, created_at)
        )
    gateway = ordered_gateway

    updated_payments = []
    for p_id, res_id, amount, status, key, gw_ref, created_at, paid_at in payments:
        updated_payments.append(
            (
                p_id,
                res_id,
                amount,
                status,
                key,
                old_ref_to_new_ref.get(gw_ref, gw_ref),
                created_at,
                paid_at,
            )
        )
    payments = updated_payments

    updated_refunds = []
    for (
        r_id,
        res_id,
        pay_id,
        amount,
        status,
        reason,
        gw_ref,
        created_at,
        processed_at,
    ) in refunds:
        updated_refunds.append(
            (
                r_id,
                res_id,
                pay_id,
                amount,
                status,
                reason,
                old_ref_to_new_ref.get(gw_ref, gw_ref),
                created_at,
                processed_at,
            )
        )
    refunds = updated_refunds

    return {
        "reference_date": ref_date,
        "reference_instant": ref_instant,
        "seed": seed,
        "rooms": rooms,
        "guests": guests,
        "reservations": reservations,
        "payments": payments,
        "refunds": refunds,
        "gateway_transactions": gateway,
    }


def _insert_many(cur, sql: str, rows: list[tuple], chunk: int = 2000) -> None:
    for start in range(0, len(rows), chunk):
        cur.executemany(sql, rows[start : start + chunk])


def write_dataset(conn, dataset: dict) -> None:
    with conn.cursor() as cur:
        conn.begin()
        try:
            _insert_many(
                cur,
                "INSERT INTO rooms (id, room_number, room_type, nightly_rate) VALUES (%s, %s, %s, %s)",
                dataset["rooms"],
            )
            _insert_many(
                cur,
                """
                INSERT INTO guests (id, first_name, last_name, email, phone, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                dataset["guests"],
            )
            _insert_many(
                cur,
                """
                INSERT INTO reservations
                    (id, booking_ref, guest_id, room_id, check_in, check_out, nightly_rate,
                     total_amount, status, created_at, updated_at, cancelled_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                dataset["reservations"],
            )
            _insert_many(
                cur,
                """
                INSERT INTO payments
                    (id, reservation_id, amount, status, idempotency_key, gateway_txn_id, created_at, paid_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                dataset["payments"],
            )
            _insert_many(
                cur,
                """
                INSERT INTO refunds
                    (id, reservation_id, payment_id, amount, status, reason, gateway_refund_id,
                     created_at, processed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                dataset["refunds"],
            )
            _insert_many(
                cur,
                """
                INSERT INTO gateway_transactions
                    (id, gateway_ref, idempotency_key, type, amount, status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                dataset["gateway_transactions"],
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def reset_lab_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in TABLES:
            cur.execute(f"TRUNCATE TABLE `{table}`")
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")
    conn.commit()


def non_empty_tables(conn) -> list[str]:
    found = []
    with conn.cursor() as cur:
        for table in TABLES:
            cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
            if cur.fetchone()["n"]:
                found.append(table)
    return found


def seed_database(
    conn,
    *,
    rooms_count: int = ROOM_COUNT_DEFAULT,
    guests_count: int = GUEST_COUNT_DEFAULT,
    reservations_count: int = RESERVATION_COUNT_DEFAULT,
    seed: int = 20261222,
    reference_date: date | None = None,
) -> dict:
    dataset = build_dataset(
        rooms_count=rooms_count,
        guests_count=guests_count,
        reservations_count=reservations_count,
        seed=seed,
        reference_date=reference_date,
    )
    write_dataset(conn, dataset)
    return dataset


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Seed the Aster Stay lab database with deterministic synthetic data."
    )
    parser.add_argument("--rooms", type=int, default=ROOM_COUNT_DEFAULT)
    parser.add_argument("--guests", type=int, default=GUEST_COUNT_DEFAULT)
    parser.add_argument("--reservations", type=int, default=RESERVATION_COUNT_DEFAULT)
    parser.add_argument("--seed", type=int, default=config.seed_random_seed())
    parser.add_argument("--reference-date", default=config.seed_reference_date())
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Clear data in all lab tables before seeding",
    )
    parser.add_argument("--yes", action="store_true", help="Confirm --reset")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    db_name = config.db_config()["database"]
    if args.reset:
        if not args.yes:
            print(
                "Refusing to reset without --yes. Nothing was changed.", file=sys.stderr
            )
            return 2
        if not is_safe_reset_database(db_name):
            print(
                f"Refusing to reset database `{db_name}`: resets are only allowed for hotel_lab lab databases.",
                file=sys.stderr,
            )
            return 2
    try:
        reference_date = (
            date.fromisoformat(args.reference_date) if args.reference_date else None
        )
    except ValueError:
        print("--reference-date must use YYYY-MM-DD", file=sys.stderr)
        return 2

    try:
        from db.init import init_database

        init_database()
        from app import db

        conn = db.connect()
        try:
            if args.reset:
                reset_lab_tables(conn)
            else:
                busy = non_empty_tables(conn)
                if busy:
                    print(
                        "Database is not empty (" + ", ".join(busy) + "). "
                        "Nothing was changed. Use --reset --yes to replace the lab data.",
                        file=sys.stderr,
                    )
                    return 1
            started = time.perf_counter()
            dataset = seed_database(
                conn,
                rooms_count=args.rooms,
                guests_count=args.guests,
                reservations_count=args.reservations,
                seed=args.seed,
                reference_date=reference_date,
            )
            elapsed = time.perf_counter() - started
        finally:
            conn.close()
    except Exception as exc:
        print(f"Seed failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"Seeded `{db_name}` in {elapsed:.1f}s "
        f"(reference date {dataset['reference_date'].isoformat()}, seed {dataset['seed']}): "
        f"{len(dataset['rooms'])} rooms, {len(dataset['guests'])} guests, "
        f"{len(dataset['reservations'])} reservations, {len(dataset['payments'])} payments, "
        f"{len(dataset['refunds'])} refunds, {len(dataset['gateway_transactions'])} gateway transactions."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
