"""Time the dashboard's pending list query on one warm MySQL connection."""

import json
from statistics import median
from time import perf_counter_ns

from app import db
from app.services.reservations import RECENT_PENDING_SQL


def main() -> None:
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        cur.execute(
            "SELECT VERSION() AS mysql, COUNT(*) AS reservations, "
            "SUM(status = 'PENDING') AS pending FROM reservations"
        )
        result = cur.fetchone()
        result["pending"] = int(result["pending"] or 0)
        cur.execute("EXPLAIN ANALYZE " + RECENT_PENDING_SQL, (8,))
        result["plan"] = cur.fetchone()["EXPLAIN"].splitlines()
        cur.execute(RECENT_PENDING_SQL, (8,))
        expected = cur.fetchall()
        if len(expected) != 8:
            raise RuntimeError("Seed the lab with at least eight pending bookings.")
        times = []
        for i in range(55):
            start = perf_counter_ns()
            cur.execute(RECENT_PENDING_SQL, (8,))
            rows = cur.fetchall()
            elapsed = (perf_counter_ns() - start) / 1_000_000
            if rows != expected:
                raise RuntimeError("Pending list changed during measurement.")
            if i >= 5:
                times.append(round(elapsed, 4))
        result["reservation_ids"] = [row["id"] for row in expected]
        result["median_ms"] = median(times)
        result["p95_ms"] = sorted(times)[47]
        result["samples_ms"] = times
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
