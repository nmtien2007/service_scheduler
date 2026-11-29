# System Design: The Unified Service Scheduler

## 1. Requirements & Constraints

### Functional Requirements

- **Availability Check:** The user selects a `Dealership`, `ServiceType`, `Vehicle` and date → the system returns the time slots where both a service bay (`ServiceBay`) and a technician (`Technician`) are available for the entire service duration.
- **Soft Hold:** Temporarily lock resources for a configurable TTL of 5-10 minutes (default 10; First-Come, First-Served) while the user fills in confirmation details after picking a slot.
- **Booking Confirmation:** Assign one specific `ServiceBay` and one `Technician`, persist an `Appointment` record in the database, and send a confirmation notification.

### Non-Functional Requirements

- **Strong Consistency:** Double booking (same bay or same technician) must never happen.
- **High Concurrency & Zero Deadlock:** Handle peak-hour traffic spikes smoothly, without blocking or cross-locking (deadlocks) the database.
- **Low Latency:** Availability queries respond in under 100 ms; hold operations respond in under 50 ms.

---

## 2. High-Level Architecture

The system separates the read path from the write path. A **Redis Lua script** rejects conflicts early, and **RabbitMQ + a Saga Orchestrator** serializes writes to the database.

![High-Level Architecture](high_level_architecture.svg)

---

## 3. Database Schema (PostgreSQL)

PostgreSQL is used for its range type (`TSTZRANGE`) and ACID transactions. Double booking is prevented in application logic (Redis hold + sequential Saga), not by database constraints.

```mermaid
erDiagram
    dealerships {
        uuid id PK
        text name
        text timezone
        jsonb working_hours "Per-dealership operating hours"
    }
    service_types {
        uuid id PK
        text name
        int duration_mins "Service duration"
        text required_bay_type "Required bay type"
        text required_skill "Required technician skill"
    }
    service_bays {
        uuid id PK
        uuid dealership_id FK
        text bay_number
        text bay_type
        boolean is_active
    }
    technicians {
        uuid id PK
        uuid dealership_id FK
        text name
        text_array skills "Skill certifications"
        boolean is_active
    }
    technician_shifts {
        uuid id PK
        uuid technician_id FK
        timestamptz shift_start
        timestamptz shift_end
    }
    appointments {
        uuid id PK
        text idempotency_key UK "= hold_token"
        uuid customer_id
        uuid vehicle_id
        uuid dealership_id FK
        uuid service_type_id FK
        uuid bay_id FK
        uuid technician_id FK
        tstzrange time_range
        text status "PROCESSING | CONFIRMED | FAILED | CANCELLED"
    }

    dealerships ||--o{ service_bays : has
    dealerships ||--o{ technicians : employs
    dealerships ||--o{ appointments : hosts
    technicians ||--o{ technician_shifts : works
    technicians ||--o{ appointments : performs
    service_bays ||--o{ appointments : hosts
    service_types ||--o{ appointments : defines
```

---

## 4. API Design & Core Workflows

### Phase 1: View availability (Read path, no real-time guarantee needed)

- **Endpoint:** `GET /api/v1/availability?dealershipId={id}&serviceTypeId={id}&date=2026-11-27`
- **Mechanism:** Read busy/free data from the Redis cache, combined with the active holds in the Redis Sorted Set, and return the available slots (`["08:00", "08:30", "10:00"]`).

### Phase 2: Soft hold (Redis Lua + Sorted Set)

- **Endpoint:** `POST /api/v1/holds`
- **Mechanism:** First-Come, First-Served, with **at most one active hold per client**. The client is identified by `user_id` (from the gateway auth) or a signed session ID. The server runs an atomic Lua script on Redis:
  0. Look up `hold:client:{client_id}` (a plain key with the same TTL). If the client already has a hold, remove that `hold_token` from the Sorted Set first (the new hold **replaces** the old one, so the user can change slot without waiting for the old hold to expire).
  1. Purge expired tokens (`ZREMRANGEBYSCORE key -inf now`).
  2. Check the number of available bays and technicians across every sub-slot (bucket) within `duration_mins`.
  3. If enough capacity: add a `hold_token` (UUID) to the Sorted Set, set `hold:client:{client_id} = hold_token` with `score = now + HOLD_TTL` (configurable, 300-600 s; default 600 s) and return `HTTP 201 Created` with `{ "hold_token": "...", "expires_in": 600 }`. Otherwise return `409 Conflict`.

