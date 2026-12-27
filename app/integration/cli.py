from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_soap_settings
from .soap_client import StarrSOAPClient


def main() -> int:
    parser = argparse.ArgumentParser(description="Starr Health SOAP sandbox utility")
    sub = parser.add_subparsers(dest="command", required=True)

    policy = sub.add_parser("get-policy", help="Fetch member/policy details from SOAP core")
    policy.add_argument("--policy-number", required=True)
    policy.add_argument("--output", help="Output JSON path")

    status = sub.add_parser("get-status", help="Fetch submitted claim status from SOAP core")
    status.add_argument("--claim-id", required=True)
    status.add_argument("--output", help="Output JSON path")

    args = parser.parse_args()
    settings = load_soap_settings()
    if not settings.username or not settings.password:
        parser.error("Set STARR_SOAP_USERNAME and STARR_SOAP_PASSWORD in .env")

    with StarrSOAPClient(settings) as client:
        if args.command == "get-policy":
            result = client.get_policy(args.policy_number)
            default_output = Path("data/processed") / f"{args.policy_number}_policy.json"
        else:
            result = client.get_claim_status(args.claim_id)
            default_output = Path("data/processed") / f"{args.claim_id}_core_status.json"

    output = Path(args.output) if args.output else default_output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Saved: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
