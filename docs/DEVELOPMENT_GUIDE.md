# Development guide

## Docker Compose

Start Docker Desktop, copy the template on a fresh clone with `Copy-Item .env.example .env`, and run `docker compose up --build --wait` from the root. Use `docker compose ps` to check service health and `docker compose logs api` for migration or startup errors.

```powershell
docker compose exec api python -m backend.app.accounts create operator
docker compose exec api python -m backend.app.accounts reset-password operator
```

The second command is for password recovery. It invalidates existing tokens and keeps monitor ownership. Use `claim-existing operator` only when assigning legacy unowned monitors to the intended owner. Run `docker compose down` to stop services and preserve the volume.

## Native development on Windows

Use Python 3.11 or newer and a Node version supported by [frontend/package.json](../frontend/package.json). From the repository root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m backend.app.accounts create operator
```

Run each server in its own PowerShell window. Start these two commands from the repository root. SQLite defaults to a file named `pulseguard.db` in the current directory.

```powershell
# Main API window
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
```

```powershell
# Demo API window
.\.venv\Scripts\python.exe -m uvicorn --app-dir demo-app main:app --port 8001 --no-access-log
```

```powershell
# Dashboard window
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Open the [dashboard](http://127.0.0.1:5173) and monitor `http://127.0.0.1:8001/health`. Native PowerShell environment settings must be set in the window starting each process. Compose reads the ignored root `.env` file. Restart affected services after changes. To use an existing PostgreSQL server natively, provision a database and set `PULSEGUARD_DATABASE_URL` to a `postgresql+asyncpg` URL in both the account CLI and API shells.

## Demo controls

Generate a random key of at least 32 characters and keep it in a password manager or in your ignored local `.env`. To enter it in the current PowerShell session without showing it on screen:

```powershell
$env:PULSEGUARD_DEMO_CONTROL_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Demo control key' -AsSecureString)).Password
docker compose up --build --wait
```

In [demo Swagger](http://127.0.0.1:8001/docs), authorize **DemoControlKey**. For native runs use the same environment assignment in the demo API window before starting it. The key protects the health toggle, exception trigger, simulated login failures, and lookup routes. The normal health endpoint remains available.

## Integrations and environment

| Settings | Usage |
|---|---|
| `PULSEGUARD_ALLOWED_URLS` | Comma-separated exact URLs reachable from the API. Use service hostname `demo` in Compose, loopback for native development. Restart the API after changes. |
| `PULSEGUARD_JWT_SECRET` | Stable private signing secret of at least 32 bytes. If unset, restarting the API signs users out. |
| `PULSEGUARD_POSTGRES_PASSWORD` | Compose database password. Set before initializing a non-disposable database. Updating only the environment after initialization does not change an existing database role password. |
| `PULSEGUARD_DASHBOARD_PORT`, `PULSEGUARD_API_PORT`, `PULSEGUARD_DEMO_PORT` | Host port overrides. |
| `PULSEGUARD_SECURITY_USERNAME`, `PULSEGUARD_SECURITY_MONITOR_ID`, `PULSEGUARD_SECURITY_INGEST_KEY` | Assign an owner and monitor ID after registering the monitor. Use a separate random key of at least 32 bytes. For native use the same ID and key in the demo shell. `PULSEGUARD_SECURITY_API_ORIGIN` is optional in native mode. |
| `PULSEGUARD_SENTRY_DSN` | Demo exception capture. Create the Sentry project and use that project's DSN. |
| `PULSEGUARD_SENTRY_ORG`, `PULSEGUARD_SENTRY_PROJECT`, `PULSEGUARD_SENTRY_REGION`, `PULSEGUARD_SENTRY_AUTH_TOKEN` | Manual import. Use region `us` or `de` and a read token with access to the project. |
| `PULSEGUARD_SENTRY_USERNAME`, `PULSEGUARD_SENTRY_MONITOR_ID`, `PULSEGUARD_SENTRY_SERVICE`, `PULSEGUARD_SENTRY_ENVIRONMENT` | Import binding. The provided demo emits service `pulseguard-demo`; its environment defaults to `development`. Use matching tags when importing. |
| `PULSEGUARD_OPENAI_API_KEY`, `PULSEGUARD_OPENAI_MODEL` | Optional Responses API interpretation. The default is `gpt-4.1-mini`. The rule-based briefing is always available. |

**Sentry check.** Open an incident, trigger `POST /demo/sentry-error`, and look for the event in Sentry. Click **Sync Sentry** on the bound monitor and then open the incident timeline. Repeat the sync to check deduplication. One manual sync reads up to five pages from the last 24 hours.

**Security check.** With a binding configured, submit a valid item ID such as `demo-item` to the demo GET and POST lookup routes, then submit `demo item`. The latter should return 400 and appear in **Security**. Send five synthetic failed-login events with the same demo source within five minutes to verify the separate alert.

**AI check.** Generate a local briefing, then select **AI explanation** for the same incident. The request consumes provider quota if configured. Review whether the optional interpretation is grounded in the displayed facts.

## Backup and restore

Use a private folder outside the repository. The database, dump, and environment file can contain sensitive application data. Keep encrypted backups or store configuration in a secret manager. Record the Git revision for restore.

For Compose PostgreSQL, run while the database service is healthy:

```powershell
$backupDir = Join-Path $env:USERPROFILE 'PulseGuardBackups'
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
docker compose exec -T db pg_dump -U pulseguard -d pulseguard -Fc -f /tmp/pulseguard-backup.dump
docker compose cp db:/tmp/pulseguard-backup.dump (Join-Path $backupDir "pulseguard-$stamp.dump")
if (Test-Path .env) { Copy-Item .env (Join-Path $backupDir "pulseguard-$stamp.env") }
git rev-parse HEAD
```

Confirm that each Docker command succeeds, then restore the dump to a fresh project to verify it. The following example requires a new project name with an empty PostgreSQL volume:

```powershell
$dump = Read-Host 'Full path to the saved .dump file'
docker compose -p pulseguard-restore up db --wait
docker compose -p pulseguard-restore cp "$dump" db:/tmp/pulseguard-restore.dump
docker compose -p pulseguard-restore exec -T db pg_restore --exit-on-error --no-owner -U pulseguard -d pulseguard /tmp/pulseguard-restore.dump
```

For native SQLite, take a consistent snapshot from the repository root. To restore, stop the native API and point `PULSEGUARD_DATABASE_URL` at a private copy of the snapshot first, then verify it before replacing any active database.

```powershell
$backupDir = Join-Path $env:USERPROFILE 'PulseGuardBackups'
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$snapshot = Join-Path $backupDir ("pulseguard-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + ".db")
.\.venv\Scripts\python.exe -c "import sqlite3,sys; src=sqlite3.connect('file:pulseguard.db?mode=ro',uri=True); dst=sqlite3.connect(sys.argv[1]); src.backup(dst); dst.close(); src.close()" "$snapshot"
```
