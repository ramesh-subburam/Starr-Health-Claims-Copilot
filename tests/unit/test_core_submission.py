from __future__ import annotations

from pathlib import Path

import pytest

from app.integration.soap_client import SOAPFaultError, stable_request_id
from app.workbench.core_submission import (
    SubmissionConflict,
    SubmissionError,
    SubmissionStateError,
    get_submission_record,
    prepare_core_submission,
    reconcile_core_submission,
    submit_prepared_core_decision,
)
from app.workbench.service import record_officer_action


def approved_database(tmp_path: Path) -> Path:
    db = tmp_path / "audit.sqlite3"
    record_officer_action(
        db,
        claim_id="CLM_TEST_01",
        action="confirm",
        machine_result={
            "decision": "approve",
            "payable_amount": 1000,
            "total_billed": 1000,
            "ruleset_version": "legacy_2026",
        },
        reason="Reviewed claim and supporting evidence.",
        officer_id="officer-test",
    )
    return db


class FakeSOAP:
    def __init__(self, submit_result=None, submit_error=None, status_result=None):
        self.submit_result = submit_result or {
            "claim_id": "CLM_TEST_01",
            "request_id": "test-request",
            "reference_number": "REF-TEST-1",
            "status": "ACCEPTED",
        }
        self.submit_error = submit_error
        self.status_result = status_result or {
            "claim_id": "CLM_TEST_01",
            "status": "DECIDED",
            "reference_number": "REF-TEST-1",
            "payable_amount": 1000.0,
        }
        self.submit_calls = []
        self.status_calls = []

    def submit_claim_decision(self, **kwargs):
        self.submit_calls.append(kwargs)
        if self.submit_error:
            raise self.submit_error
        return self.submit_result

    def get_claim_status(self, claim_id):
        self.status_calls.append(claim_id)
        return self.status_result


def test_prepare_requires_existing_officer_decision(tmp_path):
    with pytest.raises(SubmissionError, match="No officer decision"):
        prepare_core_submission(tmp_path / "audit.sqlite3", "CLM_TEST_01")


def test_prepare_blocks_query_decision(tmp_path):
    db = tmp_path / "audit.sqlite3"
    record_officer_action(
        db,
        claim_id="CLM_TEST_01",
        action="query",
        machine_result={
            "decision": "query",
            "payable_amount": 0,
            "total_billed": 1000,
        },
        officer_decision="query",
        officer_payable=0,
        reason="Missing discharge summary.",
        officer_id="officer-test",
    )

    with pytest.raises(SubmissionError, match="cannot be submitted"):
        prepare_core_submission(db, "CLM_TEST_01")


def test_prepare_persists_stable_request_id(tmp_path):
    db = approved_database(tmp_path)

    first = prepare_core_submission(db, "CLM_TEST_01")
    second = prepare_core_submission(db, "CLM_TEST_01")

    assert first["status"] == "prepared"
    assert first["request_id"] == stable_request_id(
        "CLM_TEST_01", "approve", "1000.00"
    )
    assert second["request_id"] == first["request_id"]
    assert get_submission_record(db, "CLM_TEST_01")["attempts"] == 0


def test_prepare_rejects_changed_approval_after_preparation(tmp_path):
    db = approved_database(tmp_path)
    prepare_core_submission(db, "CLM_TEST_01")

    record_officer_action(
        db,
        claim_id="CLM_TEST_01",
        action="override",
        machine_result={
            "decision": "approve",
            "payable_amount": 1000,
            "total_billed": 1000,
        },
        officer_decision="partial",
        officer_payable=800,
        reason="Changed after review.",
        officer_id="officer-test-2",
    )

    with pytest.raises(SubmissionConflict):
        prepare_core_submission(db, "CLM_TEST_01")


def test_submit_uses_officer_snapshot_and_is_not_repeated(tmp_path):
    db = approved_database(tmp_path)
    prepared = prepare_core_submission(db, "CLM_TEST_01")
    soap = FakeSOAP(
        submit_result={
            "claim_id": "CLM_TEST_01",
            "request_id": prepared["request_id"],
            "reference_number": "REF-TEST-1",
            "status": "ACCEPTED",
        }
    )

    first = submit_prepared_core_decision(db, "CLM_TEST_01", soap)
    second = submit_prepared_core_decision(db, "CLM_TEST_01", soap)

    assert first["status"] == "accepted"
    assert first["core_reference"] == "REF-TEST-1"
    assert second["status"] == "accepted"
    assert len(soap.submit_calls) == 1
    assert soap.submit_calls[0]["decision"] == "approve"
    assert soap.submit_calls[0]["payable_amount"] == "1000.00"
    assert soap.submit_calls[0]["request_id"] == prepared["request_id"]


