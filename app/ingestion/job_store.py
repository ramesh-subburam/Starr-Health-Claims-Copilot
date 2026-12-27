from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def init_db(db_path: Path) -> None:
    with _connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ingestion_jobs (
                job_id TEXT PRIMARY KEY,
                claim_id TEXT NOT NULL,
                claim_dir TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('queued','processing','ready','failed')),
                progress_current INTEGER NOT NULL DEFAULT 0,
                progress_total INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT 'Queued',
                attempts INTEGER NOT NULL DEFAULT 0,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_status_created "
            "ON ingestion_jobs(status, created_at)"
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS eval_job_metadata (
                job_id TEXT PRIMARY KEY REFERENCES ingestion_jobs(job_id) ON DELETE CASCADE,
                policy_number TEXT NOT NULL,
                network INTEGER NOT NULL CHECK(network IN (0,1)),
                created_at TEXT NOT NULL
            )"""
        )


def create_job(claim_id: str, claim_dir: Path, db_path: Path) -> str:
    job_id = str(uuid.uuid4())
    now = _now()
    with _connect(db_path) as connection:
        connection.execute(
            """INSERT INTO ingestion_jobs
               (job_id, claim_id, claim_dir, status, message, created_at, updated_at)
               VALUES (?, ?, ?, 'queued', 'Queued for ingestion', ?, ?)""",
            (job_id, claim_id, str(claim_dir.resolve()), now, now),
        )
    return job_id


def create_eval_job(claim_id: str, claim_dir: Path, policy_number: str, network: bool, db_path: Path) -> str:
    """Atomically enqueue a test-hook claim and persist its evaluation inputs."""
    job_id = str(uuid.uuid4())
    now = _now()
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """INSERT INTO ingestion_jobs
               (job_id, claim_id, claim_dir, status, message, created_at, updated_at)
               VALUES (?, ?, ?, 'queued', 'Queued for claim evaluation', ?, ?)""",
            (job_id, claim_id, str(claim_dir.resolve()), now, now),
        )
        connection.execute(
            """INSERT INTO eval_job_metadata (job_id, policy_number, network, created_at)
               VALUES (?, ?, ?, ?)""",
            (job_id, policy_number.strip(), 1 if network else 0, now),
        )
    return job_id


def get_eval_metadata(job_id: str, db_path: Path) -> dict[str, Any] | None:
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT job_id, policy_number, network, created_at FROM eval_job_metadata WHERE job_id=?",
            (job_id,),
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["network"] = bool(result["network"])
    return result


def get_job(job_id: str, db_path: Path) -> dict[str, Any] | None:
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM ingestion_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["result"] = json.loads(result.pop("result_json")) if result.get("result_json") else None
    return result


def claim_next_job(db_path: Path) -> dict[str, Any] | None:
    """Atomically reserve the oldest queued job for one worker."""
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM ingestion_jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
        ).fetchone()
        if row is None:
            connection.commit()
            return None
        now = _now()
        connection.execute(
            """UPDATE ingestion_jobs
               SET status='processing', attempts=attempts+1,
                   message='Worker started ingestion', updated_at=?
               WHERE job_id=? AND status='queued'""",
            (now, row["job_id"]),
        )
        connection.commit()
    claimed = dict(row)
    claimed["status"] = "processing"
    claimed["attempts"] = int(row["attempts"]) + 1
    return claimed


def update_progress(
    job_id: str,
    current: int,
    total: int,
    message: str,
    db_path: Path,
) -> None:
    with _connect(db_path) as connection:
        connection.execute(
            """UPDATE ingestion_jobs
               SET progress_current=?, progress_total=?, message=?, updated_at=?
               WHERE job_id=? AND status='processing'""",
            (max(0, current), max(0, total), message[:500], _now(), job_id),
        )


def mark_ready(job_id: str, result: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as connection:
        connection.execute(
            """UPDATE ingestion_jobs
               SET status='ready', progress_current=progress_total,
                   message=?, result_json=?, error=NULL, updated_at=?
               WHERE job_id=?""",
            (
                "Ingestion completed; officer review required" if result.get("review_required")
                else "Ingestion completed",
                json.dumps(result, ensure_ascii=False), _now(), job_id,
            ),
        )


def retry_job(job_id: str, error: str, db_path: Path) -> None:
    with _connect(db_path) as connection:
        connection.execute(
            """UPDATE ingestion_jobs
               SET status='queued', message='Retry queued after worker error',
                   error=?, updated_at=? WHERE job_id=?""",
            (error[:2000], _now(), job_id),
        )


def mark_failed(job_id: str, error: str, db_path: Path) -> None:
    with _connect(db_path) as connection:
        connection.execute(
            """UPDATE ingestion_jobs
               SET status='failed', message='Ingestion failed', error=?, updated_at=?
               WHERE job_id=?""",
            (error[:2000], _now(), job_id),
        )


def recover_interrupted_jobs(db_path: Path) -> int:
    """Requeue jobs left processing after an unexpected worker termination."""
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """UPDATE ingestion_jobs
               SET status='queued', message='Requeued after worker restart', updated_at=?
               WHERE status='processing'""",
            (_now(),),
        )
        return cursor.rowcount
