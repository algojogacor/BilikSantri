"""
jwt_handler.py — Helper untuk JWT dan Hashing
═══════════════════════════════════════════
Menangani pembuatan token (access & refresh) serta bcrypt hashing.
"""

from datetime import datetime, timedelta, timezone
from passlib.context import CryptContext
from jose import JWTError, jwt
from backend.config import settings

# Setting Passlib untuk bcrypt
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Konstanta JWT
ALGORITHM = "HS256"


# ─── Password Hashing ───────────────────────────────────────────────────────
def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Memverifikasi kecocokan plain text password dengan hash bcrypt."""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Membuat hash bcrypt dengan cost factor (default 12 di fastapi/passlib)."""
    return pwd_context.hash(password)


# ─── Token Generation & Decoding ────────────────────────────────────────────
def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """Membuat JWT Access Token (biasanya berlaku pendek, ex: 15 menit)."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.secret_key, algorithm=ALGORITHM)
    return encoded_jwt


def create_refresh_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """Membuat JWT Refresh Token (biasanya panjang, ex: 7 hari)."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    
    to_encode.update({"exp": expire, "type": "refresh"})
    encoded_jwt = jwt.encode(to_encode, settings.secret_key, algorithm=ALGORITHM)
    return encoded_jwt


def decode_token(token: str) -> dict | None:
    """Mendekode token JWT dan memvalidasinya."""
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None
