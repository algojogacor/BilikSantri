"""
encryption.py — Helper untuk Enkripsi Fernet
══════════════════════════════════════════
Digunakan untuk mengenkripsi data sensitif (display_name, isi jurnal, pesan chat).
Hanya file ini yang boleh mengimpor dan menggunakan Fernet.
"""

from cryptography.fernet import Fernet
from backend.config import settings

# Pre-initialize Fernet instance
_cipher_suite = Fernet(settings.encryption_key.encode('utf-8'))


def encrypt_text(text: str | None) -> str | None:
    """Mengenkripsi plain text menjadi string terenkripsi."""
    if text is None:
        return None
    return _cipher_suite.encrypt(text.encode('utf-8')).decode('utf-8')


def decrypt_text(encrypted_text: str | None) -> str | None:
    """Mendekripsi string terenkripsi kembali menjadi plain text."""
    if encrypted_text is None:
        return None
    return _cipher_suite.decrypt(encrypted_text.encode('utf-8')).decode('utf-8')
