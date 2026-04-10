# BilikSantri 🕌

> **Platform Konseling Digital untuk Institusi Pendidikan**  
> Versi 1.0.0 — Phase 1 MVP

---

## 🚀 Quick Start (Development)

### 1. Clone & Setup Environment

```bash
git clone <repo-url>
cd bilik-santri

# Salin template environment
cp .env.example .env
# Edit .env dan isi semua nilai yang diperlukan
```

### 2. Generate Security Keys

```bash
# Secret Key untuk JWT
python -c "import secrets; print(secrets.token_hex(32))"

# Fernet Key untuk enkripsi data
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Masukkan hasil output ke `.env` di `SECRET_KEY` dan `ENCRYPTION_KEY`.

### 3. Jalankan dengan Docker

```bash
# Production
docker compose up -d

# Development (hot-reload)
docker compose -f docker-compose.yml -f docker-compose.dev.yml up
```

### 4. Jalankan Lokal (tanpa Docker)

```bash
# Install dependencies
pip install -r requirements.txt

# Jalankan server
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

Buka browser di: **http://localhost:8000**  
API Docs (dev only): **http://localhost:8000/docs**

---

## 🏗️ Struktur Folder

```
bilik-santri/
├── backend/
│   ├── main.py          # Entry point FastAPI
│   ├── config.py        # SEMUA env vars dimuat di sini
│   ├── database.py      # Koneksi Turso + helpers
│   ├── dependencies.py  # Auth middleware
│   ├── routers/         # HTTP & WebSocket endpoints
│   ├── services/        # Business logic
│   ├── models/          # Pydantic schemas
│   └── utils/           # Helper utilities
├── frontend/
│   ├── static/          # CSS, JS, assets
│   └── templates/       # Jinja2 HTML templates
├── migrations/          # SQL migration files
├── .env.example         # Template variabel lingkungan
├── Dockerfile
└── docker-compose.yml
```

---

## ⚙️ Tech Stack

| Layer | Teknologi |
|---|---|
| Backend | Python 3.12 + FastAPI |
| Frontend | HTML5 + Tailwind CSS + HTMX + Alpine.js |
| Database | Turso (libSQL — SQLite di cloud) |
| Auth | JWT + HttpOnly Cookie |
| Enkripsi | Fernet (cryptography) |
| AI | Gemini API (default) — bisa diganti OpenAI/Ollama |
| Background Jobs | APScheduler |
| Deployment | Docker + Docker Compose |

---

## 🔑 Variabel Lingkungan Penting

Lihat `.env.example` untuk daftar lengkap. Variabel **wajib** untuk memulai:

| Variabel | Keterangan |
|---|---|
| `SECRET_KEY` | JWT secret (min. 32 karakter) |
| `ENCRYPTION_KEY` | Fernet key untuk enkripsi |
| `TURSO_DATABASE_URL` | URL database Turso |
| `TURSO_AUTH_TOKEN` | Token auth Turso |
| `GEMINI_API_KEY` | API key Gemini (jika `AI_PROVIDER=gemini`) |

---

## 🤝 White-label

Ubah 4 hal berikut untuk deploy ke institusi berbeda:

1. `.env`: ubah `APP_NAME`, `USER_LABEL`, `COUNSELOR_LABEL`, `PRIMARY_COLOR`
2. `.env`: ubah `AI_SYSTEM_PROMPT` sesuai persona institusi
3. `frontend/static/assets/logo.png`: ganti logo
4. `docker compose up` — selesai!

---

## 📋 Roadmap

- **Phase 1** ✅ Scaffolding, Auth, Mood Check-in, Chat AI, Chat BK, Dashboard BK
- **Phase 2** 🔄 Jurnal, Pojok Relaksasi, Analytics, Eskalasi Otomatis
- **Phase 3** 📅 PDF Reports, Manajemen Cohort, White-label UI, Testing

---

> *BilikSantri adalah platform pendukung kesehatan mental, bukan pengganti layanan konseling profesional.*
