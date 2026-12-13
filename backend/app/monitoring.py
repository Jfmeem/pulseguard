import asyncio
import logging
from time import perf_counter, time
from weakref import WeakValueDictionary

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .models import Incident, Monitor, MonitorCheck
from .monitoring_policy import schedule_after_check
from .schemas import ALLOWED_TARGETS, CheckResult

logger = logging.getLogger(__name__)
FAILURES_TO_OPEN = 2
SCHEDULE_BATCH_SIZE = 10
CHECK_TIMEOUT_SECONDS = 3.0


class MonitorInactive(Exception):
    pass


async def check_endpoint(url: str, expected_status: int = 200) -> CheckResult:
    if url not in ALLOWED_TARGETS:
        return CheckResult(url=url, error="target_not_allowed")

    try:
        async with httpx.AsyncClient(
            timeout=CHECK_TIMEOUT_SECONDS, follow_redirects=False, trust_env=False
        ) as client:
            started = perf_counter()
            async with (
                asyncio.timeout(CHECK_TIMEOUT_SECONDS),
                client.stream("GET", url) as response,
            ):
                response_time_ms = round((perf_counter() - started) * 1000, 2)
                return CheckResult(
                    url=url,
                    status_code=response.status_code,
                    response_time_ms=response_time_ms,
                    is_healthy=response.status_code == expected_status,
                )
    except (TimeoutError, httpx.TimeoutException):
        return CheckResult(url=url, error="timeout")
    except (httpx.RequestError, httpx.InvalidURL):
        return CheckResult(url=url, error="request_failed")


class MonitoringService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self.monitor_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
        self.write_lock = asyncio.Lock()

    def lock_for(self, monitor_id: int) -> asyncio.Lock:
        return self.monitor_locks.setdefault(monitor_id, asyncio.Lock())

    async def run(self, monitor_id: int, *, due_only: bool = False) -> MonitorCheck | None:
        # Checks and configuration changes for the same monitor share this lock.
        async with self.lock_for(monitor_id):
            async with self.sessions() as session:
                monitor = await session.get(Monitor, monitor_id)
                if monitor is None:
                    return None
                if monitor.state != "active":
                    if due_only:
                        return None
                    raise MonitorInactive(f"Cannot run a check while this monitor is {monitor.state}")
                started_at = time()
                if due_only and monitor.next_check_at > started_at:
                    return None

            result = await check_endpoint(monitor.url, monitor.expected_status)
            return await self.record_check(monitor, result, time(), scheduled=due_only, started_at=started_at)

    async def record_check(
        self, monitor: Monitor, result: CheckResult, checked_at: float, *, scheduled: bool, started_at: float,
    ) -> MonitorCheck:
        check = MonitorCheck(
            monitor_id=monitor.id,
            checked_at=checked_at,
            status_code=result.status_code,
            response_time_ms=result.response_time_ms,
            is_healthy=result.is_healthy,
            error=result.error,
            effective_interval_seconds=monitor.effective_interval_seconds,
        )
        async with self.write_lock, self.sessions.begin() as session:
            session.add_all([monitor, check])
            incident = await session.scalar(
                select(Incident).where(
                    Incident.monitor_id == monitor.id, Incident.resolved_at.is_(None)
                )
            )
            check.interval_reason = schedule_after_check(
                monitor, healthy=result.is_healthy, scheduled=scheduled, started_at=started_at, checked_at=checked_at,
            )
            check.next_interval_seconds = monitor.effective_interval_seconds
            monitor.last_checked_at = checked_at
            monitor.last_is_healthy = result.is_healthy

            if result.is_healthy:
                monitor.failure_streak = 0
                monitor.first_failed_at = None
                if incident is not None:
                    incident.resolved_at = checked_at
            else:
                if monitor.failure_streak == 0:
                    monitor.first_failed_at = checked_at
                monitor.failure_streak += 1
                if monitor.failure_streak >= FAILURES_TO_OPEN and incident is None:
                    session.add(
                        Incident(
                            monitor_id=monitor.id,
                            started_at=monitor.first_failed_at,
                            opened_at=checked_at,
                        )
                    )
        return check

    async def check_due(self) -> None:
        async with self.sessions() as session:
            monitor_ids = list(
                await session.scalars(
                    select(Monitor.id)
                    .where(Monitor.state == "active", Monitor.next_check_at <= time())
                    .order_by(Monitor.next_check_at, Monitor.id)
                    .limit(SCHEDULE_BATCH_SIZE)
                )
            )

        results = await asyncio.gather(
            *(self.run(monitor_id, due_only=True) for monitor_id in monitor_ids),
            return_exceptions=True,
        )
        for monitor_id, result in zip(monitor_ids, results):
            if isinstance(result, Exception):
                logger.error("Scheduled check failed for monitor %s", monitor_id, exc_info=result)

    async def schedule(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.check_due()
            except Exception:
                logger.exception("Could not read the due monitors")

            try:
                await asyncio.wait_for(stop.wait(), timeout=1.0)
            except TimeoutError:
                pass
