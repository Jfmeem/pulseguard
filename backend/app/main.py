import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import time
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .database import database_url, make_engine, migrate_database
from .models import Incident, Monitor, MonitorCheck
from .monitoring import MonitoringService, check_endpoint
from .schemas import (
    CheckRead,
    CheckRequest,
    CheckResult,
    IncidentDetail,
    IncidentRead,
    IncidentStatus,
    MonitorCreate,
    MonitorRead,
    UptimeRead,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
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


def get_monitoring(request: Request) -> MonitoringService:
    return request.app.state.monitoring


Monitoring = Annotated[MonitoringService, Depends(get_monitoring)]


async def get_session(monitoring: Monitoring) -> AsyncIterator[AsyncSession]:
    async with monitoring.sessions() as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]
EntityID = Annotated[int, Path(ge=1, le=2_147_483_647)]


def create_app(url: str | None = None) -> FastAPI:
    app = FastAPI(title="PulseGuard", lifespan=lifespan)
    app.state.database_url = url

    @app.post("/checks", response_model=CheckResult)
    async def run_check(check: CheckRequest):
        return await check_endpoint(check.url)

    @app.post("/monitors", response_model=MonitorRead, status_code=201)
    async def register_monitor(settings: MonitorCreate, session: Session, monitoring: Monitoring):
        monitor = Monitor(
            **settings.model_dump(), next_check_at=time() + settings.interval_seconds
        )
        async with monitoring.write_lock:
            session.add(monitor)
            await session.commit()
        return monitor

    @app.get("/monitors", response_model=list[MonitorRead])
    async def list_monitors(session: Session, limit: Limit = 50, offset: Offset = 0):
        query = select(Monitor).order_by(Monitor.id).limit(limit).offset(offset)
        return list(await session.scalars(query))

    @app.get("/monitors/{monitor_id}", response_model=MonitorRead)
    async def get_monitor(monitor_id: EntityID, session: Session):
        return await require_monitor(session, monitor_id)

    @app.post("/monitors/{monitor_id}/checks", response_model=CheckRead, status_code=201)
    async def run_monitor_check(monitor_id: EntityID, monitoring: Monitoring):
        check = await monitoring.run(monitor_id)
        if check is None:
            raise HTTPException(status_code=404, detail="Monitor not found")
        return check

    @app.get("/monitors/{monitor_id}/checks", response_model=list[CheckRead])
    async def list_checks(
        monitor_id: EntityID, session: Session, limit: Limit = 50, offset: Offset = 0
    ):
        await require_monitor(session, monitor_id)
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
        monitor_id: EntityID, session: Session, hours: Annotated[int, Query(ge=1, le=720)] = 24
    ):
        await require_monitor(session, monitor_id)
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

    @app.get("/incidents", response_model=list[IncidentRead])
    async def list_incidents(
        session: Session,
        monitor_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
        status: IncidentStatus | None = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ):
        query = select(Incident).order_by(Incident.opened_at.desc(), Incident.id.desc())
        if monitor_id is not None:
            query = query.where(Incident.monitor_id == monitor_id)
        if status == "open":
            query = query.where(Incident.resolved_at.is_(None))
        elif status == "resolved":
            query = query.where(Incident.resolved_at.is_not(None))
        return list(await session.scalars(query.limit(limit).offset(offset)))

    @app.get("/incidents/{incident_id}", response_model=IncidentDetail)
    async def get_incident(
        incident_id: EntityID, session: Session, limit: Limit = 100, offset: Offset = 0
    ):
        incident = await session.get(Incident, incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail="Incident not found")
        query = select(MonitorCheck).where(
            MonitorCheck.monitor_id == incident.monitor_id,
            MonitorCheck.checked_at >= incident.started_at,
        )
        if incident.resolved_at is not None:
            query = query.where(MonitorCheck.checked_at <= incident.resolved_at)
        query = query.order_by(MonitorCheck.checked_at, MonitorCheck.id).limit(limit).offset(offset)
        return {"incident": incident, "checks": list(await session.scalars(query))}

    return app


async def require_monitor(session: AsyncSession, monitor_id: int) -> Monitor:
    monitor = await session.get(Monitor, monitor_id)
    if monitor is None:
        raise HTTPException(status_code=404, detail="Monitor not found")
    return monitor


app = create_app()
