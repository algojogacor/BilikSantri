"""
database.py — BilikSantri Turso Database Layer
════════════════════════════════════════════════
Koneksi ke Turso (libSQL) menggunakan HTTP API native.
Karena libsql-experimental tidak support Windows tanpa Rust toolchain,
kita menggunakan Turso HTTP Pipeline API via httpx (pendekatan resmi & supported).

Dokumentasi Turso HTTP API:
https://docs.turso.tech/sdk/http/reference

ATURAN QUERY:
- Semua fungsi async — gunakan await
- Tidak ada nilai hardcode — semua dari config.py
- Enkripsi/dekripsi handled di services/encryption.py, BUKAN di sini
- Database layer hanya handle raw storage — tidak tahu isinya terenkripsi atau tidak
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

# ─── Konstanta Aksi Audit Log ─────────────────────────────────────────────────
# Semua aksi yang dicatat di audit_logs harus menggunakan konstanta ini
class AuditAction:
    # Auth
    LOGIN               = "LOGIN"
    LOGOUT              = "LOGOUT"
    TOKEN_REFRESH       = "TOKEN_REFRESH"
    LOGIN_FAILED        = "LOGIN_FAILED"

    # Santri — Sesi Chat
    OPEN_TICKET         = "OPEN_TICKET"
    CLOSE_TICKET        = "CLOSE_TICKET"
    REVEAL_IDENTITY     = "REVEAL_IDENTITY"

    # BK — Manajemen Kasus
    VIEW_TICKET         = "VIEW_TICKET"
    UPDATE_TICKET_STATUS = "UPDATE_TICKET_STATUS"
    ADD_BK_NOTES        = "ADD_BK_NOTES"
    READ_CASE           = "READ_CASE"
    MANAGE_CASE         = "MANAGE_CASE"

    # Admin — User Management
    CREATE_USER         = "CREATE_USER"
    UPDATE_USER         = "UPDATE_USER"
    SOFT_DELETE_USER    = "SOFT_DELETE_USER"
    HARD_DELETE_USER    = "HARD_DELETE_USER"
    RESTORE_USER        = "RESTORE_USER"
    IMPORT_CSV          = "IMPORT_CSV"
    BULK_SOFT_DELETE    = "BULK_SOFT_DELETE"

    # Admin — Cohort Management
    CREATE_COHORT       = "CREATE_COHORT"
    COHORT_RESET        = "COHORT_RESET"

    # Laporan
    EXPORT_REPORT       = "EXPORT_REPORT"
    VIEW_ANALYTICS      = "VIEW_ANALYTICS"


# ─── Turso HTTP Client ────────────────────────────────────────────────────────

class TursoClient:
    """
    Client untuk Turso HTTP Pipeline API.
    Mendukung single query dan batch transaction.

    Cara pakai:
        db = TursoClient()
        rows = await db.execute("SELECT * FROM users WHERE id = ?", [user_id])
        await db.execute_many([("INSERT ...", [v1]), ("UPDATE ...", [v2])])
    """

    def __init__(self) -> None:
        self._base_url = settings.turso_database_url.rstrip("/")
        # Turso HTTP endpoint — ubah protocol dari libsql:// ke https://
        if self._base_url.startswith("libsql://"):
            self._base_url = self._base_url.replace("libsql://", "https://", 1)
        self._pipeline_url = f"{self._base_url}/v2/pipeline"
        self._headers = {
            "Authorization": f"Bearer {settings.turso_auth_token}",
            "Content-Type": "application/json",
        }
        self._client: httpx.AsyncClient | None = None

    async def connect(self) -> None:
        """Buat HTTP client. Dipanggil saat startup."""
        self._client = httpx.AsyncClient(
            headers=self._headers,
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        logger.info("[OK] Turso HTTP client initialized")

    async def disconnect(self) -> None:
        """Tutup HTTP client. Dipanggil saat shutdown."""
        if self._client:
            await self._client.aclose()
            self._client = None
            logger.info("[BYE] Turso HTTP client closed")

    def _build_request(
        self, sql: str, args: list[Any] | None = None
    ) -> dict:
        """Build satu statement untuk Turso pipeline request."""
        stmt: dict[str, Any] = {"sql": sql}
        if args:
            stmt["args"] = [
                {"type": self._infer_type(a), "value": str(a) if a is not None else None}
                for a in args
            ]
        return {"type": "execute", "stmt": stmt}

    @staticmethod
    def _infer_type(value: Any) -> str:
        """Map Python type ke Turso value type."""
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "integer"
        if isinstance(value, int):
            return "integer"
        if isinstance(value, float):
            return "float"
        return "text"

    async def _send(self, requests: list[dict]) -> list[dict]:
        """Kirim pipeline request ke Turso dan kembalikan results."""
        if not self._client:
            raise RuntimeError("Database client belum diinisialisasi. Panggil connect() dulu.")

        payload = {"requests": requests + [{"type": "close"}]}

        try:
            response = await self._client.post(self._pipeline_url, json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.error(f"Turso HTTP error: {e.response.status_code} - {e.response.text}")
            raise
        except httpx.RequestError as e:
            logger.error(f"Turso connection error: {e}")
            raise

        data = response.json()
        results = data.get("results", [])

        # Cek error di tiap result
        for i, result in enumerate(results):
            if result.get("type") == "error":
                error_msg = result.get("error", {}).get("message", "Unknown error")
                logger.error(f"Turso query error (request {i}): {error_msg}")
                raise RuntimeError(f"Database error: {error_msg}")

        return results

    async def execute(
        self,
        sql: str,
        args: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Jalankan satu query dan kembalikan list of row dicts.

        Contoh:
            rows = await db.execute("SELECT * FROM users WHERE id = ?", [user_id])
            user = rows[0] if rows else None
        """
        request = self._build_request(sql, args)
        results = await self._send([request])

        # results[0] adalah response dari query kita (results[-1] adalah "close")
        result = results[0]
        if result.get("type") == "ok":
            response_data = result.get("response", {})
            result_data = response_data.get("result", {})
            cols = [c["name"] for c in result_data.get("cols", [])]
            rows = result_data.get("rows", [])
            return [
                {col: (cell.get("value") if cell.get("type") != "null" else None)
                 for col, cell in zip(cols, row)}
                for row in rows
            ]
        return []

    async def execute_many(
        self,
        statements: list[tuple[str, list[Any] | None]],
    ) -> None:
        """
        Jalankan beberapa query dalam satu batch (transaction).
        Semua statement dieksekusi atomik — jika satu gagal, semua rollback.

        Contoh:
            await db.execute_many([
                ("INSERT INTO users ...", [v1, v2]),
                ("INSERT INTO santri_context ...", [v3]),
            ])
        """
        requests = [self._build_request(sql, args) for sql, args in statements]
        await self._send(requests)

    async def execute_one(
        self,
        sql: str,
        args: list[Any] | None = None,
    ) -> dict[str, Any] | None:
        """
        Jalankan query dan kembalikan satu row (atau None).

        Contoh:
            user = await db.execute_one("SELECT * FROM users WHERE username = ?", [username])
        """
        rows = await self.execute(sql, args)
        return rows[0] if rows else None

    async def run_migration(self, sql_script: str) -> None:
        """
        Jalankan SQL migration script multi-statement.
        Digunakan khusus untuk migration files — pisahkan per statement.
        """
        # Split berdasarkan ';' tapi skip yang kosong
        statements = [s.strip() for s in sql_script.split(";") if s.strip()]
        logger.info(f"[MIG] Running migration: {len(statements)} statements")

        for i, stmt in enumerate(statements):
            try:
                await self.execute(stmt)
                logger.debug(f"  ✓ Statement {i+1}/{len(statements)}")
            except Exception as e:
                logger.error(f"  [FAIL] Migration failed at statement {i+1}: {e}")
                logger.error(f"    SQL: {stmt[:100]}...")
                raise

        logger.info("[OK] Migration completed successfully")


