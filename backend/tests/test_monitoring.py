import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, text

from backend.app.accounts import claim_existing, create_account, run_command
from backend.app.auth import LOGIN_ATTEMPTS, LOGIN_WINDOW_SECONDS, TOKEN_AUDIENCE, TOKEN_ISSUER
from backend.app.database import PROJECT_ROOT, make_engine, migration_connection
from backend.app.incident_analysis import request_ai_interpretation
from backend.app.main import create_app
from backend.app.models import Incident, Monitor, MonitorCheck, SecurityAlert, SentryEvent
from backend.app.monitoring import MonitoringService
from backend.app.schemas import CheckResult
from backend.app.sentry_events import fetch_project_events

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
    async def test_reset_password_preserves_monitor_ownership(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "accounts.db").as_posix()
        url = f"sqlite+aiosqlite:///{path}"
        async with open_client(url) as (client, app):
            async with app.state.monitoring.sessions() as session:
                await create_account(session, "owner", TEST_PASSWORD)
                await create_account(session, "other", TEST_PASSWORD)
            original_headers = await login(client, "owner")
            other_headers = await login(client, "other")
            created = await client.post(
                "/monitors", headers=original_headers, json={"name": "Existing monitor", "url": TARGET}
            )
            self.assertEqual(created.status_code, 201, created.text)

            new_password = "replacement-test-passphrase"
            with patch.dict("os.environ", {"PULSEGUARD_DATABASE_URL": url}):
                await run_command("reset-password", "owner", new_password)

            revoked = await client.get("/auth/me", headers=original_headers)
            self.assertEqual(revoked.status_code, 401)
            self.assertEqual((await client.get("/auth/me", headers=other_headers)).status_code, 200)
            rejected = await client.post("/auth/token", data={"username": "owner", "password": TEST_PASSWORD})
            self.assertEqual(rejected.status_code, 401)
            accepted = await client.post("/auth/token", data={"username": "owner", "password": new_password})
            self.assertEqual(accepted.status_code, 200, accepted.text)
            headers = {"Authorization": "Bearer " + accepted.json()["access_token"]}
            monitors = await client.get("/monitors", headers=headers)
            self.assertEqual([item["id"] for item in monitors.json()], [created.json()["id"]])

    async def test_monitor_edit_validates_settings_and_owner(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "monitor-edit.db").as_posix()
        with patch.object(MonitoringService, "schedule", new_callable=AsyncMock):
            async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
                async with app.state.monitoring.sessions() as session:
                    await create_account(session, "owner", TEST_PASSWORD)
                    await create_account(session, "viewer", TEST_PASSWORD)
                owner = await login(client, "owner")
                viewer = await login(client, "viewer")
                settings = {"name": "Original", "url": TARGET, "expected_status": 200, "interval_seconds": 3600}
                created = await client.post("/monitors", headers=owner, json=settings)
                self.assertEqual(created.status_code, 201, created.text)
                prefix = f"/monitors/{created.json()['id']}"
                changes = {**settings, "name": " Updated ", "interval_seconds": 60}
                self.assertEqual((await client.put(prefix, headers=viewer, json=changes)).status_code, 404)
                for state in ("paused", "active", "archived"):
                    denied = await client.patch(prefix + "/state", headers=viewer, json={"state": state})
                    self.assertEqual(denied.status_code, 404)
                invalid_state = await client.patch(prefix + "/state", headers=owner, json={"state": "deleted"})
                self.assertEqual(invalid_state.status_code, 422)
                for invalid in ({"url": "http://example.invalid/health"}, {"interval_seconds": 1}, {"expected_status": 700}, {"state": "archived"}):
                    rejected = await client.put(prefix, headers=owner, json={**changes, **invalid})
                    self.assertEqual(rejected.status_code, 422)
                self.assertEqual((await client.get(prefix, headers=owner)).json(), created.json())

                with patch("backend.app.monitoring.check_endpoint", new_callable=AsyncMock) as probe:
                    probe.return_value = CheckResult(url=TARGET, is_healthy=True, status_code=200)
                    self.assertEqual((await client.post(prefix + "/checks", headers=owner)).status_code, 201)
                old_history = (await client.get(prefix + "/checks", headers=owner)).json()

                changed_target = "http://127.0.0.1:8001/unavailable"
                updated = await client.put(prefix, headers=owner, json={**changes, "url": changed_target, "expected_status": 503})
                self.assertEqual(updated.status_code, 200, updated.text)
                record = updated.json()
                self.assertEqual(record["name"], "Updated")
                self.assertEqual(record["interval_seconds"], 60)
                self.assertEqual(record["url"], changed_target)
                self.assertEqual(record["expected_status"], 503)
                self.assertIsNone(record["last_is_healthy"])
                self.assertEqual((await client.get(prefix + "/checks", headers=owner)).json(), old_history)
                self.assertEqual((await client.get("/monitors", headers=viewer)).json(), [])

    async def test_paused_and_archived_monitors_stop_checks_and_keep_history(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "monitor-state.db").as_posix()
        with (
            patch.object(MonitoringService, "schedule", new_callable=AsyncMock),
            patch("backend.app.monitoring.check_endpoint", new_callable=AsyncMock) as probe,
        ):
            async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
                service = app.state.monitoring
                async with service.sessions() as session:
                    await create_account(session, "owner", TEST_PASSWORD)
                client.headers.update(await login(client, "owner"))
                settings = {"name": "Lifecycle", "url": TARGET, "interval_seconds": 3600}
                created = (await client.post("/monitors", json=settings)).json()
                monitor_id = created["id"]
                prefix = f"/monitors/{monitor_id}"

                probe.return_value = CheckResult(url=TARGET, status_code=503)
                for _ in range(2):
                    self.assertEqual((await client.post(prefix + "/checks")).status_code, 201)
                incident = (await client.get("/incidents")).json()[0]
                blocked_edit = await client.put(prefix, json={**settings, "expected_status": 503})
                self.assertEqual(blocked_edit.status_code, 409)

                paused = await client.patch(prefix + "/state", json={"state": "paused"})
                self.assertEqual(paused.json()["state"], "paused")
                self.assertEqual((await client.put(prefix, json={**settings, "name": "Paused name"})).status_code, 200)
                self.assertEqual((await client.post(prefix + "/checks")).status_code, 409)
                async with service.sessions.begin() as session:
                    (await session.get(Monitor, monitor_id)).next_check_at = time() - 1
                await service.check_due()
                probe.assert_awaited_with(TARGET, 200)
                self.assertEqual(probe.await_count, 2)
                self.assertIsNone(await service.run(monitor_id, due_only=True))

                resumed = await client.patch(prefix + "/state", json={"state": "active"})
                self.assertEqual(resumed.json()["state"], "active")
                probe.return_value = CheckResult(url=TARGET, is_healthy=True, status_code=200)
                await service.check_due()
                recovered = (await client.get(f"/incidents/{incident['id']}")).json()
                self.assertEqual(recovered["incident"]["status"], "resolved")
                self.assertEqual([check["status_code"] for check in recovered["checks"]], [503, 503, 200])

                probe.return_value = CheckResult(url=TARGET, status_code=503)
                for _ in range(2):
                    self.assertEqual((await client.post(prefix + "/checks")).status_code, 201)
                incidents = (await client.get("/incidents")).json()
                self.assertEqual([item["status"] for item in incidents], ["open", "resolved"])
                checks = (await client.get(prefix + "/checks")).json()
                archived = await client.patch(prefix + "/state", json={"state": "archived"})
                self.assertEqual(archived.json()["state"], "archived")
                self.assertEqual((await client.patch(prefix + "/state", json={"state": "archived"})).status_code, 200)
                for state in ("paused", "active"):
                    self.assertEqual((await client.patch(prefix + "/state", json={"state": state})).status_code, 409)
                self.assertEqual((await client.put(prefix, json=settings)).status_code, 409)
                self.assertEqual((await client.post(prefix + "/checks")).status_code, 409)
                self.assertEqual((await client.post(prefix + "/sentry/sync")).status_code, 409)
                key = "test-ingest-key-" + "x" * 32
                with patch.dict("os.environ", {
                    "PULSEGUARD_SECURITY_USERNAME": "owner", "PULSEGUARD_SECURITY_MONITOR_ID": str(monitor_id),
                    "PULSEGUARD_SECURITY_INGEST_KEY": key,
                }):
                    blocked = await client.post(prefix + "/security/events", headers={"X-PulseGuard-Ingest-Key": key}, json={
                        "event_id": str(uuid4()), "source_fingerprint": "a" * 64,
                    })
                    self.assertEqual(blocked.status_code, 409)

                async with service.sessions.begin() as session:
                    (await session.get(Monitor, monitor_id)).next_check_at = time() - 1
                await service.check_due()
                self.assertEqual(probe.await_count, 5)
                self.assertIsNone(await service.run(monitor_id, due_only=True))
                self.assertEqual((await client.get(prefix + "/checks")).json(), checks)
                self.assertEqual((await client.get("/incidents")).json(), incidents)
                self.assertEqual((await client.get("/monitors")).json()[0]["state"], "archived")
                summary = (await client.get("/dashboard/summary")).json()
                self.assertEqual(summary["total_monitors"], 0)
                self.assertEqual(summary["open_incidents"], 0)

    async def test_pause_waits_for_an_in_flight_check(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "monitor-race.db").as_posix()
        started, finish = asyncio.Event(), asyncio.Event()

        async def check(*_):
            started.set()
            await finish.wait()
            return CheckResult(url=TARGET, status_code=200, is_healthy=True)

        with patch("backend.app.monitoring.check_endpoint", side_effect=check) as probe:
            async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
                async with app.state.monitoring.sessions() as session:
                    await create_account(session, "owner", TEST_PASSWORD)
                client.headers.update(await login(client, "owner"))
                created = await client.post("/monitors", json={"name": "Overlap", "url": TARGET, "interval_seconds": 3600})
                prefix = f"/monitors/{created.json()['id']}"
                in_flight = asyncio.create_task(client.post(prefix + "/checks"))
                pause = None
                try:
                    await asyncio.wait_for(started.wait(), timeout=5)
                    pause = asyncio.create_task(client.patch(prefix + "/state", json={"state": "paused"}))
                    with self.assertRaises(TimeoutError):
                        await asyncio.wait_for(asyncio.shield(pause), timeout=0.1)
                finally:
                    finish.set()
                    await asyncio.gather(*(task for task in (in_flight, pause) if task is not None))
                self.assertEqual(in_flight.result().status_code, 201)
                self.assertEqual(pause.result().json()["state"], "paused")
                self.assertEqual((await client.post(prefix + "/checks")).status_code, 409)
                probe.assert_awaited_once()

    async def test_due_monitors_probe_concurrently_without_duplicate_checks(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "concurrent.db").as_posix()
        both_started, finish = asyncio.Event(), asyncio.Event()
        probes = []

        async def check(url, expected_status):
            probes.append(expected_status)
            if len(probes) == 2:
                both_started.set()
            await finish.wait()
            return CheckResult(url=url, status_code=expected_status, is_healthy=True)

        with (
            patch.object(MonitoringService, "schedule", new_callable=AsyncMock),
            patch("backend.app.monitoring.check_endpoint", side_effect=check),
        ):
            async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
                service = app.state.monitoring
                async with service.sessions() as session:
                    await create_account(session, "owner", TEST_PASSWORD)
                client.headers.update(await login(client, "owner"))
                for status in (200, 204):
                    response = await client.post("/monitors", json={
                        "name": f"Probe {status}", "url": TARGET, "expected_status": status,
                    })
                    self.assertEqual(response.status_code, 201)
                async with service.sessions.begin() as session:
                    await session.execute(text("UPDATE monitors SET next_check_at = 0"))

                scheduled = [asyncio.create_task(service.check_due()) for _ in range(2)]
                try:
                    await asyncio.wait_for(both_started.wait(), timeout=5)
                finally:
                    finish.set()
                    await asyncio.gather(*scheduled)
                self.assertCountEqual(probes, [200, 204])
                for monitor in (await client.get("/monitors")).json():
                    checks = (await client.get(f"/monitors/{monitor['id']}/checks")).json()
                    self.assertEqual(len(checks), 1)
                    self.assertEqual(checks[0]["status_code"], monitor["expected_status"])

    async def test_login_rate_limit_is_scoped_to_client_and_expires(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "login-limit.db").as_posix()
        async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
            async with app.state.monitoring.sessions() as session:
                await create_account(session, "owner", TEST_PASSWORD)
            valid = {"username": "owner", "password": TEST_PASSWORD}
            with patch("backend.app.auth.monotonic", return_value=100) as clock:
                for _ in range(LOGIN_ATTEMPTS):
                    denied = await client.post("/auth/token", data={"username": "!", "password": "wrong"})
                    self.assertEqual(denied.status_code, 401)
                limited = await client.post("/auth/token", data=valid)
                self.assertEqual(limited.status_code, 429)
                self.assertEqual(limited.headers["Retry-After"], str(LOGIN_WINDOW_SECONDS))
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app, client=("192.0.2.10", 1234)), base_url="http://pulseguard.local",
                ) as other_client:
                    self.assertEqual((await other_client.post("/auth/token", data=valid)).status_code, 200)

                clock.return_value += LOGIN_WINDOW_SECONDS
                self.assertEqual((await client.post("/auth/token", data=valid)).status_code, 200)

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
                    "sub": str(owner.id), "ver": 0, "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE,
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
                    await connection.execute(text(
                        "INSERT INTO monitors (id, name, url, expected_status, interval_seconds, "
                        "next_check_at, last_checked_at, last_is_healthy, failure_streak) "
                        "VALUES (1, 'Legacy API', :url, 200, 3600, :next_at, :now, false, 0)"
                    ), {"url": TARGET, "next_at": now + 3600, "now": now})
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
                migrated = (await client.get("/monitors/1")).json()
                self.assertEqual(migrated["name"], "Legacy API")
                self.assertEqual(migrated["state"], "active")
                self.assertEqual(migrated["monitoring_mode"], "fixed")
                self.assertEqual(migrated["effective_interval_seconds"], 3600)
                self.assertAlmostEqual(datetime.fromisoformat(migrated["next_check_at"]).timestamp(), now + 3600, places=5)
                timeline = (await client.get("/incidents/1")).json()
                self.assertEqual(timeline["checks"][0]["status_code"], 503)
                self.assertIsNone(timeline["checks"][0]["effective_interval_seconds"])
                self.assertIsNone(timeline["checks"][0]["next_interval_seconds"])
                self.assertIsNone(timeline["checks"][0]["interval_reason"])

    async def test_sentry_sync_verifies_identity_and_scopes_timeline_by_owner_and_time(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "sentry.db").as_posix()
        async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
            async with app.state.monitoring.sessions() as session:
                await create_account(session, "owner", TEST_PASSWORD)
                await create_account(session, "viewer", TEST_PASSWORD)
            owner = await login(client, "owner")
            viewer = await login(client, "viewer")
            settings = {"name": "Demo API", "url": TARGET, "interval_seconds": 3600}
            owned_monitor = await client.post("/monitors", headers=owner, json=settings)
            viewer_monitor = await client.post("/monitors", headers=viewer, json=settings)
            monitor_id = owned_monitor.json()["id"]

            started = int(time()) - 300
            async with app.state.monitoring.sessions.begin() as session:
                incident = Incident(
                    monitor_id=monitor_id, started_at=started,
                    opened_at=started + 10, resolved_at=started + 60,
                )
                session.add(incident)
                for delta, code in ((0, 503), (10, 503), (60, 200)):
                    session.add(MonitorCheck(
                        monitor_id=monitor_id, checked_at=started + delta,
                        status_code=code, is_healthy=code == 200,
                    ))
                session.add_all([
                    SentryEvent(
                        monitor_id=monitor_id, event_id=event_id * 32, occurred_at=started + delta,
                        project="python-fastapi", title="Legacy error",
                    )
                    for event_id, delta in (("b", 5), ("d", 6))
                ])
            timeline_url = f"/incidents/{incident.id}/timeline"
            import_url = f"/monitors/{monitor_id}/sentry/sync"
            events_url = f"/monitors/{monitor_id}/sentry/events"
            denied = await client.get(timeline_url, headers=viewer)
            self.assertEqual(denied.status_code, 404)
            initial_evidence = (await client.get(timeline_url, headers=owner)).json()
            self.assertEqual([entry["source"] for entry in initial_evidence], ["health_check"] * 3)

            def sentry_event(event_id, delta, *, service="pulseguard-demo", environment="development"):
                return {
                    "eventID": event_id, "title": "PulseGuard demo exception", "groupID": "101",
                    "metadata": {"type": "RuntimeError"},
                    "dateCreated": datetime.fromtimestamp(started + delta, UTC).isoformat(),
                    "tags": [{"key": "service", "value": service}, {"key": "environment", "value": environment}],
                    "request": {"data": "unused-raw-request"},
                }

            rate_limited = True

            def fake_sentry(request):
                self.assertEqual(request.url.host, "us.sentry.io")
                self.assertEqual(request.url.path, "/api/0/projects/demo-org/python-fastapi/events/")
                self.assertEqual(request.url.params["statsPeriod"], "24h")
                self.assertEqual(request.headers["Authorization"], "Bearer test-read-token")
                if request.url.params.get("cursor") == "page-two":
                    if rate_limited:
                        return httpx.Response(429)
                    return httpx.Response(200, json=[sentry_event("B" * 32, 5), sentry_event("c" * 32, 61)])
                return httpx.Response(
                    200,
                    json=[
                        sentry_event("a" * 32, -1), sentry_event("b" * 32, 5), {"invalid": True},
                        sentry_event("e" * 32, 5, service="other-service"),
                        sentry_event("f" * 32, 5, environment="production"),
                        {**sentry_event("1" * 32, 5), "tags": []},
                    ],
                    headers={"Link": '<https://untrusted.invalid/elsewhere?cursor=page-two>; rel="next"; results="true"'},
                )

            async def mocked_fetch(source):
                return await fetch_project_events(source, transport=httpx.MockTransport(fake_sentry))

            with patch.dict("os.environ", {
                "PULSEGUARD_SENTRY_ORG": "demo-org", "PULSEGUARD_SENTRY_PROJECT": "python-fastapi",
                "PULSEGUARD_SENTRY_USERNAME": "owner", "PULSEGUARD_SENTRY_MONITOR_ID": str(monitor_id),
                "PULSEGUARD_SENTRY_AUTH_TOKEN": "test-read-token", "PULSEGUARD_SENTRY_REGION": "us",
            }), patch("backend.app.main.fetch_project_events", side_effect=mocked_fetch) as fetch:
                self.assertEqual((await client.post(import_url, headers=viewer)).status_code, 404)
                wrong_monitor = f"/monitors/{viewer_monitor.json()['id']}/sentry/sync"
                self.assertEqual((await client.post(wrong_monitor, headers=viewer)).status_code, 409)
                fetch.assert_not_called()

                self.assertEqual((await client.post(import_url, headers=owner)).status_code, 503)
                before = (await client.get(events_url, headers=owner)).json()
                self.assertEqual(len(before), 2)
                self.assertTrue(all(event["service"] is None for event in before))

                rate_limited = False
                responses = await asyncio.gather(*(client.post(import_url, headers=owner) for _ in range(2)))
                self.assertTrue(all(response.status_code == 200 for response in responses), responses)
                counts = [response.json() for response in responses]
                self.assertEqual(sorted(result["imported"] for result in counts), [0, 2])
                self.assertEqual(sorted(result["verified_existing"] for result in counts), [0, 1])
                self.assertEqual(sorted(result["already_saved"] for result in counts), [0, 3])
                self.assertTrue(all(result["skipped_invalid"] == 1 and not result["has_more"] for result in counts))
                self.assertTrue(all(result["skipped_unmatched"] == 3 for result in counts))

            self.assertEqual((await client.get(events_url, headers=viewer)).status_code, 404)
            events = await client.get(events_url, headers=owner)
            self.assertEqual([event["event_id"] for event in events.json()], ["c" * 32, "d" * 32, "b" * 32, "a" * 32])
            self.assertNotIn("unused-raw-request", events.text)
            evidence = (await client.get(timeline_url, headers=owner)).json()
            self.assertEqual([entry["source"] for entry in evidence], ["health_check", "sentry", "health_check", "health_check"])
            self.assertEqual(evidence[1]["event"]["event_id"], "b" * 32)
            self.assertEqual(evidence[1]["event"]["service"], "pulseguard-demo")
            self.assertEqual(evidence[1]["event"]["environment"], "development")
            self.assertEqual(evidence[-1]["check"]["status_code"], 200)
            page = (await client.get(f"{timeline_url}?limit=2&offset=1", headers=owner)).json()
            self.assertEqual(page, evidence[1:3])
            briefing = await client.post(f"/incidents/{incident.id}/analysis", headers=owner)
            self.assertEqual(briefing.json()["facts"]["sentry_errors"], 1)

    async def test_security_ingest_deduplicates_and_alerts_within_rolling_window(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "security.db").as_posix()
        async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
            async with app.state.monitoring.sessions() as session:
                await create_account(session, "owner", TEST_PASSWORD)
                await create_account(session, "viewer", TEST_PASSWORD)
            owner = await login(client, "owner")
            viewer = await login(client, "viewer")
            settings = {"name": "Demo API", "url": TARGET, "interval_seconds": 3600}
            owned_monitor = await client.post("/monitors", headers=owner, json=settings)
            viewer_monitor = await client.post("/monitors", headers=viewer, json=settings)
            monitor_id = owned_monitor.json()["id"]
            other_id = viewer_monitor.json()["id"]
            events_url = f"/monitors/{monitor_id}/security/events"
            alerts_url = f"/monitors/{monitor_id}/security/alerts"
            base_time = int(time()) - 650
            key = "test-ingest-key-" + "x" * 32
            header = {"X-PulseGuard-Ingest-Key": key}

            def event(fingerprint="a" * 64):
                return {"event_id": str(uuid4()), "event_type": "login_failed", "source_fingerprint": fingerprint}

            async def send(payload):
                response = await client.post(events_url, headers=header, json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()

            async with app.state.monitoring.sessions.begin() as session:
                incident = Incident(
                    monitor_id=monitor_id,
                    started_at=base_time + 300,
                    opened_at=base_time + 301,
                    resolved_at=base_time + 400,
                )
                session.add(incident)
                for delta, code in ((300, 503), (400, 200)):
                    session.add(MonitorCheck(
                        monitor_id=monitor_id,
                        checked_at=base_time + delta,
                        status_code=code,
                        is_healthy=code == 200,
                    ))
            timeline_url = f"/incidents/{incident.id}/timeline"

            with patch.dict("os.environ", {
                "PULSEGUARD_SECURITY_USERNAME": "owner",
                "PULSEGUARD_SECURITY_MONITOR_ID": str(monitor_id),
                "PULSEGUARD_SECURITY_INGEST_KEY": key,
            }), patch("backend.app.security_events.time", return_value=base_time) as clock:
                one_event = event()
                self.assertEqual((await client.post(events_url, json=one_event)).status_code, 401)
                wrong_key = {"X-PulseGuard-Ingest-Key": "wrong"}
                denied = await client.post(events_url, headers=wrong_key, json=one_event)
                self.assertEqual(denied.status_code, 401)
                wrong_monitor = f"/monitors/{other_id}/security/events"
                denied = await client.post(wrong_monitor, headers=header, json=one_event)
                self.assertEqual(denied.status_code, 404)
                self.assertEqual(await send(one_event), {"recorded": True, "alert_id": None})
                self.assertEqual(await send(one_event), {"recorded": False, "alert_id": None})

                clock.return_value = base_time + 301
                self.assertIsNone((await send(event("b" * 64)))["alert_id"])
                for _ in range(4):
                    self.assertIsNone((await send(event()))["alert_id"])
                receipts = await asyncio.gather(send(event()), send(event()))
                alert_ids = [receipt["alert_id"] for receipt in receipts if receipt["alert_id"] is not None]
                self.assertEqual(len(alert_ids), 1)
                first_alert = alert_ids[0]

                clock.return_value = base_time + 602
                for _ in range(4):
                    self.assertIsNone((await send(event()))["alert_id"])
                self.assertIsNotNone((await send(event()))["alert_id"])

            self.assertEqual((await client.get(alerts_url, headers=viewer)).status_code, 404)
            self.assertEqual((await client.get(events_url, headers=header)).status_code, 401)
            alerts = (await client.get(alerts_url, headers=owner)).json()
            self.assertEqual([alert["failure_count"] for alert in alerts], [5, 5])
            events = (await client.get(events_url, headers=owner)).json()
            self.assertEqual(len(events), 13)
            timeline = (await client.get(timeline_url, headers=owner)).json()
            self.assertEqual([record["source"] for record in timeline], ["health_check", "security_alert", "health_check"])
            self.assertEqual(timeline[1]["alert"]["id"], first_alert)

    async def test_analysis_uses_only_incident_evidence_and_keeps_local_fallback(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "analysis.db").as_posix()
        async with open_client(f"sqlite+aiosqlite:///{path}") as (client, app):
            async with app.state.monitoring.sessions() as session:
                await create_account(session, "owner", TEST_PASSWORD)
                await create_account(session, "viewer", TEST_PASSWORD)
            owner = await login(client, "owner")
            viewer = await login(client, "viewer")
            settings = {"name": "Demo API", "url": TARGET, "interval_seconds": 3600}
            monitor = await client.post("/monitors", headers=owner, json=settings)
            monitor_id = monitor.json()["id"]
            other_monitor = await client.post("/monitors", headers=viewer, json=settings)
            other_id = other_monitor.json()["id"]
            start = int(time()) - 500

            async with app.state.monitoring.sessions.begin() as session:
                incident = Incident(
                    monitor_id=monitor_id, started_at=start, opened_at=start + 50, resolved_at=start + 300
                )
                session.add(incident)
                for delta, status, healthy, error in (
                    (-1, 418, False, None), (0, 503, False, None),
                    (50, 503, False, None), (100, None, False, "timeout"),
                    (300, 200, True, None), (301, 200, True, None),
                ):
                    session.add(MonitorCheck(
                        monitor_id=monitor_id, checked_at=start + delta,
                        status_code=status, is_healthy=healthy, error=error,
                    ))
                session.add_all([
                    SentryEvent(
                        monitor_id=monitor_id, event_id="a" * 32, occurred_at=start + 60,
                        project="demo-project", title="application-private-text", exception_type="RuntimeError",
                        service="pulseguard-demo", environment="development",
                    ),
                    SentryEvent(
                        monitor_id=other_id, event_id="b" * 32, occurred_at=start + 70,
                        project="other-project", title="unrelated private error",
                    ),
                    SecurityAlert(
                        monitor_id=monitor_id, alert_type="repeated_login_failures", source_fingerprint="c" * 64,
                        triggered_at=start + 150, failure_count=5,
                    ),
                ])

            route = f"/incidents/{incident.id}/analysis"
            choices = {
                "interpretation": "Repeated HTTP 503 responses and a timeout suggest a service availability issue.",
                "next_steps": ["Compare service logs with the failed HTTP checks."],
            }
            provider_busy = False

            def fake_openai(request):
                self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
                self.assertEqual(request.headers["Authorization"], "Bearer test-model-key")
                payload = json.loads(request.content)
                self.assertEqual(payload["model"], "test-incident-model")
                self.assertIs(payload["store"], False)
                self.assertIs(payload["text"]["format"]["strict"], True)
                self.assertNotIn("application-private-text", payload["input"])
                self.assertNotIn("c" * 64, payload["input"])
                self.assertEqual(json.loads(payload["input"]), {
                    "status": "resolved", "failed_checks": 3, "successful_checks": 1,
                    "failed_status_codes": [{"status_code": 503, "count": 2}],
                    "check_errors": [{"error": "timeout", "count": 1}],
                    "sentry_errors": 1, "security_alerts": 1, "duration_seconds": 300,
                })
                if provider_busy:
                    return httpx.Response(429)
                return httpx.Response(200, json={"status": "completed", "output": [
                    {"type": "reasoning"},
                    {"type": "message", "content": [{"type": "output_text", "text": json.dumps(choices)}]},
                ]})

            async def call_model(facts, key, model):
                return await request_ai_interpretation(facts, key, model, transport=httpx.MockTransport(fake_openai))

            with patch("backend.app.main.request_ai_interpretation", side_effect=call_model) as model_call:
                with patch.dict("os.environ", {"PULSEGUARD_OPENAI_API_KEY": ""}):
                    response = await client.post(route, headers=owner)
                    self.assertEqual(response.status_code, 200, response.text)
                    local = response.json()
                    self.assertEqual(local["ai_status"], "not_requested")
                    self.assertEqual(local["facts"]["failed_checks"], 3)
                    self.assertEqual(local["facts"]["successful_checks"], 1)
                    self.assertEqual(local["facts"]["sentry_errors"], 1)
                    self.assertEqual(local["facts"]["security_alerts"], 1)
                    unavailable = await client.post(route, headers=owner, json={"use_ai": True})
                    self.assertEqual(unavailable.json()["ai_status"], "not_configured")

                with patch.dict("os.environ", {
                    "PULSEGUARD_OPENAI_API_KEY": "test-model-key", "PULSEGUARD_OPENAI_MODEL": "test-incident-model",
                }):
                    denied = await client.post(route, headers=viewer, json={"use_ai": True})
                    self.assertEqual(denied.status_code, 404)
                    model_call.assert_not_called()

                    generated = await client.post(route, headers=owner, json={"use_ai": True})
                    self.assertEqual(generated.status_code, 200, generated.text)
                    self.assertEqual(generated.json()["ai_status"], "generated")
                    self.assertEqual(generated.json()["ai"], choices)
                    self.assertEqual(generated.json()["facts"], local["facts"])

                    provider_busy = True
                    fallback = await client.post(route, headers=owner, json={"use_ai": True})
                    self.assertEqual(fallback.status_code, 200, fallback.text)
                    self.assertEqual(fallback.json()["ai_status"], "unavailable")
                    self.assertEqual(fallback.json()["summary"], local["summary"])
