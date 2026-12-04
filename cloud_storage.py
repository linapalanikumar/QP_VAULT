"""Local file storage for development and private Supabase Storage in cloud mode."""

import os
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
SUPABASE_BUCKET = os.environ.get("SUPABASE_BUCKET", "QP_Vault_Files")
if bool(SUPABASE_URL) != bool(SUPABASE_SERVICE_ROLE_KEY):
    raise RuntimeError("Set both SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY, or leave both empty.")
CLOUD_STORAGE_ENABLED = bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY)


def _storage_url(object_key):
    bucket = quote(SUPABASE_BUCKET, safe="")
    key = quote(object_key.lstrip("/"), safe="/")
    return f"{SUPABASE_URL}/storage/v1/object/{bucket}/{key}"


def _headers(content_type="application/octet-stream"):
    return {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": content_type or "application/octet-stream",
    }


def save_object(object_key, file_stream, content_type, upsert=False):
    """Save one uploaded object locally or to the configured private bucket."""
    file_stream.seek(0)
    if CLOUD_STORAGE_ENABLED:
        request = Request(
            _storage_url(object_key),
            data=file_stream.read(),
            headers={**_headers(content_type), "x-upsert": str(upsert).lower()},
            method="POST",
        )
        try:
            with urlopen(request, timeout=60) as response:
                response.read()
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Cloud upload failed: {detail}") from error
        return

    storage_root = os.path.realpath(os.path.join(PROJECT_DIR, "uploads"))
    destination = os.path.realpath(os.path.join(storage_root, *object_key.split("/")))
    if os.path.commonpath((storage_root, destination)) != storage_root:
        raise ValueError("Invalid storage path")
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    with open(destination, "wb") as target:
        while chunk := file_stream.read(1024 * 1024):
            target.write(chunk)


def read_object(object_key):
    """Return object bytes from the private bucket or local development folder."""
    if CLOUD_STORAGE_ENABLED:
        request = Request(
            _storage_url(object_key),
            headers=_headers(),
            method="GET",
        )
        try:
            with urlopen(request, timeout=60) as response:
                return response.read()
        except HTTPError as error:
            if error.code == 404:
                return None
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Cloud download failed: {detail}") from error

    storage_root = os.path.realpath(os.path.join(PROJECT_DIR, "uploads"))
    normalized_key = object_key.replace("\\", "/").lstrip("/")
    if normalized_key.startswith("uploads/"):
        normalized_key = normalized_key[len("uploads/"):]
    destination = os.path.realpath(os.path.join(storage_root, *normalized_key.split("/")))
    if os.path.commonpath((storage_root, destination)) != storage_root:
        return None
    try:
        with open(destination, "rb") as source:
            return source.read()
    except FileNotFoundError:
        return None


def delete_object(object_key):
    """Delete one object from the private bucket or local development folder."""
    if CLOUD_STORAGE_ENABLED:
        request = Request(
            _storage_url(object_key),
            headers=_headers(),
            method="DELETE",
        )
        try:
            with urlopen(request, timeout=60) as response:
                response.read()
            return True
        except HTTPError as error:
            if error.code == 404:
                return False
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Cloud delete failed: {detail}") from error

    storage_root = os.path.realpath(os.path.join(PROJECT_DIR, "uploads"))
    normalized_key = object_key.replace("\\", "/").lstrip("/")
    if normalized_key.startswith("uploads/"):
        normalized_key = normalized_key[len("uploads/"):]
    destination = os.path.realpath(os.path.join(storage_root, *normalized_key.split("/")))
    if os.path.commonpath((storage_root, destination)) != storage_root:
        return False
    try:
        os.remove(destination)
        return True
    except FileNotFoundError:
        return False
