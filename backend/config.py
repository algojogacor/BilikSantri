"""
config.py — BilikSantri Single Source of Truth
════════════════════════════════════════════════
ATURAN: Semua environment variable HANYA dimuat di file ini.
Modul lain harus import dari sini — tidak boleh pakai os.getenv() langsung.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Semua konfigurasi aplikasi BilikSantri.
    Otomatis dibaca dari environment variables atau file .env
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Abaikan env vars yang tidak terdefinisi di sini
    )

    # ─── WHITE-LABEL & IDENTITAS ──────────────────────────────────────────────
    app_name: str = Field(default="BilikSantri", description="Nama aplikasi")
    app_tagline: str = Field(default="Ruang Aman untuk Berbagi")
    institution_type: Literal["pesantren", "sekolah", "kampus", "perusahaan"] = Field(
        default="pesantren"
    )
    user_label: str = Field(default="Santri", description="Sebutan pengguna santri")
    counselor_label: str = Field(default="Guru BK", description="Sebutan konselor")
    primary_color: str = Field(default="#1B4F72")
    accent_color: str = Field(default="#148F77")
    logo_path: str = Field(default="static/assets/logo.png")

    # ─── SERVER ───────────────────────────────────────────────────────────────
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000)
    debug: bool = Field(default=False)

    # ─── KEAMANAN ─────────────────────────────────────────────────────────────
    secret_key: str = Field(
        ...,
        min_length=32,
        description="Secret key untuk JWT — wajib diubah dari default!",
    )
    encryption_key: str = Field(
        ...,
        description="Fernet key untuk enkripsi data sensitif — wajib diubah!",
    )
    access_token_expire_minutes: int = Field(default=15)
    refresh_token_expire_days: int = Field(default=7)
    session_timeout_minutes: int = Field(default=30)

    # ─── DATABASE ─────────────────────────────────────────────────────────────
    turso_database_url: str = Field(
        default="libsql://placeholder.turso.io",
        description="URL Turso libSQL database — wajib diisi untuk fase DB",
    )
    turso_auth_token: str = Field(
        default="placeholder-token",
        description="Auth token Turso — wajib diisi untuk fase DB",
    )

    # ─── AI PROVIDER ──────────────────────────────────────────────────────────
    ai_provider: Literal["gemini", "openai", "ollama"] = Field(default="gemini")
    ai_model_name: str = Field(default="gemini-2.0-flash")
    gemini_api_key: str | None = Field(default=None)
    openai_api_key: str | None = Field(default=None)
    ollama_base_url: str = Field(default="http://localhost:11434")
    
    # ─── GROQ FALLBACK ────────────────────────────────────────────────────────
    groq_api_key_1: str | None = Field(default=None)
    groq_api_key_2: str | None = Field(default=None)
    groq_api_key_3: str | None = Field(default=None)
    groq_model: str = Field(default="llama-3.3-70b-versatile")
    ai_system_prompt: str = Field(
        default=(
            "Kamu adalah konselor digital yang empatik dan bijak bernama Ustadz Faza. "
            "Kamu mendengarkan dengan penuh perhatian, merespons dengan lembut, dan selalu "
            "menyisipkan perspektif nilai-nilai Islami yang menenangkan seperti tawakkal, "
            "sabar, dan dzikir. Kamu tidak mendiagnosis kondisi medis. Jika pengguna "
            "mengindikasikan krisis serius, selalu dorong mereka untuk berbicara langsung "
            "dengan konselor manusia."
        )
    )

    # ─── MEMORI AI ────────────────────────────────────────────────────────────
    ai_context_summary_enabled: bool = Field(default=True)
    ai_context_max_tokens: int = Field(default=500)
    ai_context_update_trigger: Literal["session_end", "daily"] = Field(
        default="session_end"
    )

    # ─── FEATURE FLAGS ────────────────────────────────────────────────────────
    feature_ai_chat: bool = Field(default=True)
    feature_journal: bool = Field(default=True)
    feature_relax: bool = Field(default=True)
    feature_escalation: bool = Field(default=True)

    # ─── ESKALASI ─────────────────────────────────────────────────────────────
    escalation_threshold_days: int = Field(
        default=3, description="Jumlah hari mood rendah berturut-turut sebelum eskalasi"
    )
    escalation_mood_score: int = Field(
        default=2, description="Nilai mood maksimal yang memicu eskalasi"
    )

    # ─── EMAIL ALERT ──────────────────────────────────────────────────────────
    email_alert_enabled: bool = Field(default=False)
    smtp_host: str = Field(default="")
    smtp_port: int = Field(default=587)
    smtp_user: str = Field(default="")
    smtp_password: str = Field(default="")
    alert_recipient_email: str = Field(default="")

    # Cloudinary untuk media Ruang Tenang
    cloudinary_cloud_name: str = Field(default="")
    cloudinary_api_key: str = Field(default="")
    cloudinary_api_secret: str = Field(default="")
    cloudinary_folder: str = Field(default="biliksantri/ruang-tenang")

    # ─── LAPORAN MINGGUAN ─────────────────────────────────────────────────────
    weekly_report_enabled: bool = Field(default=True)
    weekly_report_day: Literal[
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
    ] = Field(default="friday")

    # ─── MANAJEMEN DATA & HAPUS AKUN ──────────────────────────────────────────
    bootstrap_admin_username: str = Field(default="")
    bootstrap_admin_password: str = Field(default="")
    bootstrap_admin_display_name: str = Field(default="Admin Utama")
    allow_public_register: bool = Field(default=False)
    allow_self_delete: bool = Field(default=True)
    soft_delete_grace_period_days: int = Field(default=30)
    deletion_requires_confirmation: bool = Field(default=True)
    data_retention_audit_log: str = Field(default="forever")

    # ─── RATE LIMITING ────────────────────────────────────────────────────────
    login_rate_limit: str = Field(default="5/minute")
    register_rate_limit: str = Field(default="3/minute")
    password_change_rate_limit: str = Field(default="3/minute")

    # ─── VALIDATORS ───────────────────────────────────────────────────────────
    @field_validator("debug", mode="before")
    @classmethod
    def parse_debug_mode(cls, v):
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            normalized = v.strip().lower()
            if normalized in {"1", "true", "yes", "on", "dev", "debug", "development"}:
                return True
            if normalized in {"0", "false", "no", "off", "prod", "production", "release"}:
                return False
        return v

    @field_validator("secret_key")
    @classmethod
    def secret_key_must_be_strong(cls, v: str) -> str:
        insecure_defaults = {
            "ganti_dengan_string_acak_64_karakter_WAJIB_DIGANTI",
            "ganti_dengan_string_acak_64_karakter",
            "secret",
            "changeme",
        }
        if v in insecure_defaults:
            raise ValueError(
                "SECRET_KEY tidak boleh menggunakan nilai default! "
                "Generate key baru dengan: python -c \"import secrets; print(secrets.token_hex(32))\""
            )
        return v

    @field_validator("encryption_key")
    @classmethod
    def encryption_key_must_be_valid(cls, v: str) -> str:
        insecure_defaults = {
            "ganti_dengan_fernet_key_valid_WAJIB_DIGANTI",
            "ganti_dengan_fernet_key_valid",
        }
        if v in insecure_defaults:
            raise ValueError(
                "ENCRYPTION_KEY tidak boleh menggunakan nilai default! "
                "Generate Fernet key dengan: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            )
        return v

    @field_validator("ai_provider")
    @classmethod
    def validate_ai_key_present(cls, v: str) -> str:
        # Validasi ini dijalankan di property, bukan di sini
        # karena kita tidak bisa cross-validate fields mudah di pydantic v2
        return v

    # ─── COMPUTED PROPERTIES ──────────────────────────────────────────────────
    @property
    def is_db_configured(self) -> bool:
        """True jika Turso DB sudah dikonfigurasi dengan nilai nyata."""
        placeholders = {"placeholder-token", "placeholder-token-dev", ""}
        return (
            "placeholder" not in self.turso_database_url
            and self.turso_auth_token not in placeholders
        )

    @property
    def is_development(self) -> bool:
        """True jika aplikasi berjalan di mode development."""
        return self.debug

    @property
    def ai_api_key(self) -> str | None:
        """Kembalikan API key yang relevan berdasarkan AI_PROVIDER."""
        if self.ai_provider == "gemini":
            return self.gemini_api_key
        elif self.ai_provider == "openai":
            return self.openai_api_key
        return None  # ollama tidak perlu API key

    @property
    def app_info(self) -> dict:
        """Info ringkas aplikasi untuk di-inject ke template."""
        return {
            "name": self.app_name,
            "tagline": self.app_tagline,
            "user_label": self.user_label,
            "counselor_label": self.counselor_label,
            "primary_color": self.primary_color,
            "accent_color": self.accent_color,
            "logo_path": self.logo_path,
            "institution_type": self.institution_type,
        }


@lru_cache
def get_settings() -> Settings:
    """
    Singleton settings — hanya dibuat sekali.
    Gunakan ini di seluruh aplikasi:

        from backend.config import get_settings
        settings = get_settings()
    """
    return Settings()


# Instance siap pakai untuk import langsung
settings = get_settings()
