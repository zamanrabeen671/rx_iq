from fastapi import FastAPI

from app.api.routes import router as api_router

app = FastAPI(title="RxIQ")
# frontend/vite.config.js proxies "/api" -> this server in dev.
app.include_router(api_router, prefix="/api")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
