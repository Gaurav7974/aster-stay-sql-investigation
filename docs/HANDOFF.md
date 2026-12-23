# Handoff — Project 1 foundation (clean baseline)

State of this folder (`aster_stay_sql/`) when handed over. Root `SPEC.md` and
`project-2/` were not modified.

## Implemented

- **Schema** (`db/schema.sql`, applied by `db/init.py`): 9 InnoDB tables,
  `DECIMAL(10,2)` money, UTC `DATETIME`, FKs RESTRICT, CHECK constraints,
  deliberately no unique idempotency keys and no secondary indexes beyond
  PK/unique/FK indexes.
- **Services** (`app/services/`): pricing (Decimal half-up, 12% tax, IST
  bounds, 48h refund rule), rooms/availability, reservations (room-row lock,
  overlap check, transitions), payments (two-transaction idempotent flow,
  gateway call outside transactions, `UNKNOWN` on timeout, verify),
  refunds/cancel, IST daily revenue, guests, tickets + SLA timers.
- **Mock gateway** (`app/gateway_mock.py`): own connection + independent
  commits, idempotent replay, `success|decline|timeout_after_charge`,
  `GATEWAY_DELAY_MS`.
- **API** (`/api/...` + `/health`): all SPEC §7 endpoints including cancel;
  HTTP 400 validation with `{"error":{code,message},"request_id"}`.
- **Pages**: dashboard (arrivals/departures/pending/SLA-risk tickets),
  reservation search/new/detail with pay/cancel/check-in/check-out/verify and
  raise-ticket, tickets list/new/detail with notes and status/priority
  updates, IST revenue report. No "fix data" UI.
- **Logging**: JSON lines to `logs/app.log`, request-id correlation,
  allow-listed fields only (never names/emails/phones — test-enforced).
- **Demo mode**: `APP_MODE=demo` blocks all non-GET with 403 and hides write
  UI; startup never seeds/resets in either mode.
- **Seed** (`db/seed.py`): deterministic; 300 rooms (per-room rates jittered
  around type base rates), 5,000 guests (Faker `en_IN` names cleaned of
  titles, natural `example.com` emails, realistic `+91` mobiles), 50,000
  reservations over `[ref−730d, ref+60d]` with ids/refs in creation order,
  matching payments/refunds/gateway rows. Guarded `--reset --yes`.
- **Validator** (`db/validate_clean_data.py`): 18 rule checks over the seeded
  data; exit 0 only with zero violations.
- **Traffic** (`scripts/traffic.py`): normal API traffic generator (stdlib only).
- **Investigations workspace**: blank templates for INC-001…005 + PERF-001 and
  evidence folders. No answers, queries, hints or planted faults anywhere.
- **Docker**: Compose `db` (MySQL 8.0, healthcheck) + `app` (non-root
  `appuser`, schema init on start, no auto-seed).
- **Docs**: `README.md`, `SETUP.md`, `DEPLOYMENT.md`, `docs/database.md`
  (Mermaid ER), `docs/architecture.md`, `docs/aster_stay_sql.md`, screenshots in
  `docs/screenshots/`.

## Actually verified (all run, not assumed)

- `pytest -q` → **56 passed** (1 warning: upstream starlette/httpx
  deprecation notice). Covers SPEC §14 minimums plus API contract, demo
  mode, pages, schema constraints/index policy, seed determinism + rules,
  logging hygiene.
- Clean-data validator on the full seed → **all 18 checks PASS**, e.g.
  300 rooms / 5,000 guests / 50,000 reservations / 50,042 payments /
  1,657 refunds / 51,699 gateway transactions (`SEED_REFERENCE_DATE=2026-12-22`).
- Live server + `scripts.traffic` (61 calls: guests/bookings/payments/
  cancels/searches/revenue/tickets all behaving).
- Browser (desktop 1440px + mobile 390px): dashboard, create-booking → pay →
  confirmed flow completed; no console errors; no page-level horizontal
  overflow on dashboard/reservations/tickets/revenue/new-booking at 390px
  (tables scroll inside their wrappers). Screenshots saved.
- Docker: image builds, container runs as `appuser`, `/health` OK in lab
  mode; with `APP_MODE=demo`, health reports `demo`, POST returns
  `403 DEMO_READ_ONLY`, banner shown and write links hidden.
- Lab database left pristine: freshly reseeded, 0 tickets, 0 test/traffic
  guests, log file cleared. Containers left running (`hotel_lab_app`,
  `hotel_lab_mysql`) in lab mode. The only local processes are those
  containers; no stray uvicorn on port 8000 (a leftover one was found and
  killed during verification — see SETUP troubleshooting).

## Interpretations worth knowing (documented, consistent everywhere)

- Cancel at exactly `check-in 14:00 IST − 48h` still gets a full refund
  ("at least 48 hours before"); one second later the late rule applies.
- Cancellation is rejected while a payment is `PENDING/UNKNOWN` — verify first.
- Search `from`/`to` filter on `check_in`, inclusive; partial, case-insensitive
  matches for ref/phone/last name (MySQL default collation performs the
  case folding).
- Clean seed convention: paid cancellations always have a SUCCESS refund;
  tests and the validator encode this.
- No past-check-in rejection in the API (UI defaults dates sensibly).

## Known limits / not checked

- No auth, TLS, log rotation, rate limiting or connection pooling — lab scope.
- Single uvicorn process; SQLite-style multi-worker caveats do not apply
  (MySQL row locks are the concurrency mechanism and are tested).
- Load/performance beyond the test suite was not measured; PERF-001 is the
  exercise that measures search.
- Not tested: MySQL restart mid-payment, disk-full, or multi-host behaviour.

## Next step (separate session, by design)

Tag this baseline `v1.0`, then a separate session plants the Project 1
faults per SPEC §10 (answer key outside the repo) and Gaurav investigates
using `investigations/`. Project 2 (logs/Postman) and Project 3 (release)
build on this baseline later; the ticket/SLA foundation they need is in place.
