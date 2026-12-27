from evals.run_gold_eval import compare_claim_to_gold, summarise_results


def test_compare_claim_to_gold_unwraps_evidence_fields_and_exact_amount():
    claim = {"fields": {
        "patient_name": {"value": "Geeta Menon"},
        "admission_date": {"value": "2026-11-21"},
        "discharge_date": {"value": "2026-11-27"},
        "diagnosis": {"value": "Dengue fever (A90)"},
        "total_billed": {"value": 51950},
    }}
    adjudication = {"decision": "approve", "payable_amount": 51300.0, "fraud_flags": []}
    gold = {
        "claim_id": "CLM001", "decision": "approve", "payable_amount": 51300,
        "patient_name": "Geeta Menon", "admission_date": "2026-11-21",
        "discharge_date": "2026-11-27", "diagnosis": "Dengue fever",
        "total_billed": 51950,
    }
    result = compare_claim_to_gold(claim, adjudication, gold)
    assert result["decision_match"] is True
    assert result["payable_exact_match"] is True
    assert all(result["field_matches"].values())


def test_summarise_results_reports_decision_and_amount_metrics():
    rows = [
        {"actual_decision": "approve", "decision_match": True,
         "payable_absolute_error": 0.0, "payable_exact_match": True,
         "field_matches": {"patient_name": True, "admission_date": True,
                           "discharge_date": True, "diagnosis": True, "total_billed": True}},
        {"actual_decision": "query", "decision_match": False,
         "payable_absolute_error": 100.0, "payable_exact_match": False,
         "field_matches": {"patient_name": True, "admission_date": False,
                           "discharge_date": True, "diagnosis": True, "total_billed": True}},
    ]
    report = summarise_results(rows, total_claims=2)
    assert report["decision_accuracy"] == 0.5
    assert report["payable_exact_match_rate"] == 0.5
    assert report["payable_mae_inr"] == 50.0
    assert report["field_exact_matches"] == 9
    assert report["field_denominator"] == 10


def test_missing_decision_rows_are_counted_as_errors_not_accuracy_denominator():
    rows = [
        {"actual_decision": None, "decision_match": False,
         "payable_absolute_error": None, "payable_exact_match": False,
         "field_matches": {key: False for key in ("patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed")},
         "error": "SOAP unavailable"}
    ]
    report = summarise_results(rows, total_claims=1)
    assert report["claims_with_errors"] == 1
    assert report["claims_with_adjudication"] == 0
    assert report["decision_accuracy"] == 0.0
    assert report["field_exact_match_accuracy"] == 0.0
