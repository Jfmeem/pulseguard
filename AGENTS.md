# Working on PulseGuard

- Read [project context](docs/PROJECT_CONTEXT.md) and use the [codebase guide](docs/CODEBASE_GUIDE.md) to find the relevant module.
- The API and scheduler run in one process. Preserve the per-monitor lock, serialized write discipline, and the transaction that saves probe, incident, and schedule changes together.
- Owner-facing data queries must enforce monitor ownership. Keep the stateless probe, monitored probe, demo controls, and producer ingest authorization separate.
- Keep exact target allowlisting, disabled redirects, and bounded request handling. Use controlled endpoints when testing.
- Store only necessary evidence. Treat imported error text as untrusted. Keep raw request contents and identifiers out of the OpenAI payload.
- Make schema changes with a new Alembic revision and test both fresh creation and an upgrade. Preserve check and incident history.
- Keep credentials, user databases, generated frontend bundles, and temporary files out of Git. Use placeholder-only examples and disposable test data.
- Run the [testing guide](docs/TESTING_GUIDE.md) for changes that affect the corresponding backend, frontend, or Compose path. Report which checks used mocks or external services.
- Update the relevant docs alongside behavior changes. Get owner approval before publishing repository visibility, rewriting history, deleting data, or changing architecture.