def test_soap_fault_is_recorded_as_failed(tmp_path):
    db = approved_database(tmp_path)
    prepare_core_submission(db, "CLM_TEST_01")
    soap = FakeSOAP(submit_error=SOAPFaultError("INVALID_REQUEST", "Rejected"))

    with pytest.raises(SOAPFaultError):
        submit_prepared_core_decision(db, "CLM_TEST_01", soap)

    assert get_submission_record(db, "CLM_TEST_01")["status"] == "failed"


def test_ambiguous_error_requires_reconciliation_not_resubmission(tmp_path):
    db = approved_database(tmp_path)
    prepare_core_submission(db, "CLM_TEST_01")
    soap = FakeSOAP(submit_error=TimeoutError("connection timed out"))

    with pytest.raises(SubmissionStateError, match="outcome is uncertain"):
        submit_prepared_core_decision(db, "CLM_TEST_01", soap)

    assert get_submission_record(db, "CLM_TEST_01")["status"] == "unknown"

    with pytest.raises(SubmissionStateError, match="Reconcile it"):
        submit_prepared_core_decision(db, "CLM_TEST_01", soap)

    assert len(soap.submit_calls) == 1


def test_reconciliation_confirms_matching_decided_amount(tmp_path):
    db = approved_database(tmp_path)
    prepare_core_submission(db, "CLM_TEST_01")
    soap = FakeSOAP(
        submit_error=TimeoutError("response lost"),
        status_result={
            "claim_id": "CLM_TEST_01",
            "status": "DECIDED",
            "reference_number": "REF-RECOVERED",
            "payable_amount": 1000.0,
        },
    )

    with pytest.raises(SubmissionStateError):
        submit_prepared_core_decision(db, "CLM_TEST_01", soap)

    result = reconcile_core_submission(db, "CLM_TEST_01", soap)

    assert result["status"] == "reconciled"
    assert result["core_reference"] == "REF-RECOVERED"
    assert result["core_payable_amount"] == "1000.00"


def test_reconciliation_flags_payable_mismatch(tmp_path):
    db = approved_database(tmp_path)
    prepare_core_submission(db, "CLM_TEST_01")
    soap = FakeSOAP(
        status_result={
            "claim_id": "CLM_TEST_01",
            "status": "DECIDED",
            "reference_number": "REF-WRONG",
            "payable_amount": 900.0,
        }
    )

    result = reconcile_core_submission(db, "CLM_TEST_01", soap)

    assert result["status"] == "mismatch"
    assert "does not match" in result["last_error"]

def test_submit_blocks_if_approval_changes_after_preparation(tmp_path):
    db = approved_database(tmp_path)
    prepare_core_submission(db, "CLM_TEST_01")

    record_officer_action(
        db,
        claim_id="CLM_TEST_01",
        action="override",
        machine_result={
            "decision": "approve",
            "payable_amount": 1000,
            "total_billed": 1000,
        },
        officer_decision="partial",
        officer_payable=800,
        reason="Officer changed the decision after preparation.",
        officer_id="officer-test-2",
    )

    soap = FakeSOAP()

    with pytest.raises(SubmissionConflict, match="approval changed"):
        submit_prepared_core_decision(db, "CLM_TEST_01", soap)

    assert len(soap.submit_calls) == 0

def test_prepare_refreshes_timestamp_without_changing_request_id(tmp_path):
    db = approved_database(tmp_path)

    first = prepare_core_submission(db, "CLM_TEST_01")
    original_request_id = first["request_id"]

    record_officer_action(
        db,
        claim_id="CLM_TEST_01",
        action="confirm",
        machine_result={
            "decision": "approve",
            "payable_amount": 1000,
            "total_billed": 1000,
            "ruleset_version": "legacy_2026",
        },
        reason="Reviewed claim and supporting evidence.",
        officer_id="officer-test",
    )

    refreshed = prepare_core_submission(db, "CLM_TEST_01")

    assert refreshed["request_id"] == original_request_id
    assert refreshed["approval_updated_at"] == refreshed["updated_at"] or (
        refreshed["approval_updated_at"]
        == __import__(
            "app.workbench.service",
            fromlist=["get_current_decision"]
        ).get_current_decision(db, "CLM_TEST_01")["updated_at"]
    )
    assert refreshed["status"] == "prepared"
    assert refreshed["attempts"] == 0
