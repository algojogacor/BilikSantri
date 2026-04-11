"""
views_v2.py — Router untuk merender Jinja2 Templates (Frontend)
"""
from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from backend.config import settings
from backend.database import get_user_by_id
from backend.utils.jwt_handler import decode_token

router = APIRouter(tags=["Views"])
templates = Jinja2Templates(directory="frontend/templates")


async def get_user_from_cookie(request: Request):
    token = request.cookies.get("access_token") or request.cookies.get("refresh_token")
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


def template_context(request: Request, user: dict | None = None, **extra):
    context = {"request": request, "app": settings.app_info}
    if user is not None:
        context["user"] = user
    context.update(extra)
    return context


@router.get("/", response_class=HTMLResponse)
async def home_redirect():
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    user = await get_user_from_cookie(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse("login.html", template_context(request))


@router.get("/logout")
async def logout_redirect():
    response = RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(key="access_token", path="/")
    response.delete_cookie(key="refresh_token", path="/")
    response.delete_cookie(key="consent_ack", path="/")
    return response


@router.get("/dashboard", response_class=HTMLResponse)
async def auto_dashboard(request: Request):
    user = await get_user_from_cookie(request)
    if not user:
        return redirect_to_login()

    if request.cookies.get("consent_ack") != "1":
        return RedirectResponse(url="/consent", status_code=status.HTTP_302_FOUND)

    if user["role"] in ("bk", "admin"):
        return RedirectResponse(url="/bk/dashboard", status_code=status.HTTP_302_FOUND)
    return RedirectResponse(url="/santri/dashboard", status_code=status.HTTP_302_FOUND)


@router.get("/consent", response_class=HTMLResponse)
async def consent_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user:
        return redirect_to_login()
    return templates.TemplateResponse("consent.html", template_context(request, user=user))


@router.post("/consent/accept")
async def accept_consent(request: Request):
    user = await get_user_from_cookie(request)
    if not user:
        return redirect_to_login()

    response = RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    response.set_cookie("consent_ack", "1", max_age=60 * 60 * 24 * 180, samesite="lax", secure=not settings.debug)
    return response


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    if not settings.allow_public_register:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse("register.html", template_context(request))


@router.get("/santri/dashboard", response_class=HTMLResponse)
async def santri_dashboard(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse("santri/dashboard.html", template_context(request, user=user))


@router.get("/santri/checkin", response_class=HTMLResponse)
async def santri_checkin(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse("santri/checkin.html", template_context(request, user=user))


@router.get("/santri/chat/ai", response_class=HTMLResponse)
async def chat_ai_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse("santri/chat_ai.html", template_context(request, user=user))


@router.get("/santri/chat/bk", response_class=HTMLResponse)
async def santri_chat_bk(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse("santri/chat_bk_v2.html", template_context(request, user=user))


@router.get("/santri/profile", response_class=HTMLResponse)
async def santri_profile(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse(
        "santri/profile.html",
        template_context(request, user=user, allow_self_delete=settings.allow_self_delete),
    )


@router.get("/santri/journal", response_class=HTMLResponse)
async def santri_journal(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse(
        "santri/journal.html",
        template_context(request, user=user, feature_journal=settings.feature_journal),
    )


@router.get("/santri/relax", response_class=HTMLResponse)
async def santri_relax(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse(
        "santri/relax.html",
        template_context(request, user=user, feature_relax=settings.feature_relax),
    )


@router.get("/santri/safety-plan", response_class=HTMLResponse)
async def santri_safety_plan(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse(
        "santri/safety_plan.html",
        template_context(request, user=user),
    )


@router.get("/santri/history", response_class=HTMLResponse)
async def santri_history(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "santri":
        return redirect_to_login()
    return templates.TemplateResponse(
        "santri/history.html",
        template_context(request, user=user),
    )


@router.get("/bk/dashboard", response_class=HTMLResponse)
async def bk_dashboard_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/dashboard.html", template_context(request, user=user))


@router.get("/bk/inbox", response_class=HTMLResponse)
async def bk_inbox_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/inbox.html", template_context(request, user=user))


@router.get("/bk/inbox/{session_id}", response_class=HTMLResponse)
async def bk_case_detail_page(request: Request, session_id: str):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/case_detail_v2.html", template_context(request, user=user, session_id=session_id))


@router.get("/bk/profile", response_class=HTMLResponse)
async def bk_profile_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/profile.html", template_context(request, user=user))


@router.get("/bk/audit-log", response_class=HTMLResponse)
async def bk_audit_log_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/audit_log.html", template_context(request, user=user))


@router.get("/bk/kohort", response_class=HTMLResponse)
async def bk_kohort_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/kohort.html", template_context(request, user=user))


@router.get("/bk/users", response_class=HTMLResponse)
async def bk_users_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/users.html", template_context(request, user=user))


@router.get("/bk/cohorts", response_class=HTMLResponse)
async def bk_cohorts_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "admin":
        return redirect_to_login()
    return templates.TemplateResponse("bk/cohorts.html", template_context(request, user=user))


@router.get("/bk/deletion-queue", response_class=HTMLResponse)
async def bk_deletion_queue_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] != "admin":
        return redirect_to_login()
    return templates.TemplateResponse("bk/deletion_queue.html", template_context(request, user=user))


@router.get("/bk/reports", response_class=HTMLResponse)
async def bk_reports_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/reports.html", template_context(request, user=user))


@router.get("/bk/relax", response_class=HTMLResponse)
async def bk_relax_manage_page(request: Request):
    user = await get_user_from_cookie(request)
    if not user or user["role"] not in ("bk", "admin"):
        return redirect_to_login()
    return templates.TemplateResponse("bk/relax_manage.html", template_context(request, user=user))
