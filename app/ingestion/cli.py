from __future__ import annotations

import argparse
import logging
from pathlib import Path

from app.ingestion.pipeline import ingest_claim


def main() -> None:
    parser = argparse.ArgumentParser(description="OCR and ingest one Starr Health claim folder")
    parser.add_argument("--claim-id", required=True, help="Example: CLM001")
    parser.add_argument(
        "--claims-dir", type=Path,
        default=Path("data/raw/starr_claims_v1/claims"),
        help="Directory containing CLMxxx folders",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed"))
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    claim_dir = args.claims_dir / args.claim_id
    ingest_claim(claim_dir, args.output_dir)


if __name__ == "__main__":
    main()
