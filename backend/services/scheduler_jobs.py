"""
scheduler_jobs.py — APScheduler Background Jobs
"""
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from backend.config import settings
from backend.database import get_users_pending_hard_delete
from backend.services.deletion_service import run_hard_delete_for_user
from backend.services.escalation import scan_and_create_escalations
from backend.services.report_generator import generate_and_store_weekly_report

logger = logging.getLogger("uvicorn")

scheduler = AsyncIOScheduler(timezone="Asia/Jakarta")


async def process_closed_chat_sessions():
    logger.debug("Daily context sync hook berjalan.")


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
