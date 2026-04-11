import csv
import json
import uuid
from datetime import datetime, timezone
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from backend.database import AuditAction, create_user, db, write_audit_log
from backend.dependencies import require_role_admin, require_role_bk, limiter
from backend.models.admin import (
    AdminUserCreate,
    AdminUserUpdate,
    BulkDeleteRequest,
    CohortCreateRequest,
    CohortResetRequest,
    ResetPasswordRequest,
    UserSummaryResponse,
)
from backend.services.deletion_service import (
    bulk_soft_delete_users,
    preview_cohort_reset,
    reset_cohort_users,
    restore_soft_deleted_user,
    soft_delete_user_account,
)
from backend.services.encryption import decrypt_text, encrypt_text
from backend.utils.jwt_handler import get_password_hash

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_user(row: dict) -> UserSummaryResponse:
    display_name = row.get("display_name") or ""
    try:
        display_name = decrypt_text(display_name) or display_name
    except Exception:
        pass
    return UserSummaryResponse(
        id=row["id"],
        username=row["username"],
        display_name=display_name,
        role=row["role"],
        anonymous_id=row["anonymous_id"],
        cohort_id=row.get("cohort_id"),
        cohort_label=row.get("cohort_label"),
        class_or_room=row.get("class_or_room"),
        is_active=bool(int(row.get("is_active") or 0)),
        deleted_at=row.get("deleted_at"),
        created_at=row["created_at"],
    )


async def get_user_row(user_id: str) -> dict | None:
    rows = await db.execute(
        """
        SELECT u.*, c.label AS cohort_label
        FROM users u
        LEFT JOIN cohorts c ON c.id = u.cohort_id
        WHERE u.id = ?
        LIMIT 1
        """,
        [user_id],
    )
    return rows[0] if rows else None


async def create_new_user(payload: AdminUserCreate) -> UserSummaryResponse:
    existing = await db.execute_one("SELECT id FROM users WHERE username = ? LIMIT 1", [payload.username])
    if existing:
        raise HTTPException(status_code=400, detail="Username sudah digunakan.")

    user_id = str(uuid.uuid4())
    anon_id = str(uuid.uuid4())
    now = now_iso()
    await create_user(
        {
            "id": user_id,
            "username": payload.username,
            "password_hash": get_password_hash(payload.password),
            "role": payload.role,
            "display_name": encrypt_text(payload.display_name),
            "anonymous_id": anon_id,
            "cohort_id": payload.cohort_id,
            "class_or_room": payload.class_or_room,
            "created_at": now,
        }
    )
    if payload.role == "santri":
        await db.execute(
            "INSERT INTO santri_context (id, user_id, last_updated) VALUES (?, ?, ?)",
            [str(uuid.uuid4()), user_id, now],
        )
    row = await get_user_row(user_id)
    return normalize_user(row)


def ensure_bk_can_manage_role(current_user: dict, target_role: str) -> None:
    if current_user["role"] == "admin":
        return
    if target_role == "admin":
        raise HTTPException(status_code=403, detail="Hanya admin yang dapat membuat atau mengubah akun admin.")


def ensure_bk_can_manage_target(current_user: dict, target_row: dict) -> None:
    if current_user["role"] == "admin":
        return
    if target_row["role"] == "admin":
        raise HTTPException(status_code=403, detail="Akun admin hanya dapat dikelola oleh admin.")


@router.get("/users", response_model=list[UserSummaryResponse])
async def list_users(
    status: str | None = None,
    role: str | None = None,
    search: str | None = None,
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    conditions = ["1=1"]
    args: list[str | int] = []

    if status == "active":
        conditions.append("u.is_active = 1")
    elif status == "inactive":
        conditions.append("u.is_active = 0")
    if role:
        conditions.append("u.role = ?")
        args.append(role)
    if search:
        conditions.append("(u.username LIKE ? OR u.anonymous_id LIKE ?)")
        args.extend([f"%{search}%", f"%{search}%"])

    rows = await db.execute(
        f"""
        SELECT u.*, c.label AS cohort_label
        FROM users u
        LEFT JOIN cohorts c ON c.id = u.cohort_id
        WHERE {" AND ".join(conditions)}
        ORDER BY u.created_at DESC
        """,
        args,
    )
    return [normalize_user(row) for row in rows]


@router.post("/users", response_model=UserSummaryResponse)
async def admin_create_user(
    payload: AdminUserCreate,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    ensure_bk_can_manage_role(current_user, payload.role)
    user = await create_new_user(payload)
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.CREATE_USER,
            "target_id": user.id,
            "meta": json.dumps({"username": user.username, "role": user.role}),
            "ip_address": request.client.host if request.client else None,
            "created_at": now_iso(),
        }
    )
    return user