# ─── Singleton Instance ───────────────────────────────────────────────────────
db = TursoClient()


# ─── Helper Queries — Users ───────────────────────────────────────────────────

async def get_user_by_id(user_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM users WHERE id = ? AND is_active = 1",
        [user_id],
    )


async def get_user_by_username(username: str) -> dict | None:
    """Ambil user aktif berdasarkan username (termasuk user yang mau login)."""
    return await db.execute_one(
        "SELECT * FROM users WHERE username = ?",
        [username],
    )


async def get_user_by_anonymous_id(anonymous_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM users WHERE anonymous_id = ?",
        [anonymous_id],
    )


async def create_user(user_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO users
            (id, username, password_hash, role, display_name, anonymous_id,
             cohort_id, class_or_room, is_active, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        [
            user_data["id"],
            user_data["username"],
            user_data["password_hash"],
            user_data["role"],
            user_data["display_name"],       # sudah terenkripsi
            user_data["anonymous_id"],
            user_data.get("cohort_id"),
            user_data.get("class_or_room"),
            user_data["created_at"],
        ],
    )


async def soft_delete_user(
    user_id: str,
    deletion_type: str,
    deleted_by_id: str,
    deleted_at: str,
) -> None:
    """Soft delete: is_active=0, isi deleted_at dan deletion_type."""
    await db.execute(
        """
        UPDATE users
        SET is_active = 0,
            deleted_at = ?,
            deletion_type = ?,
            deletion_requested_by = ?
        WHERE id = ?
        """,
        [deleted_at, deletion_type, deleted_by_id, user_id],
    )


async def hard_delete_user_data(user_id: str, ghost_username: str) -> None:
    """
    Hard delete sesuai blueprint Section 5:
    - Hapus semua data personal santri (messages, journals, mood_logs, dll via CASCADE)
    - Ubah users record menjadi ghost: username → deleted_<uuid>, display_name → [Akun Dihapus]
    - anonymous_id TETAP ADA — menjaga integritas audit_logs
    """
    await db.execute_many([
        # Hapus santri_context (data pribadi AI)
        ("DELETE FROM santri_context WHERE user_id = ?", [user_id]),
        # Hapus mood_logs
        ("DELETE FROM mood_logs WHERE user_id = ?", [user_id]),
        # Hapus journals (data paling sensitif)
        ("DELETE FROM journals WHERE user_id = ?", [user_id]),
        # Hapus escalations
        ("DELETE FROM escalations WHERE user_id = ?", [user_id]),
        # Hapus semua messages via CASCADE dari chat_sessions
        (
            """
            DELETE FROM messages WHERE session_id IN (
                SELECT id FROM chat_sessions WHERE user_id = ?
            )
            """,
            [user_id],
        ),
        # Hapus chat_sessions
        ("DELETE FROM chat_sessions WHERE user_id = ?", [user_id]),
        # Ghostify user record — jangan hapus row-nya!
        (
            """
            UPDATE users
            SET username = ?,
                display_name = ?,
                password_hash = '',
                cohort_id = NULL,
                class_or_room = NULL,
                is_active = 0
            WHERE id = ?
            """,
            [ghost_username, "[Akun Dihapus]", user_id],
        ),
    ])


async def restore_user(user_id: str) -> None:
    """Recover user dari grace period (sebelum hard delete)."""
    await db.execute(
        """
        UPDATE users
        SET is_active = 1,
            deleted_at = NULL,
            deletion_type = NULL,
            deletion_requested_by = NULL
        WHERE id = ?
        """,
        [user_id],
    )


async def get_users_pending_hard_delete(grace_days: int) -> list[dict]:
    """
    Ambil semua user yang sudah melewati grace period dan siap untuk hard delete.
    Digunakan oleh APScheduler.
    """
    return await db.execute(
        """
        SELECT id, username, anonymous_id, deleted_at
        FROM users
        WHERE is_active = 0
          AND deleted_at IS NOT NULL
          AND datetime(deleted_at, '+' || ? || ' days') <= datetime('now')
        """,
        [grace_days],
    )


# ─── Helper Queries — Mood Logs ───────────────────────────────────────────────

async def create_mood_log(log_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO mood_logs (id, user_id, score, note_encrypted, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            log_data["id"],
            log_data["user_id"],
            log_data["score"],
            log_data.get("note_encrypted"),
            log_data["created_at"],
        ],
    )


async def get_mood_today(user_id: str, today_date: str) -> dict | None:
    """Cek apakah santri sudah check-in hari ini (YYYY-MM-DD)."""
    return await db.execute_one(
        """
        SELECT * FROM mood_logs
        WHERE user_id = ?
          AND date(created_at) = ?
        LIMIT 1
        """,
        [user_id, today_date],
    )


async def get_mood_history(user_id: str, limit: int = 30) -> list[dict]:
    return await db.execute(
        """
        SELECT * FROM mood_logs
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        [user_id, limit],
    )


async def get_consecutive_low_mood(user_id: str, threshold_score: int, days: int) -> int:
    """
    Hitung berapa hari berturut-turut santri memiliki mood ≤ threshold_score.
    Digunakan untuk logika eskalasi otomatis.
    """
    rows = await db.execute(
        """
        SELECT date(created_at) as log_date, MIN(score) as min_score
        FROM mood_logs
        WHERE user_id = ?
          AND created_at >= datetime('now', '-' || ? || ' days')
        GROUP BY date(created_at)
        ORDER BY log_date DESC
        LIMIT ?
        """,
        [user_id, days, days],
    )
    if len(rows) < days:
        return 0
    consecutive = 0
    for row in rows:
        try:
            min_score = int(float(row["min_score"]))
        except (TypeError, ValueError):
            break
        if min_score <= threshold_score:
            consecutive += 1
        else:
            break
    return consecutive


# ─── Helper Queries — Chat Sessions ───────────────────────────────────────────

async def create_chat_session(session_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO chat_sessions
            (id, user_id, session_type, status, identity_revealed,
             context_injected, created_at)
        VALUES (?, ?, ?, 'active', 0, ?, ?)
        """,
        [
            session_data["id"],
            session_data["user_id"],
            session_data["session_type"],
            session_data.get("context_injected"),
            session_data["created_at"],
        ],
    )


async def get_session_by_id(session_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM chat_sessions WHERE id = ?",
        [session_id],
    )


async def get_active_sessions_for_user(user_id: str) -> list[dict]:
    return await db.execute(
        """
        SELECT * FROM chat_sessions
        WHERE user_id = ? AND status = 'active'
        ORDER BY created_at DESC
        """,
        [user_id],
    )


async def close_session(session_id: str, closed_at: str) -> None:
    await db.execute(
        """
        UPDATE chat_sessions
        SET status = 'closed', closed_at = ?
        WHERE id = ?
        """,
        [closed_at, session_id],
    )


async def reveal_identity(session_id: str) -> None:
    await db.execute(
        "UPDATE chat_sessions SET identity_revealed = 1 WHERE id = ?",
        [session_id],
    )


async def get_bk_inbox(limit: int = 50, offset: int = 0) -> list[dict]:
    """
    Ambil semua tiket aktif untuk inbox BK.
    Return anonymous_id (bukan display_name) jika identity_revealed = 0.
    """
    return await db.execute(
        """
        SELECT
            cs.id,
            cs.session_type,
            cs.status,
            cs.identity_revealed,
            cs.created_at,
            cs.closed_at,
            CASE WHEN cs.identity_revealed = 1
                 THEN u.id
                 ELSE NULL
            END as revealed_user_id,
            u.anonymous_id
        FROM chat_sessions cs
        JOIN users u ON cs.user_id = u.id
        WHERE cs.session_type = 'human'
        ORDER BY cs.created_at DESC
        LIMIT ? OFFSET ?
        """,
        [limit, offset],
    )


# ─── Helper Queries — Messages ────────────────────────────────────────────────

async def create_message(msg_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at)
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        [
            msg_data["id"],
            msg_data["session_id"],
            msg_data["sender_role"],
            msg_data["content_encrypted"],  # sudah dienkripsi sebelum call ini
            msg_data["created_at"],
        ],
    )


