from fastapi import FastAPI, HTTPException

from app.db.client import get_supabase
from app.ingest import router as ingest_router
from app.sites import router as sites_router

app = FastAPI(title="WatchDog API")
app.include_router(ingest_router)
app.include_router(sites_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db")
def health_db() -> dict[str, str]:
    """Checks that the API can reach Supabase with the configured keys."""
    try:
        get_supabase().table("tenants").select("id").limit(1).execute()
    except Exception as exc:
        # Only the error type is returned, so keys or URLs never leak into the response.
        raise HTTPException(status_code=503, detail=f"database unavailable: {type(exc).__name__}")
    return {"status": "ok", "database": "connected"}
