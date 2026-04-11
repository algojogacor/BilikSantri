"""
main.py — BilikSantri FastAPI Entry Point (Skeleton Phase 1)
════════════════════════════════════════════════════════════
Entry point utama aplikasi. Router akan didaftarkan secara bertahap
seiring progress development per Grup.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from backend.config import settings
from backend.database import close_db, db, init_db
from backend.dependencies import limiter
from backend.routers import auth, mood, chat, bk_dashboard, journal, relax, admin, profile, safety_plan, wellness
from backend.routers import views_v2 as views
from backend.services.bootstrap_admin import ensure_bootstrap_admin
from backend.services.scheduler_jobs import start_scheduler, shutdown_scheduler

# ─── Inisialisasi FastAPI ──────────────────────────────────────────────────────
app = FastAPI(
    title=settings.app_name,
    description=f"{settings.app_tagline} — Platform Konseling Digital",
    version="1.0.0",
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
)

# ─── Security Headers & CORS Setup ────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"http://{settings.host}:{settings.port}", "http://localhost:8000", "http://127.0.0.1:8000"] if settings.debug else [f"https://{settings.host}", "https://biliksantri.com"],  # Should be restricted in production
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    # Basic CSP to prevent inline execution of malicious scripts if somehow injected
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: https://res.cloudinary.com; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net; media-src 'self' https://res.cloudinary.com;"
    return response

# ─── Rate Limiter Setup ───────────────────────────────────────────────────────
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ─── Static Files ─────────────────────────────────────────────────────────────
app.mount(
    "/static",
    StaticFiles(directory="frontend/static"),
    name="static",
)

# ─── Template Engine ──────────────────────────────────────────────────────────
templates = Jinja2Templates(directory="frontend/templates")

# ─── Inject App Info ke semua template ───────────────────────────────────────
@app.middleware("http")
async def inject_app_info(request: Request, call_next):
    """Tambahkan app_info ke setiap request agar template bisa pakai."""
    request.state.app_info = settings.app_info
    response = await call_next(request)
    return response


# ─── Health Check ─────────────────────────────────────────────────────────────
@app.get("/health", tags=["System"])
async def health_check():
    """Endpoint untuk Docker healthcheck dan monitoring uptime."""
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": "1.0.0",
    }


# ─── Routers ──────────────────────────────────────────────────────────────────
app.include_router(auth.router)
app.include_router(mood.router)
app.include_router(chat.router)
app.include_router(bk_dashboard.router)
app.include_router(journal.router)
app.include_router(relax.router)
app.include_router(relax.admin_router)
app.include_router(admin.router)
app.include_router(profile.router)
app.include_router(safety_plan.router)
app.include_router(wellness.router)
app.include_router(views.router)

# ─── Root ─────────────────────────────────────────────────────────────────────
@app.get("/", tags=["System"])
async def root(request: Request):
    """Halaman utama — redirect ke login (sementara tampilkan skeleton)."""
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "app": settings.app_info,
        },
    )


# ─── Startup Event ────────────────────────────────────────────────────────────
@app.on_event("startup")
async def on_startup():
    """
    Dijalankan saat aplikasi pertama kali start.
    Grup 2: inisialisasi koneksi database Turso.
    """
    await init_db()
    await ensure_bootstrap_admin()
    start_scheduler()
    mode = "[DEV] Development" if settings.debug else "[PROD] Production"
    print(f"[OK] {settings.app_name} berjalan di http://{settings.host}:{settings.port}")
    print(f"   Mode: {mode}")
    print(f"   AI Provider: {settings.ai_provider} ({settings.ai_model_name})")
    print(f"   DB configured: {settings.is_db_configured}")


# ─── Shutdown Event ───────────────────────────────────────────────────────────
@app.on_event("shutdown")
async def on_shutdown():
    """Dijalankan saat aplikasi berhenti — tutup koneksi DB & background jobs."""
    shutdown_scheduler()
    await close_db()
    print(f"[BYE] {settings.app_name} berhenti...")


# ─── Global Exception Handler ─────────────────────────────────────────────────
@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    return templates.TemplateResponse(
        "errors/404.html",
        {"request": request, "app": settings.app_info},
        status_code=404,
    )


@app.exception_handler(500)
async def server_error_handler(request: Request, exc):
    return JSONResponse(
        status_code=500,
        content={"detail": "Terjadi kesalahan server. Mohon coba lagi."},
    )
