# Aster Stay

A SQL investigation lab for hotel support teams. Start with a guest’s booking reference, check what the hotel recorded, and compare it with the payment gateway’s ledger.

**Python · FastAPI · MySQL 8 · PyMySQL · Jinja2 · Docker Compose**

[Run locally](#run-locally) · [Revenue investigation](investigations/INC-005.md) · [Database schema](docs/database.md) · [Architecture](docs/architecture.md)

![Operations dashboard showing arrivals, departures and reservation status](docs/screenshots/dashboard-desktop.png)

<table>
  <tr>
    <th width="74%">Reservation detail</th>
    <th width="26%">Mobile dashboard</th>
  </tr>
  <tr>
    <td valign="top">
      <a href="docs/screenshots/reservation-detail-desktop.png"><img src="docs/screenshots/reservation-detail-desktop.png" alt="Booking AST-1044990 with room charges, payment history and gateway reference" width="100%"></a>
      <p>Booking <code>AST-1044990</code> appears in both views. Open the reservation to compare the stay total with the payment history, refunds and linked support tickets.</p>
    </td>
    <td valign="top"><a href="docs/screenshots/dashboard-mobile.png"><img src="docs/screenshots/dashboard-mobile.png" alt="Today’s arrivals on a 390-pixel mobile screen" width="100%"></a></td>
  </tr>
</table>

## Why did daily revenue differ by ₹217,515.20?

The hotel reported ₹800,228.80 for 24 December. A UTC export from the mock gateway showed ₹582,713.60. I traced the difference to 32 transactions that fell on different reporting dates in UTC and Indian Standard Time. Comparing the same business day brought the difference to ₹0.00.

[Read the investigation](investigations/INC-005.md) · [Run the four SQL queries](investigations/INC-005.sql)

## Was the guest charged?

The dashboard shows a confirmed booking. To answer a billing question, check the amount and the settlement record as well. Run this query against the seeded `hotel_lab` database.

```sql
SELECT r.booking_ref, r.status AS booking_status, r.total_amount,
       p.id AS payment_id, p.status AS payment_status, p.amount,
       g.status AS gateway_status, g.amount AS gateway_amount
FROM reservations AS r
LEFT JOIN payments AS p ON p.reservation_id = r.id
LEFT JOIN gateway_transactions AS g
       ON g.gateway_ref = p.gateway_txn_id AND g.type = 'CHARGE'
WHERE r.booking_ref = 'AST-1044990'
ORDER BY p.id;
```

With the default seed, payment **45287** and the gateway charge both show `SUCCESS` for **₹8,400.00**, matching the booking total. The left joins keep the booking visible even if a payment or gateway record is missing. For a cancellation, check the [refund records](app/services/refunds.py) before quoting the net amount paid.

## What you can investigate

| Support question | Where to look |
| --- | --- |
| Can two agents book the same room at once? | [Reservation creation](app/services/reservations.py) locks the room row and checks for overlapping stays in the same transaction. |
| What happens if a payment request times out? | [Payment verification](app/services/payments.py) checks the original key against a [mock gateway](app/gateway_mock.py) that commits independently. |
| Why was a refund smaller than the payment? | [Pricing rules](app/services/pricing.py) apply a 48-hour cutoff before 14:00 IST check-in. Late cancellations retain up to one night including tax. |
| Why does a payment appear on a different reporting date? | [Daily revenue](app/services/revenue.py) uses Indian calendar days and stores timestamps in UTC. |
| Which tickets need attention first? | [SLA calculations](app/services/sla.py) track first-response and resolution deadlines by priority. |

The web pages and JSON API share the same service functions. They use parameterised SQL so you can inspect the queries and transaction boundaries directly.

## Run locally

Install Docker with Compose v2. From the repository root, copy `.env.example` to `.env` once. On Windows, use `Copy-Item .env.example .env`. On macOS or Linux, use `cp .env.example .env`.

For local-only access, set these values in `.env` before starting. The default Compose port mappings bind to all host interfaces.

```dotenv
APP_HOST_PORT=127.0.0.1:8000
DB_HOST_PORT=127.0.0.1:3307
```

```sh
docker compose up --build -d --wait
docker compose exec app python -m db.seed
docker compose exec app python -m db.validate_clean_data
```

The first run creates 300 rooms, 5,000 guests and 50,000 bookings. Dates are relative to the seed date. On later starts, run only `docker compose up -d --wait` to reuse the existing data.

Open the [dashboard](http://127.0.0.1:8000/), [daily revenue report](http://127.0.0.1:8000/reports/daily-revenue), [API docs](http://127.0.0.1:8000/docs) or [health check](http://127.0.0.1:8000/health).

### Run the tests

```sh
docker compose exec app python -m pytest -q
```

The tests use `hotel_lab_test` and reset its tables. Keep this database separate from `hotel_lab`. The [seed validator](db/validate_clean_data.py) checks pricing, room overlaps, payment and refund consistency, timestamps and gateway reconciliation.

## Scope

Aster Stay is an AI-assisted portfolio project with synthetic guest data and simulated payments. The local lab allows writes and has no authentication. Keep it off the public internet.

[MIT license](LICENSE)
