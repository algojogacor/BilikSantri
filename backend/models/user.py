"""
models/user.py — Pydantic Schemas untuk Users & Cohorts
═════════════════════════════════════════════════════
Digunakan untuk validasi data dari API Request dan Response.
"""

from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime


# ─── Cohort Schemas ──────────────────────────────────────────────────────────
class CohortBase(BaseModel):
    label: str = Field(..., example="Angkatan 2022")
    description: Optional[str] = Field(None, example="Cohort santri baru 2022")

class CohortCreate(CohortBase):
    pass

class CohortResponse(CohortBase):
    id: str
    created_at: str
    
    model_config = ConfigDict(from_attributes=True)


# ─── User Schemas ────────────────────────────────────────────────────────────
class UserBase(BaseModel):
    username: str = Field(..., example="12345678")
    role: Literal["santri", "bk", "admin"] = Field(..., example="santri")
    class_or_room: Optional[str] = Field(None, example="Kamar A-12")

class UserCreate(UserBase):
    password: str = Field(..., min_length=8, example="secret123")
    display_name: str = Field(..., example="Budi Santoso")
    cohort_id: Optional[str] = Field(None, example="uuid-cohort")

class UserResponse(UserBase):
    id: str
    display_name: str  # Note: API mengembalikan nama yang didekripsi
    anonymous_id: str
    cohort_id: Optional[str]
    is_active: int
    created_at: str
    deleted_at: Optional[str]
    
    model_config = ConfigDict(from_attributes=True)


# ─── Auth Schemas ────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    username: str = Field(..., example="12345678")
    password: str = Field(..., example="secret123")

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    # refresh_token tidak disertakan di body, tapi di HttpOnly Cookie


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=4, example="password_lama")
    new_password: str = Field(..., min_length=8, example="password_baru")