def _sanitize_csv_import_field(field: str | None) -> str | None:
    if not field:
        return field
    field = field.strip()
    if field and field[0] in ('=', '+', '-', '@', '\t', '\r', "'"):
        if field.startswith("'") and len(field) > 1 and field[1] in ('=', '+', '-', '@', '\t', '\r'):
            field = field[1:] # Strip the protective single quote inserted during export
    return field

@router.post("/users/import-csv")
async def import_users_csv(
    request: Request,
    file: UploadFile = File(...),
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    content = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(StringIO(content))
    created: list[str] = []
    skipped: list[str] = []

    for row in reader:
        username = _sanitize_csv_import_field(row.get("username") or "")
        password = _sanitize_csv_import_field(row.get("password") or "changeme123")
        display_name = _sanitize_csv_import_field(row.get("display_name") or "")
        role = _sanitize_csv_import_field(row.get("role") or "santri")
        cohort_id = _sanitize_csv_import_field(row.get("cohort_id") or "") or None
        class_or_room = _sanitize_csv_import_field(row.get("class_or_room") or "") or None

        if not username or not display_name:
            skipped.append(username or "(tanpa username)")
            continue

        try:
            ensure_bk_can_manage_role(current_user, role)
            created_user = await create_new_user(
                AdminUserCreate(
                    username=username,
                    password=password,
                    display_name=display_name,
                    role=role,  # type: ignore[arg-type]
                    cohort_id=cohort_id,
                    class_or_room=class_or_room,
                )
            )
            created.append(created_user.id)
        except Exception:
            skipped.append(username)

    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.IMPORT_CSV,
            "target_id": None,
            "meta": json.dumps({"created_count": len(created), "skipped": skipped}),
            "ip_address": request.client.host if request.client else None,
            "created_at": now_iso(),
        }
    )
    return {"created_count": len(created), "created_ids": created, "skipped": skipped}


@router.get("/users/{user_id}", response_model=UserSummaryResponse)
async def get_user_detail(
    user_id: str,
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    row = await get_user_row(user_id)
    if not row:
        raise HTTPException(status_code=404, detail="User tidak ditemukan.")
    ensure_bk_can_manage_target(current_user, row)
    return normalize_user(row)


@router.patch("/users/{user_id}", response_model=UserSummaryResponse)
async def update_user_detail(
    user_id: str,
    payload: AdminUserUpdate,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    row = await get_user_row(user_id)
    if not row:
        raise HTTPException(status_code=404, detail="User tidak ditemukan.")
    ensure_bk_can_manage_target(current_user, row)

    provided_fields = payload.model_fields_set

    display_name = (
        payload.display_name
        if "display_name" in provided_fields
        else decrypt_text(row["display_name"])
    )
    encrypted_display_name = encrypt_text(display_name)
    role = payload.role if "role" in provided_fields and payload.role is not None else row["role"]
    ensure_bk_can_manage_role(current_user, role)
    cohort_id = payload.cohort_id if "cohort_id" in provided_fields else row.get("cohort_id")
    class_or_room = payload.class_or_room if "class_or_room" in provided_fields else row.get("class_or_room")
    is_active = row.get("is_active")
    if "is_active" in provided_fields and payload.is_active is not None:
        is_active = 1 if payload.is_active else 0

    await db.execute(
        """
        UPDATE users
        SET display_name = ?, role = ?, cohort_id = ?, class_or_room = ?, is_active = ?
        WHERE id = ?
        """,
        [encrypted_display_name, role, cohort_id, class_or_room, is_active, user_id],
    )
    if "password" in provided_fields and payload.password:
        await db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            [get_password_hash(payload.password), user_id],
        )

    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.UPDATE_USER,
            "target_id": user_id,
            "meta": json.dumps({"role": role, "cohort_id": cohort_id, "class_or_room": class_or_room}),
            "ip_address": request.client.host if request.client else None,
            "created_at": now_iso(),
        }
    )
    updated = await get_user_row(user_id)
    return normalize_user(updated)


@router.post("/users/{user_id}/reset-password")
@limiter.limit(settings.password_change_rate_limit)
async def reset_user_password(
    request: Request,
    user_id: str,
    payload: ResetPasswordRequest,
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    row = await get_user_row(user_id)
    if not row:
        raise HTTPException(status_code=404, detail="User tidak ditemukan.")
    ensure_bk_can_manage_target(current_user, row)
    await db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        [get_password_hash(payload.new_password), user_id],
    )
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.UPDATE_USER,
            "target_id": user_id,
            "meta": json.dumps({"action": "reset_password"}),
            "ip_address": request.client.host if request.client else None,
            "created_at": now_iso(),
        }
    )
    return {"detail": "Password berhasil direset."}


