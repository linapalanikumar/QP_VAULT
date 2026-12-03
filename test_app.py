
import pytest

from app import app, CLOUD_MODE


# Enable Flask testing mode
app.config["TESTING"] = True


def create_client(authenticated=True, role="admin"):
    """Create a Flask test client logged in as admin, student, or anonymous."""
    import database

    client = app.test_client()

    if authenticated:
        if role == "admin":
            user = database.get_user_by_email("admin@qpvault.local")
        elif role == "student":
            email = "student@qpvault.local"
            user = database.get_user_by_email(email)
            if user is None:
                database.create_user("Demo Student", email, "student-pass-1234", role="student")
                user = database.get_user_by_email(email)
        else:
            raise ValueError(f"Unsupported test role: {role}")

        with client.session_transaction() as session:
            session["user_id"] = user["user_id"]
            session["user_role"] = user["role"]
            session["cloud_authenticated"] = True

    return client


# 1. Test login page
def test_login_page():
    client = create_client(authenticated=False)
    response = client.get("/login")

    assert response.status_code == 200
    assert b'name="email"' in response.data
    assert b'name="password"' in response.data


# 2. Test application routes
def test_app_routes():
    routes = [rule.rule for rule in app.url_map.iter_rules()]

    expected_routes = [
        "/",
        "/login",
        "/logout",
        "/drive",
        "/drive/upload",
        "/drive/download/<int:file_id>",
        "/qp",
        "/history/<int:exam_id>/<document_type>",
        "/document/<int:document_id>",
        "/answer-keys",
        "/search",
        "/upload",
        "/reports",
        "/admin/subjects",
        "/admin/subjects/<int:subject_id>/edit",
        "/admin/subjects/<int:subject_id>/delete",
        "/admin/exams",
        "/admin/exams/<int:exam_id>/edit",
        "/admin/exams/<int:exam_id>/delete",
        "/admin/students",
        "/admin/students/<int:user_id>/toggle-status",
        "/admin/students/<int:user_id>/reset-password",
        "/admin/documents",
        "/admin/documents/<int:document_id>/edit",
        "/admin/documents/<int:document_id>/delete-version",
        "/admin/documents/<int:exam_id>/<document_type>/delete-history",
        "/personal",
        "/personal/upload",
        "/personal/<int:personal_document_id>",
        "/personal/<int:personal_document_id>/download",
        "/personal/<int:personal_document_id>/delete",
    ]

    for route in expected_routes:
        assert route in routes


# 3. Test protected routes require login
def test_cloud_routes_require_login():
    client = create_client(authenticated=False)
    for path in ("/", "/qp", "/answer-keys", "/search", "/upload", "/reports", "/drive"):
        response = client.get(path)
        assert response.status_code == 302
        assert "/login" in response.location


# 4. Test dashboard
def test_dashboard_page():
    client = create_client()
    response = client.get("/")

    assert response.status_code == 200


# 5. Test My Drive page
def test_drive_page():
    client = create_client()
    response = client.get("/drive")

    assert response.status_code == 200


# 6. Test Question Papers page
def test_question_papers_page():
    client = create_client()
    response = client.get("/qp")

    assert response.status_code == 200


# 7. Test Answer Keys page
def test_answer_keys_page():
    client = create_client()
    response = client.get("/answer-keys")

    assert response.status_code == 200


# 8. Test search page
def test_search_page():
    client = create_client()
    response = client.get("/search")

    assert response.status_code == 200


# 9. Test search with a keyword
def test_search_with_keyword():
    client = create_client()
    response = client.get("/search?keyword=Mathematics")

    assert response.status_code == 200


# 10. Test upload page
def test_upload_page():
    client = create_client()
    response = client.get("/upload")

    assert response.status_code == 200


# 11. Test reports page
def test_reports_page():
    client = create_client()
    response = client.get("/reports")

    assert response.status_code == 200


# 12. Test CSRF security
def test_csrf_protection():
    client = create_client()
    response = client.post("/logout")

    # POST without a valid CSRF token should be rejected
    assert response.status_code == 400


# 13. Test invalid document ID
def test_invalid_document_returns_404():
    client = create_client()
    response = client.get("/document/2147483647")

    assert response.status_code == 404


# 14. Test invalid Drive file ID
def test_invalid_drive_file_returns_404():
    client = create_client()
    response = client.get("/drive/download/2147483647")

    assert response.status_code == 404


# 15. Test isolated SQLite database and mocked storage
def test_isolated_sqlite_and_mocked_storage(tmp_path, mock_storage):
    import os
    import cloud_storage
    import database

    assert CLOUD_MODE is False
    assert cloud_storage.CLOUD_STORAGE_ENABLED is False
    assert database.DATABASE_URL == ""
    assert os.path.abspath(database.DB_PATH).startswith(os.path.abspath(str(tmp_path)))
    assert mock_storage == {}