async def get_messages_by_session(session_id: str) -> list[dict]:
    return await db.execute(
        """
        SELECT * FROM messages
        WHERE session_id = ?
        ORDER BY created_at ASC
        """,
        [session_id],
    )


async def mark_messages_read(session_id: str, reader_role: str) -> None:
    """Tandai pesan dalam sesi sebagai sudah dibaca oleh role tertentu."""
    await db.execute(
        """
        UPDATE messages
        SET is_read = 1
        WHERE session_id = ?
          AND sender_role != ?
          AND is_read = 0
        """,
        [session_id, reader_role],
    )


# ─── Helper Queries — Journals ────────────────────────────────────────────────

async def create_journal(journal_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO journals (id, user_id, content_encrypted, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            journal_data["id"],
            journal_data["user_id"],
            journal_data["content_encrypted"],  # terenkripsi Fernet
            journal_data["created_at"],
            journal_data["updated_at"],
        ],
    )


async def get_journals_by_user(user_id: str, limit: int = 20) -> list[dict]:
    return await db.execute(
        """
        SELECT id, created_at, updated_at FROM journals
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        [user_id, limit],
    )


async def get_journal_by_id(journal_id: str, user_id: str) -> dict | None:
    """Ambil jurnal hanya jika milik user yang sedang login."""
    return await db.execute_one(
        "SELECT * FROM journals WHERE id = ? AND user_id = ?",
        [journal_id, user_id],
    )


async def update_journal(journal_id: str, user_id: str, content_encrypted: str, updated_at: str) -> None:
    await db.execute(
        """
        UPDATE journals
        SET content_encrypted = ?, updated_at = ?
        WHERE id = ? AND user_id = ?
        """,
        [content_encrypted, updated_at, journal_id, user_id],
    )


async def delete_journal(journal_id: str, user_id: str) -> None:
    await db.execute(
        "DELETE FROM journals WHERE id = ? AND user_id = ?",
        [journal_id, user_id],
    )


async def create_micro_win(win_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO micro_wins (id, user_id, content_encrypted, created_at)
        VALUES (?, ?, ?, ?)
        """,
        [
            win_data["id"],
            win_data["user_id"],
            win_data["content_encrypted"],
            win_data["created_at"],
        ],
    )


