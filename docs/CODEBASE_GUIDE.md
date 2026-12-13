# Codebase guide

| Area | Files | What to follow |
|---|---|---|
| App lifecycle and routes | [main.py](../backend/app/main.py), [dependencies.py](../backend/app/dependencies.py) | `lifespan`, `create_app`, per-request session and ownership helpers. |
| Contracts and persistence | [schemas.py](../backend/app/schemas.py), [models.py](../backend/app/models.py), [database.py](../backend/app/database.py) | Pydantic validation, relational tables, sessions, and Alembic startup. |
| Checks and scheduling | [monitoring.py](../backend/app/monitoring.py), [monitoring_policy.py](../backend/app/monitoring_policy.py) | `check_endpoint`, `check_due`, `run`, `record_check`, `schedule_after_check`. |
| Accounts and tokens | [accounts.py](../backend/app/accounts.py), [auth.py](../backend/app/auth.py) | Create or reset an account, issue a JWT, resolve the current user, and throttle login attempts. |
| Integrations | [sentry_events.py](../backend/app/sentry_events.py), [security_events.py](../backend/app/security_events.py), [demo API](../demo-app/main.py) | Verify identity and deduplicate, authenticate producers, fingerprint sources, and validate query or JSON input. |
| Incident investigation | [timeline.py](../backend/app/timeline.py), [incident_analysis.py](../backend/app/incident_analysis.py) | Merge the evidence stream, aggregate the full incident, and optionally call OpenAI. |
| Dashboard | [app.jsx](../frontend/src/app.jsx), [api.js](../frontend/src/api.js), [pages.jsx](../frontend/src/pages.jsx), [monitor-controls.jsx](../frontend/src/monitor-controls.jsx), [response-chart.jsx](../frontend/src/response-chart.jsx) | Hash routing, token-aware fetch, page rendering, settings forms, and latency chart. |
| Verification and delivery | [backend tests](../backend/tests), [smoke test](../scripts/compose_smoke.py), [simulation](../scripts/adaptive_experiment.py), [Compose](../compose.yaml), [CI](../.github/workflows/ci.yml) | Use the smallest relevant test, then run the release checks. |

## Trace one feature

For **Run check**, start in `MonitorDetail`, follow its API POST, and find `run_monitor_check` in `main.py`. Follow `MonitoringService.run` into `check_endpoint` and `record_check`. Review the returned check schema and the dashboard refresh. Use a saved failed result and the linked incident to see where the data goes.

When editing a contract, check the Pydantic model, ORM or migration, ownership path, TypeScript-free React caller, and fixtures together. For background behavior use a controlled clock and mocking transport, then verify one real HTTP path through Compose.
