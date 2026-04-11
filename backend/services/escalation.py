import json
import logging
import smtplib
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage

from backend.config import settings
from backend.database import (
    AuditAction,
    create_chat_session,
    create_escalation,
    create_message,
    db,
    get_consecutive_low_mood,
    write_audit_log,
)
from backend.services.encryption import encrypt_text

logger = logging.getLogger("uvicorn")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def maybe_send_email(subject: str, body: str) -> None:
    if not settings.email_alert_enabled:
        return
    if not settings.smtp_host or not settings.alert_recipient_email:
        logger.warning("Email alert diaktifkan tetapi SMTP/recipient belum lengkap.")
        return

    try:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = settings.smtp_user or "noreply@biliksantri.local"
        message["To"] = settings.alert_recipient_email
        message.set_content(body)

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(message)
    except Exception as exc:
        logger.warning("Gagal mengirim email alert: %s", exc)


async def ensure_escalation_ticket_for_user(user_id: str, trigger_reason: str) -> str:
    existing = await db.execute(
        """
        SELECT id FROM chat_sessions
        WHERE user_id = ? AND session_type = 'human' AND status = 'escalated'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        [user_id],
    )
    if existing:
        return existing[0]["id"]

    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    await create_chat_session(
        {
            "id": session_id,
            "user_id": user_id,
            "session_type": "human",
            "context_injected": trigger_reason,
            "created_at": now,
        }
    )
    await db.execute(
        "UPDATE chat_sessions SET status = 'escalated' WHERE id = ?",
        [session_id],
    )
    await create_message(
        {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "sender_role": "ai",
            "content_encrypted": encrypt_text(
                f"[SISTEM] Eskalasi otomatis dibuat: {trigger_reason}. Mohon {settings.counselor_label} meninjau kondisi ini."
            ),
            "created_at": now,
        }
    )
    return session_id


async def scan_and_create_escalations() -> list[dict]:
    if not settings.feature_escalation:
        return []

    santri_rows = await db.execute(
        "SELECT id, anonymous_id FROM users WHERE role = 'santri' AND is_active = 1"
    )
    created: list[dict] = []
    for santri in santri_rows:
        streak = await get_consecutive_low_mood(
            santri["id"],
            threshold_score=settings.escalation_mood_score,
            days=settings.escalation_threshold_days,
        )
        if streak < settings.escalation_threshold_days:
            continue

        existing = await db.execute(
            """
            SELECT id FROM escalations
            WHERE user_id = ? AND status IN ('pending', 'in_progress')
            ORDER BY notified_at DESC
            LIMIT 1
            """,
            [santri["id"]],
        )
        if existing:
            continue

        now = utc_now_iso()
        reason = (
            f"Mood <= {settings.escalation_mood_score} selama "
            f"{settings.escalation_threshold_days} hari berturut-turut"
        )
        esc_id = str(uuid.uuid4())
        await create_escalation(
            {
                "id": esc_id,
                "user_id": santri["id"],
                "trigger_reason": reason,
                "notified_at": now,
            }
        )
        ticket_id = await ensure_escalation_ticket_for_user(santri["id"], reason)
        await write_audit_log(
            {
                "id": str(uuid.uuid4()),
                "actor_id": "SYSTEM",
                "action": AuditAction.MANAGE_CASE,
                "target_id": ticket_id,
                "meta": json.dumps(
                    {
                        "type": "auto_escalation",
                        "escalation_id": esc_id,
                        "reason": reason,
                        "anonymous_id": santri["anonymous_id"],
                    }
                ),
                "ip_address": None,
                "created_at": now,
            }
        )
        maybe_send_email(
            subject=f"[{settings.app_name}] Red Flag Alert Baru",
            body=(
                f"Terdapat eskalasi otomatis baru untuk {santri['anonymous_id']}.\n"
                f"Alasan: {reason}\n"
                f"Waktu: {now}\n"
            ),
        )
        created.append(
            {
                "escalation_id": esc_id,
                "ticket_id": ticket_id,
                "anonymous_id": santri["anonymous_id"],
                "reason": reason,
            }
        )

    return created
