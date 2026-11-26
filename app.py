
import os
from flask import Flask, render_template, send_from_directory, abort, request, redirect, url_for, flash
from database import init_db, get_db_connection, add_document
from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge
from uuid import uuid4

app = Flask(__name__)
@app.errorhandler(RequestEntityTooLarge)
def handle_large_file(error):
    flash("File is too large! Maximum allowed size is 20 MB.")
    return redirect(url_for("upload"))
app.secret_key = "qp_vault_secret_key"

UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


@app.route("/")
def home():

    connection = get_db_connection()

    total_qp = connection.execute("""
        SELECT COUNT(*)
        FROM documents
        WHERE document_type = 'QP'
    """).fetchone()[0]

    total_answer_keys = connection.execute("""
        SELECT COUNT(*)
        FROM documents
        WHERE document_type = 'ANSWER_KEY'
    """).fetchone()[0]

    missing_qp = connection.execute("""
        SELECT COUNT(*)
        FROM exams
        WHERE exam_id NOT IN (
            SELECT exam_id
            FROM documents
            WHERE document_type = 'QP'
        )
    """).fetchone()[0]

    missing_answer_keys = connection.execute("""
        SELECT COUNT(*)
        FROM exams
        WHERE exam_id NOT IN (
            SELECT exam_id
            FROM documents
            WHERE document_type = 'ANSWER_KEY'
        )
    """).fetchone()[0]

    connection.close()

    return render_template(
        "home.html",
        total_qp=total_qp,
        total_answer_keys=total_answer_keys,
        missing_qp=missing_qp,
        missing_answer_keys=missing_answer_keys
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

        file_path = os.path.join(
            app.config["UPLOAD_FOLDER"],
            unique_filename
        )

        # Save PDF and database record
        try:
            file.save(file_path)

            add_document(
                int(exam_id),
                document_type,
                "uploads/" + unique_filename
            )

            flash("Document uploaded successfully!")

        except Exception as e:

            if os.path.exists(file_path):
                os.remove(file_path)

            print("Upload error:", e)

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

        GROUP BY exams.exam_id

        ORDER BY subjects.subject_name, exams.exam_date
    """).fetchall()

    connection.close()

    return render_template(
        "reports.html",
        reports=reports
    )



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
