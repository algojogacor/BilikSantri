from pydantic import BaseModel, Field


class JournalCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=5000)


class JournalUpdate(BaseModel):
    content: str = Field(..., min_length=1, max_length=5000)


class JournalResponse(BaseModel):
    id: str
    content: str
    created_at: str
    updated_at: str
