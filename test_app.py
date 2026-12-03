
import pytest

from app import app, CLOUD_MODE


# Enable Flask testing mode
app.config["TESTING"] = True


def create_client(authenticated=True):
    """Create a Flask test client."""
    client = app.test_client()

    # Simulate a logged-in user in cloud mode
    if CLOUD_MODE and authenticated:
        with client.session_transaction() as session:
            session["cloud_authenticated"] = True

    return client


# 1. Test login page
def test_login_page():
    client = create_client(authenticated=False)
    response = client.get("/login")

    if CLOUD_MODE:
        assert response.status_code == 200
    else:
        assert response.status_code == 302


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
        "/document/<int:document_id>",
        "/answer-keys",
        "/search",
        "/upload",
        "/reports",
    ]

    for route in expected_routes:
        assert route in routes


# 3. Test cloud authentication
def test_cloud_routes_require_login():
    client = create_client(authenticated=False)
    response = client.get("/")

    if CLOUD_MODE:
        assert response.status_code == 302
        assert "/login" in response.location
    else:
        assert response.status_code == 200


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
