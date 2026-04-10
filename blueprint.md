# 📋 BLUEPRINT LENGKAP — BilikSantri v1.1
### Platform Konseling Digital untuk Institusi Pendidikan

---

## 1. RINGKASAN EKSEKUTIF

BilikSantri adalah platform konseling digital yang dirancang untuk menjawab tantangan kesehatan mental di lingkungan pendidikan berbasis asrama. Dibangun sebagai Web Application agar dapat diakses melalui perangkat apa pun — termasuk komputer laboratorium — tanpa instalasi.

**Masalah yang diselesaikan:**
- Santri enggan minta bantuan karena takut kehilangan privasi
- Guru BK tidak punya sistem untuk memantau tren emosi secara proaktif
- Tidak ada medium aman untuk curhat antara santri dan konselor
- Krisis mental sering tidak terdeteksi hingga kondisi memburuk
- Data santri yang sudah lulus menumpuk tanpa mekanisme pembersihan yang terstruktur

**Catatan White-label:** Seluruh nama produk, teks, prompt AI, warna, dan terminologi institusi dikonfigurasi via environment variables. Bisa diubah dari "BilikSantri untuk Pesantren" → "WellSpace untuk SMA" → konseling korporat tanpa mengubah satu baris kode inti.

---

## 2. ARSITEKTUR & TECH STACK

| Layer | Teknologi | Alasan |
|---|---|---|
| Frontend | HTML5 + Tailwind CSS + HTMX | Server-rendered, ringan, tanpa build step, cocok koneksi lambat |
| Enhancement | Alpine.js | Reactivity ringan untuk interaksi lokal tanpa full framework |
| Backend | Python + FastAPI | Full async/await, performa tinggi, auto OpenAPI docs |
| Database | Turso (libSQL) | SQLite-compatible di cloud, gratis tier murah, familiar lokal |
| AI Provider | Gemini API (default) | Configurable — bisa diganti OpenAI/Ollama via .env |
| Real-time | WebSocket (FastAPI native) | Efisien untuk chat BK-Santri |
| Auth | JWT + HttpOnly Cookie | Stateless, aman dari XSS, multi-role |
| Enkripsi | Fernet (cryptography lib) | Enkripsi isi chat, jurnal, dan context di database |
| Background Jobs | APScheduler (in-process) | Eskalasi otomatis + laporan mingguan + hard delete terjadwal |
| Template | Jinja2 | SSR native dengan FastAPI |
| Deployment | Docker + Docker Compose | Satu perintah deploy di VPS atau cloud manapun |

**Diagram Arsitektur:**
```
[ Browser Santri / Browser BK ]
         | (HTTPS)
[ FastAPI Server — Jinja2 + HTMX + WebSocket ]
    |              |               |
[ Turso DB ]  [ Gemini API ]  [ Static Files ]
    |
[ APScheduler — Eskalasi / Laporan / Hard Delete / Context Update ]
```

**White-label dalam 4 langkah:**
1. Salin `.env.example` → `.env`
2. Ubah `APP_NAME`, `INSTITUTION_TYPE`, `USER_LABEL`, `PRIMARY_COLOR`, `AI_SYSTEM_PROMPT`
3. Ganti logo di `static/assets/`
4. `docker compose up` — selesai

---

## 3. FITUR LENGKAP

### 3.1 Sisi Santri / Pengguna

**Login & Onboarding**
- Login dengan NIS/username yang diberikan institusi (tidak ada self-register)
- Consent screen — penjelasan anonimitas dan batas privasi yang jelas sebelum masuk

**Daily Mood Check-In**
- Indikator mood visual 5 level (Sangat Sedih → Sangat Senang) dengan ikon islami
- Catatan singkat opsional (maks. 200 karakter)
- Streak counter — gamifikasi ringan untuk konsistensi check-in
- Reminder halus jika belum check-in hari itu

**Jurnal Harian Pribadi**
- Ruang menulis bebas yang 100% privat — tidak pernah dikirim ke siapapun
- Konten dienkripsi di database (BK pun tidak bisa membaca)
- Riwayat jurnal bisa dilihat dan dihapus sendiri
- Berfungsi sebagai "katup tekanan" sebelum memutuskan curhat ke BK

