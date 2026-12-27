from __future__ import annotations

import json

from app.api import eval_pipeline


class FakeSoapClient:
    def __init__(self, settings):
        self.settings = settings

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def get_policy(self, policy_number):
        return {
            "policy_number": policy_number,
            "plan": "Starr Senior Care",
            "member_name": "Test Patient",
            "age": 68,
            "date_of_birth": "1958-01-01",
            "sum_insured": 500000,
            "first_policy_start_date": "2020-01-01",
        }


def test_eval_pipeline_returns_hook_shape_and_applies_m7_non_network_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(eval_pipeline, "load_soap_settings", lambda: type("Settings", (), {"username": "u", "password": "p"})())
    monkeypatch.setattr(eval_pipeline, "StarrSOAPClient", FakeSoapClient)
    claim = {
        "claim_id": "CLM903",
        "files_failed": 0,
        "pages": [],
        "fields": {
            "patient_name": {"value": "Test Patient"},
            "admission_date": {"value": "2027-01-01"},
            "discharge_date": {"value": "2027-01-02"},
            "diagnosis": {"value": "General illness"},
            "total_billed": {"value": 50000},
            "line_items": [{"description": "Pharmacy", "amount": 50000}],
            "line_items_reconcile_with_total": True,
        },
    }
    result = eval_pipeline.process_eval_claim(
        claim, policy_number="POLICY903", network=False, processed_dir=tmp_path
    )
    assert set(result) == {"decision", "payable_amount", "fields", "fraud_flags", "claim_type"}
    assert result["decision"] == "partial"
    assert result["payable_amount"] == 35000.0
    assert result["claim_type"] == "inpatient"
    assert result["fraud_flags"] == []
    assert json.loads((tmp_path / "CLM903_network.json").read_text()) == {
        "network": False,
        "source": "evaluation_test_hook",
    }
