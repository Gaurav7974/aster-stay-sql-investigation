# Deployment

This lab deploys as two Docker Compose services: MySQL 8 (`db`) and the
FastAPI app (`app`). There are two modes:

- **`lab`** (default): full functionality — create/pay/cancel bookings,
  tickets. For local investigation work on your own machine.
- **`demo`**: read-only public demonstration. Every non-GET request returns
  `403 DEMO_READ_ONLY` and the pages hide write actions. Use this — never
  `lab` — if the instance is reachable by anyone else.

The app container runs as the non-root `appuser`, applies the idempotent
schema on start, and never seeds or resets data automatically.

## Deploy

```bash
cp .env.example .env
# Edit .env: strong MYSQL_ROOT_PASSWORD / MYSQL_PASSWORD, APP_MODE=demo for public,
# DB_HOST_PORT / APP_HOST_PORT if the defaults clash.
docker compose up -d --build
docker compose exec app python -m db.seed         # first run only (empty DB)
docker compose exec app python -m db.validate_clean_data
curl http://127.0.0.1:8000/health                  # mode should match APP_MODE
```

Public demo example:

```bash
APP_MODE=demo docker compose up -d --build        # shell env overrides .env
```

## Configuration

All settings are environment variables; see `.env.example` for the annotated
list and [SETUP.md](SETUP.md) for the table. Inside Compose, `DB_HOST=db`
and `DB_PORT=3306` are set by `docker-compose.yml` regardless of `.env`;
host-side runs use `127.0.0.1` and the published `DB_HOST_PORT` (3307).

For PaaS hosts (Railway, Render, Fly.io):

- The container binds to `${PORT:-${APP_PORT:-8000}}` and includes a Docker
  `HEALTHCHECK` against `/health`.
- If `DB_HOST` is unset, `MYSQL_URL` or `DATABASE_URL` is parsed automatically.

## Verify after deploy

```bash
curl http://127.0.0.1:8000/health                              # {"status":"ok","database":"ok","mode":"demo"}
curl -X POST http://127.0.0.1:8000/api/guests -H 'Content-Type: application/json' \
     -d '{"first_name":"T","last_name":"U","email":"t@example.com","phone":"12345"}'
# demo: 403 DEMO_READ_ONLY · lab: 201
docker compose exec app python -m pytest -q                    # optional smoke/regression
```

Then open `/`, `/reservations`, `/tickets`, `/reports/daily-revenue` once.

## Logs and data

- Application logs: `./logs/app.log` on the host (bind-mounted to
  `/app/logs/app.log` in the container), one JSON object per line, rotated
  automatically at 5 MB with 2 backups (`RotatingFileHandler`).
- MySQL data: the `mysql_data` Docker volume. `docker compose down` keeps it;
  `docker compose down -v` destroys all lab data.
- Back up by stopping the app and copying the volume, or with `mysqldump`
  from the `db` container. The seed can always rebuild a clean dataset with
  `python -m db.seed --reset --yes` (lab databases only).

## Rollback

- **Code:** redeploy the previous image/commit:
  `git checkout <previous-tag> && docker compose up -d --build`
  (or `docker compose pull` / retag in a registry setup). Schema changes are
  additive `CREATE TABLE IF NOT EXISTS` only, so rolling code back does not
  require a database downgrade.
- **Data:** there is no migration framework. To return to the pristine seed,
  run the guarded reseed above. Investigative corrections made during
  Project 1 live in the database (and `data_corrections`); reseed discards them.

## Security notes

- Change the default MySQL passwords in `.env` before any network exposure;
  never commit `.env` (it is git-ignored and docker-ignored).
- `demo` mode is a write-block, not authentication: anyone can still read all
  (synthetic) data and enumerate ids. That is acceptable for this lab's data.
- Terminate TLS in front of the app (platform router/reverse proxy) for any
  public URL; the container itself serves plain HTTP on 8000.
- The mock gateway shares the lab database by design (own connection/commits,
  like an external settlement feed). It is not a payment integration.
