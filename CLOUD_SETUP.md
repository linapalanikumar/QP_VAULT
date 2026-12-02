# QP_Vault cloud setup

This branch prepares QP_Vault to run on Render with Supabase Postgres and a private Supabase Storage bucket. The app can still run locally with SQLite and local files when cloud variables are left blank.

## Before using cloud storage

Cloud mode uses one project password for the whole QP_Vault library. It is a private, single-owner setup, not separate accounts for multiple people. The Supabase bucket must be private. The Supabase service-role key stays on the Flask server and must never be added to HTML, JavaScript, GitHub, or a message.

Review the files already in `uploads/` before moving them to an online service. The migration command below uploads those PDFs and any My Drive files to the Supabase project configured in `.env`.

## Create the Supabase resources

1. Have a parent or guardian handle any account signup or agreement required by the provider.
2. Create a Supabase project and create a **private** Storage bucket named `QP_Vault_Files`.
3. In the project settings, copy the project URL and the server-side `service_role` key.
4. In the database connection panel, copy a PostgreSQL **Session pooler** connection string. Keep all three values private.

## Configure and migrate from VS Code

1. Copy `.env.example` to `.env` in the QP_VAULT folder. `.env` is ignored by Git.
2. Add the connection string, project URL, service-role key, bucket name, a strong project password, and a long random Flask secret key to `.env`:

   - `DATABASE_URL`
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_ROLE_KEY`
   - `SUPABASE_BUCKET=QP_Vault_Files`
   - `FLASK_ADMIN_PASSWORD` (at least 16 characters)
   - `FLASK_SECRET_KEY` (generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`)

3. In the VS Code terminal, activate the project environment and install the added packages:

   ```powershell
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

4. Run `python migrate_local_data.py`. It copies subjects, exams, documents, and My Drive metadata to Supabase Postgres, uploads existing local files to the private bucket, and updates file records to use cloud object keys. The app creates the required PostgreSQL tables when it starts.
5. Start locally with `python app.py`, sign in with `FLASK_ADMIN_PASSWORD`, then check that the library and downloads are present before deploying.

## Deploy on Render

1. Push the `Cloud_Storage_and_testing` branch to the GitHub repository when you are ready to publish the code.
2. In Render, create a Blueprint from that repository and select the `Cloud_Storage_and_testing` branch. The included `render.yaml` defines a free Flask web service using Gunicorn.
3. Enter `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `FLASK_ADMIN_PASSWORD` as private environment values in Render. Render generates `FLASK_SECRET_KEY`; the bucket and production mode are set in `render.yaml`.
4. Deploy and open the service URL. Sign in with the project password.

The app stores file bytes in Supabase and all QP_Vault records in Supabase Postgres, so Render's temporary local filesystem is not used for persistent data. The current upload limit in QP_Vault is 20 MB per file. Free hosting may pause when idle, so the first visit after a quiet period can take longer.

## If a setup step fails

- A database connection error usually means `DATABASE_URL` is incomplete or copied from the wrong connection mode.
- A storage upload error usually means the bucket name, project URL, or service-role key does not match the Supabase project.
- A login redirect loop usually means the browser is not using HTTPS for the hosted service or `FLASK_SECRET_KEY` changes between app starts.
- If a file is missing after migration, stop and check the local `uploads/` file before rerunning. Do not delete the local project copy until the cloud copy is confirmed.
