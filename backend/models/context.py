"""
models/context.py — Pydantic Schemas untuk Santri Context
═════════════════════════════════════════════════════════
Context panjang per santri untuk riwayat curhat agar bot punya ingatan.
"""
from typing import Optional
from pydantic import BaseModel

class SantriContextUpdate(BaseModel):
    background_info: Optional[str] = None
    last_summarized_at: Optional[str] = None
