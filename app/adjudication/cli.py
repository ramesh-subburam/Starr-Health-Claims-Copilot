from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.adjudication.engine import adjudicate_claim, UnsupportedPolicyVersionError


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic Starr policy adjudication")
    parser.add_argument("--claim-file", required=True, help="Processed claim JSON from Stage 2/3")
    parser.add_argument("--policy-file", required=True, help="Normalized GetPolicy response JSON")
    parser.add_argument("--output", help="Output JSON path; defaults to <claim_id>_adjudication.json")
    parser.add_argument("--accident", action="store_true", help="Mark this admission as accident-related")
    parser.add_argument("--illness-onset-date", help="YYYY-MM-DD; if omitted, admission date is used as a documented proxy")
    parser.add_argument("--available-sum-insured", help="Remaining policy-year sum insured, if supplied by core")
    parser.add_argument("--network", choices=("true", "false"), help="Verified hospital network status for 2027+ claims")
    args = parser.parse_args()

    claim_path = Path(args.claim_file)
    policy_path = Path(args.policy_file)
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    policy_context = json.loads(policy_path.read_text(encoding="utf-8"))

    result = adjudicate_claim(
        claim,
        policy_context,
        accident=args.accident,
        illness_onset_date=args.illness_onset_date,
        available_sum_insured=args.available_sum_insured,
        network=None if args.network is None else args.network == "true",
    )
    output_path = Path(args.output) if args.output else claim_path.with_name(f"{claim.get('claim_id', 'claim')}_adjudication.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Decision: {result['decision']}")
    print(f"Payable: INR {result['payable_amount']:,.2f}")
    print(f"Saved: {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except UnsupportedPolicyVersionError as exc:
        raise SystemExit(f"ERROR: {exc}")
