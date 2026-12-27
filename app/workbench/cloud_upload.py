from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path

import streamlit as st

from app.ingestion.ocr import SUPPORTED_SUFFIXES
from app.ingestion.pipeline import ingest_claim
from app.api.eval_pipeline import process_eval_claim
from app.integration.config import load_soap_settings
from app.integration.soap_client import StarrSOAPClient


logger = logging.getLogger(__name__)

MAX_UPLOAD_FILES = 10
MAX_UPLOAD_FILE_BYTES = 15 * 1024 * 1024
MAX_UPLOAD_TOTAL_BYTES = 40 * 1024 * 1024


def render_claim_upload(paths, public_cloud_mode: bool, money) -> None:
    """Run the real claim OCR, extraction, policy lookup and evaluation pipeline."""

    st.subheader("Upload claim documents")
    st.caption(
        "Upload actual claim documents. The application runs its existing OCR, "
        "document classification, field extraction, SOAP policy lookup, "
        "deterministic adjudication and fraud analysis."
    )

    if public_cloud_mode:
        st.warning(
            "Public competition instance: upload only authorized, sanitized "
            "competition test documents. Do not upload real patient records or "
            "production PHI. Each browser session uses temporary isolated storage; "
            "files can be lost when the app restarts."
        )

    with st.form("claim_document_upload_form", clear_on_submit=True):
        uploaded_files = st.file_uploader(
            "Claim documents (PDF or supported image files)",
            type=sorted(suffix.lstrip(".") for suffix in SUPPORTED_SUFFIXES),
            accept_multiple_files=True,
            max_upload_size=15,
            help="Maximum 10 files per claim, 15 MB per file and 40 MB total.",
        )

        policy_number = st.text_input(
            "Starr policy number",
            placeholder="Enter the policy number shown on the claim documents",
        )

        hospital_name = st.text_input(
            "Hospital name and branch",
            placeholder="Enter the exact hospital branch shown on the bill",
            help="Use the complete hospital name and branch, not just the hospital group.",
        )

        network_label = st.selectbox(
            "Hospital network status",
            ["Unknown ? verify later", "In network (verified)", "Non-network (verified)"],
            index=0,
            help="Choose a verified status only after checking with Starr or its authorized TPA.",
        )

        submitted = st.form_submit_button(
            "Process claim documents",
            type="primary",
        )

    if not submitted:
        return

    errors = []
    prepared_uploads = []
    used_names = set()

    if not uploaded_files:
        errors.append("Select at least one claim document.")
    elif len(uploaded_files) > MAX_UPLOAD_FILES:
        errors.append(f"Upload no more than {MAX_UPLOAD_FILES} files.")

    if not policy_number.strip():
        errors.append("Enter the policy number.")

    total_size = 0

    for uploaded in uploaded_files or []:
        raw_name = str(uploaded.name).replace("\\", "/").split("/")[-1]
        suffix = Path(raw_name).suffix.lower()

        if suffix not in SUPPORTED_SUFFIXES:
            errors.append(f"{raw_name}: unsupported file type.")
            continue

        file_size = uploaded.getbuffer().nbytes
        total_size += file_size

        if file_size == 0:
            errors.append(f"{raw_name}: file is empty.")
            continue

        if file_size > MAX_UPLOAD_FILE_BYTES:
            errors.append(f"{raw_name}: file exceeds the 15 MB limit.")
            continue

        safe_stem = re.sub(
            r"[^A-Za-z0-9_-]+",
            "_",
            Path(raw_name).stem,
        ).strip("_-") or "document"

        safe_name = safe_stem + suffix
        duplicate_index = 1

        while safe_name.lower() in used_names:
            safe_name = f"{safe_stem}_{duplicate_index}{suffix}"
            duplicate_index += 1

        used_names.add(safe_name.lower())
        prepared_uploads.append((safe_name, uploaded))

    if total_size > MAX_UPLOAD_TOTAL_BYTES:
        errors.append("Combined upload size exceeds the 40 MB limit.")

    if errors:
        st.error("Please correct these upload issues: " + " ".join(errors))
        return

    prepared_files = [
        (safe_name, uploaded.getvalue())
        for safe_name, uploaded in prepared_uploads
    ]

    claim_id = "CLM" + uuid.uuid4().hex[:16].upper()
    claim_dir = paths["claims"] / claim_id

    try:
        claim_dir.mkdir(parents=True, exist_ok=False)

        for safe_name, file_bytes in prepared_files:
            (claim_dir / safe_name).write_bytes(file_bytes)

        progress_bar = st.progress(0.0, text="Preparing claim documents...")
        progress_text = st.empty()

        def update_progress(current, total, message):
            fraction = current / total if total else 0.0
            progress_bar.progress(
                min(max(fraction, 0.0), 1.0),
                text=message,
            )
            progress_text.caption(message)

        with st.spinner("Running the actual claim ingestion and evaluation pipeline..."):
            claim = ingest_claim(
                claim_dir,
                paths["processed"],
                progress_callback=update_progress,
            )

            claim["policy_number"] = policy_number.strip()
            claim["hospital_name"] = hospital_name.strip() or None
            network_value = (
                True if network_label == "In network (verified)"
                else False if network_label == "Non-network (verified)"
                else None
            )
            claim["network"] = network_value

            claim_path = paths["processed"] / f"{claim_id}.json"
            claim_path.write_text(
                json.dumps(claim, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            if network_value is None:
                # Retrieve policy details, but never guess network status or
                # run adjudication with an assumed boolean.
                settings = load_soap_settings()
                if not settings.username or not settings.password:
                    raise RuntimeError(
                        "SOAP credentials are not configured for policy lookup."
                    )

                with StarrSOAPClient(settings) as client:
                    policy = client.get_policy(policy_number.strip())

                if str(policy.get("policy_number", "")).strip() != policy_number.strip():
                    raise RuntimeError(
                        "GetPolicy returned a policy number that does not match the request."
                    )

                (paths["processed"] / f"{claim_id}_policy.json").write_text(
                    json.dumps(policy, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                (paths["processed"] / f"{claim_id}_network.json").write_text(
                    json.dumps(
                        {
                            "network": None,
                            "source": "awaiting_hospital_network_verification",
                            "hospital_name": claim.get("hospital_name"),
                        },
                        indent=2,
                    ) + "\n",
                    encoding="utf-8",
                )

                st.warning(
                    f"OCR and GetPolicy completed for {claim_id}. "
                    "Adjudication is on hold until the exact hospital branch's "
                    "network status is verified. Open the claim below to complete review."
                )

            else:
                result = process_eval_claim(
                    claim,
                    policy_number=policy_number.strip(),
                    network=network_value,
                    processed_dir=paths["processed"],
                )

                st.success(
                    f"Claim {claim_id} processed. "
                    f"Machine decision: {str(result.get('decision', 'query')).upper()} ? "
                    f"Estimated payable: {money(result.get('payable_amount'))}"
                )

                flags = result.get("fraud_flags") or []
                if flags:
                    st.warning("Fraud/quality signals: " + ", ".join(flags))
                else:
                    st.info("No configured fraud/quality flags were returned.")

    except Exception as exc:
        logger.exception(
            "Claim processing failed for claim %s", claim_id
        )
        if public_cloud_mode:
            st.error(
                f"Claim processing failed for reference {claim_id}. "
                "Please retry with sanitized competition test documents "
                "or contact the competition administrator."
            )
        else:
            st.error(
                f"Claim processing failed: {type(exc).__name__}: {exc}"
            )
