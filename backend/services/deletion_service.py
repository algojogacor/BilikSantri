import json
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status

from backend.config import settings
from backend.database import (
    AuditAction,
    db,
    hard_delete_user_data,
    restore_user,
    soft_delete_user,
    write_audit_log,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def get_user_with_counts(user_id: str) -> dict | None:
    rows = await db.execute(
        """
        SELECT
            u.*,
            c.label AS cohort_label,
            (SELECT COUNT(*) FROM chat_sessions WHERE user_id = u.id) AS session_count,
            (SELECT COUNT(*) FROM mood_logs WHERE user_id = u.id) AS mood_count,
            (SELECT COUNT(*) FROM journals WHERE user_id = u.id) AS journal_count
        FROM users u
        LEFT JOIN cohorts c ON c.id = u.cohort_id
        WHERE u.id = ?
        LIMIT 1
        """,
        [user_id],
    )
    return rows[0] if rows else None


async def ensure_user_exists(user_id: str) -> dict:
    user = await get_user_with_counts(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User tidak ditemukan.")
    return user


async def soft_delete_user_account(
    actor_id: str,
    user_id: str,
    deletion_type: str,
    ip_address: str | None = None,
) -> dict:
    user = await ensure_user_exists(user_id)
    if not user.get("is_active"):
        raise HTTPException(status_code=400, detail="Akun sudah berada dalam grace period.")

    now = utc_now_iso()
    await soft_delete_user(user_id, deletion_type=deletion_type, deleted_by_id=actor_id, deleted_at=now)
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "action": AuditAction.SOFT_DELETE_USER,
            "target_id": user_id,
            "meta": json.dumps(
                {
                    "deletion_type": deletion_type,
                    "username": user["username"],
                    "session_count": int(user.get("session_count") or 0),
                    "mood_count": int(user.get("mood_count") or 0),
                    "journal_count": int(user.get("journal_count") or 0),
                }
            ),
            "ip_address": ip_address,
            "created_at": now,
        }
    )
    user["is_active"] = 0
    user["deleted_at"] = now
    return user


async def restore_soft_deleted_user(actor_id: str, user_id: str, ip_address: str | None = None) -> dict:
    user = await ensure_user_exists(user_id)
    if user.get("is_active"):
        raise HTTPException(status_code=400, detail="Akun ini masih aktif.")

    await restore_user(user_id)
    now = utc_now_iso()
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "action": AuditAction.RESTORE_USER,
            "target_id": user_id,
            "meta": json.dumps({"username": user["username"]}),
            "ip_address": ip_address,
            "created_at": now,
        }
    )
    refreshed = await ensure_user_exists(user_id)
    return refreshed


async def run_hard_delete_for_user(user_id: str, actor_id: str = "SYSTEM", ip_address: str | None = None) -> None:
    user = await ensure_user_exists(user_id)
    ghost_username = f"deleted_{user_id.replace('-', '')[:12]}"
    await hard_delete_user_data(user_id, ghost_username)
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "action": AuditAction.HARD_DELETE_USER,
            "target_id": user_id,
            "meta": json.dumps({"ghost_username": ghost_username}),
            "ip_address": ip_address,
            "created_at": utc_now_iso(),
        }
    )


async def bulk_soft_delete_users(actor_id: str, user_ids: list[str], ip_address: str | None = None) -> dict:
    deleted_ids: list[str] = []
    skipped_ids: list[str] = []

    for user_id in user_ids:
        try:
            user = await soft_delete_user_account(actor_id, user_id, deletion_type="batch", ip_address=ip_address)
            deleted_ids.append(user["id"])
        except HTTPException:
            skipped_ids.append(user_id)

    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "action": AuditAction.BULK_SOFT_DELETE,
            "target_id": None,
            "meta": json.dumps({"deleted_ids": deleted_ids, "skipped_ids": skipped_ids}),
            "ip_address": ip_address,
            "created_at": utc_now_iso(),
        }
    )
    return {"deleted_ids": deleted_ids, "skipped_ids": skipped_ids}


async def preview_cohort_reset(cohort_id: str) -> dict:
    cohort_rows = await db.execute(
        "SELECT * FROM cohorts WHERE id = ? LIMIT 1",
        [cohort_id],
    )
    if not cohort_rows:
        raise HTTPException(status_code=404, detail="Cohort tidak ditemukan.")

    cohort = cohort_rows[0]
    counts = await db.execute(
        """
        SELECT
            COUNT(*) AS user_count,
            COALESCE((SELECT COUNT(*) FROM chat_sessions WHERE user_id IN (
                SELECT id FROM users WHERE cohort_id = ? AND role = 'santri' AND is_active = 1
            )), 0) AS session_count,
            COALESCE((SELECT COUNT(*) FROM mood_logs WHERE user_id IN (
                SELECT id FROM users WHERE cohort_id = ? AND role = 'santri' AND is_active = 1
            )), 0) AS mood_count
        FROM users
        WHERE cohort_id = ? AND role = 'santri' AND is_active = 1
        """,
        [cohort_id, cohort_id, cohort_id],
    )
    summary = counts[0] if counts else {"user_count": 0, "session_count": 0, "mood_count": 0}
    return {"cohort": cohort, "summary": summary}


async def reset_cohort_users(
    actor_id: str,
    cohort_id: str,
    confirmation_label: str,
    ip_address: str | None = None,
) -> dict:
    preview = await preview_cohort_reset(cohort_id)
    cohort = preview["cohort"]

    if settings.deletion_requires_confirmation and confirmation_label.strip() != cohort["label"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Label konfirmasi tidak cocok dengan cohort yang akan di-reset.",
        )

    rows = await db.execute(
        "SELECT id FROM users WHERE cohort_id = ? AND role = 'santri' AND is_active = 1",
        [cohort_id],
    )
    result = await bulk_soft_delete_users(actor_id, [row["id"] for row in rows], ip_address=ip_address)
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "action": AuditAction.COHORT_RESET,
            "target_id": cohort_id,
            "meta": json.dumps(
                {
                    "cohort_label": cohort["label"],
                    "deleted_user_count": len(result["deleted_ids"]),
                    "session_count": int(preview["summary"].get("session_count") or 0),
                    "mood_count": int(preview["summary"].get("mood_count") or 0),
                }
            ),
            "ip_address": ip_address,
            "created_at": utc_now_iso(),
        }
    )
    return {"cohort": cohort, "summary": preview["summary"], **result}
