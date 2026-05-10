import hashlib
import time
from pathlib import Path

import httpx
from fastapi import HTTPException, UploadFile

from backend.config import settings

ALLOWED_MEDIA_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".avif",
    ".mp3",
    ".wav",
    ".m4a",
    ".aac",
    ".ogg",
    ".oga",
    ".flac",
    ".mp4",
    ".webm",
    ".mov",
    ".m4v",
    ".ogv",
}

MAX_MEDIA_SIZE_BYTES = 50 * 1024 * 1024


def cloudinary_is_configured() -> bool:
    return all(
        [
            settings.cloudinary_cloud_name.strip(),
            settings.cloudinary_api_key.strip(),
            settings.cloudinary_api_secret.strip(),
        ]
    )


def _build_signature(params: dict[str, str]) -> str:
    filtered = {k: v for k, v in params.items() if v not in (None, "")}
    serialized = "&".join(f"{key}={filtered[key]}" for key in sorted(filtered))
    return hashlib.sha1(f"{serialized}{settings.cloudinary_api_secret}".encode("utf-8")).hexdigest()


async def upload_relax_media(file: UploadFile) -> dict:
    if not cloudinary_is_configured():
        raise HTTPException(status_code=400, detail="Cloudinary belum dikonfigurasi di .env.")

    filename = file.filename or "media"
    extension = Path(filename).suffix.lower()
    content_type = file.content_type or ""

    if extension not in ALLOWED_MEDIA_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Format file belum didukung. Gunakan JPG, PNG, WEBP, GIF, AVIF, MP3, WAV, M4A, AAC, OGG, FLAC, MP4, WEBM, MOV, M4V, atau OGV.",
        )

    if not (content_type.startswith("image/") or content_type.startswith("audio/") or content_type.startswith("video/")):
        raise HTTPException(
            status_code=400,
            detail="MIME type file tidak diizinkan. Hanya gambar, audio, dan video yang diperbolehkan.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="File media kosong.")
    if len(content) > MAX_MEDIA_SIZE_BYTES:
        raise HTTPException(status_code=400, detail="Ukuran file media maksimal 50 MB.")

    timestamp = str(int(time.time()))
    params = {
        "folder": settings.cloudinary_folder.strip(),
        "timestamp": timestamp,
    }
    signature = _build_signature(params)
    resource_type = "image" if extension in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"} else "video"
    upload_url = f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/{resource_type}/upload"

    data = {
        "api_key": settings.cloudinary_api_key,
        "timestamp": timestamp,
        "signature": signature,
        "folder": settings.cloudinary_folder.strip(),
    }
    files = {
        "file": (filename, content, file.content_type or "application/octet-stream"),
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=20.0)) as client:
        response = await client.post(upload_url, data=data, files=files)

    if response.status_code >= 400:
        detail = "Upload ke Cloudinary gagal."
        try:
            payload = response.json()
            detail = payload.get("error", {}).get("message") or detail
        except Exception:
            pass
        raise HTTPException(status_code=502, detail=detail)

    payload = response.json()
    return {
        "secure_url": payload.get("secure_url"),
        "public_id": payload.get("public_id"),
        "resource_type": payload.get("resource_type") or resource_type,
        "format": payload.get("format"),
        "bytes": payload.get("bytes"),
        "duration": payload.get("duration"),
        "original_filename": payload.get("original_filename"),
    }
