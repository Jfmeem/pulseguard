# PulseGuard

PulseGuard monitors API availability and gives developers a place to investigate incidents. The first milestone is a manual HTTP health check against a local demo API.

## Run the first milestone

From the project root in PowerShell, create a virtual environment and install the dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

Start the demo API in one PowerShell terminal.

```powershell
.\.venv\Scripts\python.exe -m uvicorn --app-dir demo-app main:app --port 8001
```

Start PulseGuard in another terminal from the same directory.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8000
```

Open [PulseGuard's Swagger UI](http://127.0.0.1:8000/docs). Expand `POST /checks`, click **Try it out**, and send this body.

```json
{"url": "http://127.0.0.1:8001/health"}
```

| Check | Expected result |
| --- | --- |
| `/health` | `status_code: 200`, `is_healthy: true`, and the time to receive the response headers |
| `/unavailable` | `status_code: 503`, `is_healthy: false`, and the time to receive the response headers |
| `/health` after stopping the demo API | `is_healthy: false`, `error: "request_failed"`, and a null status code |

PulseGuard returns HTTP 200 when it completes a check. The JSON field `status_code` describes what the demo API returned. The request body accepts the two demo URLs shown above.

Trace the code in `backend/app/main.py` from `CheckRequest` to the outgoing HTTPX request and then to `CheckResult`. The next milestone is to store monitor configuration in PostgreSQL and add endpoints to register and list monitors.
