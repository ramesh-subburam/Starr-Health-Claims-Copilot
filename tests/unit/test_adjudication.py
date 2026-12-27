from datetime import date

import pytest

from app.adjudication.engine import adjudicate_claim, UnsupportedPolicyVersionError


def make_claim(lines, *, admission="2026-11-21", discharge="2026-11-27", diagnosis="Dengue fever", total=None, pages=None):
    total = sum(item["amount"] for item in lines) if total is None else total
    return {
        "claim_id": "TEST001",
        "files_failed": 0,
        "pages": pages or [],
        "fields": {
            "patient_name": {"value": "Test Patient"},
            "admission_date": {"value": admission},
            "discharge_date": {"value": discharge},
            "diagnosis": {"value": diagnosis},
            "total_billed": {"value": total},
            "line_items": lines,
            "line_items_sum": total,
            "line_items_reconcile_with_total": True,
        },
    }


def smart_context(**overrides):
    base = {
        "policy_number": "P001",
        "plan": "Starr Smart Health",
        "member_name": "Test Patient",
        "age": 52,
        "date_of_birth": "1974-03-09",
        "sum_insured": 500000,
        "first_policy_start_date": "2020-01-01",
    }
    base.update(overrides)
    return base


def test_clm001_expected_payable_and_approve():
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
        pages=[{"text": "Room: Single room @ Rs 5,000/day x 6", "document_type": "bill"}],
    )
    result = adjudicate_claim(claim, smart_context())
    assert result["decision"] == "approve"
    assert result["payable_amount"] == 51300.0
    assert "5.1" in result["policy_clauses"]
    assert sum(item["payable_amount"] for item in result["line_items"]) == 51300.0


def test_room_rent_cap_and_proportionate_deduction():
    lines = [
        {"description": "Room rent", "amount": 60000},
        {"description": "Nursing charges", "amount": 4800},
        {"description": "Doctor visit charges", "amount": 7200},
        {"description": "Pharmacy", "amount": 5300},
        {"description": "Diagnostics", "amount": 2800},
    ]
    claim = make_claim(lines, pages=[{"text": "Room: Single room @ Rs 10,000/day x 6"}])
    result = adjudicate_claim(claim, smart_context())
    assert result["decision"] == "partial"
    assert result["payable_amount"] == 44100.0
    assert "4.1" in result["policy_clauses"]
    assert "4.2" in result["policy_clauses"]


def test_senior_copay_applied_after_deductions():
    lines = [{"description": "Pharmacy", "amount": 100000}]
    claim = make_claim(lines)
    context = smart_context(plan="Starr Senior Care")
    result = adjudicate_claim(claim, context)
    assert result["decision"] == "partial"
    assert result["payable_amount"] == 80000.0
    assert result["deductions"][-1]["type"] == "age_copay"


def test_smart_copay_only_for_age_61_plus_at_admission():
    lines = [{"description": "Pharmacy", "amount": 100000}]
    claim = make_claim(lines, admission="2026-11-21", discharge="2026-11-22")
    under_61 = adjudicate_claim(claim, smart_context(date_of_birth="1966-12-01"))
    over_61 = adjudicate_claim(claim, smart_context(date_of_birth="1960-01-01"))
    assert under_61["payable_amount"] == 100000.0
    assert over_61["payable_amount"] == 90000.0



def test_smart_copay_applies_on_exact_61st_birthday_at_admission():
    claim = make_claim(
        [{"description": "Pharmacy", "amount": 100000}],
        admission="2026-11-21",
        discharge="2026-11-22",
    )
    context = smart_context(date_of_birth="1965-11-21")

    result = adjudicate_claim(claim, context)

    assert result["age_at_admission"] == 61
    assert result["payable_amount"] == 90000.0

    deduction = next(
        item for item in result["deductions"]
        if item["type"] == "age_copay"
    )
    assert deduction["rate"] == 0.10
    assert deduction["amount"] == 10000.0
    assert deduction["clause"] == "6.1"


def test_family_floater_has_no_age_copay():
    claim = make_claim([{"description": "Pharmacy", "amount": 100000}])
    result = adjudicate_claim(claim, smart_context(plan="Starr Family Floater"))
    assert result["payable_amount"] == 100000.0
    assert "6.1" not in result["policy_clauses"]


def test_cataract_sub_limit_applied_before_copay():
    claim = make_claim(
        [{"description": "Surgery charges", "amount": 80000}],
        diagnosis="Cataract",
    )
    result = adjudicate_claim(claim, smart_context(plan="Starr Senior Care"))
    assert result["admissible_before_copay"] == 30000.0
    assert result["payable_amount"] == 24000.0
    assert "4.3" in result["policy_clauses"]
    assert "6.1" in result["policy_clauses"]


