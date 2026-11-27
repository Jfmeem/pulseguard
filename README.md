# PulseGuard

PulseGuard checks API availability, records response times and HTTP results, and opens an incident when a monitor repeatedly fails. A separate demo API lets you reproduce an outage and recovery locally.

## Run locally on Windows

Use Python 3.11 or newer. Open two Command Prompt windows in the project folder. In the first, create the virtual environment if needed and install the dependencies.

```cmd
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe -m uvicorn --app-dir demo-app main:app --port 8001
```

In the second window, create a local PulseGuard account and enter a password of at least 12 characters when prompted. The account command records an Argon2 password hash in the database.

```cmd
.venv\Scripts\python.exe -m backend.app.accounts create myuser
```

If you already created monitors before login was added, assign the unowned monitors and their history to your account. Run this only for the account that should own those monitors.

```cmd
.venv\Scripts\python.exe -m backend.app.accounts claim-existing myuser
```

Start PulseGuard with a single Uvicorn worker. On startup, Alembic prepares the database and FastAPI starts the scheduler.

```cmd
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
```

Open [PulseGuard’s Swagger UI](http://127.0.0.1:8000/docs), click **Authorize**, and enter the username and password. Authorize under `OAuth2PasswordBearer` and leave the client ID and secret blank. Use `GET /auth/me` to verify your account and `GET /dashboard/summary` to see your monitor and incident counts.

Access tokens expire after 30 minutes. By default, a restart also requires signing in again. To keep tokens valid across restarts, set `PULSEGUARD_JWT_SECRET` to the same randomly generated secret of at least 32 bytes before starting each time.

## Walk through an incident

1. Sign in through Swagger and send the JSON below to `POST /monitors`. Copy the returned monitor `id`.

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

## Capture a demo exception in Sentry

1. Create a FastAPI project in Sentry and copy its DSN from **Project Settings → Client Keys (DSN)**. [Sentry’s FastAPI setup guide](https://docs.sentry.io/platforms/python/integrations/fastapi/)
2. Stop the demo API if it is running. In PowerShell from the project folder, install the updated requirements, set the DSN in that window, and restart the demo API.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
   $env:PULSEGUARD_SENTRY_DSN = 'PASTE_YOUR_SENTRY_DSN_HERE'
   .\.venv\Scripts\python.exe -m uvicorn --app-dir demo-app main:app --port 8001
   ```

3. Open the [demo API’s Swagger UI](http://127.0.0.1:8001/docs) and execute `POST /demo/sentry-error`. The route deliberately returns HTTP `500`.
4. In the Sentry project's **Issues** view, look for `PulseGuard demo exception`. Open the event to see the exception stack trace, the `development` environment, and the `service:pulseguard-demo` tag.

The demo sends error events with stack traces. Its Sentry configuration excludes request bodies, headers, cookies, query strings, and stack frame locals. With the DSN unset, the demo health endpoints still run locally.

## How the backend fits together

- `backend/app/main.py` defines the monitoring and dashboard routes and starts the scheduler in FastAPI's lifespan.
- `backend/app/auth.py` issues short-lived tokens and loads the signed-in user. The monitoring routes use that user's ID to scope their queries.
- `backend/app/monitoring.py` sends HTTP requests and saves each result together with the related monitor and incident updates in one database transaction.
- `backend/app/models.py` declares the database tables. `backend/migrations/` tracks the schema.

SQLite stores local data in `pulseguard.db`. For PostgreSQL, create a database first and set the connection URL in the PulseGuard terminal before creating an account or starting the app. Each database keeps its own accounts and history.

```cmd
set "PULSEGUARD_DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@127.0.0.1:5432/pulseguard"
```

The default monitoring allowlist contains `http://127.0.0.1:8001/health` and `http://127.0.0.1:8001/unavailable`. To run checks against other endpoints you control, set `PULSEGUARD_ALLOWED_URLS` to a comma-separated list of exact URLs before startup. The backend keeps redirects disabled and the development commands bind both apps to localhost.

## Run the backend tests

```cmd
.venv\Scripts\python.exe -m unittest discover -s backend\tests -v
```
