
from database import get_db_connection

connection = get_db_connection()

# Find every exam and document type
groups = connection.execute("""
    SELECT DISTINCT exam_id, document_type
    FROM documents
""").fetchall()

for group in groups:

    exam_id = group["exam_id"]
    document_type = group["document_type"]

    # Get uploads from oldest to newest
    documents = connection.execute("""
        SELECT document_id
        FROM documents
        WHERE exam_id = ? AND document_type = ?
        ORDER BY uploaded_at ASC, document_id ASC
    """, (exam_id, document_type)).fetchall()

    # Assign correct version numbers
    for version, document in enumerate(documents, start=1):

        connection.execute("""
            UPDATE documents
            SET version = ?
            WHERE document_id = ?
        """, (version, document["document_id"]))

connection.commit()
connection.close()

print("Version numbers corrected successfully!")

