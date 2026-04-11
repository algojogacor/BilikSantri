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
from backend.database import (
    AuditAction,
    db,
    get_case_followup_by_session,
    list_due_case_followups,
    upsert_case_followup,
    write_audit_log,
)
from backend.models.bk import CaseFollowupUpdate, CaseStatusUpdate, InternalNoteCreate, InboxItem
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


def _priority_label(score: int) -> str:
    if score >= 75:
        return "critical"
    if score >= 45:
        return "high"
    if score >= 20:
        return "medium"
    return "normal"


def _format_priority_reason(reasons: list[str]) -> str | None:
    return ", ".join(reasons[:3]) if reasons else None


async def _compute_priority(session_row: dict, last_sender_role: str | None) -> tuple[int, str | None]:
    score = 0
    reasons: list[str] = []

    if session_row["status"] == "escalated":
        score += 55
        reasons.append("eskalasi aktif")

    escalation_row = await db.execute_one(
        """
        SELECT id
        FROM escalations
        WHERE user_id = ? AND status IN ('pending', 'in_progress')
        ORDER BY notified_at DESC
        LIMIT 1
        """,
        [session_row["user_id"]],
    )
    if escalation_row:
        score += 20
        reasons.append("red flag terbuka")

    latest_mood = await db.execute_one(
        """
        SELECT score
        FROM mood_logs
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        [session_row["user_id"]],
    )
    if latest_mood:
        mood_score = int(latest_mood["score"])
        if mood_score <= 2:
            score += 18
            reasons.append("mood terbaru rendah")
        elif mood_score == 3:
            score += 8
            reasons.append("mood perlu dipantau")

    if last_sender_role == "user":
        score += 15
        reasons.append("santri menunggu balasan")

    created_at = datetime.fromisoformat(session_row["created_at"])
    age_hours = (datetime.now(timezone.utc) - created_at).total_seconds() / 3600
    if session_row["status"] in {"active", "escalated"} and age_hours >= 24:
        score += 10
        reasons.append("sesi terbuka >24 jam")
    if session_row["status"] in {"active", "escalated"} and age_hours >= 72:
        score += 8
        reasons.append("sesi belum ditutup >72 jam")

    return min(score, 100), _format_priority_reason(reasons)


async def _resolve_alias(session_row: dict) -> str:
    alias = generate_alias(session_row["anonymous_id"])
    if int(session_row.get("identity_revealed") or 0):
        revealed_rows = await db.execute(
            "SELECT display_name FROM users WHERE id = ? LIMIT 1",
            [session_row["user_id"]],
        )
        if revealed_rows and revealed_rows[0].get("display_name"):
            try:
                alias = decrypt_text(revealed_rows[0]["display_name"]) or alias
            except Exception:
                pass
    return alias


@router.get("/inbox", response_model=List[InboxItem])
async def get_inbox_list(
    current_user: Annotated[dict, Depends(require_role_bk)]
):
    """
    List semua chat sessions untuk inbox BK.
    """
    rows = await db.execute(
        """
        SELECT s.id, s.user_id, s.session_type, s.status, s.created_at, s.closed_at, s.identity_revealed, u.anonymous_id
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
            "SELECT sender_role, content_encrypted FROM messages WHERE session_id = ? ORDER BY created_at DESC LIMIT 1",
            [row["id"]]
        )

        last_msg = None
        last_sender_role = None
        if msg_rows:
            last_sender_role = msg_rows[0]["sender_role"]
            last_msg = decrypt_text(msg_rows[0]["content_encrypted"])
            if last_msg and len(last_msg) > 50:
                last_msg = last_msg[:50] + "..."

        alias = await _resolve_alias(row)
        priority_score, priority_reason = await _compute_priority(row, last_sender_role)
        followup = await get_case_followup_by_session(row["id"])
        followup_summary = None
        if followup and followup.get("summary_encrypted"):
            try:
                followup_summary = decrypt_text(followup["summary_encrypted"])
            except Exception:
                followup_summary = None

        inbox.append(
            InboxItem(
                session_id=row["id"],
                anonymous_alias=alias,
                identity_revealed=bool(int(row.get("identity_revealed") or 0)),
                session_type=row["session_type"],
                status=row["status"],
                created_at=row["created_at"],
                closed_at=row.get("closed_at"),
                last_message=last_msg,
                priority_score=priority_score,
                priority_label=_priority_label(priority_score),
                priority_reason=priority_reason,
                needs_followup=bool(followup and followup.get("followup_state") not in (None, "none")),
                followup_state=followup.get("followup_state") if followup else None,
                followup_on=followup.get("followup_on") if followup else None,
                followup_summary=followup_summary,
            )
        )
    return sorted(inbox, key=lambda item: (item.priority_score, item.created_at), reverse=True)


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
    case_history = []
    if int(session.get("identity_revealed") or 0):
        user_rows = await db.execute("SELECT display_name FROM users WHERE id = ?", [santri_user_id])
        if user_rows and user_rows[0].get("display_name"):
            try:
                display_alias = decrypt_text(user_rows[0]["display_name"]) or display_alias
            except Exception:
                pass
        history_rows = await db.execute(
            """
            SELECT id, status, created_at, closed_at
            FROM chat_sessions
            WHERE user_id = ? AND session_type = 'human' AND id != ?
            ORDER BY created_at DESC
            LIMIT 8
            """,
            [santri_user_id, session_id],
        )
        for history in history_rows:
            last_rows = await db.execute(
                """
                SELECT content_encrypted
                FROM messages
                WHERE session_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                [history["id"]],
            )
            last_message = None
            if last_rows and last_rows[0].get("content_encrypted"):
                try:
                    last_message = decrypt_text(last_rows[0]["content_encrypted"])
                except Exception:
                    last_message = None
            case_history.append(
                {
                    "session_id": history["id"],
                    "status": history["status"],
                    "created_at": history["created_at"],
                    "closed_at": history.get("closed_at"),
                    "last_message": last_message[:100] + "..." if last_message and len(last_message) > 100 else last_message,
                }
            )

    followup = await get_case_followup_by_session(session_id)
    followup_payload = None
    if followup:
        followup_payload = {
            "followup_state": followup.get("followup_state"),
            "followup_on": followup.get("followup_on"),
            "summary": decrypt_text(followup["summary_encrypted"]) if followup.get("summary_encrypted") else "",
            "updated_at": followup.get("updated_at"),
        }

    return {
        "session_id": session["id"],
        "session_type": session["session_type"],
        "status": session["status"],
        "created_at": session["created_at"],
        "santri_alias": display_alias,
        "identity_revealed": bool(int(session.get("identity_revealed") or 0)),
        "context_ai": santri_context,
        "bk_notes": bk_notes,
        "followup": followup_payload,
        "case_history": case_history,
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


@router.put("/inbox/{session_id}/followup")
async def save_case_followup(
    session_id: str,
    payload: CaseFollowupUpdate,
    request: Request,
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    bk_user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    session = await db.execute_one(
        "SELECT id FROM chat_sessions WHERE id = ? AND session_type = 'human'",
        [session_id],
    )
    if not session:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan.")

    followup_state = payload.followup_state if payload.followup_state in {"none", "watch", "planned", "today"} else "watch"
    await upsert_case_followup(
        {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "followup_state": followup_state,
            "followup_on": payload.followup_on,
            "summary_encrypted": encrypt_text(payload.summary) if payload.summary else None,
            "created_at": now,
            "updated_at": now,
        }
    )

    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": bk_user_id,
            "action": AuditAction.MANAGE_CASE,
            "target_id": session_id,
            "meta": json.dumps(
                {
                    "type": "followup_plan",
                    "followup_state": followup_state,
                    "followup_on": payload.followup_on,
                }
            ),
            "ip_address": request.client.host if request.client else None,
            "created_at": now,
        }
    )
    return {"detail": "Rencana tindak lanjut diperbarui."}


@router.get("/followups/today")
async def get_today_followups(
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    rows = await list_due_case_followups(limit=12)
    items = []
    for row in rows:
        alias = await _resolve_alias(row)
        last_message_row = await db.execute_one(
            """
            SELECT content_encrypted
            FROM messages
            WHERE session_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            [row["session_id"]],
        )
        items.append(
            {
                "session_id": row["session_id"],
                "anonymous_alias": alias,
                "status": row["status"],
                "followup_state": row["followup_state"],
                "followup_on": row.get("followup_on"),
                "summary": decrypt_text(row["summary_encrypted"]) if row.get("summary_encrypted") else "",
                "last_message": decrypt_text(last_message_row["content_encrypted"])[:110] if last_message_row else None,
            }
        )
    return items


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
