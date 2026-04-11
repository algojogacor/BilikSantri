import logging
import uuid
from datetime import datetime, timezone

from backend.config import settings
from backend.database import AuditAction, create_user, db, write_audit_log
from backend.services.encryption import encrypt_text
from backend.utils.jwt_handler import get_password_hash

logger = logging.getLogger(__name__)


async def ensure_bootstrap_admin() -> None:
    username = (settings.bootstrap_admin_username or "").strip()
    password = settings.bootstrap_admin_password or ""
    display_name = (settings.bootstrap_admin_display_name or "Admin Utama").strip() or "Admin Utama"

    if not username or not password:
        logger.info("Bootstrap admin dilewati: kredensial bootstrap belum diisi.")
        return

    if len(password) < 8:
        logger.warning("Bootstrap admin dilewati: password admin bootstrap minimal 8 karakter.")
        return

    existing_admin = await db.execute_one(
        "SELECT id, username FROM users WHERE role = 'admin' LIMIT 1"
    )
    if existing_admin:
        logger.info("Bootstrap admin dilewati: akun admin sudah tersedia.")
        return

    existing_username = await db.execute_one(
        "SELECT id FROM users WHERE username = ? LIMIT 1",
        [username],
    )
    if existing_username:
        logger.warning("Bootstrap admin dilewati: username bootstrap sudah dipakai oleh akun non-admin.")
        return

    user_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    await create_user(
        {
            "id": user_id,
            "username": username,
            "password_hash": get_password_hash(password),
            "role": "admin",
            "display_name": encrypt_text(display_name),
            "anonymous_id": str(uuid.uuid4()),
            "cohort_id": None,
            "class_or_room": None,
            "created_at": now,
        }
    )

    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": "SYSTEM",
            "action": AuditAction.CREATE_USER,
            "target_id": user_id,
            "meta": '{"source":"bootstrap_admin","role":"admin"}',
            "ip_address": None,
            "created_at": now,
        }
    )
    logger.warning(
        "Bootstrap admin dibuat. Username: %s. Segera login dan ganti password admin.",
        username,
    )
