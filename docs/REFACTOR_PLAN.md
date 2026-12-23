# Refactor & Bug Audit Plan

Audit of `aster_stay_sql` on branch `refactor/junior-friendly`.
Score formula: **`(impact + risk) * (6 - effort)`** (higher = do first).

## Prioritised Findings

| # | Score | Location | Type | Finding & Evidence | Impact | Risk | Effort |
|---|---|---|---|---|---|---|---|
| 1 | **45** | `db/seed.py:694-713` | Bug | **`--reset` truncates tables before input validation.** `reset_lab_tables(conn)` runs at line `695` before `seed_database()`/`build_dataset()` validates `rooms/guests/reservations >= 1` (`150-156`). Running `--reset --yes --rooms 0` wipes all 9 tables then exits `1`. *(Confirmed by reading lines `694-713` & `150-156`; not executed destructively against `hotel_lab`.)* | 5 | 4 | 1 |
| 2 | **40** | `db/seed.py:126-142` | Bug | **`_plan_nights` loops forever when `target > window_days`.** `while sum(nights) > window_days` decrements entries only when `> 1`, so `sum(nights)` can never drop below `target`. *Reproduced:* `_plan_nights(10, 5, Random(1))` did not return within `0.5s` (killed via daemon thread timeout). | 4 | 4 | 1 |
| 3 | **35** | `app/routes/api/__init__.py:16`, `app/routes/api/{rooms,reports}.py`, `app/routes/pages/{reservations_pages,reports_pages}.py` | Bug (typing) | **8 `mypy` `arg-type` errors (`date \| None` passed where `date` expected).** `parse_date_param(..., required=True)` returns `date \| None`, so callers cannot satisfy static typing without separate required/optional helpers. *Reproduced:* `mypy app db scripts` reported `8` errors across those 4 caller files. | 3 | 4 | 1 |
| 4 | **30** | `app/services/payments.py:141` | Bug (policy) | **`assert payment_id is not None` outside tests (`S101`).** Violates `AGENTS.md` (assertions can be stripped with `python -O`). Replace with `if payment_id is None: raise RuntimeError(...)`. | 2 | 4 | 1 |
| 5 | **30** | `db/seed.py:126-142`, `209-216` | Bug | **Every room's last checkout lands on the exact same date (`ref + 60d`).** `_plan_nights` splits `slack` into `target` gaps placed *before* each stay, with no trailing gap after the last stay. *Reproduced:* `build_dataset(10, 50, 200, seed=42, reference_date=2026-12-22)` produced `{date(2027, 2, 20)}` as the unique last checkout across all 10 rooms. | 3 | 3 | 1 |
| 6 | **30** | `db/seed.py:318-324` | Bug | **Future bookings pile up in a ~1-hour `created_at` window.** Lead time is `randint(1, 45)` while `check_in` can be up to `ref + 60d`, so any stay where `check_in - lead > latest_created` gets clamped to `[latest_created - 60m, latest_created]`. *Reproduced:* `17` of `19` future non-cancelled bookings in the 200-row seed clustered in `2026-12-21 20:03–21:00`. | 3 | 3 | 1 |
| 7 | **25** | `app/routes/api/__init__.py:31`, `app/routes/pages/reservations_pages.py:173,274`, `app/routes/pages/tickets_pages.py:157`, `app/services/payments.py:246`, `app/services/refunds.py:159` | Needless complexity / defect | **Missing `from exc` on `raise AppError(...)` (`B904`, 6+1 places).** Re-raising without chaining hides the original exception during debugging. *(Also note `app/services/refunds.py:159` catches blind `Exception` instead of `pymysql.MySQLError` — check `payments.py:245` which already catches `pymysql.MySQLError`!)* | 3 | 2 | 1 |
| 8 | **20** | `db/seed.py:144-537` | Needless complexity | **`build_dataset` is ~380 lines using raw positional tuples and 6 manual re-indexing passes.** Accessing `row[9]`, `row[6]`, `res[8]`, etc. makes changes error-prone for a junior dev. Replacing raw tuples with `NamedTuple` keeps full tuple backwards compatibility (`executemany` and `test_seed_and_schema.py` indexing still work!) while making every field readable by name. Splitting out `_renumber_dataset()` also cuts `build_dataset` complexity cleanly. | 4 | 1 | 2 |
| 9 | **12** | `app/services/refunds.py:124,158`, `db/{init,seed,validate_clean_data}.py` | Policy (`BLE001`) | **`# noqa: BLE001` broad catches.** `refunds.py:158` can be narrowed to `pymysql.MySQLError` (matching `payments.py:245`). `refunds.py:124` and CLI `main()` boundaries in `db/{init,seed,validate_clean_data}.py` can catch specific errors or call `logging.exception` — currently relying on `# noqa: BLE001` which `AGENTS.md` flags. | 2 | 1 | 2 |
| 10 | **12** | `app/routes/api/*.py`, `app/services/*.py` | Typing (`ANN001`/`ANN201`) | **Missing type annotations (`58 ANN001`, `44 ANN201`).** Mostly harmless `None`/return annotations and helper arguments; worth fixing gradually rather than in one noisy PR. | 2 | 1 | 2 |
| 11 | **10** | `tests/test_{api,pages,payments,pricing,refunds_revenue,reservations,seed_and_schema}.py` | Lint (`DTZ`) | **`19` naive `datetime` / `date.today()` warnings in tests.** Intentional for MySQL `DATETIME` (naive UTC columns). `date.today()` calls could switch to `pricing.ist_today()` or UTC `now()`, while naive UTC literals match DB values directly. | 1 | 1 | 1 |
| 12 | **8** | `scripts/traffic.py:44`, `app/services/payments.py:117,271`, `app/services/reservations.py:150`, `app/services/tickets.py:239` | Complexity (`C901`/`PLR0912`/`PLR0915`) | **Long functions.** Mostly linear validation/dispatch (`traffic.py` action loop, `update_ticket` field loop). Readable today; splitting excessively risks adding indirection. | 2 | 0 | 3 |

