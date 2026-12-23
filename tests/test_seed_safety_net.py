import random
from collections import defaultdict
from datetime import date, datetime

import pytest

from db import seed


def _sample_dataset():
    return seed.build_dataset(
        rooms_count=10,
        guests_count=50,
        reservations_count=200,
        seed=42,
        reference_date=date(2026, 12, 22),
    )


def test_build_dataset_is_deterministic_with_named_tuples():
    first = _sample_dataset()
    second = _sample_dataset()
    assert first == second
    assert isinstance(first["reservations"][0], seed.ReservationRow)
    assert isinstance(first["payments"][0], seed.PaymentRow)
    assert {k: len(v) for k, v in first.items() if isinstance(v, list)} == {
        "rooms": 10,
        "guests": 50,
        "reservations": 200,
        "payments": 194,
        "refunds": 4,
        "gateway_transactions": 198,
    }


def test_plan_nights_rejects_target_exceeding_window():
    with pytest.raises(ValueError, match="Cannot place 10 stays in a 5-day window"):
        seed._plan_nights(10, 5, random.Random(1))


def test_last_checkouts_spread_across_window():
    dataset = _sample_dataset()
    by_room = defaultdict(list)
    for row in dataset["reservations"]:
        by_room[row.room_id].append(row.check_out)
    last_checkouts = {max(dates) for dates in by_room.values()}
    assert len(last_checkouts) > 1
    assert max(last_checkouts) <= date(2027, 2, 20)


def test_future_bookings_created_at_spread_over_days():
    dataset = _sample_dataset()
    ref = date(2026, 12, 22)
    latest_hour = datetime(2026, 12, 21, 19, 0, 0)
    future = [
        row
        for row in dataset["reservations"]
        if row.check_in > ref and row.status != "CANCELLED"
    ]
    assert future
    distinct_days = {row.created_at.date() for row in future}
    assert len(distinct_days) > 1
    assert sum(1 for row in future if row.created_at >= latest_hour) < len(future) // 2


def test_reset_validates_before_truncating(monkeypatch):
    events = []

    class FakeConn:
        def close(self):
            pass

    monkeypatch.setattr(seed.config, "db_config", lambda: {"database": "hotel_lab"})
    monkeypatch.setattr("db.init.init_database", lambda: "hotel_lab")
    monkeypatch.setattr("app.db.connect", lambda: FakeConn())
    monkeypatch.setattr(seed, "reset_lab_tables", lambda conn: events.append("reset"))

    rc = seed.main(["--reset", "--yes", "--rooms", "0"])
    assert rc == 1
    assert events == []
