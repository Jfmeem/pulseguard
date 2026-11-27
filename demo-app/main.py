from os import getenv

import sentry_sdk
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration


def tag_demo_error(event: dict, _hint: dict) -> dict:
    event.setdefault("tags", {})["service"] = "pulseguard-demo"
    return event


sentry_dsn = getenv("PULSEGUARD_SENTRY_DSN", "").strip()
if sentry_dsn:
    sentry_sdk.init(
        dsn=sentry_dsn,
        environment=getenv("PULSEGUARD_SENTRY_ENVIRONMENT", "development"),
        integrations=[StarletteIntegration(), FastApiIntegration()],
        auto_enabling_integrations=False,
        disabled_integrations=[LoggingIntegration()],
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "http_headers": {"request": {"mode": "off"}},
            "cookies": {"mode": "off"},
            "url_query_params": {"mode": "off"},
            "stack_frame_variables": False,
        },
        before_send=tag_demo_error,
    )

app = FastAPI(title="PulseGuard Demo API")
app.state.healthy = True


class DemoHealth(BaseModel):
    healthy: bool


@app.get("/health")
async def health(response: Response) -> dict[str, str]:
    if not app.state.healthy:
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}


@app.put("/health/status")
async def set_health(state: DemoHealth) -> DemoHealth:
    app.state.healthy = state.healthy
    return state


@app.get("/unavailable", status_code=503)
def unavailable() -> dict[str, str]:
    return {"status": "unavailable"}


@app.post(
    "/demo/sentry-error",
    status_code=500,
    summary="Trigger a demo exception for Sentry",
    responses={503: {"description": "The demo app needs a Sentry DSN"}},
)
async def trigger_sentry_error() -> None:
    if not sentry_dsn:
        raise HTTPException(status_code=503, detail="Set PULSEGUARD_SENTRY_DSN and restart the demo API")
    raise RuntimeError("PulseGuard demo exception")
