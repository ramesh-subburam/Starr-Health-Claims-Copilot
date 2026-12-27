from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from app.integration.soap_client import (
    SOAPFaultError,
    stable_request_id,
)
from app.workbench.service import get_current_decision


class SubmissionError(RuntimeError):
    """A core submission could not be safely completed."""


class SubmissionStateError(SubmissionError):
    """The submission is in a state requiring reconciliation."""


class SubmissionConflict(SubmissionError):
    """A different submission already exists for this claim."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _money(value: Any) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid payable amount") from exc

    if not amount.is_finite() or amount < 0:
        raise ValueError("Payable amount must be finite and non-negative")

    return amount


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_core_submission_db(db_path: Path) -> None:
    """Create the SOAP submission table without changing existing audit tables."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS soap_submissions (
                claim_id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL UNIQUE,
                decision TEXT NOT NULL CHECK(
                    decision IN ('approve','partial','reject')
                ),
                payable_amount TEXT NOT NULL,
                remarks TEXT NOT NULL,
                officer_id TEXT NOT NULL,
                approval_updated_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK(
                    status IN (
                        'prepared','submitting','unknown',
                        'accepted','reconciled','failed','mismatch'
                    )
                ),
                core_reference TEXT,
                core_status TEXT,
                core_payable_amount TEXT,
                last_error TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def _as_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def get_submission_record(
    db_path: Path, claim_id: str
) -> dict[str, Any] | None:
    init_core_submission_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM soap_submissions WHERE claim_id=?",
            (claim_id,),
        ).fetchone()
    return _as_dict(row)


def prepare_core_submission(
    db_path: Path, claim_id: str
) -> dict[str, Any]:
    """
    Persist a snapshot of an existing officer decision before any SOAP call.

    Query decisions are deliberately not eligible for core submission.
    Each claim can have only one submission record in this first version.
    """
    if not claim_id or not claim_id.strip():
        raise ValueError("claim_id is required")

    claim_id = claim_id.strip()
    approval = get_current_decision(db_path, claim_id)

    if approval is None:
        raise SubmissionError(
            "No officer decision exists. Record officer approval first."
        )

    decision = str(approval["decision"]).strip().lower()
    if decision not in {"approve", "partial", "reject"}:
        raise SubmissionError(
            "A query or unsupported officer decision cannot be submitted."
        )

    amount = _money(approval["payable_amount"])
    officer_id = str(approval.get("officer_id") or "").strip()
    reason = str(approval.get("reason") or "").strip()
    approval_updated_at = str(approval.get("updated_at") or "").strip()

    if not officer_id or not reason or not approval_updated_at:
        raise SubmissionError(
            "Officer identity, reason and approval timestamp are required."
        )

    if decision == "reject" and amount != Decimal("0.00"):
        raise SubmissionError("A reject decision must have zero payable.")

    if decision in {"approve", "partial"} and amount <= 0:
        raise SubmissionError(
            "Approve/partial decisions must have a positive payable amount."
        )

    request_id = stable_request_id(claim_id, decision, amount)
    now = _now()
    init_core_submission_db(db_path)

    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM soap_submissions WHERE claim_id=?",
            (claim_id,),
        ).fetchone()

        if existing is not None:
            record = dict(existing)

            same_decision = (
                record["request_id"] == request_id
                and record["decision"] == decision
                and Decimal(record["payable_amount"]) == amount
                and record["officer_id"] == officer_id
                and record["remarks"] == reason
            )

            if not same_decision:
                raise SubmissionConflict(
                    "A submission already exists for this claim with a "
                    "different officer decision. Do not overwrite it."
                )

            if record["approval_updated_at"] != approval_updated_at:
                if record["status"] != "prepared" or int(record["attempts"]) != 0:
                    raise SubmissionConflict(
                        "Officer approval changed after submission preparation. "
                        "An attempted or in-progress submission cannot be refreshed."
                    )

                refreshed_at = _now()
                conn.execute(
                    """
                    UPDATE soap_submissions
                    SET approval_updated_at=?, updated_at=?
                    WHERE claim_id=? AND status='prepared' AND attempts=0
                    """,
                    (approval_updated_at, refreshed_at, claim_id),
                )
                record = dict(conn.execute(
                    "SELECT * FROM soap_submissions WHERE claim_id=?",
                    (claim_id,),
                ).fetchone())

            return record

        conn.execute(
            """
            INSERT INTO soap_submissions (
                claim_id, request_id, decision, payable_amount,
                remarks, officer_id, approval_updated_at, status,
                attempts, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'prepared', 0, ?, ?)
            """,
            (
                claim_id,
                request_id,
                decision,
                str(amount),
                reason,
                officer_id,
                approval_updated_at,
                now,
                now,
            ),
        )

        row = conn.execute(
            "SELECT * FROM soap_submissions WHERE claim_id=?",
            (claim_id,),
        ).fetchone()

    return dict(row)


