# Troubleshooting

| Symptom | Check and recovery |
|---|---|
| Windows says `Set-Location` is unrecognized | Use PowerShell or switch to the repo on another drive from CMD with `cd /d "PATH_TO_REPO"`. |
| Docker reports a missing `dockerDesktopLinuxEngine` pipe | Start Docker Desktop and wait until its engine is running. Run `docker version` and check the Server section. If it is absent, inspect `docker desktop status` and `wsl -l -v` in PowerShell. |
| Compose fails to bind a port | Use `docker compose ps` to check the stack and `Get-NetTCPConnection -State Listen -LocalPort 5173,8000,8001` to find the listener. Stop the conflicting dev service or override the applicable host port before starting Compose. |
| Sign-in fails or the account appears missing | Verify that you created the account in the database serving the dashboard. Compose PostgreSQL and native SQLite are separate. Run the appropriate account command in the [development guide](DEVELOPMENT_GUIDE.md). |
| Login returns 429 | Wait for the `Retry-After` interval. Successful attempts count against the limit, and clients behind the same proxy may share a bucket. |
| Signed out after restart | Sign in again or configure a stable private `PULSEGUARD_JWT_SECRET` before future restarts. Resetting a password invalidates old tokens. |
| Monitor URL is outside the allowlist | Check the exact URL and the API's startup configuration. Use `http://demo:8001/health` inside Compose and `http://127.0.0.1:8001/health` for native runs. |
| No scheduled checks | Verify the monitor is active and check its next due time. Use `docker compose logs api` to trace startup and errors. Paused and archived monitors cannot be manually checked. |
| Adaptive stays at baseline | Observe five successful scheduled checks at the same interval. Confirm the maximum is greater than baseline and see the recent interval reasons. Manual successes leave the stability streak unchanged. |
| Demo control returns 503 or 401 | 503 means a sufficiently long key has not reached the demo container. 401 means the request key is missing or does not match. Recreate the service with the configured key and authorize in demo Swagger. |
| Rejected request shows `recorded: false` | Check the ingest key, monitor ID, owner, and API origin from the demo container. A rejected request does not need to be stored to return 400. |
| Sentry results are missing | Check region, project slug, read access, monitor binding, and exact service and environment tags. Sync manually. An event outside the incident window can appear in monitor history without appearing in the incident. |
| OpenAI interpretation is unavailable | Check server-side key, model permissions, quota, and connectivity. The local briefing still works. Never put the key in browser code or an issue. |
| A migration or database connection fails | Read the API log and check the target database and credentials. Preserve a backup before changing schema or volume state. Use a disposable copy to reproduce the failure. |

When asking for help, include the Git revision, runtime mode, failing command, and relevant redacted error. Omit your `.env`, database, and credential-bearing headers.