**Bilik Curhat — Mode AI Counselor**
- Chat dengan AI yang diprompt dengan nilai psikologi Islami
- AI "mengingat" konteks santri lintas sesi via `santri_context` — tanpa vector embedding
- Conversation starters tematik: kangen keluarga, stress hafalan, konflik teman kamar, dsb.
- Riwayat percakapan tersimpan per sesi
- AI tidak pernah mendiagnosis — selalu dorong konsultasi manusia jika kondisi serius
- BK dapat membaca ringkasan percakapan AI (tanpa identitas asli) sebagai konteks
- Setelah sesi selesai, APScheduler otomatis update ringkasan konteks santri

**Bilik Curhat — Mode Guru BK (Anonim)**
- Santri tampil sebagai "Santri #XXX" secara default
- Tombol "Ungkap Identitas" — santri memilih sendiri apakah ingin dikenal BK
- Real-time chat via WebSocket
- Notifikasi ketika BK membalas
- Santri bisa menutup tiket sendiri jika sudah merasa terselesaikan

**Pojok Relaksasi**
- Artikel ringan tentang kesehatan mental dari perspektif Islam
- Doa dan dzikir harian dengan transliterasi + terjemahan
- Audio murottal streaming (link eksternal)
- Tasbih digital — counter dzikir dengan pilihan dzikir populer
- Timer Muroja'ah / Istirahat (Pomodoro Islami: 25 menit fokus, 5 menit istirahat)

**Hapus Akun Mandiri**
- Santri dapat mengajukan penghapusan akun sendiri dari halaman profil
- Masuk ke grace period 30 hari (soft delete) — masih bisa di-recover oleh Admin
- Setelah 30 hari, hard delete otomatis berjalan via APScheduler
- Jika `ALLOW_SELF_DELETE=false` di `.env`, fitur ini disembunyikan dari UI

---

### 3.2 Sisi Guru BK / Admin Konselor

**Dashboard Analitik**
- Grafik tren mood harian/mingguan per asrama/kelas/cohort
- Heatmap kondisi emosional keseluruhan institusi
- Statistik: rata-rata mood, jumlah check-in, jumlah sesi aktif
- **RED FLAG ALERT:** peringatan otomatis jika santri mood ≤ 2 selama 3 hari berturut-turut
- Ekspor data ke CSV/PDF untuk laporan pimpinan

**Inbox Konseling**
- Daftar tiket aktif dari santri anonim
- Real-time chat via WebSocket — tidak perlu refresh
- Indikator apakah santri masih anonim atau sudah ungkap identitas
- Riwayat percakapan AI santri tersedia sebagai konteks tambahan
- Quick reply templates untuk respons umum

**Manajemen Kasus**
- Tandai tiket: `Selesai` / `Butuh Tindak Lanjut` / `Perlu Panggilan Langsung`
- Catatan internal per kasus (tidak terlihat santri)
- Riwayat lengkap semua kasus per santri (jika identity revealed)
- Filter dan cari tiket berdasarkan status, tanggal, keyword

**Laporan Mingguan Otomatis**
- Digenerate otomatis setiap Jumat malam via APScheduler
- Isi: tren mood minggu ini, kasus baru, kasus diselesaikan, santri perlu perhatian
- Format PDF — bisa langsung diserahkan ke pimpinan
- Bisa diunduh kapan saja dari panel BK

**Manajemen Pengguna**
- Tambah / nonaktifkan akun santri
- Import massal santri via CSV
- Reset password santri
- Kelola konten Pojok Relaksasi (tambah/edit artikel dan doa)
- Hapus satu akun santri beserta seluruh datanya (soft delete → hard delete)
- Hapus beberapa akun sekaligus via multi-select

**Manajemen Cohort (Angkatan/Label)**
- Buat label angkatan: "Angkatan 2022", "Kelas XII IPA", "Divisi A", dsb.
- Setiap santri bisa dilekatkan ke satu cohort saat dibuat atau diimport
- Reset satu angkatan penuh: soft delete semua akun dalam cohort tersebut sekaligus
- Sistem tampilkan konfirmasi: jumlah akun, sesi, dan data yang akan dihapus
- Admin wajib ketik ulang nama label sebagai verifikasi sebelum eksekusi
- Cohort record sendiri tidak dihapus — tetap ada sebagai histori institusi