def _update_submission(
    db_path: Path,
    claim_id: str,
    *,
    status: str,
    core_reference: str | None = None,
    core_status: str | None = None,
    core_payable_amount: str | None = None,
    last_error: str | None = None,
    increment_attempts: bool = False,
) -> dict[str, Any]:
    now = _now()
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            UPDATE soap_submissions
            SET status=?,
                core_reference=COALESCE(?, core_reference),
                core_status=COALESCE(?, core_status),
                core_payable_amount=COALESCE(?, core_payable_amount),
                last_error=?,
                attempts=attempts + ?,
                updated_at=?
            WHERE claim_id=?
            """,
            (
                status,
                core_reference,
                core_status,
                core_payable_amount,
                last_error,
                1 if increment_attempts else 0,
                now,
                claim_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM soap_submissions WHERE claim_id=?",
            (claim_id,),
        ).fetchone()

    if row is None:
        raise SubmissionError("Submission record disappeared.")

    return dict(row)


def submit_prepared_core_decision(
    db_path: Path,
    claim_id: str,
    client: Any,
) -> dict[str, Any]:
    """
    Submit a prepared officer decision once.

    Ambiguous transport/response errors become 'unknown'. They are never
    automatically resubmitted; reconcile with GetClaimStatus first.
    """
    record = get_submission_record(db_path, claim_id)
    if record is None:
        raise SubmissionError(
            "Prepare the officer-approved decision before submission."
        )

    if record["status"] in {"accepted", "reconciled"}:
        return record

    if record["status"] != "prepared":
        raise SubmissionStateError(
            f"Submission status is {record['status']!r}. "
            "Reconcile it before taking another action."
        )

    # Revalidate the current officer approval immediately before transmission.
    approval = get_current_decision(db_path, claim_id)
    if approval is None:
        raise SubmissionConflict(
            "Officer approval is missing. Submission is blocked."
        )

    current_snapshot = (
        str(approval.get("decision") or "").strip().lower(),
        _money(approval.get("payable_amount")),
        str(approval.get("officer_id") or "").strip(),
        str(approval.get("updated_at") or "").strip(),
        str(approval.get("reason") or "").strip(),
    )
    prepared_snapshot = (
        record["decision"],
        _money(record["payable_amount"]),
        record["officer_id"],
        record["approval_updated_at"],
        record["remarks"],
    )

    if current_snapshot != prepared_snapshot:
        raise SubmissionConflict(
            "Officer approval changed after preparation. "
            "Prepare a new reviewed submission instead."
        )

    # Commit 'submitting' before the network request. A crash at this point
    # is treated as ambiguous and must be reconciled, not blindly repeated.
    _update_submission(
        db_path,
        claim_id,
        status="submitting",
        last_error=None,
        increment_attempts=True,
    )

    try:
        response = client.submit_claim_decision(
            claim_id=claim_id,
            decision=record["decision"],
            payable_amount=record["payable_amount"],
            remarks=record["remarks"],
            request_id=record["request_id"],
        )
    except SOAPFaultError as exc:
        _update_submission(
            db_path,
            claim_id,
            status="failed",
            last_error=f"{exc.code}: {exc.message}",
        )
        raise
    except Exception as exc:
        _update_submission(
            db_path,
            claim_id,
            status="unknown",
            last_error=f"{type(exc).__name__}: {exc}",
        )
        raise SubmissionStateError(
            "SOAP outcome is uncertain. Reconcile with GetClaimStatus "
            "before considering another submission."
        ) from exc

    core_status = str(response.get("status") or "").strip()
    core_reference = response.get("reference_number")

    if not core_status:
        _update_submission(
            db_path,
            claim_id,
            status="unknown",
            core_reference=core_reference,
            last_error="SOAP response did not contain a status.",
        )
        raise SubmissionStateError(
            "SOAP response lacked a status. Reconcile before retrying."
        )

    return _update_submission(
        db_path,
        claim_id,
        status="accepted",
        core_reference=core_reference,
        core_status=core_status,
        last_error=None,
    )


def reconcile_core_submission(
    db_path: Path,
    claim_id: str,
    client: Any,
) -> dict[str, Any]:
    """
    Read the core status and compare a DECIDED amount with the officer snapshot.
    This function never submits or resubmits a decision.
    """
    record = get_submission_record(db_path, claim_id)
    if record is None:
        raise SubmissionError("No prepared SOAP submission exists.")

    try:
        core = client.get_claim_status(claim_id)
    except Exception as exc:
        _update_submission(
            db_path,
            claim_id,
            status=record["status"],
            last_error=f"Reconciliation error: {type(exc).__name__}: {exc}",
        )
        raise

    core_status = str(core.get("status") or "").strip()
    reference = core.get("reference_number")
    core_amount = core.get("payable_amount")

    if core_status.upper() == "DECIDED":
        if core_amount is None:
            new_status = "mismatch"
            error = "Core reports DECIDED but returned no payable amount."
            amount_text = None
        else:
            actual = _money(core_amount)
            expected = _money(record["payable_amount"])
            amount_text = str(actual)
            if actual == expected:
                new_status = "reconciled"
                error = None
            else:
                new_status = "mismatch"
                error = (
                    f"Core payable {actual} does not match officer-approved "
                    f"payable {expected}."
                )
    else:
        # A non-final core status is not proof of successful reconciliation.
        new_status = (
            record["status"]
            if record["status"] in {"accepted", "failed", "mismatch"}
            else "unknown"
        )
        amount_text = str(core_amount) if core_amount is not None else None
        error = None

    return _update_submission(
        db_path,
        claim_id,
        status=new_status,
        core_reference=reference,
        core_status=core_status or None,
        core_payable_amount=amount_text,
        last_error=error,
    )
