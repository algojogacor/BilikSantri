"""
models/bk.py — Pydantic Schemas untuk Guru BK
═════════════════════════════════════════════
FIXED: is_ai → session_type to match DB schema
"""
from typing import Optional
from pydantic import BaseModel, Field

class CaseStatusUpdate(BaseModel):
    status: str = Field(..., description="Status baru: active, closed, escalated, resolved")

class InternalNoteCreate(BaseModel):
    note: str = Field(..., description="Catatan internal BK untuk sesi ini.")

class InboxItem(BaseModel):
    session_id: str
    anonymous_alias: str  # e.g., 'Santri #A3B2'
    identity_revealed: bool = False
    session_type: str     # 'ai' atau 'human'
    status: str
    created_at: str
    closed_at: Optional[str]
    last_message: Optional[str] = None
