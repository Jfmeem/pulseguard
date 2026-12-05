import json
from hmac import digest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import UUID

import httpx
import sentry_sdk
from sentry_sdk.transport import Transport

DEMO_CONTROL_KEY = "test-only-demo-control-key-" + "x" * 16
DEMO_CONTROL_HEADERS = {"X-PulseGuard-Demo-Key": DEMO_CONTROL_KEY}


def load_demo_app():
    source = Path(__file__).resolve().parents[2] / "demo-app" / "main.py"
    spec = spec_from_file_location("pulseguard_demo", source)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


class CaptureTransport(Transport):
    def __init__(self):
        super().__init__()
        self.events = []

    def capture_envelope(self, envelope):
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)


class DemoSentryTest(IsolatedAsyncioTestCase):
    async def test_demo_controls_require_a_separate_key(self):
        routes = (
            ("PUT", "/health/status", {"healthy": False}),
            ("POST", "/demo/sentry-error", {}),
            ("POST", "/demo/security/failure", {"source": "test-source"}),
        )
        with patch.dict("os.environ", {
            "PULSEGUARD_SENTRY_DSN": "", "PULSEGUARD_DEMO_CONTROL_KEY": "",
        }):
            app = load_demo_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://demo.local",
            ) as client:
                for method, path, body in routes:
                    closed = await client.request(method, path, json=body)
                    self.assertEqual(closed.status_code, 503)
                with patch.dict("os.environ", {"PULSEGUARD_DEMO_CONTROL_KEY": DEMO_CONTROL_KEY}):
                    for method, path, body in routes:
                        missing = await client.request(method, path, json=body)
                        wrong = await client.request(method, path, json=body, headers={"X-PulseGuard-Demo-Key": "wrong"})
                        self.assertEqual(missing.status_code, 401)
                        self.assertEqual(wrong.status_code, 401)
                    self.assertEqual((await client.get("/health")).status_code, 200)
                    allowed = await client.put("/health/status", json={"healthy": False}, headers=DEMO_CONTROL_HEADERS)
                    self.assertEqual(allowed.status_code, 200)
                    self.assertEqual((await client.get("/health")).status_code, 503)

    async def test_demo_remains_available_without_sentry(self):
        with patch.dict("os.environ", {"PULSEGUARD_SENTRY_DSN": ""}):
            with patch.object(sentry_sdk, "init") as initialize:
                app = load_demo_app()
                initialize.assert_not_called()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://demo.local"
        ) as client:
            self.assertEqual((await client.get("/health")).status_code, 200)
            self.assertEqual((await client.get("/unavailable")).status_code, 503)
            with patch.dict("os.environ", {"PULSEGUARD_DEMO_CONTROL_KEY": DEMO_CONTROL_KEY}):
                response = await client.post("/demo/sentry-error", headers=DEMO_CONTROL_HEADERS)
            self.assertEqual(response.status_code, 503)
            self.assertIn("PULSEGUARD_SENTRY_DSN", response.json()["detail"])

    async def test_unhandled_demo_error_sends_one_scrubbed_event(self):
        capture = CaptureTransport()
        previous_client = sentry_sdk.get_client()
        initialize = sentry_sdk.init
        try:
            with patch.dict("os.environ", {
                "PULSEGUARD_SENTRY_DSN": "https://test-key@example.invalid/1",
                "PULSEGUARD_SENTRY_ENVIRONMENT": "test",
            }):
                with patch.object(
                    sentry_sdk, "init", side_effect=lambda **options: initialize(transport=capture, **options)
                ):
                    app = load_demo_app()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://demo.local",
            ) as client:
                with patch.dict("os.environ", {"PULSEGUARD_DEMO_CONTROL_KEY": DEMO_CONTROL_KEY}):
                    response = await client.post(
                        "/demo/sentry-error?query=private-query",
                        headers={**DEMO_CONTROL_HEADERS, "Authorization": "Bearer private-token", "Cookie": "id=private-cookie"},
                        json={"test": "private-body"},
                    )
                self.assertEqual(response.status_code, 500)
                self.assertEqual((await client.get("/health")).status_code, 200)

            self.assertEqual(len(capture.events), 1)
            event = capture.events[0]
            self.assertEqual(event["tags"]["service"], "pulseguard-demo")
            self.assertEqual(event["environment"], "test")
            exception = event["exception"]["values"][-1]
            self.assertEqual(exception["type"], "RuntimeError")
            self.assertEqual(exception["value"], "PulseGuard demo exception")
            self.assertTrue(exception["stacktrace"]["frames"])
            self.assertTrue(all("vars" not in frame for frame in exception["stacktrace"]["frames"]))
            payload = json.dumps(event)
            for private_value in ("private-query", "private-token", "private-cookie", "private-body"):
                self.assertNotIn(private_value, payload)
            self.assertNotIn(DEMO_CONTROL_KEY, payload)
        finally:
            active_client = sentry_sdk.get_client()
            sentry_sdk.get_global_scope().set_client(previous_client)
            if active_client is not previous_client:
                active_client.close(timeout=0)


