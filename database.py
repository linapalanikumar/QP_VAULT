
import sqlite3
import os

from dotenv import load_dotenv

load_dotenv()

# Project folders
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_DIR = os.path.join(BASE_DIR, "database")
os.makedirs(DATABASE_DIR, exist_ok=True)

DB_PATH = os.path.join(DATABASE_DIR, "qp_vault.db")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()


# PostgreSQL connection wrapper
class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, parameters=()):
        return self.connection.execute(
            query.replace("?", "%s"),
            parameters
        )

    def commit(self):
        self.connection.commit()

    def close(self):
        self.connection.close()


def get_db_connection():
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row

        connection = psycopg.connect(
            DATABASE_URL,
            row_factory=dict_row
        )
        return PostgresConnection(connection)

    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    connection = get_db_connection()

    if DATABASE_URL:
        id_column = "SERIAL PRIMARY KEY"
    else:
        id_column = "INTEGER PRIMARY KEY AUTOINCREMENT"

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

    connection.commit()
    connection.close()


def add_subject(subject_name, subject_code, semester):
    connection = get_db_connection()

    connection.execute("""
        INSERT INTO subjects (subject_name, subject_code, semester)
        VALUES (?, ?, ?)
    """, (subject_name, subject_code, semester))

    connection.commit()
    connection.close()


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


# Preserve automatic document version numbering
def add_document(exam_id, document_type, file_path):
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


# My Drive functions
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
        (original_filename, stored_filename, content_type, file_size)
    )

    if DATABASE_URL:
        file_id = cursor.fetchone()["file_id"]
    else:
        file_id = cursor.lastrowid

    connection.commit()
    connection.close()

    return file_id


def list_stored_files(keyword=""):
    connection = get_db_connection()

    if keyword:
        search_value = f"%{keyword}%"

        files = connection.execute("""
            SELECT * FROM stored_files
            WHERE original_filename LIKE ?
            ORDER BY uploaded_at DESC, file_id DESC
        """, (search_value,)).fetchall()
    else:
        files = connection.execute("""
            SELECT * FROM stored_files
            ORDER BY uploaded_at DESC, file_id DESC
        """).fetchall()

    connection.close()
    return files


def get_stored_file(file_id):
    connection = get_db_connection()

    file = connection.execute("""
        SELECT * FROM stored_files
        WHERE file_id = ?
    """, (file_id,)).fetchone()

    connection.close()
    return file


def count_stored_files():
    connection = get_db_connection()

    result = connection.execute("""
        SELECT COUNT(*) AS total FROM stored_files
    """).fetchone()

    connection.close()
    return result["total"]


def view_documents():
    connection = get_db_connection()

    documents = connection.execute(
        "SELECT * FROM documents"
    ).fetchall()

    print("Documents stored in QP Vault:")

    for document in documents:
        print(dict(document))

    connection.close()


if __name__ == "__main__":
    init_db()
