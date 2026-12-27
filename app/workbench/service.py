from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_DECISIONS = {"approve", "partial", "reject", "query"}
VALID_ACTIONS = {"confirm", "override", "query"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_workbench_db(db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS officer_decisions (
                claim_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL CHECK(decision IN ('approve','partial','reject','query')),
                payable_amount REAL NOT NULL CHECK(payable_amount >= 0),
                reason TEXT NOT NULL,
                officer_id TEXT NOT NULL,
                source_machine_decision TEXT,
                source_machine_payable REAL,
                ruleset_version TEXT,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS audit_events (
                event_id TEXT PRIMARY KEY,
                claim_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN ('confirm','override','query')),
                machine_decision TEXT,
                machine_payable REAL,
                officer_decision TEXT NOT NULL,
                officer_payable REAL NOT NULL,
                reason TEXT NOT NULL,
                officer_id TEXT NOT NULL,
                ruleset_version TEXT,
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_claim_time ON audit_events(claim_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_events(created_at)")


def _unwrap(value: Any) -> Any:
    if isinstance(value, dict) and "value" in value:
        return value.get("value")
    return value


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def list_claim_ids(processed_dir: Path) -> list[str]:
    """Return claim IDs based on ingestion result files, excluding companion artifacts."""
    ids: set[str] = set()
    for path in processed_dir.glob("CLM*.json"):
        if path.name.endswith(("_policy.json", "_adjudication.json", "_fraud.json")):
            continue
        payload = _read_json(path)
        if payload and payload.get("claim_id"):
            ids.add(str(payload["claim_id"]))
    return sorted(ids)


def load_claim_artifacts(processed_dir: Path, claim_id: str) -> dict[str, Any]:
    claim = _read_json(processed_dir / f"{claim_id}.json")
    if claim is None:
        raise FileNotFoundError(f"Processed claim not found: {claim_id}")
    return {
        "claim": claim,
        "policy": _read_json(processed_dir / f"{claim_id}_policy.json"),
        "adjudication": _read_json(processed_dir / f"{claim_id}_adjudication.json"),
        "fraud": _read_json(processed_dir / f"{claim_id}_fraud.json"),
    }


def load_ingestion_jobs(jobs_db: Path) -> dict[str, dict[str, Any]]:
    """Read Stage 3 ingestion job metadata if the queue DB exists."""
    if not jobs_db.is_file():
        return {}
    try:
        with _connect(jobs_db) as conn:
            rows = conn.execute(
                "SELECT claim_id, status, progress_current, progress_total, message, created_at, updated_at "
                "FROM ingestion_jobs ORDER BY created_at DESC"
            ).fetchall()
    except sqlite3.Error:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        claim_id = str(row["claim_id"])
        # Keep the most recent job for queue presentation.
        if claim_id not in result:
            result[claim_id] = dict(row)
    return result


def get_current_decision(db_path: Path, claim_id: str) -> dict[str, Any] | None:
    init_workbench_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM officer_decisions WHERE claim_id=?", (claim_id,)).fetchone()
    return dict(row) if row else None


def list_audit_events(db_path: Path, claim_id: str, limit: int = 100) -> list[dict[str, Any]]:
    init_workbench_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM audit_events WHERE claim_id=? ORDER BY created_at DESC LIMIT ?",
            (claim_id, max(1, min(int(limit), 500))),
        ).fetchall()
    return [dict(row) for row in rows]


def record_officer_action(
    db_path: Path,
    *,
    claim_id: str,
    action: str,
    machine_result: dict[str, Any],
    officer_decision: str | None = None,
    officer_payable: float | int | None = None,
    reason: str,
    officer_id: str,
) -> dict[str, Any]:
    """Append an audit event and update the current officer decision atomically."""
    if action not in VALID_ACTIONS:
        raise ValueError(f"Unsupported officer action: {action}")
    if not str(reason).strip():
        raise ValueError("A reason is required for every officer action")
    if not str(officer_id).strip():
        raise ValueError("officer_id is required")

    machine_decision = str(machine_result.get("decision", "query")).lower()
    if machine_decision not in VALID_DECISIONS:
        machine_decision = "query"
    machine_payable = float(machine_result.get("payable_amount") or 0)
    machine_payable = max(0.0, machine_payable)

    if action == "confirm":
        selected_decision = machine_decision
        selected_payable = machine_payable
        if officer_decision is not None and officer_decision != selected_decision:
            raise ValueError("Confirm action must preserve the machine decision")
        if officer_payable is not None and abs(float(officer_payable) - selected_payable) > 0.005:
            raise ValueError("Confirm action must preserve the machine payable amount")
    else:
        selected_decision = str(officer_decision or "").lower()
        if selected_decision not in VALID_DECISIONS:
            raise ValueError("A valid officer decision is required")
        if officer_payable is None:
            raise ValueError("Officer payable amount is required")
        selected_payable = float(officer_payable)
        total_billed = float(machine_result.get("total_billed") or 0)
        if selected_payable < 0 or selected_payable > max(total_billed, machine_payable):
            raise ValueError("Officer payable amount must be between zero and the billed amount")
        if selected_decision == "reject" and selected_payable != 0:
            raise ValueError("A reject decision must have a payable amount of zero")
        if selected_decision == "approve" and total_billed > 0 and abs(selected_payable - total_billed) > 0.005:
            raise ValueError("An approve decision must pay the full billed amount")
        if selected_decision == "query" and action != "query":
            raise ValueError("Use the query action for an officer query")

    now = _now()
    event_id = str(uuid.uuid4())
    ruleset_version = machine_result.get("ruleset_version")
    init_workbench_db(db_path)
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """INSERT INTO audit_events
               (event_id, claim_id, action, machine_decision, machine_payable,
                officer_decision, officer_payable, reason, officer_id, ruleset_version, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (event_id, claim_id, action, machine_decision, machine_payable,
             selected_decision, selected_payable, reason.strip(), officer_id.strip(), ruleset_version, now),
        )
        conn.execute(
            """INSERT INTO officer_decisions
               (claim_id, decision, payable_amount, reason, officer_id,
                source_machine_decision, source_machine_payable, ruleset_version, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(claim_id) DO UPDATE SET
                 decision=excluded.decision,
                 payable_amount=excluded.payable_amount,
                 reason=excluded.reason,
                 officer_id=excluded.officer_id,
                 source_machine_decision=excluded.source_machine_decision,
                 source_machine_payable=excluded.source_machine_payable,
                 ruleset_version=excluded.ruleset_version,
                 updated_at=excluded.updated_at""",
            (claim_id, selected_decision, selected_payable, reason.strip(), officer_id.strip(),
             machine_decision, machine_payable, ruleset_version, now),
        )
    return {
        "event_id": event_id,
        "claim_id": claim_id,
        "action": action,
        "decision": selected_decision,
        "payable_amount": round(selected_payable, 2),
        "created_at": now,
    }


def build_queue_rows(processed_dir: Path, jobs_db: Path, audit_db: Path) -> list[dict[str, Any]]:
    ids = set(list_claim_ids(processed_dir))
    jobs = load_ingestion_jobs(jobs_db)
    ids.update(jobs)
    init_workbench_db(audit_db)
    rows: list[dict[str, Any]] = []
    for claim_id in sorted(ids):
        claim = _read_json(processed_dir / f"{claim_id}.json") or {}
        adj = _read_json(processed_dir / f"{claim_id}_adjudication.json") or {}
        fraud = _read_json(processed_dir / f"{claim_id}_fraud.json") or {}
        current = get_current_decision(audit_db, claim_id)
        job = jobs.get(claim_id, {})
        field_data = claim.get("fields") or {}
        rows.append({
            "claim_id": claim_id,
            "patient_name": _unwrap(field_data.get("patient_name")) or "Unknown",
            "admission_date": _unwrap(field_data.get("admission_date")) or "",
            "total_billed": float(_unwrap(field_data.get("total_billed")) or 0),
            "ingestion_status": job.get("status") or claim.get("ingestion_status") or "unknown",
            "adjudication_decision": adj.get("decision") or "pending",
            "payable_amount": float(adj.get("payable_amount") or 0),
            "claim_type": adj.get("claim_type") or "inpatient",
            "fraud_flags": fraud.get("fraud_flags") or [],
            "review_required": bool(fraud.get("review_required") or adj.get("review_required") or claim.get("review_required")),
            "officer_decision": current.get("decision") if current else None,
            "officer_payable": current.get("payable_amount") if current else None,
            "updated_at": job.get("updated_at") or (current or {}).get("updated_at") or "",
        })
    return rows


def turnaround_metrics(processed_dir: Path, jobs_db: Path, audit_db: Path) -> dict[str, Any]:
    jobs = load_ingestion_jobs(jobs_db)
    completed = [j for j in jobs.values() if j.get("status") == "ready"]
    durations: list[float] = []
    for job in completed:
        try:
            start = datetime.fromisoformat(job["created_at"])
            end = datetime.fromisoformat(job["updated_at"])
            durations.append(max(0.0, (end - start).total_seconds()))
        except (KeyError, TypeError, ValueError):
            continue
    # Count both background-worker jobs and synchronous workbench uploads.
    # A claim may appear in both sources, so use a set to avoid double-counting.
    completed_ids = {
        str(job["claim_id"])
        for job in completed
        if job.get("claim_id")
    }

    for claim_id in list_claim_ids(processed_dir):
        payload = _read_json(processed_dir / f"{claim_id}.json")
        if payload and payload.get("ingestion_status") in {
            "completed",
            "completed_with_errors",
        }:
            completed_ids.add(claim_id)

    rows = build_queue_rows(processed_dir, jobs_db, audit_db)
    decided = sum(1 for row in rows if row["officer_decision"])
    return {
        "claims_known": len(rows),
        "ingestion_completed": len(completed_ids),
        "officer_decisions": decided,
        "median_ingestion_seconds": sorted(durations)[len(durations) // 2] if durations else None,
    }


def project_paths(workspace_id: str | None = None) -> dict[str, Path]:
    root = Path(os.getenv("STARR_PROJECT_ROOT", Path.cwd())).resolve()

    if workspace_id is not None:
        try:
            workspace_token = uuid.UUID(str(workspace_id)).hex
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValueError("workspace_id must be a valid UUID") from exc

        workspace = Path(tempfile.gettempdir()) / "starr-claims-workspaces" / workspace_token
        return {
            "root": root,
            "processed": (workspace / "data" / "processed").resolve(),
            "claims": (workspace / "data" / "raw" / "starr_claims_v1" / "claims").resolve(),
            "jobs_db": (workspace / "data" / "jobs.sqlite3").resolve(),
            "audit_db": (workspace / "data" / "workbench_audit.sqlite3").resolve(),
        }

    return {
        "root": root,
        "processed": (root / os.getenv("PROCESSED_DIR", "data/processed")).resolve(),
        "claims": (root / os.getenv("CLAIMS_DIR", "data/raw/starr_claims_v1/claims")).resolve(),
        "jobs_db": (root / os.getenv("JOBS_DB_PATH", "data/jobs.sqlite3")).resolve(),
        "audit_db": (root / os.getenv("WORKBENCH_AUDIT_DB", "data/workbench_audit.sqlite3")).resolve(),
    }


def resolve_source_path(claims_dir: Path, claim_id: str, page: dict[str, Any]) -> Path | None:
    """Resolve OCR source files only inside the configured claims directory."""
    source_name = Path(str(page.get("source_file") or "")).name
    if not source_name:
        return None
    candidate = (claims_dir / claim_id / source_name).resolve()
    try:
        candidate.relative_to(claims_dir.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None
