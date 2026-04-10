"""
bk_dashboard.py — Router untuk Inbox dan Manajemen Kasus BK
═══════════════════════════════════════════════════════════
FIXED: db.execute() returns list[dict], not dict with "results" key.
FIXED: Column names aligned with actual DB schema.
FIXED: escalation insert uses correct schema columns.
"""
import uuid
from datetime import datetime, timezone
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, Request, status

from backend.dependencies import require_role_bk
from backend.database import db, write_audit_log, AuditAction
from backend.models.bk import CaseStatusUpdate, InternalNoteCreate, InboxItem
from backend.models.chat import ChatMessageResponse
from backend.services.encryption import encrypt_text, decrypt_text
from backend.services.anonymizer import generate_alias
from backend.services.context_manager import get_santri_context

router = APIRouter(prefix="/api/bk", tags=["Guru BK"])


@router.get("/inbox", response_model=List[InboxItem])
async def get_inbox_list(
    current_user: Annotated[dict, Depends(require_role_bk)]
):
    """
    List semua chat sessions untuk inbox BK.
    """
    rows = await db.execute(
        """
        SELECT s.id, s.user_id, s.session_type, s.status, s.created_at, s.closed_at, u.anonymous_id
        FROM chat_sessions s
        JOIN users u ON s.user_id = u.id
        ORDER BY s.created_at DESC
        """
    )

    inbox = []
    for row in rows:
        # Ambil pesan terakhir untuk preview
        msg_rows = await db.execute(
            "SELECT content_encrypted FROM messages WHERE session_id = ? ORDER BY created_at DESC LIMIT 1",
            [row["id"]]
        )

        last_msg = None
        if msg_rows:
            last_msg = decrypt_text(msg_rows[0]["content_encrypted"])
            if last_msg and len(last_msg) > 50:
                last_msg = last_msg[:50] + "..."

        inbox.append(
            InboxItem(
                session_id=row["id"],
                anonymous_alias=generate_alias(row["anonymous_id"]),
                session_type=row["session_type"],
                status=row["status"],
                created_at=row["created_at"],
                closed_at=row.get("closed_at"),
                last_message=last_msg
            )
        )
    return inbox


@router.get("/inbox/{session_id}")
async def get_session_detail(
    session_id: str,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)]
):
    """
    Ambil detail percakapan (termasuk decapsulated history).
    """
    bk_user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    # Ambil sesi
    sess_rows = await db.execute(
        """
        SELECT s.*, u.anonymous_id
        FROM chat_sessions s
        JOIN users u ON s.user_id = u.id
        WHERE s.id = ?
        """,
        [session_id]
    )
    if not sess_rows:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan")

    session = sess_rows[0]
    santri_user_id = session["user_id"]

    # Ambil pesan
    msg_rows = await db.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id]
    )

    messages = []
    for m in msg_rows:
        messages.append(ChatMessageResponse(
            id=m["id"],
            sender=m["sender_role"],
            content=decrypt_text(m["content_encrypted"]),
            created_at=m["created_at"]
        ))

    # Ambil Santri Context
    santri_context = await get_santri_context(santri_user_id)

    # ===== AUDIT LOG =====
    await write_audit_log({
        "id": str(uuid.uuid4()),
        "actor_id": bk_user_id,
        "action": AuditAction.READ_CASE,
        "target_id": session_id,
        "meta": None,
        "ip_address": request.client.host if request.client else None,
        "created_at": now
    })

    return {
        "session_id": session["id"],
        "session_type": session["session_type"],
        "status": session["status"],
        "created_at": session["created_at"],
        "santri_alias": generate_alias(session["anonymous_id"]),
        "context_ai": santri_context,
        "messages": messages
    }


@router.patch("/inbox/{session_id}/status")
async def update_case_status(
    session_id: str,
    update_data: CaseStatusUpdate,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)]
):
    """
    Update status chat session.
    """
    bk_user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    # Verify session exists
    sess_rows = await db.execute(
        "SELECT id FROM chat_sessions WHERE id = ?",
        [session_id]
    )
    if not sess_rows:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan.")

    closed_val = now if update_data.status in ("closed", "resolved") else None

    await db.execute(
        "UPDATE chat_sessions SET status = ?, closed_at = ? WHERE id = ?",
        [update_data.status, closed_val, session_id]
    )

    # ===== AUDIT LOG =====
    await write_audit_log({
        "id": str(uuid.uuid4()),
        "actor_id": bk_user_id,
        "action": AuditAction.MANAGE_CASE,
        "target_id": session_id,
        "meta": f'{{"new_status": "{update_data.status}"}}',
        "ip_address": request.client.host if request.client else None,
        "created_at": now
    })

    return {"detail": f"Status diperbarui menjadi {update_data.status}"}


