"""
views.py — Router untuk merender Jinja2 Templates (Frontend)
═════════════════════════════════════════════════════════════
Melakukan pengecekan token sederhana pada cookie, 
kemudian me-render halaman HTML dengan context.
"""
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from backend.config import settings
from backend.utils.jwt_handler import decode_token
from backend.database import get_user_by_id

router = APIRouter(tags=["Views"])
templates = Jinja2Templates(directory="frontend/templates")

async def get_user_from_cookie(request: Request):
    """Dependency sederhana untuk membaca user dari cookie demi rendering page."""
    token = request.cookies.get("access_token")
    if not token:
        # Coba refresh token
        token = request.cookies.get("refresh_token")
    if not token:
        return None
        
    payload = decode_token(token)
    if not payload:
        return None
        
    user_id = payload.get("sub")
    if not user_id:
        return None
        
    user = await get_user_by_id(user_id)
    if user and user.get("display_name"):
        from backend.services.encryption import decrypt_text
        try:
            user["display_name"] = decrypt_text(user["display_name"])
        except Exception:
            pass
    return user


def redirect_to_login():
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


# ─── Public Views ─────────────────────────────────────────────────────────────

@router.get("/", response_class=HTMLResponse)
async def home_redirect():
    # Redirect root ke dashboard yang akan menangani sisa alur
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    user = await get_user_from_cookie(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
        
    return templates.TemplateResponse(
        "login.html", 
        {"request": request, "app": {"name": settings.app_name}}
    )

@router.get("/logout")
async def logout_redirect():
    """GET /logout — hapus semua sesi cookie dan redirect ke halaman login."""
    response = RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    # Hapus kedua cookie secara server-side — cara paling andal
    response.delete_cookie(key="access_token", path="/")
    response.delete_cookie(key="refresh_token", path="/")
    return response

@router.get("/dashboard", response_class=HTMLResponse)
async def auto_dashboard(request: Request):
    """Auto routing dashboard sesuai peran."""
    user = await get_user_from_cookie(request)
    if not user:
        return redirect_to_login()
        
    if user["role"] == "bk":
        return RedirectResponse(url="/bk/dashboard", status_code=status.HTTP_302_FOUND)
    else:
        return RedirectResponse(url="/santri/dashboard", status_code=status.HTTP_302_FOUND)


# ─── Santri Views ─────────────────────────────────────────────────────────────

@router.get("/santri/dashboard", response_class=HTMLResponse)
async def santri_dashboard(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    
    return templates.TemplateResponse(
        "santri/dashboard.html", 
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    """Halaman register akun baru."""
    return templates.TemplateResponse(
        "register.html", 
        {"request": request, "app": settings.app_info}
    )


@router.get("/santri/checkin", response_class=HTMLResponse)
async def santri_checkin(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
        
    return templates.TemplateResponse(
        "santri/checkin.html", 
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/santri/chat/ai", response_class=HTMLResponse)
async def chat_ai_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
        
    return templates.TemplateResponse(
        "santri/chat_ai.html", 
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/santri/chat/bk", response_class=HTMLResponse)
async def santri_chat_bk(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(
        "santri/chat_bk.html",
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/santri/profile", response_class=HTMLResponse)
async def santri_profile(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(
        "santri/profile.html",
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )


# ─── Guru BK Views ────────────────────────────────────────────────────────────

@router.get("/bk/dashboard", response_class=HTMLResponse)
async def bk_dashboard_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "bk":
        return redirect_to_login()
        
    return templates.TemplateResponse(
        "bk/dashboard.html", 
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/bk/inbox", response_class=HTMLResponse)
async def bk_inbox_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "bk":
        return redirect_to_login()
        
    return templates.TemplateResponse(
        "bk/inbox.html", 
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/bk/inbox/{session_id}", response_class=HTMLResponse)
async def bk_case_detail_page(request: Request, session_id: str):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "bk":
        return redirect_to_login()
        
    return templates.TemplateResponse(
        "bk/case_detail.html", 
        {"request": request, "app": {"name": settings.app_name}, "user": user, "session_id": session_id}
    )

@router.get("/bk/profile", response_class=HTMLResponse)
async def bk_profile_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "bk":
        return redirect_to_login()
    return templates.TemplateResponse(
        "bk/profile.html",
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/bk/audit-log", response_class=HTMLResponse)
async def bk_audit_log_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "bk":
        return redirect_to_login()
    return templates.TemplateResponse(
        "bk/audit_log.html",
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )

@router.get("/bk/kohort", response_class=HTMLResponse)
async def bk_kohort_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "bk":
        return redirect_to_login()
    return templates.TemplateResponse(
        "bk/kohort.html",
        {"request": request, "app": {"name": settings.app_name}, "user": user}
    )
