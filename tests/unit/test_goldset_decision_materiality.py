from app.adjudication.engine import adjudicate_claim


def make_claim(lines, total, *, pages=None):
    return {
        "claim_id": "TEST-DECISION",
        "files_failed": 0,
        "pages": pages or [],
        "fields": {
            "patient_name": {"value": "Test Patient"},
            "admission_date": {"value": "2026-10-02"},
            "discharge_date": {"value": "2026-10-04"},
            "diagnosis": {"value": "Pneumonia"},
            "total_billed": {"value": total},
            "line_items": lines,
            "line_items_sum": total,
            "line_items_reconcile_with_total": True,
        },
    }


def smart_policy(*, age=41, sum_insured=300000):
    return {
        "policy_number": "TEST-POLICY",
        "plan": "Starr Smart Health",
        "member_name": "Test Patient",
        "age": age,
        "date_of_birth": "1985-01-01",
        "sum_insured": sum_insured,
        "first_policy_start_date": "2024-01-20",
    }


def test_clm002_goldset_decision_is_partial_for_material_clause_51_reduction():
    lines = [
        {"description": "Room rent", "amount": 10800},
        {"description": "Nursing charges", "amount": 1600},
        {"description": "Doctor visit charges", "amount": 2400},
        {"description": "Pharmacy", "amount": 4500},
        {"description": "Diagnostics", "amount": 7000},
        {"description": "Consumables", "amount": 3600},
        {"description": "Toiletries", "amount": 1200},
        {"description": "Diet charges for attendant", "amount": 1200},
        {"description": "Attendant charges", "amount": 600},
    ]
    claim = make_claim(
        lines,
        32900,
        pages=[{"document_type": "bill", "text": "Room: ICU @ Rs 5,400/day x 2"}],
    )
    result = adjudicate_claim(claim, smart_policy())
    assert result["payable_amount"] == 29900.0
    assert result["decision"] == "partial"


def test_small_clause_51_deduction_remains_approve_for_clm001_pattern():
    lines = [
        {"description": "Room rent", "amount": 30000},
        {"description": "Nursing charges", "amount": 4800},
        {"description": "Doctor visit charges", "amount": 7200},
        {"description": "Pharmacy", "amount": 5300},
        {"description": "Diagnostics", "amount": 2800},
        {"description": "Consumables", "amount": 1200},
        {"description": "Diet charges for attendant", "amount": 400},
        {"description": "Gloves", "amount": 250},
    ]
    claim = make_claim(
        lines,
        51950,
        pages=[{"document_type": "bill", "text": "Room: Single room @ Rs 5,000/day x 6"}],
    )
    policy = smart_policy(age=52, sum_insured=500000)
    policy["date_of_birth"] = "1974-03-09"
    result = adjudicate_claim(claim, policy)
    assert result["payable_amount"] == 51300.0
    assert result["decision"] == "approve"
