# Testing guide

## Backend and frontend

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s backend/tests -v
.\.venv\Scripts\python.exe -B -m scripts.adaptive_experiment
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location
```

The suite uses disposable SQLite databases and in-process API clients. Tests cover auth and ownership, login limits, lifecycle and concurrency, data migration, Sentry capture and import, security ingestion, evidence grouping, briefing and OpenAI fallback, and Adaptive scheduling and rollback. External service interactions use fixtures and controlled transports.

## Isolated PostgreSQL and Docker smoke test

Run from the repository root with the backend virtual environment installed. Open a fresh PowerShell window, make sure ports 15173, 18000, and 18001 are free, and use these test-only fixture values:

```powershell
$testEnvFile = [System.IO.Path]::GetTempFileName()
$env:PULSEGUARD_DASHBOARD_PORT = '15173'
$env:PULSEGUARD_API_PORT = '18000'
$env:PULSEGUARD_DEMO_PORT = '18001'
$env:PULSEGUARD_DEMO_CONTROL_KEY = 'compose-smoke-demo-control-key-test-only'
$env:PULSEGUARD_SECURITY_USERNAME = 'compose-ci'
$env:PULSEGUARD_SECURITY_MONITOR_ID = '1'
$env:PULSEGUARD_SECURITY_INGEST_KEY = 'compose-smoke-ingest-key-test-only'
$project = 'pulseguard-smoke-' + [guid]::NewGuid().ToString('N').Substring(0, 8)

docker compose --env-file "$testEnvFile" -p "$project" config --quiet
docker compose --env-file "$testEnvFile" -p "$project" up --build --wait
docker compose --env-file "$testEnvFile" -p "$project" exec -T db psql -U pulseguard -d pulseguard -Atc 'select version_num from alembic_version'
docker compose --env-file "$testEnvFile" -p "$project" exec -T api python -c "import asyncio; from backend.app.accounts import run_command; asyncio.run(run_command('create', 'compose-ci', 'compose-smoke-password'))"
.\.venv\Scripts\python.exe -B scripts\compose_smoke.py
```

Check that each command succeeds. Expect migration head `0008_adaptive_monitoring` and both smoke success messages. Browse the test dashboard on port 15173 if desired. Once finished, run `docker compose --env-file "$testEnvFile" -p "$project" down`. The named project isolates the database. Only add `--volumes` when you intend to discard that disposable project's database.

## Before tagging

1. Run the backend suite, production build, experiment, and isolated smoke test.
2. Verify a fresh checkout and database startup. For migration changes, also verify a database with earlier schema and data.
3. Check the intended Git diff, ignore rules, reachable commits, and remote branch. Use the [project status](PROJECT_STATUS.md) to distinguish live, fixture-based, and simulated verification.
4. Confirm both GitHub Actions jobs for the exact commit when accessible. Use a new tag for a corrected release.
