# BilikSantri Security Audit Report

## 1. Authentication & Authorization
**Severity:** High
**Status:** Fixed
**File:** `backend/config.py`, `backend/routers/auth.py`, `backend/routers/profile.py`, `backend/routers/admin.py`
**Description:**
The login endpoint `/api/auth/login` had rate limiting (`slowapi`), however other sensitive endpoints such as `/register`, `/profile/change-password`, and `/users/{user_id}/reset-password` were unprotected. This allowed malicious actors to perform brute-force attacks against user registration or password reset functionalities.
**Fix Implemented:**
- Added `register_rate_limit` (3/minute) and `password_change_rate_limit` (3/minute) variables to `backend/config.py`.
- Injected the `@limiter.limit` decorator on all these sensitive endpoints.
- Validated that `websocket_chat_bk` inside the chat module already utilized the `get_current_user_ws` dependency correctly to authenticate token payload signatures before connecting.

## 2. Injection Vulnerabilities (CSV & XSS)
**Severity:** High
**Status:** Fixed
**File:** `backend/routers/admin.py`, `backend/services/report_generator.py`
**Description:**
- **CSV Injection (Macro Injection):** The application allows bulk user imports via CSV (`admin.py`) and generates CSV reports (`report_generator.py`). Malicious users could have inputted strings starting with `=`, `+`, `-`, or `@`. When these CSV files are opened in Excel, they could execute dangerous macros on the admin's machine.
- **XSS / Content Injection:** No occurrences of the unsafe Jinja2 `|safe` filter were found. However, there was no CSP configured, which left the application vulnerable to XSS.
**Fix Implemented:**
- Sanitized export fields inside `backend/services/report_generator.py` by prepending a single quote (`'`) to any field starting with mathematical or spreadsheet control characters.
- Sanitized CSV imports inside `backend/routers/admin.py` to transparently remove the protective single quote from these inputs before inserting them into the database.

## 3. Sensitive Data Exposure & File Uploads
**Severity:** Critical
**Status:** Fixed
**File:** `backend/services/cloudinary_service.py`, `backend/main.py`
**Description:**
- **File Upload:** Uploads in the Ruang Tenang module verified file extensions. However, without inspecting the payload's `MIME Type`, attackers could potentially spoof the file extension, uploading malicious executables or scripts.
- **Missing Security Headers:** The FastAPI backend did not set `CORS` correctly to restrict origins. Security headers to prevent Clickjacking and enforce HTTPS (HSTS) were also completely absent.
**Fix Implemented:**
- Included MIME Type verification (`file.content_type.startswith()`) within `backend/services/cloudinary_service.py` to ensure only `image/`, `audio/`, and `video/` formats are accepted.
- Registered the `CORSMiddleware` in `backend/main.py`. In production mode, the origin list is strictly enforced.
- Added a generic middleware to prepend industry-standard security headers:
  - `X-Frame-Options: DENY` (Prevent Clickjacking)
  - `X-Content-Type-Options: nosniff` (Prevent MIME sniffing)
  - `X-XSS-Protection: 1; mode=block`
  - `Strict-Transport-Security: max-age=31536000; includeSubDomains` (HSTS)
  - `Content-Security-Policy` with minimal permissions locking down external resources primarily to Cloudinary.

## 4. SQL Injection & Dependency Check
**Severity:** Low
**Status:** Passed (No Action Required)
**Description:**
- Searched all codebase occurrences of Turso `db.execute()`. No strings concatenated SQL scripts (`f"SELECT ... "`) embedded direct user input variables. String variables constructed dynamic SQL elements strictly using parameterized bindings (`?`).
- Cryptographic keys within `.env` correctly utilized Pyca Cryptography (Fernet) and Bcrypt libraries for robust token encryption and password hashing respectively.
