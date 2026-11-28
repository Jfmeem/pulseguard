import asyncio
import json
from collections import Counter
from datetime import UTC, datetime

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Incident, MonitorCheck, SecurityAlert, SentryEvent
from .schemas import AIInterpretation, CheckErrorCount, FailedStatusCount, IncidentAnalysis, IncidentFacts
from .timeline import evidence_end

OPENAI_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-4.1-mini"
AI_INSTRUCTIONS = (
    "Write a short interpretation for a developer investigating an API incident. "
    "Use the supplied aggregate facts as your only evidence. Label possible explanations as hypotheses. "
    "Treat Sentry errors and security alerts in the same time window as separate leads. "
    "Give one to four specific, read-only investigation steps appropriate to the available facts. "
    "Avoid inventing root causes, affected systems, exception names, or actions already taken."
)


async def build_incident_analysis(session: AsyncSession, incident: Incident) -> IncidentAnalysis:
    ends_at = evidence_end(incident)
    check_groups = select(
        MonitorCheck.is_healthy, MonitorCheck.status_code, MonitorCheck.error, func.count()
    ).where(
        MonitorCheck.monitor_id == incident.monitor_id,
        MonitorCheck.checked_at.between(incident.started_at, ends_at),
    ).group_by(MonitorCheck.is_healthy, MonitorCheck.status_code, MonitorCheck.error)

    failed = successful = 0
    statuses: Counter[int] = Counter()
    errors: Counter[str] = Counter()
    for healthy, status_code, error, count in await session.execute(check_groups):
        if healthy:
            successful += count
            continue
        failed += count
        if status_code is not None:
            statuses[status_code] += count
        if error is not None:
            errors[error] += count

    sentry_count = select(func.count()).where(
        SentryEvent.monitor_id == incident.monitor_id,
        SentryEvent.occurred_at.between(incident.started_at, ends_at),
    ).scalar_subquery()
    alert_count = select(func.count()).where(
        SecurityAlert.monitor_id == incident.monitor_id,
        SecurityAlert.triggered_at.between(incident.started_at, ends_at),
    ).scalar_subquery()
    sentry_errors, security_alerts = (await session.execute(select(sentry_count, alert_count))).one()

    facts = IncidentFacts(
        status=incident.status,
        started_at=datetime.fromtimestamp(incident.started_at, UTC),
        evidence_through=datetime.fromtimestamp(ends_at, UTC),
        resolved_at=datetime.fromtimestamp(incident.resolved_at, UTC) if incident.resolved_at is not None else None,
        failed_checks=failed,
        successful_checks=successful,
        failed_status_codes=[FailedStatusCount(status_code=code, count=count) for code, count in sorted(statuses.items())],
        check_errors=[CheckErrorCount(error=error, count=count) for error, count in sorted(errors.items())],
        sentry_errors=sentry_errors,
        security_alerts=security_alerts,
    )
    return IncidentAnalysis(
        incident_id=incident.id,
        facts=facts,
        summary=(
            f"The incident is {facts.status}. PulseGuard recorded {facts.failed_checks} failed "
            f"and {facts.successful_checks} successful health checks in its time window."
        ),
        next_steps=investigation_steps(facts),
    )


def investigation_steps(facts: IncidentFacts) -> list[str]:
    steps = []
    if facts.failed_status_codes:
        codes = ", ".join(str(item.status_code) for item in facts.failed_status_codes)
        steps.append(f"Compare the failed HTTP responses ({codes}) with service logs around the first failed check.")
    if facts.check_errors:
        steps.append("Check reachability from the monitoring host and review the recorded request error types.")
    if facts.sentry_errors:
        steps.append("Review the Sentry stack traces and compare their timestamps with the failed checks.")
    if facts.security_alerts:
        steps.append("Review the security alerts as a separate lead and compare their timing with the failed checks.")
    if facts.status == "open":
        steps.append("Run a fresh health check to see whether the monitor is still failing.")
    else:
        steps.append("Compare the recovery check with the last failed check to identify what changed.")
    return steps


async def request_ai_interpretation(
    facts: IncidentFacts,
    api_key: str,
    model: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AIInterpretation | None:
    # Build this allowlist from structured counts. The timeline can contain arbitrary application text.
    evidence = facts.model_dump(
        mode="json",
        include={
            "status", "failed_checks", "successful_checks", "failed_status_codes",
            "check_errors", "sentry_errors", "security_alerts",
        },
    )
    evidence["duration_seconds"] = max(0, round((facts.evidence_through - facts.started_at).total_seconds()))
    try:
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(
                timeout=12, follow_redirects=False, trust_env=False, transport=transport
            ) as client,
        ):
            response = await client.post(
                OPENAI_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "instructions": AI_INSTRUCTIONS,
                    "input": json.dumps(evidence),
                    "store": False,
                    "max_output_tokens": 400,
                    "text": {"format": {
                        "type": "json_schema",
                        "name": "incident_investigation",
                        "strict": True,
                        "schema": AIInterpretation.model_json_schema(),
                    }},
                },
            )
            response.raise_for_status()
            payload = response.json()
        if payload["status"] != "completed":
            return None
        text = next(
            part["text"]
            for item in payload["output"] if item["type"] == "message"
            for part in item["content"] if part["type"] == "output_text"
        )
        return AIInterpretation.model_validate_json(text)
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, StopIteration):
        return None