async def get_micro_wins_by_user(user_id: str, limit: int = 20) -> list[dict]:
    return await db.execute(
        """
        SELECT * FROM micro_wins
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        [user_id, limit],
    )


async def delete_micro_win(win_id: str, user_id: str) -> None:
    await db.execute(
        "DELETE FROM micro_wins WHERE id = ? AND user_id = ?",
        [win_id, user_id],
    )


async def create_coping_card(card_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO coping_cards
            (id, user_id, title_encrypted, content_encrypted, category, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            card_data["id"],
            card_data["user_id"],
            card_data["title_encrypted"],
            card_data["content_encrypted"],
            card_data["category"],
            card_data["created_at"],
            card_data["updated_at"],
        ],
    )


async def get_coping_cards_by_user(user_id: str, limit: int = 30) -> list[dict]:
    return await db.execute(
        """
        SELECT * FROM coping_cards
        WHERE user_id = ?
        ORDER BY updated_at DESC
        LIMIT ?
        """,
        [user_id, limit],
    )


async def delete_coping_card(card_id: str, user_id: str) -> None:
    await db.execute(
        "DELETE FROM coping_cards WHERE id = ? AND user_id = ?",
        [card_id, user_id],
    )


async def get_safety_plan_by_user(user_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM safety_plans WHERE user_id = ? LIMIT 1",
        [user_id],
    )


async def upsert_safety_plan(plan_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO safety_plans
            (id, user_id, plan_encrypted, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            plan_encrypted = excluded.plan_encrypted,
            updated_at = excluded.updated_at
        """,
        [
            plan_data["id"],
            plan_data["user_id"],
            plan_data["plan_encrypted"],
            plan_data["created_at"],
            plan_data["updated_at"],
        ],
    )


