from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
import jwt
from alembic import command
from alembic.config import Config
from sqlalchemy import insert

from backend.app.accounts import claim_existing, create_account
from backend.app.auth import TOKEN_AUDIENCE, TOKEN_ISSUER
from backend.app.database import PROJECT_ROOT, make_engine, migration_connection
from backend.app.main import create_app
from backend.app.models import Incident, Monitor, MonitorCheck
from backend.app.schemas import CheckResult

TARGET = "http://127.0.0.1:8001/health"
TEST_PASSWORD = "test-only-passphrase"


@asynccontextmanager
async def open_client(database_url: str):
    app = create_app(database_url)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://pulseguard.local"
        ) as client:
            yield client, app


async def login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    response = await client.post("/auth/token", data={"username": username, "password": TEST_PASSWORD})
    response.raise_for_status()
    assert response.headers["Cache-Control"] == "no-store"
    return {"Authorization": "Bearer " + response.json()["access_token"]}


class MonitoringTest(IsolatedAsyncioTestCase):
    async def test_failures_and_recovery_keep_one_incident_across_restart(self):
        with TemporaryDirectory() as directory:
            path = (Path(directory) / "test.db").as_posix()
            database_url = f"sqlite+aiosqlite:///{path}"
            with patch("backend.app.monitoring.check_endpoint", new_callable=AsyncMock) as probe:
                probe.return_value = CheckResult(url=TARGET, status_code=503)
                async with open_client(database_url) as (client, app):
                    async with app.state.monitoring.sessions() as session:
                        await create_account(session, "owner", TEST_PASSWORD)
                    client.headers.update(await login(client, "owner"))
                    response = await client.post(
                        "/monitors",
                        json={"name": "Demo Service", "url": TARGET, "interval_seconds": 3600},
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                    monitor_id = response.json()["id"]
                    checks = f"/monitors/{monitor_id}/checks"
                    self.assertEqual((await client.post(checks)).status_code, 201)
                    self.assertEqual((await client.get("/incidents")).json(), [])

                async with open_client(database_url) as (client, _):
                    client.headers.update(await login(client, "owner"))
                    self.assertEqual((await client.post(checks)).status_code, 201)
                    self.assertEqual((await client.post(checks)).status_code, 201)
                    incidents = (await client.get("/incidents?status=open")).json()
                    self.assertEqual(len(incidents), 1)
                    incident_id = incidents[0]["id"]

                    probe.return_value = CheckResult(url=TARGET, status_code=200, is_healthy=True)
                    self.assertEqual((await client.post(checks)).status_code, 201)
                    self.assertEqual((await client.get("/incidents?status=open")).json(), [])

                    timeline_url = f"/incidents/{incident_id}"
                    timeline = (await client.get(timeline_url)).json()
                    self.assertEqual(timeline["incident"]["status"], "resolved")
                    self.assertEqual(
                        [check["status_code"] for check in timeline["checks"]], [503, 503, 503, 200]
                    )

                    self.assertEqual((await client.post(checks)).status_code, 201)
                    self.assertEqual((await client.get(timeline_url)).json(), timeline)
                    uptime = (await client.get(f"/monitors/{monitor_id}/uptime")).json()
                    self.assertEqual(uptime["total_checks"], 5)
                    self.assertEqual(uptime["successful_checks"], 2)
                    self.assertEqual(uptime["uptime_percent"], 40.0)

    async def test_tokens_and_monitor_ownership_are_enforced(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "auth.db").as_posix()
        async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
            async with app.state.monitoring.sessions() as session:
                owner = await create_account(session, "owner", TEST_PASSWORD)
                await create_account(session, "viewer", TEST_PASSWORD)

            unauthorized = await client.get("/monitors")
            self.assertEqual(unauthorized.status_code, 401)
            self.assertEqual(unauthorized.headers["WWW-Authenticate"], "Bearer")
            check = await client.post("/checks", json={"url": TARGET})
            self.assertEqual(check.status_code, 401)
            bad_login = await client.post(
                "/auth/token", data={"username": "owner", "password": "incorrect password"}
            )
            self.assertEqual(bad_login.status_code, 401)
            owner_headers = await login(client, "OWNER")
            viewer_headers = await login(client, "viewer")
            profile = await client.get("/auth/me", headers=owner_headers)
            self.assertEqual(profile.json(), {"id": owner.id, "username": "owner"})

            now = datetime.now(UTC)
            expired_token = jwt.encode(
                {
                    "sub": str(owner.id), "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE,
                    "iat": now - timedelta(hours=1), "exp": now - timedelta(minutes=1),
                },
                app.state.jwt_secret,
                algorithm="HS256",
            )
            expired = await client.get("/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
            self.assertEqual(expired.status_code, 401)

            settings = {"name": "Private Monitor", "url": TARGET, "interval_seconds": 3600}
            created = await client.post("/monitors", json=settings, headers=owner_headers)
            self.assertEqual(created.status_code, 201, created.text)
            monitor = f"/monitors/{created.json()['id']}"
            self.assertEqual((await client.get("/monitors", headers=viewer_headers)).json(), [])
            for method, suffix in (("GET", ""), ("GET", "/checks"), ("GET", "/uptime"), ("POST", "/checks")):
                forbidden = await client.request(method, monitor + suffix, headers=viewer_headers)
                self.assertEqual(forbidden.status_code, 404)

            with patch("backend.app.monitoring.check_endpoint", new_callable=AsyncMock) as probe:
                probe.return_value = CheckResult(url=TARGET, status_code=503)
                for _ in range(2):
                    check = await client.post(monitor + "/checks", headers=owner_headers)
                    self.assertEqual(check.status_code, 201, check.text)
            incidents = (await client.get("/incidents", headers=owner_headers)).json()
            self.assertEqual(len(incidents), 1)
            self.assertEqual((await client.get("/incidents", headers=viewer_headers)).json(), [])
            incident = await client.get(f"/incidents/{incidents[0]['id']}", headers=viewer_headers)
            self.assertEqual(incident.status_code, 404)
            owner_summary = await client.get("/dashboard/summary", headers=owner_headers)
            self.assertEqual(owner_summary.json(), {
                "total_monitors": 1, "healthy_monitors": 0, "unhealthy_monitors": 1,
                "pending_monitors": 0, "open_incidents": 1,
            })
            viewer_summary = await client.get("/dashboard/summary", headers=viewer_headers)
            self.assertEqual(viewer_summary.json(), dict.fromkeys(owner_summary.json(), 0))

    async def test_upgrade_keeps_legacy_history_available_to_its_assigned_owner(self):
        with TemporaryDirectory() as directory:
            path = (Path(directory) / "legacy.db").as_posix()
            database_url = f"sqlite+aiosqlite:///{path}"
            engine = make_engine(database_url)
            try:
                async with migration_connection(engine) as connection:
                    def migrate_legacy(sync_connection):
                        config = Config(str(PROJECT_ROOT / "alembic.ini"))
                        config.attributes["connection"] = sync_connection
                        command.upgrade(config, "0001_monitoring")

                    await connection.run_sync(migrate_legacy)
                    now = time()
                    await connection.execute(insert(Monitor).values(
                        id=1, name="Legacy API", url=TARGET, expected_status=200, interval_seconds=3600,
                        next_check_at=now + 3600, last_checked_at=now, last_is_healthy=False,
                    ))
                    await connection.execute(insert(MonitorCheck).values(
                        monitor_id=1, checked_at=now, status_code=503, is_healthy=False,
                    ))
                    await connection.execute(insert(Incident).values(monitor_id=1, started_at=now, opened_at=now))
            finally:
                await engine.dispose()

            async with open_client(database_url) as (client, app):
                async with app.state.monitoring.sessions() as session:
                    await create_account(session, "owner", TEST_PASSWORD)
                    await create_account(session, "other", TEST_PASSWORD)
                client.headers.update(await login(client, "owner"))
                self.assertEqual((await client.get("/monitors")).json(), [])
                async with app.state.monitoring.sessions() as session:
                    self.assertEqual(await claim_existing(session, "owner"), 1)
                    self.assertEqual(await claim_existing(session, "other"), 0)
                self.assertEqual((await client.get("/monitors/1")).json()["name"], "Legacy API")
                timeline = (await client.get("/incidents/1")).json()
                self.assertEqual(timeline["checks"][0]["status_code"], 503)
