from app.ingestion.job_store import (
    claim_next_job,
    create_job,
    get_job,
    init_db,
    mark_ready,
    recover_interrupted_jobs,
    update_progress,
)


def test_job_lifecycle_and_persisted_result(tmp_path):
    db_path = tmp_path / "jobs.sqlite3"
    claim_dir = tmp_path / "claims" / "CLM001"
    claim_dir.mkdir(parents=True)
    init_db(db_path)

    job_id = create_job("CLM001", claim_dir, db_path)
    queued = get_job(job_id, db_path)
    assert queued["status"] == "queued"

    claimed = claim_next_job(db_path)
    assert claimed["job_id"] == job_id
    assert claimed["status"] == "processing"
    assert claimed["attempts"] == 1

    update_progress(job_id, 1, 2, "OCR page 1", db_path)
    result = {"claim_id": "CLM001", "pages": [{"page_number": 1}], "review_required": False}
    mark_ready(job_id, result, db_path)

    ready = get_job(job_id, db_path)
    assert ready["status"] == "ready"
    assert ready["progress_current"] == 2
    assert ready["result"] == result


def test_interrupted_processing_job_is_requeued(tmp_path):
    db_path = tmp_path / "jobs.sqlite3"
    claim_dir = tmp_path / "claims" / "CLM002"
    claim_dir.mkdir(parents=True)
    init_db(db_path)
    job_id = create_job("CLM002", claim_dir, db_path)
    claim_next_job(db_path)

    assert recover_interrupted_jobs(db_path) == 1
    assert get_job(job_id, db_path)["status"] == "queued"


def test_claim_next_job_is_empty_when_queue_empty(tmp_path):
    db_path = tmp_path / "jobs.sqlite3"
    init_db(db_path)
    assert claim_next_job(db_path) is None
