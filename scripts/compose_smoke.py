"""Exercise a fresh PulseGuard Compose stack with the CI fixture account."""

import json
from os import getenv
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DASHBOARD = f"http://127.0.0.1:{getenv('PULSEGUARD_DASHBOARD_PORT', '5173')}"
DEMO = f"http://127.0.0.1:{getenv('PULSEGUARD_DEMO_PORT', '8001')}"


def request(method, url, *, token=None, payload=None, form=None):
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urlencode(form).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=10) as response:
            return json.load(response)
    except HTTPError as error:
        raise AssertionError(f"{method} {url} returned {error.code}: {error.read().decode()}") from error


def main():
    with urlopen(DASHBOARD, timeout=10) as response:
        assert b"<title>PulseGuard Dashboard</title>" in response.read()

    login = request("POST", f"{DASHBOARD}/api/auth/token", form={
        "username": "compose-ci", "password": "compose-smoke-password",
    })
    token = login["access_token"]

    def api(method, path, *, payload=None):
        return request(method, f"{DASHBOARD}/api{path}", token=token, payload=payload)

    assert api("GET", "/auth/me")["username"] == "compose-ci"
    monitor = api("POST", "/monitors", payload={
        "name": "Compose demo", "url": "http://demo:8001/health", "interval_seconds": 3600,
    })
    monitor_id = monitor["id"]
    prefix = f"/monitors/{monitor_id}"
    assert api("POST", f"{prefix}/checks")["status_code"] == 200

    request("PUT", f"{DEMO}/health/status", payload={"healthy": False})
    try:
        for _ in range(2):
            check = api("POST", f"{prefix}/checks")
            assert check["status_code"] == 503 and not check["is_healthy"]
        incidents = api("GET", f"/incidents?monitor_id={monitor_id}&status=open")
        assert len(incidents) == 1
        incident_id = incidents[0]["id"]

        for _ in range(5):
            receipt = request("POST", f"{DEMO}/demo/security/failure", payload={"source": "compose-smoke"})
            assert receipt["recorded"]
        assert receipt["alert_id"] is not None
    finally:
        request("PUT", f"{DEMO}/health/status", payload={"healthy": True})

    recovery = api("POST", f"{prefix}/checks")
    assert recovery["status_code"] == 200 and recovery["is_healthy"]
    incident = api("GET", f"/incidents/{incident_id}")["incident"]
    assert incident["status"] == "resolved"
    timeline = api("GET", f"/incidents/{incident_id}/timeline")
    assert [item["source"] for item in timeline] == [
        "health_check", "health_check", "security_alert", "health_check",
    ]
    briefing = api("POST", f"/incidents/{incident_id}/analysis", payload={"use_ai": False})
    assert briefing["facts"]["failed_checks"] == 2 and briefing["facts"]["security_alerts"] == 1
    print("Compose passed dashboard access, failure detection, security alerts, and incident recovery.")


if __name__ == "__main__":
    main()
