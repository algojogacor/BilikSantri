-- ════════════════════════════════════════════════════════════════════════════
-- BilikSantri — Migration 001: Initial Schema
-- Database: Turso (libSQL / SQLite-compatible)
-- ════════════════════════════════════════════════════════════════════════════
--
-- CATATAN PRIVASI (blueprint Section 14):
-- • journals.content_encrypted  → HANYA bisa dibaca pemilik (developer diizinkan via enkripsi)
-- • messages.content_encrypted  → dienkripsi Fernet sebelum masuk DB
-- • santri_context               → data internal sistem, santri tidak bisa lihat
-- • audit_logs                   → TIDAK PERNAH dihapus, termasuk oleh Admin
-- • anonymous_id di users        → TIDAK dihapus walau hard delete — menjaga integritas audit
--
-- URUTAN TABEL: dependency-first
--   1. cohorts         (tidak ada FK)
--   2. users           (FK → cohorts)
--   3. santri_context  (FK → users)
--   4. mood_logs       (FK → users)
--   5. journals        (FK → users)
--   6. chat_sessions   (FK → users)
--   7. messages        (FK → chat_sessions)
--   8. escalations     (FK → users)
--   9. relax_content   (tidak ada FK)
--  10. audit_logs      (FK → users — soft reference, ghost record tetap valid)
-- ════════════════════════════════════════════════════════════════════════════

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ─── 1. cohorts ───────────────────────────────────────────────────────────────
-- Label angkatan/kelas/divisi institusi.
-- Record cohort TIDAK dihapus walau semua akunnya di-reset (blueprint Section 5).
CREATE TABLE IF NOT EXISTS cohorts (
    id          TEXT        PRIMARY KEY,            -- UUID v4
    label       TEXT        NOT NULL UNIQUE,        -- "Angkatan 2022", "Kelas XII IPA"
    description TEXT,                               -- nullable
    created_at  TEXT        NOT NULL                -- ISO 8601
);

CREATE INDEX IF NOT EXISTS idx_cohorts_label ON cohorts(label);

