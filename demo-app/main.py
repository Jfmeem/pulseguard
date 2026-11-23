from fastapi import FastAPI

app = FastAPI(title="PulseGuard Demo API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/unavailable", status_code=503)
def unavailable() -> dict[str, str]:
    return {"status": "unavailable"}
