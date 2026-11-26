from fastapi import FastAPI, Response
from pydantic import BaseModel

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