-- ─── 2. users ─────────────────────────────────────────────────────────────────
-- Semua aktor: santri, guru BK, admin.
-- Kolom sensitif (display_name) dienkripsi Fernet di application layer.
--
-- HARD DELETE BEHAVIOUR (blueprint Section 5):
--   • Record TIDAK dihapus dari tabel
--   • username   → "deleted_<uuid>"
--   • display_name → "[Akun Dihapus]" (terenkripsi)
--   • anonymous_id TETAP ADA — menjaga integritas audit_logs
CREATE TABLE IF NOT EXISTS users (
    id                      TEXT    PRIMARY KEY,        -- UUID v4
    username                TEXT    NOT NULL UNIQUE,    -- NIS atau custom (→ "deleted_<uuid>" setelah hard delete)
    password_hash           TEXT    NOT NULL,           -- bcrypt cost ≥ 12
    role                    TEXT    NOT NULL            -- 'santri' | 'bk' | 'admin'
                            CHECK(role IN ('santri', 'bk', 'admin')),
    display_name            TEXT    NOT NULL,           -- Terenkripsi Fernet; → "[Akun Dihapus]" setelah hard delete
    anonymous_id            TEXT    NOT NULL UNIQUE,    -- "Santri #XXX" — TIDAK PERNAH dihapus
    cohort_id               TEXT,                       -- FK → cohorts.id (nullable)
    class_or_room           TEXT,                       -- Kelas/kamar untuk filter analytics
    is_active               INTEGER NOT NULL DEFAULT 1  -- 1=aktif, 0=nonaktif (soft deleted)
                            CHECK(is_active IN (0, 1)),
    deleted_at              TEXT,                       -- nullable; diisi saat soft delete
    deletion_type           TEXT                        -- nullable; 'self' | 'bk' | 'admin' | 'batch'
                            CHECK(deletion_type IN ('self', 'bk', 'admin', 'batch') OR deletion_type IS NULL),
    deletion_requested_by   TEXT,                       -- FK → users.id yang trigger hapus (nullable)
    created_at              TEXT    NOT NULL,           -- ISO 8601

    FOREIGN KEY (cohort_id) REFERENCES cohorts(id) ON DELETE SET NULL,
    FOREIGN KEY (deletion_requested_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_users_username     ON users(username);
CREATE INDEX IF NOT EXISTS idx_users_anonymous_id ON users(anonymous_id);
CREATE INDEX IF NOT EXISTS idx_users_cohort_id    ON users(cohort_id);
CREATE INDEX IF NOT EXISTS idx_users_is_active    ON users(is_active);
CREATE INDEX IF NOT EXISTS idx_users_deleted_at   ON users(deleted_at);
CREATE INDEX IF NOT EXISTS idx_users_role         ON users(role);

-- ─── 3. santri_context ────────────────────────────────────────────────────────
-- Memori AI per santri — injected ke system prompt setiap sesi baru.
-- Santri TIDAK bisa melihat isi ini secara langsung (blueprint Section 4).
-- Satu record per santri (UNIQUE constraint pada user_id).
--
-- HARD DELETE: record ini DIHAPUS ketika hard delete santri berjalan.
CREATE TABLE IF NOT EXISTS santri_context (
    id              TEXT    PRIMARY KEY,        -- UUID v4
    user_id         TEXT    NOT NULL UNIQUE,    -- FK → users.id (satu per santri)
    summary         TEXT,                       -- Ringkasan naratif terenkripsi Fernet
    mood_pattern    TEXT,                       -- JSON: {"trigger":"hafalan","low_day":"senin"}
    topics_history  TEXT,                       -- JSON array topik yang pernah dibahas
    last_updated    TEXT    NOT NULL,           -- ISO 8601; diupdate tiap akhir sesi AI

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_santri_context_user_id ON santri_context(user_id);

-- ─── 4. mood_logs ─────────────────────────────────────────────────────────────
-- Check-in harian santri. Satu check-in per hari (divalidasi di application layer).
-- note_encrypted: catatan singkat opsional, dienkripsi Fernet.
--
-- HARD DELETE: records ini DIHAPUS ketika hard delete santri berjalan.
CREATE TABLE IF NOT EXISTS mood_logs (
    id              TEXT    PRIMARY KEY,        -- UUID v4
    user_id         TEXT    NOT NULL,           -- FK → users.id
    score           INTEGER NOT NULL            -- 1 (sangat sedih) — 5 (sangat senang)
                    CHECK(score BETWEEN 1 AND 5),
    note_encrypted  TEXT,                       -- nullable; terenkripsi Fernet
    created_at      TEXT    NOT NULL,           -- ISO 8601

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_mood_logs_user_id    ON mood_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_mood_logs_created_at ON mood_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_mood_logs_score      ON mood_logs(score);
-- Index untuk eskalasi: cari mood rendah berturut-turut secara efisien
CREATE INDEX IF NOT EXISTS idx_mood_escalation      ON mood_logs(user_id, score, created_at);

-- ─── 5. journals ──────────────────────────────────────────────────────────────
-- Jurnal pribadi santri — PALING KETAT privasinya.
-- content_encrypted HANYA bisa didekripsi dengan kunci enkripsi + user context.
-- Developer diizinkan mengakses via enkripsi sesuai update blueprint.
--
-- HARD DELETE: records ini DIHAPUS ketika hard delete santri berjalan.
CREATE TABLE IF NOT EXISTS journals (
    id                  TEXT    PRIMARY KEY,        -- UUID v4
    user_id             TEXT    NOT NULL,           -- FK → users.id
    content_encrypted   TEXT    NOT NULL,           -- Isi jurnal — terenkripsi Fernet KETAT
    created_at          TEXT    NOT NULL,           -- ISO 8601
    updated_at          TEXT    NOT NULL,           -- ISO 8601; diupdate saat edit

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_journals_user_id    ON journals(user_id);
CREATE INDEX IF NOT EXISTS idx_journals_created_at ON journals(created_at);

-- ─── 6. chat_sessions ─────────────────────────────────────────────────────────
-- Session container untuk chat AI maupun chat BK.
-- context_injected: snapshot context AI yang dipakai — untuk audit trail.
-- bk_notes_encrypted: catatan internal BK, tidak terlihat oleh santri.
--
-- HARD DELETE: records ini DIHAPUS ketika hard delete santri berjalan.
CREATE TABLE IF NOT EXISTS chat_sessions (
    id                  TEXT    PRIMARY KEY,        -- UUID v4
    user_id             TEXT    NOT NULL,           -- FK → users.id (santri)
    session_type        TEXT    NOT NULL            -- 'ai' | 'human'
                        CHECK(session_type IN ('ai', 'human')),
    status              TEXT    NOT NULL DEFAULT 'active'
                        CHECK(status IN ('active', 'closed', 'escalated')),
    identity_revealed   INTEGER NOT NULL DEFAULT 0  -- 0=anonim, 1=identitas diungkap santri
                        CHECK(identity_revealed IN (0, 1)),
    bk_notes_encrypted  TEXT,                       -- Catatan internal BK, terenkripsi Fernet
    context_injected    TEXT,                       -- Snapshot santri_context saat sesi dimulai (audit)
    created_at          TEXT    NOT NULL,           -- ISO 8601
    closed_at           TEXT,                       -- nullable; diisi saat sesi ditutup

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_user_id      ON chat_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_chat_sessions_status       ON chat_sessions(status);
CREATE INDEX IF NOT EXISTS idx_chat_sessions_session_type ON chat_sessions(session_type);
CREATE INDEX IF NOT EXISTS idx_chat_sessions_created_at   ON chat_sessions(created_at);

-- ─── 7. messages ──────────────────────────────────────────────────────────────
-- Pesan individual dalam sebuah sesi.
-- content_encrypted: semua pesan dienkripsi Fernet sebelum masuk DB.
--
-- HARD DELETE: records ini DIHAPUS ketika hard delete santri berjalan (via CASCADE dari chat_sessions).
CREATE TABLE IF NOT EXISTS messages (
    id                  TEXT    PRIMARY KEY,        -- UUID v4
    session_id          TEXT    NOT NULL,           -- FK → chat_sessions.id
    sender_role         TEXT    NOT NULL            -- 'user' | 'ai' | 'bk'
                        CHECK(sender_role IN ('user', 'ai', 'bk')),
    content_encrypted   TEXT    NOT NULL,           -- Isi pesan — terenkripsi Fernet
    is_read             INTEGER NOT NULL DEFAULT 0  -- 0=belum, 1=sudah
                        CHECK(is_read IN (0, 1)),
    created_at          TEXT    NOT NULL,           -- ISO 8601

    FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_session_id  ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_messages_created_at  ON messages(created_at);
CREATE INDEX IF NOT EXISTS idx_messages_is_read     ON messages(is_read);

-- ─── 8. escalations ───────────────────────────────────────────────────────────
-- Eskalasi otomatis — trigger saat mood ≤ N selama M hari berturut-turut.
-- Anonimitas tetap terjaga: BK hanya tahu "Santri #XXX perlu perhatian".
--
-- HARD DELETE: records ini DIHAPUS ketika hard delete santri berjalan.
CREATE TABLE IF NOT EXISTS escalations (
    id              TEXT    PRIMARY KEY,        -- UUID v4
    user_id         TEXT    NOT NULL,           -- FK → users.id
    trigger_reason  TEXT    NOT NULL,           -- Deskripsi pemicu: "Mood ≤ 2 selama 3 hari berturut-turut"
    status          TEXT    NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'in_progress', 'resolved')),
    notified_at     TEXT    NOT NULL,           -- ISO 8601; saat eskalasi dikirim ke BK
    resolved_at     TEXT,                       -- nullable; diisi saat BK resolve

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_escalations_user_id    ON escalations(user_id);
CREATE INDEX IF NOT EXISTS idx_escalations_status     ON escalations(status);
CREATE INDEX IF NOT EXISTS idx_escalations_notified_at ON escalations(notified_at);

-- ─── 9. relax_content ─────────────────────────────────────────────────────────
-- Konten Pojok Relaksasi: artikel, doa, audio, dzikir.
-- Dikelola oleh BK/Admin via panel khusus.
CREATE TABLE IF NOT EXISTS relax_content (
    id              TEXT    PRIMARY KEY,        -- UUID v4
    content_type    TEXT    NOT NULL            -- 'article' | 'doa' | 'audio' | 'dzikir'
                    CHECK(content_type IN ('article', 'doa', 'audio', 'dzikir')),
    title           TEXT    NOT NULL,
    body_or_url     TEXT    NOT NULL,           -- Isi artikel ATAU URL audio eksternal
    tags            TEXT,                       -- JSON array, e.g. '["stress","ujian"]'
    is_published    INTEGER NOT NULL DEFAULT 1
                    CHECK(is_published IN (0, 1)),
    created_at      TEXT    NOT NULL            -- ISO 8601
);

CREATE INDEX IF NOT EXISTS idx_relax_content_type        ON relax_content(content_type);
CREATE INDEX IF NOT EXISTS idx_relax_content_is_published ON relax_content(is_published);

-- ─── 10. audit_logs ───────────────────────────────────────────────────────────
-- Jejak audit semua aksi sensitif.
-- TIDAK PERNAH DIHAPUS — termasuk oleh Admin (blueprint Section 5).
-- actor_id → ghost record tetap valid walau user sudah hard deleted.
CREATE TABLE IF NOT EXISTS audit_logs (
    id          TEXT    PRIMARY KEY,        -- UUID v4
    actor_id    TEXT    NOT NULL,           -- FK soft → users.id (ghost record tetap valid)
    action      TEXT    NOT NULL,           -- Lihat konstanta ACTION_* di database.py
    target_id   TEXT,                       -- nullable; ID objek yang diakses
    meta        TEXT,                       -- nullable; JSON detail tambahan
    ip_address  TEXT,                       -- IP address aktor
    created_at  TEXT    NOT NULL            -- ISO 8601 — TIDAK PERNAH DIHAPUS
    -- Tidak ada FOREIGN KEY ke users.id — sengaja, agar ghost record tetap bisa dirujuk
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_actor_id  ON audit_logs(actor_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_action    ON audit_logs(action);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_logs_target_id  ON audit_logs(target_id);

-- ─── Seeder: Konten Relaksasi Awal ───────────────────────────────────────────
-- Data awal agar Pojok Relaksasi tidak kosong setelah migrasi pertama.
INSERT OR IGNORE INTO relax_content (id, content_type, title, body_or_url, tags, is_published, created_at) VALUES
(
    '00000000-0000-0000-0000-000000000001',
    'doa',
    'Doa Ketika Merasa Gelisah',
    'اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْهَمِّ وَالْحَزَنِ

"Ya Allah, aku berlindung kepada-Mu dari rasa gelisah dan kesedihan, dari kelemahan dan kemalasan, dari ketakutan dan kekikiran, dan dari lilitan hutang dan tekanan orang." (HR. Bukhari)',
    '["stres","gelisah","doa"]',
    1,
    datetime('now')
),
(
    '00000000-0000-0000-0000-000000000002',
    'article',
    'Mengatasi Stres Hafalan dengan Tawakkal',
    'Stres saat menghafal adalah hal yang wajar. Islam mengajarkan kita untuk berusaha sepenuh hati, lalu bertawakkal kepada Allah. Rasulullah SAW bersabda: "Ikat untamu, kemudian bertawakkallah." Kombinasi usaha maksimal dan kepasrahan kepada Allah adalah kunci ketenangan jiwa seorang penghafal Quran.',
    '["hafalan","stres","tawakkal","quran"]',
    1,
    datetime('now')
),
(
    '00000000-0000-0000-0000-000000000003',
    'dzikir',
    'Dzikir Penenang Hati',
    'أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ

"Ingatlah, hanya dengan mengingat Allah hati menjadi tenteram." (QS. Ar-Ra''d: 28)

Bacaan: Subhanallah (33x) • Alhamdulillah (33x) • Allahu Akbar (34x)',
    '["dzikir","ketenangan","hati"]',
    1,
    datetime('now')
);
