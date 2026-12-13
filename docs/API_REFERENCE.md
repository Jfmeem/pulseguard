# API reference

The dashboard calls the routes below through its `/api` proxy. The main API serves its interactive schema at [localhost port 8000](http://127.0.0.1:8000/docs). The demo API has its [own schema](http://127.0.0.1:8001/docs). The schemas in [schemas.py](../backend/app/schemas.py) define the exact payloads.

| Main API | Purpose |
|---|---|
| `POST /auth/token` | Submit form-encoded `username` and `password`. Use the returned access token as `Authorization: Bearer …`. |
| `GET /auth/me` | Return the signed-in account ID and username. |
| `GET /dashboard/summary` | Owner-scoped monitor and incident counts. |
| `POST /checks` | Run an owner-authenticated one-off probe of an allowlisted URL. The result is transient. |
| `GET /monitors`, `POST /monitors` | List the owner's monitors or register a monitor. |
| `GET /monitors/{id}`, `PUT /monitors/{id}` | Read or edit the monitor's settings. |
| `PATCH /monitors/{id}/state` | Set `active`, `paused`, or `archived`. Archive is terminal. |
| `GET /monitors/{id}/checks`, `POST /monitors/{id}/checks` | List saved checks or perform a recorded manual check. |
| `GET /monitors/{id}/uptime?hours=24` | Healthy sample percentage during a 1–720 hour window. |
| `POST /monitors/{id}/sentry/sync` | Import from the configured Sentry project and identity. |
| `GET /monitors/{id}/sentry/events` | List stored Sentry summaries. |
| `POST /monitors/{id}/security/events` | Submit a UUID, event type, and hexadecimal source fingerprint. Uses `X-PulseGuard-Ingest-Key` and the configured monitor binding. Request events also require method and rule. |
| `GET /monitors/{id}/security/events`, `GET /monitors/{id}/security/alerts` | List owner-scoped events and alerts. |
| `GET /incidents` | List incidents with optional monitor and status filters. |
| `GET /incidents/{id}`, `GET /incidents/{id}/timeline` | Read incident metadata and checks, or request the combined chronological evidence. |
| `POST /incidents/{id}/analysis` | Send `{"use_ai":false}` for the local briefing or `{"use_ai":true}` to request the optional interpretation alongside it. |

Monitor settings include `name`, `url`, `expected_status`, and `interval_seconds`. Adaptive additionally requires `monitoring_mode: "adaptive"`, `min_interval_seconds`, and `max_interval_seconds`. Fixed is the creation default. Read responses expose the effective interval, next due time, and scheduling reason. Most list endpoints use `limit` and `offset`; the maximum page size is 200.

| Demo API | Purpose |
|---|---|
| `GET /health`, `GET /unavailable` | Current health and a permanent 503 fixture. |
| `PUT /health/status` | Set health using `{"healthy":false}` or `{"healthy":true}`. |
| `POST /demo/sentry-error` | Raise a controlled exception for configured Sentry capture. |
| `POST /demo/security/failure` | Send a synthetic failed-login event using a demo label. |
| `GET /demo/lookup?item=demo-item`, `POST /demo/lookup` | Validate one item ID in the query or JSON body and report rejected input. |

All demo mutation and lookup routes require `X-PulseGuard-Demo-Key`. A missing demo configuration returns 503. Common main API responses are 401 for a missing or invalid token, 404 for an unknown or differently owned record, 409 for a state or integration binding conflict, 422 for validation, and 429 for excessive sign-in attempts. Never send auth tokens in URLs.
