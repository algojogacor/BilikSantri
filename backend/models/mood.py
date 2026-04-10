"""
models/mood.py — Pydantic Schemas untuk Check-in Harian
════════════════════════════════════════════════════════
"""

from typing import Optional
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime


class MoodCheckInRequest(BaseModel):
    score: int = Field(
        ..., 
        ge=1, 
        le=5, 
        description="Nilai mood dari 1 (sangat sedih) sampai 5 (sangat senang)"
    )
    note: Optional[str] = Field(
        None, 
        max_length=200, 
        description="Catatan opsional maksimal 200 karakter"
    )

class MoodResponse(BaseModel):
    id: str
    score: int
    note: Optional[str]  # Disini note didekripsi
    created_at: str
    
    model_config = ConfigDict(from_attributes=True)

class MoodStreakResponse(BaseModel):
    current_streak: int
    has_checked_in_today: bool
    last_check_in: Optional[str]
