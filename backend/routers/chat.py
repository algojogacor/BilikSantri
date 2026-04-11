"""
chat.py — Router untuk Bilik Curhat (Group 5 & 6)
═════════════════════════════════════════════════
FIXED: Semua pemanggilan db.execute() sekarang memakai return type list[dict].
FIXED: Column names diselaraskan dengan schema DB (session_type, sender_role).
FIXED: sender_role values sesuai CHECK constraint: 'user', 'ai', 'bk'.
"""
import uuid
import logging
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, WebSocket, WebSocketDisconnect

from backend.config import settings
from backend.dependencies import require_daily_checkin, get_current_user_ws, get_current_user
from backend.database import AuditAction, db, write_audit_log
from backend.models.chat import ChatMessageRequest, ChatSessionResponse, ChatMessageResponse
from backend.services.encryption import encrypt_text, decrypt_text
from backend.services.context_manager import get_santri_context, update_santri_context
from backend.services.ai_counselor import generate_reply, summarize_chat
from backend.services.anonymizer import generate_alias

logger = logging.getLogger("uvicorn")

router = APIRouter(prefix="/api/chat", tags=["Chat"])


def _serialize_messages(msg_rows: list[dict]) -> list[ChatMessageResponse]:
    messages: list[ChatMessageResponse] = []
    for m in msg_rows:
        messages.append(
            ChatMessageResponse(
                id=m["id"],
                sender=m["sender_role"],
                content=decrypt_text(m["content_encrypted"]),
                created_at=m["created_at"],
            )
        )
    return messages


async def _get_open_escalation_reason(user_id: str) -> str | None:
    row = await db.execute_one(
        """
        SELECT trigger_reason
        FROM escalations
        WHERE user_id = ? AND status IN ('pending', 'in_progress')
        ORDER BY notified_at DESC
        LIMIT 1
        """,
        [user_id],
    )
    return row["trigger_reason"] if row else None


def _build_ai_opening_message(user_context: str, escalation_reason: str | None) -> str:
    if escalation_reason:
        return (
            "Assalamualaikum, aku siap menemanimu pelan-pelan hari ini. "
            "Beberapa hari terakhir tampaknya cukup berat. "
            "Kalau kamu bersedia, ceritakan bagian yang paling menekan untukmu sekarang."
        )

    if user_context and user_context != "Belum ada riwayat informasi untuk santri ini.":
        return (
            "Assalamualaikum, senang bisa menemanimu lagi. "
            "Aku masih ingat garis besar ceritamu, jadi kita tidak perlu mulai dari nol. "
            "Apa yang paling ingin kamu bahas hari ini?"
        )

    return (
        "Assalamualaikum, aku hadir untuk mendengarkanmu dengan tenang dan tanpa menghakimi. "
        "Kamu boleh mulai dari hal yang paling terasa di hati hari ini."
    )


