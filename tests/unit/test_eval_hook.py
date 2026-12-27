from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api import main as api
from app.ingestion.job_store import get_eval_metadata, get_job, init_db


def test_eval_hook_downloads_files_queues_and_returns_exact_status_contract(tmp_path, monkeypatch):
    claims_dir = tmp_path / "claims"
    db_path = tmp_path / "jobs.sqlite3"
    monkeypatch.setattr(api, "EVAL_HOOK_ENABLED", True)
    monkeypatch.setattr(api, "CLAIMS_DIR", claims_dir)
    monkeypatch.setattr(api, "DB_PATH", db_path)
    init_db(db_path)

    async def fake_download(client, file_url, claim_dir):
        target = claim_dir / f"document{len(list(claim_dir.iterdir())) + 1}.pdf"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"synthetic pdf bytes")
        return target

    monkeypatch.setattr(api, "_download_eval_file", fake_download)
    client = TestClient(api.app)
    response = client.post(
        "/api/eval/claims",
        json={
            "claim_id": "CLM901",
            "policy_number": "POLICY901",
            "files": ["https://files.example/one.pdf", "https://files.example/two.pdf"],
            "network": False,
        },
    )
    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"status_url"}
    job_id = body["status_url"].rsplit("/", 1)[-1]
    metadata = get_eval_metadata(job_id, db_path)
    assert metadata == {
        "job_id": job_id,
        "policy_number": "POLICY901",
        "network": False,
        "created_at": metadata["created_at"],
    }
    job = get_job(job_id, db_path)
    assert job["status"] == "queued"

    status = client.get(body["status_url"]).json()
    assert status == {"status": "queued", "result": None}


def test_eval_hook_requires_boolean_network(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "EVAL_HOOK_ENABLED", True)
    monkeypatch.setattr(api, "CLAIMS_DIR", tmp_path / "claims")
    monkeypatch.setattr(api, "DB_PATH", tmp_path / "jobs.sqlite3")
    init_db(api.DB_PATH)
    client = TestClient(api.app)
    response = client.post(
        "/api/eval/claims",
        json={
            "claim_id": "CLM902",
            "policy_number": "POLICY902",
            "files": ["https://files.example/one.pdf"],
            "network": "false",
        },
    )
    assert response.status_code == 400
    assert "network must be true or false" in response.json()["detail"]


def test_eval_hook_is_disabled_unless_explicitly_enabled(monkeypatch):
    monkeypatch.setattr(api, "EVAL_HOOK_ENABLED", False)

    def should_not_download(*args, **kwargs):
        raise AssertionError("Files must not be downloaded while the hook is disabled")

    monkeypatch.setattr(api, "_download_eval_file", should_not_download)
    client = TestClient(api.app)
    response = client.post(
        "/api/eval/claims",
        json={
            "claim_id": "CLM903",
            "policy_number": "POLICY903",
            "files": ["https://files.example/one.pdf"],
            "network": True,
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Evaluation hook is disabled"


def test_eval_status_ready_returns_the_required_result_fields(tmp_path, monkeypatch):
    from app.ingestion.job_store import create_eval_job, mark_ready

    db_path = tmp_path / "jobs.sqlite3"
    claims_dir = tmp_path / "claims" / "CLM904"
    claims_dir.mkdir(parents=True)
    init_db(db_path)
    job_id = create_eval_job("CLM904", claims_dir, "POLICY904", True, db_path)
    expected = {
        "decision": "approve",
        "payable_amount": 1200.0,
        "fields": {
            "patient_name": "Synthetic Patient",
            "admission_date": "2027-01-01",
            "discharge_date": "2027-01-01",
            "diagnosis": "Cataract",
            "total_billed": 1200,
        },
        "fraud_flags": [],
        "claim_type": "daycare",
    }
    mark_ready(job_id, expected, db_path)
    monkeypatch.setattr(api, "DB_PATH", db_path)
    client = TestClient(api.app)
    response = client.get(f"/api/eval/claims/{job_id}")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "result": expected}
