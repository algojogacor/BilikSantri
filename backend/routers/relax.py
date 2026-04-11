import json
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from backend.config import settings
from backend.dependencies import require_role_bk
from backend.database import db, get_relax_by_id, get_relax_content
from backend.models.relax import RelaxContentCreate, RelaxContentResponse, RelaxContentUpdate
from backend.services.cloudinary_service import cloudinary_is_configured, upload_relax_media

router = APIRouter(prefix="/api/relax", tags=["Relax"])
admin_router = APIRouter(prefix="/api/admin/relax", tags=["Admin Relax"])


def _ensure_enabled() -> None:
    if not settings.feature_relax:
        raise HTTPException(status_code=404, detail="Pojok Relaksasi sedang dinonaktifkan.")


def _normalize_relax_item(row: dict) -> RelaxContentResponse:
    tags = row.get("tags") or "[]"
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except json.JSONDecodeError:
            tags = [part.strip() for part in tags.split(",") if part.strip()]
    return RelaxContentResponse(
        id=row["id"],
        content_type=row["content_type"],
        title=row["title"],
        body_or_url=row["body_or_url"],
        tags=tags,
        is_published=bool(int(row.get("is_published") or 0)),
        created_at=row["created_at"],
    )


@router.get("", response_model=list[RelaxContentResponse])
async def list_relax_content(content_type: str | None = None):
    _ensure_enabled()
    rows = await get_relax_content(content_type=content_type, limit=100)
    return [_normalize_relax_item(row) for row in rows]


@router.get("/{content_id}", response_model=RelaxContentResponse)
async def get_relax_detail(content_id: str):
    _ensure_enabled()
    row = await get_relax_by_id(content_id)
    if not row:
        raise HTTPException(status_code=404, detail="Konten tidak ditemukan.")
    return _normalize_relax_item(row)


@admin_router.get("", response_model=list[RelaxContentResponse])
async def admin_list_relax_content(
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    rows = await db.execute("SELECT * FROM relax_content ORDER BY created_at DESC")
    return [_normalize_relax_item(row) for row in rows]


@admin_router.post("/upload")
async def admin_upload_relax_media(
    file: UploadFile = File(...),
    current_user: Annotated[dict, Depends(require_role_bk)] = None,
):
    _ensure_enabled()
    upload = await upload_relax_media(file)
    return {
        **upload,
        "provider": "cloudinary",
        "configured": cloudinary_is_configured(),
    }


@admin_router.post("", response_model=RelaxContentResponse)
async def admin_create_relax_content(
    payload: RelaxContentCreate,
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    now = datetime.now(timezone.utc).isoformat()
    content_id = str(uuid.uuid4())
    await db.execute(
        """
        INSERT INTO relax_content (id, content_type, title, body_or_url, tags, is_published, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            content_id,
            payload.content_type,
            payload.title,
            payload.body_or_url,
            json.dumps(payload.tags, ensure_ascii=False),
            1 if payload.is_published else 0,
            now,
        ],
    )
    created = await db.execute_one("SELECT * FROM relax_content WHERE id = ?", [content_id])
    return _normalize_relax_item(created)


@admin_router.patch("/{content_id}", response_model=RelaxContentResponse)
async def admin_update_relax_content(
    content_id: str,
    payload: RelaxContentUpdate,
    current_user: Annotated[dict, Depends(require_role_bk)],
):
    row = await db.execute_one("SELECT * FROM relax_content WHERE id = ?", [content_id])
    if not row:
        raise HTTPException(status_code=404, detail="Konten tidak ditemukan.")

    provided_fields = payload.model_fields_set

    title = payload.title if "title" in provided_fields and payload.title is not None else row["title"]
    body_or_url = payload.body_or_url if "body_or_url" in provided_fields and payload.body_or_url is not None else row["body_or_url"]
    tags = payload.tags if "tags" in provided_fields and payload.tags is not None else json.loads(row.get("tags") or "[]")
    is_published = (
        payload.is_published
        if "is_published" in provided_fields and payload.is_published is not None
        else bool(int(row.get("is_published") or 0))
    )

    await db.execute(
        """
        UPDATE relax_content
        SET title = ?, body_or_url = ?, tags = ?, is_published = ?
        WHERE id = ?
        """,
        [title, body_or_url, json.dumps(tags, ensure_ascii=False), 1 if is_published else 0, content_id],
    )
    updated = await db.execute_one("SELECT * FROM relax_content WHERE id = ?", [content_id])
    return _normalize_relax_item(updated)
