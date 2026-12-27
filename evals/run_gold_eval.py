from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

from app.adjudication.engine import adjudicate_claim
from app.fraud.detector import analyze_claim
from app.ingestion.pipeline import ingest_claim
from app.integration.config import load_soap_settings
from app.integration.soap_client import StarrSOAPClient

FIELD_MAP = {
    "patient_name": "patient_name",
    "admission_date": "admission_date",
    "discharge_date": "discharge_date",
    "diagnosis": "diagnosis",
    "total_billed": "total_billed",
}


def _field_value(fields: dict[str, Any], key: str) -> Any:
    value = fields.get(key)
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def _normalise_text(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _normalise_date(value: Any) -> str:
    return str(value or "").strip()[:10]


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value).replace(",", "").replace("₹", "").strip())
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def compare_claim_to_gold(
    claim: dict[str, Any] | None,
    adjudication: dict[str, Any] | None,
    gold: dict[str, Any],
) -> dict[str, Any]:
    fields = (claim or {}).get("fields") or {}
    field_matches: dict[str, bool] = {}
    for key in FIELD_MAP:
        actual = _field_value(fields, key)
        expected = gold.get(key)
        if key == "diagnosis":
            # Gold labels omit trailing ICD codes (e.g. "Dengue fever (A90)").
            actual_text = re.sub(r"\s*\([A-Z]\d{2}(?:\.\d+)?\)\s*$", "", str(actual or ""), flags=re.I)
            expected_text = re.sub(r"\s*\([A-Z]\d{2}(?:\.\d+)?\)\s*$", "", str(expected or ""), flags=re.I)
            matches = bool(actual_text) and _normalise_text(actual_text) == _normalise_text(expected_text)
        elif key == "patient_name":
            matches = bool(actual) and _normalise_text(actual) == _normalise_text(expected)
        elif key in {"admission_date", "discharge_date"}:
            matches = bool(actual) and _normalise_date(actual) == _normalise_date(expected)
        else:
            actual_money, expected_money = _decimal(actual), _decimal(expected)
            matches = actual_money is not None and expected_money is not None and abs(actual_money - expected_money) <= Decimal("0.01")
        field_matches[key] = matches

    actual_decision = (adjudication or {}).get("decision")
    expected_decision = gold.get("decision")
    actual_payable = _decimal((adjudication or {}).get("payable_amount"))
    expected_payable = _decimal(gold.get("payable_amount"))
    amount_error = abs(actual_payable - expected_payable) if actual_payable is not None and expected_payable is not None else None

    return {
        "claim_id": gold.get("claim_id"),
        "expected_decision": expected_decision,
        "actual_decision": actual_decision,
        "decision_match": actual_decision == expected_decision,
        "expected_payable": float(expected_payable) if expected_payable is not None else None,
        "actual_payable": float(actual_payable) if actual_payable is not None else None,
        "payable_absolute_error": float(amount_error) if amount_error is not None else None,
        "payable_exact_match": amount_error is not None and amount_error <= Decimal("0.01"),
        "field_matches": field_matches,
        "field_accuracy": sum(field_matches.values()) / len(field_matches) if field_matches else 0.0,
        "fraud_flags": list((adjudication or {}).get("fraud_flags") or []),
        "ruleset_version": (adjudication or {}).get("ruleset_version"),
        "error": None,
    }


def summarise_results(rows: list[dict[str, Any]], total_claims: int | None = None) -> dict[str, Any]:
    evaluated = [row for row in rows if row.get("actual_decision") is not None]
    decision_matches = sum(bool(row.get("decision_match")) for row in evaluated)
    amount_rows = [row for row in evaluated if row.get("payable_absolute_error") is not None]
    exact_amounts = sum(bool(row.get("payable_exact_match")) for row in amount_rows)
    amount_mae = (
        sum(Decimal(str(row["payable_absolute_error"])) for row in amount_rows) / Decimal(len(amount_rows))
        if amount_rows else None
    )
    field_keys = list(FIELD_MAP)
    field_total = len(rows) * len(field_keys)
    field_matches = sum(
        bool(row.get("field_matches", {}).get(key))
        for row in rows for key in field_keys
    )
    return {
        "evaluation": "Starr Health gold-set evaluation",
        "gold_set_claims": total_claims if total_claims is not None else len(rows),
        "claims_with_adjudication": len(evaluated),
        "claims_with_errors": sum(1 for row in rows if row.get("error")),
        "decision_accuracy": decision_matches / len(evaluated) if evaluated else 0.0,
        "decision_correct": decision_matches,
        "decision_denominator": len(evaluated),
        "payable_exact_match_rate": exact_amounts / len(amount_rows) if amount_rows else 0.0,
        "payable_exact_matches": exact_amounts,
        "payable_denominator": len(amount_rows),
        "payable_mae_inr": float(amount_mae) if amount_mae is not None else None,
        "field_exact_match_accuracy": field_matches / field_total if field_total else 0.0,
        "field_exact_matches": field_matches,
        "field_denominator": field_total,
        "results": rows,
        "metric_notes": [
            "Missing/unreadable extracted fields count as incorrect in field-level accuracy.",
            "Decision and payable metrics use claims with a completed adjudication; failed claims are reported separately.",
            "This is the supplied 20-claim gold set, not the hidden evaluation set.",
        ],
    }


