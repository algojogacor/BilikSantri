"""
scheduler_jobs.py — APScheduler Background Jobs
"""
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from backend.config import settings
from backend.database import db, get_users_pending_hard_delete
from backend.services.deletion_service import run_hard_delete_for_user
from backend.services.escalation import scan_and_create_escalations
from backend.services.ai_counselor import summarize_chat
from backend.services.context_manager import get_santri_context, update_santri_context
from backend.services.encryption import decrypt_text
from backend.services.report_generator import generate_and_store_weekly_report

logger = logging.getLogger("uvicorn")

scheduler = AsyncIOScheduler(timezone="Asia/Jakarta")


async def process_closed_chat_sessions():
    rows = await db.execute(
        """
        SELECT
            u.id AS user_id,
            sc.last_updated,
            MAX(cs.closed_at) AS latest_closed_at
        FROM users u
        LEFT JOIN santri_context sc ON sc.user_id = u.id
        LEFT JOIN chat_sessions cs
            ON cs.user_id = u.id
           AND cs.session_type = 'ai'
           AND cs.status = 'closed'
           AND cs.closed_at IS NOT NULL
        WHERE u.role = 'santri' AND u.is_active = 1
        GROUP BY u.id, sc.last_updated
        HAVING latest_closed_at IS NOT NULL
           AND (sc.last_updated IS NULL OR datetime(latest_closed_at) > datetime(sc.last_updated))
        """
    )

    for row in rows:
        user_id = row["user_id"]
        session_rows = await db.execute(
            """
            SELECT id
            FROM chat_sessions
            WHERE user_id = ? AND session_type = 'ai' AND status = 'closed' AND closed_at IS NOT NULL
              AND datetime(closed_at) > datetime(COALESCE(?, '1970-01-01T00:00:00+00:00'))
            ORDER BY closed_at ASC
            """,
            [user_id, row.get("last_updated")],
        )
        if not session_rows:
            continue

        transcripts: list[str] = []
        for session in session_rows:
            messages = await db.execute(
                """
                SELECT sender_role, content_encrypted
                FROM messages
                WHERE session_id = ?
                ORDER BY created_at ASC
                """,
                [session["id"]],
            )
            for message in messages:
                content = decrypt_text(message["content_encrypted"]) or ""
                if not content.strip():
                    continue
                role = "Santri" if message["sender_role"] == "user" else "Konselor"
                transcripts.append(f"{role}: {content}")

        if not transcripts:
            continue

        current_context = await get_santri_context(user_id)
        try:
            summary = await summarize_chat("\n".join(transcripts), current_context)
            await update_santri_context(user_id, summary)
        except Exception as exc:
            logger.warning("Daily context sync gagal untuk %s: %s", user_id, exc)


async def run_pending_hard_deletes():
    pending_users = await get_users_pending_hard_delete(settings.soft_delete_grace_period_days)
    for user in pending_users:
        try:
            await run_hard_delete_for_user(user["id"])
        except Exception as exc:
            logger.warning("Hard delete gagal untuk %s: %s", user["id"], exc)


async def run_weekly_report_job():
    if not settings.weekly_report_enabled:
        return
    try:
        await generate_and_store_weekly_report(actor_id="SYSTEM")
    except Exception as exc:
        logger.warning("Weekly report job gagal: %s", exc)


def start_scheduler():
    if scheduler.running:
        return

    scheduler.add_job(
        scan_and_create_escalations,
        "interval",
        minutes=30,
        id="scan_escalations",
        replace_existing=True,
    )
    scheduler.add_job(
        run_pending_hard_deletes,
        CronTrigger(hour=1, minute=10),
        id="hard_delete_queue",
        replace_existing=True,
    )
    scheduler.add_job(
        run_weekly_report_job,
        CronTrigger(day_of_week=settings.weekly_report_day[:3], hour=22, minute=30),
        id="weekly_report_job",
        replace_existing=True,
    )
    if settings.ai_context_update_trigger == "daily":
        scheduler.add_job(
            process_closed_chat_sessions,
            CronTrigger(hour=0, minute=30),
            id="daily_context_sync",
            replace_existing=True,
        )

    scheduler.start()
    logger.info("APScheduler berjalan di background.")


def shutdown_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
