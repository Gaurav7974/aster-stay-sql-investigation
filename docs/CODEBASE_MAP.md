# Codebase Map

Plain-English guide to **Aster Stay Support Lab** — a simulated hotel booking,
payment, refund, IST revenue reporting, and support-ticket app built with
FastAPI, Jinja2, hand-written PyMySQL SQL, and MySQL 8.

## Entry points

- **Web server:** `uvicorn app.main:app --port 8000` (Docker runs `python -m db.init` first, then `uvicorn`).
- **Database setup:** `python -m db.init` (creates DB if missing, applies `db/schema.sql`).
- **Synthetic data seed:** `python -m db.seed [--reset --yes] [--rooms N] [--guests N] [--reservations N]`.
- **Clean-data validator:** `python -m db.validate_clean_data` (18 rule checks, exit 0 = zero violations).
- **Traffic generator:** `python -m scripts.traffic --base-url http://127.0.0.1:8000 --requests 60`.
- **Tests:** `pytest -q` (uses isolated `hotel_lab_test` DB, never `hotel_lab`).

## Folders and modules

### `app/` (FastAPI app, middleware, config, mock gateway)
- `app/config.py` — Reads env vars on demand (`APP_MODE`, `DB_*` or `MYSQL_URL`/`DATABASE_URL`, `GATEWAY_*`, `LOG_FILE`, `SEED_*`).
- `app/db.py` — Opens PyMySQL `DictCursor` connections pinned to UTC (`+00:00`) and `READ COMMITTED`.
- `app/errors.py` — `AppError(status_code, code, message)` used across services and handlers.
- `app/gateway_mock.py` — Mock payment/refund gateway using its own DB connection and commits (`success | decline | timeout_after_charge`).
- `app/logging_setup.py` — Rotating JSON-lines logger (`5 MB × 2`), request-id `ContextVar`, allow-listed fields only (no PII).
- `app/main.py` — Creates FastAPI app, registers middleware (`X-Request-ID`, logging, `demo` read-only guard), error handlers, and routers.
- `app/serializers.py` — Converts `Decimal`, `date`, and `datetime` to JSON-safe strings (`"1234.50"`, ISO dates/UTC `Z`).
- `app/templating.py` — Jinja2 setup, formatting filters (`money`, `dt_ist`, `badge_class`, etc.), and `render()` helper.

### `app/routes/api/` (thin JSON adapters under `/api` + `/health`)
- `app/routes/api/__init__.py` — `json_response()`, `parse_required_date()`, and `parse_date_param()` helpers.
- `app/routes/api/health.py` — `GET /health`: runs `SELECT 1`, returns mode (`lab` or `demo`) or `503`.
- `app/routes/api/guests.py` — `POST /api/guests`.
- `app/routes/api/rooms.py` — `GET /api/rooms/availability`.
- `app/routes/api/reservations.py` — Create, search, get, cancel, check-in, check-out endpoints.
- `app/routes/api/payments.py` — `POST /api/reservations/{id}/payments` and `POST /api/payments/{id}/verify`.
- `app/routes/api/reports.py` — `GET /api/reports/daily-revenue`.
- `app/routes/api/tickets.py` — Create, list, get, patch tickets, and `POST /api/tickets/{id}/events`.

### `app/routes/pages/` (server-rendered HTML forms calling the same services)
- `app/routes/pages/dashboard.py` — `GET /` (arrivals, departures, pending bookings, SLA-risk tickets).
- `app/routes/pages/reservations_pages.py` — List/search, new booking form, detail page, pay/verify/cancel/check-in/out actions.
- `app/routes/pages/tickets_pages.py` — List, new ticket form, detail page, add note, update status/priority.
- `app/routes/pages/reports_pages.py` — `GET /reports/daily-revenue`.

