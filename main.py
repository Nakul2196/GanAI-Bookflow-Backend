"""
ClinicFlow — FastAPI Application Entry Point.
Integrates PyWa (WhatsApp), APScheduler, and all services.
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pywa_async import WhatsApp
from services.scheduler_service import start_scheduler, stop_scheduler, set_wa_client
from bot.handlers import register_handlers
from config import settings
import structlog
import asyncio

# Import routers
from routers.clinic import router as clinic_router
from routers.services import router as services_router
from routers.nurses import router as nurses_router
from routers.slots import router as slots_router
from routers.bookings import router as bookings_router
from routers.cal_webhook import router as cal_webhook_router

# Configure structlog
structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.StackInfoRenderer(),
        structlog.dev.ConsoleRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(0),
    context_class=dict,
    logger_factory=structlog.PrintLoggerFactory(),
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — startup and shutdown."""
    # ── STARTUP ───────────────────────────────────────────────
    logger.info("clinicflow_starting", environment=settings.environment)

    # Set WhatsApp client reference for scheduler
    set_wa_client(wa)

    # Clear agent config cache so system prompt rebuilds fresh on first request
    try:
        from agent.loader import reload_agent_config
        reload_agent_config()
    except Exception:
        pass

    # Start APScheduler
    start_scheduler()

    logger.info(
        "clinicflow_ready",
        base_url=settings.base_url,
        environment=settings.environment,
    )

    yield

    # ── SHUTDOWN ──────────────────────────────────────────────
    stop_scheduler()
    logger.info("clinicflow_stopped")


# ── FastAPI App ───────────────────────────────────────────────
app = FastAPI(
    title="ClinicFlow",
    description="AI-powered WhatsApp booking system for hair clinics",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS Middleware ───────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        settings.frontend_url,
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
    ],
    # Supports Vercel preview domains (allow_origins does not accept wildcards).
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── API Routers ───────────────────────────────────────────────
app.include_router(clinic_router, prefix="/api", tags=["clinic"])
app.include_router(services_router, prefix="/api", tags=["services"])
app.include_router(nurses_router, prefix="/api", tags=["nurses"])
app.include_router(slots_router, prefix="/api", tags=["slots"])
app.include_router(bookings_router, prefix="/api", tags=["bookings"])
app.include_router(cal_webhook_router, prefix="/api", tags=["webhooks"])

# ── PyWa WhatsApp Client ─────────────────────────────────────
# PyWa automatically registers webhook routes on app
# We skip auto-registration if on localhost to avoid errors
is_localhost = "localhost" in settings.base_url
wa = WhatsApp(
    phone_id=settings.whatsapp_phone_id,
    token=settings.whatsapp_token,
    server=app,
    verify_token=settings.whatsapp_verify_token,
    callback_url=settings.base_url if not is_localhost else None,
    app_id=settings.whatsapp_app_id if not is_localhost else None,
    app_secret=settings.whatsapp_app_secret if not is_localhost else None,
)

# ── Register Message Handlers ────────────────────────────────
register_handlers(wa)


# ── Health Check ──────────────────────────────────────────────
@app.get("/health")
async def health():
    """Health check endpoint for monitoring and Koyeb/Docker healthchecks."""
    checks = {}
    
    # Supabase
    try:
        from repositories.session_repository import supabase
        await asyncio.to_thread(lambda: supabase.table("clinics").select("id").limit(1).execute())
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
        
    # Gemini (primary LLM)
    try:
        from services.gemini_service import gemini_client
        from google.genai import types as _gt
        await asyncio.to_thread(
            gemini_client.models.generate_content,
            model="gemini-2.0-flash",
            contents="ping",
            config=_gt.GenerateContentConfig(max_output_tokens=1),
        )
        checks["gemini_llm"] = "ok"
    except Exception:
        checks["gemini_llm"] = "degraded"
        
    # Scheduler
    from services.scheduler_service import scheduler
    checks["scheduler"] = "running" if scheduler.running else "stopped"
    
    # Overall
    checks["status"] = "ok" if all(v in ["ok","running"] for v in checks.values()) else "degraded"
    from agent.loader import get_clinic_profile
    checks["clinic"] = get_clinic_profile().get("clinic_name", "ClinicFlow")
    
    from datetime import datetime
    checks["timestamp"] = datetime.now().isoformat()
    
    return checks


# ── Run with Uvicorn ──────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.environment == "development",
    )
