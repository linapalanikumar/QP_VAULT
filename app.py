
import os
import hmac
import io
import secrets
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from database import (
    init_db,
    get_db_connection,
    add_document,
    add_stored_file,
    list_stored_files,
    get_stored_file,
    count_stored_files,
    DATABASE_URL,
)
from cloud_storage import CLOUD_STORAGE_ENABLED, read_object, save_object
from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge
from uuid import uuid4

load_dotenv()

app = Flask(__name__)
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")
FLASK_ADMIN_PASSWORD = os.environ.get("FLASK_ADMIN_PASSWORD", "")
CLOUD_MODE = bool(DATABASE_URL)

if os.environ.get("APP_ENV") == "production" and not CLOUD_MODE:
    raise RuntimeError("Production mode needs DATABASE_URL; refusing to start with temporary local storage.")
if CLOUD_MODE and not CLOUD_STORAGE_ENABLED:
    raise RuntimeError("Cloud mode needs SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.")
if CLOUD_STORAGE_ENABLED and not CLOUD_MODE:
    raise RuntimeError("Cloud storage also needs DATABASE_URL so file details persist online.")
if CLOUD_MODE and (not FLASK_SECRET_KEY or not FLASK_ADMIN_PASSWORD):
    raise RuntimeError("Cloud mode needs FLASK_SECRET_KEY and FLASK_ADMIN_PASSWORD.")
if CLOUD_MODE and len(FLASK_ADMIN_PASSWORD) < 16:
    raise RuntimeError("FLASK_ADMIN_PASSWORD must be at least 16 characters in cloud mode.")