### `app/services/` (all business rules and SQL)
- `app/services/common.py` — `transaction()` context manager, `lock_reservation()`, `lock_payment()`, `log_rollback()`, `validate_pagination()`.
- `app/services/pricing.py` — `Decimal` half-up rounding, 12% tax, IST↔UTC helpers, 48h cancellation refund rule.
- `app/services/rooms.py` — Stay-date validation and overlap-based room availability query.
- `app/services/guests.py` — Guest input validation and insert helper.
- `app/services/reservations.py` — Room-locked booking creation, search, status transitions, dashboard lists.
- `app/services/payments.py` — Two-transaction idempotent charge flow, timeout→`UNKNOWN` handling, and gateway verification.
- `app/services/refunds.py` — Locked cancellation, refund calculation, gateway refund call outside transaction, status update.
- `app/services/revenue.py` — Daily revenue query bounded by IST calendar day converted to UTC.
- `app/services/sla.py` — P1–P4 response/resolution SLA target and `on_track | at_risk | breached | met` calculation.
- `app/services/tickets.py` — Ticket CRUD, status/priority change audit events, and SLA attachment.

### `db/`, `scripts/`, `docker/`, `tests/`
- `db/schema.sql` — 9 InnoDB tables with `DECIMAL(10,2)` money, UTC `DATETIME`, `CHECK` constraints, FKs (`RESTRICT`).
- `db/init.py` — Creates DB if missing and executes statements in `db/schema.sql`.
- `db/seed.py` — Deterministic synthetic dataset generator using `NamedTuple` row types and `_renumber_dataset()` (`300` rooms, `5,000` guests, `50,000` bookings by default).
- `db/validate_clean_data.py` — 16 SQL checks + 2 Python Counter checks for gateway matching.
- `scripts/traffic.py` — Stdlib-only API traffic generator for a running server.
- `docker/mysql-init/01-init.sql` — Creates `hotel_lab_test` and grants `hotel_app` access on first container init.
- `tests/` — `conftest.py` (isolated `hotel_lab_test` fixtures) + 9 test modules (`62` tests total).

### Skipped from line-by-line review
- `app/templates/*.html`, `app/static/style.css`, `app/static/favicon.svg`, `docs/screenshots/*.png`, `.venv/`, caches.

## Data model (9 InnoDB tables)

- `guests` (1) → `reservations` (many) ← (1) `rooms`
- `reservations` (1) → `payments` (many) → `refunds` (many, also FK to `reservations`)
- `gateway_transactions` — independent settlement ledger (no FK; matched by `idempotency_key` and `gateway_ref`)
- `reservations` (0..1) → `tickets` (many) → `ticket_events` (many) and `data_corrections` (many)
- Intentionally no unique index on `payments.idempotency_key` and no extra secondary indexes.

## One traced request: `POST /api/reservations/{id}/payments`

1. `app/main.py:71` — `request_context` assigns/echoes `X-Request-ID`, logs `request_start`, enforces `APP_MODE=demo` (`403`).
2. `app/routes/api/payments.py:10` — Reads `Idempotency-Key` header, calls `payments.pay_reservation()`.
3. `app/services/payments.py:118` — Validates header format (`validate_idempotency_key`).
4. `app/services/payments.py:121-137` — **Transaction A**: locks reservation `FOR UPDATE`, replays existing key if found (or rejects key reuse across reservations), otherwise inserts `PENDING` payment (`_insert_pending`) and commits.
5. `app/services/payments.py:146` — Calls `gateway_mock.charge()` **outside** any DB transaction (`app/gateway_mock.py:80`); gateway commits to `gateway_transactions` on its own connection.
6. `app/services/payments.py:147-178` — If `GatewayTimeout` is raised, marks payment `UNKNOWN` in a new transaction and raises `504 GATEWAY_TIMEOUT`.
7. `app/services/payments.py:192-244` — **Transaction B**: locks reservation then payment (fixed lock order), sets payment `SUCCESS` + reservation `CONFIRMED` (or payment `FAILED`).
8. `app/services/payments.py:268` — Returns `{"payment": ..., "reservation": ...}` serialized by `app/routes/api/__init__.py:12` (`json_response`).
9. `app/main.py:96` — Middleware logs `request_end` with status and `duration_ms`, attaches `X-Request-ID`.

## `UNVERIFIED` items

- `UNVERIFIED:` Live MySQL restart mid-payment and disk-full behavior have not been tested.
- `UNVERIFIED:` Interactive browser check on the updated CSS (`dashboard.html`, `style.css`) has not been re-run.
- `UNVERIFIED:` Fresh `pip install -r requirements.txt` against Python `3.12` (local machine has `3.11`, `3.13`, `3.14`).
