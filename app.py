
import os
import hmac
import io
import secrets
from functools import wraps
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    g,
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
    authenticate_user,
    ensure_initial_admin,
    get_user_by_id,
    create_user,
    get_user_by_email,
    list_students,
    count_students,
    toggle_student_status,
    reset_student_password,
    add_subject,
    list_subjects_with_counts,
    get_subject,
    subject_code_exists,
    update_subject,
    delete_subject_if_unused,
    add_exam,
    list_exams_with_counts,
    get_exam,
    update_exam,
    delete_exam_if_unused,
    list_official_documents,
    list_official_document_versions,
    get_official_document,
    update_official_document_metadata,
    delete_official_document_version,
    delete_official_document_versions_by_ids,
    delete_official_document_history,
    PERSONAL_CATEGORIES,
    add_personal_document,
    count_personal_documents,
    get_personal_document_for_user,
    list_personal_documents_for_user,
    get_personal_filter_options,
    delete_personal_document_for_user,
    DATABASE_URL,
)
from cloud_storage import CLOUD_STORAGE_ENABLED, delete_object, read_object, save_object
from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge
from uuid import uuid4

load_dotenv()

app = Flask(__name__)
APP_ENV = os.environ.get("APP_ENV", "").strip().lower()
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")
FLASK_ADMIN_PASSWORD = os.environ.get("FLASK_ADMIN_PASSWORD", "")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@qpvault.local").strip().lower() or "admin@qpvault.local"
ADMIN_NAME = os.environ.get("ADMIN_NAME", "Faculty Admin").strip() or "Faculty Admin"
CLOUD_MODE = bool(DATABASE_URL)

if APP_ENV == "production" and not CLOUD_MODE:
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
app.config["SESSION_COOKIE_SECURE"] = APP_ENV == "production"


@app.context_processor
def inject_template_security():
    def csrf_token():
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_urlsafe(32)
        return session["_csrf_token"]

    return {
        "csrf_token": csrf_token,
        "cloud_mode": CLOUD_MODE,
        "current_user": getattr(g, "current_user", None),
    }