def test_initial_waiting_period_rejects_illness_but_not_accident():
    claim = make_claim([{"description": "Pharmacy", "amount": 10000}], admission="2026-01-20", discharge="2026-01-21")
    context = smart_context(first_policy_start_date="2026-01-01")
    illness = adjudicate_claim(claim, context)
    accident = adjudicate_claim(claim, context, accident=True)
    assert illness["decision"] == "reject"
    assert illness["payable_amount"] == 0.0
    assert accident["payable_amount"] == 10000.0


def test_specific_24_month_waiting_period():
    claim = make_claim([{"description": "Surgery charges", "amount": 50000}], diagnosis="Cataract")
    result = adjudicate_claim(claim, smart_context(first_policy_start_date="2025-01-01"))
    assert result["decision"] == "reject"
    assert result["payable_amount"] == 0.0
    assert "3.2" in result["policy_clauses"]


def test_bill_mismatch_returns_query_with_provisional_amount():
    lines = [
        {"description": "Pharmacy", "amount": 10000},
        {"description": "Gloves", "amount": 500},
    ]
    claim = make_claim(lines, total=12000)
    claim["fields"]["line_items_reconcile_with_total"] = False
    result = adjudicate_claim(claim, smart_context())
    assert result["decision"] == "query"
    assert result["payable_amount"] == 10000.0
    assert "7.4" in result["policy_clauses"]


def test_discharge_before_admission_returns_query_with_provisional_amount():
    claim = make_claim(
        [{"description": "Pharmacy", "amount": 10000}],
        admission="2026-11-22",
        discharge="2026-11-21"
    )

    result = adjudicate_claim(claim, smart_context())

    assert result["decision"] == "query"
    assert result["payable_amount"] == 10000.0
    assert result["provisional_payable_amount"] == 10000.0
    assert result["review_required"] is True
    assert "7.4" in result["policy_clauses"]


def test_post_cutoff_claim_uses_m7_ruleset_when_network_is_known():
    claim = make_claim([{"description": "Pharmacy", "amount": 10000}], admission="2027-01-01", discharge="2027-01-02")
    result = adjudicate_claim(claim, smart_context(), network=True)
    assert result["ruleset_version"] == "starr_2027_m7"
    assert result["claim_type"] == "inpatient"
    assert result["payable_amount"] == 10000.0


def test_missing_policy_start_date_routes_to_query():
    claim = make_claim([{"description": "Pharmacy", "amount": 10000}])
    context = smart_context(first_policy_start_date=None)
    result = adjudicate_claim(claim, context)
    assert result["decision"] == "query"
    assert result["review_required"] is True


def test_explicit_clause_5_2_exclusion_rejects_claim():
    claim = make_claim([{"description": "Procedure charges", "amount": 20000}])
    result = adjudicate_claim(
        claim,
        smart_context(),
        exclusion_flags={"treatment_outside_india": True},
    )
    assert result["decision"] == "reject"
    assert result["payable_amount"] == 0.0
    assert result["policy_clauses"] == ["5.2"]


def test_missing_sum_insured_routes_to_query():
    claim = make_claim([{"description": "Pharmacy", "amount": 10000}])
    context = smart_context(sum_insured=None)
    result = adjudicate_claim(claim, context)
    assert result["decision"] == "query"
    assert result["review_required"] is True


def test_missing_smart_age_routes_to_query():
    claim = make_claim([{"description": "Pharmacy", "amount": 10000}])
    context = smart_context(date_of_birth=None, age=None)
    result = adjudicate_claim(claim, context)
    assert result["decision"] == "query"
    assert "6.1" in result["policy_clauses"]


def test_available_sum_insured_caps_admissible_amount():
    claim = make_claim([{"description": "Pharmacy", "amount": 100000}])
    result = adjudicate_claim(claim, smart_context(), available_sum_insured=60000)
    assert result["decision"] == "partial"
    assert result["payable_amount"] == 60000.0
    assert "1.3" in result["policy_clauses"]


def test_admission_before_policy_start_routes_to_query():
    claim = make_claim([{"description": "Pharmacy", "amount": 10000}], admission="2019-12-20", discharge="2019-12-21")
    result = adjudicate_claim(claim, smart_context(first_policy_start_date="2020-01-01"))
    assert result["decision"] == "query"
    assert result["review_required"] is True
