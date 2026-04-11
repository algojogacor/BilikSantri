"""
mood_detector.py — ML-based Mood Detection untuk Santri
════════════════════════════════════════════════════════
Arsitektur Dua Lapis:
  Layer 1: HuggingFace Inference API
           Model: lxyuan/distilbert-base-multilingual-cased-sentiments-student
           → Sentiment baseline: positive / negative / neutral + confidence score
  Layer 2: Keyword Matching Bahasa Indonesia (hardcoded, zero-latency)
           → Emotion granular: sad, anxious, angry, crisis, homesick, lonely

Cara Pakai:
  result = await detect_mood("ustadz aku nangis terus ga tau kenapa")
  result.dominant_mood   → "sad"
  result.is_crisis       → False
  result.scores          → {"sad": 0.82, "anxious": 0.3, ...}
  result.sentiment       → "negative"
  result.confidence      → 0.91
  result.prompt_hint     → "...injected ke system prompt Gemini..."

Catatan: Dijalankan PARALEL dengan Gemini — tidak menambah latensi sama sekali.
"""

import os
import re
import asyncio
import logging
import httpx
from dataclasses import dataclass, field
from dotenv import load_dotenv
load_dotenv()

from backend.config import settings

logger = logging.getLogger("uvicorn")

# ─── HuggingFace Model Config ─────────────────────────────────────────────────
HF_API_URL = "https://router.huggingface.co/hf-inference/models/lxyuan/distilbert-base-multilingual-cased-sentiments-student"
HF_TIMEOUT = 10 

# ─── Keyword Database (Bahasa Indonesia) ─────────────────────────────────────
EMOTION_KEYWORDS: dict[str, list[str]] = {
    "crisis": [
        "capek hidup", "mau mati", "bunuh diri", "ga mau hidup", "menyakiti diri",
        "lebih baik aku ga ada", "pengen menghilang selamanya", "udah ga kuat",
        "gabisa lanjut", "mau ngakhirin", "pengen mati", "lelah hidup",
        "ga ada gunanya hidup", "lebih baik mati", "nyakitin diri sendiri",
        "ga sanggup lagi", "udah nyerah", "pengen pergi selamanya"
    ],
    "sad": [
        "nangis", "sedih", "menangis", "air mata", "patah hati", "hancur",
        "sakit hati", "kecewa", "putus asa", "terpuruk", "down", "galau",
        "nelangsa", "sendu", "pilu", "duka", "merana", "menderita"
    ],
    "anxious": [
        "takut", "khawatir", "cemas", "was-was", "gelisah", "panik", "deg-degan",
        "anxiety", "gugup", "stress", "tertekan", "overthinking", "mikirin terus",
        "gabisa tidur", "susah tidur", "kepikiran", "dag-dig-dug"
    ],
    "angry": [
        "marah", "benci", "kesal", "sebel", "dongkol", "emosi", "jengkel",
        "geram", "muak", "bete", "frustrasi", "gondok", "nyebelin", "nyalah"
    ],
    "homesick": [
        "kangen rumah", "kangen keluarga", "kangen ibu", "kangen ayah", "kangen mama",
        "kangen papa", "kangen adek", "kangen kakak", "pengen pulang",
        "rindu rumah", "rindu keluarga", "home sick", "pengen ketemu mama"
    ],
    "lonely": [
        "sendirian", "kesepian", "ga ada teman", "ga ada yang peduli", "diabaikan",
        "ditinggal", "ga dianggap", "ga ada yang ngerti", "merasa sendiri",
        "ngerasa asing", "ga punya teman", "terisolasi"
    ],
}

