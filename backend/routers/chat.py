"""
chat.py — Router untuk Bilik Curhat (Group 5 & 6)
═════════════════════════════════════════════════
UPGRADE v2: Tambah endpoint SSE streaming + mood detection paralel.
            Semua endpoint lama DIPERTAHANKAN 100% — tidak ada yang dihapus.

New endpoint:
  POST /api/chat/session/{session_id}/stream
  → Streaming SSE response dengan bubble splitting, mood detection paralel.
  → Event types: token | split | mood | suggest | done | error

Original endpoints (tidak berubah):
  POST /api/chat/session
  POST /api/chat/session/human
  GET  /api/chat/sessions
  GET  /api/chat/sessions/{session_id}
  POST /api/chat/session/{session_id}/message  ← fallback non-streaming
  POST /api/chat/session/{session_id}/close
  POST /api/chat/sessions/{session_id}/close-human
  POST /api/chat/sessions/{session_id}/reveal-identity
  WS   /api/chat/ws/{session_id}
"""
import asyncio
import json
import uuid
import logging
from datetime import datetime, timezone
from typing import Annotated, AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from backend.config import settings
from backend.dependencies import require_daily_checkin, get_current_user_ws, get_current_user
from backend.database import AuditAction, db, write_audit_log
from backend.models.chat import ChatMessageRequest, ChatSessionResponse, ChatMessageResponse
from backend.services.encryption import encrypt_text, decrypt_text
from backend.services.context_manager import get_santri_context, update_santri_context
from backend.services.ai_counselor import generate_reply, generate_reply_stream, summarize_chat
from backend.services.mood_detector import detect_mood, MoodResult
from backend.services.anonymizer import generate_alias

logger = logging.getLogger("uvicorn")

router = APIRouter(prefix="/api/chat", tags=["Chat"])


# ─── Suggested Replies berdasarkan Mood ───────────────────────────────────────
SUGGESTED_REPLIES_BY_MOOD: dict[str, list[str]] = {
    "sad": [
        "Aku mau cerita lebih...",
        "Aku ngerasa gitu udah lama.",
        "Aku ga tau harus gimana.",
    ],
    "anxious": [
        "Aku cemas soal itu terus.",
        "Gimana cara tenang lagi ya?",
        "Aku mau coba cerita pelan-pelan.",
    ],
    "angry": [
        "Iya, aku udah capek nahan.",
        "Aku ga ngerti kenapa bisa gitu.",
        "Aku mau cerita dari awal.",
    ],
    "homesick": [
        "Kangen banget, susah fokus.",
        "Aku mau cerita soal keluarga.",
        "Gimana cara ngilangin rasa kangen?",
    ],
    "lonely": [
        "Iya, ngerasa ga ada yang ngerti.",
        "Aku mau cerita lebih.",
        "Aku pengen punya teman yang beneran.",
    ],
    "crisis": [
        "Aku mau cerita lebih...",
        "Aku butuh bantuan.",
    ],
    "neutral": [
        "Aku mau cerita sesuatu.",
        "Boleh tanya sesuatu ga?",
        "Aku lagi butuh teman ngobrol.",
    ],
    "positive": [
        "Alhamdulillah, cerita dong!",
        "Aku mau sharing hal baik hari ini.",
        "Ada yang mau aku tanyain juga.",
    ],
}


def _get_suggested_replies(mood: str) -> list[str]:
    return SUGGESTED_REPLIES_BY_MOOD.get(mood, SUGGESTED_REPLIES_BY_MOOD["neutral"])


# ─── Helpers (DIPERTAHANKAN UTUH) ─────────────────────────────────────────────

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


# ─── Session Endpoints (DIPERTAHANKAN UTUH) ───────────────────────────────────