---

## 4. SISTEM MEMORI AI (Konteks per Santri)

### Pendekatan: Profil Konteks — tanpa Vector Embedding

Vector embedding (RAG, pgvector) adalah solusi untuk jutaan dokumen. Untuk skala pesantren, pendekatannya jauh lebih efisien: **ringkasan naratif terstruktur** yang di-update otomatis setelah setiap sesi, lalu di-inject ke system prompt sesi berikutnya.

### Cara Kerja

```
Sesi 1 selesai
  → APScheduler membaca riwayat chat sesi 1
  → Kirim ke AI: "Buat ringkasan konteks santri ini dalam 3-5 kalimat"
  → Simpan hasil ke tabel santri_context

Sesi 2 dimulai
  → System prompt = AI_SYSTEM_PROMPT + isi santri_context
  → AI langsung "kenal" santri tanpa perlu baca seluruh riwayat dari awal
```

### Contoh Isi `summary` di `santri_context`

```
Santri ini sering mengalami stres saat menjelang ujian hafalan.
Pernah bercerita soal konflik dengan teman sekamar di sesi ketiga.
Merespons baik ketika diingatkan tentang konsep tawakkal dan sabar.
Mood cenderung rendah di hari Senin. Belum pernah ungkap identitas ke BK.
```

### Batas Konteks

- Summary dibatasi `AI_CONTEXT_MAX_TOKENS` (default: 500 token) agar tidak membengkak
- Setiap update, AI menggabungkan summary lama + insight baru → tulis ulang ringkasan
- Santri tidak bisa melihat isi `santri_context` secara langsung — ini data internal sistem

---

## 5. SISTEM HAPUS DATA & MANAJEMEN COHORT

### Hierarki Siapa Bisa Hapus Apa

| Aktor | Dapat Menghapus |
|---|---|
| Santri sendiri | Akun diri sendiri + seluruh datanya (jika `ALLOW_SELF_DELETE=true`) |
| Guru BK | Satu akun santri + seluruh datanya |
| Admin BK | Beberapa akun sekaligus (multi-select) |
| Admin BK | Satu angkatan/cohort penuh sekaligus |

### Dua Tahap Penghapusan

**Soft Delete** (langsung saat aksi hapus dieksekusi):
- `is_active = 0`, `deleted_at` diisi timestamp
- Akun tidak bisa login, tidak muncul di dashboard
- Data masih ada di DB selama grace period
- Admin masih bisa recover dalam batas waktu

**Hard Delete** (otomatis via APScheduler setelah grace period habis):
- Hapus semua: messages, journals, mood_logs, santri_context, escalations, chat_sessions
- Record di `users` tidak dihapus — diganti jadi ghost: `username → deleted_[uuid]`, `display_name → [Akun Dihapus]`
- `anonymous_id` tetap ada untuk menjaga integritas `audit_logs`
- `audit_logs` **tidak pernah dihapus** — termasuk oleh Admin sekalipun

### Flow Hapus Per Angkatan

```
Admin pilih cohort "Angkatan 2022"
  → Sistem tampilkan preview:
     "87 akun • 1.240 sesi chat • 3.400 mood logs akan dihapus"
  → Admin ketik ulang nama cohort sebagai konfirmasi
  → Soft delete semua akun dalam cohort
  → APScheduler jadwalkan hard delete sesuai SOFT_DELETE_GRACE_PERIOD_DAYS
  → Dicatat di audit_logs: actor, jumlah akun, timestamp
```

### Yang Tidak Boleh Dihapus

- `audit_logs` — jejak aksi tidak bisa dihapus siapapun
- Record cohort itu sendiri — hanya akunnya yang dihapus, label angkatan tetap ada
- Data agregat dashboard analitik yang sudah dianonimkan

---

## 6. ALUR PENGGUNA (USER FLOW)

