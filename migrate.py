import asyncio
import os
import re
from backend.database import db, init_db, close_db

async def apply_migrations():
    print("Membaca dan menerapkan skema database...")
    await init_db()
    
    with open(os.path.join("migrations", "001_initial_schema.sql"), "r", encoding="utf-8") as f:
        sql_content = f.read()
        
    # Remove block comments
    sql_content = re.sub(r'/\*.*?\*/', '', sql_content, flags=re.DOTALL)
    # Remove line comments
    sql_content = re.sub(r'--.*', '', sql_content)
    
    # Process valid statements
    statements = [s.strip() for s in sql_content.split(';') if s.strip()]
    valid_statements = [s for s in statements if not s.upper().startswith('PRAGMA')]

    filtered_sql = ";\n".join(valid_statements) + ";"
    
    try:
        await db.run_migration(filtered_sql)
        print("✅ Seluruh tabel database berhasil dibangun!")
    except Exception as e:
        print(f"⚠️ Terjadi kesalahan saat migrasi: {e}")
        
    await close_db()

if __name__ == "__main__":
    asyncio.run(apply_migrations())
