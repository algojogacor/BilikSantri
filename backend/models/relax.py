from typing import Literal

from pydantic import BaseModel, Field


class RelaxContentCreate(BaseModel):
    content_type: Literal["article", "doa", "audio", "dzikir"] = Field(...)
    title: str = Field(..., min_length=3, max_length=160)
    body_or_url: str = Field(..., min_length=3, max_length=8000)
    tags: list[str] = Field(default_factory=list)
    is_published: bool = True


class RelaxContentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=160)
    body_or_url: str | None = Field(default=None, min_length=3, max_length=8000)
    tags: list[str] | None = None
    is_published: bool | None = None


class RelaxContentResponse(BaseModel):
    id: str
    content_type: str
    title: str
    body_or_url: str
    tags: list[str]
    is_published: bool
    created_at: str
