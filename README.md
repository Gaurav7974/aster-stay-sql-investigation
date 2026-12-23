# Aster Stay Support Lab (Project 1 foundation)

A small simulated hotel booking system built as a training lab for support
investigation work. It models bookings, payments, refunds, revenue reporting
and support tickets on hand-written SQL against MySQL 8 — deliberately plain
code so every query and transaction stays visible.

> **Disclosure:** This is a simulated system with synthetic data. "Aster Stay"
> is an invented brand; there is no connection to any real hotel, payment
> gateway or product. Nothing here is production support experience.

## What this is

Project 1 of the Hotel Booking Support Lab: the clean, correct baseline
(version 1.0) that later investigation exercises are built on. It includes:

- FastAPI JSON API + server-rendered Jinja2 pages sharing one service layer
- MySQL 8 schema with hand-written, parameterised PyMySQL SQL (no ORM)
- Mock payment gateway with idempotent charges and timeout simulation
- Deterministic synthetic dataset: 300 rooms, 5,000 guests, 50,000 bookings
- JSON-line logging with per-request correlation ids
- Automated tests covering pricing, overlaps, races, idempotency, timeouts,
  refund boundaries, IST revenue dates, validation and seed rules
- A blank Project 1 investigation workspace (`investigations/`) — templates
  only, no answers

Fault-planting, investigation reports, log-analysis RCAs (Project 2) and the
release workflow (Project 3) are separate exercises and are **not** in this
folder.

## Quick start (Docker)

Prereqs: Docker with Compose v2.

```bash
cp .env.example .env        # adjust passwords/ports if you like
docker compose up -d --build
curl http://127.0.0.1:8000/health
```

The app container applies the schema on start (idempotent) but never seeds
automatically. Seed the synthetic dataset once:

```bash
docker compose exec app python -m db.seed
docker compose exec app python -m db.validate_clean_data
```

Open http://127.0.0.1:8000 — dashboard, reservations, tickets, revenue.

Run the tests (they use an isolated `hotel_lab_test` database):

```bash
docker compose exec app python -m pytest -q
```

## Quick start (local Python)

Prereqs: Python 3.11+, MySQL 8 reachable (the Compose `db` service works:
`docker compose up -d db`).

```powershell
python -m venv .venv        # Python 3.11+
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # set DB_PORT=3307 for the Compose MySQL
python -m db.init
python -m db.seed
python -m db.validate_clean_data
uvicorn app.main:app --port 8000
```

For public hosting, set `APP_MODE=demo` (blocks all non-GET requests with `403 DEMO_READ_ONLY`), use strong DB passwords, and run `python -m db.seed` once. The container binds to `${PORT:-${APP_PORT:-8000}}` and parses `MYSQL_URL` / `DATABASE_URL` when `DB_HOST` is unset. See `.env.example` for all settings.

## Screenshots

![Dashboard](docs/screenshots/dashboard-desktop.png)
![Booking detail](docs/screenshots/reservation-detail-desktop.png)
![Dashboard on mobile](docs/screenshots/dashboard-mobile.png)

Captured from a local run against the seeded dataset.

## Layout

```text
app/
  main.py            middleware (request id, JSON logging, demo guard), errors
  config.py  db.py   environment config; UTC + READ COMMITTED connections
  logging_setup.py   JSON-lines logging (no personal data)
  gateway_mock.py    mock gateway on its own connection/commits
  routes/api/        JSON endpoints (prefix /api)
  routes/pages/      HTML pages
  services/          pricing, reservations, payments, refunds, revenue, tickets, SLA
  templates/  static/ Jinja2 + one plain CSS file
db/
  schema.sql  init.py  seed.py  validate_clean_data.py
scripts/traffic.py   generates normal API traffic against a running server
tests/               pytest suite (isolated hotel_lab_test database)
investigations/      blank Project 1 workspace (templates + evidence folders)
docs/                database, architecture and Project 1 lab guide
```

More detail: [docs/architecture.md](docs/architecture.md),
[docs/database.md](docs/database.md).

## Project 1 investigations

The workspace in [`investigations/`](investigations/README.md) holds blank
templates for INC-001…INC-005 and PERF-001 plus folders for notes, SQL,
evidence and before/after snapshots. Reports are written from evidence
gathered in this system; no case answers are stored in this repository.

## Business rules implemented

- Status flow `PENDING → CONFIRMED → CHECKED_IN → CHECKED_OUT`,
  `PENDING|CONFIRMED → CANCELLED`; anything else is rejected (409).
- `total = nights × nightly_rate × 1.12`, `Decimal` half-up to 2 places;
  the nightly rate is copied onto the reservation at booking time.
- No overlapping `PENDING/CONFIRMED/CHECKED_IN` stays per room; back-to-back
  stays are allowed; creation locks the room row inside one transaction.
- Payments are idempotent (`Idempotency-Key` header): retries replay the
  original result and never charge twice. Gateway timeouts leave the payment
  `UNKNOWN` (504) until verified — never blind-retry.
- Cancellation ≥48h before 14:00 IST check-in refunds everything paid; later
  cancellations retain one night including tax (never below zero, never more
  than was paid). Cancelling twice cannot refund twice.
- Daily revenue is counted on the IST calendar date of the successful
  payment/refund timestamps (stored UTC, connections pinned to `+00:00`).
- Validation errors return HTTP 400 (not FastAPI's default 422) with
  `{"error": {"code", "message"}, "request_id"}`.

## Verified state

- `pytest`: 57 tests passing (pricing/rounding, availability boundaries,
  concurrent booking, idempotent + concurrent payments, gateway
  timeout→verify, refund 48h boundaries, double cancel, IST midnight revenue,
  invalid transitions, API contract, demo mode, schema constraints, seed rules).
- `python -m db.validate_clean_data`: all 18 rule checks pass with zero
  violations on the full 50,000-booking seed.
- Browser-verified: create booking → pay → confirmed flow, dashboard/tickets/
  revenue pages, mobile layout with no horizontal page overflow, no console
  errors.
- Docker-verified: app container (non-root user) serves `/health` in lab mode;
  with `APP_MODE=demo` writes return 403 and the UI hides write actions.

## Known limits

- Single-process lab app: no auth, no pagination cursors, no rate limiting.
  `APP_MODE=demo` is a safety switch for public demos, not access control.
- The mock gateway shares the lab database (its own connection and commits,
  like an external settlement feed) — not a real gateway integration.
- No secondary indexes beyond PKs, unique columns and FK indexes, by design:
  measuring and fixing slow search is the PERF-001 exercise.
- Logs are rotating JSON lines in `logs/app.log` (`RotatingFileHandler`, 5 MB max, 2 backups).
- Dates for check-in are not restricted to the future in the API (the UI
  defaults to today IST); the 48h refund rule uses the actual cancel time.

## Who wrote what

The application foundation in this folder (schema, services, API, pages,
seed, tests, docs) was written with AI assistance. The investigation reports,
root-cause analyses and customer replies for Project 1 are Gaurav's own work
and are intentionally not included in this baseline repository.

## License

Released under the [MIT License](LICENSE).
