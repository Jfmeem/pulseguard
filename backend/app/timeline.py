from time import time

from sqlalchemy import and_, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Incident, MonitorCheck, SecurityAlert, SentryEvent
from .schemas import (
    CheckEvidence, CheckRead, IncidentEvidence, SecurityAlertRead, SecurityEvidence,
    SentryEvidence, SentryEventRead,
)


def evidence_end(incident: Incident) -> float:
    return incident.resolved_at if incident.resolved_at is not None else time()


def sentry_evidence_filter(incident: Incident, ends_at: float):
    return and_(
        SentryEvent.monitor_id == incident.monitor_id,
        SentryEvent.occurred_at.between(incident.started_at, ends_at),
        SentryEvent.service.is_not(None),
        SentryEvent.environment.is_not(None),
    )


async def incident_evidence(
    session: AsyncSession, incident: Incident, limit: int, offset: int
) -> list[IncidentEvidence]:
    ends_at = evidence_end(incident)
    checks = select(
        literal("health_check").label("source"),
        MonitorCheck.id.label("record_id"),
        MonitorCheck.checked_at.label("occurred_at"),
    ).where(
        MonitorCheck.monitor_id == incident.monitor_id,
        MonitorCheck.checked_at.between(incident.started_at, ends_at),
    )
    errors = select(literal("sentry"), SentryEvent.id, SentryEvent.occurred_at).where(
        sentry_evidence_filter(incident, ends_at),
    )
    alerts = select(literal("security_alert"), SecurityAlert.id, SecurityAlert.triggered_at).where(
        SecurityAlert.monitor_id == incident.monitor_id,
        SecurityAlert.triggered_at.between(incident.started_at, ends_at),
    )
    items = union_all(checks, errors, alerts).subquery()
    ordering = (items.c.occurred_at, items.c.source, items.c.record_id)
    page = select(items).order_by(*ordering).limit(limit).offset(offset).subquery()
    query = (
        select(MonitorCheck, SentryEvent, SecurityAlert)
        .select_from(page)
        .outerjoin(MonitorCheck, and_(page.c.source == "health_check", MonitorCheck.id == page.c.record_id))
        .outerjoin(SentryEvent, and_(page.c.source == "sentry", SentryEvent.id == page.c.record_id))
        .outerjoin(SecurityAlert, and_(page.c.source == "security_alert", SecurityAlert.id == page.c.record_id))
        .order_by(page.c.occurred_at, page.c.source, page.c.record_id)
    )
    result: list[IncidentEvidence] = []
    for check, error, alert in await session.execute(query):
        if check is not None:
            check_read = CheckRead.model_validate(check)
            result.append(CheckEvidence(occurred_at=check_read.checked_at, check=check_read))
        elif error is not None:
            event_read = SentryEventRead.model_validate(error)
            result.append(SentryEvidence(occurred_at=event_read.occurred_at, event=event_read))
        else:
            alert_read = SecurityAlertRead.model_validate(alert)
            result.append(SecurityEvidence(occurred_at=alert_read.triggered_at, alert=alert_read))
    return result