@router.post("/session", response_model=ChatSessionResponse)
async def create_or_get_session(
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    Cek apakah ada sesi AI aktif. Jika tidak, buat sesi baru.
    """
    user_id = current_user["id"]

    # Cari sesi 'active' untuk user & ai
    rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE user_id = ? AND session_type = 'ai' AND status = 'active'",
        [user_id]
    )

    if rows:
        session = rows[0]
        # Ambil pesan dalam sesi ini
        msg_rows = await db.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC",
            [session["id"]]
        )

        return ChatSessionResponse(
            id=session["id"],
            session_type=session["session_type"],
            status=session["status"],
            created_at=session["created_at"],
            closed_at=session.get("closed_at"),
            messages=_serialize_messages(msg_rows),
        )

    # Buat sesi baru
    sess_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    # Ambil context untuk diinjeksi
    context_text = await get_santri_context(user_id)
    escalation_reason = await _get_open_escalation_reason(user_id)
    if escalation_reason:
        context_text = (
            f"{context_text}\n\n"
            f"[Catatan sistem: santri sedang berada dalam perhatian khusus karena {escalation_reason}. "
            "Awali percakapan dengan lebih proaktif, lembut, dan arahkan ke dukungan manusia bila perlu.]"
        )

    await db.execute(
        """
        INSERT INTO chat_sessions (id, user_id, session_type, status, identity_revealed, context_injected, created_at)
        VALUES (?, ?, 'ai', 'active', 0, ?, ?)
        """,
        [sess_id, user_id, context_text, now]
    )

    opening_message = _build_ai_opening_message(context_text, escalation_reason)
    await db.execute(
        """
        INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at)
        VALUES (?, ?, 'ai', ?, 0, ?)
        """,
        [str(uuid.uuid4()), sess_id, encrypt_text(opening_message), now]
    )

    msg_rows = await db.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [sess_id]
    )

    return ChatSessionResponse(
        id=sess_id,
        session_type="ai",
        status="active",
        created_at=now,
        closed_at=None,
        messages=_serialize_messages(msg_rows)
    )


@router.post("/session/human", response_model=ChatSessionResponse)
async def create_or_get_human_session(
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    user_id = current_user["id"]
    rows = await db.execute(
        """
        SELECT * FROM chat_sessions
        WHERE user_id = ? AND session_type = 'human' AND status IN ('active', 'escalated')
        ORDER BY created_at DESC
        LIMIT 1
        """,
        [user_id],
    )
    if rows:
        session = rows[0]
        msg_rows = await db.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC",
            [session["id"]],
        )
        return ChatSessionResponse(
            id=session["id"],
            session_type=session["session_type"],
            status=session["status"],
            created_at=session["created_at"],
            closed_at=session.get("closed_at"),
            messages=_serialize_messages(msg_rows),
        )

    now = datetime.now(timezone.utc).isoformat()
    session_id = str(uuid.uuid4())
    await db.execute(
        """
        INSERT INTO chat_sessions (id, user_id, session_type, status, identity_revealed, context_injected, created_at)
        VALUES (?, ?, 'human', 'active', 0, ?, ?)
        """,
        [session_id, user_id, "Santri memulai percakapan anonim dengan Guru BK.", now],
    )
    await db.execute(
        """
        INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at)
        VALUES (?, ?, 'ai', ?, 0, ?)
        """,
        [
            str(uuid.uuid4()),
            session_id,
            encrypt_text("[SISTEM] Tiket anonim dibuat. Guru BK akan membalas dari ruang konselor."),
            now,
        ],
    )
    msg_rows = await db.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id],
    )
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": user_id,
            "action": AuditAction.OPEN_TICKET,
            "target_id": session_id,
            "meta": '{"session_type":"human"}',
            "ip_address": None,
            "created_at": now,
        }
    )
    return ChatSessionResponse(
        id=session_id,
        session_type="human",
        status="active",
        created_at=now,
        closed_at=None,
        messages=_serialize_messages(msg_rows),
    )


@router.get("/sessions")
async def list_current_user_sessions(
    current_user: Annotated[dict, Depends(get_current_user)],
    session_type: str | None = None,
):
    conditions = ["user_id = ?"]
    args: list[str] = [current_user["id"]]
    if session_type in {"ai", "human"}:
        conditions.append("session_type = ?")
        args.append(session_type)

    rows = await db.execute(
        f"""
        SELECT * FROM chat_sessions
        WHERE {" AND ".join(conditions)}
        ORDER BY created_at DESC
        """,
        args,
    )

    result = []
    for row in rows:
        last_msg = await db.execute(
            """
            SELECT sender_role, content_encrypted, created_at
            FROM messages WHERE session_id = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            [row["id"]],
        )
        result.append(
            {
                "id": row["id"],
                "session_type": row["session_type"],
                "status": row["status"],
                "created_at": row["created_at"],
                "closed_at": row.get("closed_at"),
                "identity_revealed": bool(int(row.get("identity_revealed") or 0)),
                "last_message": decrypt_text(last_msg[0]["content_encrypted"]) if last_msg else None,
            }
        )
    return result


@router.get("/sessions/{session_id}")
async def get_current_user_session_detail(
    session_id: str,
    current_user: Annotated[dict, Depends(get_current_user)],
):
    rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ? LIMIT 1",
        [session_id, current_user["id"]],
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan.")
    msg_rows = await db.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id],
    )
    session = rows[0]
    return {
        "id": session["id"],
        "session_type": session["session_type"],
        "status": session["status"],
        "created_at": session["created_at"],
        "closed_at": session.get("closed_at"),
        "identity_revealed": bool(int(session.get("identity_revealed") or 0)),
        "messages": [item.model_dump() for item in _serialize_messages(msg_rows)],
    }


