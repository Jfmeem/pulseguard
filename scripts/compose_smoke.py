"""Exercise a fresh PulseGuard Compose stack with the CI fixture account."""

import json
from os import getenv
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DASHBOARD = f"http://127.0.0.1:{getenv('PULSEGUARD_DASHBOARD_PORT', '5173')}"
DEMO = f"http://127.0.0.1:{getenv('PULSEGUARD_DEMO_PORT', '8001')}"


def request(method, url, *, token=None, demo_key=None, payload=None, form=None, expected_error=None):
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if demo_key:
        headers["X-PulseGuard-Demo-Key"] = demo_key
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urlencode(form).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=10) as response:
            if expected_error is not None:
                raise AssertionError(f"{method} {url} unexpectedly returned {response.status}")
            return json.load(response)
    except HTTPError as error:
        if error.code == expected_error:
            return json.load(error)
        raise AssertionError(f"{method} {url} returned {error.code}: {error.read().decode()}") from error


def main():
    demo_key = getenv("PULSEGUARD_DEMO_CONTROL_KEY")
    assert demo_key and len(demo_key.encode()) >= 32, "Set the smoke-test demo control key"
    with urlopen(DASHBOARD, timeout=10) as response:
        assert b"<title>PulseGuard Dashboard</title>" in response.read()

    login = request("POST", f"{DASHBOARD}/api/auth/token", form={
        "username": "compose-ci", "password": "compose-smoke-password",
    })
    token = login["access_token"]

    def api(method, path, **options):
        return request(method, f"{DASHBOARD}/api{path}", token=token, **options)

    def demo(method, path, **options):
        return request(method, f"{DEMO}{path}", demo_key=demo_key, **options)

    assert api("GET", "/auth/me")["username"] == "compose-ci"
    monitor = api("POST", "/monitors", payload={
        "name": "Compose demo", "url": "http://demo:8001/health", "interval_seconds": 3600,
    })
    monitor_id = monitor["id"]
    prefix = f"/monitors/{monitor_id}"
    assert api("POST", f"{prefix}/checks")["status_code"] == 200

    request("GET", f"{DEMO}/demo/lookup?item=demo-item", expected_error=401)
    assert demo("GET", "/demo/lookup?item=demo-item")["accepted"]
    assert demo("POST", "/demo/lookup", payload={"item": "demo-item"})["accepted"]
    assert api("GET", f"{prefix}/security/events") == []

    request("PUT", f"{DEMO}/health/status", payload={"healthy": False}, expected_error=401)
    demo("PUT", "/health/status", payload={"healthy": False})
    try:
        for _ in range(2):
            check = api("POST", f"{prefix}/checks")
            assert check["status_code"] == 503 and not check["is_healthy"]
        incidents = api("GET", f"/incidents?monitor_id={monitor_id}&status=open")
        assert len(incidents) == 1
        incident_id = incidents[0]["id"]

        for _ in range(5):
            receipt = demo("POST", "/demo/security/failure", payload={"source": "compose-smoke"})
            assert receipt["recorded"]
        assert receipt["alert_id"] is not None

        for method, path, payload in (
            ("GET", "/demo/lookup?item=private%20item", None),
            ("POST", "/demo/lookup", {"item": "private item"}),
            ("GET", "/demo/lookup?item=private%20item", None),
        ):
            blocked = demo(method, path, payload=payload, expected_error=400)
            assert blocked == {"accepted": False, "rule": "invalid_identifier", "recorded": True}
        events = api("GET", f"{prefix}/security/events")
        flagged = [row for row in events if row["event_type"] == "suspicious_request"]
        assert sorted(row["request_method"] for row in flagged) == ["GET", "GET", "POST"]
        assert "private item" not in json.dumps(events)
    finally:
        demo("PUT", "/health/status", payload={"healthy": True})

    recovery = api("POST", f"{prefix}/checks")
    assert recovery["status_code"] == 200 and recovery["is_healthy"]
    incident = api("GET", f"/incidents/{incident_id}")["incident"]
    assert incident["status"] == "resolved"
    timeline = api("GET", f"/incidents/{incident_id}/timeline")
    assert [item["source"] for item in timeline] == [
        "health_check", "health_check", "security_alert", "security_alert", "security_alert", "health_check",
    ]
    assert [row["alert"]["request_method"] for row in timeline[3:5]] == ["GET", "POST"]
    briefing = api("POST", f"/incidents/{incident_id}/analysis", payload={"use_ai": False})
    assert briefing["facts"]["failed_checks"] == 2 and briefing["facts"]["security_alerts"] == 3

    paused = api("PATCH", f"{prefix}/state", payload={"state": "paused"})
    assert paused["state"] == "paused"
    edited = api("PUT", prefix, payload={
        "name": "Edited Compose demo", "url": "http://demo:8001/health", "expected_status": 200, "interval_seconds": 5,
    })
    assert edited["name"] == "Edited Compose demo" and edited["interval_seconds"] == 5
    api("POST", f"{prefix}/checks", expected_error=409)
    before = api("GET", f"{prefix}/checks")
    sleep(6)
    assert api("GET", f"{prefix}/checks") == before, "The paused monitor recorded a scheduled check"

    assert api("PATCH", f"{prefix}/state", payload={"state": "active"})["state"] == "active"
    for _ in range(30):
        after = api("GET", f"{prefix}/checks")
        if len(after) > len(before):
            assert after[0]["is_healthy"]
            break
        sleep(0.5)
    else:
        raise AssertionError("No scheduled check was recorded after resuming")

    assert api("PATCH", f"{prefix}/state", payload={"state": "archived"})["state"] == "archived"
    api("POST", f"{prefix}/checks", expected_error=409)
    api("PATCH", f"{prefix}/state", payload={"state": "active"}, expected_error=409)
    assert api("GET", f"{prefix}/checks")[-len(before):] == before
    assert api("GET", f"/incidents/{incident_id}")["incident"]["status"] == "resolved"
    print("Compose passed GET and POST request detection, demo authorization, incident recovery, and monitor controls.")

    adaptive = api("POST", "/monitors", payload={
        "name": "Adaptive Compose demo", "url": "http://demo:8001/health", "interval_seconds": 6,
        "monitoring_mode": "adaptive", "min_interval_seconds": 5, "max_interval_seconds": 9,
    })
    assert adaptive["effective_interval_seconds"] == 6
    adaptive_path = f"/monitors/{adaptive['id']}"
    deadline = monotonic() + 55
    while monotonic() < deadline:
        if api("GET", adaptive_path)["effective_interval_seconds"] == 9:
            break
        sleep(0.5)
    else:
        raise AssertionError("Adaptive cadence did not increase after scheduled successes")
    history = api("GET", f"{adaptive_path}/checks")
    assert any(
        row["effective_interval_seconds"] == 6 and row["next_interval_seconds"] == 9
        and row["interval_reason"] == "stable_history" for row in history
    )
    demo("PUT", "/health/status", payload={"healthy": False})
    try:
        failure = api("POST", f"{adaptive_path}/checks")
        assert failure["status_code"] == 503 and failure["next_interval_seconds"] == 5
    finally:
        demo("PUT", "/health/status", payload={"healthy": True})
    api("POST", f"{adaptive_path}/checks")
    assert api("GET", adaptive_path)["effective_interval_seconds"] == 6
    history = api("GET", f"{adaptive_path}/checks")
    assert any(row["interval_reason"] == "recovery" for row in history)
    print("Compose passed adaptive scheduling, interval history, failure acceleration, and baseline recovery.")


if __name__ == "__main__":
    main()
