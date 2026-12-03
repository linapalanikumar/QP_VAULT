import sqlite3
import os
from dotenv import load_dotenv
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

# Get the folder where database.py is located
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Create database folder automatically if it doesn't exist
DATABASE_DIR = os.path.join(BASE_DIR, "database")
os.makedirs(DATABASE_DIR, exist_ok=True)

# Location of database file (allow override for isolated testing)
DB_PATH = os.environ.get("QP_VAULT_DB_PATH", "").strip() or os.path.join(DATABASE_DIR, "qp_vault.db")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()


class PostgresConnection:
    """Keep the app's existing execute/commit/close interface for PostgreSQL."""

    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, parameters=()):
        return self.connection.execute(query.replace("?", "%s"), parameters)

    def commit(self):
        self.connection.commit()

    def close(self):
        self.connection.close()


def get_db_connection():
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row

        connection = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        return PostgresConnection(connection)

    connection = sqlite3.connect(DB_PATH)

    # Allows access to columns using their names
    connection.row_factory = sqlite3.Row

    # Enables foreign key relationships
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


def init_db():
    connection = get_db_connection()

    id_column = "SERIAL PRIMARY KEY" if DATABASE_URL else "INTEGER PRIMARY KEY AUTOINCREMENT"

    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS subjects (
            subject_id {id_column},
            subject_name TEXT NOT NULL,
            subject_code TEXT NOT NULL UNIQUE,
            semester INTEGER
        )
    """)

    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS exams (
            exam_id {id_column},
            subject_id INTEGER NOT NULL,
            exam_name TEXT NOT NULL,
            exam_date TEXT,
            set_name TEXT,
            academic_year TEXT,
            FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
        )
    """)

    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS documents (
            document_id {id_column},
            exam_id INTEGER NOT NULL,
            document_type TEXT NOT NULL
                CHECK (document_type IN ('QP', 'ANSWER_KEY')),
            file_path TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (exam_id) REFERENCES exams(exam_id)
        )
    """)

    # General files stored in the My Drive area. Keep this separate from
    # exam documents so the existing QP / answer-key workflow is unchanged.
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS stored_files (
            file_id {id_column},
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL UNIQUE,
            content_type TEXT,
            file_size INTEGER NOT NULL DEFAULT 0,
            uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # User accounts for role-based Faculty/Admin and Student access.
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS users (
            user_id {id_column},
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL
                CHECK (role IN ('admin', 'student')),
            account_status TEXT NOT NULL DEFAULT 'active'
                CHECK (account_status IN ('active', 'disabled')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Private student personal PDFs, strictly owned by user_id and isolated from official docs.
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS personal_documents (
            personal_document_id {id_column},
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            subject TEXT NOT NULL,
            semester INTEGER,
            category TEXT NOT NULL
                CHECK (category IN ('Notes', 'Assignments', 'Reference Material', 'Practice Questions', 'Other')),
            description TEXT,
            original_filename TEXT NOT NULL,
            object_key TEXT NOT NULL UNIQUE,
            file_size INTEGER NOT NULL DEFAULT 0,
            content_type TEXT NOT NULL DEFAULT 'application/pdf',
            uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id)
        )
    """)

    connection.commit()
    connection.close()


PERSONAL_CATEGORIES = (
    "Notes",
    "Assignments",
    "Reference Material",
    "Practice Questions",
    "Other",
)


def normalize_email(email):
    return (email or "").strip().lower()


