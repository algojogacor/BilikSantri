import json
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.config import settings
from backend.database import AuditAction, db, write_audit_log
from backend.dependencies import get_current_user, require_role_santri, limiter
from backend.models.user import ChangePasswordRequest
from backend.services.deletion_service import soft_delete_user_account
from backend.utils.jwt_handler import get_password_hash, verify_password

router = APIRouter(tags=["Profile"])


@router.delete("/profile/delete-account")
async def delete_own_account(
    request: Request,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    if not settings.allow_self_delete:
        raise HTTPException(status_code=403, detail="Institusi menonaktifkan fitur hapus akun mandiri.")

    await soft_delete_user_account(
        actor_id=current_user["id"],
        user_id=current_user["id"],
        deletion_type="self",
        ip_address=request.client.host if request.client else None,
    )
    return {
        "detail": (
            f"Akun masuk ke masa tenggang {settings.soft_delete_grace_period_days} hari. "
            "Admin masih bisa memulihkan sebelum hard delete otomatis berjalan."
        )
    }


@router.post("/profile/change-password")
@limiter.limit(settings.password_change_rate_limit)
async def change_own_password(
    request: Request,
    payload: ChangePasswordRequest,
    current_user: Annotated[dict, Depends(get_current_user)],
):
    if not verify_password(payload.current_password, current_user["password_hash"]):
        raise HTTPException(status_code=400, detail="Password saat ini tidak cocok.")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="Password baru harus berbeda dari password lama.")

    await db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        [get_password_hash(payload.new_password), current_user["id"]],
    )
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.UPDATE_USER,
            "target_id": current_user["id"],
            "meta": json.dumps({"action": "self_change_password"}),
            "ip_address": request.client.host if request.client else None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return {"detail": "Password berhasil diperbarui."}
