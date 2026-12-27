from __future__ import annotations

from app.ingestion import worker
from app.ingestion.job_store import create_eval_job, get_job, init_db


def test_worker_runs_eval_finalizer_for_eval_queue_job(tmp_path, monkeypatch):
    db_path = tmp_path / "jobs.sqlite3"
    output_dir = tmp_path / "processed"
    claim_dir = tmp_path / "claims" / "CLM905"
    claim_dir.mkdir(parents=True)
    init_db(db_path)
    job_id = create_eval_job("CLM905", claim_dir, "POLICY905", False, db_path)

    synthetic_claim = {
        "claim_id": "CLM905",
        "files_received": 1,
        "files_processed": 1,
        "pages": [{"text": "sample"}],
        "fields": {"patient_name": {"value": "Synthetic Patient"}},
    }
    hook_result = {
        "decision": "partial",
        "payable_amount": 35000.0,
        "fields": {
            "patient_name": "Synthetic Patient",
            "admission_date": "2027-01-02",
            "discharge_date": "2027-01-03",
            "diagnosis": "General illness",
            "total_billed": 50000,
        },
        "fraud_flags": [],
        "claim_type": "inpatient",
    }
    monkeypatch.setattr(worker, "DB_PATH", db_path)
    monkeypatch.setattr(worker, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(worker, "ingest_claim", lambda *args, **kwargs: synthetic_claim)
    seen = {}

    def fake_eval(claim, **kwargs):
        seen.update(kwargs)
        return hook_result

    monkeypatch.setattr(worker, "process_eval_claim", fake_eval)
    assert worker.process_one_job() is True
    job = get_job(job_id, db_path)
    assert job["status"] == "ready"
    assert job["result"] == hook_result
    assert seen["policy_number"] == "POLICY905"
    assert seen["network"] is False
    assert seen["processed_dir"] == output_dir
