from time import perf_counter
from typing import Literal

import httpx
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="PulseGuard")


class CheckRequest(BaseModel):
    url: Literal[
        "http://127.0.0.1:8001/health",
        "http://127.0.0.1:8001/unavailable",
    ]


class CheckResult(BaseModel):
    url: str
    status_code: int | None = None
    response_time_ms: float | None = None
    is_healthy: bool = False
    error: Literal["timeout", "request_failed"] | None = None


@app.post("/checks", response_model=CheckResult)
async def run_check(check: CheckRequest) -> CheckResult:
    try:
        async with httpx.AsyncClient(
            timeout=3.0, follow_redirects=False, trust_env=False
        ) as client:
            started = perf_counter()
            async with client.stream("GET", check.url) as response:
                response_time_ms = round((perf_counter() - started) * 1000, 2)
                return CheckResult(
                    url=check.url,
                    status_code=response.status_code,
                    response_time_ms=response_time_ms,
                    is_healthy=response.status_code == 200,
                )
    except httpx.TimeoutException:
        return CheckResult(url=check.url, error="timeout")
    except httpx.RequestError:
        return CheckResult(url=check.url, error="request_failed")
