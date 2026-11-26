
import os
from flask import Flask, render_template, send_from_directory, abort, request
from database import init_db, get_db_connection, add_document

app = Flask(__name__)


@app.route("/")
def home():
    return render_template("home.html")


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

    filename = document["file_path"].replace("\\", "/").split("/")[-1]

    upload_folder = os.path.join(app.root_path, "uploads")
    file_location = os.path.join(upload_folder, filename)

    if not os.path.isfile(file_location):
        abort(404)

    return send_from_directory(upload_folder, filename)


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
        values.append(subject)

    if semester:
        conditions.append("subjects.semester = ?")
        values.append(semester)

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






@app.route("/upload")
def upload():
    return render_template("upload.html")


@app.route("/reports")
def reports():
    return render_template("reports.html")


if __name__ == "__main__":
    init_db()

    connection = get_db_connection()

    existing = connection.execute("""
        SELECT document_id FROM documents
        WHERE exam_id = ? AND document_type = ?
    """, (1, "ANSWER_KEY")).fetchone()

    connection.close()

    if existing is None:
        add_document(
            1,
            "ANSWER_KEY",
            "uploads/MA101_CIA1_ANSWER_KEY.pdf"
        )
        print("Answer Key added successfully!")
    else:
        print("Answer Key already exists. No duplicate added.")

    app.run(debug=True)
