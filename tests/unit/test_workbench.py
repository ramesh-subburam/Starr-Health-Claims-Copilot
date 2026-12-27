from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.workbench.service import (
    build_queue_rows,
    get_current_decision,
    init_workbench_db,
    list_audit_events,
    list_claim_ids,
    load_claim_artifacts,
    record_officer_action,
    resolve_source_path,
)


def _write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _fixture(tmp_path: Path):
    processed = tmp_path / "processed"
    claims = tmp_path / "claims"
    claim_id = "CLM001"
    src_dir = claims / claim_id
    src_dir.mkdir(parents=True)
    (src_dir / "bill.pdf").write_bytes(b"fake-pdf")
    claim = {
        "claim_id": claim_id,
        "ingestion_status": "completed",
        "fields": {
            "patient_name": {"value": "Geeta Menon", "evidence": {"source_file": "bill.pdf", "page_number": 1}},
            "admission_date": {"value": "2026-11-21", "evidence": {"source_file": "bill.pdf", "page_number": 1}},
            "discharge_date": {"value": "2026-11-27", "evidence": {"source_file": "bill.pdf", "page_number": 1}},
            "diagnosis": {"value": "Dengue fever", "evidence": {"source_file": "bill.pdf", "page_number": 1}},
            "total_billed": {"value": 1000, "evidence": {"source_file": "bill.pdf", "page_number": 1}},
            "line_items": [{"description": "Room rent", "amount": 1000, "evidence": {"source_file": "bill.pdf", "page_number": 1, "matched_text": "Room rent 1000"}}],
        },
        "pages": [{"source_file": "bill.pdf", "page_number": 1, "document_type": "bill", "text": "Room rent 1000"}],
    }
    adjudication = {"claim_id": claim_id, "decision": "approve", "payable_amount": 1000.0, "total_billed": 1000.0, "ruleset_version": "legacy_2026", "reason": "Payable as per policy", "line_items": [{"description": "Room rent", "billed_amount": 1000, "allowed_before_sub_limit": 1000, "payable_amount": 1000, "reason": "Covered", "policy_clauses": ["2.1"]}], "deductions": [], "policy_citations": {}}
    fraud = {"claim_id": claim_id, "fraud_flags": [], "review_required": False}
    _write(processed / f"{claim_id}.json", claim)
    _write(processed / f"{claim_id}_adjudication.json", adjudication)
    _write(processed / f"{claim_id}_fraud.json", fraud)
    _write(processed / f"{claim_id}_policy.json", {"policy_number": "P1", "plan": "SMART"})
    return processed, claims, claim, adjudication


def test_list_claim_ids_excludes_companion_files(tmp_path):
    processed, _, _, _ = _fixture(tmp_path)
    assert list_claim_ids(processed) == ["CLM001"]


def test_load_claim_artifacts_returns_claim_policy_adjudication_and_fraud(tmp_path):
    processed, _, _, _ = _fixture(tmp_path)
    result = load_claim_artifacts(processed, "CLM001")
    assert result["claim"]["claim_id"] == "CLM001"
    assert result["policy"]["policy_number"] == "P1"
    assert result["adjudication"]["payable_amount"] == 1000
    assert result["fraud"]["fraud_flags"] == []


def test_source_file_resolution_is_confined_to_claim_folder(tmp_path):
    _, claims, _, _ = _fixture(tmp_path)
    assert resolve_source_path(claims, "CLM001", {"source_file": "bill.pdf"}) == claims / "CLM001" / "bill.pdf"
    assert resolve_source_path(claims, "CLM001", {"source_file": "..\\secret.txt"}) is None


def test_confirm_decision_writes_current_state_and_audit(tmp_path):
    db = tmp_path / "audit.sqlite3"
    result = record_officer_action(
        db, claim_id="CLM001", action="confirm",
        machine_result={"decision": "approve", "payable_amount": 1000, "total_billed": 1000, "ruleset_version": "legacy_2026"},
        reason="Reviewed bill and policy evidence; recommendation confirmed.", officer_id="officer-1",
    )
    assert result["decision"] == "approve"
    current = get_current_decision(db, "CLM001")
    assert current["payable_amount"] == 1000
    events = list_audit_events(db, "CLM001")
    assert len(events) == 1
    assert events[0]["action"] == "confirm"
    assert events[0]["reason"].startswith("Reviewed")


def test_override_requires_reason(tmp_path):
    with pytest.raises(ValueError, match="reason is required"):
        record_officer_action(
            tmp_path / "audit.sqlite3", claim_id="CLM001", action="override",
            machine_result={"decision": "approve", "payable_amount": 1000, "total_billed": 1000},
            officer_decision="partial", officer_payable=800, reason="  ", officer_id="officer-1",
        )


def test_override_is_audited_and_updates_current_decision(tmp_path):
    db = tmp_path / "audit.sqlite3"
    machine = {"decision": "approve", "payable_amount": 1000, "total_billed": 1000, "ruleset_version": "legacy_2026"}
    record_officer_action(db, claim_id="CLM001", action="confirm", machine_result=machine, reason="Confirm", officer_id="officer-1")
    record_officer_action(db, claim_id="CLM001", action="override", machine_result=machine, officer_decision="partial", officer_payable=800, reason="Deduct unsupported line after source review", officer_id="officer-2")
    assert get_current_decision(db, "CLM001")["decision"] == "partial"
    assert len(list_audit_events(db, "CLM001")) == 2


def test_reject_must_have_zero_payable(tmp_path):
    with pytest.raises(ValueError, match="reject decision must have"):
        record_officer_action(
            tmp_path / "audit.sqlite3", claim_id="CLM001", action="override",
            machine_result={"decision": "approve", "payable_amount": 1000, "total_billed": 1000},
            officer_decision="reject", officer_payable=1, reason="Unsupported", officer_id="officer-1",
        )


def test_queue_rows_combine_machine_fraud_and_officer_state(tmp_path):
    processed, _, _, adjudication = _fixture(tmp_path)
    audit = tmp_path / "audit.sqlite3"
    record_officer_action(audit, claim_id="CLM001", action="confirm", machine_result=adjudication, reason="Reviewed", officer_id="officer-1")
    rows = build_queue_rows(processed, tmp_path / "missing_jobs.sqlite3", audit)
    assert len(rows) == 1
    assert rows[0]["adjudication_decision"] == "approve"
    assert rows[0]["officer_decision"] == "approve"
    assert rows[0]["fraud_flags"] == []
