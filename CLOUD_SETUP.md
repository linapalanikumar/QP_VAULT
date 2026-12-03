# QP Vault Cloud Setup (Supabase + Render)

QP Vault supports both local development (SQLite + `uploads/`) and cloud production (Supabase PostgreSQL + private Supabase Storage on Render).

## Security Rules

- Keep the Supabase Storage bucket (`QP_Vault_Files`) **private**.
- Keep `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL`, `FLASK_SECRET_KEY`, and `FLASK_ADMIN_PASSWORD` strictly on the server (`.env` locally, Render private Environment Variables in production).
- Never add keys or passwords to HTML, JavaScript, GitHub commits, or `.env.example`.

## Supabase Resources

1. Create a Supabase project and a **private** Storage bucket named `QP_Vault_Files`.
2. Copy the Project URL (`SUPABASE_URL`) and the server-side `service_role` key (`SUPABASE_SERVICE_ROLE_KEY`).
3. Copy the PostgreSQL **Session pooler** connection string (`DATABASE_URL`).

## Storage Path Layout (Inside Private Bucket)

- Legacy official PDFs (preserved): `documents/...`
- Legacy My Drive files (preserved): `drive/...`
- New official Question Papers: `official/qp/<uuid>_<filename>`
- New official Answer Keys: `official/answer_keys/<uuid>_<filename>`
- Private student personal PDFs: `students/<user_id>/personal/<uuid>_<filename>`

## Database Migrations

Running the Flask app (or `database.init_db()`) safely runs `CREATE TABLE IF NOT EXISTS` for:
- `subjects`
- `exams`
- `documents`
- `stored_files`
- `users`
- `personal_documents`

Existing records in `subjects`, `exams`, `documents`, and `stored_files` are preserved without dropping or resetting any tables.

## Initial Admin Seeding

On startup, if no `admin` user exists in the `users` table and `FLASK_ADMIN_PASSWORD` is set, QP Vault seeds the initial Faculty/Admin account using `ADMIN_EMAIL` (default `admin@qpvault.local`) and `ADMIN_NAME` (default `Faculty Admin`) with a Werkzeug password hash. If an admin account already exists, its `password_hash` is never overwritten automatically.

## Deploy on Render

1. Push your tested branch to GitHub (never commit `.env`).
2. Create or update your Render Web Service using `render.yaml` (`buildCommand: pip install -r requirements.txt`, `startCommand: gunicorn app:app`).
3. Configure these private Environment Variables in Render:
   - `DATABASE_URL`
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_ROLE_KEY`
   - `SUPABASE_BUCKET` (`QP_Vault_Files`)
   - `APP_ENV` (`production`)
   - `FLASK_SECRET_KEY` (auto-generated or strong random string)
   - `FLASK_ADMIN_PASSWORD` (at least 16 characters)
   - `ADMIN_EMAIL` (optional, defaults to `admin@qpvault.local`)
   - `ADMIN_NAME` (optional, defaults to `Faculty Admin`)
4. Deploy and sign in on `/login` with your `ADMIN_EMAIL` and `FLASK_ADMIN_PASSWORD`. Create individual student accounts from **Student Accounts** (`/admin/students`).
