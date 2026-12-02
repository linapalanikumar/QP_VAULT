
import os
import hmac
import io
import secrets

from dotenv import load_dotenv
load_dotenv()

from flask import (
    Flask, render_template, send_from_directory, send_file,
    abort, request, redirect, url_for, flash, session
)
from database import (
    init_db, get_db_connection, add_document, DATABASE_URL,
    add_stored_file, list_stored_files, get_stored_file, count_stored_files
)
from cloud_storage import CLOUD_STORAGE_ENABLED, save_object, read_object
from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge
from uuid import uuid4


CLOUD_MODE = bool(DATABASE_URL)
APP_ENV = os.environ.get("APP_ENV", "").lower()
FLASK_ADMIN_PASSWORD = os.environ.get("FLASK_ADMIN_PASSWORD", "")
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")

if APP_ENV == "production" and not CLOUD_MODE:
    raise RuntimeError("DATABASE_URL is required in production.")

if DATABASE_URL and not CLOUD_STORAGE_ENABLED:
    raise RuntimeError("Supabase storage credentials are required.")

if CLOUD_STORAGE_ENABLED and not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is required for cloud storage.")

if CLOUD_MODE and not FLASK_SECRET_KEY:
    raise RuntimeError("Set FLASK_SECRET_KEY in your .env file.")

if CLOUD_MODE and len(FLASK_ADMIN_PASSWORD) < 16:
    raise RuntimeError("FLASK_ADMIN_PASSWORD must contain at least 16 characters.")


app = Flask(__name__)
app.secret_key = FLASK_SECRET_KEY or secrets.token_hex(32)

app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = APP_ENV == "production"

UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


@app.context_processor
def inject_security_values():
    return {
        "csrf_token": lambda: session.setdefault("_csrf_token", secrets.token_hex(32)),
        "cloud_mode": CLOUD_MODE
    }


@app.before_request
def protect_requests():
    if request.method == "POST":
        token = session.get("_csrf_token", "")
        submitted_token = request.form.get("_csrf_token", "")

        if not token or not hmac.compare_digest(token, submitted_token):
            abort(400)

    if CLOUD_MODE and request.endpoint not in ("login", "static"):
        if not session.get("cloud_authenticated"):
            return redirect(url_for("login"))


