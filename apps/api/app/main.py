import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.agent_api import router as agent_router
from app.ai_settings import router as ai_settings_router
from app.alert_settings import router as alert_settings_router
from app.commands_api import collector_router as collector_commands_router
from app.commands_api import router as commands_router
from app.commands_api import sweep_loop
from app.config import get_settings
from app.db.client import get_supabase
from app.domain_job import domain_loop
from app.external_job import external_loop
from app.libraries_store import library_loop
from app.code_reads_api import router as code_reads_router
from app.data_cleanup import router as data_cleanup_router
from app.incident_diagnose import router as incident_diagnose_router
from app.live_reads_api import router as live_reads_router
from app.signup_api import router as signup_router
from app.ingest import router as ingest_router
from app.onboarding import router as onboarding_router
from app.people_api import router as people_router
from app.ownership_job import ownership_loop
from app.rules.silence import silence_loop
from app.scan_api import router as scan_router
from app.sites import router as sites_router
from app.collector_install import router as collector_install_router
from app.whatsapp.api import router as whatsapp_router
from app.whatsapp.webhook import router as whatsapp_webhook_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Start the timers (silent collectors, stuck commands, domain expiry, domain ownership), and stop them on shutdown."""
    timers = [asyncio.create_task(silence_loop()), asyncio.create_task(sweep_loop()), asyncio.create_task(domain_loop()), asyncio.create_task(ownership_loop()), asyncio.create_task(external_loop()), asyncio.create_task(library_loop())] if get_settings().supabase_url else []
    yield
    for task in timers:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="WatchDog API", lifespan=lifespan)

# The dashboard runs in the browser on another origin and calls this API directly.
# Login is a bearer token in a header (no cookies), so credentials stay off.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_origin],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(ingest_router)
app.include_router(scan_router)
app.include_router(alert_settings_router)
app.include_router(ai_settings_router)
app.include_router(sites_router)
app.include_router(onboarding_router)
app.include_router(people_router)
app.include_router(agent_router)
app.include_router(whatsapp_webhook_router)
app.include_router(whatsapp_router)
app.include_router(commands_router)
app.include_router(collector_commands_router)
app.include_router(collector_install_router)
app.include_router(signup_router)
app.include_router(code_reads_router)
app.include_router(live_reads_router)
app.include_router(data_cleanup_router)
app.include_router(incident_diagnose_router)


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
