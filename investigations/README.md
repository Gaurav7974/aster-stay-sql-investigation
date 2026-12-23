# Project 1 investigation workspace

Blank workspace for the six SQL incident investigations in
`SPEC.md` section 11. Each report is written by Gaurav from evidence gathered
in this system; no reports are pre-filled and no answers are stored here.

## Cases

| File | Ticket text |
|---|---|
| `templates/INC-001.md` | "I was charged twice for one booking." |
| `templates/INC-002.md` | "My money was deducted but the hotel says my booking is pending." |
| `templates/INC-003.md` | "Two of us have been given the same room." |
| `templates/INC-004.md` | "I cancelled and got back less than I expected." |
| `templates/INC-005.md` | "Yesterday's revenue report does not match the gateway total." |
| `templates/PERF-001.md` | "Reservation search is very slow at reception." |

Copy a template to `INC-00X.md` in this folder when you start that case.

## Folders

- `notes/` - scratch notes, query drafts.
- `sql/` - saved `.sql` files for the queries you ran.
- `evidence/` - before/after exports, screenshots, log excerpts.
- `before-after/` - row snapshots taken around any data correction.
- `performance/` - PERF-001 measurements (`EXPLAIN` output, timings).
- `reports/` - finished reports, if you prefer to keep drafts separate.

## Safe data correction procedure (from SPEC.md section 11)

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