class DemoSecurityTest(IsolatedAsyncioTestCase):
    async def test_lookup_flags_real_requests_and_sends_only_safe_metadata(self):
        key = "test-ingest-key-" + "x" * 32
        forwarded = []
        client_class = httpx.AsyncClient

        def collector(request):
            self.assertEqual(request.headers["X-PulseGuard-Ingest-Key"], key)
            forwarded.append(json.loads(request.content))
            return httpx.Response(200, json={"recorded": True, "alert_id": 1})

        with patch.dict("os.environ", {
            "PULSEGUARD_SENTRY_DSN": "", "PULSEGUARD_DEMO_CONTROL_KEY": DEMO_CONTROL_KEY,
            "PULSEGUARD_SECURITY_MONITOR_ID": "8", "PULSEGUARD_SECURITY_INGEST_KEY": key,
        }):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=load_demo_app()), base_url="http://demo.local",
            ) as client:
                with patch("httpx.AsyncClient", side_effect=lambda **_: client_class(transport=httpx.MockTransport(collector))):
                    path = "/demo/lookup"
                    self.assertEqual((await client.get(path, params={"item": "private item"})).status_code, 401)
                    for method, payload in (("GET", {"params": {"item": "valid-item"}}), ("POST", {"json": {"item": "valid-item"}})):
                        allowed = await client.request(method, path, headers=DEMO_CONTROL_HEADERS, **payload)
                        self.assertEqual(allowed.json(), {"accepted": True})
                    self.assertEqual(forwarded, [])

                    cases = (
                        ("GET", {"params": {"item": "private item"}}, "invalid_identifier"),
                        ("POST", {"json": {"item": "private item"}}, "invalid_identifier"),
                        ("GET", {"params": [("item", "demo"), ("item", "other")]}, "invalid_shape"),
                        ("POST", {"json": {"item": "x" * 1024}}, "input_too_long"),
                    )
                    for method, payload, rule in cases:
                        blocked = await client.request(method, path, headers=DEMO_CONTROL_HEADERS, **payload)
                        self.assertEqual(blocked.status_code, 400)
                        self.assertEqual(blocked.json(), {"accepted": False, "rule": rule, "recorded": True})
                        self.assertEqual(forwarded[-1]["request_method"], method)
                        self.assertEqual(forwarded[-1]["request_rule"], rule)

                    for event in forwarded:
                        self.assertEqual(set(event), {"event_id", "event_type", "source_fingerprint", "request_method", "request_rule"})
                        self.assertEqual(event["event_type"], "suspicious_request")
                        self.assertEqual(event["source_fingerprint"], digest(key.encode(), b"lookup:127.0.0.1", "sha256").hex())
                    self.assertEqual(len({event["event_id"] for event in forwarded}), len(cases))

                with patch.dict("os.environ", {"PULSEGUARD_SECURITY_INGEST_KEY": ""}):
                    blocked = await client.get(path, params={"item": "private item"}, headers=DEMO_CONTROL_HEADERS)
                    self.assertEqual(blocked.status_code, 400)
                    self.assertFalse(blocked.json()["recorded"])

    async def test_demo_sends_only_a_fingerprinted_security_event_to_pulseguard(self):
        key = "test-ingest-key-" + "x" * 32

        def collector(request):
            self.assertEqual(str(request.url), "http://127.0.0.1:8000/monitors/8/security/events")
            self.assertEqual(request.headers["X-PulseGuard-Ingest-Key"], key)
            body = json.loads(request.content)
            self.assertEqual(set(body), {"event_id", "event_type", "source_fingerprint"})
            self.assertEqual(UUID(body["event_id"]).version, 4)
            self.assertEqual(body["event_type"], "login_failed")
            self.assertEqual(body["source_fingerprint"], digest(key.encode(), b"demo-user", "sha256").hex())
            return httpx.Response(200, json={"recorded": True, "alert_id": None})

        with patch.dict("os.environ", {
            "PULSEGUARD_SENTRY_DSN": "",
            "PULSEGUARD_DEMO_CONTROL_KEY": DEMO_CONTROL_KEY,
            "PULSEGUARD_SECURITY_MONITOR_ID": "8",
            "PULSEGUARD_SECURITY_INGEST_KEY": key,
        }):
            app = load_demo_app()
            upstream = httpx.AsyncClient(transport=httpx.MockTransport(collector))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://demo.local"
            ) as client:
                with patch("httpx.AsyncClient", return_value=upstream):
                    response = await client.post(
                        "/demo/security/failure", json={"source": "demo-user"}, headers=DEMO_CONTROL_HEADERS,
                    )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {"recorded": True, "alert_id": None})
