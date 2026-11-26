# PulseGuard

PulseGuard checks API availability, records response times and HTTP results, and opens an incident when a monitor repeatedly fails. A separate demo API lets you reproduce an outage and recovery locally.

## Run locally on Windows

Use Python 3.11 or newer. Open two Command Prompt windows in the project folder. In the first, create the virtual environment if needed and install the dependencies.

```cmd
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe -m uvicorn --app-dir demo-app main:app --port 8001
```

In the second, start PulseGuard with a single Uvicorn worker. On startup, Alembic prepares the database and FastAPI starts the scheduler.

```cmd
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
```

## Walk through an incident

1. Open [PulseGuard's Swagger UI](http://127.0.0.1:8000/docs) and send the JSON below to `POST /monitors`. Copy the returned monitor `id`.

   ```json
   {
     "name": "Demo API",
     "url": "http://127.0.0.1:8001/health",
     "expected_status": 200,
     "interval_seconds": 5
   }
   ```

2. Wait for the first check and open `GET /monitors/{monitor_id}/checks` with that ID. You should see `status_code: 200`, `is_healthy: true`, and the latency to the response headers.
3. Open the [demo API's Swagger UI](http://127.0.0.1:8001/docs) and send `{"healthy": false}` to `PUT /health/status`.
4. After two checks return `503`, `GET /incidents?status=open` shows one open incident. `GET /incidents/{incident_id}` shows the failed checks in order. The next check runs about five seconds after the last one finishes. You can also trigger a recorded check immediately using `POST /monitors/{monitor_id}/checks`.
5. Send `{"healthy": true}` to the demo API. On the next healthy check, the same incident becomes `resolved`. Its timeline includes the recovery check. `GET /monitors/{monitor_id}/uptime` reports the percentage of successful checks over the selected time window.

The original `POST /checks` still runs a one-off check. Its response body reports the target's HTTP status. Use `/monitors/{monitor_id}/checks` to record a measurement and update incident state.

## How the backend fits together

- `backend/app/main.py` defines the API routes and starts the scheduler in FastAPI's lifespan.
- `backend/app/monitoring.py` sends HTTP requests and saves each result together with the related monitor and incident updates in one database transaction.
- `backend/app/models.py` declares the three tables. `backend/migrations/` tracks the database schema.

SQLite stores local data in `pulseguard.db`. For PostgreSQL, create a database first and set the connection URL in the PulseGuard terminal before starting it. Each database keeps its own monitor history.

```cmd
set "PULSEGUARD_DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@127.0.0.1:5432/pulseguard"
```

The default monitoring allowlist contains `http://127.0.0.1:8001/health` and `http://127.0.0.1:8001/unavailable`. To run checks against other endpoints you control, set `PULSEGUARD_ALLOWED_URLS` to a comma-separated list of exact URLs before startup. The backend keeps redirects disabled and the development commands bind both apps to localhost.

## Run the backend test

```cmd
.venv\Scripts\python.exe -m unittest discover -s backend\tests -v
```
