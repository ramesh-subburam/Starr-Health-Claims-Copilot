from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from app.adjudication.engine import adjudicate_claim

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evals" / "results" / "m7_eval_results.json"


def make_case(
    case_id: str,
    plan: str,
    age_dob: str,
    admission: str,
    discharge: str,
    lines: list[dict],
    network: bool,
    *,
    diagnosis: str = "General illness",
    pages: list[dict] | None = None,
    expected: float,
):
    return {
        "case_id": case_id,
        "claim": {
            "claim_id": case_id,
            "files_failed": 0,
            "pages": pages or [],
            "fields": {
                "patient_name": {"value": "Synthetic Evaluation Patient"},
                "admission_date": {"value": admission},
                "discharge_date": {"value": discharge},
                "diagnosis": {"value": diagnosis},
                "total_billed": {"value": sum(float(line["amount"]) for line in lines)},
                "line_items": lines,
                "line_items_reconcile_with_total": True,
            },
        },
        "policy": {
            "policy_number": f"EVAL-{case_id}",
            "plan": plan,
            "member_name": "Synthetic Evaluation Patient",
            "age": 52,
            "date_of_birth": age_dob,
            "sum_insured": 500000,
            "first_policy_start_date": "2020-01-01",
        },
        "network": network,
        "expected_payable": expected,
    }


CASES = [
    make_case(
        "M7-EVAL-01-DAYCARE-ROOM-WAIVER", "Starr Smart Health", "1974-03-09",
        "2027-01-01", "2027-01-01",
        [{"description": "Room rent", "amount": 10000}, {"description": "Nursing charges", "amount": 5000}, {"description": "Pharmacy", "amount": 20000}],
        True, expected=35000.0,
    ),
    make_case(
        "M7-EVAL-02-SENIOR-NONNETWORK", "Starr Senior Care", "1958-01-01",
        "2027-01-02", "2027-01-03", [{"description": "Pharmacy", "amount": 50000}],
        False, expected=35000.0,
    ),
    make_case(
        "M7-EVAL-03-DAYCARE-AND-NONNETWORK", "Starr Senior Care", "1958-01-01",
        "2027-01-03", "2027-01-03",
        [{"description": "Room rent", "amount": 20000}, {"description": "Nursing charges", "amount": 5000}, {"description": "Pharmacy", "amount": 25000}],
        False, expected=35000.0,
    ),
    make_case(
        "M7-EVAL-04-SMART-AGE-NONNETWORK", "Starr Smart Health", "1956-01-01",
        "2027-01-04", "2027-01-05", [{"description": "Pharmacy", "amount": 50000}],
        False, expected=37500.0,
    ),
    make_case(
        "M7-EVAL-05-FAMILY-NONNETWORK", "Starr Family Floater", "1974-03-09",
        "2027-01-05", "2027-01-06", [{"description": "Pharmacy", "amount": 50000}],
        False, expected=42500.0,
    ),
    make_case(
        "M7-EVAL-06-SENIOR-NETWORK", "Starr Senior Care", "1958-01-01",
        "2027-01-06", "2027-01-07", [{"description": "Pharmacy", "amount": 50000}],
        True, expected=40000.0,
    ),
    make_case(
        "M7-EVAL-07-PRECUTOFF-PRESERVED", "Starr Senior Care", "1958-01-01",
        "2026-12-31", "2027-01-01", [{"description": "Pharmacy", "amount": 50000}],
        False, expected=40000.0,
    ),
    make_case(
        "M7-EVAL-08-EXPLICIT-DAYCARE", "Starr Smart Health", "1974-03-09",
        "2027-01-07", "2027-01-08", [{"description": "Procedure charges", "amount": 25000}],
        True,
        pages=[{"document_type": "discharge", "text": "DISCHARGE SUMMARY\nProcedure completed under day-care services."}],
        expected=25000.0,
    ),
]


def legacy_baseline_claim(claim: dict) -> dict:
    """Replay identical line items under pre-M7 inpatient rules for comparison."""
    old = deepcopy(claim)
    old_fields = old["fields"]
    old_fields["admission_date"] = {"value": "2026-12-31"}
    old_fields["discharge_date"] = {"value": "2027-01-01"}
    return old


def main() -> int:
    rows = []
    passed = 0
    for case in CASES:
        baseline = adjudicate_claim(legacy_baseline_claim(case["claim"]), case["policy"], network=case["network"])
        after = adjudicate_claim(case["claim"], case["policy"], network=case["network"])
        expected = float(case["expected_payable"])
        amount_ok = abs(float(after["payable_amount"]) - expected) < 0.005
        claim_type_ok = after["claim_type"] == ("daycare" if case["case_id"] in {
            "M7-EVAL-01-DAYCARE-ROOM-WAIVER",
            "M7-EVAL-03-DAYCARE-AND-NONNETWORK",
            "M7-EVAL-08-EXPLICIT-DAYCARE",
        } else "inpatient")
        ruleset_ok = after["ruleset_version"] == ("legacy_2026" if case["case_id"] == "M7-EVAL-07-PRECUTOFF-PRESERVED" else "starr_2027_m7")
        ok = amount_ok and claim_type_ok and ruleset_ok
        passed += int(ok)
        rows.append({
            "case_id": case["case_id"],
            "before_legacy_payable": baseline["payable_amount"],
            "after_versioned_payable": after["payable_amount"],
            "expected_after_payable": expected,
            "decision": after["decision"],
            "claim_type": after["claim_type"],
            "ruleset_version": after["ruleset_version"],
            "passed": ok,
        })

    summary = {
        "evaluation": "M7 synthetic regression evaluation",
        "cases": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "payable_amount_exact_match_rate": round(sum(
            abs(row["after_versioned_payable"] - row["expected_after_payable"]) < 0.005 for row in rows
        ) / max(len(rows), 1), 4),
        "results": rows,
        "notes": [
            "Before values replay the same synthetic line items under the legacy 2026 inpatient rules.",
            "After values use admission-date routing and M7 rules for 2027 admissions.",
            "Synthetic cases are not part of the hidden competition set or the 20-claim gold set.",
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
