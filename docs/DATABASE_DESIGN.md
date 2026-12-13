# Database design

The API uses SQLAlchemy async sessions. Native development uses SQLite by default. Compose uses PostgreSQL. Each database has its own users, settings, and history.

```mermaid
erDiagram
    users ||--o{ monitor_ownership : owns_through
    monitors ||--o| monitor_ownership : owned_by
    monitors ||--o{ monitor_checks : records
    monitors ||--o{ incidents : opens
    monitors ||--o{ sentry_events : imports
    monitors ||--o{ security_events : receives
    monitors ||--o{ security_alerts : raises
```

| Table | What matters |
|---|---|
| `users` | Unique normalized username, Argon2 password hash, and token version. |
| `monitor_ownership` | Monitor ID is the primary key. One ownership row per monitor. Legacy rows can be assigned through `claim-existing`. |
| `monitors` | Target configuration, state, health and failure streak, and durable scheduling fields. Active-state and due-time index supports scheduler selection. |
| `monitor_checks` | Timestamp, HTTP status, latency to headers, health or error, and nullable interval before/after/reason fields. Indexed by monitor and check time. |
| `incidents` | First failure, opened, and nullable resolution timestamps. A partial unique index enforces at most one open incident per monitor. |
| `sentry_events` | Deduplicated by monitor and Sentry event ID. Stores a bounded summary and project, service, and environment metadata. |
| `security_events` | Deduplicated by monitor and event UUID. Stores a fingerprint, classification, optional method and rule, and receipt time. |
| `security_alerts` | Alert category, source fingerprint, optional method and rule, trigger time, and count for failed-login alerts. |

The tables store timestamps as Unix epoch seconds. API read models expose UTC datetimes. Incident evidence is joined by monitor ID and an inclusive time window when requested. The incident holds its lifecycle fields, and evidence remains in the source tables.

## Migration series

| Revision | Adds |
|---|---|
| `0001_monitoring` | Monitors, measurements, incidents, and indexes. |
| `0002_accounts` | Accounts and owner bindings. |
| `0003_sentry_events` | Imported Sentry summaries. |
| `0004_security_events` | Security event and alert records. |
| `0005_monitor_controls` | Active/paused/archived state, due index, and token version. |
| `0006_sentry_identity` | Service and environment metadata for verified evidence. |
| `0007_request_detection` | Method and rule fields for request events and alerts. |
| `0008_adaptive_monitoring` | Mode, bounds, effective interval, stability streak, and reason. Backfills the effective interval from the existing baseline and leaves old check decisions unknown. |

API startup and the account CLI upgrade to head. SQLite upgrades run inside an explicit transaction. Use a new revision for changes to an already-shipped schema. See the [development guide](DEVELOPMENT_GUIDE.md#backup-and-restore) before upgrading an existing installation you care about.