@router.delete("/users/{user_id}")
async def soft_delete_single_user(
    user_id: str,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    target_row = await get_user_row(user_id)
    if not target_row:
        raise HTTPException(status_code=404, detail="User tidak ditemukan.")
    ensure_bk_can_manage_target(current_user, target_row)
    if current_user["role"] != "admin" and target_row["role"] != "santri":
        raise HTTPException(
            status_code=403,
            detail="Guru BK hanya dapat melakukan soft delete satu akun santri per aksi.",
        )
    user = await soft_delete_user_account(
        actor_id=current_user["id"],
        user_id=user_id,
        deletion_type="admin" if current_user["role"] == "admin" else "bk",
        ip_address=request.client.host if request.client else None,
    )
    return {"detail": f"Akun {user['username']} masuk ke grace period."}


@router.post("/users/{user_id}/restore", response_model=UserSummaryResponse)
async def restore_deleted_user(
    user_id: str,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    row = await restore_soft_deleted_user(
        actor_id=current_user["id"],
        user_id=user_id,
        ip_address=request.client.host if request.client else None,
    )
    return normalize_user(row)


@router.delete("/users/bulk")
async def bulk_delete_users(
    payload: BulkDeleteRequest,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    result = await bulk_soft_delete_users(
        actor_id=current_user["id"],
        user_ids=payload.user_ids,
        ip_address=request.client.host if request.client else None,
    )
    return {"detail": "Proses soft delete bulk selesai.", **result}


@router.get("/cohorts")
async def list_cohorts(
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    rows = await db.execute(
        """
        SELECT
            c.*,
            (SELECT COUNT(*) FROM users u WHERE u.cohort_id = c.id AND u.role = 'santri' AND u.is_active = 1) AS active_santri
        FROM cohorts c
        ORDER BY c.created_at DESC
        """
    )
    return rows


@router.post("/cohorts")
async def create_cohort(
    payload: CohortCreateRequest,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    existing = await db.execute_one("SELECT id FROM cohorts WHERE label = ? LIMIT 1", [payload.label])
    if existing:
        raise HTTPException(status_code=400, detail="Label cohort sudah ada.")
    cohort_id = str(uuid.uuid4())
    await db.execute(
        "INSERT INTO cohorts (id, label, description, created_at) VALUES (?, ?, ?, ?)",
        [cohort_id, payload.label, payload.description, now_iso()],
    )
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.CREATE_COHORT,
            "target_id": cohort_id,
            "meta": json.dumps({"label": payload.label}),
            "ip_address": request.client.host if request.client else None,
            "created_at": now_iso(),
        }
    )
    return {"id": cohort_id, "label": payload.label, "description": payload.description}


@router.get("/cohorts/{cohort_id}")
async def get_cohort_detail(
    cohort_id: str,
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    preview = await preview_cohort_reset(cohort_id)
    users = await db.execute(
        """
        SELECT u.*, c.label AS cohort_label
        FROM users u
        LEFT JOIN cohorts c ON c.id = u.cohort_id
        WHERE u.cohort_id = ?
        ORDER BY u.created_at DESC
        """,
        [cohort_id],
    )
    return {
        "cohort": preview["cohort"],
        "summary": preview["summary"],
        "users": [normalize_user(row).model_dump() for row in users],
    }


@router.delete("/cohorts/{cohort_id}/users")
async def reset_cohort(
    cohort_id: str,
    payload: CohortResetRequest,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    result = await reset_cohort_users(
        actor_id=current_user["id"],
        cohort_id=cohort_id,
        confirmation_label=payload.confirmation_label,
        ip_address=request.client.host if request.client else None,
    )
    return {"detail": "Reset cohort berhasil dijalankan.", **result}


@router.get("/deletion-queue")
async def get_deletion_queue(
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    rows = await db.execute(
        """
        SELECT u.*, c.label AS cohort_label
        FROM users u
        LEFT JOIN cohorts c ON c.id = u.cohort_id
        WHERE u.is_active = 0 AND u.deleted_at IS NOT NULL
        ORDER BY u.deleted_at DESC
        """
    )
    return [normalize_user(row).model_dump() for row in rows]


@router.post("/deletion-queue/{user_id}/restore", response_model=UserSummaryResponse)
async def restore_queue_user(
    user_id: str,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_admin)] = None,
):
    row = await restore_soft_deleted_user(
        actor_id=current_user["id"],
        user_id=user_id,
        ip_address=request.client.host if request.client else None,
    )
    return normalize_user(row)