## Verification of the 5 `db/seed.py` review suggestions

1. **Last checkout pile-up:** **CONFIRMED.** All 10 rooms in the 200-booking sample end on `2027-02-20` (`ref + 60d`).
2. **Future bookings `created_at` pile-up:** **CONFIRMED.** `17 / 19` future non-cancelled bookings clamped near `ref_instant - 3h`.
3. **`_plan_nights` infinite loop when `target > window_days`:** **CONFIRMED.** `_plan_nights(10, 5, Random(1))` hung past `0.5s`.
4. **`--reset` truncates before validation:** **CONFIRMED** (by code inspection at `db/seed.py:694-713` vs `150-156`).
5. **`build_dataset` too big / positional tuples:** **CONFIRMED.** ~380 lines with positional tuples and 6 re-indexing loops.

## What is fine — leave alone

- **Transaction & locking design** (`app/services/payments.py`, `refunds.py`, `reservations.py`): gateway calls stay outside DB transactions; lock order is consistently reservation → payment.
- **SQL safety**: every query uses `%s` parameters (f-strings only inject constant column/table whitelists).
- **Schema & clean-data validator** (`db/schema.sql`, `db/validate_clean_data.py`): clear rules, all 18 checks pass.
- **Logging allow-list** (`app/logging_setup.py`): prevents PII leakage cleanly with rotation built in.
- **API/HTML shared service layer**: thin routes calling shared services without duplicating business logic.
- **Intentional missing secondary indexes / unique idempotency key**: part of the SQL investigation lab design.

## Small execution steps (Phase 4 — no commits per user instruction)

1. **Pure refactor:** Add `NamedTuple` row types in `db/seed.py` and extract `_renumber_dataset()` (preserves exact output byte-for-byte — verified by Phase 3 snapshot test!).
2. **Pure refactor:** Add `parse_required_date()` in `app/routes/api/__init__.py` and switch required callers (`0` remaining `arg-type` mypy errors).
3. **Pure refactor:** Replace `assert` in `app/services/payments.py:141`, add `from exc` chaining (`B904`), narrow `app/services/refunds.py:159` to `pymysql.MySQLError`.
4. **Bug fix:** Raise `ValueError` in `_plan_nights` when `target > window_days`.
5. **Bug fix:** Build & validate dataset before `reset_lab_tables(conn)` when `--reset` is passed in `db/seed.py:main`.
6. **Bug fix:** Add a trailing gap (`target + 1` gaps) in `_plan_nights` so rooms don't all end on `ref + 60d`. (Updates `test_current_*` expectation.)
7. **Bug fix:** Spread future booking `created_at` timestamps across `[latest_created - 45d, latest_created]` instead of clamping them into a 1-hour pile-up. (Updates `test_current_*` expectation.)
