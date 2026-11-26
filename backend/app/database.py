from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from os import getenv
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def database_url() -> str:
    return getenv("PULSEGUARD_DATABASE_URL", "sqlite+aiosqlite:///./pulseguard.db")


def make_engine(url: str) -> AsyncEngine:
    engine = create_async_engine(url, pool_pre_ping=True)

    if engine.dialect.name == "sqlite":
        @event.listens_for(engine.sync_engine, "connect")
        def enable_foreign_keys(connection, _record) -> None:
            cursor = connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

    return engine


async def migrate_database(engine: AsyncEngine) -> None:
    def upgrade(connection: Connection) -> None:
        config = Config(str(PROJECT_ROOT / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    async with migration_connection(engine) as connection:
        await connection.run_sync(upgrade)


@asynccontextmanager
async def migration_connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    async with engine.begin() as connection:
        if connection.dialect.name == "sqlite":
            # The SQLite driver does not begin transactions for DDL by default.
            await connection.exec_driver_sql("BEGIN IMMEDIATE")
        yield connection