@app.errorhandler(RequestEntityTooLarge)
def handle_large_file(error):
    flash("File is too large! Maximum allowed size is 20 MB.")
    return redirect(url_for("upload"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if not CLOUD_MODE:
        return redirect(url_for("home"))

    if request.method == "POST":
        password = request.form.get("password", "")

        if hmac.compare_digest(password, FLASK_ADMIN_PASSWORD):
            session.clear()
            session["cloud_authenticated"] = True
            flash("Welcome to QP Vault!")
            return redirect(url_for("home"))

        flash("Incorrect password. Please try again.")

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("login"))

@app.route("/")
def home():

    connection = get_db_connection()

    total_qp = connection.execute("""
        SELECT COUNT(DISTINCT exam_id) AS total
        FROM documents
        WHERE document_type = 'QP'
    """).fetchone()["total"]

    total_answer_keys = connection.execute("""
        SELECT COUNT(DISTINCT exam_id) AS total
        FROM documents
        WHERE document_type = 'ANSWER_KEY'
    """).fetchone()["total"]

    missing_qp = connection.execute("""
        SELECT COUNT(*) AS total
        FROM exams
        WHERE NOT EXISTS (
            SELECT 1
            FROM documents
            WHERE documents.exam_id = exams.exam_id
            AND documents.document_type = 'QP'
        )
    """).fetchone()["total"]

    missing_answer_keys = connection.execute("""
        SELECT COUNT(*) AS total
        FROM exams
        WHERE NOT EXISTS (
            SELECT 1
            FROM documents
            WHERE documents.exam_id = exams.exam_id
            AND documents.document_type = 'ANSWER_KEY'
        )
    """).fetchone()["total"]

    connection.close()

    return render_template(
        "home.html",
        total_qp=total_qp,
        total_answer_keys=total_answer_keys,
        missing_qp=missing_qp,
        missing_answer_keys=missing_answer_keys
    )

@app.route("/drive")
def drive():
    keyword = request.args.get("keyword", "").strip()
    files = list_stored_files(keyword)
    total_files = count_stored_files()
    total_bytes = sum(item["file_size"] for item in files)

    return render_template(
        "drive.html",
        files=files,
        keyword=keyword,
        total_files=total_files,
        total_bytes=total_bytes,
    )


@app.route("/drive/upload", methods=["POST"])
def drive_upload():
    file = request.files.get("file")

    if file is None or not file.filename:
        flash("Choose a file before uploading.")
        return redirect(url_for("drive"))

    original_filename = secure_filename(file.filename)

    if not original_filename:
        flash("Invalid filename. Please rename the file.")
        return redirect(url_for("drive"))

    extension = os.path.splitext(original_filename)[1].lower()
    stored_filename = f"{uuid4().hex}{extension}"
    object_key = f"drive/{stored_filename}"

    try:
        file.stream.seek(0, os.SEEK_END)
        file_size = file.stream.tell()
        file.stream.seek(0)

        save_object(object_key, file.stream, file.mimetype)

        add_stored_file(
            original_filename,
            object_key,
            file.mimetype or "application/octet-stream",
            file_size,
        )

    except Exception:
        app.logger.exception("My Drive upload failed")
        flash("Upload failed. Please try again.")
        return redirect(url_for("drive"))

    flash("File uploaded to My Drive.")
    return redirect(url_for("drive"))


@app.route("/drive/download/<int:file_id>")
def drive_download(file_id):
    stored_file = get_stored_file(file_id)

    if stored_file is None:
        abort(404)

    stored_filename = stored_file["stored_filename"]
    file_bytes = read_object(stored_filename)

    if file_bytes is None:
        abort(404)

    return send_file(
        io.BytesIO(file_bytes),
        mimetype=stored_file["content_type"] or "application/octet-stream",
        as_attachment=True,
        download_name=stored_file["original_filename"],
    )
@app.route("/qp")
def question_papers():

    connection = get_db_connection()

    papers = connection.execute("""
        SELECT
            documents.document_id,
            documents.file_path,
            documents.version,
            documents.uploaded_at,
            exams.exam_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            subjects.subject_name,
            subjects.subject_code

        FROM documents

        JOIN exams
            ON documents.exam_id = exams.exam_id

        JOIN subjects
            ON exams.subject_id = subjects.subject_id

        WHERE documents.document_type = 'QP'

        AND documents.version = (
            SELECT MAX(d2.version)
            FROM documents d2
            WHERE d2.exam_id = documents.exam_id
            AND d2.document_type = 'QP'
        )

        ORDER BY exams.exam_date DESC

    """).fetchall()

    connection.close()

    return render_template(
        "qp.html",
        papers=papers
    )
@app.route("/answer-keys")
def answer_keys():

    connection = get_db_connection()

    answer_keys = connection.execute("""
        SELECT
            documents.document_id,
            documents.file_path,
            documents.version,
            documents.uploaded_at,
            exams.exam_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            subjects.subject_name,
            subjects.subject_code

        FROM documents

        JOIN exams
            ON documents.exam_id = exams.exam_id

        JOIN subjects
            ON exams.subject_id = subjects.subject_id

        WHERE documents.document_type = 'ANSWER_KEY'

        AND documents.version = (
            SELECT MAX(d2.version)
            FROM documents d2
            WHERE d2.exam_id = documents.exam_id
            AND d2.document_type = 'ANSWER_KEY'
        )

        ORDER BY exams.exam_date DESC

    """).fetchall()

    connection.close()

    return render_template(
        "answerkey.html",
        answer_keys=answer_keys
    )
@app.route("/history/<int:exam_id>/<document_type>")
def document_history(exam_id, document_type):

    if document_type not in ["QP", "ANSWER_KEY"]:
        abort(404)

    connection = get_db_connection()

    history = connection.execute("""
        SELECT
            documents.document_id,
            documents.version,
            documents.file_path,
            documents.uploaded_at,
            exams.exam_name,
            exams.exam_date,
            subjects.subject_name,
            subjects.subject_code

        FROM documents

        JOIN exams
            ON documents.exam_id = exams.exam_id

        JOIN subjects
            ON exams.subject_id = subjects.subject_id

        WHERE documents.exam_id = ?
        AND documents.document_type = ?

        ORDER BY documents.version DESC

    """, (exam_id, document_type)).fetchall()

    connection.close()

    if not history:
        abort(404)

    return render_template(
        "history.html",
        history=history,
        document_type=document_type
    )
@app.route("/document/<int:document_id>")
def open_document(document_id):

    connection = get_db_connection()

    document = connection.execute(
        "SELECT file_path FROM documents WHERE document_id = ?",
        (document_id,)
    ).fetchone()

    connection.close()

    if document is None:
        abort(404)

    stored_path = document["file_path"].replace("\\", "/")
    filename = stored_path.split("/")[-1]

    file_bytes = read_object(stored_path)

    if file_bytes is None:
        abort(404)

    return send_file(
        io.BytesIO(file_bytes),
        mimetype="application/pdf",
        download_name=filename,
        as_attachment=False
    )





@app.route("/search")
def search():

    connection = get_db_connection()

    # Read selected filter values
    subject = request.args.get("subject", "").strip()
    semester = request.args.get("semester", "").strip()
    exam = request.args.get("exam", "").strip()
    academic_year = request.args.get("academic_year", "").strip()
    set_name = request.args.get("set_name", "").strip()
    keyword = request.args.get("keyword", "").strip()

    # Build search conditions
    conditions = []
    values = []

    if subject:
        try:
            subject = int(subject)
            conditions.append("subjects.subject_id = ?")
            values.append(subject)
        except ValueError:
            subject = ""

    if semester:
        try:
            semester = int(semester)
            conditions.append("subjects.semester = ?")
            values.append(semester)
        except ValueError:
            semester = ""

    if exam:
        conditions.append("exams.exam_name = ?")
        values.append(exam)

    if academic_year:
        conditions.append("exams.academic_year = ?")
        values.append(academic_year)

    if set_name:
        conditions.append("exams.set_name = ?")
        values.append(set_name)

    if keyword:
        conditions.append("""
            (
                subjects.subject_name LIKE ?
                OR subjects.subject_code LIKE ?
                OR exams.exam_name LIKE ?
                OR exams.set_name LIKE ?
            )
        """)

        search_value = "%" + keyword + "%"
        values.extend([search_value] * 4)

    # Get only the latest version of each document type
    sql = """
        SELECT
            documents.document_id,
            documents.document_type,
            documents.file_path,
            documents.version,
            exams.exam_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code,
            subjects.semester

        FROM documents

        JOIN exams
            ON documents.exam_id = exams.exam_id

        JOIN subjects
            ON exams.subject_id = subjects.subject_id

        WHERE documents.version = (
            SELECT MAX(d2.version)
            FROM documents d2
            WHERE d2.exam_id = documents.exam_id
            AND d2.document_type = documents.document_type
        )
    """

    if conditions:
        sql += " AND " + " AND ".join(conditions)

    sql += " ORDER BY subjects.subject_name, exams.exam_date"

    results = connection.execute(sql, values).fetchall()

    # Load subject dropdown options
    subjects = connection.execute("""
        SELECT subject_id, subject_name, subject_code
        FROM subjects
        ORDER BY subject_name
    """).fetchall()

    # Load semester options
    semesters = connection.execute("""
        SELECT DISTINCT semester
        FROM subjects
        ORDER BY semester
    """).fetchall()

    # Load exam options
    exams = connection.execute("""
        SELECT DISTINCT exam_name
        FROM exams
        ORDER BY exam_name
    """).fetchall()

    # Load academic year options
    academic_years = connection.execute("""
        SELECT DISTINCT academic_year
        FROM exams
        ORDER BY academic_year
    """).fetchall()

    # Load set options
    sets = connection.execute("""
        SELECT DISTINCT set_name
        FROM exams
        WHERE set_name IS NOT NULL
        ORDER BY set_name
    """).fetchall()

    connection.close()

    return render_template(
        "search.html",
        subjects=subjects,
        semesters=semesters,
        exams=exams,
        academic_years=academic_years,
        sets=sets,
        results=results
    )







@app.route("/upload", methods=["GET", "POST"])
def upload():

    connection = get_db_connection()

    subjects = connection.execute("""
        SELECT subject_id, subject_name, subject_code
        FROM subjects
        ORDER BY subject_name
    """).fetchall()

    exams = connection.execute("""
        SELECT exams.*, subjects.subject_name
        FROM exams
        JOIN subjects ON exams.subject_id = subjects.subject_id
        ORDER BY exams.exam_date
    """).fetchall()

    connection.close()

    if request.method == "POST":

        exam_id = request.form.get("exam_id")
        document_type = request.form.get("document_type")
        file = request.files.get("file")

        if not exam_id or not document_type or not file:
            flash("Please fill in all fields.")
            return redirect(url_for("upload"))

        if document_type not in ["QP", "ANSWER_KEY"]:
            flash("Invalid document type.")
            return redirect(url_for("upload"))

        connection = get_db_connection()

        exam = connection.execute(
            "SELECT exam_id FROM exams WHERE exam_id = ?",
            (exam_id,)
        ).fetchone()

        connection.close()

        if exam is None:
            flash("Please select a valid exam.")
            return redirect(url_for("upload"))

        if not file.filename:
            flash("Please select a PDF file.")
            return redirect(url_for("upload"))

        if not file.filename.lower().endswith(".pdf"):
            flash("Only PDF files are allowed.")
            return redirect(url_for("upload"))

        file.stream.seek(0)
        file_signature = file.stream.read(5)
        file.stream.seek(0)

        if file_signature != b"%PDF-":
            flash("Invalid PDF file.")
            return redirect(url_for("upload"))

        filename = secure_filename(file.filename)

        if not filename:
            flash("Invalid filename.")
            return redirect(url_for("upload"))

        unique_filename = f"{uuid4().hex}_{filename}"
        object_key = f"documents/{unique_filename}"

        try:
            save_object(
                object_key,
                file.stream,
                "application/pdf"
            )

            new_version = add_document(
                int(exam_id),
                document_type,
                object_key
            )

            flash(f"Version {new_version} uploaded successfully!")

        except Exception:
            app.logger.exception("Document upload failed")
            flash("Upload failed. Please try again.")

        return redirect(url_for("upload"))

    return render_template(
        "upload.html",
        subjects=subjects,
        exams=exams
    )




@app.route("/reports")
def reports():

    connection = get_db_connection()

    reports = connection.execute("""
        SELECT
            exams.exam_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code,

            MAX(
                CASE
                    WHEN documents.document_type = 'QP'
                    THEN 1 ELSE 0
                END
            ) AS has_qp,

            MAX(
                CASE
                    WHEN documents.document_type = 'ANSWER_KEY'
                    THEN 1 ELSE 0
                END
            ) AS has_answer_key

        FROM exams

        JOIN subjects
            ON exams.subject_id = subjects.subject_id

        LEFT JOIN documents
            ON exams.exam_id = documents.exam_id

        GROUP BY
            exams.exam_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code

        ORDER BY subjects.subject_name, exams.exam_date

    """).fetchall()

    connection.close()

    return render_template(
        "reports.html",
        reports=reports
    )
# Initialize database when application starts
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)