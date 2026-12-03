"""Pytest configuration that isolates every test from live Supabase and local data."""

import os
import shutil
import tempfile
import pytest

_TEST_BOOTSTRAP_DIR = None


def pytest_configure(config):
    """Force testing env vars before app/database modules import and load .env."""
    global _TEST_BOOTSTRAP_DIR
    _TEST_BOOTSTRAP_DIR = tempfile.mkdtemp(prefix="qp_vault_pytest_")

    # Setting empty strings before load_dotenv() prevents .env from enabling cloud mode.
    os.environ["DATABASE_URL"] = ""
    os.environ["SUPABASE_URL"] = ""
    os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""
    os.environ["APP_ENV"] = "testing"
    os.environ["FLASK_SECRET_KEY"] = "pytest-isolated-secret-key"
    os.environ["FLASK_ADMIN_PASSWORD"] = "pytest-admin-password-1234"
    os.environ["QP_VAULT_DB_PATH"] = os.path.join(_TEST_BOOTSTRAP_DIR, "bootstrap.db")


def pytest_unconfigure(config):
    """Remove the temporary bootstrap directory when pytest exits."""
    global _TEST_BOOTSTRAP_DIR
    if _TEST_BOOTSTRAP_DIR and os.path.isdir(_TEST_BOOTSTRAP_DIR):
        shutil.rmtree(_TEST_BOOTSTRAP_DIR, ignore_errors=True)
        _TEST_BOOTSTRAP_DIR = None


@pytest.fixture
def mock_storage():
    """In-memory object store used instead of Supabase Storage or local uploads/."""
    return {}


@pytest.fixture(autouse=True)
def isolated_test_env(tmp_path, monkeypatch, mock_storage):
    """Give every test a fresh temporary SQLite database and mocked file storage."""
    import app as app_module
    import cloud_storage
    import database

    test_db_path = str(tmp_path / "test_qp_vault.db")
    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.setattr(database, "DB_PATH", test_db_path)
    monkeypatch.setattr(cloud_storage, "CLOUD_STORAGE_ENABLED", False)
    monkeypatch.setattr(app_module, "CLOUD_MODE", False)
    app_module.app.config["TESTING"] = True

    database.init_db()
    database.ensure_initial_admin(
        app_module.ADMIN_EMAIL,
        app_module.FLASK_ADMIN_PASSWORD,
        app_module.ADMIN_NAME,
    )

    def fake_save_object(object_key, file_stream, content_type):
        file_stream.seek(0)
        mock_storage[object_key] = {
            "bytes": file_stream.read(),
            "content_type": content_type,
        }

    def fake_read_object(object_key):
        entry = mock_storage.get(object_key)
        return entry["bytes"] if entry is not None else None

    def fake_delete_object(object_key):
        return mock_storage.pop(object_key, None) is not None

    monkeypatch.setattr(cloud_storage, "save_object", fake_save_object)
    monkeypatch.setattr(cloud_storage, "read_object", fake_read_object)
    monkeypatch.setattr(app_module, "save_object", fake_save_object)
    monkeypatch.setattr(app_module, "read_object", fake_read_object)

    if hasattr(cloud_storage, "delete_object"):
        monkeypatch.setattr(cloud_storage, "delete_object", fake_delete_object)
    if hasattr(app_module, "delete_object"):
        monkeypatch.setattr(app_module, "delete_object", fake_delete_object)

    return mock_storage
