from dataclasses import dataclass
from hmac import compare_digest
from os import getenv
from time import time
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Monitor, MonitorOwnership, SecurityAlert, SecurityEvent, User
from .schemas import SecurityEventCreate, SecurityIngestRead

FAILURE_THRESHOLD = 5
WINDOW_SECONDS = 300
ALERT_TYPE = "repeated_login_failures"
ingest_header = APIKeyHeader(
    name="X-PulseGuard-Ingest-Key", scheme_name="SecurityEventKey", auto_error=False
)


@dataclass(frozen=True)
class IngestBinding:
    monitor_id: int
    username: str


async def require_ingest_key(key: Annotated[str | None, Depends(ingest_header)]) -> IngestBinding:
    expected_key = getenv("PULSEGUARD_SECURITY_INGEST_KEY", "").strip()
    username = getenv("PULSEGUARD_SECURITY_USERNAME", "").strip().lower()
    monitor = getenv("PULSEGUARD_SECURITY_MONITOR_ID", "").strip()
    if len(expected_key.encode()) < 32 or not username or not monitor.isascii() or not monitor.isdecimal():
        raise HTTPException(status_code=503, detail="Configure the security ingest key, username, and monitor ID")
    if len(monitor) > 10 or not 1 <= int(monitor) <= 2_147_483_647:
        raise HTTPException(status_code=503, detail="Configure a valid security ingest monitor ID")
    if key is None or not compare_digest(key.encode(), expected_key.encode()):
        raise HTTPException(
            status_code=401, detail="Invalid security ingest key", headers={"WWW-Authenticate": "APIKey"}
        )
    return IngestBinding(monitor_id=int(monitor), username=username)


SecurityIngest = Annotated[IngestBinding, Depends(require_ingest_key)]


async def authorize_monitor(session: AsyncSession, binding: IngestBinding, monitor_id: int) -> None:
    if binding.monitor_id != monitor_id:
        raise HTTPException(status_code=404, detail="Monitor not found")
    query = (
        select(Monitor.state)
        .join(MonitorOwnership, MonitorOwnership.monitor_id == Monitor.id)
        .join(User, User.id == MonitorOwnership.user_id)
        .where(Monitor.id == monitor_id, User.username == binding.username)
        .with_for_update(of=Monitor)
    )
    state = await session.scalar(query)
    if state is None:
        raise HTTPException(status_code=404, detail="Monitor not found")
    if state == "archived":
        raise HTTPException(status_code=409, detail="This monitor is archived and its history is read-only")


async def record_security_event(
    session: AsyncSession, monitor_id: int, body: SecurityEventCreate
) -> SecurityIngestRead:
    event_id = str(body.event_id)
    existing = await session.scalar(
        select(SecurityEvent.id).where(SecurityEvent.monitor_id == monitor_id, SecurityEvent.event_id == event_id)
    )
    if existing is not None:
        return SecurityIngestRead(recorded=False)

    now = time()
    window_start = now - WINDOW_SECONDS
    session.add(SecurityEvent(
        monitor_id=monitor_id,
        event_id=event_id,
        event_type=body.event_type,
        request_method=body.request_method,
        request_rule=body.request_rule,
        source_fingerprint=body.source_fingerprint,
        received_at=now,
    ))
    alert_type = "suspicious_request"
    failures = 0
    if body.event_type == "login_failed":
        alert_type = ALERT_TYPE
        failures = await session.scalar(
            select(func.count()).where(
                SecurityEvent.monitor_id == monitor_id,
                SecurityEvent.event_type == body.event_type,
                SecurityEvent.source_fingerprint == body.source_fingerprint,
                SecurityEvent.received_at.between(window_start, now),
            )
        )
        if failures < FAILURE_THRESHOLD:
            return SecurityIngestRead(recorded=True)

    recent_alert = await session.scalar(
        select(SecurityAlert.id).where(
            SecurityAlert.monitor_id == monitor_id,
            SecurityAlert.alert_type == alert_type,
            SecurityAlert.request_method == body.request_method,
            SecurityAlert.request_rule == body.request_rule,
            SecurityAlert.source_fingerprint == body.source_fingerprint,
            SecurityAlert.triggered_at.between(window_start, now),
        ).limit(1)
    )
    if recent_alert is not None:
        return SecurityIngestRead(recorded=True)

    alert = SecurityAlert(
        monitor_id=monitor_id,
        alert_type=alert_type,
        request_method=body.request_method,
        request_rule=body.request_rule,
        source_fingerprint=body.source_fingerprint,
        triggered_at=now,
        failure_count=failures,
    )
    session.add(alert)
    await session.flush()
    return SecurityIngestRead(recorded=True, alert_id=alert.id)