def run_gold_evaluation(
    dataset_dir: Path,
    processed_dir: Path,
    *,
    output_json: Path,
    output_csv: Path,
    limit: int = 20,
    claim_ids: list[str] | None = None,
    soap_client_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    claims_root = dataset_dir / "claims"
    index_path = dataset_dir / "claims_index.json"
    gold_path = dataset_dir / "gold_set_20.json"
    for required in (claims_root, index_path, gold_path):
        if not required.exists():
            raise FileNotFoundError(f"Required dataset path not found: {required}")

    index_rows = json.loads(index_path.read_text(encoding="utf-8"))
    gold_rows = json.loads(gold_path.read_text(encoding="utf-8"))
    index_by_id = {row["claim_id"]: row for row in index_rows}
    selected = [row for row in gold_rows if not claim_ids or row["claim_id"] in set(claim_ids)]
    selected = selected[:limit]
    if not selected:
        raise ValueError("No gold-set claims selected; check --claim-id / --limit")

    processed_dir.mkdir(parents=True, exist_ok=True)
    claims: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}

    # Pass 1: ingest every selected claim before fraud comparison so duplicate
    # bills can be compared across the entire selected cohort.
    for position, gold in enumerate(selected, start=1):
        claim_id = gold["claim_id"]
        metadata = index_by_id.get(claim_id)
        if metadata is None:
            errors[claim_id] = "Claim is missing from claims_index.json"
            continue
        claim_dir = claims_root / claim_id
        try:
            print(f"[{position}/{len(selected)}] OCR ingestion: {claim_id}")
            ingest_claim(claim_dir, processed_dir)
            claim_path = processed_dir / f"{claim_id}.json"
            claims[claim_id] = json.loads(claim_path.read_text(encoding="utf-8"))
        except Exception as exc:  # one bad claim must not stop the cohort
            errors[claim_id] = f"Ingestion failed: {type(exc).__name__}: {exc}"

    settings = load_soap_settings()
    if soap_client_factory is None:
        if not settings.username or not settings.password:
            raise RuntimeError("SOAP credentials are not configured. Set STARR_SOAP_USERNAME and STARR_SOAP_PASSWORD in .env")
        client_context = StarrSOAPClient(settings)
    else:
        client_context = soap_client_factory()

    policy_cache: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    try:
        with client_context as client:
            # Fetch one authoritative policy response per distinct policy number.
            for gold in selected:
                claim_id = gold["claim_id"]
                if claim_id not in claims:
                    continue
                policy_number = index_by_id[claim_id]["policy_number"]
                if policy_number not in policy_cache:
                    try:
                        print(f"SOAP GetPolicy: {policy_number}")
                        policy_cache[policy_number] = client.get_policy(policy_number)
                    except Exception as exc:
                        errors[claim_id] = f"GetPolicy failed: {type(exc).__name__}: {exc}"
                if policy_number in policy_cache:
                    policy_path = processed_dir / f"{claim_id}_policy.json"
                    policy_path.write_text(json.dumps(policy_cache[policy_number], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

            all_claims = list(claims.values())
            for gold in selected:
                claim_id = gold["claim_id"]
                claim = claims.get(claim_id)
                if claim is None or claim_id in errors:
                    rows.append({
                        "claim_id": claim_id,
                        "expected_decision": gold.get("decision"),
                        "actual_decision": None,
                        "decision_match": False,
                        "expected_payable": gold.get("payable_amount"),
                        "actual_payable": None,
                        "payable_absolute_error": None,
                        "payable_exact_match": False,
                        "field_matches": {key: False for key in FIELD_MAP},
                        "field_accuracy": 0.0,
                        "fraud_flags": [],
                        "ruleset_version": None,
                        "error": errors.get(claim_id, "Claim was not ingested"),
                    })
                    continue

                policy_number = index_by_id[claim_id]["policy_number"]
                policy = policy_cache.get(policy_number)
                if policy is None:
                    rows.append({
                        "claim_id": claim_id,
                        "expected_decision": gold.get("decision"),
                        "actual_decision": None,
                        "decision_match": False,
                        "expected_payable": gold.get("payable_amount"),
                        "actual_payable": None,
                        "payable_absolute_error": None,
                        "payable_exact_match": False,
                        "field_matches": compare_claim_to_gold(claim, None, gold)["field_matches"],
                        "field_accuracy": compare_claim_to_gold(claim, None, gold)["field_accuracy"],
                        "fraud_flags": [],
                        "ruleset_version": None,
                        "error": errors.get(claim_id, "Policy lookup unavailable"),
                    })
                    continue

                try:
                    other_claims = [other for other in all_claims if other.get("claim_id") != claim_id]
                    fraud = analyze_claim(claim, other_claims)
                    adjudication = adjudicate_claim(claim, policy)
                    if fraud.get("fraud_flags"):
                        adjudication["decision"] = "query"
                        adjudication["review_required"] = True
                        previous_reason = str(adjudication.get("reason", "")).strip()
                        fraud_reason = "Fraud/quality signals require officer review: " + ", ".join(fraud["fraud_flags"])
                        adjudication["reason"] = (previous_reason + "; " if previous_reason else "") + fraud_reason
                    adjudication["fraud_flags"] = fraud.get("fraud_flags", [])

                    (processed_dir / f"{claim_id}_fraud.json").write_text(json.dumps(fraud, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    (processed_dir / f"{claim_id}_adjudication.json").write_text(json.dumps(adjudication, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    row = compare_claim_to_gold(claim, {**adjudication, "fraud_flags": fraud.get("fraud_flags", [])}, gold)
                except Exception as exc:
                    row = compare_claim_to_gold(claim, None, gold)
                    row["error"] = f"Adjudication failed: {type(exc).__name__}: {exc}"
                rows.append(row)
                if row.get("actual_decision") is not None:
                    print(
                        f"{claim_id}: expected={gold['decision']}/{gold['payable_amount']} "
                        f"actual={row['actual_decision']}/{row['actual_payable']} "
                        f"decision_match={row['decision_match']} payable_error={row['payable_absolute_error']}"
                    )
                else:
                    print(f"{claim_id}: ERROR {row.get('error')}")
    finally:
        if hasattr(client_context, "close"):
            try:
                client_context.close()
            except Exception:
                pass

    # Keep output in the gold_set order, including errors.
    by_id = {row["claim_id"]: row for row in rows}
    ordered_rows = [by_id[gold["claim_id"]] for gold in selected]
    report = summarise_results(ordered_rows, total_claims=len(selected))
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "claim_id", "expected_decision", "actual_decision", "decision_match",
            "expected_payable", "actual_payable", "payable_absolute_error",
            "payable_exact_match", "field_accuracy", "fraud_flags", "ruleset_version", "error",
        ])
        writer.writeheader()
        for row in ordered_rows:
            csv_row = dict(row)
            csv_row["fraud_flags"] = ",".join(row.get("fraud_flags") or [])
            writer.writerow({key: csv_row.get(key) for key in writer.fieldnames})

    print("\nGOLD-SET SUMMARY")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))
    print(f"\nSaved JSON: {output_json}")
    print(f"Saved CSV:  {output_csv}")
    return report


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run the supplied 20-claim Starr Health gold-set evaluation")
    parser.add_argument("--dataset-dir", type=Path, default=Path("data/raw/starr_claims_v1"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed_gold"))
    parser.add_argument("--output-json", type=Path, default=Path("evals/results/gold_set_20_results.json"))
    parser.add_argument("--output-csv", type=Path, default=Path("evals/results/gold_set_20_results.csv"))
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--claim-id", action="append", dest="claim_ids", help="Evaluate one claim; may be repeated")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    report = run_gold_evaluation(
        args.dataset_dir,
        args.processed_dir,
        output_json=args.output_json,
        output_csv=args.output_csv,
        limit=args.limit,
        claim_ids=args.claim_ids,
    )
    # A non-zero exit signals a failed evaluation to automation, without hiding the report.
    if report["claims_with_errors"] > 0 or report["decision_accuracy"] < 1.0 or report["payable_exact_match_rate"] < 1.0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
