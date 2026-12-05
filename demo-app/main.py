import json
import re
from hmac import compare_digest, digest
from os import getenv
from typing import Annotated
from uuid import uuid4

import httpx
import sentry_sdk
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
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

ITEM_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
LOOKUP_INPUT_LIMIT = 1024

demo_control_header = APIKeyHeader(
    name="X-PulseGuard-Demo-Key", scheme_name="DemoControlKey", auto_error=False,
)


async def require_demo_control(key: Annotated[str | None, Depends(demo_control_header)]) -> None:
    configured_key = getenv("PULSEGUARD_DEMO_CONTROL_KEY", "").strip().encode()
    if len(configured_key) < 32:
        raise HTTPException(status_code=503, detail="Demo controls require a configured control key")
    if key is None or not compare_digest(key.encode(), configured_key):
        raise HTTPException(
            status_code=401, detail="Invalid demo control key", headers={"WWW-Authenticate": "APIKey"},
        )



class DemoHealth(BaseModel):
    healthy: bool


class DemoLoginFailure(BaseModel):
    source: str = Field(default="demo-client", pattern=r"^[a-zA-Z0-9_-]{1,64}$")


class DemoIngestResult(BaseModel):
    recorded: bool
    alert_id: int | None


@app.get("/health")
async def health(response: Response) -> dict[str, str]:
    if not app.state.healthy:
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}


@app.put("/health/status", dependencies=[Depends(require_demo_control)])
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
    dependencies=[Depends(require_demo_control)],
    responses={503: {"description": "The demo app needs a Sentry DSN"}},
)
async def trigger_sentry_error() -> None:
    if not sentry_dsn:
        raise HTTPException(status_code=503, detail="Set PULSEGUARD_SENTRY_DSN and restart the demo API")
    raise RuntimeError("PulseGuard demo exception")


@app.post(
    "/demo/security/failure", summary="Send a simulated failed-login event",
    dependencies=[Depends(require_demo_control)],
)
async def send_demo_login_failure(failure: DemoLoginFailure) -> DemoIngestResult:
    return await send_security_event("login_failed", failure.source)


async def send_security_event(event_type: str, source: str, **request_metadata: str) -> DemoIngestResult:
    key = getenv("PULSEGUARD_SECURITY_INGEST_KEY", "").strip()
    monitor_id = getenv("PULSEGUARD_SECURITY_MONITOR_ID", "").strip()
    if len(key.encode()) < 32 or not monitor_id.isascii() or not monitor_id.isdecimal():
        raise HTTPException(status_code=503, detail="Configure the security ingest key and monitor ID")

    api_origin = getenv("PULSEGUARD_SECURITY_API_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
    url = f"{api_origin}/monitors/{monitor_id}/security/events"
    event = {
        "event_id": str(uuid4()),
        "event_type": event_type,
        "source_fingerprint": digest(key.encode(), source.encode(), "sha256").hex(),
        **request_metadata,
    }
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False, follow_redirects=False) as client:
            response = await client.post(url, headers={"X-PulseGuard-Ingest-Key": key}, json=event)
    except httpx.RequestError:
        raise HTTPException(status_code=502, detail="Could not reach the PulseGuard API") from None

    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="PulseGuard rejected the event. Check the monitor ID and ingest key")
    return DemoIngestResult.model_validate(response.json())


async def lookup_input(request: Request) -> tuple[object, str | None]:
    if request.method == "GET":
        if len(request.scope["query_string"]) > LOOKUP_INPUT_LIMIT:
            return None, "input_too_long"
        fields = request.query_params.multi_items()
        if len(fields) != 1 or fields[0][0] != "item":
            return None, "invalid_shape"
        return fields[0][1], None

    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        return None, "invalid_shape"
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > LOOKUP_INPUT_LIMIT:
            return None, "input_too_long"
        body.extend(chunk)
    try:
        # Pairs preserve duplicate fields so a repeated item is rejected like a repeated query parameter.
        pairs = json.loads(body, object_pairs_hook=tuple)
    except (ValueError, RecursionError):
        return None, "invalid_shape"
    if not isinstance(pairs, tuple) or len(pairs) != 1 or pairs[0][0] != "item":
        return None, "invalid_shape"
    return pairs[0][1], None


@app.get(
    "/demo/lookup", dependencies=[Depends(require_demo_control)], summary="Check an item ID from a query",
    openapi_extra={"parameters": [{"name": "item", "in": "query", "required": True, "schema": {"type": "string"}}]},
)
@app.post(
    "/demo/lookup", dependencies=[Depends(require_demo_control)], summary="Check an item ID from JSON",
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
        "schema": {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]},
        "example": {"item": "demo-item"},
    }}}},
)
async def check_lookup(request: Request):
    item, rule = await lookup_input(request)
    if rule is None:
        if not isinstance(item, str) or not item:
            rule = "invalid_shape"
        elif len(item) > 64:
            rule = "input_too_long"
        elif not ITEM_ID.fullmatch(item):
            rule = "invalid_identifier"
    if rule is None:
        return {"accepted": True}

    source = request.client.host if request.client else "unknown"
    try:
        result = await send_security_event(
            "suspicious_request", f"lookup:{source}", request_method=request.method, request_rule=rule,
        )
    except (HTTPException, ValueError):
        return JSONResponse(status_code=400, content={"accepted": False, "rule": rule, "recorded": False})
    return JSONResponse(status_code=400, content={"accepted": False, "rule": rule, "recorded": result.recorded})