@router.post("/session", response_model=ChatSessionResponse)
async def create_or_get_session(
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    Cek apakah ada sesi AI aktif. Jika tidak, buat sesi baru.
    """
    user_id = current_user["id"]

    rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE user_id = ? AND session_type = 'ai' AND status = 'active'",
        [user_id]
    )

    if rows:
        session = rows[0]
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

    sess_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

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


# ─── NEW v2: Streaming Message Endpoint (SSE) ─────────────────────────────────

@router.post("/session/{session_id}/stream")
async def stream_ai_message(
    session_id: str,
    request_data: ChatMessageRequest,
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    NEW v2: Kirim pesan ke AI dengan response streaming (SSE).

    Flow:
    1. Validasi session
    2. Simpan pesan santri ke DB
    3. Jalankan mood detection + Gemini streaming PARALEL
    4. Stream event ke frontend:
       - token  : chunk teks untuk bubble aktif
       - split  : signal buat bubble baru (dari || separator)
       - mood   : hasil mood detection (untuk UI adaptive)
       - suggest: suggested quick replies
       - done   : stream selesai, simpan ke DB
       - error  : jika ada error

    Frontend menggunakan fetch() + ReadableStream (bukan EventSource).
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

    # 2. Ambil history untuk AI
    msg_rows = await db.execute(
        "SELECT sender_role, content_encrypted FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id]
    )

    history_for_ai: list[dict] = []
    for m in msg_rows:
        sender = "santri" if m["sender_role"] == "user" else "model"
        history_for_ai.append({
            "sender": sender,
            "content": decrypt_text(m["content_encrypted"])
        })

    # 3. Simpan pesan santri ke DB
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

    # 5. Jalankan mood detection (paralel — tidak block streaming)
    mood_task = asyncio.create_task(detect_mood(request_data.content))

    # ─── SSE Generator ────────────────────────────────────────────────────────
    async def event_generator() -> AsyncGenerator[str, None]:
        mood_result: MoodResult | None = None
        full_ai_text = ""

        def _sse(event_type: str, data: dict) -> str:
            return f"data: {json.dumps({'type': event_type, **data})}\n\n"

        try:
            # Stream dari AI (Gemini atau Groq fallback)
            ai_stream = generate_reply_stream(
                user_input=request_data.content,
                user_context=user_context,
                history=history_for_ai,
                user_info=current_user,
                mood_hint=None  # Mood hint dikirim nanti (paralel)
            )

            async for event_type, data in ai_stream:
                if event_type == "token":
                    yield _sse("token", {"data": data})
                elif event_type == "split":
                    yield _sse("split", {})
                elif event_type == "done":
                    full_ai_text = data
                    break

            # Cek apakah mood detection sudah selesai (biasanya sudah)
            if not mood_task.done():
                try:
                    mood_result = await asyncio.wait_for(mood_task, timeout=3.0)
                except asyncio.TimeoutError:
                    mood_result = None
            else:
                mood_result = mood_task.result()

            # Kirim mood event ke frontend (untuk UI adaptive)
            if mood_result:
                yield _sse("mood", {
                    "dominant": mood_result.dominant_mood,
                    "is_crisis": mood_result.is_crisis,
                    "scores": mood_result.scores,
                    "sentiment": mood_result.sentiment,
                })

            # Simpan AI reply ke DB
            ai_msg_id = str(uuid.uuid4())
            ai_now = datetime.now(timezone.utc).isoformat()
            await db.execute(
                "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, 'ai', ?, 0, ?)",
                [ai_msg_id, session_id, encrypt_text(full_ai_text), ai_now]
            )

            # Kirim suggested replies berdasarkan mood
            dominant_mood = mood_result.dominant_mood if mood_result else "neutral"
            suggestions = _get_suggested_replies(dominant_mood)
            yield _sse("suggest", {"replies": suggestions})

            # Done event — frontend finalize semua state
            yield _sse("done", {
                "ai_msg_id": ai_msg_id,
                "santri_msg_id": santri_msg_id,
                "mood": dominant_mood,
            })

        except Exception as e:
            logger.error(f"SSE stream error: {e}")
            # Cancel mood task jika masih jalan
            if not mood_task.done():
                mood_task.cancel()
            yield _sse("error", {"data": "Terjadi kendala pada sistem. Coba lagi atau hubungi Guru BK."})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering
        }
    )


# ─── Original: Non-Streaming Message (DIPERTAHANKAN sebagai fallback) ─────────

@router.post("/session/{session_id}/message")
async def send_message_ai(
    session_id: str,
    request_data: ChatMessageRequest,
    current_user: Annotated[dict, Depends(require_daily_checkin)]
):
    """
    ORIGINAL: Kirim pesan ke bot AI, tunggu balasannya (non-streaming).
    DIPERTAHANKAN sebagai fallback untuk klien yang tidak support SSE.
    """
    user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

    sess_rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ? AND status = 'active' AND session_type = 'ai'",
        [session_id, user_id]
    )
    if not sess_rows:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan atau sudah ditutup")

    msg_rows = await db.execute(
        "SELECT sender_role, content_encrypted FROM messages WHERE session_id = ? ORDER BY created_at ASC",
        [session_id]
    )

    history_for_gemini = []
    for m in msg_rows:
        sender = "santri" if m["sender_role"] == "user" else "model"
        history_for_gemini.append({
            "sender": sender,
            "content": decrypt_text(m["content_encrypted"])
        })

    santri_msg_id = str(uuid.uuid4())
    await db.execute(
        "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, 'user', ?, 0, ?)",
        [santri_msg_id, session_id, encrypt_text(request_data.content), now]
    )

    user_context = await get_santri_context(user_id)
    escalation_reason = await _get_open_escalation_reason(user_id)
    if escalation_reason:
        user_context = (
            f"{user_context}\n\n"
            f"[Catatan sistem: santri sedang berada dalam perhatian khusus karena {escalation_reason}. "
            "Tanyakan keadaan hari ini dengan lebih proaktif dan arahkan ke bantuan manusia bila perlu.]"
        )

    try:
        reply_text = await generate_reply(
            request_data.content,
            user_context,
            history_for_gemini,
            user_info=current_user
        )
    except Exception as e:
        logger.error(f"AI call failed: {e}")
        reply_text = "Maaf, terjadi kendala pada sistem AI. Silakan coba lagi atau hubungi Guru BK."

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


# ─── Background Summarize (DIPERTAHANKAN UTUH) ────────────────────────────────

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
    """Tutup sesi chat. Triggers AI Summarization di background."""
    user_id = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()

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


# ─── Group 6: Mode BK — WebSocket (DIPERTAHANKAN UTUH) ────────────────────────

active_connections: dict[str, list[WebSocket]] = {}

@router.websocket("/ws/{session_id}")
async def websocket_chat_bk(
    websocket: WebSocket,
    session_id: str,
    current_user: Annotated[dict | None, Depends(get_current_user_ws)]
):
    """WebSocket endpoint untuk real-time chat antara Santri dan Guru BK."""
    if not current_user:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    user_id = current_user["id"]
    role = current_user["role"]

    sess_rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND status IN ('active', 'escalated') AND session_type = 'human'",
        [session_id]
    )
    if not sess_rows:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    session = sess_rows[0]

    if role == "santri" and session["user_id"] != user_id:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    if session_id not in active_connections:
        active_connections[session_id] = []
    active_connections[session_id].append(websocket)

    sender_role = "user" if role == "santri" else "bk"

    try:
        while True:
            data = await websocket.receive_text()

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
    """Fitur bagi santri untuk secara sukarela mengungkap identitas aslinya ke BK."""
    user_id = current_user["id"]

    sess_rows = await db.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ? AND session_type = 'human' AND status = 'active'",
        [session_id, user_id]
    )

    if not sess_rows:
        raise HTTPException(
            status_code=400,
            detail="Sesi BK tidak valid, bukan milikmu, atau sudah ditutup."
        )

    await db.execute(
        "UPDATE chat_sessions SET identity_revealed = 1 WHERE id = ?",
        [session_id]
    )

    real_name = current_user.get("display_name", "Santri")
    try:
        real_name = decrypt_text(real_name) or real_name
    except Exception:
        pass

    msg_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    system_msg = f"[SISTEM] Santri telah mengizinkan pengungkapan identitas. Nama: {real_name}"

    await db.execute(
        "INSERT INTO messages (id, session_id, sender_role, content_encrypted, is_read, created_at) VALUES (?, ?, 'ai', ?, 0, ?)",
        [msg_id, session_id, encrypt_text(system_msg), now]
    )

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