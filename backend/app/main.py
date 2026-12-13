import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from os import getenv
from time import time
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path, Query
from pydantic import ValidationError
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .auth import CurrentUser, LoginRateLimiter, router as auth_router, signing_key
from .database import database_url, make_engine, migrate_database
from .dependencies import Monitoring, Session
from .incident_analysis import DEFAULT_MODEL, build_incident_analysis, request_ai_interpretation
from .models import Incident, Monitor, MonitorCheck, MonitorOwnership, SecurityAlert, SecurityEvent, SentryEvent
from .monitoring import MonitorInactive, MonitoringService, check_endpoint
from .monitoring_policy import reset_interval
from .schemas import (
    CheckRead,
    CheckRequest,
    CheckResult,
    DashboardSummary,
    IncidentAnalysis,
    IncidentAnalysisRequest,
    IncidentDetail,
    IncidentEvidence,
    IncidentRead,
    IncidentStatus,
    MonitorCreate,
    MonitorRead,
    MonitorStateUpdate,
    MonitorUpdate,
    SecurityAlertRead,
    SecurityEventCreate,
    SecurityEventRead,
    SecurityIngestRead,
    SentryEventRead,
    SentrySyncRead,
    UptimeRead,
)
from .security_events import SecurityIngest, authorize_monitor, record_security_event
from .sentry_events import SentryRequestError, SentrySettings, fetch_project_events, save_project_events
from .timeline import incident_evidence


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.jwt_secret = signing_key()
    app.state.password_checks = asyncio.Semaphore(2)
    app.state.login_rate_limiter = LoginRateLimiter()
    engine = make_engine(app.state.database_url or database_url())
    try:
        await migrate_database(engine)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        app.state.monitoring = MonitoringService(sessions)
        stop = asyncio.Event()
        scheduler = asyncio.create_task(app.state.monitoring.schedule(stop))
        try:
            yield
        finally:
            stop.set()
            await scheduler
    finally:
        await engine.dispose()


Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]
EntityID = Annotated[int, Path(ge=1, le=2_147_483_647)]
INTERVAL_FIELDS = ("interval_seconds", "monitoring_mode", "min_interval_seconds", "max_interval_seconds")


