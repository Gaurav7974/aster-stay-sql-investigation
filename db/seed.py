import argparse
import random
import re
import sys
import time
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal
from typing import NamedTuple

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


class RoomRow(NamedTuple):
    id: int
    room_number: str
    room_type: str
    nightly_rate: Decimal


class GuestRow(NamedTuple):
    id: int
    first_name: str
    last_name: str
    email: str
    phone: str
    created_at: datetime


class ReservationRow(NamedTuple):
    id: int
    booking_ref: str
    guest_id: int
    room_id: int
    check_in: date
    check_out: date
    nightly_rate: Decimal
    total_amount: Decimal
    status: str
    created_at: datetime
    updated_at: datetime
    cancelled_at: datetime | None


class PaymentRow(NamedTuple):
    id: int
    reservation_id: int
    amount: Decimal
    status: str
    idempotency_key: str
    gateway_txn_id: str | None
    created_at: datetime
    paid_at: datetime | None


class RefundRow(NamedTuple):
    id: int
    reservation_id: int
    payment_id: int
    amount: Decimal
    status: str
    reason: str
    gateway_refund_id: str | None
    created_at: datetime
    processed_at: datetime | None


class GatewayRow(NamedTuple):
    id: int
    gateway_ref: str
    idempotency_key: str
    txn_type: str
    amount: Decimal
    status: str
    created_at: datetime


_SAFE_RESET_RE = re.compile(r"^hotel_lab(_[a-z0-9_]+)?$")


def is_safe_reset_database(name: str) -> bool:
    return bool(_SAFE_RESET_RE.match(name)) and not name.endswith("_test")


def _room_rows(count: int, rng: random.Random) -> list[RoomRow]:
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
        jittered = base_rate * Decimal(str(1 + rng.uniform(-0.12, 0.12)))
        rate = (jittered / 10).quantize(Decimal(1), rounding="ROUND_HALF_UP") * 10
        rows.append(
            RoomRow(i + 1, room_number, room_type, rate.quantize(Decimal("0.01")))
        )
    return rows


_NAME_TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "kumari"}


def _clean_name(raw: str) -> str:
    words = [
        w
        for w in " ".join(str(raw).split()).split()
        if w.lower().strip(".") not in _NAME_TITLES
    ]
    return " ".join(words).strip(" .")[:100]


def _guest_rows(count: int, seed: int, ref_instant: datetime) -> list[GuestRow]:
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
        rows.append(GuestRow(i, first, last, email, phone, created_at))
    return rows


def _plan_nights(
    target: int, window_days: int, rng: random.Random
) -> tuple[list[int], list[int]]:
    if target > window_days:
        raise ValueError(f"Cannot place {target} stays in a {window_days}-day window")
    nights = [rng.randint(1, 6) for _ in range(target)]
    while sum(nights) > window_days:
        idx = rng.randrange(target)
        if nights[idx] > 1:
            nights[idx] -= 1

    slack = window_days - sum(nights)
    # Use target + 1 gaps so the last stay also gets trailing slack.
    cuts = sorted(rng.randint(0, slack) for _ in range(target))

    gaps = [cuts[0]]
    for i in range(1, len(cuts)):
        gaps.append(cuts[i] - cuts[i - 1])
    gaps.append(slack - cuts[-1])
    return nights, gaps


