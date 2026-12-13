# Project status

PulseGuard is a functional single-instance portfolio MVP for local or controlled use. The standard demo runs without third-party services.

| Module | Verified path | Boundaries |
|---|---|---|
| Monitoring and monitor controls | Backend suite and real Compose probes, editing, pause, resume, archive, and history | Exact URL allowlist, one API worker, sampled uptime, and bounded HTTP GETs. |
| Incidents and evidence | Backend suite and Compose transition from healthy to 503 to resolved, with security alerts in the timeline | Correlation by monitor and time. No root-cause inference or notification delivery. |
| Authentication | Backend tests and dashboard-proxy sign-in | Local CLI accounts, Argon2, short-lived JWTs, owner scoping, and process-local login rate limits. Public hosting would require a separate hardening review. |
| Security tracking | Backend and Compose tests for event ingestion, deduplication, synthetic login failures, and benign versus rejected demo GET and POST requests | Demo lookup validation and one configured producer binding. No broad traffic inspection or automatic external login instrumentation. |
| Sentry | Captured SDK fixture and mocked import HTTP tests, including tag checks, privacy filtering, deduplication, and timeline scoping | Live calls need account configuration. Manual import, one monitor binding, recent data and page caps. |
| Local and OpenAI briefings | Rule-based briefing through Compose. Structured optional model request, response, and fallback tested with mock transport | Live provider calls require a configured key and quota. Review interpretations as suggestions. |
| Adaptive monitoring | Controlled-clock suite, rollback and restart tests, and live Compose probe cadence changes | Single-instance assumptions. Long intervals can delay initial detection or miss short outages. |
| Fixed/Adaptive comparison | Reproducible deterministic experiment with published metrics | Simulated probes and time. Real load and resource use have not been measured. |
| Dashboard, data, and delivery | Production build, browser walkthrough with [real demo screenshots](../README.md#dashboard-preview), SQLite legacy upgrade tests, and fresh PostgreSQL startup at migration head | Client-side pagination and data retention are limited. Database backups are operator-managed. |

## Release verification

- The complete backend suite passed 21 tests, including a simultaneous scheduler regression and adaptive transaction rollback.
- The production frontend build, Compose configuration and smoke tests, and the deterministic experiment passed. The Compose smoke used real localhost HTTP and PostgreSQL.
- Package advisory checks reported zero known issues for the resolved Python requirements and locked npm dependencies at release verification time. Container base-image vulnerability scanning is separate.
- The release verification had no configured Sentry credentials or OpenAI key. Provider behavior was verified with fixtures and mock transports.

## Public repository considerations

The tracked configuration template contains placeholders. Keep backups, credentials, and local database files private. Commit author and committer metadata can expose email addresses when a repository becomes public. Review the history before changing visibility. Use a GitHub noreply address for future commits if desired.

The included Compose setup publishes ports only to localhost. For internet hosting, plan TLS, trusted reverse-proxy settings, stable secret storage, retention, backups, dependency hygiene, and service monitoring. The dashboard stores its bearer in session storage. Imported error titles and account/monitor data should be treated as private.

## Next work

Prioritize a retention and export policy, practical alert delivery, and more workload measurement before increasing the number of monitors. If multiple API replicas become necessary, design scheduler leadership and cross-process locking before enabling them. Decide on a redistribution license before inviting external reuse.
