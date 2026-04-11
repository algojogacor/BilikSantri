from typing import Optional

from pydantic import BaseModel, Field


class MicroWinCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=280)


class MicroWinResponse(BaseModel):
    id: str
    content: str
    created_at: str


class CopingCardCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)
    content: str = Field(..., min_length=1, max_length=500)
    category: str = Field(default="grounding", max_length=40)


class CopingCardResponse(BaseModel):
    id: str
    title: str
    content: str
    category: str
    created_at: str
    updated_at: str


class RecommendationAction(BaseModel):
    label: str
    href: str


class RecommendationResponse(BaseModel):
    title: str
    summary: str
    tone: str
    primary_action: RecommendationAction
    secondary_action: Optional[RecommendationAction] = None
