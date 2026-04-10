"""
models/chat.py — Pydantic Schemas untuk Chat
════════════════════════════════════════════
Diselaraskan dengan schema DB:
- chat_sessions.session_type ('ai' | 'human'), bukan is_ai
- messages.sender_role ('user' | 'ai' | 'bk'), bukan 'santri'/'system'
"""
from typing import Optional, List
from pydantic import BaseModel, Field

class ChatMessageRequest(BaseModel):
    content: str = Field(..., description="Pesan dari santri")

class ChatMessageResponse(BaseModel):
    id: str
    sender: str  # 'user' (santri), 'ai', atau 'bk'
    content: str  # Setelah didekripsi
    created_at: str

class ChatSessionResponse(BaseModel):
    id: str
    session_type: str  # 'ai' atau 'human'
    status: str
    created_at: str
    closed_at: Optional[str]
    messages: List[ChatMessageResponse] = []
