import asyncio
import uuid
from datetime import datetime, timezone

from backend.database import db, init_db, close_db
from backend.utils.jwt_handler import get_password_hash

async def seed_database():
    print("Membaca konfigurasi dan menyambungkan ke database Turso...")
    await init_db()
    
    # Generate UUID and Hashed Password for Santri
    santri_id = str(uuid.uuid4())
    santri_anon_id = str(uuid.uuid4())
    santri_password = get_password_hash("password123")
    now = datetime.now(timezone.utc).isoformat()

    # Data Santri
    print("Menyuntikkan data Santri (NIP/Username: 12345)...")
    try:
        await db.execute(
            """
            INSERT INTO users (id, username, password_hash, role, display_name, anonymous_id, is_active, created_at)
            VALUES (?, ?, ?, 'santri', ?, ?, 1, ?)
            """,
            [santri_id, "12345", santri_password, "Arya", santri_anon_id, now]
        )
        # Menambahkan santri context kosong agar tak terjadi referensi null di beberapa join walau bukan kewajiban mutlak awal
        await db.execute(
             "INSERT INTO santri_context (id, user_id, last_updated) VALUES (?, ?, ?)",
             [str(uuid.uuid4()), santri_id, now]
        )
        print("✅ Berhasil memasukkan Santri: Arya")
    except Exception as e:
        print(f"⚠️ Gagal atau data Santri sudah ada: {e}")

    # Generate UUID and Hashed Password for Guru BK
    bk_id = str(uuid.uuid4())
    bk_anon_id = str(uuid.uuid4())
    bk_password = get_password_hash("password123")

    # Data Guru BK
    print("Menyuntikkan data Guru BK (NIP/Username: 99999)...")
    try:
        await db.execute(
            """
            INSERT INTO users (id, username, password_hash, role, display_name, anonymous_id, is_active, created_at)
            VALUES (?, ?, ?, 'bk', ?, ?, 1, ?)
            """,
            [bk_id, "99999", bk_password, "Guru BK", bk_anon_id, now]
        )
        print("✅ Berhasil memasukkan Guru BK")
    except Exception as e:
        print(f"⚠️ Gagal atau data BK sudah ada: {e}")

    await close_db()
    
    print("\n🎉 Seeding Selesai!")
    print("="*40)
    print("Silakan buka browser Anda di: http://127.0.0.1:8000/login")
    print("Kredensial Santri -> Username: 12345 | Password: password123")
    print("Kredensial BK     -> Username: 99999 | Password: password123")
    print("="*40)
    
if __name__ == "__main__":
    asyncio.run(seed_database())