# Mood yang butuh prompt adjustment
MOOD_PROMPT_HINTS: dict[str, str] = {
    "crisis": (
        "⚠️ KRISIS TERDETEKSI. Santri menunjukkan tanda-tanda ingin menyakiti diri/bunuh diri. "
        "ATURAN MUTLAK: "
        "1. Respons HARUS SANGAT PENDEK (maksimal 3-4 kalimat). "
        "2. Jangan berikan nasihat, jangan salahkan perasaannya, dan JANGAN suruh mereka berjanji apa pun. "
        "3. Validasi rasa sakitnya secara singkat (misal: 'Aku dengar kamu sangat kesakitan...'). "
        "4. Tanyakan SATU pertanyaan spesifik: Apakah mereka sedang berada di tempat yang aman saat ini? "
        "5. Ingatkan bahwa Guru BK atau orang dewasa terpercaya siap membantu."
    ),
    "sad": (
        "Santri terdeteksi sedang sedih atau menangis. Naikkan kehangatan, lebih banyak validasi, "
        "kurangi humor. Dengarkan lebih banyak sebelum kasih perspektif."
    ),
    "anxious": (
        "Santri terdeteksi cemas atau gelisah. Gunakan kalimat yang menenangkan dan lambat. "
        "Hindari pertanyaan yang overwhelming. Fokus pada grounding."
    ),
    "angry": (
        "Santri terdeteksi marah atau kesal. Validasi rasa marahnya dulu sebelum apapun. "
        "Jangan langsung kasih solusi atau nasihat — itu akan terasa dismissif."
    ),
    "homesick": (
        "Santri terdeteksi rindu rumah atau keluarga. Normalisasi perasaan ini. "
        "Tunjukkan empati karena ini sangat umum di pesantren. Boleh cerita pengalaman serupa."
    ),
    "lonely": (
        "Santri terdeteksi merasa kesepian atau tidak dianggap. "
        "Tunjukkan kehadiran yang nyata — 'Ustadz di sini' lebih penting dari saran apapun."
    ),
    "positive": (
        "Santri terdeteksi dalam kondisi relatif baik. Bisa lebih santai dan natural. "
        "Bisa explore lebih dalam atau humor ringan jika sesuai."
    ),
}


# ─── Data Model ───────────────────────────────────────────────────────────────
@dataclass
class MoodResult:
    dominant_mood: str = "neutral"       # mood paling kuat terdeteksi
    sentiment: str = "neutral"           # positive / negative / neutral dari HF
    confidence: float = 0.0              # confidence HF model (0-1)
    scores: dict[str, float] = field(default_factory=dict)  # per-emotion scores
    is_crisis: bool = False              # flag krisis — dipakai untuk UI breathing widget
    prompt_hint: str = ""                # injected ke system prompt Gemini
    source: str = "keyword"             # "hf_api" | "keyword" | "default"


# ─── Layer 1: HuggingFace API ─────────────────────────────────────────────────
async def _call_hf_sentiment(text: str) -> dict | None:
    """
    Panggil HuggingFace Inference API untuk sentiment.
    Return: [{"label": "negative", "score": 0.91}, ...] atau None jika gagal.
    """
    # Ambil langsung dari .env biar pasti terbaca
    api_key = os.getenv("HUGGINGFACE_API_KEY") 
    
    if not api_key:
        logger.warning("Token HF kosong! Pastikan variabel HUGGINGFACE_API_KEY ada di .env")
        return None

    headers = {"Authorization": f"Bearer {api_key}"}

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                HF_API_URL,
                headers=headers,
                json={"inputs": text[:512]},  # max token limit
                timeout=HF_TIMEOUT
            )

            if response.status_code == 200:
                data = response.json()
                logger.info(f"HF JALAN: {data}")
                # HF returns [[{label, score}, ...]] — unwrap
                if isinstance(data, list) and data and isinstance(data[0], list):
                    return {item["label"]: item["score"] for item in data[0]}
                elif isinstance(data, list) and data:
                    return {item["label"]: item["score"] for item in data}

            elif response.status_code == 503:
                logger.info("HuggingFace model loading (cold start) — using keyword fallback.")
            else:
                logger.warning(f"HuggingFace API error {response.status_code}: {response.text[:200]}")

    except httpx.TimeoutException:
        logger.warning("HuggingFace API timeout — using keyword fallback.")
    except Exception as e:
        logger.warning(f"HuggingFace API exception: {e}")

    return None