def login_required(view):
    """Require an active authenticated user session."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "current_user", None) is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    """Require an authenticated Faculty/Admin account (HTTP 403 otherwise)."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = getattr(g, "current_user", None)
        if user is None:
            return redirect(url_for("login"))
        if user["role"] != "admin":
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def student_required(view):
    """Require an authenticated Student account; Faculty/Admin get HTTP 403."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = getattr(g, "current_user", None)
        if user is None:
            return redirect(url_for("login"))
        if user["role"] != "student":
            abort(403)
        return view(*args, **kwargs)

    return wrapped


@app.before_request
def protect_routes():
    if request.method == "POST":
        supplied_token = request.form.get("_csrf_token", "")
        expected_token = session.get("_csrf_token", "")
        if not expected_token or not hmac.compare_digest(supplied_token, expected_token):
            abort(400, description="The form expired. Reload the page and try again.")

    g.current_user = None
    user_id = session.get("user_id")
    if user_id is not None:
        user = get_user_by_id(user_id)
        if user is not None and user["account_status"] == "active":
            g.current_user = user
        else:
            session.clear()

    if request.endpoint not in {"login", "static"} and g.current_user is None:
        return redirect(url_for("login"))


@app.errorhandler(RequestEntityTooLarge)
def handle_large_file(error):
    flash("File is too large! Maximum allowed size is 20 MB.")
    if request.endpoint == "drive_upload":
        return redirect(url_for("drive"))
    if request.endpoint == "personal_upload":
        return redirect(url_for("personal_upload"))
    if request.endpoint == "edit_official_document":
        return redirect(url_for("admin_documents"))
    return redirect(url_for("upload"))


def _validate_pdf_upload(file):
    """Validate PDF extension, magic signature, filename, and return (safe_filename, file_size, error)."""
    if file is None or not file.filename:
        return None, 0, "Please select a PDF file."
    if not file.filename.lower().endswith(".pdf"):
        return None, 0, "Only PDF files are allowed."

    file.stream.seek(0)
    file_signature = file.stream.read(5)
    file.stream.seek(0, os.SEEK_END)
    file_size = file.stream.tell()
    file.stream.seek(0)

    if file_signature != b"%PDF-":
        return None, 0, "Invalid PDF file."

    filename = secure_filename(file.filename)
    if not filename:
        return None, 0, "Invalid filename."

    return filename, file_size, None


def _store_official_pdf(file, document_type):
    """Validate an uploaded official PDF and save it under official/qp/ or official/answer_keys/."""
    filename, _, error_message = _validate_pdf_upload(file)
    if error_message:
        return None, error_message

    folder = "official/qp" if document_type == "QP" else "official/answer_keys"
    object_key = f"{folder}/{uuid4().hex}_{filename}"
    save_object(object_key, file.stream, "application/pdf")
    return object_key, None


def _save_official_version_with_cleanup(exam_id, document_type, file):
    """Upload official PDF and insert DB version; delete newly uploaded object if DB insert fails."""
    object_key, error_message = _store_official_pdf(file, document_type)
    if error_message:
        return None, error_message

    try:
        new_version = add_document(exam_id, document_type, object_key)
        return new_version, None
    except Exception:
        try:
            delete_object(object_key)
        except Exception:
            app.logger.exception(
                "Failed cleaning up newly uploaded official object %s after DB error",
                object_key,
            )
        raise


UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")
DRIVE_FOLDER = os.path.join(UPLOAD_FOLDER, "drive")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["DRIVE_FOLDER"] = DRIVE_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(DRIVE_FOLDER, exist_ok=True)
init_db()
ensure_initial_admin(ADMIN_EMAIL, FLASK_ADMIN_PASSWORD, ADMIN_NAME)


@app.route("/login", methods=["GET", "POST"])
def login():
    if getattr(g, "current_user", None) is not None:
        return redirect(url_for("home"))

    entered_email = ""
    if request.method == "POST":
        entered_email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user, error_message = authenticate_user(entered_email, password)
        if user is not None:
            session.clear()
            session["user_id"] = user["user_id"]
            session["user_role"] = user["role"]
            return redirect(url_for("home"))
        flash(error_message)

    return render_template("login.html", entered_email=entered_email)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been signed out.")
    return redirect(url_for("login"))


@app.route("/")
@login_required
def home():
    connection = get_db_connection()

    total_qp = connection.execute("""
        SELECT COUNT(DISTINCT exam_id) AS row_count
        FROM documents
        WHERE document_type = 'QP'
    """).fetchone()["row_count"]

    total_answer_keys = connection.execute("""
        SELECT COUNT(DISTINCT exam_id) AS row_count
        FROM documents
        WHERE document_type = 'ANSWER_KEY'
    """).fetchone()["row_count"]

    total_subjects = connection.execute(
        "SELECT COUNT(*) AS row_count FROM subjects"
    ).fetchone()["row_count"]

    if g.current_user["role"] == "admin":
        missing_qp = connection.execute("""
            SELECT COUNT(*) AS row_count
            FROM exams
            WHERE NOT EXISTS (
                SELECT 1
                FROM documents
                WHERE documents.exam_id = exams.exam_id
                AND documents.document_type = 'QP'
            )
        """).fetchone()["row_count"]

        missing_answer_keys = connection.execute("""
            SELECT COUNT(*) AS row_count
            FROM exams
            WHERE NOT EXISTS (
                SELECT 1
                FROM documents
                WHERE documents.exam_id = exams.exam_id
                AND documents.document_type = 'ANSWER_KEY'
            )
        """).fetchone()["row_count"]

        total_exams = connection.execute(
            "SELECT COUNT(*) AS row_count FROM exams"
        ).fetchone()["row_count"]
        connection.close()

        total_drive_files = count_stored_files()
        total_students = count_students()

        return render_template(
            "admin_dashboard.html",
            total_qp=total_qp,
            total_answer_keys=total_answer_keys,
            total_drive_files=total_drive_files,
            missing_qp=missing_qp,
            missing_answer_keys=missing_answer_keys,
            total_subjects=total_subjects,
            total_exams=total_exams,
            total_students=total_students,
        )

    connection.close()
    total_personal_docs = count_personal_documents(g.current_user["user_id"])
    return render_template(
        "student_dashboard.html",
        total_qp=total_qp,
        total_answer_keys=total_answer_keys,
        total_subjects=total_subjects,
        total_personal_docs=total_personal_docs,
    )


@app.route("/drive")
@login_required
@admin_required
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
@login_required
@admin_required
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
@login_required
@admin_required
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
@login_required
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
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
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


@app.route("/history/<int:exam_id>/<document_type>")
@login_required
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
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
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
@login_required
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
@login_required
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
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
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





@app.route("/search")
@login_required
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
            subject_val = int(subject)
            conditions.append("subjects.subject_id = ?")
            values.append(subject_val)
        except ValueError:
            pass

    if semester:
        try:
            semester_val = int(semester)
            conditions.append("subjects.semester = ?")
            values.append(semester_val)
        except ValueError:
            pass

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

    # Create the SQL query for latest version of each exam's document type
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
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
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
@login_required
@admin_required
def upload():

    connection = get_db_connection()

    subjects = connection.execute("""
        SELECT subject_id, subject_name, subject_code
        FROM subjects
        ORDER BY subject_name
    """).fetchall()

    exams = connection.execute("""
        SELECT exams.exam_id, exams.exam_name, exams.exam_date, exams.subject_id, subjects.subject_name
        FROM exams
        JOIN subjects ON exams.subject_id = subjects.subject_id
        ORDER BY exams.exam_date DESC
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

        # Save PDF and database record under official/qp/ or official/answer_keys/
        try:
            new_version, error_message = _save_official_version_with_cleanup(
                int(exam_id),
                document_type,
                file,
            )
            if error_message:
                flash(error_message)
                return redirect(url_for("upload"))

            flash(f"Version {new_version} uploaded successfully!")

        except Exception as e:
            app.logger.exception("Exam document upload failed: %s", e)
            flash("Upload failed. Please try again.")

        return redirect(url_for("upload"))

    return render_template(
        "upload.html",
        subjects=subjects,
        exams=exams
    )




