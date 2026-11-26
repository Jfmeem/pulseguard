from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx

from backend.app.main import create_app
from backend.app.schemas import CheckResult

TARGET = "http://127.0.0.1:8001/health"


@asynccontextmanager
async def open_client(database_url: str):
    app = create_app(database_url)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://pulseguard.local"
        ) as client:
            yield client


class MonitoringTest(IsolatedAsyncioTestCase):
    async def test_failures_and_recovery_keep_one_incident_across_restart(self):
        with TemporaryDirectory() as directory:
            path = (Path(directory) / "test.db").as_posix()
            database_url = f"sqlite+aiosqlite:///{path}"
            with patch("backend.app.monitoring.check_endpoint", new_callable=AsyncMock) as probe:
                probe.return_value = CheckResult(url=TARGET, status_code=503)
                async with open_client(database_url) as client:
                    response = await client.post(
                        "/monitors",
                        json={"name": "Demo Service", "url": TARGET, "interval_seconds": 3600},
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                    monitor_id = response.json()["id"]
                    checks = f"/monitors/{monitor_id}/checks"
                    self.assertEqual((await client.post(checks)).status_code, 201)
                    self.assertEqual((await client.get("/incidents")).json(), [])

                async with open_client(database_url) as client:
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
