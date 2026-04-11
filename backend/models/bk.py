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


class CaseFollowupUpdate(BaseModel):
    followup_state: str = Field(..., description="none, watch, planned, today")
    followup_on: Optional[str] = Field(default=None, description="Tanggal follow-up format YYYY-MM-DD")
    summary: Optional[str] = Field(default=None, max_length=500)


class InboxItem(BaseModel):
    session_id: str
    anonymous_alias: str  # e.g., 'Santri #A3B2'
    identity_revealed: bool = False
    session_type: str     # 'ai' atau 'human'
    status: str
    created_at: str
    closed_at: Optional[str]
    last_message: Optional[str] = None
    priority_score: int = 0
    priority_label: str = "normal"
    priority_reason: Optional[str] = None
    needs_followup: bool = False
    followup_state: Optional[str] = None
    followup_on: Optional[str] = None
    followup_summary: Optional[str] = None
