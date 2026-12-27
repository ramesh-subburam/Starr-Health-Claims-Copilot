from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.adjudication.engine import adjudicate_claim
from app.fraud.detector import analyze_claim
from app.integration.config import load_soap_settings
from app.integration.soap_client import StarrSOAPClient


def _field_value(fields: dict[str, Any], key: str) -> Any:
    raw = fields.get(key)
    return raw.get("value") if isinstance(raw, dict) and "value" in raw else raw


def _read_other_claims(processed_dir: Path, current_claim_id: str) -> list[dict[str, Any]]:
    others: list[dict[str, Any]] = []
    for path in sorted(processed_dir.glob("CLM*.json")):
        if path.name.endswith(("_policy.json", "_adjudication.json", "_fraud.json", "_network.json")):
            continue
        if path.stem == current_claim_id:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("pages"), list):
            others.append(payload)
    return others


def process_eval_claim(
    claim: dict[str, Any],
    *,
    policy_number: str,
    network: bool,
    processed_dir: Path,
) -> dict[str, Any]:
    """Run SOAP policy lookup, deterministic adjudication and fraud review.

    Returns the exact result shape expected by POST /api/eval/claims status polling.
    It intentionally does not submit a decision to the SOAP core.
    """
    claim_id = str(claim.get("claim_id", "UNKNOWN"))
    settings = load_soap_settings()
    if not settings.username or not settings.password:
        raise RuntimeError("SOAP credentials are not configured for claim evaluation")

    with StarrSOAPClient(settings) as client:
        policy = client.get_policy(policy_number)

    if str(policy.get("policy_number", "")).strip() != policy_number.strip():
        raise RuntimeError("GetPolicy returned a policy number that does not match the evaluation request")

    processed_dir.mkdir(parents=True, exist_ok=True)
    claim["network"] = network
    claim["policy_number"] = policy_number
    policy_path = processed_dir / f"{claim_id}_policy.json"
    policy_path.write_text(json.dumps(policy, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    adjudication = adjudicate_claim(claim, policy, network=network)
    fraud = analyze_claim(claim, _read_other_claims(processed_dir, claim_id))
    if fraud.get("fraud_flags"):
        adjudication["decision"] = "query"
        adjudication["review_required"] = True
        prior_reason = str(adjudication.get("reason", "")).strip()
        adjudication["reason"] = (prior_reason + "; " if prior_reason else "") + (
            "Fraud/quality signals require officer review: " + ", ".join(fraud["fraud_flags"])
        )

    (processed_dir / f"{claim_id}.json").write_text(
        json.dumps(claim, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (processed_dir / f"{claim_id}_adjudication.json").write_text(
        json.dumps(adjudication, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (processed_dir / f"{claim_id}_fraud.json").write_text(
        json.dumps(fraud, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (processed_dir / f"{claim_id}_network.json").write_text(
        json.dumps({"network": network, "source": "evaluation_test_hook"}, indent=2) + "\n",
        encoding="utf-8",
    )

    fields = claim.get("fields") or {}
    return {
        "decision": adjudication.get("decision", "query"),
        "payable_amount": float(adjudication.get("payable_amount") or 0.0),
        "fields": {
            "patient_name": _field_value(fields, "patient_name"),
            "admission_date": _field_value(fields, "admission_date"),
            "discharge_date": _field_value(fields, "discharge_date"),
            "diagnosis": _field_value(fields, "diagnosis"),
            "total_billed": _field_value(fields, "total_billed"),
        },
        "fraud_flags": list(fraud.get("fraud_flags") or []),
        "claim_type": adjudication.get("claim_type", "inpatient"),
    }
