# Project context

PulseGuard is a portfolio MVP for understanding what happened around an API outage. The dashboard follows a monitor from a sampled health failure to a resolved incident, with related security alerts and optional Sentry events in the same time window. Local demo routes make the workflow reproducible without a real outage or paid API.

## Product decisions

- The owner explicitly configures allowed targets. The first version optimizes for a controlled demo and local operation.
- Every monitor belongs to one account. Account creation and password reset use an operator CLI. Archiving preserves history and is a terminal state.
- Fixed mode is the backward-compatible default. Adaptive mode changes cadence from recent scheduled results and explicit bounds. Saving every interval decision makes the behavior explainable.
- Two failures open an incident and a single success resolves it. Related events are investigation leads based on monitor and time.
- Security ingest and Sentry each have an explicit monitor binding. The demo uses a separate control key. Optional OpenAI receives structured aggregates and is separate from the rule-based briefing.
- The FastAPI process owns scheduling. SQLite supports native development. Docker Compose uses PostgreSQL and publishes only loopback ports.

| Milestone | Delivered |
|---|---|
| Foundation and management | Allowlisted probes, concurrent scheduling, persistence, ownership, authentication, pause and archive, Docker, and CI. |
| Sentry evidence | Demo exception capture, manual import, identity checks, deduplication, and timeline correlation. |
| Security monitoring | Producer-authenticated events, repeated failure alerts, and controlled GET and POST validation. |
| Briefings | Deterministic evidence counts and steps, plus optional OpenAI interpretation with fallback. |
| Adaptive cadence | Fixed and Adaptive modes, durable state and decisions, tests, and a reproducible simulation. |

See [project status](PROJECT_STATUS.md) for verified behavior and limits, and [architecture](ARCHITECTURE.md) for runtime relationships.
