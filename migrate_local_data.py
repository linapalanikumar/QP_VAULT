"""Copy local QP Vault data and available files to configured Supabase cloud services."""

import os
import sqlite3

from dotenv import load_dotenv

load_dotenv()

from cloud_storage import CLOUD_STORAGE_ENABLED, save_object
from database import (
    BASE_DIR,
    DATABASE_URL,
    DB_PATH,
    get_db_connection,
    init_db,
)


def local_path_from_legacy(value):
    value = value.replace("\\", "/")

    if value.startswith("uploads/"):
        return os.path.join(BASE_DIR, *value.split("/"))

    return os.path.join(
        BASE_DIR,
        "uploads",
        *value.lstrip("/").split("/"),
    )


def upload_local_file(local_path, object_key, content_type):
    if not os.path.isfile(local_path):
        raise FileNotFoundError(
            f"Local file was not found: {local_path}"
        )

    with open(local_path, "rb") as file:
        save_object(
            object_key,
            file,
            content_type,
            upsert=True,
        )


def copy_rows(source, destination, table, sql, row_to_values):
    rows = source.execute(
        f"SELECT * FROM {table} ORDER BY 1"
    ).fetchall()

    for row in rows:
        destination.execute(sql, row_to_values(row))

    return len(rows)


def main():
    if not DATABASE_URL or not CLOUD_STORAGE_ENABLED:
        raise SystemExit(
            "Set DATABASE_URL, SUPABASE_URL, and "
            "SUPABASE_SERVICE_ROLE_KEY in .env first."
        )

    if not os.path.isfile(DB_PATH):
        raise SystemExit(
            f"Local database was not found: {DB_PATH}"
        )

    init_db()

    source = sqlite3.connect(DB_PATH)
    source.row_factory = sqlite3.Row

    destination = get_db_connection()

    missing_files = []
    migrated_document_count = 0
    drive_count = 0

    try:
        # Copy subjects
        subject_count = copy_rows(
            source,
            destination,
            "subjects",
            """
            INSERT INTO subjects
                (subject_id, subject_name, subject_code, semester)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (subject_id) DO NOTHING
            """,
            lambda row: (
                row["subject_id"],
                row["subject_name"],
                row["subject_code"],
                row["semester"],
            ),
        )

        # Copy exams
        exam_count = copy_rows(
            source,
            destination,
            "exams",
            """
            INSERT INTO exams
                (exam_id, subject_id, exam_name, exam_date,
                 set_name, academic_year)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (exam_id) DO NOTHING
            """,
            lambda row: (
                row["exam_id"],
                row["subject_id"],
                row["exam_name"],
                row["exam_date"],
                row["set_name"],
                row["academic_year"],
            ),
        )

        # Copy available question papers and answer keys
        document_rows = source.execute(
            "SELECT * FROM documents ORDER BY document_id"
        ).fetchall()

        for row in document_rows:
            local_file = local_path_from_legacy(row["file_path"])

            if not os.path.isfile(local_file):
                missing_files.append(row["file_path"])
                print(
                    f"SKIPPED missing PDF: {row['file_path']}"
                )
                continue

            object_key = (
                f"documents/{row['document_id']}/"
                f"{os.path.basename(row['file_path'])}"
            )

            current = destination.execute(
                "SELECT file_path FROM documents "
                "WHERE document_id = ?",
                (row["document_id"],),
            ).fetchone()

            if (
                current is None
                or not str(current["file_path"]).startswith("documents/")
            ):
                upload_local_file(
                    local_file,
                    object_key,
                    "application/pdf",
                )

            destination.execute(
                """
                INSERT INTO documents
                    (document_id, exam_id, document_type,
                     file_path, version, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (document_id) DO NOTHING
                """,
                (
                    row["document_id"],
                    row["exam_id"],
                    row["document_type"],
                    object_key,
                    row["version"],
                    row["uploaded_at"],
                ),
            )

            destination.execute(
                "UPDATE documents SET file_path = ? "
                "WHERE document_id = ?",
                (object_key, row["document_id"]),
            )

            migrated_document_count += 1

        # Copy My Drive files, if the local table exists
        has_stored_files = source.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'stored_files'
            """
        ).fetchone()

        if has_stored_files:
            drive_rows = source.execute(
                "SELECT * FROM stored_files ORDER BY file_id"
            ).fetchall()

            for row in drive_rows:
                base_name = os.path.basename(
                    row["stored_filename"].replace("\\", "/")
                )

                local_file = os.path.join(
                    BASE_DIR,
                    "uploads",
                    "drive",
                    base_name,
                )

                if not os.path.isfile(local_file):
                    print(
                        f"SKIPPED missing Drive file: {base_name}"
                    )
                    continue

                object_key = f"drive/{base_name}"

                existing = destination.execute(
                    "SELECT stored_filename FROM stored_files "
                    "WHERE file_id = ?",
                    (row["file_id"],),
                ).fetchone()

                if (
                    existing is None
                    or not str(existing["stored_filename"]).startswith("drive/")
                ):
                    upload_local_file(
                        local_file,
                        object_key,
                        row["content_type"]
                        or "application/octet-stream",
                    )

                destination.execute(
                    """
                    INSERT INTO stored_files
                        (file_id, original_filename, stored_filename,
                         content_type, file_size, uploaded_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (file_id) DO NOTHING
                    """,
                    (
                        row["file_id"],
                        row["original_filename"],
                        object_key,
                        row["content_type"],
                        row["file_size"],
                        row["uploaded_at"],
                    ),
                )

                destination.execute(
                    "UPDATE stored_files SET stored_filename = ? "
                    "WHERE file_id = ?",
                    (object_key, row["file_id"]),
                )

                drive_count += 1

        # Update PostgreSQL ID sequences
        for table, column in (
            ("subjects", "subject_id"),
            ("exams", "exam_id"),
            ("documents", "document_id"),
            ("stored_files", "file_id"),
        ):
            destination.execute(
                f"""
                SELECT setval(
                    pg_get_serial_sequence('{table}', '{column}'),
                    COALESCE(MAX({column}), 1),
                    COUNT(*) > 0
                )
                FROM {table}
                """
            )

        destination.commit()

        print("\n========== MIGRATION RESULT ==========")
        print(f"Subjects copied: {subject_count}")
        print(f"Exams copied: {exam_count}")
        print(f"Available PDFs copied: {migrated_document_count}")
        print(f"My Drive files copied: {drive_count}")
        print(f"Missing PDFs skipped: {len(missing_files)}")

        if missing_files:
            print("\nMissing PDF paths:")
            for path in missing_files:
                print(f"- {path}")

        print("\nMigration completed.")

    except Exception:
        if hasattr(destination, "rollback"):
            destination.rollback()
        elif hasattr(destination, "connection"):
            destination.connection.rollback()
        raise

    finally:
        source.close()
        destination.close()


if __name__ == "__main__":
    main()
