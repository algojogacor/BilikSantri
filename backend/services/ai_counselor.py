"""
ai_counselor.py — AI Integration Helper with Groq Fallback
════════════════════════════════════════════════════════════
"""
import logging
import httpx
import google.generativeai as genai
from backend.config import settings

logger = logging.getLogger("uvicorn")

# Konfigurasi Global Gemini
if settings.ai_api_key:
    genai.configure(api_key=settings.ai_api_key)

SYSTEM_PROMPT = settings.ai_system_prompt

def get_chat_session(history: list[dict]):
    """
    Membangun instance chat Gemini.
    Format history untuk gemini: [{'role': 'user'|'model', 'parts': ['text']}]
    """
    model = genai.GenerativeModel(
        model_name=settings.ai_model_name,
        system_instruction=SYSTEM_PROMPT,
        tools=None
    )
    
    formatted_history = []
    for msg in history:
        role = "user" if msg["sender"] == "santri" else "model"
        formatted_history.append({"role": role, "parts": [msg["content"]]})
        
    return model.start_chat(history=formatted_history)

async def fallback_to_groq(prompt: str, history: list[dict], is_summarize: bool = False) -> str:
    """Fallback ke Groq (OpenAI-compatible) secara iteratif ke 3 slot API Key."""
    keys = [settings.groq_api_key_1, settings.groq_api_key_2, settings.groq_api_key_3]
    keys = [k for k in keys if k] # Filter out missing keys
    
    if not keys:
        logger.warning("Groq API keys are not configured. Cannot fallback.")
        return "Maaf, sistem AI sedang offline saat ini. Mohon tinggalkan pesan atau hubungi Guru BK."
        
    messages = [{"role": "system", "content": SYSTEM_PROMPT if not is_summarize else "Anda adalah asisten peringkas AI."}]
    
    for msg in history:
        role = "user" if msg["sender"] == "santri" else "assistant"
        messages.append({"role": role, "content": msg["content"]})
        
    if prompt:
        messages.append({"role": "user", "content": prompt})
        
    payload = {
        "model": settings.groq_model,
        "messages": messages,
        "temperature": 0.5
    }
    
    async with httpx.AsyncClient() as client:
        for index, key in enumerate(keys):
            try:
                response = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=payload,
                    timeout=15.0
                )
                if response.status_code == 200:
                    data = response.json()
                    return data["choices"][0]["message"]["content"]
                elif response.status_code == 429:
                    logger.warning(f"Groq API Key {index+1} Rate Limited. Trying next...")
                    continue
                else:
                    logger.warning(f"Groq API error on Key {index+1}: {response.text}")
                    continue
            except Exception as e:
                 logger.warning(f"Groq request exception on Key {index+1}: {e}")
                 continue
                 
    return "Maaf, seluruh jaringan AI sedang sibuk. Mohon tinggalkan pesan ini untuk dibaca oleh Guru BK langsung."

async def generate_reply(user_input: str, user_context: str, history: list[dict]) -> str:
    """Mengirim pesan ke Gemini dan fallback ke Groq jika gagal."""
    prompt = user_input
    has_prior_santri_message = any(msg.get("sender") == "santri" for msg in history)
    if not has_prior_santri_message and user_context != "Belum ada riwayat informasi untuk santri ini.":
         prompt = f"[Konteks sistem: {user_context}]\n\nSantri: {user_input}"
         
    try:
        if not settings.ai_api_key:
             raise ValueError("API Key layanan utama kosong.")
        
        chat = get_chat_session(history)
        response = await chat.send_message_async(prompt)
        return response.text
    except Exception as e:
        logger.error(f"Gemini API Error: {e}. Mengalihkan ke Groq...")
        return await fallback_to_groq(prompt, history)

async def summarize_chat(history_text: str, current_context: str) -> str:
    """Meringkas percakapan saat chat ditutup untuk disimpan ke santri_context."""
    prompt = (
        "Sebagai sistem AI, ringkas poin penting dari curhatan santri ini untuk referensi sesi mendatang. "
        "Jangan sertakan diagnosis. Fokus pada keluhan, perasaan, dan apa yang sedang dialami santri. "
        "Gabungkan dengan konteks sebelumnya secara koheren.\n\n"
        f"Konteks Sebelumnya:\n{current_context}\n\n"
        f"Percakapan Terbaru:\n{history_text}\n\n"
        "Ringkasan baru (maksimal 2-3 paragraf):"
    )
    
    try:
        if not settings.ai_api_key:
             raise ValueError("API Key layanan utama kosong.")
             
        model = genai.GenerativeModel(model_name=settings.ai_model_name)
        response = await model.generate_content_async(prompt)
        return response.text
    except Exception as e:
        logger.error(f"Gemini Summarization Error: {e}. Mengalihkan ke Groq...")
        return await fallback_to_groq(prompt, [], is_summarize=True)
