# Learn the PulseGuard codebase

Follow one real data flow at a time. Keep a monitor open in the dashboard and read the associated API response before diving into abstractions.

| Order | Study | Try it yourself |
|---:|---|---|
| 1 | HTTP requests, status codes, and JSON | Open demo `/health`. Use Swagger to compare its healthy response and its controlled 503. |
| 2 | The dashboard request flow | Read [api.js](../frontend/src/api.js), then follow **Run check** from [pages.jsx](../frontend/src/pages.jsx) to the main API. Draw the browser → proxy → API path. |
| 3 | Validation and authorization | Read the monitor schemas and the auth dependency. Explain how a valid request can still fail ownership or allowlisting. |
| 4 | Database relationships | Read the [database design](DATABASE_DESIGN.md) and [models.py](../backend/app/models.py). Trace the same monitor ID across its owner, checks, and incidents. |
| 5 | Incidents and transactions | In [monitoring.py](../backend/app/monitoring.py), follow two failures and a recovery. Explain which writes must succeed or roll back together. |
| 6 | Async scheduling and Adaptive cadence | Follow `check_due` and `schedule_after_check`. Run the simulation and predict what happens to a brief outage after the interval grows. |
| 7 | Integration boundaries | Follow one demo security event, one Sentry fixture, and an incident briefing. Identify what is filtered before data is stored or sent out. |
| 8 | Development and delivery | Run backend tests, build the frontend, run the Compose smoke test, and compare it with the [CI workflow](../.github/workflows/ci.yml). |

For a first independent change, update a user-facing label and trace it through the browser. For a second, add a test for one scheduling rule and observe a controlled failure. For a schema exercise, use a disposable database with an earlier revision and verify historical data after the upgrade.

Once you can explain why each service exists, how a failed probe becomes an incident, and where credentials stay, use the [codebase guide](CODEBASE_GUIDE.md) as your reference for extending the project.
