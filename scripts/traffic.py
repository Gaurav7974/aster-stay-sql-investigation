"""Generate normal-looking traffic against a running instance.

Usage:
    python -m scripts.traffic --base-url http://127.0.0.1:8000 --requests 60 --seed 11

Creates synthetic guests/bookings, pays some, cancels a few, searches and
reads the revenue report, so browser use and API use leave realistic entries
in logs/app.log. It only uses the public API. In demo (read-only) mode the
write calls will be rejected with 403 and the summary says so.
"""

import argparse
import json
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone


def _request(base_url, method, path, *, body=None, headers=None):
    url = base_url.rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate normal traffic for the Aster Stay Support Lab."
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--requests",
        type=int,
        default=60,
        help="Approximate number of API calls to make",
    )
    parser.add_argument("--seed", type=int, default=11)
    args = parser.parse_args(argv)
    if args.requests < 1:
        print("--requests must be at least 1", file=sys.stderr)
        return 2

    rng = random.Random(args.seed)
    outcomes: Counter[str] = Counter()
    base = args.base_url
    today = datetime.now(timezone.utc).date()

    status, health = _request(base, "GET", "/health")
    outcomes[f"GET /health -> {status}"] += 1
    if status != 200:
        print(f"Health check failed ({status}): {health}", file=sys.stderr)
        return 1
    read_only = health.get("mode") == "demo"

    def count(label, code):
        outcomes[f"{label} -> {code}"] += 1
        return code

    bookings: list[int] = []
    calls = 1
    index = 0
    while calls < args.requests:
        index += 1
        action = rng.choice(
            [
                "guest+booking",
                "guest+booking",
                "search",
                "availability",
                "revenue",
                "pay",
                "cancel",
                "ticket",
            ]
        )
        if action in ("pay", "cancel") and not bookings:
            action = "search"

        if action == "guest+booking":
            suffix = f"{args.seed}-{index}-{rng.randint(1000, 9999)}"
            status, guest = _request(
                base,
                "POST",
                "/api/guests",
                body={
                    "first_name": "Traffic",
                    "last_name": f"Guest{suffix}",
                    "email": f"traffic{suffix}@example.com",
                    "phone": f"+91-9{rng.randint(100000000, 999999999)}",
                },
            )
            count("POST /api/guests", status)
            calls += 1
            if status != 201:
                continue
            check_in = today + timedelta(days=rng.randint(7, 90))
            check_out = check_in + timedelta(days=rng.randint(1, 5))
            status, avail = _request(
                base,
                "GET",
                "/api/rooms/availability?"
                + urllib.parse.urlencode(
                    {
                        "check_in": check_in.isoformat(),
                        "check_out": check_out.isoformat(),
                    }
                ),
            )
            count("GET /api/rooms/availability", status)
            calls += 1
            rooms = avail.get("rooms") or []
            if status != 200 or not rooms:
                continue
            room = rng.choice(rooms)
            status, created = _request(
                base,
                "POST",
                "/api/reservations",
                body={
                    "guest_id": guest["id"],
                    "room_id": room["id"],
                    "check_in": check_in.isoformat(),
                    "check_out": check_out.isoformat(),
                },
            )
            count("POST /api/reservations", status)
            calls += 1
            if status == 201:
                bookings.append(created["id"])
        elif action == "pay" and bookings:
            reservation_id = bookings.pop(rng.randrange(len(bookings)))
            status, _ = _request(
                base,
                "POST",
                f"/api/reservations/{reservation_id}/payments",
                headers={"Idempotency-Key": f"traffic-{uuid.uuid4()}"},
            )
            count("POST /api/reservations/{id}/payments", status)
            calls += 1
        elif action == "cancel" and bookings:
            reservation_id = bookings.pop(rng.randrange(len(bookings)))
            status, _ = _request(
                base, "POST", f"/api/reservations/{reservation_id}/cancel"
            )
            count("POST /api/reservations/{id}/cancel", status)
            calls += 1
        elif action == "availability":
            check_in = today + timedelta(days=rng.randint(1, 120))
            check_out = check_in + timedelta(days=rng.randint(1, 4))
            status, _ = _request(
                base,
                "GET",
                "/api/rooms/availability?"
                + urllib.parse.urlencode(
                    {
                        "check_in": check_in.isoformat(),
                        "check_out": check_out.isoformat(),
                    }
                ),
            )
            count("GET /api/rooms/availability", status)
            calls += 1
        elif action == "revenue":
            day = today - timedelta(days=rng.randint(0, 30))
            status, _ = _request(
                base,
                "GET",
                "/api/reports/daily-revenue?"
                + urllib.parse.urlencode({"date": day.isoformat()}),
            )
            count("GET /api/reports/daily-revenue", status)
            calls += 1
        elif action == "ticket":
            status, _ = _request(
                base,
                "POST",
                "/api/tickets",
                body={
                    "title": f"Traffic-generated check-in question {index}",
                    "description": "Synthetic traffic ticket generated by scripts/traffic.py.",
                    "reporter": "Reception (traffic script)",
                    "category": "General",
                    "priority": rng.choice(["P3", "P4"]),
                },
            )
            count("POST /api/tickets", status)
            calls += 1
        else:
            params: dict[str, str | int] = {"page": 1, "page_size": 5}
            if rng.random() < 0.5:
                params["last_name"] = "Guest"
            status, _ = _request(
                base, "GET", "/api/reservations?" + urllib.parse.urlencode(params)
            )
            count("GET /api/reservations", status)
            calls += 1

    print(f"Traffic finished: {calls} calls against {base} (seed {args.seed})")
    if read_only:
        print("Note: server is in demo (read-only) mode, so write calls returned 403.")
    for label, total in sorted(outcomes.items()):
        print(f"  {label:<45} {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
