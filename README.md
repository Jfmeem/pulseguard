# PulseGuard

PulseGuard checks API availability, records response times and HTTP results, and opens an incident when a monitor repeatedly fails. A separate demo API lets you reproduce an outage and recovery locally.

## Start everything with Docker Compose

Start Docker Desktop and stop any PulseGuard development servers already using ports `5173`, `8000`, and `8001`. In Command Prompt from the project folder, run:

```cmd
docker compose up --build --wait
```

Compose starts the dashboard, both APIs, and a PostgreSQL database. Create your account once in the Compose database, then sign in to the [dashboard](http://127.0.0.1:5173).

```cmd
docker compose exec api python -m backend.app.accounts create myuser
```

Add a monitor for `http://demo:8001/health` with expected status `200`. This is the demo API's address inside the Compose network. For outage tests, use [demo Swagger](http://127.0.0.1:8001/docs) from your browser. Compose stores its accounts and monitor history in a PostgreSQL volume. Your native development setup uses `pulseguard.db`.

Run `docker compose down` to stop the services and keep their data. Optional integrations use the same environment variables documented below. Set them in the shell that runs Compose or in the ignored project `.env` file. To change the host ports, set `PULSEGUARD_DASHBOARD_PORT`, `PULSEGUARD_API_PORT`, or `PULSEGUARD_DEMO_PORT` before starting.

GitHub Actions runs backend tests and a separate Compose smoke test on pushes to `main` and pull requests. The smoke test checks sign-in through the dashboard proxy, a demo outage, a security alert, and recovery.

## Open the dashboard

Start the main API on port `8000` and the demo API on port `8001` using the commands below. In a third Command Prompt in the project folder, run these commands with Node.js 20.19+ or 22.12+ installed.

```cmd
cd frontend
npm ci
npm run dev
```

Visit [PulseGuard Dashboard](http://127.0.0.1:5173) and sign in with your PulseGuard account. Use **Add monitor** to register the demo endpoint `http://127.0.0.1:8001/health`, then open the monitor and click **Run check**. The dashboard also shows response times, incident evidence and briefings, imported Sentry errors, and security alerts. The page refreshes its endpoint data every 20 seconds while open.

The frontend talks to FastAPI through Vite's local `/api` proxy. For a production build, run `npm run build` from `frontend`.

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

If you forget your local PulseGuard password, reset it by username from the project folder. The command prompts you for a new password and keeps the account's monitor ownership.

```cmd
.venv\Scripts\python.exe -m backend.app.accounts reset-password myuser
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

## Import Sentry errors into an incident timeline

1. Sign in to [PulseGuard Swagger](http://127.0.0.1:8000/docs) and use `GET /monitors` to find the ID of your demo API monitor. Create the monitor using the incident walkthrough above if needed.
2. In Sentry, open **User Settings → Personal Tokens** and create a token with the `project:read` scope. The token's account needs access to the demo project. [Sentry authentication](https://docs.sentry.io/api/auth/) · [Project event endpoint](https://docs.sentry.io/api/events/list-a-projects-error-events/)
3. Stop the main PulseGuard process on port `8000` and use the following in its PowerShell window. Replace the example organization, project, PulseGuard username, and monitor ID. Use `us` for a US Sentry organization or `de` for an EU organization. Enter the read token when PowerShell prompts you.

   ```powershell
   $env:PULSEGUARD_SENTRY_ORG = 'your-sentry-org'
   $env:PULSEGUARD_SENTRY_PROJECT = 'python-fastapi'
   $env:PULSEGUARD_SENTRY_REGION = 'us'
   $env:PULSEGUARD_SENTRY_USERNAME = 'myuser'
   $env:PULSEGUARD_SENTRY_MONITOR_ID = '1'
   $env:PULSEGUARD_SENTRY_AUTH_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Paste your Sentry read token' -AsSecureString)).Password
   .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
   ```

4. Sign in to PulseGuard again and run `POST /monitors/{monitor_id}/sentry/sync`. The response shows how many events were imported, already saved, or skipped as invalid. Use `GET /monitors/{monitor_id}/sentry/events` to see the events saved for that monitor.
5. To see an error alongside failed checks, open a demo incident using the incident walkthrough. While the incident is open, trigger `POST /demo/sentry-error` on port `8001`. Once the error appears in Sentry, sync again and open `GET /incidents/{incident_id}/timeline` on port `8000`.

Each sync reads up to five pages of errors from the previous 24 hours. The integration maps one Sentry project to one PulseGuard monitor. The timeline orders checks and imported errors by time and includes Sentry errors that occurred between the incident's first failed check and its recovery. For an open incident, it includes errors through the current time. PulseGuard stores event summaries and Sentry issue IDs. Sentry holds the full stack traces.

## Test a repeated failed-login alert

1. In PulseGuard Swagger on port `8000`, use `GET /monitors` to find your demo monitor ID. In Command Prompt from the project folder, generate a local ingest key and copy the output.

   ```cmd
   .venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Restart the main PulseGuard API with these settings in its Command Prompt. Replace the example username and ID with your PulseGuard account and monitor ID.

   ```cmd
   set "PULSEGUARD_SECURITY_USERNAME=myuser"
   set "PULSEGUARD_SECURITY_MONITOR_ID=1"
   set "PULSEGUARD_SECURITY_INGEST_KEY=PASTE_YOUR_GENERATED_KEY"
   .venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
   ```

3. In a second Command Prompt, set the same monitor ID and key and restart the demo API.

   ```cmd
   set "PULSEGUARD_SECURITY_MONITOR_ID=1"
   set "PULSEGUARD_SECURITY_INGEST_KEY=PASTE_YOUR_GENERATED_KEY"
   .venv\Scripts\python.exe -m uvicorn --app-dir demo-app main:app --port 8001
   ```

4. In [demo Swagger](http://127.0.0.1:8001/docs), execute `POST /demo/security/failure` five times within five minutes with `{"source": "demo-client"}`. The fifth response includes an `alert_id`.
5. Sign in again in [PulseGuard Swagger](http://127.0.0.1:8000/docs) and run `GET /monitors/{monitor_id}/security/alerts`. To see the alert in an incident timeline, open a demo incident first and repeat the test with a new source label, such as `incident-demo`. `GET /incidents/{incident_id}/timeline` includes a `security_alert` entry when the alert was triggered during the incident.

External senders use `POST /monitors/{monitor_id}/security/events` with the `X-PulseGuard-Ingest-Key` header. Each event carries a UUID, the `login_failed` type, and a keyed SHA-256 source fingerprint. The collector uses receipt time and stores each UUID once per monitor. It raises one alert when five failures from that source arrive within five minutes, with a five-minute cooldown per monitor and source. The synthetic demo accepts a source label and applies an HMAC before sending it. [OWASP logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)

## Generate an incident briefing

1. Sign in to [PulseGuard Swagger](http://127.0.0.1:8000/docs) and copy an incident ID from `GET /incidents`. Use the incident walkthrough above if you need a demo incident.
2. Execute `POST /incidents/{incident_id}/analysis` with `{"use_ai": false}`. The response shows the incident status, failed and successful checks, failed HTTP status codes, request errors, Sentry error and security alert counts, and suggested investigation steps. It covers the incident's whole timeline.
3. To try an OpenAI explanation, create an API key and set the variable below in the Command Prompt that starts PulseGuard. Restart PulseGuard, sign in again, and execute the same route with `{"use_ai": true}`. [OpenAI API quickstart](https://developers.openai.com/api/docs/quickstart)

   ```cmd
   set "PULSEGUARD_OPENAI_API_KEY=PASTE_YOUR_API_KEY_HERE"
   .venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
   ```

The optional request sends aggregate counts, status, and duration to OpenAI. PulseGuard keeps URLs, raw logs, identifiers, stack traces, credentials, and source fingerprints local. The default model is `gpt-4.1-mini`. You can choose a Structured Outputs-compatible model with `PULSEGUARD_OPENAI_MODEL`. The local briefing remains available if the key is missing or the model request fails. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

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
