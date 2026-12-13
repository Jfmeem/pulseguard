# Architecture

```mermaid
flowchart TD
    UI[React UI] --> Gateway[Same-origin /api proxy]
    Gateway --> Routes[FastAPI routes and auth dependencies]
    Routes --> Writes[MonitoringService and async write lock]
    Lifespan[FastAPI lifespan] --> Migration[Alembic upgrade]
    Lifespan --> Scheduler[Async scheduler]
    Scheduler --> Writes
    Writes -->|Per-monitor lock| Probe[Bounded HTTP GET]
    Probe --> Target[Allowlisted API]
    Writes -->|Check, incident, next due in one transaction| DB[(SQLite or PostgreSQL)]
    Demo[Demo API] -->|Bound security event| Routes
    Demo -.-> Sentry
    Routes -.->|Manual import| Sentry
    Routes -.->|Optional interpretation| OpenAI
```

## Runtime flow

1. The API lifespan configures auth, upgrades the database, opens an async session factory, and starts one scheduler task.
2. An owner registers a monitor. The API validates the exact URL and persists the monitor and ownership together.
3. The scheduler selects up to 10 active due monitors, checks them concurrently, and scans again after a one-second wait. Each monitor has one in-process lock shared by probes and edits. HTTP requests occur outside the shared database write lock.
4. The write transaction records results, applies policy, and updates the incident. Only the scheduler observes due timestamps. A manual recorded check uses the same execution path with mode-specific scheduling rules.
5. Security events are routed to a configured monitor. Manual Sentry sync fetches and verifies project events before saving. The incident timeline queries both evidence sources by monitor and time.
6. The dashboard polls and renders real API data. It uses a same-origin proxy in both Vite and Nginx and keeps the access token in session storage. A 401 signs the user out.

## Boundaries

- `api` owns accounts, monitors, the collector, and incident views. `demo` supplies a controlled target and optional event sources. `dashboard` serves the SPA and proxies it. `db` is internal PostgreSQL with a named volume.
- The browser receives a short-lived user token. Only the demo receives the demo control key and Sentry DSN. Only the server reads the Sentry import token and OpenAI API key. The security producer and collector share their own binding key.
- Locks and the login limiter are process-local. Multiple API workers or replicas require a different coordination design. A local restart can invalidate tokens if the JWT signing secret was generated at startup.

Continue with the [database design](DATABASE_DESIGN.md) and [algorithms](ALGORITHMS.md).
