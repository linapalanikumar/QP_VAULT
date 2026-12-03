# QP Vault — Academic Document & Private Student PDF Portal

QP Vault is a Flask web application for organizing official academic Question Papers and Answer Keys alongside private student-owned study PDFs. It supports local SQLite development and cloud deployment with Supabase PostgreSQL, private Supabase Storage, and Render.

---

## Features & User Roles

### 1. Faculty / Admin (`role = 'admin'`)
- Secure email + password login (`/login`) with Werkzeug password hashing and CSRF protection.
- **Faculty Dashboard**: Official QP count, Answer Key count, Missing QP count, Missing Answer Key count, My Drive file count, and quick management links.
- **Official Academic Library**:
  - Upload official Question Papers and Answer Keys (`/upload`), stored under `official/qp/` and `official/answer_keys/`.
  - **Version History**: Re-uploading or replacing an official PDF creates a new version (`Version 2`, `Version 3`, ...) while preserving all older versions (`/history/<exam_id>/<document_type>`).
  - Edit metadata, delete a single version only, or explicitly delete an entire document history (with storage-first failure handling).
  - Manage Subjects (`/admin/subjects`) and Exams (`/admin/exams`) with deletion protection when linked records exist.
  - Manage Student Accounts (`/admin/students`): create accounts, activate/disable access, and reset passwords.
  - View Document Status Reports (`/reports`) and My Drive (`/drive`).
- **Strict Privacy Boundary**: Faculty/Admin has zero access to any student's personal PDFs (blocked by backend `@student_required` checks, HTTP 403, and excluded from admin stats, search, and reports).

### 2. Student (`role = 'student'`)
- Individual accounts created by Faculty/Admin (no public self-registration).
- **Student Dashboard**: Official library counts, personal document count, and clearly separated Official vs. Personal sections.
- **Official Academic Library (Read-Only)**: Browse `/qp`, `/answer-keys`, `/history/<exam_id>/<document_type>`, `/document/<id>`, and `/search`.
- **My Personal Documents (`/personal`, `/personal/upload`)**:
  - Upload personal PDFs immediately without faculty approval (`.pdf` + `%PDF-` signature check, max 20 MB).
  - Organize with title, subject, semester, category (`Notes`, `Assignments`, `Reference Material`, `Practice Questions`, `Other`), optional description, and automatic upload date.
  - Filter strictly within your own files by title/filename, subject, semester, category, upload date, or keyword.
  - Open inline, download, or delete your own personal PDFs. Other students receive HTTP 404 and Faculty/Admin receive HTTP 403.

---

## Project Structure

```text
QP_VAULT/
├── app.py                     # Flask application, auth decorators, and all routes
├── database.py                # SQLite & PostgreSQL connection wrapper, migrations, and queries
├── cloud_storage.py           # Local uploads/ and private Supabase Storage save/read/delete helpers
├── conftest.py                # Pytest isolation fixtures (temp SQLite DB + mocked storage)
├── test_app.py                # Automated pytest suite (44 tests)
├── migrate_local_data.py      # Helper to copy local SQLite data & files to Supabase
├── requirements.txt           # Python dependencies
├── render.yaml                # Render deployment blueprint
├── .env.example               # Template of required/optional environment variable names
├── CLOUD_SETUP.md             # Supabase + Render setup guide
├── static/
│   └── style.css              # Navy sidebar portal theme
└── templates/
    ├── base.html
    ├── login.html
    ├── admin_dashboard.html
    ├── student_dashboard.html
    ├── qp.html
    ├── answerkey.html
    ├── history.html
    ├── search.html
    ├── upload.html
    ├── reports.html
    ├── drive.html
    ├── admin_documents.html
    ├── admin_edit_document.html
    ├── admin_subjects.html
    ├── admin_exams.html
    ├── admin_students.html
    ├── personal_documents.html
    └── personal_upload.html
```

---

## Environment Variables (Names Only)

Never commit `.env` or real credential values to GitHub.

| Variable | Required In | Purpose |
|---|---|---|
| `FLASK_SECRET_KEY` | Cloud (recommended locally) | Signs Flask session cookies and CSRF tokens |
| `FLASK_ADMIN_PASSWORD` | Required for initial admin seed (`>= 16` chars in cloud mode) | Password for initial Faculty/Admin account |
| `ADMIN_EMAIL` | Optional (defaults to `admin@qpvault.local`) | Email for initial seeded Faculty/Admin account |
| `ADMIN_NAME` | Optional (defaults to `Faculty Admin`) | Display name for initial Faculty/Admin account |
| `DATABASE_URL` | Cloud mode (leave blank for local SQLite) | Supabase PostgreSQL connection string |
| `SUPABASE_URL` | Cloud mode | Supabase project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | Cloud mode | Server-side Supabase Storage key (never expose to frontend) |
| `SUPABASE_BUCKET` | Cloud mode (defaults to `QP_Vault_Files`) | Name of private Supabase Storage bucket |
| `APP_ENV` | Set to `production` on Render | Enables production safety checks and `Secure` cookies |

---

## Running Locally (SQLite Mode)

1. Activate the virtual environment and install dependencies:
   ```powershell
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env`:
   - Leave `DATABASE_URL`, `SUPABASE_URL`, and `SUPABASE_SERVICE_ROLE_KEY` blank to use local SQLite (`database/qp_vault.db`) and local `uploads/`.
   - Set `FLASK_SECRET_KEY`, `ADMIN_EMAIL`, and `FLASK_ADMIN_PASSWORD`.
3. Start the server:
   ```powershell
   python app.py
   ```
4. Open `http://127.0.0.1:5000` and sign in with your `ADMIN_EMAIL` and `FLASK_ADMIN_PASSWORD`.
5. Use **Student Accounts** (`/admin/students`) in the Faculty portal to create student accounts.

---

## Running Tests (Isolated & Safe)

Tests automatically use an isolated temporary SQLite database (`tmp_path`) and an in-memory `mock_storage` dictionary via `conftest.py`. They never read `.env` cloud credentials or touch live Supabase.

```powershell
.\venv\Scripts\python.exe -m pytest test_app.py -v
```

*(Install `pytest` in your environment if not already present: `pip install pytest`.)*

---

## Database Migrations

Schema initialization in `database.init_db()` runs automatically on startup using `CREATE TABLE IF NOT EXISTS` for all six tables (`subjects`, `exams`, `documents`, `stored_files`, `users`, `personal_documents`). It is safe and repeatable on both SQLite and PostgreSQL and preserves all existing rows.

---

## Render Deployment (Manual Steps)

1. Verify all tests pass locally (`pytest test_app.py -v`).
2. Review `git status` and ensure `.env` and `database/*.db` are untracked/ignored.
3. Push your branch to GitHub.
4. In Render, connect the repository/branch (`render.yaml` configures `pip install -r requirements.txt` and `gunicorn app:app`).
5. Set all required environment variables in Render's private Environment settings and trigger deployment manually.