def _failed_time(created_at: datetime, paid_at: datetime) -> datetime:
    gap = int((paid_at - created_at).total_seconds())
    offset = max(1, min(gap - 1, gap * 2 // 5))
    return created_at + timedelta(seconds=offset)


def _renumber_dataset(
    reservations: list[ReservationRow],
    payments: list[PaymentRow],
    refunds: list[RefundRow],
    gateway: list[GatewayRow],
) -> tuple[list[ReservationRow], list[PaymentRow], list[RefundRow], list[GatewayRow]]:
    reservations.sort(key=lambda row: (row.created_at, row.id))
    new_res_id: dict[int, int] = {}
    ordered_reservations: list[ReservationRow] = []
    for pos, row in enumerate(reservations, start=1):
        new_res_id[row.id] = pos
        ordered_reservations.append(
            row._replace(id=pos, booking_ref=f"AST-{1000000 + pos}")
        )

    payments.sort(key=lambda row: (row.created_at, row.id))
    new_pay_id: dict[int, int] = {}
    gw_ref_to_key: dict[str | None, str] = {}
    ordered_payments: list[PaymentRow] = []
    for pos, pay in enumerate(payments, start=1):
        new_pay_id[pay.id] = pos
        new_res = new_res_id[pay.reservation_id]
        suffix = "-pay" if pay.idempotency_key.endswith("-pay") else "-fail"
        new_key = f"seed-{new_res}{suffix}"
        gw_ref_to_key[pay.gateway_txn_id] = new_key
        ordered_payments.append(
            pay._replace(id=pos, reservation_id=new_res, idempotency_key=new_key)
        )

    refund_gw_ref_to_res = {
        ref.gateway_refund_id: new_res_id[ref.reservation_id]
        for ref in refunds
        if ref.gateway_refund_id is not None
    }
    refunds.sort(key=lambda row: (row.created_at, row.id))
    ordered_refunds = [
        ref._replace(
            id=pos,
            reservation_id=new_res_id[ref.reservation_id],
            payment_id=new_pay_id[ref.payment_id],
        )
        for pos, ref in enumerate(refunds, start=1)
    ]

    gateway.sort(key=lambda row: (row.created_at, row.id))
    old_ref_to_new_ref: dict[str, str] = {}
    ordered_gateway: list[GatewayRow] = []
    for pos, gw in enumerate(gateway, start=1):
        new_ref = f"GW-{pos:010d}"
        old_ref_to_new_ref[gw.gateway_ref] = new_ref
        if gw.txn_type == "CHARGE":
            key = gw_ref_to_key[gw.gateway_ref]
        else:
            key = f"refund-seed-{refund_gw_ref_to_res[gw.gateway_ref]}"
        ordered_gateway.append(
            gw._replace(id=pos, gateway_ref=new_ref, idempotency_key=key)
        )

    final_payments = [
        pay._replace(
            gateway_txn_id=old_ref_to_new_ref.get(
                pay.gateway_txn_id, pay.gateway_txn_id
            )
            if pay.gateway_txn_id is not None
            else None
        )
        for pay in ordered_payments
    ]
    final_refunds = [
        ref._replace(
            gateway_refund_id=old_ref_to_new_ref.get(
                ref.gateway_refund_id, ref.gateway_refund_id
            )
            if ref.gateway_refund_id is not None
            else None
        )
        for ref in ordered_refunds
    ]
    return ordered_reservations, final_payments, final_refunds, ordered_gateway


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
    ref_instant = datetime.combine(ref_date, dt_time(0, 0))
    rng = random.Random(seed)

    rooms = _room_rows(rooms_count, rng)
    guests = _guest_rows(guests_count, seed, ref_instant)

    reservations: list[ReservationRow] = []
    payments: list[PaymentRow] = []
    refunds: list[RefundRow] = []
    gateway: list[GatewayRow] = []
    refund_id = 0

    def add_gateway(
        txn_type: str, key: str, amount: Decimal, status: str, created_at: datetime
    ) -> str:
        gw_id = len(gateway) + 1
        gateway_ref = f"GW-{gw_id:010d}"
        gateway.append(
            GatewayRow(gw_id, gateway_ref, key, txn_type, amount, status, created_at)
        )
        return gateway_ref

    def add_payment(
        res_id: int,
        amount: Decimal,
        status: str,
        key: str,
        created_at: datetime,
        paid_at: datetime | None,
    ) -> int:
        payment_id = len(payments) + 1
        gw_status = "SUCCESS" if status == "SUCCESS" else "DECLINED"
        gw_time = paid_at if paid_at is not None else created_at
        gateway_ref = add_gateway("CHARGE", key, amount, gw_status, gw_time)
        payments.append(
            PaymentRow(
                payment_id,
                res_id,
                amount,
                status,
                key,
                gateway_ref,
                created_at,
                paid_at,
            )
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
                            RefundRow(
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

                max_created = min(latest_created, checkin_utc - timedelta(days=1))
                lead_seconds = rng.randint(0, 45 * 86400)
                created_at = max_created - timedelta(seconds=lead_seconds)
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
                ReservationRow(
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

    reservations, payments, refunds, gateway = _renumber_dataset(
        reservations, payments, refunds, gateway
    )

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
            if not args.reset:
                busy = non_empty_tables(conn)
                if busy:
                    print(
                        "Database is not empty (" + ", ".join(busy) + "). "
                        "Nothing was changed. Use --reset --yes to replace the lab data.",
                        file=sys.stderr,
                    )
                    return 1
            started = time.perf_counter()
            dataset = build_dataset(
                rooms_count=args.rooms,
                guests_count=args.guests,
                reservations_count=args.reservations,
                seed=args.seed,
                reference_date=reference_date,
            )
            if args.reset:
                reset_lab_tables(conn)
            write_dataset(conn, dataset)
            elapsed = time.perf_counter() - started
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - CLI boundary prints friendly error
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