### Alur Santri
1. Buka BilikSantri di browser
2. Login menggunakan NIS + password (diberikan BK)
3. Sistem cek: sudah check-in mood hari ini? Jika belum → tampilkan halaman check-in
4. Santri pilih mood (1–5) dan opsional tulis catatan
5. Masuk dashboard: pilihan Bilik Curhat / Jurnal / Pojok Relaksasi
6. Jika Bilik Curhat → pilih Mode AI atau Mode BK
7. Mode AI: chat dimulai, AI membuka dengan konteks yang relevan jika ada riwayat sebelumnya
8. Mode BK: tiket dibuat, santri chat secara anonim
9. Sesi AI selesai → APScheduler update `santri_context` di background
10. Logout kapan saja — sesi tersimpan, bisa dilanjutkan berikutnya

### Alur Guru BK
1. Login dengan akun role BK/Admin
2. Dashboard: lihat notifikasi RED FLAG dan tiket baru
3. Buka Inbox → pilih tiket santri
4. Baca konteks: riwayat mood + ringkasan AI (jika ada)
5. Balas pesan — santri terima notifikasi real-time
6. Tandai status kasus setelah selesai
7. Setiap Jumat: unduh/kirim laporan mingguan ke pimpinan

### Alur Eskalasi Otomatis
```
Trigger : Santri mood ≤ 2 selama N hari berturut-turut (N dari .env)
Aksi 1  : Tiket eskalasi otomatis muncul di inbox BK
Aksi 2  : Notifikasi merah di dashboard BK
Aksi 3  : AI proaktif menanyakan kondisi di sesi berikutnya
Aksi 4  : Email ke BK (jika EMAIL_ALERT_ENABLED=true)
Catatan : Anonimitas tetap terjaga — BK hanya tahu "Santri #XXX perlu perhatian"
```

### Alur Hapus Akun oleh Santri
```
Santri buka Profil → klik "Hapus Akun Saya"
  → Konfirmasi: "Semua data kamu akan dihapus permanen dalam 30 hari"
  → Santri ketik ulang username sebagai konfirmasi
  → Soft delete — logout otomatis
  → Jika menyesal, hubungi BK/Admin untuk recover dalam 30 hari
  → Setelah 30 hari: APScheduler jalankan hard delete
```

### Alur Hapus Angkatan oleh Admin
```
Admin → Manajemen Cohort → pilih "Angkatan 2022"
  → Klik "Reset Angkatan Ini"
  → Preview data yang akan dihapus ditampilkan
  → Admin ketik nama cohort untuk konfirmasi
  → Soft delete semua akun → terjadwal hard delete
  → Audit log dicatat
```

---

## 7. STRUKTUR FOLDER

```
bilik-santri/
├── backend/
│   ├── main.py                        # Entry point FastAPI
│   ├── config.py                      # SEMUA env vars dimuat di sini — baris pertama
│   ├── database.py                    # Koneksi Turso + helper queries
│   ├── dependencies.py                # Auth middleware, get_current_user
│   │
│   ├── routers/
│   │   ├── auth.py                    # Login, logout, refresh token
│   │   ├── mood.py                    # Check-in & riwayat mood
│   │   ├── chat.py                    # WebSocket + REST chat API
│   │   ├── journal.py                 # Jurnal pribadi terenkripsi
│   │   ├── bk_dashboard.py            # Analytics & manajemen kasus
│   │   ├── relax.py                   # Konten Pojok Relaksasi
│   │   └── admin.py                   # Manajemen user, cohort, import CSV, hapus akun
│   │
│   ├── services/
│   │   ├── ai_counselor.py            # Gemini/OpenAI/Ollama integration
│   │   ├── context_manager.py         # Update & inject santri_context (memori AI)
│   │   ├── escalation.py              # Logic eskalasi otomatis
│   │   ├── anonymizer.py              # Generate & resolve Santri #XXX IDs
│   │   ├── encryption.py              # Fernet encrypt/decrypt helper
│   │   ├── deletion_service.py        # Soft delete, hard delete, restore, cohort reset
│   │   ├── report_generator.py        # PDF laporan mingguan
│   │   └── scheduler.py               # APScheduler: eskalasi, laporan, hard delete, context update
│   │
│   ├── models/
│   │   ├── user.py                    # Pydantic schemas User & Cohort
│   │   ├── mood.py                    # Pydantic schemas Mood
│   │   ├── chat.py                    # Pydantic schemas Chat/Session
│   │   ├── context.py                 # Pydantic schemas SantriContext
│   │   └── relax.py                   # Pydantic schemas Content
│   │
│   └── utils/
│       ├── jwt_handler.py
│       └── csv_importer.py
│
├── frontend/
│   ├── static/
│   │   ├── css/                       # Custom CSS (override Tailwind)
│   │   ├── js/                        # Alpine.js components
│   │   └── assets/                    # Logo, icons → GANTI INI untuk white-label
│   └── templates/
│       ├── base.html                  # Layout utama (navbar, footer)
│       ├── santri/                    # Halaman-halaman santri
│       │   ├── dashboard.html
│       │   ├── checkin.html
│       │   ├── chat_ai.html
│       │   ├── chat_bk.html
│       │   ├── journal.html
│       │   ├── relax.html
│       │   └── profile.html           # Termasuk opsi hapus akun
│       ├── bk/                        # Halaman-halaman BK/Admin
│       │   ├── dashboard.html
│       │   ├── inbox.html
│       │   ├── case_detail.html
│       │   ├── users.html
│       │   ├── cohorts.html           # Manajemen angkatan + reset cohort
│       │   ├── deletion_queue.html    # Akun dalam grace period
│       │   └── reports.html
│       └── components/                # Reusable Jinja2 partials
│
├── migrations/                        # SQL migration files (urut bernomor)
├── .env.example                       # Template SEMUA variabel — wajib lengkap
├── docker-compose.yml
├── Dockerfile
└── README.md
```