def create_user(name, email, password, role="student", account_status="active"):
    """Create a user account with a securely hashed password."""
    if role not in ("admin", "student"):
        raise ValueError("Invalid user role.")
    if account_status not in ("active", "disabled"):
        raise ValueError("Invalid account status.")
    clean_name = (name or "").strip()
    clean_email = normalize_email(email)
    if not clean_name or not clean_email or not password:
        raise ValueError("Name, email, and password are required.")

    password_hash = generate_password_hash(password)
    connection = get_db_connection()
    query = """
        INSERT INTO users (name, email, password_hash, role, account_status)
        VALUES (?, ?, ?, ?, ?)
    """
    if DATABASE_URL:
        query += " RETURNING user_id"
    cursor = connection.execute(
        query,
        (clean_name, clean_email, password_hash, role, account_status),
    )
    connection.commit()
    user_id = cursor.fetchone()["user_id"] if DATABASE_URL else cursor.lastrowid
    connection.close()
    return user_id


def get_user_by_email(email):
    clean_email = normalize_email(email)
    if not clean_email:
        return None
    connection = get_db_connection()
    user = connection.execute(
        """
        SELECT user_id, name, email, password_hash, role, account_status, created_at
        FROM users
        WHERE email = ?
        """,
        (clean_email,),
    ).fetchone()
    connection.close()
    return user