@router.post("/session/{session_id}/message")
async def send_message_ai(
    session_id: str,
    request_data: ChatMessageRequest,
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    Kirim pesan ke bot AI, dan tunggu balasannya.
    Enkripsi pesan santri & balasan bot AI.
    sender_role: 'user' untuk santri, 'ai' untuk bot.
    """
    user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    # 1. Validasi session
    sess_rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ? AND status = 'active' AND session_type = 'ai'",
        [session_id, user_id]
    )
    if not sess_rows:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan atau sudah ditutup")

    # 2. Ambil history sebelumnya untuk konteks model AI
    msg_rows = await db.execute(
        "SELECT sender_role, content_encrypted FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id]
    )

    history_for_gemini = []
    for m in msg_rows:
        # Map DB sender_role ke format yang dimengerti ai_counselor
        sender = "santri" if m["sender_role"] == "user" else "model"
        history_for_gemini.append({
            "sender": sender,
            "content": decrypt_text(m["content_encrypted"])
        })

    # 3. Simpan pesan santri ke DB (sender_role = 'user')
    santri_msg_id = str(uuid.uuid4())
    await db.execute(
        "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, 'user', ?, 0, ?)",
        [santri_msg_id, session_id, encrypt_text(request_data.content), now]
    )

    # 4. Ambil konteks user
    user_context = await get_santri_context(user_id)
    escalation_reason = await _get_open_escalation_reason(user_id)
    if escalation_reason:
        user_context = (
            f"{user_context}\n\n"
            f"[Catatan sistem: santri sedang berada dalam perhatian khusus karena {escalation_reason}. "
            "Tanyakan keadaan hari ini dengan lebih proaktif dan arahkan ke bantuan manusia bila perlu.]"
        )

    # 5. Panggil LLM
    try:
        reply_text = await generate_reply(request_data.content, user_context, history_for_gemini)
    except Exception as e:
        logger.error(f"AI call failed: {e}")
        reply_text = "Maaf, terjadi kendala pada sistem AI. Silakan coba lagi atau hubungi Guru BK."

    # 6. Simpan balasan bot ke DB (sender_role = 'ai')
    ai_msg_id = str(uuid.uuid4())
    ai_now = datetime.now(timezone.utc).isoformat()
    await db.execute(
        "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, 'ai', ?, 0, ?)",
        [ai_msg_id, session_id, encrypt_text(reply_text), ai_now]
    )

    return {
        "reply": reply_text,
        "santri_msg_id": santri_msg_id,
        "ai_msg_id": ai_msg_id
    }


async def background_summarize_session(user_id: str, session_id: str):
    """Tugas Background merangkum sesi dan inject ke santri_context"""
    msg_rows = await db.execute(
        "SELECT sender_role, content_encrypted FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id]
    )

    chats = []
    for m in msg_rows:
        role = "Santri" if m["sender_role"] == "user" else "Konselor"
        content = decrypt_text(m["content_encrypted"])
        chats.append(f"{role}: {content}")

    if not chats:
        return

    history_text = "\n".join(chats)
    current_context = await get_santri_context(user_id)

    try:
        summary = await summarize_chat(history_text, current_context)
        await update_santri_context(user_id, summary)
    except Exception as e:
        logger.error(f"Failed to summarize session {session_id}: {e}")


@router.post("/session/{session_id}/close")
async def close_session(
    session_id: str,
    background_tasks: BackgroundTasks,
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    Tutup sesi chat. Triggers AI Summarization di background.
    """
    user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    # Verify session exists and belongs to user
    sess_rows = await db.execute(
        "SELECT id FROM chat_sessions WHERE id = ? AND user_id = ? AND status = 'active'",
        [session_id, user_id]
    )
    if not sess_rows:
        raise HTTPException(status_code=400, detail="Sesi tidak valid atau sudah ditutup")

    await db.execute(
        "UPDATE chat_sessions SET status = 'closed', closed_at = ? WHERE id = ?",
        [now, session_id]
    )

    if settings.ai_context_update_trigger == "session_end":
        background_tasks.add_task(background_summarize_session, user_id, session_id)

    detail = (
        "Sesi ditutup. Bot sedang merangkum catatan baru."
        if settings.ai_context_update_trigger == "session_end"
        else "Sesi ditutup. Ringkasan konteks akan diselaraskan oleh scheduler harian."
    )
    return {"detail": detail}


@router.post("/sessions/{session_id}/close-human")
async def close_human_session(
    session_id: str,
    current_user: Annotated[dict, Depends(require_daily_checkin)],
):
    rows = await db.execute(
        """
        SELECT * FROM chat_sessions
        WHERE id = ? AND user_id = ? AND session_type = 'human' AND status IN ('active', 'escalated')
        LIMIT 1
        """,
        [session_id, current_user["id"]],
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Tiket BK tidak ditemukan.")
    now = datetime.now(timezone.utc).isoformat()
    await db.execute(
        "UPDATE chat_sessions SET status = 'closed', closed_at = ? WHERE id = ?",
        [now, session_id],
    )
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": current_user["id"],
            "action": AuditAction.CLOSE_TICKET,
            "target_id": session_id,
            "meta": '{"session_type":"human"}',
            "ip_address": None,
            "created_at": now,
        }
    )
    return {"detail": "Tiket berhasil ditutup."}