---

## 8. SKEMA DATABASE (Turso / libSQL)

> Semua kolom teks sensitif disimpan **terenkripsi Fernet**. Primary key UUID v4.

**Tabel: cohorts**
```sql
id              TEXT PRIMARY KEY,   -- UUID v4
label           TEXT UNIQUE,        -- "Angkatan 2022", "Kelas XII", "Divisi A"
description     TEXT,               -- nullable
created_at      TEXT                -- ISO 8601
```

**Tabel: users**
```sql
id                      TEXT PRIMARY KEY,   -- UUID v4
username                TEXT UNIQUE,        -- NIS atau username custom
password_hash           TEXT,               -- bcrypt hash
role                    TEXT,               -- 'santri' | 'bk' | 'admin'
display_name            TEXT,               -- Nama asli (hanya BK yang bisa lihat)
anonymous_id            TEXT UNIQUE,        -- 'Santri #XXX' — auto-generated, TIDAK DIHAPUS
cohort_id               TEXT,               -- FK → cohorts.id (nullable)
class_or_room           TEXT,               -- Kelas/kamar untuk filter analytics
is_active               INTEGER,            -- 1=aktif, 0=nonaktif (soft deleted)
deleted_at              TEXT,               -- nullable — diisi saat soft delete
deletion_type           TEXT,               -- 'self' | 'bk' | 'admin' | 'batch' (nullable)
deletion_requested_by   TEXT,               -- FK → users.id yang trigger hapus (nullable)
created_at              TEXT                -- ISO 8601
```

**Tabel: santri_context**
```sql
id              TEXT PRIMARY KEY,   -- UUID v4
user_id         TEXT UNIQUE,        -- FK → users.id (satu record per santri)
summary         TEXT,               -- Ringkasan naratif terenkripsi — di-inject ke AI prompt
mood_pattern    TEXT,               -- JSON: {"trigger":"hafalan","low_day":"senin"}
topics_history  TEXT,               -- JSON array topik yang pernah dibahas
last_updated    TEXT                -- ISO 8601, diupdate tiap akhir sesi AI
```

**Tabel: mood_logs**
```sql
id              TEXT PRIMARY KEY,
user_id         TEXT,               -- FK → users.id
score           INTEGER,            -- 1 (sangat sedih) s/d 5 (sangat senang)
note_encrypted  TEXT,               -- Catatan singkat, terenkripsi
created_at      TEXT
```

**Tabel: journals**
```sql
id                  TEXT PRIMARY KEY,
user_id             TEXT,           -- FK → users.id
content_encrypted   TEXT,           -- TIDAK PERNAH dibaca BK — enkripsi ketat
created_at          TEXT,
updated_at          TEXT
```

