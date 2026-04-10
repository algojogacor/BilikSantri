"""
auth.py — Router untuk Autentikasi (Group 3)
""" # Actually mood.py

"""
mood.py — Router untuk Daily Mood Check-In (Group 4)
════════════════════════════════════════════════════
Endpoint untuk merekam check-in harian, histori mood, 
dan streak gamifikasi.
"""

import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from backend.dependencies import require_role_santri
from backend.database import create_mood_log, get_mood_today, get_mood_history
from backend.models.mood import MoodCheckInRequest, MoodResponse, MoodStreakResponse
from backend.services.encryption import encrypt_text, decrypt_text

router = APIRouter(prefix="/api/mood", tags=["Mood"])


@router.post("/checkin", status_code=status.HTTP_201_CREATED)
async def submit_checkin(
    request_data: MoodCheckInRequest,
    current_user: Annotated[dict, Depends(require_role_santri)]
):
    """
    Kirim daily mood check-in.
    Memastikan santri hanya bisa check-in satu kali per hari.
    Catatan opsional dienkripsi.
    """
    user_id = current_user["id"]
    now = datetime.now(timezone.utc)
    today_date = now.strftime("%Y-%m-%d")

    # Pastikan belum check-in hari ini
    existing_checkin = await get_mood_today(user_id, today_date)
    if existing_checkin:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kamu sudah melakukan check-in hari ini."
        )

    # Enkripsi note opsional
    encrypted_note = encrypt_text(request_data.note) if request_data.note else None

    log_data = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "score": request_data.score,
        "note_encrypted": encrypted_note,
        "created_at": now.isoformat()
    }

    # Simpan ke db
    await create_mood_log(log_data)
    
    return {"detail": "Check-in berhasil disimpan."}


@router.get("/history", response_model=list[MoodResponse])
async def checkin_history(
    current_user: Annotated[dict, Depends(require_role_santri)]
):
    """
    Ambil semua riwayat check-in santri yang login.
    """
    user_id = current_user["id"]
    logs = await get_mood_history(user_id)
    
    response_data = []
    for log in logs:
        # Dekripsi note untuk dilihat kembali
        note = decrypt_text(log.get("note_encrypted")) if log.get("note_encrypted") else None
        response_data.append({
            "id": log["id"],
            "score": log["score"],
            "note": note,
            "created_at": log["created_at"]
        })
        
    return response_data


@router.get("/streak", response_model=MoodStreakResponse)
async def checkin_streak(
    current_user: Annotated[dict, Depends(require_role_santri)]
):
    """
    Menghitung jumlah check-in berurutan (streak).
    """
    user_id = current_user["id"]
    logs = await get_mood_history(user_id, limit=365) # Ambil riwayat tahun ini
    
    if not logs:
        return MoodStreakResponse(current_streak=0, has_checked_in_today=False, last_check_in=None)

    now_date = datetime.now(timezone.utc).date()
    
    # Periksa log hari ini
    first_log_date = datetime.fromisoformat(logs[0]["created_at"]).date()
    has_checked_in_today = (first_log_date == now_date)
    
    streak = 0
    # Streak berjalan jika hari ini sudah cekin atau kemarin adalah cekin terakhir
    expected_date = now_date if has_checked_in_today else (now_date - type(now_date).resolution * 1) # resolution * 1 == 1 day timedelta
    import datetime as dt

    expected_date = now_date if has_checked_in_today else (now_date - dt.timedelta(days=1))
    
    for log in logs:
        log_date = datetime.fromisoformat(log["created_at"]).date()
        if log_date == expected_date:
            streak += 1
            expected_date -= dt.timedelta(days=1)
        elif log_date > expected_date:
            continue # Kemungkinan data dobel db, abaikan
        else:
            break
            
    return MoodStreakResponse(
        current_streak=streak,
        has_checked_in_today=has_checked_in_today,
        last_check_in=logs[0]["created_at"]
    )