def get_user_by_id(user_id):
    connection = get_db_connection()
    user = connection.execute(
        """
        SELECT user_id, name, email, password_hash, role, account_status, created_at
        FROM users
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()
    connection.close()
    return user


def authenticate_user(email, password):
    """Verify email/password and ensure account is active. Returns (user, error)."""
    user = get_user_by_email(email)
    if user is None or not password or not check_password_hash(user["password_hash"], password):
        return None, "Invalid email or password."
    if user["account_status"] != "active":
        return None, "Your account is disabled. Please contact faculty/admin."
    return user, None


def ensure_initial_admin(admin_email, admin_password, admin_name="Faculty Admin"):
    """Seed the initial admin account only if no admin exists yet."""
    clean_email = normalize_email(admin_email)
    if not clean_email or not admin_password:
        return False

    connection = get_db_connection()
    existing_admin = connection.execute(
        "SELECT user_id FROM users WHERE role = 'admin' LIMIT 1"
    ).fetchone()
    if existing_admin is not None:
        connection.close()
        return False

    existing_email = connection.execute(
        "SELECT user_id FROM users WHERE email = ?",
        (clean_email,),
    ).fetchone()
    if existing_email is not None:
        connection.close()
        return False

    connection.close()
    create_user(
        name=admin_name or "Faculty Admin",
        email=clean_email,
        password=admin_password,
        role="admin",
        account_status="active",
    )
    return True


def list_students():
    """Return all student accounts ordered by newest first (never expose password_hash)."""
    connection = get_db_connection()
    students = connection.execute(
        """
        SELECT user_id, name, email, role, account_status, created_at
        FROM users
        WHERE role = 'student'
        ORDER BY created_at DESC, user_id DESC
        """
    ).fetchall()
    connection.close()
    return students


def count_students():
    connection = get_db_connection()
    row = connection.execute(
        "SELECT COUNT(*) AS total FROM users WHERE role = 'student'"
    ).fetchone()
    connection.close()
    return row["total"]


def toggle_student_status(user_id):
    """Toggle a student account between active and disabled."""
    connection = get_db_connection()
    student = connection.execute(
        "SELECT user_id, account_status FROM users WHERE user_id = ? AND role = 'student'",
        (user_id,),
    ).fetchone()
    if student is None:
        connection.close()
        return None
    new_status = "disabled" if student["account_status"] == "active" else "active"
    connection.execute(
        "UPDATE users SET account_status = ? WHERE user_id = ? AND role = 'student'",
        (new_status, user_id),
    )
    connection.commit()
    connection.close()
    return new_status


def reset_student_password(user_id, new_password):
    """Set a new hashed password for a student account."""
    if not new_password:
        raise ValueError("New password cannot be empty.")
    password_hash = generate_password_hash(new_password)
    connection = get_db_connection()
    cursor = connection.execute(
        "UPDATE users SET password_hash = ? WHERE user_id = ? AND role = 'student'",
        (password_hash, user_id),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    connection.close()
    return updated


def add_subject(subject_name, subject_code, semester):
    connection = get_db_connection()

    connection.execute("""
        INSERT INTO subjects (subject_name, subject_code, semester)
        VALUES (?, ?, ?)
    """, (subject_name, subject_code, semester))

    connection.commit()
    connection.close()


def list_subjects_with_counts():
    connection = get_db_connection()
    subjects = connection.execute("""
        SELECT
            subjects.subject_id,
            subjects.subject_name,
            subjects.subject_code,
            subjects.semester,
            COUNT(DISTINCT exams.exam_id) AS exam_count,
            COUNT(DISTINCT documents.document_id) AS document_count
        FROM subjects
        LEFT JOIN exams ON exams.subject_id = subjects.subject_id
        LEFT JOIN documents ON documents.exam_id = exams.exam_id
        GROUP BY subjects.subject_id, subjects.subject_name, subjects.subject_code, subjects.semester
        ORDER BY subjects.semester, subjects.subject_name
    """).fetchall()
    connection.close()
    return subjects


def get_subject(subject_id):
    connection = get_db_connection()
    subject = connection.execute(
        "SELECT subject_id, subject_name, subject_code, semester FROM subjects WHERE subject_id = ?",
        (subject_id,),
    ).fetchone()
    connection.close()
    return subject


def subject_code_exists(subject_code, exclude_subject_id=None):
    connection = get_db_connection()
    if exclude_subject_id is not None:
        row = connection.execute(
            "SELECT subject_id FROM subjects WHERE LOWER(subject_code) = LOWER(?) AND subject_id != ?",
            (subject_code.strip(), exclude_subject_id),
        ).fetchone()
    else:
        row = connection.execute(
            "SELECT subject_id FROM subjects WHERE LOWER(subject_code) = LOWER(?)",
            (subject_code.strip(),),
        ).fetchone()
    connection.close()
    return row is not None


def update_subject(subject_id, subject_name, subject_code, semester):
    connection = get_db_connection()
    cursor = connection.execute(
        """
        UPDATE subjects
        SET subject_name = ?, subject_code = ?, semester = ?
        WHERE subject_id = ?
        """,
        (subject_name, subject_code, semester, subject_id),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    connection.close()
    return updated


def delete_subject_if_unused(subject_id):
    """Delete a subject only if it has no linked exams or official documents."""
    connection = get_db_connection()
    subject = connection.execute(
        "SELECT subject_id, subject_name FROM subjects WHERE subject_id = ?",
        (subject_id,),
    ).fetchone()
    if subject is None:
        connection.close()
        return False, "Subject not found."

    linked_exam = connection.execute(
        "SELECT exam_id FROM exams WHERE subject_id = ? LIMIT 1",
        (subject_id,),
    ).fetchone()
    if linked_exam is not None:
        connection.close()
        return False, "Cannot delete subject because it has linked exams or documents."

    connection.execute("DELETE FROM subjects WHERE subject_id = ?", (subject_id,))
    connection.commit()
    connection.close()
    return True, "Subject deleted."


def view_subjects():
    connection = get_db_connection()

    subjects = connection.execute(
        "SELECT * FROM subjects"
    ).fetchall()

    print("Subjects stored in QP Vault:")

    for subject in subjects:
        print(dict(subject))

    connection.close()


def add_exam(subject_id, exam_name, exam_date, set_name, academic_year):
    connection = get_db_connection()

    connection.execute("""
        INSERT INTO exams
        (subject_id, exam_name, exam_date, set_name, academic_year)
        VALUES (?, ?, ?, ?, ?)
    """, (subject_id, exam_name, exam_date, set_name, academic_year))

    connection.commit()
    connection.close()


def list_exams_with_counts():
    connection = get_db_connection()
    exams = connection.execute("""
        SELECT
            exams.exam_id,
            exams.subject_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code,
            subjects.semester,
            COUNT(documents.document_id) AS document_count
        FROM exams
        JOIN subjects ON exams.subject_id = subjects.subject_id
        LEFT JOIN documents ON documents.exam_id = exams.exam_id
        GROUP BY
            exams.exam_id,
            exams.subject_id,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code,
            subjects.semester
        ORDER BY exams.exam_date DESC, exams.exam_id DESC
    """).fetchall()
    connection.close()
    return exams


def get_exam(exam_id):
    connection = get_db_connection()
    exam = connection.execute(
        """
        SELECT exams.*, subjects.subject_name, subjects.subject_code
        FROM exams
        JOIN subjects ON exams.subject_id = subjects.subject_id
        WHERE exams.exam_id = ?
        """,
        (exam_id,),
    ).fetchone()
    connection.close()
    return exam


def update_exam(exam_id, subject_id, exam_name, exam_date, set_name, academic_year):
    connection = get_db_connection()
    cursor = connection.execute(
        """
        UPDATE exams
        SET subject_id = ?, exam_name = ?, exam_date = ?, set_name = ?, academic_year = ?
        WHERE exam_id = ?
        """,
        (subject_id, exam_name, exam_date, set_name, academic_year, exam_id),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    connection.close()
    return updated


def delete_exam_if_unused(exam_id):
    """Delete an exam only if it has no linked official documents."""
    connection = get_db_connection()
    exam = connection.execute(
        "SELECT exam_id FROM exams WHERE exam_id = ?",
        (exam_id,),
    ).fetchone()
    if exam is None:
        connection.close()
        return False, "Exam not found."

    linked_doc = connection.execute(
        "SELECT document_id FROM documents WHERE exam_id = ? LIMIT 1",
        (exam_id,),
    ).fetchone()
    if linked_doc is not None:
        connection.close()
        return False, "Cannot delete exam because it has linked official documents."

    connection.execute("DELETE FROM exams WHERE exam_id = ?", (exam_id,))
    connection.commit()
    connection.close()
    return True, "Exam deleted."


def view_exams():
    connection = get_db_connection()

    exams = connection.execute("""
        SELECT exams.*, subjects.subject_name
        FROM exams
        JOIN subjects
        ON exams.subject_id = subjects.subject_id
    """).fetchall()

    print("Exams stored in QP Vault:")

    for exam in exams:
        print(dict(exam))

    connection.close()


def add_document(exam_id, document_type, file_path):
    """Insert a new official document version without overwriting prior versions."""
    connection = get_db_connection()

    latest = connection.execute("""
        SELECT MAX(version) AS latest_version
        FROM documents
        WHERE exam_id = ? AND document_type = ?
    """, (exam_id, document_type)).fetchone()

    if latest["latest_version"] is None:
        new_version = 1
    else:
        new_version = latest["latest_version"] + 1

    connection.execute("""
        INSERT INTO documents
        (exam_id, document_type, file_path, version)
        VALUES (?, ?, ?, ?)
    """, (exam_id, document_type, file_path, new_version))

    connection.commit()
    connection.close()

    return new_version


def list_official_documents():
    """Return latest version of every official document along with its total version count."""
    connection = get_db_connection()
    docs = connection.execute("""
        SELECT
            documents.document_id,
            documents.exam_id,
            documents.document_type,
            documents.file_path,
            documents.version,
            documents.uploaded_at,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_name,
            subjects.subject_code,
            subjects.semester,
            (
                SELECT COUNT(*)
                FROM documents d3
                WHERE d3.exam_id = documents.exam_id
                AND d3.document_type = documents.document_type
            ) AS version_count
        FROM documents
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
        WHERE documents.version = (
            SELECT MAX(d2.version)
            FROM documents d2
            WHERE d2.exam_id = documents.exam_id
            AND d2.document_type = documents.document_type
        )
        ORDER BY subjects.subject_name, exams.exam_date DESC, documents.document_type
    """).fetchall()
    connection.close()
    return docs


def get_official_document(document_id):
    connection = get_db_connection()
    doc = connection.execute("""
        SELECT
            documents.document_id,
            documents.exam_id,
            documents.document_type,
            documents.file_path,
            documents.version,
            documents.uploaded_at,
            exams.exam_name,
            exams.exam_date,
            exams.set_name,
            exams.academic_year,
            subjects.subject_id,
            subjects.subject_name,
            subjects.subject_code
        FROM documents
        JOIN exams ON documents.exam_id = exams.exam_id
        JOIN subjects ON exams.subject_id = subjects.subject_id
        WHERE documents.document_id = ?
    """, (document_id,)).fetchone()
    connection.close()
    return doc


def update_official_document_metadata(document_id, new_exam_id, new_document_type):
    """Update exam/type metadata on an official document version safely."""
    if new_document_type not in ("QP", "ANSWER_KEY"):
        raise ValueError("Invalid document type.")

    connection = get_db_connection()
    current = connection.execute(
        "SELECT document_id, exam_id, document_type, version FROM documents WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    if current is None:
        connection.close()
        return False

    if current["exam_id"] == new_exam_id and current["document_type"] == new_document_type:
        connection.close()
        return True

    latest = connection.execute(
        """
        SELECT MAX(version) AS latest_version
        FROM documents
        WHERE exam_id = ? AND document_type = ?
        """,
        (new_exam_id, new_document_type),
    ).fetchone()
    target_version = 1 if latest["latest_version"] is None else latest["latest_version"] + 1

    connection.execute(
        """
        UPDATE documents
        SET exam_id = ?, document_type = ?, version = ?
        WHERE document_id = ?
        """,
        (new_exam_id, new_document_type, target_version, document_id),
    )
    connection.commit()
    connection.close()
    return True


def list_official_document_versions(exam_id, document_type):
    """Return all version rows (document_id, version, file_path) for an exam/type."""
    if document_type not in ("QP", "ANSWER_KEY"):
        return []
    connection = get_db_connection()
    rows = connection.execute(
        """
        SELECT document_id, version, file_path
        FROM documents
        WHERE exam_id = ? AND document_type = ?
        ORDER BY version DESC
        """,
        (exam_id, document_type),
    ).fetchall()
    connection.close()
    return rows


def delete_official_document_versions_by_ids(document_ids):
    """Delete only the specified document_id rows and return deleted count."""
    if not document_ids:
        return 0
    placeholders = ", ".join("?" for _ in document_ids)
    connection = get_db_connection()
    cursor = connection.execute(
        f"DELETE FROM documents WHERE document_id IN ({placeholders})",
        tuple(document_ids),
    )
    connection.commit()
    deleted_count = cursor.rowcount
    connection.close()
    return deleted_count


def delete_official_document_version(document_id):
    """Delete only one version row and return its file_path (or None if missing)."""
    connection = get_db_connection()
    doc = connection.execute(
        "SELECT document_id, file_path FROM documents WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    if doc is None:
        connection.close()
        return None
    connection.execute("DELETE FROM documents WHERE document_id = ?", (document_id,))
    connection.commit()
    connection.close()
    return doc["file_path"]


def delete_official_document_history(exam_id, document_type):
    """Delete all version rows for (exam_id, document_type) and return their file_paths."""
    if document_type not in ("QP", "ANSWER_KEY"):
        return []
    connection = get_db_connection()
    rows = connection.execute(
        "SELECT file_path FROM documents WHERE exam_id = ? AND document_type = ?",
        (exam_id, document_type),
    ).fetchall()
    if not rows:
        connection.close()
        return []
    connection.execute(
        "DELETE FROM documents WHERE exam_id = ? AND document_type = ?",
        (exam_id, document_type),
    )
    connection.commit()
    connection.close()
    return [row["file_path"] for row in rows]


def add_stored_file(original_filename, stored_filename, content_type, file_size):
    connection = get_db_connection()
    query = """
        INSERT INTO stored_files
            (original_filename, stored_filename, content_type, file_size)
        VALUES (?, ?, ?, ?)
    """
    if DATABASE_URL:
        query += " RETURNING file_id"
    cursor = connection.execute(
        query,
        (original_filename, stored_filename, content_type, file_size),
    )
    connection.commit()
    file_id = cursor.fetchone()["file_id"] if DATABASE_URL else cursor.lastrowid
    connection.close()
    return file_id


def list_stored_files(keyword=""):
    connection = get_db_connection()
    if keyword:
        search_value = f"%{keyword}%"
        files = connection.execute("""
            SELECT file_id, original_filename, content_type, file_size, uploaded_at
            FROM stored_files
            WHERE original_filename LIKE ?
            ORDER BY uploaded_at DESC, file_id DESC
        """, (search_value,)).fetchall()
    else:
        files = connection.execute("""
            SELECT file_id, original_filename, content_type, file_size, uploaded_at
            FROM stored_files
            ORDER BY uploaded_at DESC, file_id DESC
        """).fetchall()
    connection.close()
    return files


def get_stored_file(file_id):
    connection = get_db_connection()
    stored_file = connection.execute("""
        SELECT file_id, original_filename, stored_filename, content_type,
               file_size, uploaded_at
        FROM stored_files
        WHERE file_id = ?
    """, (file_id,)).fetchone()
    connection.close()
    return stored_file


def count_stored_files():
    connection = get_db_connection()
    count = connection.execute(
        "SELECT COUNT(*) AS file_count FROM stored_files"
    ).fetchone()["file_count"]
    connection.close()
    return count


def add_personal_document(
    user_id,
    title,
    subject,
    semester,
    category,
    description,
    original_filename,
    object_key,
    file_size,
    content_type="application/pdf",
):
    """Insert a private student personal PDF owned strictly by user_id."""
    if category not in PERSONAL_CATEGORIES:
        raise ValueError("Invalid personal document category.")

    connection = get_db_connection()
    query = """
        INSERT INTO personal_documents (
            user_id, title, subject, semester, category, description,
            original_filename, object_key, file_size, content_type
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    if DATABASE_URL:
        query += " RETURNING personal_document_id"
    cursor = connection.execute(
        query,
        (
            user_id,
            title,
            subject,
            semester,
            category,
            description,
            original_filename,
            object_key,
            file_size,
            content_type,
        ),
    )
    connection.commit()
    doc_id = cursor.fetchone()["personal_document_id"] if DATABASE_URL else cursor.lastrowid
    connection.close()
    return doc_id


def count_personal_documents(user_id):
    connection = get_db_connection()
    row = connection.execute(
        "SELECT COUNT(*) AS total FROM personal_documents WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    connection.close()
    return row["total"]


def get_personal_document_for_user(personal_document_id, user_id):
    """Fetch a personal document only when owned by user_id."""
    connection = get_db_connection()
    doc = connection.execute(
        """
        SELECT
            personal_document_id, user_id, title, subject, semester, category,
            description, original_filename, object_key, file_size, content_type, uploaded_at
        FROM personal_documents
        WHERE personal_document_id = ? AND user_id = ?
        """,
        (personal_document_id, user_id),
    ).fetchone()
    connection.close()
    return doc


def list_personal_documents_for_user(
    user_id,
    title="",
    subject="",
    semester="",
    category="",
    upload_date="",
    keyword="",
):
    """Search/filter personal PDFs strictly restricted to the owning user_id."""
    conditions = ["user_id = ?"]
    values = [user_id]

    if title:
        conditions.append("(LOWER(title) LIKE LOWER(?) OR LOWER(original_filename) LIKE LOWER(?))")
        pattern = f"%{title}%"
        values.extend([pattern, pattern])

    if subject:
        conditions.append("LOWER(subject) LIKE LOWER(?)")
        values.append(f"%{subject}%")

    if semester:
        try:
            sem_int = int(semester)
            conditions.append("semester = ?")
            values.append(sem_int)
        except ValueError:
            pass

    if category and category in PERSONAL_CATEGORIES:
        conditions.append("category = ?")
        values.append(category)

    if upload_date:
        conditions.append("uploaded_at LIKE ?")
        values.append(f"{upload_date}%")

    if keyword:
        conditions.append(
            """
            (
                LOWER(title) LIKE LOWER(?)
                OR LOWER(original_filename) LIKE LOWER(?)
                OR LOWER(subject) LIKE LOWER(?)
                OR LOWER(COALESCE(description, '')) LIKE LOWER(?)
            )
            """
        )
        kw = f"%{keyword}%"
        values.extend([kw, kw, kw, kw])

    sql = f"""
        SELECT
            personal_document_id, user_id, title, subject, semester, category,
            description, original_filename, object_key, file_size, content_type, uploaded_at
        FROM personal_documents
        WHERE {" AND ".join(conditions)}
        ORDER BY uploaded_at DESC, personal_document_id DESC
    """
    connection = get_db_connection()
    rows = connection.execute(sql, tuple(values)).fetchall()
    connection.close()
    return rows


def get_personal_filter_options(user_id):
    """Return distinct subjects and semesters belonging only to user_id."""
    connection = get_db_connection()
    subjects = connection.execute(
        """
        SELECT DISTINCT subject
        FROM personal_documents
        WHERE user_id = ?
        ORDER BY subject
        """,
        (user_id,),
    ).fetchall()
    semesters = connection.execute(
        """
        SELECT DISTINCT semester
        FROM personal_documents
        WHERE user_id = ? AND semester IS NOT NULL
        ORDER BY semester
        """,
        (user_id,),
    ).fetchall()
    connection.close()
    return subjects, semesters


def delete_personal_document_for_user(personal_document_id, user_id):
    """Delete a personal document row only when owned by user_id."""
    connection = get_db_connection()
    cursor = connection.execute(
        "DELETE FROM personal_documents WHERE personal_document_id = ? AND user_id = ?",
        (personal_document_id, user_id),
    )
    connection.commit()
    deleted = cursor.rowcount > 0
    connection.close()
    return deleted


def view_documents():
    connection = get_db_connection()

    documents = connection.execute("""
        SELECT * FROM documents
    """).fetchall()

    print("Documents stored in QP Vault:")

    for document in documents:
        print(dict(document))

    connection.close()


if __name__ == "__main__":
    init_db()

    connection = get_db_connection()

    # Find the temporary test subject
    subject = connection.execute(
        "SELECT subject_id FROM subjects WHERE subject_code = ?",
        ("TEST999",)
    ).fetchone()

    if subject:
        subject_id = subject["subject_id"]

        # Find temporary exams
        exams = connection.execute(
            "SELECT exam_id FROM exams WHERE subject_id = ?",
            (subject_id,)
        ).fetchall()

        for exam in exams:
            documents = connection.execute(
                "SELECT file_path FROM documents WHERE exam_id = ?",
                (exam["exam_id"],)
            ).fetchall()

            # Delete document records
            connection.execute(
                "DELETE FROM documents WHERE exam_id = ?",
                (exam["exam_id"],)
            )

            # Delete temporary exam
            connection.execute(
                "DELETE FROM exams WHERE exam_id = ?",
                (exam["exam_id"],)
            )

            # Delete uploaded PDF files
            for document in documents:
                filename = os.path.basename(
                    document["file_path"].replace("\\", "/")
                )

                file_path = os.path.join(
                    BASE_DIR,
                    "uploads",
                    filename
                )

                if os.path.isfile(file_path):
                    os.remove(file_path)

        # Delete temporary subject
        connection.execute(
            "DELETE FROM subjects WHERE subject_id = ?",
            (subject_id,)
        )

        connection.commit()
        print("Temporary test data cleaned successfully!")

    else:
        print("Temporary test subject not found.")

    connection.close()