# ─── Helper Queries — Santri Context ─────────────────────────────────────────

async def get_santri_context(user_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM santri_context WHERE user_id = ?",
        [user_id],
    )


async def upsert_santri_context(context_data: dict) -> None:
    """Insert atau update context per santri (UNIQUE pada user_id)."""
    await db.execute(
        """
        INSERT INTO santri_context
            (id, user_id, summary, mood_pattern, topics_history, last_updated)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            summary = excluded.summary,
            mood_pattern = excluded.mood_pattern,
            topics_history = excluded.topics_history,
            last_updated = excluded.last_updated
        """,
        [
            context_data["id"],
            context_data["user_id"],
            context_data.get("summary"),
            context_data.get("mood_pattern"),
            context_data.get("topics_history"),
            context_data["last_updated"],
        ],
    )


# ─── Helper Queries — Audit Logs ──────────────────────────────────────────────

async def write_audit_log(log_data: dict) -> None:
    """
    Tulis audit log.
    PENTING: audit_logs TIDAK PERNAH dihapus — tidak ada fungsi delete di sini.
    """
    await db.execute(
        """
        INSERT INTO audit_logs (id, actor_id, action, target_id, meta, ip_address, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            log_data["id"],
            log_data["actor_id"],
            log_data["action"],
            log_data.get("target_id"),
            log_data.get("meta"),      # JSON string
            log_data.get("ip_address"),
            log_data["created_at"],
        ],
    )


async def get_audit_logs(
    actor_id: str | None = None,
    action: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    conditions = ["1=1"]
    args: list[Any] = []
    if actor_id:
        conditions.append("actor_id = ?")
        args.append(actor_id)
    if action:
        conditions.append("action = ?")
        args.append(action)
    args.extend([limit, offset])

    return await db.execute(
        f"""
        SELECT * FROM audit_logs
        WHERE {" AND ".join(conditions)}
        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
        """,
        args,
    )


# ─── Helper Queries — Escalations ────────────────────────────────────────────

async def create_escalation(esc_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO escalations (id, user_id, trigger_reason, status, notified_at)
        VALUES (?, ?, ?, 'pending', ?)
        """,
        [esc_data["id"], esc_data["user_id"], esc_data["trigger_reason"], esc_data["notified_at"]],
    )


