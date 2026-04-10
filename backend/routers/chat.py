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

from backend.dependencies import require_daily_checkin, get_current_user_ws, get_current_user
from backend.database import db
from backend.models.chat import ChatMessageRequest, ChatSessionResponse, ChatMessageResponse
from backend.services.encryption import encrypt_text, decrypt_text
from backend.services.context_manager import get_santri_context, update_santri_context
from backend.services.ai_counselor import generate_reply, summarize_chat
from backend.services.anonymizer import generate_alias

logger = logging.getLogger("uvicorn")

router = APIRouter(prefix="/api/chat", tags=["Chat"])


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

        messages = []
        for m in msg_rows:
            messages.append(ChatMessageResponse(
                id=m["id"],
                sender=m["sender_role"],
                content=decrypt_text(m["content_encrypted"]),
                created_at=m["created_at"]
            ))

        return ChatSessionResponse(
            id=session["id"],
            session_type=session["session_type"],
            status=session["status"],
            created_at=session["created_at"],
            closed_at=session.get("closed_at"),
            messages=messages
        )

    # Buat sesi baru
    sess_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    # Ambil context untuk diinjeksi
    context_text = await get_santri_context(user_id)

    await db.execute(
        """
        INSERT INTO chat_sessions (id, user_id, session_type, status, identity_revealed, context_injected, created_at)
        VALUES (?, ?, 'ai', 'active', 0, ?, ?)
        """,
        [sess_id, user_id, context_text, now]
    )

    return ChatSessionResponse(
        id=sess_id,
        session_type="ai",
        status="active",
        created_at=now,
        closed_at=None,
        messages=[]
    )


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

    # Background summarization
    background_tasks.add_task(background_summarize_session, user_id, session_id)

    return {"detail": "Sesi ditutup. Bot sedang menganalisis catatan baru."}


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
        "SELECT * FROM chat_sessions WHERE id = ? AND status = 'active' AND session_type = 'human'",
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

    return {"detail": "Identitas berhasil diungkap ke konselor."}
