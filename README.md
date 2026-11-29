# Unified Service Scheduler

Backend for a dealership service-appointment scheduler. Customers look up open time slots, place a short-lived **hold** on a slot, then **book** it. Booking is asynchronous: the API accepts the request, and a Saga worker confirms it in the background.

**Stack:** Python 3.12, FastAPI, SQLAlchemy, SQLite (WAL mode). Dependencies are managed with [uv](https://docs.astral.sh/uv/).

## How it works

1. **Availability** – slots are computed from dealership hours, technician shifts, service bays and existing appointments, on a 30-minute grid in the dealership's time zone.
2. **Hold** – a client reserves a slot for 5–10 minutes (default 600 s). The hold stops other clients from taking it.
3. **Book** – the client submits the hold token. The API returns `202` with a `booking_id`. One worker per dealership processes the booking queue and assigns a bay and a technician.
4. **Status** – the client polls the status endpoint until the booking is confirmed or rejected.

Redis and RabbitMQ from the original design are replaced by in-process components (hold store, queue, status store). They sit behind interfaces, so you can swap in the real services later. The app therefore runs as **a single process** and needs no other infrastructure.

Further docs: [design_system.md](design_system.md) and the architecture diagram [high_level_architecture.svg](high_level_architecture.svg).

## Prerequisites

- Python 3.11 or newer (`.python-version` pins 3.12)
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- `make` (optional; on Windows use Git Bash or WSL, or run the underlying `uv` commands shown below)

## Start the server

```bash
# 1. Install dependencies (creates .venv)
make install            # or: uv sync

# 2. Apply database migrations (creates scheduler.db)
make migrate            # or: uv run python -m app.db.migrate

# 3. Load demo data: 2 dealerships, service types, bays, technicians
make seed               # or: uv run python -m app.db.seed

# 4. Run the API with auto-reload
make run                # or: uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

`make run` applies migrations first, so steps 2 and 4 can be combined. Demo data is also loaded on startup when `SEED_ON_STARTUP=true` (the default).

Check that it works:

- Health: http://127.0.0.1:8000/health
- Interactive API docs: http://127.0.0.1:8000/docs

Override host, port or database file: `make run PORT=9000 DB=other.db`.

## API

All endpoints are under `/api/v1`. Endpoints that create state need an `X-Client-Id` header, which stands in for the gateway's user or session ID.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/availability?dealershipId=&serviceTypeId=&date=YYYY-MM-DD` | List open slots for a day |
| POST | `/holds` | Hold a slot (`201`, returns `hold_token`) |
| POST | `/appointments` | Submit a booking with a hold token (`202`, returns `booking_id`) |
| GET | `/appointments/{booking_id}/status` | Poll booking result |

Example flow (seeded dealership `d1`, service type `st-oil`):

```bash
curl "http://127.0.0.1:8000/api/v1/availability?dealershipId=d1&serviceTypeId=st-oil&date=2026-12-01"
curl -X POST http://127.0.0.1:8000/api/v1/holds -H "X-Client-Id: client-1" \
  -H "Content-Type: application/json" \
  -d '{"dealershipId":"d1","serviceTypeId":"st-oil","startTime":"<slot start from availability>"}'
```

See `/docs` for the exact request and response schemas.

## Configuration

Set via environment variables or a `.env` file.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_PATH` | `scheduler.db` | SQLite file |
| `HOLD_TTL_SECONDS` | `600` | Hold lifetime (300–600) |
| `HOLD_EXTEND_ON_BOOKING_SECONDS` | `300` | Hold extension once booking is submitted |
| `BOOKING_STATUS_TTL_SECONDS` | `60` | How long booking status is kept |
| `SLOT_GRANULARITY_MIN` | `30` | Slot grid size in minutes |
| `MAX_AVAILABILITY_DAYS_AHEAD` | `60` | Furthest day you can query |
| `SEED_ON_STARTUP` | `true` | Load demo data at startup |

## Development

```bash
make test               # all tests
make test-concurrency   # concurrency/invariant tests only
make lint               # ruff lint + format check
make format             # auto-fix lint and format
make check              # lint + tests
make db-reset           # delete the DB and reseed
make migrate-status     # show applied/pending migrations
```

## Project layout

```
app/
  main.py        FastAPI app and lifespan (DB init, workers)
  config.py      Settings
  api/v1/        Routes
  services/      Availability, holds, booking, capacity
  workers/saga.py  Booking Saga worker (one per dealership)
  infra/         In-memory hold store, queue, status store, notifier
  db/            Models, migrations, seed
tests/           Availability, booking flow, concurrency, migrations, performance
```

## Limitations

- Single process only (in-memory holds and queues are not shared across processes).
- Auth is simulated via `X-Client-Id`.
- No payments, admin UI, or reschedule; cancel is a basic status only.