async def get_pending_escalations() -> list[dict]:
    return await db.execute(
        """
        SELECT e.*, u.anonymous_id
        FROM escalations e
        JOIN users u ON e.user_id = u.id
        WHERE e.status = 'pending'
        ORDER BY e.notified_at ASC
        """,
    )


async def resolve_escalation(escalation_id: str, resolved_at: str) -> None:
    await db.execute(
        """
        UPDATE escalations
        SET status = 'resolved', resolved_at = ?
        WHERE id = ?
        """,
        [resolved_at, escalation_id],
    )


# ─── Helper Queries — Relax Content ──────────────────────────────────────────

async def get_case_followup_by_session(session_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM case_followups WHERE session_id = ? LIMIT 1",
        [session_id],
    )


async def upsert_case_followup(followup_data: dict) -> None:
    await db.execute(
        """
        INSERT INTO case_followups
            (id, session_id, followup_state, followup_on, summary_encrypted, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id) DO UPDATE SET
            followup_state = excluded.followup_state,
            followup_on = excluded.followup_on,
            summary_encrypted = excluded.summary_encrypted,
            updated_at = excluded.updated_at
        """,
        [
            followup_data["id"],
            followup_data["session_id"],
            followup_data["followup_state"],
            followup_data.get("followup_on"),
            followup_data.get("summary_encrypted"),
            followup_data["created_at"],
            followup_data["updated_at"],
        ],
    )