@router.post("/inbox/{session_id}/notes")
async def write_internal_note(
    session_id: str,
    note_data: InternalNoteCreate,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)]
):
    """
    Guru BK menulis catatan internal untuk sesi ini.
    Disimpan di kolom bk_notes_encrypted pada chat_sessions.
    """
    bk_user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    # Verify session exists
    sess_rows = await db.execute(
        "SELECT id FROM chat_sessions WHERE id = ?",
        [session_id]
    )
    if not sess_rows:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan")

    # Simpan note terenkripsi di chat_sessions.bk_notes_encrypted
    encrypted_note = encrypt_text(note_data.note)
    await db.execute(
        "UPDATE chat_sessions SET bk_notes_encrypted = ? WHERE id = ?",
        [encrypted_note, session_id]
    )

    # ===== AUDIT LOG =====
    await write_audit_log({
        "id": str(uuid.uuid4()),
        "actor_id": bk_user_id,
        "action": AuditAction.ADD_BK_NOTES,
        "target_id": session_id,
        "meta": '{"action": "add_internal_note"}',
        "ip_address": request.client.host if request.client else None,
        "created_at": now
    })

    return {"detail": "Catatan internal berhasil disimpan."}


# ─── Audit Log Endpoint ────────────────────────────────────────────────────────

@router.get("/audit-log")
async def get_audit_log_list(
    action: str | None = None,
    limit: int = 100,
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    """Ambil daftar audit log, opsional filter berdasarkan action."""
    from backend.database import get_audit_logs
    logs = await get_audit_logs(action=action, limit=limit)
    return logs


# ─── Data Kohort Endpoint ─────────────────────────────────────────────────────

@router.get("/kohort")
async def get_kohort_data(
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    """Ambil statistik ringkasan kohort santri untuk Guru BK."""

    # Total santri
    santri_rows = await db.execute(
        "SELECT COUNT(*) as cnt FROM users WHERE role = 'santri' AND is_active = 1"
    )
    total_santri = santri_rows[0]["cnt"] if santri_rows else 0

    # Total sesi
    sess_rows = await db.execute("SELECT COUNT(*) as cnt FROM chat_sessions")
    total_sessions = sess_rows[0]["cnt"] if sess_rows else 0

    # Sesi aktif
    active_rows = await db.execute(
        "SELECT COUNT(*) as cnt FROM chat_sessions WHERE status = 'active'"
    )
    active_sessions = active_rows[0]["cnt"] if active_rows else 0

    # Sesi tertutup
    closed_rows = await db.execute(
        "SELECT COUNT(*) as cnt FROM chat_sessions WHERE status = 'closed'"
    )
    closed_sessions = closed_rows[0]["cnt"] if closed_rows else 0

    # Distribusi mood dari mood_logs
    mood_rows = await db.execute(
        "SELECT mood_score, COUNT(*) as count FROM mood_logs GROUP BY mood_score ORDER BY mood_score"
    )

    # 10 sesi terbaru
    recent_rows = await db.execute(
        """
        SELECT s.id as session_id, s.session_type, s.status, s.created_at, u.anonymous_id
        FROM chat_sessions s
        JOIN users u ON s.user_id = u.id
        ORDER BY s.created_at DESC
        LIMIT 10
        """
    )

    recent_sessions = []
    for row in recent_rows:
        recent_sessions.append({
            "session_id": row["session_id"],
            "session_type": row["session_type"],
            "status": row["status"],
            "created_at": row["created_at"],
            "anonymous_alias": generate_alias(row["anonymous_id"])
        })

    return {
        "summary": {
            "total_santri": total_santri,
            "total_sessions": total_sessions,
            "active_sessions": active_sessions,
            "closed_sessions": closed_sessions
        },
        "mood_stats": mood_rows,
        "recent_sessions": recent_sessions
    }
