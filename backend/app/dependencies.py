from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .monitoring import MonitoringService


async def get_monitoring(request: Request) -> MonitoringService:
    return request.app.state.monitoring


Monitoring = Annotated[MonitoringService, Depends(get_monitoring)]


async def get_session(monitoring: Monitoring) -> AsyncIterator[AsyncSession]:
    async with monitoring.sessions() as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]
