import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from backend.database import (
    create_coping_card,
    create_micro_win,
    delete_coping_card,
    delete_micro_win,
    get_active_sessions_for_user,
    get_coping_cards_by_user,
    get_journals_by_user,
    get_micro_wins_by_user,
    get_mood_history,
    get_mood_today,
    get_safety_plan_by_user,
)
from backend.dependencies import require_role_santri
from backend.models.wellness import (
    CopingCardCreate,
    CopingCardResponse,
    MicroWinCreate,
    MicroWinResponse,
    RecommendationResponse,
)
from backend.services.encryption import decrypt_text, encrypt_text

router = APIRouter(prefix="/api/wellness", tags=["Wellness"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_now() -> str:
    return _now().isoformat()


def _coerce_score(value: object) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


@router.get("/wins", response_model=list[MicroWinResponse])
async def list_micro_wins(
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    rows = await get_micro_wins_by_user(current_user["id"], limit=24)
    return [
        MicroWinResponse(
            id=row["id"],
            content=decrypt_text(row["content_encrypted"]) or "",
            created_at=row["created_at"],
        )
        for row in rows
    ]


@router.post("/wins", response_model=MicroWinResponse)
async def create_micro_win_entry(
    payload: MicroWinCreate,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    now = _iso_now()
    entry_id = str(uuid.uuid4())
    await create_micro_win(
        {
            "id": entry_id,
            "user_id": current_user["id"],
            "content_encrypted": encrypt_text(payload.content),
            "created_at": now,
        }
    )
    return MicroWinResponse(id=entry_id, content=payload.content, created_at=now)


@router.delete("/wins/{win_id}")
async def remove_micro_win_entry(
    win_id: str,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    await delete_micro_win(win_id, current_user["id"])
    return {"detail": "Catatan kemenangan kecil dihapus."}


@router.get("/coping-cards", response_model=list[CopingCardResponse])
async def list_coping_cards(
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    rows = await get_coping_cards_by_user(current_user["id"], limit=24)
    return [
        CopingCardResponse(
            id=row["id"],
            title=decrypt_text(row["title_encrypted"]) or "",
            content=decrypt_text(row["content_encrypted"]) or "",
            category=row["category"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
        for row in rows
    ]


@router.post("/coping-cards", response_model=CopingCardResponse)
async def create_coping_card_entry(
    payload: CopingCardCreate,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    now = _iso_now()
    card_id = str(uuid.uuid4())
    await create_coping_card(
        {
            "id": card_id,
            "user_id": current_user["id"],
            "title_encrypted": encrypt_text(payload.title),
            "content_encrypted": encrypt_text(payload.content),
            "category": payload.category,
            "created_at": now,
            "updated_at": now,
        }
    )
    return CopingCardResponse(
        id=card_id,
        title=payload.title,
        content=payload.content,
        category=payload.category,
        created_at=now,
        updated_at=now,
    )


@router.delete("/coping-cards/{card_id}")
async def remove_coping_card_entry(
    card_id: str,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    await delete_coping_card(card_id, current_user["id"])
    return {"detail": "Coping card dihapus."}


@router.get("/recommendation", response_model=RecommendationResponse)
async def get_personal_recommendation(
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    user_id = current_user["id"]
    today = _now().strftime("%Y-%m-%d")
    today_checkin = await get_mood_today(user_id, today)
    history = await get_mood_history(user_id, limit=7)
    journals = await get_journals_by_user(user_id, limit=5)
    wins = await get_micro_wins_by_user(user_id, limit=10)
    sessions = await get_active_sessions_for_user(user_id)
    safety_plan = await get_safety_plan_by_user(user_id)

    if not today_checkin:
        return RecommendationResponse(
            title="Mulai dari check-in yang paling ringan",
            summary="Saat kamu belum sempat check-in hari ini, langkah terbaik adalah mengenali dulu apa yang sedang kamu rasakan. Itu membantu fitur lain memberi dukungan yang lebih pas.",
            tone="gentle",
            primary_action={"label": "Isi Mood Hari Ini", "href": "/santri/checkin"},
            secondary_action={"label": "Buka Ruang Tenang", "href": "/santri/relax"},
        )

    latest_score = _coerce_score(history[0]["score"] if history else today_checkin["score"])
    if latest_score <= 2:
        return RecommendationResponse(
            title="Hari ini layak diperlambat",
            summary="Mood terakhirmu menunjukkan hari yang cukup berat. Coba ambil bantuan yang paling menenangkan dulu, lalu lanjut ke dukungan manusia bila kamu butuh ditemani lebih dekat.",
            tone="supportive",
            primary_action={"label": "Masuk Ruang Tenang", "href": "/santri/relax"},
            secondary_action={"label": "Hubungi Guru BK", "href": "/santri/chat/bk"},
        )

    if not safety_plan:
        return RecommendationResponse(
            title="Simpan pegangan untuk hari yang berat",
            summary="Rencana Aman membantumu menyiapkan tanda awal, orang aman, dan langkah kecil yang bisa dipakai saat pikiran mulai terasa penuh.",
            tone="steady",
            primary_action={"label": "Buat Rencana Aman", "href": "/santri/safety-plan"},
            secondary_action={"label": "Tulis Jurnal", "href": "/santri/journal"},
        )

    if not journals:
        return RecommendationResponse(
            title="Taruh isi hati di tempat yang aman",
            summary="Kalau check-in sudah berjalan, jurnal bisa membantu kamu menangkap cerita yang lebih lengkap daripada angka mood saja.",
            tone="reflective",
            primary_action={"label": "Mulai Jurnal", "href": "/santri/journal"},
            secondary_action={"label": "Lihat Riwayat Curhat", "href": "/santri/history"},
        )

    week_ago = _now() - timedelta(days=7)
    wins_this_week = [
        item for item in wins
        if datetime.fromisoformat(item["created_at"]) >= week_ago
    ]
    if len(wins_this_week) < 2:
        return RecommendationResponse(
            title="Catat satu hal kecil yang tetap berhasil",
            summary="Kemenangan kecil membantu menyeimbangkan cara kita memandang hari. Tidak harus besar, yang penting nyata dan milikmu.",
            tone="uplifting",
            primary_action={"label": "Tambah Kemenangan Kecil", "href": "/santri/journal#wins"},
            secondary_action={"label": "Buka Coping Cards", "href": "/santri/relax#coping-cards"},
        )

    human_session = next((session for session in sessions if session["session_type"] == "human"), None)
    if human_session:
        return RecommendationResponse(
            title="Kamu sudah punya ruang percakapan yang aktif",
            summary="Kalau ada hal yang masih menggantung, kamu bisa lanjut dari sesi yang sama tanpa harus memulai semuanya dari awal.",
            tone="connected",
            primary_action={"label": "Lanjutkan Curhat", "href": "/santri/history"},
            secondary_action={"label": "Tulis Refleksi", "href": "/santri/journal"},
        )

    return RecommendationResponse(
        title="Pertahankan ritme yang sudah membantu",
        summary="Mood harianmu sudah punya fondasi yang lebih stabil. Hari ini cocok untuk menjaga ritme dengan napas tenang, jurnal singkat, atau satu coping card favoritmu.",
        tone="balanced",
        primary_action={"label": "Masuk Ruang Tenang", "href": "/santri/relax"},
        secondary_action={"label": "Lihat Riwayat Curhat", "href": "/santri/history"},
    )
