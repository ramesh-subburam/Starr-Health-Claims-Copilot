from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable

from app.ingestion.classify import classify_document
from app.ingestion.config import load_ocr_config
from app.ingestion.extract import extract_claim_fields
from app.ingestion.ocr import SUPPORTED_SUFFIXES, extract_file_pages, sha256_file

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, int, str], None]


def ingest_claim(
    claim_dir: Path,
    output_dir: Path,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Ingest all supported files in one claim folder and write a JSON result.

    A failed source file is retried independently so one corrupt document does
    not prevent the remaining documents from being processed. Partial failures
    are retained in the result and require officer review.
    """
    if not claim_dir.exists() or not claim_dir.is_dir():
        raise NotADirectoryError(f"Claim directory does not exist: {claim_dir}")

    claim_id = claim_dir.name
    files = sorted(
        path for path in claim_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    )
    if not files:
        raise FileNotFoundError(f"No supported files found in {claim_dir}")

    config = load_ocr_config()
    max_attempts = max(1, int(os.getenv("INGEST_FILE_MAX_ATTEMPTS", "3")))
    retry_base_seconds = max(0.0, float(os.getenv("INGEST_RETRY_BASE_SECONDS", "0.5")))

    pages: list[dict[str, Any]] = []
    file_results: list[dict[str, Any]] = []
    seen_hashes: dict[str, str] = {}
    errors: list[dict[str, str]] = []

    for index, path in enumerate(files, start=1):
        message = f"Processing {path.name} ({index}/{len(files)})"
        print(f"[{index}/{len(files)}] {message} ...")
        if progress_callback:
            progress_callback(index - 1, len(files), message)

        attempts_used = 0
        try:
            digest = sha256_file(path)
            if digest in seen_hashes:
                file_results.append({
                    "source_file": path.name,
                    "file_sha256": digest,
                    "duplicate_of": seen_hashes[digest],
                    "status": "duplicate_skipped",
                    "attempts": 0,
                })
                if progress_callback:
                    progress_callback(index, len(files), f"Skipped duplicate {path.name}")
                continue

            seen_hashes[digest] = path.name
            extracted_pages: list[dict[str, Any]] | None = None
            last_error: Exception | None = None
            attempts_used = 0

            for attempt in range(1, max_attempts + 1):
                attempts_used = attempt
                try:
                    extracted_pages = extract_file_pages(path, config)
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "Attempt %s/%s failed for %s: %s",
                        attempt, max_attempts, path.name, exc,
                    )
                    if attempt < max_attempts and retry_base_seconds:
                        time.sleep(retry_base_seconds * (2 ** (attempt - 1)))

            if last_error is not None or extracted_pages is None:
                raise RuntimeError(
                    f"Failed after {attempts_used} attempt(s): {last_error}"
                ) from last_error

            for page in extracted_pages:
                classification = classify_document(page.get("text", ""))
                page.update(classification)
                pages.append(page)

            file_results.append({
                "source_file": path.name,
                "file_sha256": digest,
                "page_count": len(extracted_pages),
                "status": "processed",
                "attempts": attempts_used,
            })
        except Exception as exc:  # retain failure details; don't lose other documents
            logger.exception("Failed to process %s", path)
            error_text = str(exc)
            errors.append({"source_file": path.name, "error": error_text})
            file_results.append({
                "source_file": path.name,
                "status": "failed",
                "attempts": attempts_used,
                "error": error_text,
            })
        finally:
            if progress_callback:
                progress_callback(index, len(files), f"Finished {path.name}")

    fields = extract_claim_fields(pages)
    required_fields = ("patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed")
    result: dict[str, Any] = {
        "claim_id": claim_id,
        "ingestion_status": "completed_with_errors" if errors else "completed",
        "files_received": len(files),
        "files_processed": sum(1 for item in file_results if item.get("status") == "processed"),
        "files_duplicate_skipped": sum(1 for item in file_results if item.get("status") == "duplicate_skipped"),
        "files_failed": len(errors),
        "files": file_results,
        "pages": pages,
        "fields": fields,
        "errors": errors,
        "review_required": bool(errors) or any(
            fields[name]["value"] is None for name in required_fields
        ),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{claim_id}.json"
    output_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved OCR result: {output_path}")
    print(f"Pages extracted: {len(pages)} | files failed: {len(errors)}")
    return result