### Phase 3: Booking confirmation & short polling (RabbitMQ + Saga)

**Booking endpoint:** `POST /api/v1/appointments` (payload: `hold_token`, `customer_id`, `vehicle_id`, `dealership_id`, `service_type_id`, `start_time`).

1. Verify the `hold_token` has not expired in Redis. Optionally extend its TTL (e.g., to 5 minutes, so a delayed queue does not lose the slot) in the same Lua call, so the capacity stays reserved while the request waits in the queue.
2. Insert a record into `appointments` with `status = 'PROCESSING'` and `idempotency_key = hold_token` (prevents double-click submissions).
3. Publish a message to the RabbitMQ exchange `booking-requests` with routing key = `dealership_id` (routed to a shard queue; for the demo, a single queue), and immediately return `HTTP 202 Accepted` with `{ "booking_id": "uuid-123" }`.

**Background processing (Saga Orchestrator):**

Because each dealership always routes to the same queue and each queue has a single consumer (prefetch = 1, manual ack), the worker processes each dealership's requests sequentially, which eliminates database deadlocks.

- **The DB is the source of truth:** The Saga does **not** depend on the hold still being alive. It always queries PostgreSQL for a free bay and technician. If the hold expired while the message waited and another user took the capacity, the DB simply has no free resources and the booking ends as `FAILED`. Because the Saga processes each dealership sequentially and checks for free resources inside one transaction, double booking is prevented in logic, with no database constraint needed.
- **Happy path:** Query for one free `ServiceBay` and one free `Technician` (right skill, on shift) → update `appointments` to `CONFIRMED` → delete the `hold_token` in Redis → store the result in Redis key `booking_status:{booking_id}` (TTL = 60s) → emit an event to the Notification Service.
- **Unhappy path (compensating transaction):** If the DB has no free technician/bay → update `appointments` to `FAILED` → delete the `hold_token` in Redis → store `FAILED` in `booking_status:{booking_id}`.

```mermaid
sequenceDiagram
    actor U as Customer
    participant API as Booking API
    participant R as Redis
    participant K as RabbitMQ
    participant S as Saga Orchestrator
    participant DB as PostgreSQL
    participant N as Notification Svc

    U->>API: POST /appointments (hold_token)
    API->>R: Verify hold_token
    API->>DB: INSERT appointment (PROCESSING)
    API->>K: Publish booking-requests (routing key = dealership_id)
    API-->>U: 202 Accepted {booking_id}
    K->>S: Consume (single consumer per queue, manual ack)
    S->>DB: Find free bay + technician
    alt Resources found
        S->>DB: UPDATE status = CONFIRMED
        S->>R: Delete hold_token, set booking_status = CONFIRMED
        S->>N: Send confirmation event
    else No resources
        S->>DB: UPDATE status = FAILED
        S->>R: Delete hold_token, set booking_status = FAILED
    end
    loop every 500 ms, max 10 times
        U->>API: GET /appointments/{id}/status
        API->>R: Read booking_status
        API-->>U: PROCESSING / CONFIRMED / FAILED
    end
```

**Receiving the result (short polling):**

- The client calls `GET /api/v1/appointments/{booking_id}/status` every 500 ms (max 10 times).
- The API reads directly from the Redis key `booking_status:{booking_id}` (never touching the DB) and returns `CONFIRMED` (with technician name and bay number) or `FAILED`.

---

## 5. Architectural Trade-offs

### Redis Lua + Sorted Set instead of locking directly in the DB

- **Benefit:** Absorbs all contention in memory with < 1 ms latency, and automatically releases resources when a customer abandons the flow via timestamp expiry, with no cleanup cron job.
- **Trade-off:** Cache and DB can be briefly inconsistent (eventual consistency), mitigated by the final reconciliation step in the Saga worker.

### RabbitMQ queue sharding + Saga Orchestrator instead of pessimistic DB locking (`FOR UPDATE`)

- **Benefit:** Removes deadlock risk and lock contention in PostgreSQL when many users book at the same dealership simultaneously.
- **Trade-off:** More system complexity (Saga state, idempotency keys) and asynchronous communication (handled lightly with short polling on Redis instead of a heavyweight WebSocket server).
