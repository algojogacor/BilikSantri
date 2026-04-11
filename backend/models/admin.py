from typing import Literal

from pydantic import BaseModel, Field


class AdminUserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(..., min_length=2, max_length=120)
    role: Literal["santri", "bk", "admin"] = "santri"
    cohort_id: str | None = None
    class_or_room: str | None = Field(default=None, max_length=80)


class AdminUserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    role: Literal["santri", "bk", "admin"] | None = None
    cohort_id: str | None = None
    class_or_room: str | None = Field(default=None, max_length=80)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    is_active: bool | None = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=128)


class BulkDeleteRequest(BaseModel):
    user_ids: list[str] = Field(default_factory=list, min_length=1)


class CohortCreateRequest(BaseModel):
    label: str = Field(..., min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=240)


class CohortResetRequest(BaseModel):
    confirmation_label: str = Field(..., min_length=2, max_length=120)


class UserSummaryResponse(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    anonymous_id: str
    cohort_id: str | None
    cohort_label: str | None
    class_or_room: str | None
    is_active: bool
    deleted_at: str | None
    created_at: str
