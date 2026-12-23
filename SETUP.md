# Setup

Two supported ways to run the lab: fully in Docker (recommended), or local
Python against a Compose-provided MySQL.

## Prerequisites

- Docker + Docker Compose v2 (for the `db` service at minimum)
- Python 3.11+ (local path only)
- A free host port for MySQL (default 3307) and the app (default 8000)

## Option A — Docker (app + database)

```bash
cp .env.example .env
docker compose up -d --build
```

- MySQL 8.0 starts as `hotel_lab_mysql`, published on `DB_HOST_PORT` (3307),
  database `hotel_lab`, user `hotel_app` (password from `.env`).
- The `app` container runs `python -m db.init` on start (idempotent schema:
  `CREATE TABLE IF NOT EXISTS`) and then serves uvicorn on 8000.
  Seeding is **never** automatic.

Seed and verify:

```bash
docker compose exec app python -m db.seed
docker compose exec app python -m db.validate_clean_data
curl http://127.0.0.1:8000/health   # {"status":"ok","database":"ok","mode":"lab"}
```

Stop everything (data volume is kept):

```bash
docker compose down
```

`docker compose down -v` also deletes the MySQL volume and all lab data.
Only do that if you intend to reseed from scratch.

## Option B — Local Python + Compose MySQL

```bash
docker compose up -d db
python -m venv .venv                # Python 3.11+
.\.venv\Scripts\Activate.ps1        # Windows; source .venv/bin/activate on POSIX
pip install -r requirements.txt
cp .env.example .env                # keep DB_HOST=127.0.0.1, DB_PORT=3307
python -m db.init
python -m db.seed
python -m db.validate_clean_data
uvicorn app.main:app --port 8000 --reload
```

`python -m db.init` creates the configured database if missing and applies
`db/schema.sql`. It never drops tables or data.

## Seeding

```bash
python -m db.seed                                  # empty DB only; defaults 300/5000/50000
python -m db.seed --rooms 20 --guests 100 --reservations 2000 --seed 7
python -m db.seed --reset --yes                    # truncate lab tables, then seed
```

- `--reset` requires `--yes` and refuses databases whose name is not a
  `hotel_lab` lab database (e.g. it refuses `hotel_lab_test` and anything
  unrelated). Without `--reset`, seeding a non-empty database changes nothing
  and exits with an error.
- `SEED_REFERENCE_DATE` (`.env`) pins the "today" the dataset is built
  around; timestamps are all ≤ that date 00:00 UTC. Leave empty to use the
  IST date of the run. `SEED_RANDOM_SEED` makes a run reproducible.
- Dataset shape: per-room non-overlapping stay timelines over
  `[reference − 730d, reference + 60d]`, ~5% cancellations (~65% previously
  paid), ~10% of future stays `PENDING`, a small share of failed payment
  attempts. Every payment/refund attempt has a matching gateway record.
  Record ids are assigned in booking-creation order, as in a real system.

Verify a seeded database at any time:

```bash
python -m db.validate_clean_data [--reference-date YYYY-MM-DD]
```

Exit code 0 means every business-rule check found zero violating rows.

## Tests

```bash
python -m pytest -q
```

Tests run against `TEST_DB_NAME` (default `hotel_lab_test`, must end in
`_test`). The suite creates that schema if needed and truncates/reseeds tiny
fixtures per test; it never touches the `hotel_lab` database. Concurrency
tests use real threads against MySQL.

## Traffic generator

With the server running:

```bash
python -m scripts.traffic --base-url http://127.0.0.1:8000 --requests 60 --seed 11
```

It creates synthetic guests/bookings, pays and cancels some, searches, reads
revenue and raises simple tickets — normal-looking rows and log lines. In
demo mode the writes return 403 (the summary says so). Note this adds rows to
the lab database; reseed with `--reset --yes` to return to the pristine seed.

## Environment variables

See [`.env.example`](.env.example) for the annotated list. The important ones:

| Variable | Meaning |
|---|---|
| `APP_MODE` | `lab` (writes allowed) or `demo` (read-only; non-GET returns 403) |
| `APP_PORT` | uvicorn port (8000) |
| `DB_HOST` / `DB_PORT` / `DB_USER` / `DB_PASSWORD` / `DB_NAME` | MySQL connection (`127.0.0.1:3307` on host, `db:3306` in Compose) |
| `TEST_DB_NAME` | Isolated pytest database; must end in `_test` |
| `GATEWAY_MODE` | `success` \| `decline` \| `timeout_after_charge` |
| `GATEWAY_DELAY_MS` | Artificial gateway latency (widens race windows) |
| `LOG_FILE` | JSON-lines log path (default `logs/app.log`) |
| `SEED_REFERENCE_DATE` / `SEED_RANDOM_SEED` | Seed reproducibility |
| `DB_HOST_PORT` / `APP_HOST_PORT` | Host ports published by Compose |
| `MYSQL_ROOT_PASSWORD` / `MYSQL_PASSWORD` | Compose-only MySQL credentials — change them |

Never commit `.env`. The provided passwords are local-lab defaults only.

## Troubleshooting

- **`Address already in use` on 8000/3307:** something else owns the port — a
  leftover local uvicorn is the classic case; it will also silently answer
  requests meant for the container on `127.0.0.1`. Find it with
  `Get-NetTCPConnection -LocalPort 8000` (Windows) or `lsof -i :8000` (POSIX),
  stop it, then retry.
- **Health returns 503 `DATABASE_UNAVAILABLE`:** MySQL is not reachable with
  the configured host/port/credentials. In Compose, check
  `docker compose ps` (db must be `healthy`) and that `DB_HOST=db` inside the
  container. On the host, `DB_PORT` must be the published port (3307).
- **Empty dashboard after start:** the database is schema-only until seeded
  (by design). Run `python -m db.seed`.
- **Seed refuses a non-empty database:** expected. Use `--reset --yes` for a
  lab database you intend to replace, or seed a smaller run into a fresh DB.
- **Tests cannot connect:** they use `hotel_lab_test` on the same MySQL
  settings as `DB_*`. The name must end in `_test` or config refuses to run.