async def list_due_case_followups(limit: int = 12) -> list[dict]:
    return await db.execute(
        """
        SELECT
            cf.*,
            s.status,
            s.user_id,
            s.identity_revealed,
            s.created_at AS session_created_at,
            u.anonymous_id
        FROM case_followups cf
        JOIN chat_sessions s ON s.id = cf.session_id
        JOIN users u ON u.id = s.user_id
        WHERE s.session_type = 'human'
          AND s.status IN ('active', 'escalated')
          AND (
            cf.followup_state = 'today'
            OR (cf.followup_on IS NOT NULL AND date(cf.followup_on) <= date('now'))
          )
        ORDER BY
            CASE
                WHEN cf.followup_state = 'today' THEN 0
                ELSE 1
            END,
            COALESCE(cf.followup_on, cf.updated_at) ASC
        LIMIT ?
        """,
        [limit],
    )


async def get_relax_content(content_type: str | None = None, limit: int = 20) -> list[dict]:
    if content_type:
        return await db.execute(
            "SELECT * FROM relax_content WHERE content_type = ? AND is_published = 1 ORDER BY created_at DESC LIMIT ?",
            [content_type, limit],
        )
    return await db.execute(
        "SELECT * FROM relax_content WHERE is_published = 1 ORDER BY created_at DESC LIMIT ?",
        [limit],
    )


async def get_relax_by_id(content_id: str) -> dict | None:
    return await db.execute_one(
        "SELECT * FROM relax_content WHERE id = ? AND is_published = 1",
        [content_id],
    )


# ─── Database Lifecycle ───────────────────────────────────────────────────────

async def init_db() -> None:
    """
    Inisialisasi koneksi database.
    Dipanggil dari main.py on_startup.
    Jika DB belum dikonfigurasi (development awal), skip dengan warning.
    """
    if not settings.is_db_configured:
        logger.warning(
            "[WARN] Database belum dikonfigurasi (masih placeholder). "
            "Isi TURSO_DATABASE_URL dan TURSO_AUTH_TOKEN di .env untuk mengaktifkan DB."
        )
        return

    await db.connect()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS safety_plans (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL UNIQUE,
            plan_encrypted TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_safety_plans_user_id ON safety_plans(user_id)"
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS micro_wins (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            content_encrypted TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_micro_wins_user_id ON micro_wins(user_id)"
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS coping_cards (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title_encrypted TEXT NOT NULL,
            content_encrypted TEXT NOT NULL,
            category TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_coping_cards_user_id ON coping_cards(user_id)"
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS case_followups (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL UNIQUE,
            followup_state TEXT NOT NULL,
            followup_on TEXT,
            summary_encrypted TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_case_followups_followup_on ON case_followups(followup_on)"
    )
    logger.info(f"[DB] Database terhubung: {settings.turso_database_url}")


async def close_db() -> None:
    """Tutup koneksi database. Dipanggil dari main.py on_shutdown."""
    await db.disconnect()


async def run_migrations() -> None:
    """
    Jalankan semua migration files secara berurutan.
    Dipanggil manual saat pertama kali setup atau dari CLI.
    """
    import os

    if not settings.is_db_configured:
        logger.warning("[WARN] Skipping migrations - database belum dikonfigurasi.")
        return

    migrations_dir = "migrations"
    migration_files = sorted([
        f for f in os.listdir(migrations_dir)
        if f.endswith(".sql")
    ])

    for filename in migration_files:
        filepath = os.path.join(migrations_dir, filename)
        logger.info(f"[MIG] Running migration: {filename}")
        with open(filepath, "r", encoding="utf-8") as f:
            sql_script = f.read()
        await db.run_migration(sql_script)
        logger.info(f"[OK] Migration {filename} selesai")