def create_app(url: str | None = None) -> FastAPI:
    app = FastAPI(title="PulseGuard", lifespan=lifespan)
    app.state.database_url = url
    app.include_router(auth_router)

    @app.post("/checks", response_model=CheckResult)
    async def run_check(check: CheckRequest, _user: CurrentUser):
        return await check_endpoint(check.url)

    @app.post("/monitors", response_model=MonitorRead, status_code=201)
    async def register_monitor(
        settings: MonitorCreate, user: CurrentUser, session: Session, monitoring: Monitoring
    ):
        monitor = Monitor(
            **settings.model_dump(), next_check_at=time() + settings.interval_seconds
        )
        reset_interval(monitor)
        async with monitoring.write_lock:
            session.add(monitor)
            await session.flush()
            session.add(MonitorOwnership(monitor_id=monitor.id, user_id=user.id))
            await session.commit()
        return monitor

    @app.get("/monitors", response_model=list[MonitorRead])
    async def list_monitors(
        user: CurrentUser, session: Session, limit: Limit = 50, offset: Offset = 0
    ):
        query = (
            select(Monitor)
            .where(Monitor.id.in_(owned_ids(user.id)))
            .order_by(Monitor.id)
            .limit(limit)
            .offset(offset)
        )
        return list(await session.scalars(query))

    @app.get("/monitors/{monitor_id}", response_model=MonitorRead)
    async def get_monitor(monitor_id: EntityID, user: CurrentUser, session: Session):
        return await require_monitor(session, monitor_id, user.id)

    @app.put("/monitors/{monitor_id}", response_model=MonitorRead)
    async def update_monitor(
        monitor_id: EntityID, settings: MonitorUpdate, user: CurrentUser,
        session: Session, monitoring: Monitoring,
    ):
        user_id = user.id
        await session.close()
        async with modify_owned_monitor(monitoring, monitor_id, user_id) as (monitor, write_session):
            require_unarchived(monitor)
            values = settings.model_dump()
            if "monitoring_mode" not in settings.model_fields_set:
                values["monitoring_mode"] = monitor.monitoring_mode
            if values["monitoring_mode"] == "adaptive":
                for field in ("min_interval_seconds", "max_interval_seconds"):
                    if field not in settings.model_fields_set:
                        values[field] = getattr(monitor, field)
            try:
                values = MonitorCreate.model_validate(values).model_dump()
            except ValidationError as error:
                raise HTTPException(status_code=422, detail=error.errors()[0]["msg"]) from None
            interval_changed = any(values[field] != getattr(monitor, field) for field in INTERVAL_FIELDS)
            target_changed = settings.url != monitor.url or settings.expected_status != monitor.expected_status
            if target_changed:
                open_incident = await write_session.scalar(select(Incident.id).where(
                    Incident.monitor_id == monitor.id, Incident.resolved_at.is_(None)
                ))
                if open_incident is not None:
                    raise HTTPException(status_code=409, detail="Resolve the open incident before changing the target or expected status")
                monitor.last_checked_at = None
                monitor.last_is_healthy = None
                monitor.failure_streak = 0
                monitor.first_failed_at = None
            for field, value in values.items():
                setattr(monitor, field, value)
            if target_changed or interval_changed:
                reset_interval(monitor, "settings_changed")
                if monitor.monitoring_mode == "adaptive" and monitor.last_is_healthy is False:
                    monitor.effective_interval_seconds = monitor.min_interval_seconds
                monitor.next_check_at = time() + (0 if target_changed else monitor.effective_interval_seconds)
        return monitor

    @app.patch("/monitors/{monitor_id}/state", response_model=MonitorRead)
    async def change_monitor_state(
        monitor_id: EntityID, change: MonitorStateUpdate, user: CurrentUser,
        session: Session, monitoring: Monitoring,
    ):
        user_id = user.id
        await session.close()
        async with modify_owned_monitor(monitoring, monitor_id, user_id) as (monitor, _):
            if monitor.state != change.state:
                require_unarchived(monitor)
                monitor.state = change.state
                if change.state == "active":
                    reset_interval(monitor, "resumed")
                    monitor.next_check_at = time()
                else:
                    monitor.failure_streak = 0
                    monitor.first_failed_at = None
        return monitor

    @app.post("/monitors/{monitor_id}/checks", response_model=CheckRead, status_code=201)
    async def run_monitor_check(
        monitor_id: EntityID, user: CurrentUser, monitoring: Monitoring, session: Session
    ):
        await require_monitor(session, monitor_id, user.id)
        # Release the request's connection before the service opens its own sessions.
        await session.close()
        try:
            check = await monitoring.run(monitor_id)
        except MonitorInactive as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        if check is None:
            raise HTTPException(status_code=404, detail="Monitor not found")
        return check

    @app.get("/monitors/{monitor_id}/checks", response_model=list[CheckRead])
    async def list_checks(
        monitor_id: EntityID,
        user: CurrentUser,
        session: Session,
        limit: Limit = 50,
        offset: Offset = 0,
    ):
        await require_monitor(session, monitor_id, user.id)
        query = (
            select(MonitorCheck)
            .where(MonitorCheck.monitor_id == monitor_id)
            .order_by(MonitorCheck.checked_at.desc(), MonitorCheck.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await session.scalars(query))

    @app.get("/monitors/{monitor_id}/uptime", response_model=UptimeRead)
    async def get_uptime(
        monitor_id: EntityID,
        user: CurrentUser,
        session: Session,
        hours: Annotated[int, Query(ge=1, le=720)] = 24,
    ):
        await require_monitor(session, monitor_id, user.id)
        query = select(func.count(), func.count().filter(MonitorCheck.is_healthy)).where(
            MonitorCheck.monitor_id == monitor_id,
            MonitorCheck.checked_at >= time() - hours * 3600,
        )
        total, successful = (await session.execute(query)).one()
        return UptimeRead(
            monitor_id=monitor_id,
            hours=hours,
            total_checks=total,
            successful_checks=successful,
            uptime_percent=round(100 * successful / total, 2) if total else None,
        )

    @app.post("/monitors/{monitor_id}/sentry/sync", response_model=SentrySyncRead, tags=["Sentry"])
    async def sync_sentry_events(
        monitor_id: EntityID, user: CurrentUser, session: Session, monitoring: Monitoring
    ) -> SentrySyncRead:
        user_id = user.id
        require_unarchived(await require_monitor(session, monitor_id, user_id))
        try:
            settings = SentrySettings.from_environment()
        except ValueError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        if settings.monitor_id != monitor_id or settings.username != user.username:
            raise HTTPException(status_code=409, detail="Sentry import is not configured for this monitor")

        await session.close()
        try:
            events, has_more = await fetch_project_events(settings)
        except SentryRequestError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from None

        async with monitoring.write_lock, monitoring.sessions() as write_session:
            require_unarchived(await require_monitor(write_session, monitor_id, user_id))
            return await save_project_events(write_session, settings, events, has_more)

    @app.get("/monitors/{monitor_id}/sentry/events", response_model=list[SentryEventRead], tags=["Sentry"])
    async def list_sentry_events(
        monitor_id: EntityID,
        user: CurrentUser,
        session: Session,
        limit: Limit = 50,
        offset: Offset = 0,
    ):
        await require_monitor(session, monitor_id, user.id)
        query = (
            select(SentryEvent)
            .where(SentryEvent.monitor_id == monitor_id)
            .order_by(SentryEvent.occurred_at.desc(), SentryEvent.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await session.scalars(query))

    @app.post("/monitors/{monitor_id}/security/events", response_model=SecurityIngestRead, tags=["Security"])
    async def ingest_security_event(
        monitor_id: EntityID, body: SecurityEventCreate, binding: SecurityIngest, monitoring: Monitoring
    ) -> SecurityIngestRead:
        async with monitoring.write_lock, monitoring.sessions.begin() as session:
            await authorize_monitor(session, binding, monitor_id)
            return await record_security_event(session, monitor_id, body)

    @app.get("/monitors/{monitor_id}/security/events", response_model=list[SecurityEventRead], tags=["Security"])
    async def list_security_events(
        monitor_id: EntityID, user: CurrentUser, session: Session, limit: Limit = 50, offset: Offset = 0
    ):
        await require_monitor(session, monitor_id, user.id)
        query = (
            select(SecurityEvent)
            .where(SecurityEvent.monitor_id == monitor_id)
            .order_by(SecurityEvent.received_at.desc(), SecurityEvent.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await session.scalars(query))

    @app.get("/monitors/{monitor_id}/security/alerts", response_model=list[SecurityAlertRead], tags=["Security"])
    async def list_security_alerts(
        monitor_id: EntityID, user: CurrentUser, session: Session, limit: Limit = 50, offset: Offset = 0
    ):
        await require_monitor(session, monitor_id, user.id)
        query = (
            select(SecurityAlert)
            .where(SecurityAlert.monitor_id == monitor_id)
            .order_by(SecurityAlert.triggered_at.desc(), SecurityAlert.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await session.scalars(query))

    @app.get("/incidents", response_model=list[IncidentRead])
    async def list_incidents(
        user: CurrentUser,
        session: Session,
        monitor_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
        status: IncidentStatus | None = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ):
        query = (
            select(Incident)
            .where(Incident.monitor_id.in_(owned_ids(user.id)))
            .order_by(Incident.opened_at.desc(), Incident.id.desc())
        )
        if monitor_id is not None:
            query = query.where(Incident.monitor_id == monitor_id)
        if status == "open":
            query = query.where(Incident.resolved_at.is_(None))
        elif status == "resolved":
            query = query.where(Incident.resolved_at.is_not(None))
        return list(await session.scalars(query.limit(limit).offset(offset)))

    @app.get("/incidents/{incident_id}", response_model=IncidentDetail)
    async def get_incident(
        incident_id: EntityID,
        user: CurrentUser,
        session: Session,
        limit: Limit = 100,
        offset: Offset = 0,
    ):
        incident = await require_incident(session, incident_id, user.id)
        query = select(MonitorCheck).where(
            MonitorCheck.monitor_id == incident.monitor_id,
            MonitorCheck.checked_at >= incident.started_at,
        )
        if incident.resolved_at is not None:
            query = query.where(MonitorCheck.checked_at <= incident.resolved_at)
        query = query.order_by(MonitorCheck.checked_at, MonitorCheck.id).limit(limit).offset(offset)
        return {"incident": incident, "checks": list(await session.scalars(query))}

    @app.get("/incidents/{incident_id}/timeline", response_model=list[IncidentEvidence])
    async def get_incident_timeline(
        incident_id: EntityID,
        user: CurrentUser,
        session: Session,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> list[IncidentEvidence]:
        incident = await require_incident(session, incident_id, user.id)
        return await incident_evidence(session, incident, limit, offset)

    @app.post("/incidents/{incident_id}/analysis", response_model=IncidentAnalysis)
    async def analyze_incident(
        incident_id: EntityID,
        user: CurrentUser,
        session: Session,
        options: IncidentAnalysisRequest | None = None,
    ) -> IncidentAnalysis:
        incident = await require_incident(session, incident_id, user.id)
        analysis = await build_incident_analysis(session, incident)
        if options is None or not options.use_ai:
            return analysis

        api_key = getenv("PULSEGUARD_OPENAI_API_KEY", "").strip()
        if not api_key:
            analysis.ai_status = "not_configured"
            return analysis

        await session.close()
        model = getenv("PULSEGUARD_OPENAI_MODEL", "").strip() or DEFAULT_MODEL
        analysis.ai = await request_ai_interpretation(analysis.facts, api_key, model)
        analysis.ai_status = "generated" if analysis.ai is not None else "unavailable"
        return analysis

    @app.get("/dashboard/summary", response_model=DashboardSummary)
    async def dashboard_summary(user: CurrentUser, session: Session) -> DashboardSummary:
        monitor_ids = owned_ids(user.id)
        open_incidents = (
            select(func.count())
            .select_from(Incident)
            .join(Monitor, Incident.monitor_id == Monitor.id)
            .where(Incident.monitor_id.in_(monitor_ids), Incident.resolved_at.is_(None), Monitor.state != "archived")
            .scalar_subquery()
        )
        query = select(
            func.count(),
            func.count().filter(Monitor.state == "active", Monitor.last_is_healthy.is_(True)),
            func.count().filter(Monitor.state == "active", Monitor.last_is_healthy.is_(False)),
            func.count().filter(Monitor.state == "active", Monitor.last_is_healthy.is_(None)),
            open_incidents,
        ).where(Monitor.id.in_(monitor_ids), Monitor.state != "archived")
        total, healthy, unhealthy, pending, incidents = (await session.execute(query)).one()
        return DashboardSummary(
            total_monitors=total,
            healthy_monitors=healthy,
            unhealthy_monitors=unhealthy,
            pending_monitors=pending,
            open_incidents=incidents,
        )

    return app


def owned_ids(user_id: int) -> Select[tuple[int]]:
    return select(MonitorOwnership.monitor_id).where(MonitorOwnership.user_id == user_id)


@asynccontextmanager
async def modify_owned_monitor(
    monitoring: MonitoringService, monitor_id: int, user_id: int,
) -> AsyncIterator[tuple[Monitor, AsyncSession]]:
    async with monitoring.lock_for(monitor_id), monitoring.write_lock, monitoring.sessions.begin() as session:
        yield await require_monitor(session, monitor_id, user_id), session


def require_unarchived(monitor: Monitor) -> None:
    if monitor.state == "archived":
        raise HTTPException(status_code=409, detail="This monitor is archived and its history is read-only")


async def require_monitor(session: AsyncSession, monitor_id: int, user_id: int) -> Monitor:
    monitor = await session.scalar(
        select(Monitor).where(Monitor.id == monitor_id, Monitor.id.in_(owned_ids(user_id)))
    )
    if monitor is None:
        raise HTTPException(status_code=404, detail="Monitor not found")
    return monitor


async def require_incident(session: AsyncSession, incident_id: int, user_id: int) -> Incident:
    incident = await session.scalar(
        select(Incident).where(Incident.id == incident_id, Incident.monitor_id.in_(owned_ids(user_id)))
    )
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


app = create_app()
