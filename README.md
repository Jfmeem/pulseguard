# PulseGuard

PulseGuard is a single-instance API monitoring dashboard. It runs health checks against endpoints you control, opens incidents on repeated failures, and groups health checks, Sentry errors, and security alerts into a timeline you can investigate.

## What it does

- Monitor allowlisted HTTP endpoints in Fixed or Adaptive mode. View status, response time, sampled uptime, and check history. Edit, pause, resume, or archive a monitor.
- Open an incident after two consecutive failures and close it on recovery. Generate a rule-based briefing or request an optional OpenAI interpretation of aggregate evidence.
- Import Sentry errors on demand. Receive failed-login events and record invalid GET and POST input on a controlled demo endpoint.
- Reproduce the whole local workflow with a dashboard, a separate demo API, and a persistent database.

**Stack** · Python, FastAPI, SQLAlchemy, Alembic, PostgreSQL or SQLite, React, Vite, Recharts, Nginx, Docker Compose, and GitHub Actions.

```mermaid
flowchart LR
    Browser[React dashboard] -->|/api| Proxy[Nginx or Vite proxy]
    Proxy --> API[FastAPI]
    API --> Worker[In-process scheduler]
    Worker -->|HTTP GET| Targets[Allowlisted endpoints]
    API --> DB[(PostgreSQL or SQLite)]
    Worker --> DB
    Demo[Demo FastAPI] -->|health and outage controls| Targets
    Demo -->|security events| API
    Demo -.->|optional exception capture| Sentry
    API -.->|optional import| Sentry
    API -.->|optional aggregate interpretation| OpenAI
```

## Dashboard preview

The screenshots show a disposable Compose run with synthetic incidents and security events.

![Adaptive monitor with a 6-second baseline, 9-second effective interval, and response-time chart](docs/screenshots/adaptive-monitor.jpg)

![Resolved incident with failed health checks, security alerts, recovery, and the rule-based briefing](docs/screenshots/incident.jpg)

## Run from a fresh clone

Install Git and Docker with Compose. On Windows, start Docker Desktop and wait for `docker version` to show a Server section. Run these commands in PowerShell.

```powershell
git clone https://github.com/Jfmeem/pulseguard.git
Set-Location pulseguard
Copy-Item .env.example .env
docker compose config --quiet
docker compose up --build --wait
docker compose exec api python -m backend.app.accounts create operator
```

Choose a password of at least 12 characters. Sign in on the [dashboard](http://127.0.0.1:5173). The [main API docs](http://127.0.0.1:8000/docs) and [demo API docs](http://127.0.0.1:8001/docs) are also available. Create the account once per database. Use `docker compose down` to stop the stack and keep its data.

The ignored `.env` file contains optional integration settings and port overrides. The basic dashboard, health checks, incidents, and rule-based briefings work without external API keys. See [.env.example](.env.example) and the [development guide](docs/DEVELOPMENT_GUIDE.md) for native development, account maintenance, and integrations.

## Demo walkthrough

1. Add a monitor for `http://demo:8001/health` with expected status `200`. Select **Adaptive**, with a 5-second minimum, 10-second configured interval, and 15-second maximum.
2. After five scheduled successes, check that the dashboard shows a 15-second effective interval and records the change.
3. [Enable the demo controls](docs/DEVELOPMENT_GUIDE.md#demo-controls), authorize **DemoControlKey** in [demo Swagger](http://127.0.0.1:8001/docs), and send `{"healthy":false}` to `PUT /health/status`.
4. Let the scheduler run. The first `503` shortens the effective interval to 5 seconds. A second consecutive failure opens an incident.
5. Send `{"healthy":true}` to restore the demo. The next successful check resolves the incident and restores the 10-second baseline. Open the incident and select **Generate briefing**.

## Adaptive monitoring experiment

After five consecutive successful scheduled checks at the current interval, Adaptive multiplies the interval by 1.5, rounds up, and caps it at the maximum. A failed check switches to the minimum. The first success after failure restores the configured baseline. Five successes are a scheduling heuristic. The dashboard records the interval before and after each decision.

The deterministic [experiment](scripts/adaptive_experiment.py) uses identical 15-minute scenarios, a 30-second baseline, and Adaptive bounds of 5–120 seconds. Results below use a simulated clock and zero request duration.

| Scenario | Mode | Probes | First failure delay | Incident opening delay | Recovery delay | Missed outages |
|---|---|---:|---:|---:|---:|---:|
| Healthy | Fixed | 30 | — | — | — | 0 |
| Healthy | Adaptive | 16 | — | — | — | 0 |
| Persistent outage | Fixed | 30 | 10 s | 40 s | — | 0 |
| Persistent outage | Adaptive | 102 | 63 s | 68 s | — | 0 |
| Short outage | Fixed | 30 | 10 s | — | 19 s | 0 |
| Short outage | Adaptive | 16 | — | — | — | 1 |
| Outage and recovery | Fixed | 30 | 10 s | 40 s | 10 s | 0 |
| Outage and recovery | Adaptive | 33 | 63 s | 68 s | 3 s | 0 |

In this simulation, longer intervals reduced probes during healthy periods and delayed initial detection. The shorter post-failure interval detected recovery sooner and increased probe volume during a persistent outage. Runtime resource use and comparative latency remain unmeasured. See [scheduling rules and experiment definitions](docs/ALGORITHMS.md).

## Testing

With the [local development environment](docs/DEVELOPMENT_GUIDE.md#native-development-on-windows) set up, run from the repository root.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s backend/tests -v
.\.venv\Scripts\python.exe -B -m scripts.adaptive_experiment
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location
```

GitHub Actions runs the backend suite and a PostgreSQL Compose smoke test. The smoke test exercises sign-in through the dashboard proxy, monitored failures and recovery, security events, incident evidence and briefings, monitor management, and Adaptive scheduling. See the [testing guide](docs/TESTING_GUIDE.md) for the isolated Docker procedure.

## Scope and next steps

Run one API worker. Monitoring uses exact allowlisted URLs and measures status and time to response headers. Sampled uptime can miss short outages. The demo validates only its lookup routes, and evidence timestamps support investigation without establishing causation. Sentry import is manual and bound to one monitor. OpenAI interpretation is optional and can contain mistakes.

Possible next steps include retention and pagination improvements, alert delivery, and a production deployment design with a separate scheduler and deployment-specific security controls. See [project status](docs/PROJECT_STATUS.md) for the verification boundaries.

Start with the [learning guide](docs/LEARNING_GUIDE.md) if you want to understand the code, or the [codebase guide](docs/CODEBASE_GUIDE.md) if you want to make a change.