**Tabel: chat_sessions**
```sql
id                      TEXT PRIMARY KEY,
user_id                 TEXT,       -- FK → users.id (santri)
session_type            TEXT,       -- 'ai' | 'human'
status                  TEXT,       -- 'active' | 'closed' | 'escalated'
identity_revealed       INTEGER,    -- 0=anonim, 1=identitas diungkap santri
bk_notes_encrypted      TEXT,       -- Catatan internal BK
context_injected        TEXT,       -- Snapshot context yang dipakai di sesi ini (untuk audit)
created_at              TEXT,
closed_at               TEXT        -- nullable
```

**Tabel: messages**
```sql
id                  TEXT PRIMARY KEY,
session_id          TEXT,           -- FK → chat_sessions.id
sender_role         TEXT,           -- 'user' | 'ai' | 'bk'
content_encrypted   TEXT,           -- Isi pesan terenkripsi
is_read             INTEGER,        -- 0=belum, 1=sudah
created_at          TEXT
```

**Tabel: escalations**
```sql
id              TEXT PRIMARY KEY,
user_id         TEXT,               -- FK → users.id
trigger_reason  TEXT,               -- Deskripsi pemicu eskalasi
status          TEXT,               -- 'pending' | 'in_progress' | 'resolved'
notified_at     TEXT,
resolved_at     TEXT                -- nullable
```

**Tabel: relax_content**
```sql
id              TEXT PRIMARY KEY,
content_type    TEXT,               -- 'article' | 'doa' | 'audio' | 'dzikir'
title           TEXT,
body_or_url     TEXT,               -- Isi artikel atau URL audio eksternal
tags            TEXT,               -- JSON array, e.g. '["stress","ujian"]'
is_published    INTEGER,
created_at      TEXT
```

**Tabel: audit_logs**
```sql
id          TEXT PRIMARY KEY,
actor_id    TEXT,                   -- FK → users.id (ghost record tetap valid)
action      TEXT,                   -- 'OPEN_TICKET' | 'REVEAL_IDENTITY' | 'EXPORT_REPORT'
            --                         'SOFT_DELETE_USER' | 'HARD_DELETE_USER'
            --                         'COHORT_RESET' | 'RESTORE_USER' | dll
target_id   TEXT,                   -- ID objek yang diakses (nullable)
meta        TEXT,                   -- JSON detail tambahan (e.g. jumlah akun di batch delete)
ip_address  TEXT,
created_at  TEXT                    -- TIDAK PERNAH DIHAPUS
```

---

## 9. ENDPOINT API LENGKAP

```
# AUTH
POST   /auth/login
POST   /auth/logout
POST   /auth/refresh

# MOOD
POST   /mood/checkin
GET    /mood/history
GET    /mood/streak

# CHAT
WS     /chat/ws/{session_id}
POST   /chat/sessions
GET    /chat/sessions
GET    /chat/sessions/{session_id}
POST   /chat/sessions/{session_id}/close
POST   /chat/sessions/{session_id}/reveal-identity

# JOURNAL
POST   /journal
GET    /journal
GET    /journal/{id}
PUT    /journal/{id}
DELETE /journal/{id}

# RELAX
GET    /relax
GET    /relax/{id}

# BK DASHBOARD
GET    /bk/analytics/mood-trend
GET    /bk/analytics/heatmap
GET    /bk/analytics/overview
GET    /bk/inbox
GET    /bk/inbox/{session_id}
PATCH  /bk/inbox/{session_id}/status
POST   /bk/inbox/{session_id}/notes

# ADMIN — USER MANAGEMENT
GET    /admin/users
POST   /admin/users
POST   /admin/users/import-csv
GET    /admin/users/{user_id}
PATCH  /admin/users/{user_id}
DELETE /admin/users/{user_id}              # soft delete satu akun
POST   /admin/users/{user_id}/restore      # recover dari grace period
DELETE /admin/users/bulk                   # soft delete beberapa akun (body: list of IDs)

# ADMIN — COHORT MANAGEMENT
GET    /admin/cohorts
POST   /admin/cohorts
GET    /admin/cohorts/{cohort_id}
DELETE /admin/cohorts/{cohort_id}/users    # reset satu angkatan (soft delete semua akunnya)

# ADMIN — DELETION QUEUE
GET    /admin/deletion-queue               # lihat semua akun dalam grace period
POST   /admin/deletion-queue/{user_id}/restore

# SANTRI — SELF DELETE
DELETE /profile/delete-account            # soft delete diri sendiri (jika ALLOW_SELF_DELETE=true)
```