@app.route("/reports")
@login_required
@admin_required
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


@app.route("/admin/subjects", methods=["GET", "POST"])
@login_required
@admin_required
def admin_subjects():
    if request.method == "POST":
        subject_name = request.form.get("subject_name", "").strip()
        subject_code = request.form.get("subject_code", "").strip().upper()
        semester_raw = request.form.get("semester", "").strip()

        if not subject_name or not subject_code or not semester_raw:
            flash("Subject name, subject code, and semester are required.")
            return redirect(url_for("admin_subjects"))

        try:
            semester = int(semester_raw)
            if semester < 1:
                raise ValueError
        except ValueError:
            flash("Semester must be a positive number.")
            return redirect(url_for("admin_subjects"))

        if subject_code_exists(subject_code):
            flash("A subject with that subject code already exists.")
            return redirect(url_for("admin_subjects"))

        add_subject(subject_name, subject_code, semester)
        flash("Subject added successfully.")
        return redirect(url_for("admin_subjects"))

    subjects = list_subjects_with_counts()
    return render_template("admin_subjects.html", subjects=subjects)


@app.route("/admin/subjects/<int:subject_id>/edit", methods=["POST"])
@login_required
@admin_required
def edit_subject(subject_id):
    if get_subject(subject_id) is None:
        abort(404)

    subject_name = request.form.get("subject_name", "").strip()
    subject_code = request.form.get("subject_code", "").strip().upper()
    semester_raw = request.form.get("semester", "").strip()

    if not subject_name or not subject_code or not semester_raw:
        flash("Subject name, subject code, and semester are required.")
        return redirect(url_for("admin_subjects"))

    try:
        semester = int(semester_raw)
        if semester < 1:
            raise ValueError
    except ValueError:
        flash("Semester must be a positive number.")
        return redirect(url_for("admin_subjects"))

    if subject_code_exists(subject_code, exclude_subject_id=subject_id):
        flash("Another subject already uses that subject code.")
        return redirect(url_for("admin_subjects"))

    update_subject(subject_id, subject_name, subject_code, semester)
    flash("Subject updated successfully.")
    return redirect(url_for("admin_subjects"))


