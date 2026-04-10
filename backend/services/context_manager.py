"""
context_manager.py — Inject & Update Santri Context
═══════════════════════════════════════════════════
Mengelola konteks memori AI per santri.
db.execute() mengembalikan list[dict], bukan dict dengan key "results".
Kolom sesuai schema: summary, mood_pattern, topics_history, last_updated.
"""
import uuid
from datetime import datetime, timezone
from backend.database import db
from backend.services.encryption import encrypt_text, decrypt_text


async def get_santri_context(user_id: str) -> str:
    """Read and decrypt context for prompt injection."""
    rows = await db.execute(
        "SELECT summary FROM santri_context WHERE user_id = ?",
        [user_id]
    )
    if rows:
        encrypted_summary = rows[0].get("summary")
        if encrypted_summary:
            decrypted = decrypt_text(encrypted_summary)
            if decrypted:
                return decrypted
    return "Belum ada riwayat informasi untuk santri ini."


async def update_santri_context(user_id: str, new_info: str) -> None:
    """Update summary context setelah chat ditutup."""
    now = datetime.now(timezone.utc).isoformat()
    encrypted_info = encrypt_text(new_info)

    # Cek apakah sudah ada record
    rows = await db.execute(
        "SELECT id FROM santri_context WHERE user_id = ?",
        [user_id]
    )

    if rows:
        # Update existing
        await db.execute(
            """
            UPDATE santri_context
            SET summary = ?, last_updated = ?
            WHERE user_id = ?
            """,
            [encrypted_info, now, user_id]
        )
    else:
        # Insert new
        await db.execute(
            """
            INSERT INTO santri_context (id, user_id, summary, last_updated)
            VALUES (?, ?, ?, ?)
            """,
            [str(uuid.uuid4()), user_id, encrypted_info, now]
        )