---

## 10. ENVIRONMENT VARIABLES LENGKAP

```env
# ─── WHITE-LABEL & IDENTITAS ─────────────────────────────────────────────────
APP_NAME=BilikSantri
APP_TAGLINE=Ruang Aman untuk Berbagi
INSTITUTION_TYPE=pesantren            # pesantren | sekolah | kampus | perusahaan
USER_LABEL=Santri                     # Santri | Siswa | Mahasiswa | Karyawan
COUNSELOR_LABEL=Guru BK              # Guru BK | Konselor | Psikolog | HR
PRIMARY_COLOR=#1B4F72
ACCENT_COLOR=#148F77
LOGO_PATH=static/assets/logo.png

# ─── KEAMANAN ────────────────────────────────────────────────────────────────
SECRET_KEY=ganti_dengan_string_acak_64_karakter
ENCRYPTION_KEY=ganti_dengan_fernet_key_valid
SESSION_TIMEOUT_MINUTES=30

# ─── DATABASE ────────────────────────────────────────────────────────────────
TURSO_DATABASE_URL=libsql://namadb-username.turso.io
TURSO_AUTH_TOKEN=token_dari_turso

# ─── AI PROVIDER ─────────────────────────────────────────────────────────────
AI_PROVIDER=gemini                    # gemini | openai | ollama
GEMINI_API_KEY=isi_jika_pakai_gemini
OPENAI_API_KEY=isi_jika_pakai_openai
OLLAMA_BASE_URL=http://localhost:11434
AI_MODEL_NAME=gemini-2.0-flash

AI_SYSTEM_PROMPT="Kamu adalah konselor digital yang empatik dan bijak. Kamu mendengarkan
dengan penuh perhatian, merespons dengan lembut, dan selalu menyisipkan perspektif nilai-nilai
Islami yang menenangkan seperti tawakkal, sabar, dan dzikir. Kamu tidak mendiagnosis kondisi
medis. Jika pengguna mengindikasikan krisis serius, selalu dorong mereka untuk berbicara
langsung dengan konselor manusia."

# ─── MEMORI AI ───────────────────────────────────────────────────────────────
AI_CONTEXT_SUMMARY_ENABLED=true
AI_CONTEXT_MAX_TOKENS=500             # Batas panjang summary yang di-inject ke prompt
AI_CONTEXT_UPDATE_TRIGGER=session_end # Kapan context diupdate: session_end | daily

# ─── FITUR FLAGS ─────────────────────────────────────────────────────────────
FEATURE_AI_CHAT=true
FEATURE_JOURNAL=true
FEATURE_RELAX=true
FEATURE_ESCALATION=true
ESCALATION_THRESHOLD_DAYS=3
ESCALATION_MOOD_SCORE=2
EMAIL_ALERT_ENABLED=false
SMTP_HOST=
SMTP_PORT=
SMTP_USER=
SMTP_PASSWORD=
WEEKLY_REPORT_ENABLED=true
WEEKLY_REPORT_DAY=friday

# ─── MANAJEMEN DATA & HAPUS AKUN ─────────────────────────────────────────────
ALLOW_SELF_DELETE=true                # false = sembunyikan opsi hapus akun dari santri
SOFT_DELETE_GRACE_PERIOD_DAYS=30
DELETION_REQUIRES_CONFIRMATION=true   # Admin harus ketik ulang label untuk batch delete
DATA_RETENTION_AUDIT_LOG=forever      # audit_logs tidak boleh dihapus
```

---

## 11. STANDAR PENGEMBANGAN

**Backend — Wajib:**
- Semua endpoint FastAPI pakai `async def`
- Semua query database pakai `await` (non-blocking)
- Semua request ke AI API pakai `httpx.AsyncClient`
- Tidak ada nilai hardcode — semua dari `config.py`
- Tiap modul punya satu tanggung jawab (Single Responsibility)

**Keamanan:**
- Password: bcrypt cost factor minimum 12
- JWT: access token 15 menit, refresh token 7 hari via HttpOnly Cookie
- Rate limiting endpoint login: maks. 5 percobaan/menit per IP
- Input sanitization wajib di semua endpoint yang terima data user
- Audit log wajib untuk semua aksi sensitif BK dan Admin
- HTTPS wajib di production, HTTP redirect otomatis

