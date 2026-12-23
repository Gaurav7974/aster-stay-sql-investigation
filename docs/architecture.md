# Architecture

Plain layered FastAPI application. Both the JSON API and the HTML pages call
the same service functions; routes never contain business logic or SQL.

```text
HTTP ──► app/routes/api/* ──────┐
     └─► app/routes/pages/* ────┴─► app/services/* ──► PyMySQL ──► MySQL 8
                                        │
                                        └─► app/gateway_mock.py ──► (own connection)
middleware (app/main.py): request id · JSON request logging · demo read-only guard
```

## Layers

- **`app/routes/api/`** — thin adapters: parse input (Pydantic models, strict
  date strings), call one service, serialise via `app/serializers.py`
  (`Decimal` → `"1234.50"` strings, dates → ISO). Validation failures become
  HTTP 400 with the standard error shape, overriding FastAPI's default 422.
- **`app/routes/pages/`** — server-rendered flows (dashboard, booking
  create/pay/cancel/check-in/out, tickets, revenue). Forms post back to page
  routes, which call the same services as the API, then redirect (303) with a
  notice, or re-render with the error and request id.
- **`app/services/`** — all business rules and SQL:
  `pricing` (money/tax/IST/refund math, single source of truth), `rooms`
  (availability), `reservations`, `payments`, `refunds`, `revenue`,
  `guests`, `tickets`, `sla`, plus `common` rollback logging.
- **`app/db.py`** — one connection factory: UTC session, READ COMMITTED,
  dict cursors, timeouts. Every service opens short-lived connections.
- **`app/gateway_mock.py`** — the mock gateway. It uses its **own** connection
  and commits independently, returns the same transaction for a repeated
  idempotency key, and supports `success | decline | timeout_after_charge`
  plus artificial delay (`GATEWAY_DELAY_MS`).

## Transactions and locking

The invariant that matters most: **never hold a database transaction open
across the gateway call**, and always lock rows in the same order
(reservation first, then payment) to avoid deadlocks.

- **Create booking** — one transaction at READ COMMITTED: lock the room row
  `FOR UPDATE`, verify guest/room exist, check overlap
  (`existing.check_in < requested_out AND existing.check_out > requested_in`
  over `PENDING/CONFIRMED/CHECKED_IN`), insert `PENDING` with the room's
  current rate copied in. Concurrent creators serialise on the room lock.
- **Pay** — Transaction A locks the reservation: replay if the idempotency
  key exists; reject if a `PENDING/UNKNOWN/SUCCESS` payment blocks a new key;
  reject non-`PENDING` reservations; insert the `PENDING` payment; commit.
  Then call the gateway **outside** any transaction. Transaction B locks
  reservation + payment and finalises both together (payment
  `SUCCESS` + reservation `CONFIRMED`, or payment `FAILED`), guarded by
  `status = 'PENDING'`. A gateway timeout marks the payment `UNKNOWN` and
  returns 504; nothing may charge again until `verify` reconciles it with
  the gateway record.
- **Cancel** — lock the reservation; reject non-cancellable statuses and
  in-flight (`PENDING/UNKNOWN`) payments; compute the refund from SUCCESS
  payments minus already-refunded amounts; insert `CANCELLED` + `PENDING`
  refund in one commit; call the gateway refund outside the transaction;
  record `SUCCESS`/`FAILED`. A second cancel sees status `CANCELLED` and is
  rejected, so it cannot refund twice.
- **Verify** — look the charge up in `gateway_transactions` by idempotency
  key, then finalise payment + reservation together. `UNKNOWN` with no
  gateway record means no money moved → `FAILED` (retryable with a new key);
  `PENDING` with no record may still be in flight → left unchanged.

Money is `Decimal` end to end (`ROUND_HALF_UP`, 2dp); IST↔UTC conversion uses
a fixed `+05:30` offset (India has no DST), and the revenue report converts
the IST calendar day to UTC bounds in Python.

## Errors, logging, demo mode

- Every error response is `{"error": {"code", "message"}, "request_id"}` for
  the API, or an HTML page showing the same code + request id. Unexpected
  exceptions become a generic 500 (details only in the log as
  `unhandled_error`), never a stack trace to the user.
- `X-Request-ID` is accepted (sanitised) or generated, echoed on every
  response, and stamped on every log line via a context variable.
- Logging is one JSON object per line (`logs/app.log`, rotated at 5 MB × 2
  backups) with allow-listed fields only. Names, emails and phone numbers are
  never logged — the formatter drops anything outside the allow-list, and a
  test proves it.
- `APP_MODE=demo` is enforced in middleware before routing: non-GET/HEAD/
  OPTIONS get 403 `DEMO_READ_ONLY`, and templates hide write actions. The
  app never seeds or resets data on startup in either mode.

## Testing strategy

`tests/` runs against the isolated `hotel_lab_test` database: pure unit tests
for pricing/SLA, service tests for races (real threads, gateway delay to
widen windows), TestClient tests for the HTTP contract and demo mode, page
tests for the HTML flows, and seed/schema tests that re-run the clean-data
validator on a small seeded database. Nothing in the suite touches
`hotel_lab`.
