"""
bk_dashboard.py — Router untuk Inbox dan Manajemen Kasus BK
═══════════════════════════════════════════════════════════
FIXED: db.execute() returns list[dict], not dict with "results" key.
FIXED: Column names aligned with actual DB schema.
FIXED: escalation insert uses correct schema columns.
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse, Response

from backend.dependencies import require_role_bk
from backend.database import db, write_audit_log, AuditAction
from backend.models.bk import CaseStatusUpdate, InternalNoteCreate, InboxItem
from backend.models.chat import ChatMessageResponse
from backend.services.encryption import encrypt_text, decrypt_text
from backend.services.anonymizer import generate_alias
from backend.services.context_manager import get_santri_context
from backend.services.report_generator import (
    build_analytics_snapshot,
    generate_and_store_weekly_report,
    list_generated_reports,
    snapshot_to_csv,
    snapshot_to_pdf,
)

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
        WHERE s.session_type = 'human'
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

        alias = generate_alias(row["anonymous_id"])
        if int(row.get("identity_revealed") or 0):
            revealed_rows = await db.execute(
                "SELECT display_name FROM users WHERE id = ? LIMIT 1",
                [row["user_id"]],
            )
            if revealed_rows and revealed_rows[0].get("display_name"):
                try:
                    alias = decrypt_text(revealed_rows[0]["display_name"]) or alias
                except Exception:
                    pass

        inbox.append(
            InboxItem(
                session_id=row["id"],
                anonymous_alias=alias,
                identity_revealed=bool(int(row.get("identity_revealed") or 0)),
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

    bk_notes = None
    if session.get("bk_notes_encrypted"):
        bk_notes = decrypt_text(session["bk_notes_encrypted"])

    display_alias = generate_alias(session["anonymous_id"])
    if int(session.get("identity_revealed") or 0):
        user_rows = await db.execute("SELECT display_name FROM users WHERE id = ?", [santri_user_id])
        if user_rows and user_rows[0].get("display_name"):
            try:
                display_alias = decrypt_text(user_rows[0]["display_name"]) or display_alias
            except Exception:
                pass

    return {
        "session_id": session["id"],
        "session_type": session["session_type"],
        "status": session["status"],
        "created_at": session["created_at"],
        "santri_alias": display_alias,
        "identity_revealed": bool(int(session.get("identity_revealed") or 0)),
        "context_ai": santri_context,
        "bk_notes": bk_notes,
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
        "SELECT score as mood_score, COUNT(*) as count FROM mood_logs GROUP BY score ORDER BY score"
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


@router.get("/analytics/overview")
async def get_analytics_overview(
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    snapshot = await build_analytics_snapshot(days=7)
    return snapshot["overview"]


@router.get("/analytics/mood-trend")
async def get_analytics_mood_trend(
    days: int = 7,
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    snapshot = await build_analytics_snapshot(days=days)
    return snapshot["trend"]


@router.get("/analytics/heatmap")
async def get_analytics_heatmap(
    days: int = 7,
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    snapshot = await build_analytics_snapshot(days=days)
    return snapshot["heatmap"]


@router.get("/reports")
async def get_reports_index(
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    snapshot = await build_analytics_snapshot(days=7)
    return {"latest_snapshot": snapshot, "generated_reports": list_generated_reports()}


@router.post("/reports/generate")
async def generate_weekly_report(
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    report = await generate_and_store_weekly_report(actor_id=current_user["id"])
    return {"detail": "Laporan mingguan berhasil dibuat.", "filename": report["filename"]}


@router.get("/reports/export.csv")
async def export_analytics_csv(
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    snapshot = await build_analytics_snapshot(days=7)
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.EXPORT_REPORT,
            "target_id": "analytics.csv",
            "meta": json.dumps({"format": "csv"}),
            "ip_address": request.client.host if request.client else None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return Response(
        content=snapshot_to_csv(snapshot),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="biliksantri-analytics.csv"'},
    )


@router.get("/reports/export.pdf")
async def export_analytics_pdf(
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    snapshot = await build_analytics_snapshot(days=7)
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.EXPORT_REPORT,
            "target_id": "analytics.pdf",
            "meta": json.dumps({"format": "pdf"}),
            "ip_address": request.client.host if request.client else None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return Response(
        content=snapshot_to_pdf(snapshot),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="biliksantri-analytics.pdf"'},
    )


@router.get("/reports/files/{filename}")
async def download_generated_report(
    filename: str,
    current_user: Annotated[dict, Depends(require_role_bk)] = None
):
    for report in list_generated_reports():
        if report["filename"] == filename:
            return FileResponse(report["path"], media_type="application/pdf", filename=filename)
    raise HTTPException(status_code=404, detail="File laporan tidak ditemukan.")