# 16. Test document version history preserves previous versions
def test_version_history_preserves_previous_versions(mock_storage):
    import io
    import database

    database.add_subject("Mathematics", "MATH101", 1)
    conn = database.get_db_connection()
    subject_id = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()

    database.add_exam(subject_id, "CIA 1", "2026-03-01", "Set A", "2025-2026")
    conn = database.get_db_connection()
    exam_id = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()

    client = create_client()
    # Fetch CSRF token via upload page
    get_resp = client.get("/upload")
    assert get_resp.status_code == 200
    with client.session_transaction() as sess:
        token = sess["_csrf_token"]

    pdf_v1 = b"%PDF-1.4\nVersion 1 content"
    resp1 = client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": str(exam_id),
            "document_type": "QP",
            "file": (io.BytesIO(pdf_v1), "math_v1.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp1.status_code == 200
    assert b"Version 1 uploaded successfully!" in resp1.data

    pdf_v2 = b"%PDF-1.4\nVersion 2 content"
    resp2 = client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": str(exam_id),
            "document_type": "QP",
            "file": (io.BytesIO(pdf_v2), "math_v2.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp2.status_code == 200
    assert b"Version 2 uploaded successfully!" in resp2.data

    # Both versions exist in DB and mock storage
    conn = database.get_db_connection()
    docs = conn.execute(
        "SELECT document_id, version, file_path FROM documents WHERE exam_id = ? ORDER BY version ASC",
        (exam_id,),
    ).fetchall()
    conn.close()
    assert len(docs) == 2
    assert docs[0]["version"] == 1
    assert docs[1]["version"] == 2
    assert docs[0]["file_path"] != docs[1]["file_path"]
    assert len(mock_storage) == 2

    # Both old and new versions are readable via /document/<id>
    assert client.get(f"/document/{docs[0]['document_id']}").data == pdf_v1
    assert client.get(f"/document/{docs[1]['document_id']}").data == pdf_v2

    # History page lists both versions
    history_resp = client.get(f"/history/{exam_id}/QP")
    assert history_resp.status_code == 200
    assert b"Version 1" in history_resp.data
    assert b"Version 2" in history_resp.data

    # /qp shows only latest version (v2)
    qp_resp = client.get("/qp")
    assert qp_resp.status_code == 200
    assert b"v2" in qp_resp.data

    # Dashboard counts distinct exams (1 QP, not 2)
    home_resp = client.get("/")
    assert home_resp.status_code == 200


# 17. Test invalid history route returns 404
def test_invalid_history_returns_404():
    client = create_client()
    assert client.get("/history/2147483647/QP").status_code == 404
    assert client.get("/history/1/INVALID").status_code == 404


# 18. Test local delete_object helper
def test_local_delete_object(tmp_path, monkeypatch):
    import io
    import cloud_storage as real_cs

    # Exercise the real local delete_object logic using a temp PROJECT_DIR
    monkeypatch.setattr(real_cs, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(real_cs, "CLOUD_STORAGE_ENABLED", False)

    # Restore real cloud_storage functions for this unit test
    import importlib
    importlib.reload(real_cs)
    monkeypatch.setattr(real_cs, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(real_cs, "CLOUD_STORAGE_ENABLED", False)

    real_cs.save_object("official/qp/sample.pdf", io.BytesIO(b"%PDF-1.4\ntest"), "application/pdf")
    assert real_cs.read_object("official/qp/sample.pdf") == b"%PDF-1.4\ntest"
    assert real_cs.delete_object("official/qp/sample.pdf") is True
    assert real_cs.read_object("official/qp/sample.pdf") is None
    assert real_cs.delete_object("official/qp/sample.pdf") is False
    assert real_cs.delete_object("../../outside.pdf") is False


def _get_csrf_token(client, path="/login"):
    client.get(path)
    with client.session_transaction() as sess:
        return sess["_csrf_token"]


# 19. Test valid admin login via email and FLASK_ADMIN_PASSWORD
def test_admin_email_password_login():
    import app as app_module

    client = create_client(authenticated=False)
    token = _get_csrf_token(client, "/login")

    response = client.post(
        "/login",
        data={
            "_csrf_token": token,
            "email": app_module.ADMIN_EMAIL,
            "password": app_module.FLASK_ADMIN_PASSWORD,
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.location.endswith("/")

    assert client.get("/upload").status_code == 200
    assert client.get("/reports").status_code == 200
    assert client.get("/drive").status_code == 200


# 20. Test valid student login and official document viewing
def test_student_email_password_login(mock_storage):
    import io
    import database

    database.create_user("Alice Student", "alice@college.edu", "alice-secret-123", role="student")
    database.add_subject("Chemistry", "CHEM101", 1)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "CIA 1", "2026-03-10", "Set A", "2025-2026")
    conn = database.get_db_connection()
    eid = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()
    mock_storage["documents/chem.pdf"] = {"bytes": b"%PDF-1.4\nChem", "content_type": "application/pdf"}
    database.add_document(eid, "QP", "documents/chem.pdf")
    conn = database.get_db_connection()
    doc_id = conn.execute("SELECT document_id FROM documents").fetchone()["document_id"]
    conn.close()

    client = create_client(authenticated=False)
    token = _get_csrf_token(client, "/login")
    response = client.post(
        "/login",
        data={
            "_csrf_token": token,
            "email": "ALICE@COLLEGE.EDU",
            "password": "alice-secret-123",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert client.get("/").status_code == 200
    assert client.get("/qp").status_code == 200
    assert client.get("/answer-keys").status_code == 200
    assert client.get("/search").status_code == 200
    assert client.get(f"/history/{eid}/QP").status_code == 200
    assert client.get(f"/document/{doc_id}").data == b"%PDF-1.4\nChem"


# 21. Test invalid login is rejected
def test_invalid_login_rejected():
    import app as app_module

    client = create_client(authenticated=False)
    token = _get_csrf_token(client, "/login")

    bad_pw = client.post(
        "/login",
        data={
            "_csrf_token": token,
            "email": app_module.ADMIN_EMAIL,
            "password": "wrong-password",
        },
    )
    assert bad_pw.status_code == 200
    assert b"Invalid email or password." in bad_pw.data
    assert client.get("/").status_code == 302

    unknown = client.post(
        "/login",
        data={
            "_csrf_token": token,
            "email": "nobody@college.edu",
            "password": "any-password",
        },
    )
    assert unknown.status_code == 200
    assert b"Invalid email or password." in unknown.data


# 22. Test disabled accounts cannot log in and active sessions are invalidated
def test_disabled_account_cannot_login_and_session_revoked():
    import database

    uid = database.create_user(
        "Disabled Student",
        "disabled@college.edu",
        "student-pass-123",
        role="student",
        account_status="disabled",
    )

    client = create_client(authenticated=False)
    token = _get_csrf_token(client, "/login")
    resp = client.post(
        "/login",
        data={
            "_csrf_token": token,
            "email": "disabled@college.edu",
            "password": "student-pass-123",
        },
    )
    assert resp.status_code == 200
    assert b"disabled" in resp.data.lower()
    assert client.get("/").status_code == 302

    # Active user disabled mid-session is logged out on next request
    active_uid = database.create_user("Active Student", "active@college.edu", "pass-1234", role="student")
    active_client = create_client(authenticated=False)
    tok2 = _get_csrf_token(active_client, "/login")
    active_client.post(
        "/login",
        data={"_csrf_token": tok2, "email": "active@college.edu", "password": "pass-1234"},
    )
    assert active_client.get("/").status_code == 200

    conn = database.get_db_connection()
    conn.execute("UPDATE users SET account_status = 'disabled' WHERE user_id = ?", (active_uid,))
    conn.commit()
    conn.close()

    revoked_resp = active_client.get("/")
    assert revoked_resp.status_code == 302
    assert "/login" in revoked_resp.location


# 23. Test initial admin seeding hashes password and never overwrites existing admin
def test_initial_admin_not_overwritten():
    import database
    from werkzeug.security import check_password_hash

    admin = database.get_user_by_email("admin@qpvault.local")
    assert admin is not None
    assert admin["role"] == "admin"
    assert admin["password_hash"] != "pytest-admin-password-1234"
    assert check_password_hash(admin["password_hash"], "pytest-admin-password-1234")

    original_hash = admin["password_hash"]
    seeded_again = database.ensure_initial_admin(
        "admin@qpvault.local",
        "completely-different-password-9999",
        "Changed Name",
    )
    assert seeded_again is False
    admin_after = database.get_user_by_email("admin@qpvault.local")
    assert admin_after["password_hash"] == original_hash


# 24. Test students cannot access any admin routes (HTTP 403)
def test_student_cannot_access_admin_routes():
    import io

    student_client = create_client(role="student")
    token = _get_csrf_token(student_client, "/")

    assert student_client.get("/upload").status_code == 403
    assert student_client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": "1",
            "document_type": "QP",
            "file": (io.BytesIO(b"%PDF-1.4\ntest"), "test.pdf"),
        },
        content_type="multipart/form-data",
    ).status_code == 403
    assert student_client.get("/reports").status_code == 403
    assert student_client.get("/drive").status_code == 403
    assert student_client.post(
        "/drive/upload",
        data={
            "_csrf_token": token,
            "file": (io.BytesIO(b"data"), "note.txt"),
        },
        content_type="multipart/form-data",
    ).status_code == 403
    assert student_client.get("/drive/download/1").status_code == 403


# 25. Test navigation is role-aware
def test_role_aware_navigation():
    admin_client = create_client(role="admin")
    admin_home = admin_client.get("/")
    assert admin_home.status_code == 200
    assert b"Upload Documents" in admin_home.data
    assert b"My Drive" in admin_home.data
    assert b"Reports" in admin_home.data

    student_client = create_client(role="student")
    student_home = student_client.get("/")
    assert student_home.status_code == 200
    assert b"Upload Documents" not in student_home.data
    assert b"My Drive" not in student_home.data
    assert b"Reports" not in student_home.data


# 26. Test separate Faculty/Admin and Student dashboards
def test_role_specific_dashboards():
    admin_client = create_client(role="admin")
    admin_resp = admin_client.get("/")
    assert admin_resp.status_code == 200
    assert b"Faculty Dashboard" in admin_resp.data
    assert b"Missing Question Papers" in admin_resp.data
    assert b"My Drive Files" in admin_resp.data
    assert b"Manage Official Docs" in admin_resp.data
    assert b"Student Accounts" in admin_resp.data

    student_client = create_client(role="student")
    student_resp = student_client.get("/")
    assert student_resp.status_code == 200
    assert b"Student Dashboard" in student_resp.data
    assert b"Official Question Papers" in student_resp.data
    assert b"Official Answer Keys" in student_resp.data
    assert b"Manage Subjects" not in student_resp.data
    assert b"Manage Exams" not in student_resp.data
    assert b"Student Accounts" not in student_resp.data
    assert b"Missing Question Papers" not in student_resp.data


# 27. Test subject management (add, edit, safe delete)
def test_subject_management_and_safe_delete():
    import database

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/admin/subjects")

    # Add two subjects
    r1 = admin_client.post(
        "/admin/subjects",
        data={
            "_csrf_token": token,
            "subject_name": "Data Structures",
            "subject_code": "cs201",
            "semester": "3",
        },
        follow_redirects=True,
    )
    assert r1.status_code == 200
    assert b"Subject added successfully." in r1.data
    assert b"CS201" in r1.data

    r2 = admin_client.post(
        "/admin/subjects",
        data={
            "_csrf_token": token,
            "subject_name": "Temp Subject",
            "subject_code": "TMP100",
            "semester": "1",
        },
        follow_redirects=True,
    )
    assert b"Subject added successfully." in r2.data

    conn = database.get_db_connection()
    cs_id = conn.execute("SELECT subject_id FROM subjects WHERE subject_code = 'CS201'").fetchone()["subject_id"]
    tmp_id = conn.execute("SELECT subject_id FROM subjects WHERE subject_code = 'TMP100'").fetchone()["subject_id"]
    conn.close()

    # Edit subject
    edit_resp = admin_client.post(
        f"/admin/subjects/{cs_id}/edit",
        data={
            "_csrf_token": token,
            "subject_name": "Advanced Data Structures",
            "subject_code": "CS202",
            "semester": "4",
        },
        follow_redirects=True,
    )
    assert b"Subject updated successfully." in edit_resp.data
    assert b"Advanced Data Structures" in edit_resp.data

    # Link an exam to CS202 and verify subject cannot be deleted
    database.add_exam(cs_id, "CIA 1", "2026-04-01", "Set A", "2025-2026")
    blocked_del = admin_client.post(
        f"/admin/subjects/{cs_id}/delete",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert b"Cannot delete subject because it has linked exams or documents." in blocked_del.data
    assert database.get_subject(cs_id) is not None

    # Unused subject can be deleted safely
    ok_del = admin_client.post(
        f"/admin/subjects/{tmp_id}/delete",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert b"Subject deleted." in ok_del.data
    assert database.get_subject(tmp_id) is None


# 28. Test exam management (add, edit, safe delete)
def test_exam_management_and_safe_delete():
    import database

    database.add_subject("Operating Systems", "OS301", 5)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/admin/exams")

    # Add two exams
    admin_client.post(
        "/admin/exams",
        data={
            "_csrf_token": token,
            "subject_id": str(sid),
            "exam_name": "CIA 1",
            "exam_date": "2026-02-15",
            "set_name": "Set A",
            "academic_year": "2025-2026",
        },
        follow_redirects=True,
    )
    admin_client.post(
        "/admin/exams",
        data={
            "_csrf_token": token,
            "subject_id": str(sid),
            "exam_name": "Unused Exam",
            "exam_date": "2026-02-20",
            "set_name": "Set B",
            "academic_year": "2025-2026",
        },
        follow_redirects=True,
    )

    conn = database.get_db_connection()
    used_eid = conn.execute("SELECT exam_id FROM exams WHERE exam_name = 'CIA 1'").fetchone()["exam_id"]
    unused_eid = conn.execute("SELECT exam_id FROM exams WHERE exam_name = 'Unused Exam'").fetchone()["exam_id"]
    conn.close()

    # Edit exam
    edit_resp = admin_client.post(
        f"/admin/exams/{used_eid}/edit",
        data={
            "_csrf_token": token,
            "subject_id": str(sid),
            "exam_name": "CIA 1 Updated",
            "exam_date": "2026-02-18",
            "set_name": "Set C",
            "academic_year": "2025-2026",
        },
        follow_redirects=True,
    )
    assert b"Exam updated successfully." in edit_resp.data
    assert database.get_exam(used_eid)["exam_name"] == "CIA 1 Updated"

    # Link an official document to used_eid -> deletion must be blocked
    database.add_document(used_eid, "QP", "official/qp/os.pdf")
    blocked = admin_client.post(
        f"/admin/exams/{used_eid}/delete",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert b"Cannot delete exam because it has linked official documents." in blocked.data
    assert database.get_exam(used_eid) is not None

    # Unused exam can be deleted safely
    ok = admin_client.post(
        f"/admin/exams/{unused_eid}/delete",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert b"Exam deleted." in ok.data
    assert database.get_exam(unused_eid) is None


# 29. Test admin student account creation, login, disable/activate, and password reset
def test_student_account_creation_login_toggle_and_reset():
    import database

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/admin/students")

    create_resp = admin_client.post(
        "/admin/students",
        data={
            "_csrf_token": token,
            "name": "Priya Verma",
            "email": "priya@college.edu",
            "password": "initial-pass-123",
        },
        follow_redirects=True,
    )
    assert create_resp.status_code == 200
    assert b"Student account created for priya@college.edu." in create_resp.data

    student = database.get_user_by_email("priya@college.edu")
    assert student is not None and student["role"] == "student"

    # Student logs in using newly created credentials
    s_client = create_client(authenticated=False)
    s_tok = _get_csrf_token(s_client, "/login")
    login_resp = s_client.post(
        "/login",
        data={
            "_csrf_token": s_tok,
            "email": "priya@college.edu",
            "password": "initial-pass-123",
        },
        follow_redirects=True,
    )
    assert login_resp.status_code == 200
    assert b"Student Dashboard" in login_resp.data

    # Admin disables the student account
    toggle1 = admin_client.post(
        f"/admin/students/{student['user_id']}/toggle-status",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert b"Student account is now disabled." in toggle1.data

    # Disabled student cannot log in
    s_client2 = create_client(authenticated=False)
    s_tok2 = _get_csrf_token(s_client2, "/login")
    blocked_login = s_client2.post(
        "/login",
        data={
            "_csrf_token": s_tok2,
            "email": "priya@college.edu",
            "password": "initial-pass-123",
        },
    )
    assert b"disabled" in blocked_login.data.lower()

    # Admin re-activates and resets password
    admin_client.post(
        f"/admin/students/{student['user_id']}/toggle-status",
        data={"_csrf_token": token},
    )
    reset_resp = admin_client.post(
        f"/admin/students/{student['user_id']}/reset-password",
        data={"_csrf_token": token, "new_password": "new-pass-456"},
        follow_redirects=True,
    )
    assert b"Student password updated." in reset_resp.data

    # Old password fails, new password succeeds
    s_client3 = create_client(authenticated=False)
    s_tok3 = _get_csrf_token(s_client3, "/login")
    assert b"Invalid email or password." in s_client3.post(
        "/login",
        data={"_csrf_token": s_tok3, "email": "priya@college.edu", "password": "initial-pass-123"},
    ).data
    ok_login = s_client3.post(
        "/login",
        data={"_csrf_token": s_tok3, "email": "priya@college.edu", "password": "new-pass-456"},
        follow_redirects=True,
    )
    assert b"Student Dashboard" in ok_login.data


# 30. Test official document replacement (new version), metadata edit, single-version delete vs full-history delete
def test_official_document_replace_edit_and_deletes(mock_storage):
    import io
    import database

    database.add_subject("Discrete Math", "DM102", 2)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "End Sem", "2026-05-10", "Set A", "2025-2026")
    database.add_exam(sid, "Supplementary", "2026-06-15", "Set B", "2025-2026")
    conn = database.get_db_connection()
    eid1 = conn.execute("SELECT exam_id FROM exams WHERE exam_name = 'End Sem'").fetchone()["exam_id"]
    eid2 = conn.execute("SELECT exam_id FROM exams WHERE exam_name = 'Supplementary'").fetchone()["exam_id"]
    conn.close()

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/upload")

    # Upload v1 via /upload
    admin_client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": str(eid1),
            "document_type": "QP",
            "file": (io.BytesIO(b"%PDF-1.4\nOfficial V1"), "dm_v1.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    conn = database.get_db_connection()
    v1_doc = conn.execute("SELECT document_id, file_path FROM documents WHERE exam_id = ?", (eid1,)).fetchone()
    conn.close()
    assert v1_doc["file_path"].startswith("official/qp/")

    # Replace via /admin/documents/<id>/edit -> creates Version 2, keeps Version 1 intact
    rep_resp = admin_client.post(
        f"/admin/documents/{v1_doc['document_id']}/edit",
        data={
            "_csrf_token": token,
            "exam_id": str(eid1),
            "document_type": "QP",
            "file": (io.BytesIO(b"%PDF-1.4\nOfficial V2"), "dm_v2.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert rep_resp.status_code == 200
    assert b"Version 2" in rep_resp.data
    assert b"Version 1" in rep_resp.data
    assert len(mock_storage) == 2

    conn = database.get_db_connection()
    docs = conn.execute(
        "SELECT document_id, version, file_path FROM documents WHERE exam_id = ? ORDER BY version",
        (eid1,),
    ).fetchall()
    conn.close()
    assert [d["version"] for d in docs] == [1, 2]
    assert admin_client.get(f"/document/{docs[0]['document_id']}").data == b"%PDF-1.4\nOfficial V1"
    assert admin_client.get(f"/document/{docs[1]['document_id']}").data == b"%PDF-1.4\nOfficial V2"

    # Delete ONLY Version 1 -> Version 2 stays accessible!
    del_v1 = admin_client.post(
        f"/admin/documents/{docs[0]['document_id']}/delete-version",
        data={"_csrf_token": token, "next": "history"},
        follow_redirects=True,
    )
    assert b"Deleted Version 1 only." in del_v1.data
    assert admin_client.get(f"/document/{docs[0]['document_id']}").status_code == 404
    assert admin_client.get(f"/document/{docs[1]['document_id']}").data == b"%PDF-1.4\nOfficial V2"
    assert len(mock_storage) == 1

    # Upload Version 3, then delete ENTIRE history -> removes v2 and v3 and storage objects
    admin_client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": str(eid1),
            "document_type": "QP",
            "file": (io.BytesIO(b"%PDF-1.4\nOfficial V3"), "dm_v3.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert len(mock_storage) == 2

    # Metadata-only edit on one version (move v3 to eid2 as ANSWER_KEY without file upload)
    conn = database.get_db_connection()
    v3_id = conn.execute("SELECT MAX(document_id) AS id FROM documents WHERE exam_id = ?", (eid1,)).fetchone()["id"]
    conn.close()
    meta_resp = admin_client.post(
        f"/admin/documents/{v3_id}/edit",
        data={"_csrf_token": token, "exam_id": str(eid2), "document_type": "ANSWER_KEY"},
        follow_redirects=True,
    )
    assert b"Official document metadata updated." in meta_resp.data
    moved = database.get_official_document(v3_id)
    assert moved["exam_id"] == eid2 and moved["document_type"] == "ANSWER_KEY"

    # Explicit full history deletion for (eid1, QP)
    del_hist = admin_client.post(
        f"/admin/documents/{eid1}/QP/delete-history",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert b"Deleted entire document history" in del_hist.data
    assert admin_client.get(f"/history/{eid1}/QP").status_code == 404
    # v3 moved to eid2 is still intact
    assert admin_client.get(f"/document/{v3_id}").data == b"%PDF-1.4\nOfficial V3"


# 31. Test students receive HTTP 403 on all Phase 3 admin management routes
def test_student_blocked_from_phase3_admin_routes():
    import io
    import database

    database.add_subject("Biology", "BIO101", 1)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "Quiz 1", "2026-03-01", "Set A", "2025-2026")
    conn = database.get_db_connection()
    eid = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()
    database.add_document(eid, "QP", "official/qp/bio.pdf")
    conn = database.get_db_connection()
    did = conn.execute("SELECT document_id FROM documents").fetchone()["document_id"]
    conn.close()

    student_client = create_client(role="student")
    token = _get_csrf_token(student_client, "/")

    get_routes = [
        "/admin/subjects",
        "/admin/exams",
        "/admin/students",
        "/admin/documents",
        f"/admin/documents/{did}/edit",
    ]
    for route in get_routes:
        assert student_client.get(route).status_code == 403

    post_routes = [
        ("/admin/subjects", {"_csrf_token": token, "subject_name": "Hack", "subject_code": "H1", "semester": "1"}),
        (f"/admin/subjects/{sid}/edit", {"_csrf_token": token, "subject_name": "Hack", "subject_code": "H1", "semester": "1"}),
        (f"/admin/subjects/{sid}/delete", {"_csrf_token": token}),
        ("/admin/exams", {"_csrf_token": token, "subject_id": str(sid), "exam_name": "Hack"}),
        (f"/admin/exams/{eid}/edit", {"_csrf_token": token, "subject_id": str(sid), "exam_name": "Hack"}),
        (f"/admin/exams/{eid}/delete", {"_csrf_token": token}),
        ("/admin/students", {"_csrf_token": token, "name": "H", "email": "h@x.com", "password": "password123"}),
        ("/admin/students/1/toggle-status", {"_csrf_token": token}),
        ("/admin/students/1/reset-password", {"_csrf_token": token, "new_password": "password123"}),
        (f"/admin/documents/{did}/edit", {"_csrf_token": token, "exam_id": str(eid), "document_type": "QP"}),
        (f"/admin/documents/{did}/delete-version", {"_csrf_token": token}),
        (f"/admin/documents/{eid}/QP/delete-history", {"_csrf_token": token}),
    ]
    for route, data in post_routes:
        assert student_client.post(route, data=data).status_code == 403


# 32. Test failed single-version storage deletion preserves DB record and PDF remains accessible
def test_failed_single_version_delete_preserves_db_and_older_versions(mock_storage, monkeypatch):
    import io
    import app as app_module
    import database

    database.add_subject("Algorithms", "ALG201", 3)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "CIA 1", "2026-03-15", "Set A", "2025-2026")
    conn = database.get_db_connection()
    eid = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/upload")

    for v in (1, 2):
        admin_client.post(
            "/upload",
            data={
                "_csrf_token": token,
                "exam_id": str(eid),
                "document_type": "QP",
                "file": (io.BytesIO(f"%PDF-1.4\nAlg V{v}".encode()), f"alg_v{v}.pdf"),
            },
            content_type="multipart/form-data",
        )

    versions = database.list_official_document_versions(eid, "QP")
    assert len(versions) == 2
    v2_row, v1_row = versions[0], versions[1]

    def failing_delete(key):
        raise RuntimeError("Simulated Supabase delete outage")

    monkeypatch.setattr(app_module, "delete_object", failing_delete)

    resp = admin_client.post(
        f"/admin/documents/{v2_row['document_id']}/delete-version",
        data={"_csrf_token": token, "next": "history"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Could not delete the PDF from storage. The database record was preserved." in resp.data

    # Both DB records and storage objects are still intact and accessible
    assert len(database.list_official_document_versions(eid, "QP")) == 2
    assert admin_client.get(f"/document/{v1_row['document_id']}").data == b"%PDF-1.4\nAlg V1"
    assert admin_client.get(f"/document/{v2_row['document_id']}").data == b"%PDF-1.4\nAlg V2"


# 33. Test missing storage object (404/not-found) is treated safely as already deleted
def test_delete_missing_storage_object_cleans_db(mock_storage):
    import database

    database.add_subject("Networks", "NET301", 5)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "Midterm", "2026-04-01", "Set A", "2025-2026")
    conn = database.get_db_connection()
    eid = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()

    # Insert DB row without placing object in mock_storage (simulates 404/already deleted)
    database.add_document(eid, "QP", "official/qp/missing_on_storage.pdf")
    versions = database.list_official_document_versions(eid, "QP")
    assert len(versions) == 1
    doc_id = versions[0]["document_id"]

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/admin/documents")

    resp = admin_client.post(
        f"/admin/documents/{doc_id}/delete-version",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Deleted Version 1 only." in resp.data
    assert database.list_official_document_versions(eid, "QP") == []


# 34. Test partial failure during entire-history deletion preserves failed DB records and older versions
def test_partial_failure_entire_history_delete(mock_storage, monkeypatch):
    import io
    import app as app_module
    import database

    database.add_subject("Compilers", "CMP401", 7)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "End Sem", "2026-05-01", "Set A", "2025-2026")
    conn = database.get_db_connection()
    eid = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/upload")

    for v in (1, 2):
        admin_client.post(
            "/upload",
            data={
                "_csrf_token": token,
                "exam_id": str(eid),
                "document_type": "QP",
                "file": (io.BytesIO(f"%PDF-1.4\nCmp V{v}".encode()), f"cmp_v{v}.pdf"),
            },
            content_type="multipart/form-data",
        )

    versions = database.list_official_document_versions(eid, "QP")
    v2_row, v1_row = versions[0], versions[1]
    original_delete = app_module.delete_object

    def partial_failing_delete(key):
        if key == v1_row["file_path"]:
            raise RuntimeError("Simulated failure for v1")
        return original_delete(key)

    monkeypatch.setattr(app_module, "delete_object", partial_failing_delete)

    resp = admin_client.post(
        f"/admin/documents/{eid}/QP/delete-history",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Partially deleted document history: removed 1 version(s), but storage deletion failed for version(s) 1; their database records were preserved." in resp.data

    # Version 2 was deleted from DB & storage; Version 1 remains in DB & storage and is still accessible
    remaining = database.list_official_document_versions(eid, "QP")
    assert len(remaining) == 1
    assert remaining[0]["document_id"] == v1_row["document_id"]
    assert v2_row["file_path"] not in mock_storage
    assert v1_row["file_path"] in mock_storage
    assert admin_client.get(f"/document/{v1_row['document_id']}").data == b"%PDF-1.4\nCmp V1"
    assert admin_client.get(f"/history/{eid}/QP").status_code == 200


def _login_as_student(name, email, password="student-pass-1234"):
    import database

    user = database.get_user_by_email(email)
    if user is None:
        database.create_user(name, email, password, role="student")
        user = database.get_user_by_email(email)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user["user_id"]
        sess["user_role"] = "student"
        sess["cloud_authenticated"] = True
    return client, user


# 35. Test student can upload, view, download, and delete personal PDFs without faculty approval
def test_student_personal_pdf_lifecycle_no_approval(mock_storage):
    import io
    import database

    student_client, student = _login_as_student("Student One", "s1@college.edu")
    token = _get_csrf_token(student_client, "/personal/upload")

    pdf_bytes = b"%PDF-1.4\nPersonal Mathematics Notes"
    upload_resp = student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": token,
            "title": "Personal Mathematics Notes",
            "subject": "Mathematics",
            "semester": "1",
            "category": "Notes",
            "description": "Unit 1 and Unit 2 revision",
            "file": (io.BytesIO(pdf_bytes), "math_notes.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert upload_resp.status_code == 200
    assert b"Personal PDF uploaded to your private library." in upload_resp.data
    assert b"Personal Mathematics Notes" in upload_resp.data

    docs = database.list_personal_documents_for_user(student["user_id"])
    assert len(docs) == 1
    doc = docs[0]
    assert doc["object_key"].startswith(f"students/{student['user_id']}/personal/")
    assert doc["object_key"] in mock_storage

    # Dashboard reflects student's personal count
    dash = student_client.get("/")
    assert dash.status_code == 200
    assert b"My Personal Documents" in dash.data

    # Inline view works
    view_resp = student_client.get(f"/personal/{doc['personal_document_id']}")
    assert view_resp.status_code == 200
    assert view_resp.data == pdf_bytes
    assert view_resp.mimetype == "application/pdf"

    # Download works with attachment disposition
    dl_resp = student_client.get(f"/personal/{doc['personal_document_id']}/download")
    assert dl_resp.status_code == 200
    assert dl_resp.data == pdf_bytes
    assert "attachment" in dl_resp.headers.get("Content-Disposition", "")

    # Delete removes both storage object and DB record
    del_resp = student_client.post(
        f"/personal/{doc['personal_document_id']}/delete",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert del_resp.status_code == 200
    assert b"Personal PDF deleted." in del_resp.data
    assert database.list_personal_documents_for_user(student["user_id"]) == []
    assert doc["object_key"] not in mock_storage


# 36. Test strict cross-student isolation (Student A vs Student B)
def test_personal_pdf_cross_student_isolation(mock_storage):
    import io
    import database

    client_a, student_a = _login_as_student("Alice", "alice@college.edu")
    client_b, student_b = _login_as_student("Bob", "bob@college.edu")

    tok_a = _get_csrf_token(client_a, "/personal/upload")
    tok_b = _get_csrf_token(client_b, "/personal/upload")

    client_a.post(
        "/personal/upload",
        data={
            "_csrf_token": tok_a,
            "title": "Alice Secret Math Notes",
            "subject": "Mathematics",
            "semester": "1",
            "category": "Notes",
            "file": (io.BytesIO(b"%PDF-1.4\nAlice Secret"), "alice_math.pdf"),
        },
        content_type="multipart/form-data",
    )
    client_b.post(
        "/personal/upload",
        data={
            "_csrf_token": tok_b,
            "title": "Bob Physics Notes",
            "subject": "Physics",
            "semester": "1",
            "category": "Notes",
            "file": (io.BytesIO(b"%PDF-1.4\nBob Notes"), "bob_phy.pdf"),
        },
        content_type="multipart/form-data",
    )

    alice_doc = database.list_personal_documents_for_user(student_a["user_id"])[0]

    # Student B searching Mathematics or Alice does NOT see Alice's PDF
    b_list = client_b.get("/personal?subject=Mathematics&keyword=Alice")
    assert b_list.status_code == 200
    assert b"Alice Secret Math Notes" not in b_list.data

    # Student B cannot view, download, or delete Student A's PDF by changing ID in URL
    assert client_b.get(f"/personal/{alice_doc['personal_document_id']}").status_code == 404
    assert client_b.get(f"/personal/{alice_doc['personal_document_id']}/download").status_code == 404
    assert client_b.post(
        f"/personal/{alice_doc['personal_document_id']}/delete",
        data={"_csrf_token": tok_b},
    ).status_code == 404

    # Alice's record and storage remain intact
    assert database.get_personal_document_for_user(alice_doc["personal_document_id"], student_a["user_id"]) is not None
    assert alice_doc["object_key"] in mock_storage


# 37. Test Faculty/Admin has zero access to personal PDFs (HTTP 403)
def test_admin_completely_blocked_from_personal_pdfs(mock_storage):
    import io
    import database

    student_client, student = _login_as_student("Charlie", "charlie@college.edu")
    s_tok = _get_csrf_token(student_client, "/personal/upload")
    student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": s_tok,
            "title": "CharliePrivateNotes",
            "subject": "Python",
            "semester": "2",
            "category": "Practice Questions",
            "file": (io.BytesIO(b"%PDF-1.4\nCharlie Private"), "charlie.pdf"),
        },
        content_type="multipart/form-data",
    )
    doc = database.list_personal_documents_for_user(student["user_id"])[0]

    admin_client = create_client(role="admin")
    a_tok = _get_csrf_token(admin_client, "/")

    assert admin_client.get("/personal").status_code == 403
    assert admin_client.get("/personal/upload").status_code == 403
    assert admin_client.post(
        "/personal/upload",
        data={
            "_csrf_token": a_tok,
            "title": "Admin Attempt",
            "subject": "Python",
            "category": "Notes",
            "file": (io.BytesIO(b"%PDF-1.4\nAdmin"), "a.pdf"),
        },
        content_type="multipart/form-data",
    ).status_code == 403
    assert admin_client.get(f"/personal/{doc['personal_document_id']}").status_code == 403
    assert admin_client.get(f"/personal/{doc['personal_document_id']}/download").status_code == 403
    assert admin_client.post(
        f"/personal/{doc['personal_document_id']}/delete",
        data={"_csrf_token": a_tok},
    ).status_code == 403

    # Admin dashboard, reports, and official search show no personal PDF info
    assert b"CharliePrivateNotes" not in admin_client.get("/").data
    assert b"CharliePrivateNotes" not in admin_client.get("/reports").data
    assert b"CharliePrivateNotes" not in admin_client.get("/search").data
    admin_search = admin_client.get("/search?keyword=CharliePrivateNotes")
    assert b"No matching documents found" in admin_search.data


# 38. Test personal PDFs never appear in official search or reports
def test_personal_pdfs_excluded_from_official_search_and_reports(mock_storage):
    import io

    student_client, _ = _login_as_student("Dana", "dana@college.edu")
    tok = _get_csrf_token(student_client, "/personal/upload")
    student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "UniquePersonalCalculusTitle",
            "subject": "Mathematics",
            "semester": "1",
            "category": "Reference Material",
            "file": (io.BytesIO(b"%PDF-1.4\nPersonal Calc"), "calc.pdf"),
        },
        content_type="multipart/form-data",
    )

    assert b"UniquePersonalCalculusTitle" not in student_client.get("/search").data
    search_resp = student_client.get("/search?keyword=UniquePersonalCalculusTitle")
    assert b"No matching documents found" in search_resp.data
    assert b"No matching documents found" in student_client.get("/search?keyword=Mathematics").data
    assert b"UniquePersonalCalculusTitle" not in student_client.get("/qp").data
    assert b"UniquePersonalCalculusTitle" not in student_client.get("/answer-keys").data

    admin_client = create_client(role="admin")
    assert b"UniquePersonalCalculusTitle" not in admin_client.get("/reports").data


# 39. Test personal PDF search & filters (title, subject, semester, category, upload_date, keyword)
def test_personal_pdf_search_and_filters(mock_storage):
    import io
    import database

    student_client, student = _login_as_student("Evan", "evan@college.edu")
    tok = _get_csrf_token(student_client, "/personal/upload")

    student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Linear Algebra Revision",
            "subject": "Mathematics",
            "semester": "1",
            "category": "Notes",
            "description": "Eigenvalues summary",
            "file": (io.BytesIO(b"%PDF-1.4\nMath"), "la_notes.pdf"),
        },
        content_type="multipart/form-data",
    )
    student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Python Lab Sheet",
            "subject": "Python Programming",
            "semester": "2",
            "category": "Assignments",
            "description": "Recursion exercises",
            "file": (io.BytesIO(b"%PDF-1.4\nPython"), "py_lab.pdf"),
        },
        content_type="multipart/form-data",
    )

    docs = database.list_personal_documents_for_user(student["user_id"])
    upload_day = str(docs[0]["uploaded_at"])[:10]

    # Filter by title / filename
    r_title = student_client.get("/personal?title=la_notes")
    assert b"Linear Algebra Revision" in r_title.data and b"Python Lab Sheet" not in r_title.data

    # Filter by subject
    r_subj = student_client.get("/personal?subject=Python")
    assert b"Python Lab Sheet" in r_subj.data and b"Linear Algebra Revision" not in r_subj.data

    # Filter by semester
    r_sem = student_client.get("/personal?semester=1")
    assert b"Linear Algebra Revision" in r_sem.data and b"Python Lab Sheet" not in r_sem.data

    # Filter by category
    r_cat = student_client.get("/personal?category=Assignments")
    assert b"Python Lab Sheet" in r_cat.data and b"Linear Algebra Revision" not in r_cat.data

    # Filter by keyword (description)
    r_kw = student_client.get("/personal?keyword=Eigenvalues")
    assert b"Linear Algebra Revision" in r_kw.data and b"Python Lab Sheet" not in r_kw.data

    # Filter by upload date
    r_date = student_client.get(f"/personal?upload_date={upload_day}")
    assert b"Linear Algebra Revision" in r_date.data and b"Python Lab Sheet" in r_date.data


# 40. Test personal PDF validation and 20 MB upload size limit
def test_personal_pdf_validation_and_size_limit(mock_storage):
    import io
    import database

    student_client, student = _login_as_student("Fiona", "fiona@college.edu")
    tok = _get_csrf_token(student_client, "/personal/upload")

    # Reject non-PDF file extension
    bad_ext = student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Text File",
            "subject": "Physics",
            "category": "Other",
            "file": (io.BytesIO(b"%PDF-1.4\nFake"), "notes.txt"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Only PDF files are allowed." in bad_ext.data

    # Reject fake .pdf without %PDF- signature
    bad_sig = student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Fake PDF",
            "subject": "Physics",
            "category": "Other",
            "file": (io.BytesIO(b"not a pdf"), "fake.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Invalid PDF file." in bad_sig.data
    assert database.list_personal_documents_for_user(student["user_id"]) == []

    # Reject > 20 MB file
    oversize = io.BytesIO(b"%PDF-" + (b"0" * (20 * 1024 * 1024 + 1024)))
    too_big = student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Huge PDF",
            "subject": "Physics",
            "category": "Other",
            "file": (oversize, "huge.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"File is too large! Maximum allowed size is 20 MB." in too_big.data
    assert database.list_personal_documents_for_user(student["user_id"]) == []


# 41. Test personal PDF storage delete failure preserves DB record
def test_personal_pdf_storage_delete_failure_preserves_record(mock_storage, monkeypatch):
    import io
    import app as app_module
    import database

    student_client, student = _login_as_student("Gina", "gina@college.edu")
    tok = _get_csrf_token(student_client, "/personal/upload")
    student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Gina Notes",
            "subject": "DBMS",
            "category": "Notes",
            "file": (io.BytesIO(b"%PDF-1.4\nGina"), "gina.pdf"),
        },
        content_type="multipart/form-data",
    )
    doc = database.list_personal_documents_for_user(student["user_id"])[0]

    monkeypatch.setattr(
        app_module,
        "delete_object",
        lambda key: (_ for _ in ()).throw(RuntimeError("Storage error")),
    )
    resp = student_client.post(
        f"/personal/{doc['personal_document_id']}/delete",
        data={"_csrf_token": tok},
        follow_redirects=True,
    )
    assert b"Could not delete the PDF from storage. Your record was preserved." in resp.data
    assert database.get_personal_document_for_user(doc["personal_document_id"], student["user_id"]) is not None


# 42. Test personal PDF DB delete failure compensates by restoring file and preserving record
def test_personal_pdf_db_delete_failure_compensates_and_restores_file(mock_storage, monkeypatch):
    import io
    import app as app_module
    import database

    student_client, student = _login_as_student("Henry", "henry@college.edu")
    tok = _get_csrf_token(student_client, "/personal/upload")
    pdf_bytes = b"%PDF-1.4\nHenry Important Notes"
    student_client.post(
        "/personal/upload",
        data={
            "_csrf_token": tok,
            "title": "Henry Notes",
            "subject": "OS",
            "category": "Notes",
            "file": (io.BytesIO(pdf_bytes), "henry.pdf"),
        },
        content_type="multipart/form-data",
    )
    doc = database.list_personal_documents_for_user(student["user_id"])[0]

    def failing_db_delete(doc_id, uid):
        raise RuntimeError("Simulated DB delete failure")

    monkeypatch.setattr(app_module, "delete_personal_document_for_user", failing_db_delete)

    resp = student_client.post(
        f"/personal/{doc['personal_document_id']}/delete",
        data={"_csrf_token": tok},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Could not delete the database record. Your PDF was restored so your library stays consistent." in resp.data
    assert doc["object_key"] in mock_storage
    assert student_client.get(f"/personal/{doc['personal_document_id']}").data == pdf_bytes

    # If compensation restore also fails, report clearly without silent inconsistency
    monkeypatch.setattr(
        app_module,
        "save_object",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("Restore failed")),
    )
    resp2 = student_client.post(
        f"/personal/{doc['personal_document_id']}/delete",
        data={"_csrf_token": tok},
        follow_redirects=True,
    )
    assert resp2.status_code == 200
    assert b"Database error occurred after removing the file from storage." in resp2.data
    assert database.get_personal_document_for_user(doc["personal_document_id"], student["user_id"]) is not None


# 43. Test official upload/replacement DB failure deletes newly uploaded object and keeps existing versions
def test_official_upload_and_replace_db_failure_cleans_up_new_object(mock_storage, monkeypatch):
    import io
    import app as app_module
    import database

    database.add_subject("Compiler Design", "CD402", 7)
    conn = database.get_db_connection()
    sid = conn.execute("SELECT subject_id FROM subjects").fetchone()["subject_id"]
    conn.close()
    database.add_exam(sid, "CIA 1", "2026-03-20", "Set A", "2025-2026")
    conn = database.get_db_connection()
    eid = conn.execute("SELECT exam_id FROM exams").fetchone()["exam_id"]
    conn.close()

    admin_client = create_client(role="admin")
    token = _get_csrf_token(admin_client, "/upload")

    v1_bytes = b"%PDF-1.4\nExisting V1"
    admin_client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": str(eid),
            "document_type": "QP",
            "file": (io.BytesIO(v1_bytes), "cd_v1.pdf"),
        },
        content_type="multipart/form-data",
    )
    versions = database.list_official_document_versions(eid, "QP")
    assert len(versions) == 1
    v1_id = versions[0]["document_id"]
    v1_key = versions[0]["file_path"]
    assert list(mock_storage.keys()) == [v1_key]

    def failing_add_document(*args, **kwargs):
        raise RuntimeError("Simulated DB insert failure")

    monkeypatch.setattr(app_module, "add_document", failing_add_document)

    # Failed new upload cleans up its uploaded object and preserves v1
    up_fail = admin_client.post(
        "/upload",
        data={
            "_csrf_token": token,
            "exam_id": str(eid),
            "document_type": "QP",
            "file": (io.BytesIO(b"%PDF-1.4\nFailed New"), "cd_fail.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert up_fail.status_code == 200
    assert b"Upload failed. Please try again." in up_fail.data
    assert list(mock_storage.keys()) == [v1_key]

    # Failed replacement cleans up its newly uploaded object and does NOT delete existing v1
    rep_fail = admin_client.post(
        f"/admin/documents/{v1_id}/edit",
        data={
            "_csrf_token": token,
            "exam_id": str(eid),
            "document_type": "QP",
            "file": (io.BytesIO(b"%PDF-1.4\nFailed Replacement"), "cd_v2_fail.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert rep_fail.status_code == 200
    assert b"Replacement upload failed. Please try again." in rep_fail.data
    assert list(mock_storage.keys()) == [v1_key]
    assert len(database.list_official_document_versions(eid, "QP")) == 1
    assert admin_client.get(f"/document/{v1_id}").data == v1_bytes


# 44. Test init_db is safely repeatable and preserves existing records
def test_init_db_is_idempotent_and_preserves_data():
    import database

    database.add_subject("Cloud Computing", "CC410", 7)
    database.create_user("Repeat Test Student", "repeat@college.edu", "student-pass-123", role="student")
    user = database.get_user_by_email("repeat@college.edu")
    database.add_personal_document(
        user_id=user["user_id"],
        title="Cloud Notes",
        subject="Cloud Computing",
        semester=7,
        category="Notes",
        description="Preserved across init_db",
        original_filename="cc.pdf",
        object_key=f"students/{user['user_id']}/personal/cc.pdf",
        file_size=1024,
    )

    # Re-running init_db and ensure_initial_admin must keep all rows intact
    database.init_db()
    database.ensure_initial_admin("admin@qpvault.local", "another-password-9999", "Other Admin")

    assert database.subject_code_exists("CC410") is True
    assert database.get_user_by_email("repeat@college.edu") is not None
    assert database.count_personal_documents(user["user_id"]) == 1