app.secret_key = FLASK_SECRET_KEY or os.urandom(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("APP_ENV") == "production"


@app.context_processor
def inject_template_security():
    def csrf_token():
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_urlsafe(32)
        return session["_csrf_token"]

    return {"csrf_token": csrf_token, "cloud_mode": CLOUD_MODE}


@app.before_request
def protect_cloud_routes():
    if request.method == "POST":
        supplied_token = request.form.get("_csrf_token", "")
        expected_token = session.get("_csrf_token", "")
        if not expected_token or not hmac.compare_digest(supplied_token, expected_token):
            abort(400, description="The form expired. Reload the page and try again.")

    if (
        CLOUD_MODE
        and request.endpoint not in {"login", "static"}
        and not session.get("cloud_authenticated")
    ):
        return redirect(url_for("login"))


@app.errorhandler(RequestEntityTooLarge)
def handle_large_file(error):
    flash("File is too large! Maximum allowed size is 20 MB.")
    destination = "drive" if request.endpoint == "drive_upload" else "upload"
    return redirect(url_for(destination))

UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")
DRIVE_FOLDER = os.path.join(UPLOAD_FOLDER, "drive")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["DRIVE_FOLDER"] = DRIVE_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(DRIVE_FOLDER, exist_ok=True)
init_db()


@app.route("/login", methods=["GET", "POST"])
def login():
    if not CLOUD_MODE:
        return redirect(url_for("home"))
    if request.method == "POST":
        password = request.form.get("password", "")
        if hmac.compare_digest(password, FLASK_ADMIN_PASSWORD):
            session.clear()
            session["cloud_authenticated"] = True
            return redirect(url_for("home"))
        flash("That password did not match.")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def home():

    connection = get_db_connection()

    total_qp = connection.execute("""
        SELECT COUNT(*) AS row_count
        FROM documents
        WHERE document_type = 'QP'
    """).fetchone()["row_count"]

    total_answer_keys = connection.execute("""
        SELECT COUNT(*) AS row_count
        FROM documents
        WHERE document_type = 'ANSWER_KEY'
    """).fetchone()["row_count"]

    connection.close()
    total_drive_files = count_stored_files()

    connection = get_db_connection()

    missing_qp = connection.execute("""
        SELECT COUNT(*) AS row_count
        FROM exams
        WHERE exam_id NOT IN (
            SELECT exam_id
            FROM documents
            WHERE document_type = 'QP'
        )
    """).fetchone()["row_count"]

    missing_answer_keys = connection.execute("""
        SELECT COUNT(*) AS row_count
        FROM exams
        WHERE exam_id NOT IN (
            SELECT exam_id
            FROM documents
            WHERE document_type = 'ANSWER_KEY'
        )
    """).fetchone()["row_count"]

    connection.close()

    return render_template(
        "home.html",
        total_qp=total_qp,
        total_answer_keys=total_answer_keys,
        total_drive_files=total_drive_files,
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
        flash("That filename is not valid. Rename the file and try again.")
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
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            subjects.subject_name,
            subjects.subject_code
        FROM documents
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
        WHERE documents.document_type = 'QP'
    """).fetchall()

    connection.close()

    return render_template("qp.html", papers=papers)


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
        as_attachment=False,
    )


@app.route("/answer-keys")
def answer_keys():
    connection = get_db_connection()

    answer_keys = connection.execute("""
        SELECT
            documents.document_id,
            documents.file_path,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            subjects.subject_name,
            subjects.subject_code
        FROM documents
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
        WHERE documents.document_type = 'ANSWER_KEY'
    """).fetchall()
    

    connection.close()

    return render_template(
        "answerkey.html",
        answer_keys=answer_keys
    )






@app.route("/search")
def search():
    connection = get_db_connection()

    # Read the values selected by the user
    subject = request.args.get("subject", "")
    semester = request.args.get("semester", "")
    exam = request.args.get("exam", "")
    academic_year = request.args.get("academic_year", "")
    set_name = request.args.get("set_name", "")
    keyword = request.args.get("keyword", "").strip()

    # Build the search conditions
    conditions = []
    values = []

    if subject:
        conditions.append("subjects.subject_id = ?")
        try:
            values.append(int(subject))
        except ValueError:
            conditions.pop()

    if semester:
        conditions.append("subjects.semester = ?")
        try:
            values.append(int(semester))
        except ValueError:
            conditions.pop()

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

    # Create the SQL query
    sql = """
        SELECT
            documents.document_id,
            documents.document_type,
            documents.file_path,
            documents.version,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code,
            subjects.semester
        FROM documents
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
    """

    if conditions:
        sql += " WHERE " + " AND ".join(conditions)

    sql += " ORDER BY subjects.subject_name, exams.exam_date"

    results = connection.execute(sql, values).fetchall()

    # Load dropdown options
    subjects = connection.execute("""
        SELECT subject_id, subject_name, subject_code
        FROM subjects
        ORDER BY subject_name
    """).fetchall()

    semesters = connection.execute("""
        SELECT DISTINCT semester FROM subjects ORDER BY semester
    """).fetchall()

    exams = connection.execute("""
        SELECT DISTINCT exam_name FROM exams ORDER BY exam_name
    """).fetchall()

    academic_years = connection.execute("""
        SELECT DISTINCT academic_year FROM exams ORDER BY academic_year
    """).fetchall()

    sets = connection.execute("""
        SELECT DISTINCT set_name FROM exams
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
        SELECT exam_id, exam_name, exam_date, subject_id
        FROM exams
        ORDER BY exam_date DESC
    """).fetchall()

    connection.close()

    if request.method == "POST":

        exam_id = request.form.get("exam_id")
        document_type = request.form.get("document_type")
        file = request.files.get("file")

        # Check required fields
        if not exam_id or not document_type or not file:
            flash("Please fill in all fields.")
            return redirect(url_for("upload"))

        # Check document type
        if document_type not in ["QP", "ANSWER_KEY"]:
            flash("Invalid document type.")
            return redirect(url_for("upload"))

        # Check exam ID
        connection = get_db_connection()

        exam = connection.execute(
            "SELECT exam_id FROM exams WHERE exam_id = ?",
            (exam_id,)
        ).fetchone()

        connection.close()

        if exam is None:
            flash("Please select a valid exam.")
            return redirect(url_for("upload"))

        # Check whether a file was selected
        if file.filename == "":
            flash("Please select a PDF file.")
            return redirect(url_for("upload"))

        # Check PDF extension
        if not file.filename.lower().endswith(".pdf"):
            flash("Only PDF files are allowed.")
            return redirect(url_for("upload"))

        # Check actual PDF signature
        file.stream.seek(0)
        file_signature = file.stream.read(5)
        file.stream.seek(0)

        if file_signature != b"%PDF-":
            flash("Invalid PDF file.")
            return redirect(url_for("upload"))

        # Prevent duplicate documents
        connection = get_db_connection()

        existing_document = connection.execute("""
            SELECT document_id
            FROM documents
            WHERE exam_id = ? AND document_type = ?
        """, (int(exam_id), document_type)).fetchone()

        connection.close()

        if existing_document:
            flash("This document already exists for the selected exam.")
            return redirect(url_for("upload"))

        # Create a safe, unique filename
        filename = secure_filename(file.filename)

        if not filename:
            flash("Invalid filename.")
            return redirect(url_for("upload"))

        unique_filename = str(uuid4()) + "_" + filename

        object_key = f"documents/{unique_filename}"

        # Save PDF and database record
        try:
            save_object(object_key, file.stream, "application/pdf")

            add_document(
                int(exam_id),
                document_type,
                object_key
            )

            flash("Document uploaded successfully!")

        except Exception as e:
            app.logger.exception("Exam document upload failed: %s", e)

            flash("Upload failed. Please try again.")

        return redirect(url_for("upload"))

    # Display upload page (GET request)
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

        GROUP BY exams.exam_id, subjects.subject_name, subjects.subject_code

        ORDER BY subjects.subject_name, exams.exam_date
    """).fetchall()

    connection.close()

    return render_template(
        "reports.html",
        reports=reports
    )

if __name__ == "__main__":
    app.run(debug=(not CLOUD_MODE and os.environ.get("APP_ENV") != "production"))
