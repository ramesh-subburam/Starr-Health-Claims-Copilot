import importlib
from pathlib import Path

from fastapi.testclient import TestClient


def _load_test_app(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("CLAIMS_DIR", str(tmp_path / "claims"))
    monkeypatch.setenv("JOBS_DB_PATH", str(tmp_path / "jobs.sqlite3"))
    import app.api.main as api_main
    return importlib.reload(api_main)


def test_multi_file_upload_returns_queued_job(monkeypatch, tmp_path):
    api_main = _load_test_app(monkeypatch, tmp_path)
    client = TestClient(api_main.app)

    response = client.post(
        "/api/claims/CLM123/documents",
        files=[
            ("files", ("bill.pdf", b"pdf-placeholder", "application/pdf")),
            ("files", ("photo.jpg", b"image-placeholder", "image/jpeg")),
        ],
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert len(body["uploaded_files"]) == 2

    status = client.get(body["status_url"])
    assert status.status_code == 200
    assert status.json()["status"] == "queued"
    assert (tmp_path / "claims" / "CLM123" / "bill.pdf").exists()
    assert (tmp_path / "claims" / "CLM123" / "photo.jpg").exists()


def test_upload_rejects_invalid_claim_id_and_extension(monkeypatch, tmp_path):
    api_main = _load_test_app(monkeypatch, tmp_path)
    client = TestClient(api_main.app)

    invalid_claim = client.post(
        "/api/claims/../../etc/documents",
        files=[("files", ("bill.pdf", b"pdf", "application/pdf"))],
    )
    assert invalid_claim.status_code in (400, 404, 422)

    invalid_file = client.post(
        "/api/claims/CLM124/documents",
        files=[("files", ("payload.exe", b"nope", "application/octet-stream"))],
    )
    assert invalid_file.status_code == 415
