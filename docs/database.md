# Database

MySQL 8, InnoDB, `utf8mb4` / `utf8mb4_0900_ai_ci`. Schema source:
[`db/schema.sql`](../db/schema.sql), applied idempotently by `db/init.py`
(`CREATE TABLE IF NOT EXISTS` — re-running never drops or alters data).

## Rules baked into the schema and connections

- Money is `DECIMAL(10,2)` everywhere; never float.
- Timestamps are `DATETIME` stored in UTC. Every application connection runs
  `SET SESSION time_zone = '+00:00'` and `READ COMMITTED`
  (`app/db.py`), and the Compose MySQL server defaults to `+00:00` too.
- Foreign keys are `ON DELETE RESTRICT ON UPDATE RESTRICT`.
- `CHECK` constraints: `check_out > check_in`, non-negative money, and the
  status/priority/type enumerations below.
- **Deliberately no unique constraint** on `payments.idempotency_key` or
  `gateway_transactions.idempotency_key` — duplicate-key behaviour is part of
  the behaviour under study, and the services enforce idempotency by locking
  and replay instead.
- **Deliberately no secondary indexes** beyond primary keys, the unique
  columns (`room_number`, `booking_ref`, `ticket_ref`, `gateway_ref`) and the
  indexes MySQL creates for foreign keys. Slow-search measurement and fixing
  is the PERF-001 exercise.

## Tables

| Table | Purpose | Key constraints beyond PK |
|---|---|---|
| `guests` | Guest master data | — |
| `rooms` | 300 rooms; `room_number` unique; per-room `nightly_rate` | rate ≥ 0 |
| `reservations` | Bookings; `booking_ref` unique; `nightly_rate` copied at booking time; `total_amount` incl. tax | FK guest/room; dates; status check |
| `payments` | Payment attempts; `idempotency_key` **not** unique; `gateway_txn_id` links to the gateway record | FK reservation; amount ≥ 0; status check |
| `refunds` | Refunds; `payment_id` links the SUCCESS payment being refunded; `gateway_refund_id` links the gateway record | FK reservation/payment |
| `gateway_transactions` | The mock gateway's own settlement record (like an external report) | `gateway_ref` unique; type/status checks |
| `tickets` | Support tickets; `reservation_id` nullable | `ticket_ref` unique; priority/status checks |
| `ticket_events` | Ticket timeline (notes, status/priority changes) | FK ticket |
| `data_corrections` | Audit trail for manual data fixes: table, record, before/after JSON, reason, performer, ticket | FK ticket |

Status values:

- reservations: `PENDING, CONFIRMED, CHECKED_IN, CHECKED_OUT, CANCELLED`
- payments: `PENDING, SUCCESS, FAILED, UNKNOWN, VOID_DUPLICATE`
- refunds: `PENDING, SUCCESS, FAILED`
- gateway_transactions: type `CHARGE, REFUND`; status `SUCCESS, DECLINED`
- tickets: `NEW, IN_PROGRESS, WAITING_ON_CUSTOMER, ESCALATED, RESOLVED, CLOSED`
- priority: `P1, P2, P3, P4`

## Relationships

`gateway_transactions` intentionally has **no foreign key** to `payments` or
`refunds`: like a real gateway settlement report it is linked by
`idempotency_key` (charges/refunds) and by the `gateway_txn_id` /
`gateway_refund_id` references stored on our side. That independence is what
makes reconciliation a meaningful check.

```mermaid
erDiagram
    guests ||--o{ reservations : "places"
    rooms ||--o{ reservations : "hosted_in"
    reservations ||--o{ payments : "paid_by"
    reservations ||--o{ refunds : "refunded_by"
    payments ||--o{ refunds : "refunded_via"
    reservations ||--o{ tickets : "linked_to"
    tickets ||--o{ ticket_events : "has"
    tickets ||--o{ data_corrections : "records"
    gateway_transactions }o--|| payments : "settles_by_idempotency_key_no_fk"
```

## Seed invariants

`db/seed.py` builds the dataset so that, before any fault exists:

- no two active (`PENDING/CONFIRMED/CHECKED_IN`) stays overlap per room;
- `CONFIRMED/CHECKED_IN/CHECKED_OUT` bookings are paid in full by SUCCESS
  payments; `PENDING` bookings have none;
- refunds exist only for paid cancellations, never exceed payments, and
  equal the 48-hour policy amount;
- every payment/refund attempt has exactly one matching gateway record;
- record ids increase with `created_at`, as in a real system.

`python -m db.validate_clean_data` re-checks all of the above with SQL and
returns a non-zero exit code if any rule is violated.