@app.route("/admin/subjects/<int:subject_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_subject(subject_id):
    if get_subject(subject_id) is None:
        abort(404)
    _, message = delete_subject_if_unused(subject_id)
    flash(message)
    return redirect(url_for("admin_subjects"))


@app.route("/admin/exams", methods=["GET", "POST"])
@login_required
@admin_required
def admin_exams():
    if request.method == "POST":
        subject_id_raw = request.form.get("subject_id", "").strip()
        exam_name = request.form.get("exam_name", "").strip()
        exam_date = request.form.get("exam_date", "").strip()
        set_name = request.form.get("set_name", "").strip()
        academic_year = request.form.get("academic_year", "").strip()

        if not subject_id_raw or not exam_name:
            flash("Subject and exam name are required.")
            return redirect(url_for("admin_exams"))

        try:
            subject_id = int(subject_id_raw)
        except ValueError:
            flash("Please select a valid subject.")
            return redirect(url_for("admin_exams"))

        if get_subject(subject_id) is None:
            flash("Please select a valid subject.")
            return redirect(url_for("admin_exams"))

        add_exam(subject_id, exam_name, exam_date, set_name, academic_year)
        flash("Exam added successfully.")
        return redirect(url_for("admin_exams"))

    subjects = list_subjects_with_counts()
    exams = list_exams_with_counts()
    return render_template("admin_exams.html", subjects=subjects, exams=exams)


@app.route("/admin/exams/<int:exam_id>/edit", methods=["POST"])
@login_required
@admin_required
def edit_exam(exam_id):
    if get_exam(exam_id) is None:
        abort(404)

    subject_id_raw = request.form.get("subject_id", "").strip()
    exam_name = request.form.get("exam_name", "").strip()
    exam_date = request.form.get("exam_date", "").strip()
    set_name = request.form.get("set_name", "").strip()
    academic_year = request.form.get("academic_year", "").strip()

    if not subject_id_raw or not exam_name:
        flash("Subject and exam name are required.")
        return redirect(url_for("admin_exams"))

    try:
        subject_id = int(subject_id_raw)
    except ValueError:
        flash("Please select a valid subject.")
        return redirect(url_for("admin_exams"))

    if get_subject(subject_id) is None:
        flash("Please select a valid subject.")
        return redirect(url_for("admin_exams"))

    update_exam(exam_id, subject_id, exam_name, exam_date, set_name, academic_year)
    flash("Exam updated successfully.")
    return redirect(url_for("admin_exams"))


@app.route("/admin/exams/<int:exam_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_exam(exam_id):
    if get_exam(exam_id) is None:
        abort(404)
    _, message = delete_exam_if_unused(exam_id)
    flash(message)
    return redirect(url_for("admin_exams"))


@app.route("/admin/students", methods=["GET", "POST"])
@login_required
@admin_required
def admin_students():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("Name, email, and password are required.")
            return redirect(url_for("admin_students"))

        if len(password) < 8:
            flash("Student password must be at least 8 characters long.")
            return redirect(url_for("admin_students"))

        if get_user_by_email(email) is not None:
            flash("An account with that email already exists.")
            return redirect(url_for("admin_students"))

        create_user(name, email, password, role="student", account_status="active")
        flash(f"Student account created for {email}.")
        return redirect(url_for("admin_students"))

    students = list_students()
    return render_template("admin_students.html", students=students)


@app.route("/admin/students/<int:user_id>/toggle-status", methods=["POST"])
@login_required
@admin_required
def toggle_student_account(user_id):
    new_status = toggle_student_status(user_id)
    if new_status is None:
        abort(404)
    flash(f"Student account is now {new_status}.")
    return redirect(url_for("admin_students"))


@app.route("/admin/students/<int:user_id>/reset-password", methods=["POST"])
@login_required
@admin_required
def reset_student_account_password(user_id):
    new_password = request.form.get("new_password", "")
    if len(new_password) < 8:
        flash("New password must be at least 8 characters long.")
        return redirect(url_for("admin_students"))

    if not reset_student_password(user_id, new_password):
        abort(404)
    flash("Student password updated.")
    return redirect(url_for("admin_students"))


@app.route("/admin/documents")
@login_required
@admin_required
def admin_documents():
    documents = list_official_documents()
    return render_template("admin_documents.html", documents=documents)


@app.route("/admin/documents/<int:document_id>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def edit_official_document(document_id):
    document = get_official_document(document_id)
    if document is None:
        abort(404)

    exams = list_exams_with_counts()

    if request.method == "POST":
        exam_id_raw = request.form.get("exam_id", "").strip()
        document_type = request.form.get("document_type", "").strip()
        replacement_file = request.files.get("file")

        if document_type not in ("QP", "ANSWER_KEY"):
            flash("Invalid document type.")
            return redirect(url_for("edit_official_document", document_id=document_id))

        try:
            new_exam_id = int(exam_id_raw)
        except ValueError:
            flash("Please select a valid exam.")
            return redirect(url_for("edit_official_document", document_id=document_id))

        if get_exam(new_exam_id) is None:
            flash("Please select a valid exam.")
            return redirect(url_for("edit_official_document", document_id=document_id))

        # If a replacement PDF is provided, create a new version and preserve old versions.
        if replacement_file and replacement_file.filename:
            try:
                new_version, error_message = _save_official_version_with_cleanup(
                    new_exam_id,
                    document_type,
                    replacement_file,
                )
                if error_message:
                    flash(error_message)
                    return redirect(url_for("edit_official_document", document_id=document_id))
                flash(f"New version (Version {new_version}) uploaded; previous versions preserved.")
                return redirect(url_for("document_history", exam_id=new_exam_id, document_type=document_type))
            except Exception as exc:
                app.logger.exception("Official document replacement failed: %s", exc)
                flash("Replacement upload failed. Please try again.")
                return redirect(url_for("edit_official_document", document_id=document_id))

        update_official_document_metadata(document_id, new_exam_id, document_type)
        flash("Official document metadata updated.")
        return redirect(url_for("admin_documents"))

    return render_template("admin_edit_document.html", document=document, exams=exams)


@app.route("/admin/documents/<int:document_id>/delete-version", methods=["POST"])
@login_required
@admin_required
def delete_official_version(document_id):
    document = get_official_document(document_id)
    if document is None:
        abort(404)

    file_path = document["file_path"]
    try:
        # Delete storage object first (False means 404/already missing, safe to proceed).
        delete_object(file_path)
    except Exception as exc:
        app.logger.exception("Failed deleting storage object for version %s: %s", document_id, exc)
        flash("Could not delete the PDF from storage. The database record was preserved.")
        if request.form.get("next", "") == "history":
            return redirect(
                url_for(
                    "document_history",
                    exam_id=document["exam_id"],
                    document_type=document["document_type"],
                )
            )
        return redirect(url_for("admin_documents"))

    delete_official_document_version(document_id)
    flash(f"Deleted Version {document['version']} only.")

    next_target = request.form.get("next", "")
    if next_target == "history":
        connection = get_db_connection()
        remaining = connection.execute(
            "SELECT COUNT(*) AS total FROM documents WHERE exam_id = ? AND document_type = ?",
            (document["exam_id"], document["document_type"]),
        ).fetchone()["total"]
        connection.close()
        if remaining > 0:
            return redirect(
                url_for(
                    "document_history",
                    exam_id=document["exam_id"],
                    document_type=document["document_type"],
                )
            )
    return redirect(url_for("admin_documents"))


@app.route("/admin/documents/<int:exam_id>/<document_type>/delete-history", methods=["POST"])
@login_required
@admin_required
def delete_official_history(exam_id, document_type):
    if document_type not in ("QP", "ANSWER_KEY"):
        abort(404)

    versions = list_official_document_versions(exam_id, document_type)
    if not versions:
        abort(404)

    deleted_ids = []
    failed_versions = []
    for row in versions:
        try:
            # False indicates 404/not found in storage and is safe to clean up in DB.
            delete_object(row["file_path"])
            deleted_ids.append(row["document_id"])
        except Exception as exc:
            app.logger.exception(
                "Failed deleting storage object %s (version %s): %s",
                row["file_path"],
                row["version"],
                exc,
            )
            failed_versions.append(row["version"])

    if deleted_ids:
        delete_official_document_versions_by_ids(deleted_ids)

    if not failed_versions:
        flash(f"Deleted entire document history ({len(deleted_ids)} version(s)).")
    elif deleted_ids:
        failed_label = ", ".join(str(v) for v in failed_versions)
        flash(
            f"Partially deleted document history: removed {len(deleted_ids)} version(s), "
            f"but storage deletion failed for version(s) {failed_label}; their database records were preserved."
        )
    else:
        flash("Could not delete document history from storage. All database records were preserved.")

    return redirect(url_for("admin_documents"))


@app.route("/personal")
@login_required
@student_required
def personal_documents():
    user_id = g.current_user["user_id"]
    title = request.args.get("title", "").strip()
    subject = request.args.get("subject", "").strip()
    semester = request.args.get("semester", "").strip()
    category = request.args.get("category", "").strip()
    upload_date = request.args.get("upload_date", "").strip()
    keyword = request.args.get("keyword", "").strip()

    documents = list_personal_documents_for_user(
        user_id,
        title=title,
        subject=subject,
        semester=semester,
        category=category,
        upload_date=upload_date,
        keyword=keyword,
    )
    subjects, semesters = get_personal_filter_options(user_id)
    total_count = count_personal_documents(user_id)

    return render_template(
        "personal_documents.html",
        documents=documents,
        subjects=subjects,
        semesters=semesters,
        categories=PERSONAL_CATEGORIES,
        total_count=total_count,
    )


@app.route("/personal/upload", methods=["GET", "POST"])
@login_required
@student_required
def personal_upload():
    user_id = g.current_user["user_id"]

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        subject = request.form.get("subject", "").strip()
        semester_raw = request.form.get("semester", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        file = request.files.get("file")

        if not title or not subject or not category:
            flash("Title, subject, and category are required.")
            return redirect(url_for("personal_upload"))

        if category not in PERSONAL_CATEGORIES:
            flash("Please choose a valid category.")
            return redirect(url_for("personal_upload"))

        semester = None
        if semester_raw:
            try:
                semester = int(semester_raw)
                if semester < 1:
                    raise ValueError
            except ValueError:
                flash("Semester must be a positive number.")
                return redirect(url_for("personal_upload"))

        filename, file_size, error_message = _validate_pdf_upload(file)
        if error_message:
            flash(error_message)
            return redirect(url_for("personal_upload"))

        object_key = f"students/{user_id}/personal/{uuid4().hex}_{filename}"
        try:
            save_object(object_key, file.stream, "application/pdf")
        except Exception as exc:
            app.logger.exception("Personal PDF storage upload failed: %s", exc)
            flash("Upload failed. Please try again.")
            return redirect(url_for("personal_upload"))

        try:
            add_personal_document(
                user_id=user_id,
                title=title,
                subject=subject,
                semester=semester,
                category=category,
                description=description,
                original_filename=filename,
                object_key=object_key,
                file_size=file_size,
                content_type="application/pdf",
            )
        except Exception as exc:
            app.logger.exception("Personal PDF database insert failed: %s", exc)
            try:
                delete_object(object_key)
            except Exception:
                app.logger.exception("Failed cleaning up storage object %s after DB error", object_key)
            flash("Upload failed. Please try again.")
            return redirect(url_for("personal_upload"))

        flash("Personal PDF uploaded to your private library.")
        return redirect(url_for("personal_documents"))

    return render_template("personal_upload.html", categories=PERSONAL_CATEGORIES)


@app.route("/personal/<int:personal_document_id>")
@login_required
@student_required
def open_personal_document(personal_document_id):
    doc = get_personal_document_for_user(personal_document_id, g.current_user["user_id"])
    if doc is None:
        abort(404)

    file_bytes = read_object(doc["object_key"])
    if file_bytes is None:
        abort(404)

    return send_file(
        io.BytesIO(file_bytes),
        mimetype=doc["content_type"] or "application/pdf",
        download_name=doc["original_filename"],
        as_attachment=False,
    )


@app.route("/personal/<int:personal_document_id>/download")
@login_required
@student_required
def download_personal_document(personal_document_id):
    doc = get_personal_document_for_user(personal_document_id, g.current_user["user_id"])
    if doc is None:
        abort(404)

    file_bytes = read_object(doc["object_key"])
    if file_bytes is None:
        abort(404)

    return send_file(
        io.BytesIO(file_bytes),
        mimetype=doc["content_type"] or "application/pdf",
        download_name=doc["original_filename"],
        as_attachment=True,
    )


@app.route("/personal/<int:personal_document_id>/delete", methods=["POST"])
@login_required
@student_required
def delete_personal_document(personal_document_id):
    user_id = g.current_user["user_id"]
    doc = get_personal_document_for_user(personal_document_id, user_id)
    if doc is None:
        abort(404)

    # Keep a temporary backup in case DB deletion fails after storage deletion.
    backup_bytes = None
    try:
        backup_bytes = read_object(doc["object_key"])
    except Exception as exc:
        app.logger.warning(
            "Could not buffer personal PDF %s before delete: %s",
            doc["object_key"],
            exc,
        )

    try:
        delete_object(doc["object_key"])
    except Exception as exc:
        app.logger.exception("Personal PDF storage delete failed for %s: %s", personal_document_id, exc)
        flash("Could not delete the PDF from storage. Your record was preserved.")
        return redirect(url_for("personal_documents"))

    try:
        delete_personal_document_for_user(personal_document_id, user_id)
    except Exception as exc:
        app.logger.exception(
            "Personal PDF database delete failed for %s after removing storage object %s: %s",
            personal_document_id,
            doc["object_key"],
            exc,
        )
        if backup_bytes is not None:
            try:
                save_object(
                    doc["object_key"],
                    io.BytesIO(backup_bytes),
                    doc["content_type"] or "application/pdf",
                )
                flash("Could not delete the database record. Your PDF was restored so your library stays consistent.")
                return redirect(url_for("personal_documents"))
            except Exception as restore_exc:
                app.logger.exception(
                    "CRITICAL: Failed restoring personal PDF %s after DB delete error: %s",
                    doc["object_key"],
                    restore_exc,
                )
                flash("Database error occurred after removing the file from storage. Please retry deletion or contact support.")
                return redirect(url_for("personal_documents"))

        flash("Could not remove the database record. Please retry deletion.")
        return redirect(url_for("personal_documents"))

    flash("Personal PDF deleted.")
    return redirect(url_for("personal_documents"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=(not CLOUD_MODE and APP_ENV != "production"))
