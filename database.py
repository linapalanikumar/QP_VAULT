
import sqlite3
import os

# Location of our database file
DB_PATH = os.path.join("database", "qp_vault.db")


def get_db_connection():
    connection = sqlite3.connect(DB_PATH)

    # Allows us to access columns using their names
    connection.row_factory = sqlite3.Row

    # Enables foreign key relationships
    connection.execute("PRAGMA foreign_keys = ON")

    return connection

def init_db():
    connection = get_db_connection()

    connection.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
            subject_id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_name TEXT NOT NULL,
            subject_code TEXT NOT NULL UNIQUE,
            semester INTEGER
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS exams (
            exam_id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id INTEGER NOT NULL,
            exam_name TEXT NOT NULL,
            exam_date TEXT,
            set_name TEXT,
            academic_year TEXT,
            FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            document_id INTEGER PRIMARY KEY AUTOINCREMENT,
            exam_id INTEGER NOT NULL,
            document_type TEXT NOT NULL
                CHECK (document_type IN ('QP', 'ANSWER_KEY')),
            file_path TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (exam_id) REFERENCES exams(exam_id)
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

def add_document(exam_id, document_type, file_path):

    connection = get_db_connection()

    # Find the latest version of this document
    latest = connection.execute("""
        SELECT MAX(version) AS latest_version
        FROM documents
        WHERE exam_id = ? AND document_type = ?
    """, (exam_id, document_type)).fetchone()

    # Calculate the next version
    if latest["latest_version"] is None:
        new_version = 1
    else:
        new_version = latest["latest_version"] + 1

    # Insert the new document
    connection.execute("""
        INSERT INTO documents
        (exam_id, document_type, file_path, version)
        VALUES (?, ?, ?, ?)
    """, (exam_id, document_type, file_path, new_version))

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


def add_document(exam_id, document_type, file_path):

    connection = get_db_connection()

    # Find the latest version
    latest = connection.execute("""
        SELECT MAX(version) AS latest_version
        FROM documents
        WHERE exam_id = ? AND document_type = ?
    """, (exam_id, document_type)).fetchone()

    # Calculate the next version
    if latest["latest_version"] is None:
        new_version = 1
    else:
        new_version = latest["latest_version"] + 1

    # Save the new document
    connection.execute("""
        INSERT INTO documents
        (exam_id, document_type, file_path, version)
        VALUES (?, ?, ?, ?)
    """, (exam_id, document_type, file_path, new_version))

    connection.commit()
    connection.close()

    return new_version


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

        # Find temporary exam and its uploaded documents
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
                    os.path.dirname(__file__),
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
