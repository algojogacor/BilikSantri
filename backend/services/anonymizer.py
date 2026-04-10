"""
anonymizer.py — Santri Identity Masking
═══════════════════════════════════════
Menyembunyikan identitas asli santri dari Guru BK dengan menggunakan
anonymous_id yang digenerate permanen di tabel users.
"""

def generate_alias(anonymous_id: str) -> str:
    """
    Mengubah UUID anonymous_id menjadi alias yang mudah dibaca.
    Contoh: 'Santri #a3f9'
    """
    if not anonymous_id:
        return "Santri #Unknown"
        
    # Ambil 4 karakter pertama dari UUID
    short_id = anonymous_id.replace('-', '')[:4].upper()
    return f"Santri #{short_id}"
