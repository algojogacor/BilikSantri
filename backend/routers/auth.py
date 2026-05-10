"""
auth.py — Router untuk Autentikasi (Group 3)
════════════════════════════════════════════
Endpoint login, logout, dan token refresh.
Menggunakan JWT access_token di body dan refresh_token di HttpOnly Cookie.
"""

import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status

from backend.config import settings
from backend.database import AuditAction, get_user_by_username, write_audit_log
from backend.dependencies import limiter
from backend.models.user import LoginRequest, TokenResponse, UserCreate
from backend.services.encryption import encrypt_text
from backend.utils.jwt_handler import (
    create_access_token,
    create_refresh_token,
    decode_token,
    verify_password,
    get_password_hash,
)

router = APIRouter(prefix="/api/auth", tags=["Auth"])

# ─── Auth Endpoints ──────────────────────────────────────────────────────────

@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.register_rate_limit)
async def register(
    request: Request,
    user_data: UserCreate
):
    """
    Endpoint untuk membuat akun santri atau BK baru.
    Username harus unik. Password akan di-hash. Display Name akan dienkripsi.
    """
    if not settings.allow_public_register:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Pendaftaran publik dimatikan. Akun dibuat oleh institusi atau petugas BK."
        )

    # Cek apakah username sudah ada
    existing_user = await get_user_by_username(user_data.username)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username/NIS sudah terdaftar."
        )

    # Siapkan data user
    user_id = str(uuid.uuid4())
    anon_id = str(uuid.uuid4())
    hashed_pwd = get_password_hash(user_data.password)
    encrypted_name = encrypt_text(user_data.display_name)
    now = datetime.now(timezone.utc).isoformat()

    # Eksekusi Insert
    from backend.database import db
    try:
        await db.execute(
            """
            INSERT INTO users (id, username, password_hash, role, display_name, anonymous_id, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            [user_id, user_data.username, hashed_pwd, user_data.role, encrypted_name, anon_id, now]
        )
        
        # Jika role adalah santri, inisialisasi context_manager table row
        if user_data.role == "santri":
            await db.execute(
                "INSERT INTO santri_context (id, user_id, last_updated) VALUES (?, ?, ?)",
                [str(uuid.uuid4()), user_id, now]
            )
            
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Terjadi kesalahan saat membuat akun: {str(e)}"
        )

    return {"detail": "Akun berhasil dibuat. Silakan login."}


@router.post("/login", response_model=TokenResponse)
@limiter.limit(settings.login_rate_limit)
async def login(
    request: Request,
    response: Response,
    login_data: LoginRequest
):
    """
    Endpoint Login. Validasi username/password.
    Jika sukses, kembalikan access_token (JSON) dan set refresh_token (HttpOnly Cookie).
    Dicatat dalam audit_logs.
    """
    user = await get_user_by_username(login_data.username)
    
    if not user or not verify_password(login_data.password, user["password_hash"]):
        # Log percobaan gagal (anonim karena actor gagal login, kita catat target username)
        await write_audit_log({
            "id": str(uuid.uuid4()),
            "actor_id": "SYSTEM",
            "action": AuditAction.LOGIN_FAILED,
            "target_id": None,
            "meta": f'{{"username": "{login_data.username}"}}',
            "ip_address": request.client.host if request.client else None,
            "created_at": datetime.now(timezone.utc).isoformat()
        })
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="NIS/Username atau password salah"
        )
    
    if not user["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akun ini telah dinonaktifkan."
        )

    # Buat token payload
    access_token = create_access_token({"sub": user["id"], "role": user["role"]})
    refresh_token = create_refresh_token({"sub": user["id"], "role": user["role"]})

    # Set access_token sebagai cookie agar frontend bisa pakai
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=not settings.debug,
        samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
    )

    # Set Cookie HttpOnly untuk refresh token
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=not settings.debug,  # Gunakan secure cookie di Production
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
    )

    # Catat audit log berhasil login
    await write_audit_log({
        "id": str(uuid.uuid4()),
        "actor_id": user["id"],
        "action": AuditAction.LOGIN,
        "target_id": None,
        "meta": None,
        "ip_address": request.client.host if request.client else None,
        "created_at": datetime.now(timezone.utc).isoformat()
    })

    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    request: Request,
    response: Response,
    refresh_token: Annotated[str | None, Cookie()] = None
):
    """
    Tukar refresh_token dari HttpOnly Cookie dengan access_token (dan refresh_token) yang baru.
    """
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token tidak ditemukan"
        )

    payload = decode_token(refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token tidak valid atau kadaluwarsa"
        )

    user_id = payload.get("sub")
    role = payload.get("role")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Payload token tidak valid"
        )

    # Opsional: Cek user exist & active
    from backend.database import get_user_by_id
    user = await get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=401, detail="Akun dinonaktifkan")

    # Generate token baru
    new_access_token = create_access_token({"sub": user_id, "role": role})
    new_refresh_token = create_refresh_token({"sub": user_id, "role": role})

    # Update Cookie
    response.set_cookie(
        key="refresh_token",
        value=new_refresh_token,
        httponly=True,
        secure=not settings.debug,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
    )

    # Audit log
    await write_audit_log({
        "id": str(uuid.uuid4()),
        "actor_id": user_id,
        "action": AuditAction.TOKEN_REFRESH,
        "target_id": None,
        "meta": None,
        "ip_address": request.client.host if request.client else None,
        "created_at": datetime.now(timezone.utc).isoformat()
    })

    return {"access_token": new_access_token, "token_type": "bearer"}


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    refresh_token: Annotated[str | None, Cookie()] = None
):
    """
    Logout: hapus refresh_token dari cookie.
    Jika memungkinkan (via refresh_token payload), catat ke audit.
    """
    user_id = "SYSTEM"
    if refresh_token:
        payload = decode_token(refresh_token)
        if payload and payload.get("sub"):
            user_id = payload["sub"]

    # Hapus cookie refresh_token
    response.delete_cookie(
        key="refresh_token",
        secure=not settings.debug,
        httponly=True,
        samesite="lax"
    )

    # Hapus juga access_token agar sesi benar-benar bersih
    response.delete_cookie(
        key="access_token",
        secure=not settings.debug,
        httponly=True,
        samesite="lax"
    )

    # Audit log
    await write_audit_log({
        "id": str(uuid.uuid4()),
        "actor_id": user_id,
        "action": AuditAction.LOGOUT,
        "target_id": None,
        "meta": None,
        "ip_address": request.client.host if request.client else None,
        "created_at": datetime.now(timezone.utc).isoformat()
    })

    return {"detail": "Logout berhasil"}
