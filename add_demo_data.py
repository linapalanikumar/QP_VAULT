from database import get_db_connection

connection = get_db_connection()

# Find Mathematics I
maths = connection.execute("""
    SELECT subject_id FROM subjects
    WHERE subject_code = 'MA101'
""").fetchone()

maths_id = maths["subject_id"]

# Add Mathematics CIA 2 if it doesn't exist
connection.execute("""
    INSERT INTO exams
    (subject_id, exam_name, exam_date, set_name, academic_year)
    SELECT ?, 'CIA 2', '2026-10-25', 'Set A', '2026-2027'
    WHERE NOT EXISTS (
        SELECT 1 FROM exams
        WHERE subject_id = ?
        AND exam_name = 'CIA 2'
        AND academic_year = '2026-2027'
    )
""", (maths_id, maths_id))

# Add Python Programming subject if it doesn't exist
connection.execute("""
    INSERT OR IGNORE INTO subjects
    (subject_name, subject_code, semester)
    VALUES ('Python Programming', 'PY101', 1)
""")

python_subject = connection.execute("""
    SELECT subject_id FROM subjects
    WHERE subject_code = 'PY101'
""").fetchone()

python_id = python_subject["subject_id"]

# Add Python CIA 1 if it doesn't exist
connection.execute("""
    INSERT INTO exams
    (subject_id, exam_name, exam_date, set_name, academic_year)
    SELECT ?, 'CIA 1', '2026-10-28', 'Set A', '2026-2027'
    WHERE NOT EXISTS (
        SELECT 1 FROM exams
        WHERE subject_id = ?
        AND exam_name = 'CIA 1'
        AND academic_year = '2026-2027'
    )
""", (python_id, python_id))

connection.commit()
connection.close()

print("Demo subjects and exams added successfully!")