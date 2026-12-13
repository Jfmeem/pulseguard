from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.app.accounts import create_account
from backend.app.models import Monitor
from backend.app.monitoring import MonitoringService
from backend.app.schemas import CheckResult
from backend.tests.test_monitoring import TARGET, TEST_PASSWORD, login, open_client


ADAPTIVE = {
    "name": "Adaptive probe", "url": TARGET, "interval_seconds": 30,
    "monitoring_mode": "adaptive", "min_interval_seconds": 5, "max_interval_seconds": 100,
}
HEALTHY = CheckResult(url=TARGET, status_code=200, is_healthy=True)
FAILED = CheckResult(url=TARGET, status_code=503)


class AdaptiveMonitoringTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = self.enterContext(TemporaryDirectory())
        path = (Path(directory) / "adaptive.db").as_posix()
        self.url = f"sqlite+aiosqlite:///{path}"
        self.now = 1_800_000_000.0
        self.enterContext(patch("backend.app.main.time", side_effect=lambda: self.now))
        self.enterContext(patch("backend.app.monitoring.time", side_effect=lambda: self.now))
        self.enterContext(patch.object(MonitoringService, "schedule", new_callable=AsyncMock))
        self.probe = self.enterContext(patch("backend.app.monitoring.check_endpoint", new_callable=AsyncMock))
        self.probe.return_value = HEALTHY

    async def create(self, client, service, settings):
        async with service.sessions() as session:
            await create_account(session, "owner", TEST_PASSWORD)
        client.headers.update(await login(client, "owner"))
        response = await client.post("/monitors", json=settings)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def monitor(self, client, monitor_id):
        response = await client.get(f"/monitors/{monitor_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def scheduled_check(self, client, service, monitor_id):
        monitor = await self.monitor(client, monitor_id)
        self.now = datetime.fromisoformat(monitor["next_check_at"]).timestamp()
        await service.check_due()
        return await self.monitor(client, monitor_id)

    async def test_stability_restart_bounds_failure_recovery_and_history(self):
        async with open_client(self.url) as (client, app):
            service = app.state.monitoring
            monitor = await self.create(client, service, ADAPTIVE)
            monitor_id = monitor["id"]
            prefix = f"/monitors/{monitor_id}"
            self.assertEqual(monitor["effective_interval_seconds"], 30)
            self.assertEqual(datetime.fromisoformat(monitor["next_check_at"]).timestamp(), self.now + 30)
            for _ in range(4):
                monitor = await self.scheduled_check(client, service, monitor_id)
                self.assertEqual(monitor["effective_interval_seconds"], 30)
            self.now += 10
            # Time advancing during manual probes catches unintended postponement of the next check.
            for _ in range(3):
                result = await client.post(prefix + "/checks")
                self.assertEqual(result.json()["interval_reason"], "manual_success")
                self.now += 1
            saved = await self.monitor(client, monitor_id)
            self.assertEqual(saved["next_check_at"], monitor["next_check_at"])
            self.assertEqual(saved["interval_reason"], "baseline")
            async with service.sessions() as session:
                self.assertEqual((await session.get(Monitor, monitor_id)).adaptive_success_streak, 4)

        async with open_client(self.url) as (client, app):
            service = app.state.monitoring
            client.headers.update(await login(client, "owner"))
            self.assertEqual(await self.monitor(client, monitor_id), saved)
            monitor = await self.scheduled_check(client, service, monitor_id)
            self.assertEqual(monitor["effective_interval_seconds"], 45)
            history = (await client.get(prefix + "/checks?limit=1")).json()[0]
            self.assertEqual((history["effective_interval_seconds"], history["next_interval_seconds"], history["interval_reason"]),
                             (30, 45, "stable_history"))
            for expected in (68, 100, 100):
                for _ in range(5):
                    monitor = await self.scheduled_check(client, service, monitor_id)
                self.assertEqual(monitor["effective_interval_seconds"], expected)

            due_at = datetime.fromisoformat(monitor["next_check_at"]).timestamp()
            self.now = due_at - 2
            self.probe.return_value = FAILED
            first_failure = await client.post(prefix + "/checks")
            self.assertEqual(first_failure.json()["next_interval_seconds"], 5)
            monitor = await self.monitor(client, monitor_id)
            self.assertEqual(datetime.fromisoformat(monitor["next_check_at"]).timestamp(), due_at)
            self.assertEqual((await client.get("/incidents")).json(), [])
            monitor = await self.scheduled_check(client, service, monitor_id)
            self.assertEqual(monitor["interval_reason"], "failure")
            self.assertEqual(datetime.fromisoformat(monitor["next_check_at"]).timestamp(), self.now + 5)
            self.assertEqual(len((await client.get("/incidents?status=open")).json()), 1)

            self.probe.return_value = HEALTHY
            self.now += 1
            recovery = await client.post(prefix + "/checks")
            self.assertEqual(recovery.json()["interval_reason"], "recovery")
            monitor = await self.monitor(client, monitor_id)
            self.assertEqual(monitor["effective_interval_seconds"], 30)
            self.assertEqual(datetime.fromisoformat(monitor["next_check_at"]).timestamp(), self.now + 30)
            self.assertEqual(len((await client.get("/incidents?status=resolved")).json()), 1)
            for _ in range(5):
                monitor = await self.scheduled_check(client, service, monitor_id)
            self.assertEqual(monitor["effective_interval_seconds"], 45)

            self.now = datetime.fromisoformat(monitor["next_check_at"]).timestamp() + 46
            await service.check_due()
            monitor = await self.monitor(client, monitor_id)
            self.assertEqual((monitor["effective_interval_seconds"], monitor["interval_reason"]), (30, "schedule_gap"))
            async with service.sessions() as session:
                self.assertEqual((await session.get(Monitor, monitor_id)).adaptive_success_streak, 1)

    async def test_settings_and_inactive_monitors_preserve_compatibility(self):
        async with open_client(self.url) as (client, app):
            self.assertEqual((await client.post("/monitors", json=ADAPTIVE)).status_code, 401)
            service = app.state.monitoring
            monitor = await self.create(client, service, ADAPTIVE)
            prefix = f"/monitors/{monitor['id']}"
            for settings in (
                {**ADAPTIVE, "min_interval_seconds": 31},
                {**ADAPTIVE, "max_interval_seconds": 29},
                {**ADAPTIVE, "min_interval_seconds": None},
            ):
                self.assertEqual((await client.post("/monitors", json=settings)).status_code, 422)
            legacy_edit = {"name": "Renamed", "url": TARGET, "interval_seconds": 30}
            renamed = (await client.put(prefix, json=legacy_edit)).json()
            self.assertEqual((renamed["monitoring_mode"], renamed["max_interval_seconds"], renamed["next_check_at"]),
                             ("adaptive", 100, monitor["next_check_at"]))
            self.assertEqual((await client.put(prefix, json={**legacy_edit, "interval_seconds": 101})).status_code, 422)
            for state in ("paused", "archived"):
                self.assertEqual((await client.patch(prefix + "/state", json={"state": state})).json()["state"], state)
                self.now += 3600
                await service.check_due()
                self.assertEqual((await client.post(prefix + "/checks")).status_code, 409)
            self.assertEqual((await client.patch(prefix + "/state", json={"state": "active"})).status_code, 409)
            self.probe.assert_not_awaited()

            fixed = (await client.post("/monitors", json=legacy_edit)).json()
            self.assertEqual((fixed["monitoring_mode"], fixed["effective_interval_seconds"]), ("fixed", 30))
            self.probe.return_value = FAILED
            self.now += 5
            check = await client.post(f"/monitors/{fixed['id']}/checks")
            self.assertEqual((check.json()["next_interval_seconds"], check.json()["interval_reason"]), (30, "fixed_interval"))
            fixed = await self.monitor(client, fixed["id"])
            self.assertEqual(datetime.fromisoformat(fixed["next_check_at"]).timestamp(), self.now + 30)

    async def test_stretched_interval_survives_restart_and_resume_rebases_it(self):
        async with open_client(self.url) as (client, app):
            service = app.state.monitoring
            monitor = await self.create(client, service, ADAPTIVE)
            monitor_id = monitor["id"]
            for _ in range(5):
                monitor = await self.scheduled_check(client, service, monitor_id)
            self.assertEqual((monitor["effective_interval_seconds"], monitor["interval_reason"]), (45, "stable_history"))

        async with open_client(self.url) as (client, app):
            client.headers.update(await login(client, "owner"))
            self.assertEqual(await self.monitor(client, monitor_id), monitor)
            prefix = f"/monitors/{monitor_id}"
            await client.patch(prefix + "/state", json={"state": "paused"})
            resumed = (await client.patch(prefix + "/state", json={"state": "active"})).json()
            self.assertEqual((resumed["effective_interval_seconds"], resumed["interval_reason"]), (30, "resumed"))
            self.assertEqual(datetime.fromisoformat(resumed["next_check_at"]).timestamp(), self.now)
            await app.state.monitoring.check_due()
            fixed = await client.put(prefix, json={"name": "Fixed now", "url": TARGET, "interval_seconds": 12, "monitoring_mode": "fixed"})
            self.assertEqual(fixed.status_code, 200, fixed.text)
            self.assertIsNone(fixed.json()["min_interval_seconds"])
            self.assertEqual(fixed.json()["effective_interval_seconds"], 12)

    async def test_incident_write_failure_rolls_back_check_and_adaptive_state(self):
        async with open_client(self.url) as (client, app):
            service = app.state.monitoring
            monitor = await self.create(client, service, ADAPTIVE)
            monitor_id = monitor["id"]
            self.probe.return_value = FAILED
            await self.scheduled_check(client, service, monitor_id)
            saved = await self.monitor(client, monitor_id)
            self.now += 5
            async with service.sessions.begin() as session:
                await session.execute(text(
                    "CREATE TRIGGER reject_incident BEFORE INSERT ON incidents "
                    "BEGIN SELECT RAISE(ABORT, 'test incident write failure'); END"
                ))
            with self.assertRaises(IntegrityError):
                await service.run(monitor_id, due_only=True)
            self.assertEqual(await self.monitor(client, monitor_id), saved)
            self.assertEqual(len((await client.get(f"/monitors/{monitor_id}/checks")).json()), 1)
            self.assertEqual((await client.get("/incidents")).json(), [])
