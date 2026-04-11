import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from backend.config import settings
from backend.dependencies import require_role_santri
from backend.database import (
    create_journal,
    delete_journal,
    get_journal_by_id,
    get_journals_by_user,
    update_journal,
)
from backend.models.journal import JournalCreate, JournalResponse, JournalUpdate
from backend.services.encryption import decrypt_text, encrypt_text

router = APIRouter(prefix="/api/journal", tags=["Journal"])


def _ensure_enabled() -> None:
    if not settings.feature_journal:
        raise HTTPException(status_code=404, detail="Fitur jurnal sedang dinonaktifkan.")


@router.post("", response_model=JournalResponse)
async def create_journal_entry(
    payload: JournalCreate,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    _ensure_enabled()
    now = datetime.now(timezone.utc).isoformat()
    journal_id = str(uuid.uuid4())
    await create_journal(
        {
            "id": journal_id,
            "user_id": current_user["id"],
            "content_encrypted": encrypt_text(payload.content),
            "created_at": now,
            "updated_at": now,
        }
    )
    return JournalResponse(id=journal_id, content=payload.content, created_at=now, updated_at=now)


@router.get("", response_model=list[JournalResponse])
async def list_journals(
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    _ensure_enabled()
    rows = await get_journals_by_user(current_user["id"], limit=100)
    items: list[JournalResponse] = []
    for row in rows:
        detail = await get_journal_by_id(row["id"], current_user["id"])
        if not detail:
            continue
        items.append(
            JournalResponse(
                id=detail["id"],
                content=decrypt_text(detail["content_encrypted"]) or "",
                created_at=detail["created_at"],
                updated_at=detail["updated_at"],
            )
        )
    return items


@router.get("/{journal_id}", response_model=JournalResponse)
async def get_journal_entry(
    journal_id: str,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    _ensure_enabled()
    row = await get_journal_by_id(journal_id, current_user["id"])
    if not row:
        raise HTTPException(status_code=404, detail="Jurnal tidak ditemukan.")
    return JournalResponse(
        id=row["id"],
        content=decrypt_text(row["content_encrypted"]) or "",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.put("/{journal_id}", response_model=JournalResponse)
async def update_journal_entry(
    journal_id: str,
    payload: JournalUpdate,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    _ensure_enabled()
    row = await get_journal_by_id(journal_id, current_user["id"])
    if not row:
        raise HTTPException(status_code=404, detail="Jurnal tidak ditemukan.")
    now = datetime.now(timezone.utc).isoformat()
    await update_journal(journal_id, current_user["id"], encrypt_text(payload.content), now)
    return JournalResponse(
        id=journal_id,
        content=payload.content,
        created_at=row["created_at"],
        updated_at=now,
    )


@router.delete("/{journal_id}")
async def delete_journal_entry(
    journal_id: str,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    _ensure_enabled()
    row = await get_journal_by_id(journal_id, current_user["id"])
    if not row:
        raise HTTPException(status_code=404, detail="Jurnal tidak ditemukan.")
    await delete_journal(journal_id, current_user["id"])
    return {"detail": "Jurnal berhasil dihapus."}