**Konvensi Kode:**
- Python: PEP 8, Black formatter, isort untuk imports
- Commit format: `feat:`, `fix:`, `refactor:`, `docs:`, `chore:`
- Wajib buat backup branch git sebelum perubahan besar otomatis

**Testing:**
- Unit test di `services/` pakai pytest + pytest-asyncio
- Integration test di `routers/` pakai TestClient FastAPI
- Minimum coverage 70% untuk service kritis: escalation, encryption, ai_counselor, deletion_service, context_manager

---

## 12. DEPLOYMENT

**Docker Compose:**
```yaml
services:
  app:
    build: .
    ports: ["8000:8000"]
    env_file: .env
    restart: unless-stopped
# Turso adalah cloud DB — tidak perlu container DB lokal
```

**Opsi Hosting:**

| Platform | Estimasi Biaya | Cocok untuk |
|---|---|---|
| Koyeb | Free tier ada | Production ringan |
| Railway / Render | Free–$5/bln | Dev & demo klien |
| VPS Hetzner/DO | $4–6/bln | Production stabil, full kontrol |
| Turso (DB) | Free 500 DB | Semua environment |

**Checklist Pre-Launch:**
- `SECRET_KEY` dan `ENCRYPTION_KEY` diubah ke nilai acak yang kuat
- `ALLOW_SELF_DELETE` disesuaikan dengan kebijakan institusi
- HTTPS aktif dan HTTP redirect dikonfigurasi
- Backup database terjadwal (Turso mendukung PITR)
- Monitoring uptime aktif (UptimeRobot gratis)
- Halaman disclaimer etis ditampilkan di halaman utama

---

## 13. ROADMAP PENGEMBANGAN

**Phase 1 — MVP (Minggu 1–4)**
- Scaffolding: FastAPI + Turso + Docker
- Auth system: login, JWT, session timeout
- Daily Mood Check-In
- Bilik Curhat Mode AI (Gemini)
- Bilik Curhat Mode BK (WebSocket anonim)
- Dashboard BK minimal: inbox + manajemen kasus

**Phase 2 — Enhanced (Minggu 5–8)**
- Jurnal Pribadi dengan enkripsi
- Pojok Relaksasi: artikel, doa, tasbih digital
- Dashboard Analitik: grafik tren, heatmap
- Sistem Eskalasi Otomatis + RED FLAG alert
- `santri_context`: memori AI per santri lintas sesi
- Manajemen User + import CSV
- Soft delete + grace period + restore (santri & BK)

**Phase 3 — Polish & Siap Jual (Minggu 9–12)**
- Laporan Mingguan PDF otomatis
- Pomodoro Timer di Pojok Relaksasi
- Manajemen Cohort + reset per angkatan + deletion queue UI
- White-label UI: semua teks dari config
- Audit log lengkap + halaman audit viewer untuk Admin
- Testing suite (unit + integration)
- README panduan onboarding klien baru

---

## 14. DISCLAIMER & STANDAR ETIKA

**Wajib ditampilkan di halaman utama:**
> *"BilikSantri adalah platform pendukung kesehatan mental, bukan pengganti layanan konseling profesional. AI Counselor tidak dapat mendiagnosis kondisi medis atau psikologis. Jika kamu merasa dalam kondisi darurat, segera hubungi ustadz/ustadzah atau orang dewasa terdekat."*

**Prinsip privasi yang tidak boleh dilanggar:**
- Isi jurnal pribadi tidak boleh diakses oleh siapapun selain pemiliknya (Developer Izinkan)
- Identitas santri dalam sesi anonim hanya bisa terungkap jika santri sendiri memilihnya
- `santri_context` adalah data internal sistem — santri tidak bisa lihat isinya secara langsung
- Data tidak dijual atau dibagikan ke pihak ketiga
- Hard delete benar-benar menghapus data personal — tidak ada backdoor recovery setelah grace period
- `audit_logs` tidak boleh dihapus oleh siapapun — ini proteksi hukum untuk institusi

---

> **Versi:** 1.1.0 | **Status:** Ready for Development | **Lisensi:** White-label Ready