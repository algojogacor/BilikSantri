import time
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response, status, WebSocket, Query
from fastapi.security import OAuth2PasswordBearer
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address

from backend.config import settings
from backend.database import get_user_by_id, get_mood_today
from backend.utils.jwt_handler import decode_token
from datetime import datetime, timezone

# ─── Rate Limiter (SlowAPI) ───────────────────────────────────────────────────
# Untuk proteksi endpoint login (blueprint Section 11 - Keamanan)
limiter = Limiter(key_func=get_remote_address)


# ─── OAuth2 Scheme ────────────────────────────────────────────────────────────
# Token URL akan pointing ke endpoint login API kita
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


# ─── Current User Dependencies ────────────────────────────────────────────────
async def get_current_user(request: Request, token: Annotated[str | None, Depends(oauth2_scheme)] = None) -> dict[str, Any]:
    """
    Dependency utama: validasi JWT token dari header, lalu ambil data user dari DB.
    Memastikan user dalam status is_active = 1.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token tidak valid atau sudah kedaluwarsa",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    # 1. Extrak token: Prioritas header -> access_token cookie -> refresh_token cookie
    actual_token = token or request.cookies.get("access_token") or request.cookies.get("refresh_token")
    if not actual_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akses ditolak: Sesi tidak valid atau belum login",
        )

    payload = decode_token(actual_token)
    if payload is None:
        raise credentials_exception

    user_id: str | None = payload.get("sub")
    if user_id is None:
        raise credentials_exception

    user = await get_user_by_id(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akun tidak ditemukan atau tidak aktif",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_current_user_ws(websocket: WebSocket, token: str | None = Query(None)) -> dict[str, Any] | None:
    """
    Dependency untuk WebSocket: membaca token dari query string ?token=...
    Digunakan khusus saat koneksi WS awal karena JS tidak bisa kirim Authorization header mudah.
    """
    actual_token = token or websocket.cookies.get("access_token") or websocket.cookies.get("refresh_token")
    if not actual_token:
        return None
        
    payload = decode_token(actual_token)
    if payload is None:
        return None

    user_id: str | None = payload.get("sub")
    if user_id is None:
        return None

    user = await get_user_by_id(user_id)
    if user is None or not user.get("is_active"):
        return None
        
    return user


async def require_role_santri(current_user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if current_user.get("role") != "santri":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses ditolak: Membutuhkan role Santri"
        )
    return current_user


async def require_role_bk(current_user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if current_user.get("role") not in ("bk", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses ditolak: Membutuhkan role Guru BK"
        )
    return current_user


async def require_role_admin(current_user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if current_user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses ditolak: Membutuhkan role Admin"
        )
    return current_user


async def require_daily_checkin(current_user: Annotated[dict, Depends(require_role_santri)]) -> dict:
    """
    Dependency untuk mamastikan santri sudah check-in hari ini.
    Digunakan untuk menjaga endpoints yang mewajibkan checkin, seperti Bilik Curhat.
    """
    user_id = current_user["id"]
    today_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    
    mood_log = await get_mood_today(user_id, today_date)
    if not mood_log:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail="Silakan isi Daily Mood Check-In hari ini sebelum mengakses fitur ini."
        )
        
    return current_user
