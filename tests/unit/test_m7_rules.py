from __future__ import annotations

from app.adjudication.engine import adjudicate_claim


def context(plan="Starr Smart Health", *, dob="1974-03-09", start="2020-01-01"):
    return {
        "policy_number": "M7-TEST",
        "plan": plan,
        "member_name": "Test Patient",
        "age": 52,
        "date_of_birth": dob,
        "sum_insured": 500000,
        "first_policy_start_date": start,
    }


def claim(lines, *, admission="2027-01-01", discharge="2027-01-01", diagnosis="General illness", pages=None):
    total = sum(float(line["amount"]) for line in lines)
    return {
        "claim_id": "M7TEST",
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


def test_same_day_claim_is_daycare_and_skips_room_rent_and_proportionate_deductions():
    c = claim([
        {"description": "Room rent", "amount": 10000},
        {"description": "Nursing charges", "amount": 5000},
        {"description": "Pharmacy", "amount": 20000},
    ])
    result = adjudicate_claim(c, context(), network=True)
    assert result["claim_type"] == "daycare"
    assert result["ruleset_version"] == "starr_2027_m7"
    assert result["payable_amount"] == 35000.0
    assert not any(d["type"] == "room_rent_proportionate_deduction" for d in result["deductions"])
    assert "M7.DAYCARE" in result["policy_citations"]


def test_discharge_summary_day_care_phrase_classifies_daycare_even_on_different_dates():
    c = claim(
        [{"description": "Procedure charges", "amount": 25000}],
        admission="2027-01-01", discharge="2027-01-02",
        pages=[{"document_type": "discharge", "text": "DISCHARGE SUMMARY\nProcedure completed under day-care services."}],
    )
    result = adjudicate_claim(c, context(), network=True)
    assert result["claim_type"] == "daycare"
    assert result["payable_amount"] == 25000.0


def test_senior_non_network_combined_copay_is_capped_at_30_percent():
    c = claim([{ "description": "Pharmacy", "amount": 50000 }], admission="2027-01-02", discharge="2027-01-03")
    result = adjudicate_claim(c, context("Starr Senior Care", dob="1958-03-09"), network=False)
    assert result["payable_amount"] == 35000.0
    deduction = next(d for d in result["deductions"] if d["type"] == "combined_copay")
    assert deduction["age_copay_rate"] == 0.20
    assert deduction["non_network_copay_rate"] == 0.15
    assert deduction["requested_combined_rate"] == 0.35
    assert deduction["applied_combined_rate"] == 0.30


def test_smart_61_plus_non_network_copay_is_25_percent():
    c = claim([{ "description": "Pharmacy", "amount": 50000 }], admission="2027-01-02", discharge="2027-01-03")
    result = adjudicate_claim(c, context(dob="1960-01-01"), network=False)
    assert result["age_at_admission"] >= 61
    assert result["payable_amount"] == 37500.0
    assert result["copay_breakdown"]["applied_combined_rate"] == 0.25


def test_family_floater_non_network_copay_is_15_percent():
    c = claim([{ "description": "Pharmacy", "amount": 50000 }], admission="2027-01-02", discharge="2027-01-03")
    result = adjudicate_claim(c, context("Starr Family Floater"), network=False)
    assert result["payable_amount"] == 42500.0
    assert result["copay_breakdown"]["applied_combined_rate"] == 0.15


def test_network_hospital_does_not_add_network_copay():
    c = claim([{ "description": "Pharmacy", "amount": 50000 }], admission="2027-01-02", discharge="2027-01-03")
    result = adjudicate_claim(c, context("Starr Senior Care", dob="1958-03-09"), network=True)
    assert result["payable_amount"] == 40000.0
    assert result["copay_breakdown"]["network_rate"] == 0.0


def test_unknown_network_routes_m7_claim_to_query():
    c = claim([{ "description": "Pharmacy", "amount": 50000 }])
    result = adjudicate_claim(c, context())
    assert result["decision"] == "query"
    assert result["review_required"] is True
    assert "network status is unknown" in result["reason"].lower()


def test_pre_cutoff_non_network_claim_keeps_legacy_age_copay_only():
    c = claim([{ "description": "Pharmacy", "amount": 50000 }], admission="2026-12-31", discharge="2027-01-01")
    result = adjudicate_claim(c, context("Starr Senior Care", dob="1958-03-09"), network=False)
    assert result["ruleset_version"] == "legacy_2026"
    assert result["claim_type"] == "inpatient"
    assert result["payable_amount"] == 40000.0
    assert not any(d["type"] == "combined_copay" for d in result["deductions"])


def test_daycare_and_non_network_apply_both_rules_together():
    c = claim([
        {"description": "Room rent", "amount": 20000},
        {"description": "Nursing charges", "amount": 5000},
        {"description": "Pharmacy", "amount": 25000},
    ])
    result = adjudicate_claim(c, context("Starr Senior Care", dob="1958-03-09"), network=False)
    assert result["claim_type"] == "daycare"
    assert result["payable_amount"] == 35000.0
    assert not any(d["type"] == "room_rent_proportionate_deduction" for d in result["deductions"])
    assert result["copay_breakdown"]["applied_combined_rate"] == 0.30


def test_nonpayables_still_apply_to_daycare_claims():
    c = claim([
        {"description": "Pharmacy", "amount": 10000},
        {"description": "Gloves", "amount": 500},
    ])
    result = adjudicate_claim(c, context(), network=True)
    assert result["claim_type"] == "daycare"
    assert result["payable_amount"] == 10000.0
    assert any(d["type"] == "non_payable" for d in result["deductions"])


def test_initial_waiting_period_still_applies_to_daycare():
    c = claim([{ "description": "Procedure charges", "amount": 10000 }])
    result = adjudicate_claim(c, context(start="2026-12-15"), network=True)
    assert result["claim_type"] == "daycare"
    assert result["decision"] == "reject"
    assert "3.1" in result["policy_clauses"]


def test_cataract_sub_limit_still_applies_to_daycare():
    c = claim([{ "description": "Cataract procedure charges", "amount": 60000 }], diagnosis="Cataract")
    result = adjudicate_claim(c, context(), network=True)
    assert result["claim_type"] == "daycare"
    assert result["payable_amount"] == 40000.0
    assert "4.3" in result["policy_clauses"]


def test_pre_cutoff_same_day_claim_retains_legacy_inpatient_room_cap():
    c = claim(
        [
            {"description": "Room rent", "amount": 10000},
            {"description": "Nursing charges", "amount": 5000},
            {"description": "Pharmacy", "amount": 20000},
        ],
        admission="2026-12-31", discharge="2026-12-31",
    )
    result = adjudicate_claim(c, context("Starr Senior Care", dob="1958-01-01"), network=False)
    assert result["ruleset_version"] == "legacy_2026"
    assert result["claim_type"] == "inpatient"
    assert result["payable_amount"] == 22000.0
    assert any(d["type"] == "room_rent_proportionate_deduction" for d in result["deductions"])