# ─── Group 6: Mode BK (WebSocket) ──────────────────────────────────────────────

# Dictionary sementara menyimpan WebSocket connections
active_connections: dict[str, list[WebSocket]] = {}

@router.websocket("/ws/{session_id}")
async def websocket_chat_bk(
    websocket: WebSocket,
    session_id: str,
    current_user: Annotated[dict | None, Depends(get_current_user_ws)]
):
    """
    WebSocket endpoint untuk real-time chat antara Santri dan Guru BK.
    Pesan akan dibroadcast dan disimpan terenkripsi ke database.
    """
    if not current_user:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    user_id = current_user["id"]
    role = current_user["role"]

    # Verifikasi sesi ada dan aktif
    sess_rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND status IN ('active', 'escalated') AND session_type = 'human'",
        [session_id]
    )
    if not sess_rows:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    session = sess_rows[0]

    # Jika santri, pastikan dia pemilik sesi
    if role == "santri" and session["user_id"] != user_id:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    if session_id not in active_connections:
        active_connections[session_id] = []
    active_connections[session_id].append(websocket)

    # Identitas pengirim: 'user' untuk santri, 'bk' untuk guru BK
    sender_role = "user" if role == "santri" else "bk"

    try:
        while True:
            data = await websocket.receive_text()

            # Enkripsi & Simpan pesan
            msg_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()

            await db.execute(
                "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                [msg_id, session_id, sender_role, encrypt_text(data), now]
            )

            broadcast_msg = {
                "id": msg_id,
                "sender": sender_role,
                "content": data,
                "created_at": now
            }

            # Broadcast ke semua koneksi di session ini
            for connection in active_connections.get(session_id, []):
                await connection.send_json(broadcast_msg)

    except WebSocketDisconnect:
        active_connections[session_id].remove(websocket)
        if not active_connections[session_id]:
            del active_connections[session_id]


@router.post("/sessions/{session_id}/reveal-identity")
async def reveal_identity(
    session_id: str,
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    Fitur bagi santri untuk secara sukarela mengungkap identitas aslinya ke BK.
    Hanya bisa dipanggil oleh santri pemilik sesi.
    """
    user_id = current_user["id"]

    # Pastikan ini sesi BK milik santri
    sess_rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ? AND session_type = 'human' AND status = 'active'",
        [session_id, user_id]
    )

    if not sess_rows:
        raise HTTPException(
            status_code=400,
            detail="Sesi BK tidak valid, bukan milikmu, atau sudah ditutup."
        )

    # Update identity_revealed
    await db.execute(
        "UPDATE chat_sessions SET identity_revealed = 1 WHERE id = ?",
        [session_id]
    )

    # Ambil data asli
    real_name = current_user.get("display_name", "Santri")
    try:
        real_name = decrypt_text(real_name) or real_name
    except Exception:
        pass

    # Injeksi system message (sender_role = 'ai' karena system-generated, CHECK constraint)
    msg_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    system_msg = f"[SISTEM] Santri telah mengizinkan pengungkapan identitas. Nama: {real_name}"

    await db.execute(
        "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, 'ai', ?, 0, ?)",
        [msg_id, session_id, encrypt_text(system_msg), now]
    )

    # Broadcast jika WS terkoneksi
    if session_id in active_connections:
        for connection in active_connections[session_id]:
            await connection.send_json({
                "id": msg_id,
                "sender": "system",
                "content": system_msg,
                "created_at": now
            })

    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": user_id,
            "action": AuditAction.REVEAL_IDENTITY,
            "target_id": session_id,
            "meta": '{"identity_revealed": true}',
            "ip_address": None,
            "created_at": now,
        }
    )

    return {"detail": "Identitas berhasil diungkap ke konselor."}
