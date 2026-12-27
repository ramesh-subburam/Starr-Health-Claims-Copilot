from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv

from app.ingestion.job_store import (
    claim_next_job,
    get_eval_metadata,
    init_db,
    mark_failed,
    mark_ready,
    recover_interrupted_jobs,
    retry_job,
    update_progress,
)
from app.ingestion.pipeline import ingest_claim
from app.api.eval_pipeline import process_eval_claim

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("starr.worker")

DB_PATH = Path(os.getenv("JOBS_DB_PATH", "data/jobs.sqlite3"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "data/processed"))
MAX_JOB_ATTEMPTS = max(1, int(os.getenv("WORKER_JOB_MAX_ATTEMPTS", "2")))
POLL_SECONDS = max(0.2, float(os.getenv("WORKER_POLL_SECONDS", "1")))


def process_one_job() -> bool:
    job = claim_next_job(DB_PATH)
    if job is None:
        return False

    job_id = job["job_id"]
    claim_dir = Path(job["claim_dir"])
    logger.info("Started job_id=%s claim_id=%s attempt=%s", job_id, job["claim_id"], job["attempts"])

    def report(current: int, total: int, message: str) -> None:
        update_progress(job_id, current, total, message, DB_PATH)

    try:
        result = ingest_claim(claim_dir, OUTPUT_DIR, progress_callback=report)
        if not result.get("pages") or result.get("files_processed", 0) == 0:
            raise RuntimeError(
                "No pages were successfully extracted; result is not safe to mark ready"
            )
        eval_metadata = get_eval_metadata(job_id, DB_PATH)
        if eval_metadata:
            result = process_eval_claim(
                result,
                policy_number=eval_metadata["policy_number"],
                network=eval_metadata["network"],
                processed_dir=OUTPUT_DIR,
            )
        mark_ready(job_id, result, DB_PATH)
        logger.info(
            "Finished job_id=%s claim_id=%s eval_mode=%s pages=%s failed_files=%s decision=%s",
            job_id, job["claim_id"], bool(eval_metadata), len(result.get("pages", [])),
            result.get("files_failed", 0), result.get("decision", "n/a"),
        )
    except Exception as exc:
        logger.exception("Job failed job_id=%s claim_id=%s", job_id, job["claim_id"])
        if int(job["attempts"]) < MAX_JOB_ATTEMPTS:
            retry_job(job_id, str(exc), DB_PATH)
        else:
            mark_failed(job_id, str(exc), DB_PATH)
    return True


def main() -> None:
    init_db(DB_PATH)
    recovered = recover_interrupted_jobs(DB_PATH)
    if recovered:
        logger.warning("Requeued %s interrupted job(s)", recovered)
    logger.info("Ingestion worker polling %s", DB_PATH)
    try:
        while True:
            did_work = process_one_job()
            if not did_work:
                time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        logger.info("Worker stopped by user")


if __name__ == "__main__":
    main()
