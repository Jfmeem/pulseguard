# Algorithms

## Availability and incidents

`check_due` selects the oldest active due monitors, up to 10 per scan. Concurrent tasks use per-monitor locks and recheck the due time after obtaining the lock. A bounded GET to an exact allowlisted target compares the status to the owner's expected status. A failure can be a mismatch, timeout, connection error, or a URL removed from the allowlist. Latency measures time to response headers. Uptime is healthy checks divided by recorded checks within the chosen window.

The recording transaction updates the failure streak and first failure timestamp. The second consecutive failure opens one incident. Further failures keep the incident open. A healthy check resolves that incident and clears the streak. Manual recorded checks participate in these transitions. The transient `POST /checks` does not.

## Fixed and Adaptive cadence

- Fixed schedules its next probe from the previous recorded check's completion plus the configured interval.
- Adaptive starts at the configured interval and enforces `5 ≤ minimum ≤ configured ≤ maximum ≤ 86400` seconds.
- Five consecutive healthy scheduled checks at the current interval increase it to `min(maximum, ceil(1.5 × current))` with a new streak. At the maximum it stays there.
- A failure sets the minimum and clears the streak. A manual failure keeps the earlier of the existing due time and completion plus the minimum.
- The first success following a failure restores the baseline and clears the streak. A routine manual success saves its result without advancing the adaptive streak or moving the next due time.
- A healthy scheduled check started more than one current interval after its due time resets to the baseline and becomes the first fresh sample. Resume and settings changes clear the old streak. Name-only edits retain it. Paused and archived monitors are excluded from scheduling.

Five successes are a sample-based heuristic. The existing check record stores effective interval before and after the decision and a reason. The schedule's due time, effective interval, and streak survive restart and commit with the check and incident transition.

## Reproduce the comparison

Run `python -B -m scripts.adaptive_experiment` from the repository root inside the backend environment. The model uses a 900-second horizon and zero probe duration. Each mode has a 30-second baseline; Adaptive has 5–120 second bounds. Outages start at second 380 and are persistent, end at second 401, or end at second 500. Metrics count probes, time from onset to first failed and incident-opening probes, time from restoration to the first healthy probe after detection, and outages missed entirely. See the [results](../README.md#adaptive-monitoring-experiment).

## Security, evidence, and briefings

The demo accepts a single 1–64 character ASCII item ID in a bounded query or JSON body. Rule violations return 400 and attempt to record metadata. A source fingerprint is an HMAC rather than a raw IP or label. Ingest stores one event per monitor and UUID. Five login-failure events from one source within five minutes raise an alert; the same source has a five-minute cooldown. Request alerts have a cooldown per source, method, and rule. A failed record attempt leaves the invalid request rejected.

Sentry import verifies the configured project, service, and environment and deduplicates event IDs. Incident correlation uses the same monitor and the period from first failure to recovery or the current time. Timeline items are sorted by timestamp, source, and ID. The rule-based briefing aggregates the whole window. Optional OpenAI receives status, duration, and counts, and returns a validated interpretation when available. Similar timing is an investigation lead. Treat model output and event titles as untrusted text.
