# Project 1 — SQL incident investigation workspace

This folder contains the **clean baseline** (tagged conceptually as v1.0)
plus a blank investigation workspace. Faults for the six cases are planted
in a separate exercise, before investigation begins; they are not present in
this baseline, and no answers, queries or hints are stored here.

## Workspace

[`investigations/`](../investigations/README.md)

| Case | Complaint (ticket text) | Template |
|---|---|---|
| INC-001 | "I was charged twice for one booking." | `investigations/templates/INC-001.md` |
| INC-002 | "My money was deducted but the hotel says my booking is pending." | `investigations/templates/INC-002.md` |
| INC-003 | "Two of us have been given the same room." | `investigations/templates/INC-003.md` |
| INC-004 | "I cancelled and got back less than I expected." | `investigations/templates/INC-004.md` |
| INC-005 | "Yesterday's revenue report does not match the gateway total." | `investigations/templates/INC-005.md` |
| PERF-001 | "Reservation search is very slow at reception." | `investigations/templates/PERF-001.md` |

Copy a template to `investigations/INC-00X.md` to start a case. Supporting
material lives in `notes/`, `sql/`, `evidence/`, `before-after/`,
`performance/` and `reports/` — all intentionally without pre-filled content.

Each INC template follows the required structure: complaint, questions for
the reporter, at least two hypotheses, queries with results, confirmed facts,
still-unverified items, affected-record count query, root cause, data
correction (or why none is needed), validation, permanent fix, customer reply.
A complaint may turn out to be correct system behaviour — proving that is a
valid result. PERF-001 additionally requires before/after `EXPLAIN` /
`EXPLAIN ANALYZE` measurements on the same data and the write/storage cost of
the change.

## Safe data correction procedure

Follow this sequence for any manual data correction:

1. Find the exact rows with a `SELECT`.
2. `START TRANSACTION;`
3. Save the before values.
4. `UPDATE` by primary key only.
5. Check the affected row count.
6. `SELECT` again.
7. `COMMIT` if correct, otherwise `ROLLBACK`.
8. Record it in `data_corrections` with the ticket ID, in the same transaction.

Never delete payment rows. A real second charge needs a refund. Only a
duplicate database record with no second charge is marked `VOID_DUPLICATE`.

## Clean-baseline guarantees to investigate against

`python -m db.validate_clean_data` proves the seeded baseline obeys every
business rule (pricing, overlaps, paid-in-full, refund policy and caps,
gateway matching, timestamp ordering). If a rule appears broken later, it
was broken after this baseline — that contrast is the starting evidence for
each case. The schema deliberately has no unique constraint on payment
idempotency keys and no secondary indexes beyond PK/unique/FK indexes, so
both duplicate detection and slow-search measurement are real work, not
pre-solved.

## What is not here (by design)

- No planted faults, answer keys or injection scripts in this repository.
- No Project 2 material (log RCAs, Postman collection) — that lives with
  Project 2.
- No Project 3 material (release workflow, SLA workbook).
- No "fix data" UI button: corrections are made in SQL, as in Project 1.