# ─── Layer 2: Keyword Matching ────────────────────────────────────────────────
def _keyword_scan(text: str) -> dict[str, float]:
    """
    Scan teks santri untuk keyword emosi menggunakan RegEx (Word Boundary).
    Return score per mood (0-1).
    """
    text_lower = text.lower()
    scores: dict[str, float] = {}

    for mood, keywords in EMOTION_KEYWORDS.items():
        matches = 0
        for kw in keywords:
            # Gunakan \b agar pencarian presisi (misal: "mati" tidak ke-detect di kata "mematikan")
            pattern = r'\b' + re.escape(kw) + r'\b'
            if re.search(pattern, text_lower):
                matches += 1
                
        if matches > 0:
            scores[mood] = min(1.0, matches * 0.4)

    return scores


# ─── Main: detect_mood ────────────────────────────────────────────────────────
async def detect_mood(text: str) -> MoodResult:
    """
    Entry point utama. Jalankan HF API + keyword scan secara paralel.
    Combine hasil → return MoodResult.

    Dipanggil paralel dengan Gemini streaming — TIDAK memblokir respons AI.
    """
    if not text or not text.strip():
        return MoodResult()

    # Jalankan HF API dan keyword scan secara paralel
    hf_task = asyncio.create_task(_call_hf_sentiment(text))
    keyword_scores = _keyword_scan(text)

    hf_result = await hf_task  # tunggu HF (max HF_TIMEOUT detik)

    # ─── Crisis: cek keyword dulu, paling prioritas ───────────────────────────
    if "crisis" in keyword_scores and keyword_scores["crisis"] >= 0.4:
        return MoodResult(
            dominant_mood="crisis",
            sentiment="negative",
            confidence=keyword_scores["crisis"],
            scores=keyword_scores,
            is_crisis=True,
            prompt_hint=MOOD_PROMPT_HINTS["crisis"],
            source="keyword"
        )

    # ─── Gabungkan HF result dengan keyword scores ────────────────────────────
    sentiment = "neutral"
    hf_confidence = 0.0
    source = "keyword"

    if hf_result:
        # Map HF labels ke sentiment standard
        label_map = {"positive": "positive", "negative": "negative", "neutral": "neutral"}
        top_label = max(hf_result, key=hf_result.get)
        sentiment = label_map.get(top_label, "neutral")
        hf_confidence = hf_result.get(top_label, 0.0)
        source = "hf_api"

        # Augment keyword scores dengan sentiment HF
        if sentiment == "negative" and hf_confidence > 0.6:
            for mood in ["sad", "anxious", "angry", "lonely", "homesick"]:
                if mood not in keyword_scores:
                    keyword_scores[mood] = 0.0
                keyword_scores[mood] += hf_confidence * 0.2  # boost negatif mood

    # ─── Tentukan dominant mood ───────────────────────────────────────────────
    if keyword_scores:
        dominant_mood = max(keyword_scores, key=keyword_scores.get)
        confidence = keyword_scores[dominant_mood]
    elif sentiment == "positive":
        dominant_mood = "positive"
        confidence = hf_confidence
    elif sentiment == "negative":
        dominant_mood = "sad"  # default negatif → sad
        confidence = hf_confidence
    else:
        dominant_mood = "neutral"
        confidence = 0.5

    prompt_hint = MOOD_PROMPT_HINTS.get(dominant_mood, "")

    return MoodResult(
        dominant_mood=dominant_mood,
        sentiment=sentiment,
        confidence=round(confidence, 3),
        scores={k: round(v, 3) for k, v in keyword_scores.items()},
        is_crisis=False,
        prompt_hint=prompt_hint,
        source=source
    )