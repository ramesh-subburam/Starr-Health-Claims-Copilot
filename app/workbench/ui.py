from __future__ import annotations

import os
import sys
import json
import uuid
from pathlib import Path

# Make the repository root importable even when Streamlit launches this file
# with app/workbench as the script directory.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
project_root_str = str(PROJECT_ROOT)
if project_root_str not in sys.path:
    sys.path.insert(0, project_root_str)
os.environ.setdefault("STARR_PROJECT_ROOT", project_root_str)

import streamlit as st
import pymupdf
from app.adjudication.engine import adjudicate_claim
from app.api.eval_pipeline import process_eval_claim
from app.workbench.cloud_upload import render_claim_upload

from app.workbench.service import (
    build_queue_rows,
    get_current_decision,
    list_audit_events,
    load_claim_artifacts,
    project_paths,
    record_officer_action,
    resolve_source_path,
    turnaround_metrics,
)

from app.integration.config import load_soap_settings
from app.integration.soap_client import StarrSOAPClient
from app.workbench.core_submission import (
    SubmissionError,
    SubmissionStateError,
    get_submission_record,
    prepare_core_submission,
    reconcile_core_submission,
    submit_prepared_core_decision,
)

st.set_page_config(page_title="Starr Claims Officer Workbench", page_icon="🛡️", layout="wide")
PUBLIC_CLOUD_MODE = os.getenv("STARR_PUBLIC_CLOUD_MODE", "false").strip().lower() in {"1", "true", "yes", "on"}

WORKSPACE_ID = None
if PUBLIC_CLOUD_MODE:
    if "starr_workspace_id" not in st.session_state:
        st.session_state["starr_workspace_id"] = str(uuid.uuid4())
    WORKSPACE_ID = st.session_state["starr_workspace_id"]

PATHS = project_paths(workspace_id=WORKSPACE_ID)

for folder in (PATHS["processed"], PATHS["claims"], PATHS["audit_db"].parent):
    folder.mkdir(parents=True, exist_ok=True)

OFFICER_ID = (
    f"public-session-{WORKSPACE_ID[:12]}"
    if PUBLIC_CLOUD_MODE
    else os.getenv("STARR_OFFICER_ID", "local-officer")
)


def money(value) -> str:
    try:
        return f"₹{float(value or 0):,.2f}"
    except (TypeError, ValueError):
        return "—"


def field_value(fields: dict, key: str):
    raw = fields.get(key)
    return raw.get("value") if isinstance(raw, dict) else raw


def show_source_preview(path: Path, page_number: int = 1):
    """Render the exact source page (PDF page or image) for evidence review."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            with pymupdf.open(path) as document:
                index = max(0, int(page_number or 1) - 1)
                if index >= len(document):
                    st.warning(f"Source page {page_number} is outside this PDF (pages: {len(document)}).")
                    return
                page = document.load_page(index)
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
                st.image(pixmap.tobytes("png"), caption=f"{path.name} · page {index + 1}", use_container_width=True)
        except Exception as exc:
            st.warning(f"Could not render source page: {exc}")
    elif suffix in {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}:
        st.image(str(path), caption=f"{path.name} · page {page_number}", use_container_width=True)


def show_evidence(label: str, value, evidence: dict | None, claims_dir: Path, claim_id: str):
    evidence = evidence or {}
    source = evidence.get("source_file", "Source not recorded")
    page_no = evidence.get("page_number", "?")
    matched = evidence.get("matched_text", "")
    st.markdown(f"**{label}:** {value if value not in (None, '') else 'Not extracted'}")
    st.caption(f"Evidence: {source} · page {page_no}" + (f" · matched: {matched}" if matched else ""))
    # The source page is traceable by filename and page. Offer the original source file when present.
    page = {"source_file": source}
    path = resolve_source_path(claims_dir, claim_id, page)
    if path:
        show_source_preview(path, int(page_no) if str(page_no).isdigit() else 1)
        mime = "application/pdf" if path.suffix.lower() == ".pdf" else "image/jpeg"
        st.download_button(
            label=f"Download source: {path.name}",
            data=path.read_bytes(),
            file_name=path.name,
            mime=mime,
            key=f"src_{claim_id}_{label}_{path.name}",
        )
    else:
        st.caption("Original file is not present in the configured claim folder.")


st.title("Starr Health · Claims Officer Workbench")
st.caption("Human-reviewed claims processing. Automated decisions and fraud signals are advisory until an officer confirms them.")


render_claim_upload(PATHS, PUBLIC_CLOUD_MODE, money)
st.divider()

metrics = turnaround_metrics(PATHS["processed"], PATHS["jobs_db"], PATHS["audit_db"])
c1, c2, c3, c4 = st.columns(4)
c1.metric("Claims known", metrics["claims_known"])
c2.metric("Ingestion completed", metrics["ingestion_completed"])
c3.metric("Officer decisions", metrics["officer_decisions"])
c4.metric("Median ingestion", f"{metrics['median_ingestion_seconds']:.1f}s" if metrics["median_ingestion_seconds"] is not None else "—")

queue = build_queue_rows(PATHS["processed"], PATHS["jobs_db"], PATHS["audit_db"])
if not queue:
    st.info("No processed claim JSON files found yet. Process a claim through Stage 3 first.")
    st.stop()

st.subheader("Claims queue")
filter_value = st.selectbox("Queue filter", ["All", "Needs officer review", "Pending decision", "Officer decided", "Fraud signals"])
filtered = queue
if filter_value == "Needs officer review":
    filtered = [r for r in queue if r["review_required"]]
elif filter_value == "Pending decision":
    filtered = [r for r in queue if r["adjudication_decision"] != "pending" and not r["officer_decision"]]
elif filter_value == "Officer decided":
    filtered = [r for r in queue if r["officer_decision"]]
elif filter_value == "Fraud signals":
    filtered = [r for r in queue if r["fraud_flags"]]

st.dataframe(
    [{
        "Claim": r["claim_id"], "Patient": r["patient_name"], "Admission": r["admission_date"],
        "Claim type": r["claim_type"],
        "Billed": money(r["total_billed"]), "Ingestion": r["ingestion_status"],
        "Machine decision": r["adjudication_decision"], "Machine payable": money(r["payable_amount"]),
        "Fraud flags": ", ".join(r["fraud_flags"]) or "None",
        "Officer decision": r["officer_decision"] or "Pending",
    } for r in filtered], use_container_width=True, hide_index=True
)

claim_ids = [r["claim_id"] for r in filtered]
if not claim_ids:
    st.info("No claims match this filter.")
    st.stop()
openable_ids = [cid for cid in claim_ids if (PATHS["processed"] / f"{cid}.json").is_file()]
if not openable_ids:
    st.info("Claims are in the ingestion queue, but no processed claim JSON is ready to open yet.")
    st.stop()
selected_id = st.selectbox("Open processed claim", openable_ids)
try:
    artifacts = load_claim_artifacts(PATHS["processed"], selected_id)
except FileNotFoundError as exc:
    st.error(str(exc))
    st.stop()
claim = artifacts["claim"]
policy = artifacts["policy"] or {}
adj = artifacts["adjudication"] or {}
fraud = artifacts["fraud"] or {}
fields = claim.get("fields") or {}
current = get_current_decision(PATHS["audit_db"], selected_id)


def _hospital_name_from_bill(claim_data: dict) -> str | None:
    for page in claim_data.get("pages", []) or []:
        if str(page.get("document_type", "")).lower() != "bill":
            continue
        for line in str(page.get("text", "")).splitlines():
            candidate = " ".join(line.split()).strip(" :-")
            if candidate and any(token in candidate.lower() for token in ("hospital", "clinic", "medical centre", "medical center")):
                return candidate[:160]
    return None


network_path = PATHS["processed"] / f"{selected_id}_network.json"
network_meta = {}
if network_path.is_file():
    try:
        network_meta = json.loads(network_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        network_meta = {}
network_value = network_meta.get("network")
if not isinstance(network_value, bool):
    network_value = claim.get("network") if isinstance(claim.get("network"), bool) else None
if not isinstance(network_value, bool):
    candidate = (fields.get("network") or {})
    if isinstance(candidate, dict):
        candidate = candidate.get("value")
    network_value = candidate if isinstance(candidate, bool) else None

hospital_name = claim.get("hospital_name") or _hospital_name_from_bill(claim)
hospital_name_input = st.text_input(
    "Hospital name and exact branch",
    value=str(hospital_name or ""),
    key=f"hospital_name_{selected_id}",
    help="Confirm the exact branch shown on the bill. The directory match uses the exact name.",
)
hospital_name = hospital_name_input.strip() or None
if not isinstance(network_value, bool) and hospital_name:
    directory_path = PATHS["root"] / "data" / "hospital_network.json"
    if directory_path.is_file():
        try:
            directory = json.loads(directory_path.read_text(encoding="utf-8"))
            normalized_hospital = " ".join(hospital_name.lower().split())
            for registered_name, registered_network in directory.items():
                if " ".join(str(registered_name).lower().split()) == normalized_hospital and isinstance(registered_network, bool):
                    network_value = registered_network
                    network_meta = {"network": registered_network, "source": "hospital_network_directory"}
                    break
        except (OSError, json.JSONDecodeError, AttributeError):
            st.warning("Hospital network directory could not be read; officer confirmation is required.")

st.subheader("Hospital network status")
st.write(f"**Hospital branch for network verification:** {hospital_name or 'Not provided'}")
network_options = ["Unknown", "In network", "Non-network"]
network_index = 0 if network_value is None else (1 if network_value else 2)
selected_network_label = st.selectbox(
    "Network status (use hospital-directory data when available; officer must resolve Unknown)",
    network_options,
    index=network_index,
    key=f"network_status_{selected_id}",
)
if current:
    st.caption("A final officer decision already exists. Network changes are locked to preserve the decision/audit history.")
else:
    if st.button("Save verified status and run full evaluation", key=f"save_network_{selected_id}"):
        if selected_network_label == "Unknown":
            st.error("Hospital network status is Unknown. Verify the exact branch before adjudication.")
        elif not policy:
            st.error("Policy details are not available. Retrieve GetPolicy before adjudication.")
        else:
            network_bool = selected_network_label == "In network"
            policy_number = str(
                claim.get("policy_number") or policy.get("policy_number") or ""
            ).strip()

            if not policy_number:
                st.error("The claim does not contain a policy number. Retrieve GetPolicy before evaluation.")
            else:
                claim["network"] = network_bool
                claim["hospital_name"] = hospital_name

                try:
                    result = process_eval_claim(
                        claim,
                        policy_number=policy_number,
                        network=network_bool,
                        processed_dir=PATHS["processed"],
                    )
                except Exception as exc:
                    st.error(
                        f"Full claim evaluation failed: {type(exc).__name__}: {exc}. "
                        "The network status has not been marked as successfully evaluated."
                    )
                else:
                    directory_verified = (
                        network_meta.get("source") == "hospital_network_directory"
                        and network_meta.get("network") == network_bool
                    )
                    verification_source = (
                        "hospital_network_directory"
                        if directory_verified
                        else "manual_verification_in_workbench"
                    )

                    network_path.write_text(
                        json.dumps(
                            {
                                "network": network_bool,
                                "source": verification_source,
                                "hospital_name": hospital_name,
                            },
                            indent=2,
                        ) + "\n",
                        encoding="utf-8",
                    )

                    st.success(
                        f"Network status saved and full evaluation completed. "
                        f"Machine decision: {str(result.get('decision', 'query')).upper()} ? "
                        f"Estimated payable: {money(result.get('payable_amount'))}"
                    )

                    flags = result.get("fraud_flags") or []
                    if flags:
                        st.warning("Fraud/quality signals: " + ", ".join(flags))
                    else:
                        st.info("No configured fraud/quality flags were returned.")

                    st.rerun()

st.divider()
st.header(f"Claim {selected_id}")
left, right = st.columns([1.3, 1])
with left:
    st.subheader("Claim and member details")
    detail_cols = st.columns(2)
    detail_cols[0].write(f"**Patient:** {field_value(fields, 'patient_name') or 'Unknown'}")
    detail_cols[1].write(f"**Policy number:** {policy.get('policy_number') or 'Not retrieved'}")
    detail_cols[0].write(f"**Admission:** {field_value(fields, 'admission_date') or '—'}")
    detail_cols[1].write(f"**Discharge:** {field_value(fields, 'discharge_date') or '—'}")
    detail_cols[0].write(f"**Diagnosis:** {field_value(fields, 'diagnosis') or '—'}")
    detail_cols[1].write(f"**Plan:** {policy.get('plan') or adj.get('plan') or '—'}")
    detail_cols[0].write(f"**Claim type:** {adj.get('claim_type', 'inpatient')}")
    st.write(f"**Billed:** {money(field_value(fields, 'total_billed'))}")
with right:
    st.subheader("Automated assessment")
    st.metric("Machine decision", str(adj.get("decision", "Not adjudicated")).upper())
    st.metric("Machine payable", money(adj.get("payable_amount")))
    st.write(f"**Ruleset:** {adj.get('ruleset_version', 'Not available')}")
    st.write(f"**Reason:** {adj.get('reason', 'No adjudication result available.')}")
    if adj.get("review_required") or claim.get("review_required") or fraud.get("review_required"):
        st.warning("This claim requires officer review.")
    else:
        st.info("No review flag is currently recorded. Officer confirmation is still required before core submission.")

st.subheader("Extracted fields and source evidence")
field_specs = [
    ("Patient name", "patient_name"), ("Admission date", "admission_date"),
    ("Discharge date", "discharge_date"), ("Diagnosis", "diagnosis"), ("Total billed", "total_billed"),
]
for label, key in field_specs:
    raw = fields.get(key)
    evidence = raw.get("evidence") if isinstance(raw, dict) else None
    value = field_value(fields, key)
    show_evidence(label, value, evidence, PATHS["claims"], selected_id)

with st.expander("Document pages and OCR text", expanded=False):
    for index, page in enumerate(claim.get("pages") or [], start=1):
        title = f"{page.get('document_type', 'other').upper()} · {page.get('source_file')} · page {page.get('page_number', 1)}"
        with st.expander(title, expanded=False):
            st.caption(f"OCR confidence: {page.get('ocr_confidence', 'n/a')}% · method: {page.get('extraction_method', 'unknown')}")
            st.text(page.get("text", "No OCR text stored."))
            source = resolve_source_path(PATHS["claims"], selected_id, page)
            if source:
                show_source_preview(source, int(page.get("page_number", 1) or 1))
                st.download_button(
                    "Download original document", source.read_bytes(), file_name=source.name,
                    mime="application/pdf" if source.suffix.lower() == ".pdf" else "image/jpeg",
                    key=f"pagefile_{selected_id}_{index}",
                )

st.subheader("Bill line items and coverage breakdown")

adjudicated_line_items = adj.get("line_items") or []
source_line_items = adjudicated_line_items or fields.get("line_items") or []

if adjudicated_line_items:
    breakdown_rows = []

    for item in adjudicated_line_items:
        billed_amount = float(item.get("billed_amount", item.get("amount")) or 0)
        allowed_amount = float(
            item.get("allowed_before_sub_limit", billed_amount) or 0
        )
        payable_amount = float(
            item.get("payable_amount", allowed_amount) or 0
        )

        breakdown_rows.append({
            "Bill item": item.get("description", "Unlabelled item"),
            "Billed amount": money(billed_amount),
            "Reduction before co-pay": money(billed_amount - allowed_amount),
            "Allowed before co-pay": money(allowed_amount),
            "Co-pay / later reduction": money(allowed_amount - payable_amount),
            "Final payable": money(payable_amount),
            "Policy clause(s)": ", ".join(item.get("policy_clauses") or []),
            "Adjudication explanation": item.get("reason", "No explanation recorded."),
        })

    st.dataframe(
        breakdown_rows,
        use_container_width=True,
        hide_index=True,
    )

    st.caption(
        "Reduction before co-pay is calculated as billed amount minus the engine's "
        "allowed-before-co-pay amount. Co-pay / later reduction is the difference "
        "between allowed-before-co-pay and final payable. These are display calculations "
        "from the stored adjudication result, not new policy calculations."
    )

elif source_line_items:
    st.info(
        "Adjudication has not completed. The following are OCR-extracted bill items, "
        "not approved or calculated payable amounts."
    )
    st.dataframe(
        [{
            "Bill item": item.get("description", "Unlabelled item"),
            "Extracted amount": money(item.get("amount")),
        } for item in source_line_items],
        use_container_width=True,
        hide_index=True,
    )
else:
    st.info("No itemised bill lines are available.")

for index, item in enumerate(source_line_items, start=1):
    evidence = item.get("evidence")
    if evidence:
        with st.expander(f"Evidence for line {index}: {item.get('description', 'item')}"):
            st.caption(
                f"{evidence.get('source_file')} ? page {evidence.get('page_number', '?')} "
                f"? {evidence.get('matched_text', '')}"
            )
            source = resolve_source_path(PATHS["claims"], selected_id, evidence)
            if source:
                show_source_preview(
                    source,
                    int(evidence.get("page_number", 1) or 1),
                )
                st.download_button(
                    "Download bill source",
                    source.read_bytes(),
                    file_name=source.name,
                    key=f"line_src_{selected_id}_{index}",
                )

st.subheader("Policy deductions and citations")

deductions = adj.get("deductions") or []

# Explain the policy's Clause 6.1 rule independently of the aggregate
# deduction row. M7 network co-pay, when applicable, remains itemised below.
plan_name = str(adj.get("plan") or "").strip().casefold()
age_at_admission = adj.get("age_at_admission")

if plan_name == "starr smart health":
    if age_at_admission is None:
        st.warning(
            "Smart Health Clause 6.1: Age at admission could not be verified. "
            "The age-based co-payment requires review."
        )
    elif int(age_at_admission) >= 61:
        st.info(
            f"Smart Health Clause 6.1: A 10% co-payment applies because the "
            f"insured was {int(age_at_admission)} at admission (61 or above). "
            "It is calculated after all other deductions and sub-limits. "
            "See the aggregate co-payment amount below."
        )
    else:
        st.info(
            f"Smart Health Clause 6.1: No age-based co-payment applies because "
            f"the insured was {int(age_at_admission)} at admission (under 61). "
            "Any separate M7 non-network co-payment, if applicable, is shown below."
        )

elif plan_name == "starr senior care":
    st.info(
        "Senior Care Clause 6.1: A 20% co-payment applies to every admissible "
        "claim, after all other deductions and sub-limits. "
        "Any applicable M7 network component is itemised below."
    )

elif plan_name == "starr family floater":
    st.info(
        "Family Floater Clause 6.1: No co-payment applies under this policy clause. "
        "Any separate M7 non-network co-payment, if applicable, is shown below."
    )

if deductions:
    deduction_type_labels = {
        "non_payable": "Non-payable bill item",
        "policy_exclusion": "Policy exclusion",
        "room_rent_proportionate_deduction": "Room-rent / proportionate deduction",
        "cataract_sub_limit": "Cataract sub-limit",
        "sum_insured_limit": "Sum-insured limit",
        "age_copay": "Age-based co-payment",
        "combined_copay": "Combined co-payment",
        "initial_waiting_period": "Initial waiting-period exclusion",
        "specific_waiting_period": "Specific waiting-period exclusion",
    }

    deduction_rows = []

    for item in deductions:
        deduction_type = str(item.get("type", "other"))
        amount = item.get("amount")
        if amount is None:
            amount = item.get("cap_amount")

        details = []
        detail_labels = (
            ("description", "Bill item / exclusion"),
            ("room_type", "Room type"),
            ("actual_room_rate_per_day", "Actual room rate per day"),
            ("allowed_room_rate_per_day", "Allowed room rate per day"),
            ("ratio", "Proportionate ratio"),
            ("rate", "Co-pay rate"),
            ("age_copay_rate", "Age-based rate"),
            ("non_network_copay_rate", "Non-network rate"),
            ("requested_combined_rate", "Requested combined rate"),
            ("applied_combined_rate", "Applied combined rate"),
            ("cap_rate", "Co-pay cap"),
            ("date_basis", "Date basis"),
        )

        for key, label in detail_labels:
            if item.get(key) is not None:
                value = item[key]
                if key.endswith("_rate") or key in {
                    "rate", "ratio", "requested_combined_rate",
                    "applied_combined_rate", "cap_rate"
                }:
                    try:
                        value = f"{float(value) * 100:.2f}%"
                    except (TypeError, ValueError):
                        pass
                elif key in {
                    "actual_room_rate_per_day",
                    "allowed_room_rate_per_day",
                }:
                    value = money(value)

                details.append(f"{label}: {value}")

        deduction_rows.append({
            "Deduction category": deduction_type_labels.get(
                deduction_type, deduction_type.replace("_", " ").title()
            ),
            "Description": item.get("description", "?"),
            "Amount / cap": money(amount) if amount is not None else "Allocated across bill lines",
            "Policy clause": item.get("clause", "?"),
            "Calculation details": "; ".join(details) or "See bill-line breakdown and policy citation.",
        })

    st.dataframe(
        deduction_rows,
        use_container_width=True,
        hide_index=True,
    )
else:
    st.info("No deductions recorded, or adjudication has not run.")

# Show Clause 5.1 item-level deductions separately from Clause 5.2 exclusions.
clause_51_items = [
    item for item in deductions
    if item.get("type") == "non_payable" and str(item.get("clause")) == "5.1"
]

if clause_51_items:
    st.subheader("Clause 5.1 ? Non-payable bill items")
    st.dataframe(
        [{
            "Non-payable item": item.get("description", "Unspecified item"),
            "Deducted amount": money(item.get("amount")),
            "Policy clause": "5.1",
        } for item in clause_51_items],
        use_container_width=True,
        hide_index=True,
    )

clause_52_items = [
    item for item in deductions
    if item.get("type") == "policy_exclusion" and str(item.get("clause")) == "5.2"
]

if clause_52_items:
    st.subheader("Clause 5.2 ? Policy exclusions")
    st.warning(
        "The adjudication engine recorded an exclusion under Clause 5.2. "
        "This must be reviewed against the actual policy and supporting evidence."
    )
    st.dataframe(
        [{
            "Exclusion": item.get("description", "Unspecified exclusion"),
            "Affected amount": money(item.get("amount")),
            "Policy clause": "5.2",
        } for item in clause_52_items],
        use_container_width=True,
        hide_index=True,
    )

for clause, excerpt in (adj.get("policy_citations") or {}).items():
    with st.expander(f"Policy clause {clause}"):
        st.write(excerpt)

st.subheader("Fraud and quality signals")
flags = fraud.get("fraud_flags") or []
if flags:
    st.warning("Review signals: " + ", ".join(flags))
    st.json(fraud.get("reasons") or {})
else:
    st.success("No configured fraud signals detected.")
st.caption(fraud.get("disclaimer", "Fraud signals are not findings and do not independently justify rejection."))

st.subheader("Session review (not authenticated)" if PUBLIC_CLOUD_MODE else "Officer decision")
if PUBLIC_CLOUD_MODE:
    st.warning("This public session has no officer authentication or role-based access control. Review actions are temporary session records, not official claim decisions.")
if current:
    st.info(f"Current officer decision: {current['decision'].upper()} · {money(current['payable_amount'])} · {current['officer_id']} · {current['updated_at']}")
else:
    st.info("No officer decision recorded yet.")

machine_decision = str(adj.get("decision", "query"))
machine_payable = float(adj.get("payable_amount") or 0)
total_billed = float(field_value(fields, "total_billed") or adj.get("total_billed") or 0)
action = st.radio("Action", ["Confirm recommendation", "Override decision", "Send query"], horizontal=True, key=f"action_{selected_id}")
with st.form(f"officer_form_{selected_id}"):
    officer_decision = machine_decision
    officer_payable = machine_payable
    if action == "Override decision":
        officer_decision = st.selectbox("Final decision", ["approve", "partial", "reject", "query"], index=1)
        officer_payable = st.number_input("Final payable amount (INR)", min_value=0.0, max_value=max(total_billed, machine_payable, 0.0), value=min(machine_payable, max(total_billed, machine_payable, 0.0)), step=100.0)
    elif action == "Send query":
        officer_decision = "query"
        officer_payable = st.number_input("Provisional payable amount (INR)", min_value=0.0, max_value=max(total_billed, machine_payable, 0.0), value=machine_payable, step=100.0)
    reason = st.text_area("Officer reason / remarks (required)", placeholder="Explain why you confirmed, overrode, or queried this claim.")
    submitted = st.form_submit_button("Save officer action", type="primary")
    if submitted:
        action_key = {"Confirm recommendation": "confirm", "Override decision": "override", "Send query": "query"}[action]
        try:
            saved = record_officer_action(
                PATHS["audit_db"], claim_id=selected_id, action=action_key,
                machine_result=adj or {"decision": "query", "payable_amount": 0, "total_billed": total_billed},
                officer_decision=None if action_key == "confirm" else officer_decision,
                officer_payable=None if action_key == "confirm" else officer_payable,
                reason=reason, officer_id=OFFICER_ID,
            )
            st.success(f"Saved officer action {saved['event_id']}. This is recorded locally; it has NOT been submitted to the SOAP core.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))


if not PUBLIC_CLOUD_MODE:
    st.subheader("SOAP core integration")
    st.caption(
        "Core submission is separate from local officer approval. "
        "Only the saved officer decision is eligible for submission."
    )
    st.warning(
        "Pilot security limitation: the current officer ID is configuration-based, "
        "not authenticated role-based access control. Keep this workbench restricted "
        "to the controlled sandbox."
    )

    submission = get_submission_record(PATHS["audit_db"], selected_id)

    if current is None:
        st.info("Record an officer decision before preparing a core submission.")
    elif str(current.get("decision", "")).lower() == "query":
        st.info("A query decision cannot be submitted to the core.")
    elif submission is None:
        st.write(
            f"Officer-approved decision: **{current['decision'].upper()}** ? "
            f"**{money(current['payable_amount'])}**"
        )
        if st.button(
            "Prepare approved decision",
            key=f"prepare_core_{selected_id}",
        ):
            try:
                prepared = prepare_core_submission(PATHS["audit_db"], selected_id)
                st.success(
                    "Prepared submission. RequestId: " + prepared["request_id"]
                )
                st.rerun()
            except (SubmissionError, ValueError) as exc:
                st.error(str(exc))
    else:
        status = submission["status"]
        st.write(f"**Submission state:** `{status.upper()}`")
        st.write(f"**Decision:** {submission['decision'].upper()}")
        st.write(f"**Approved payable:** {money(submission['payable_amount'])}")
        st.write(f"**RequestId:** `{submission['request_id']}`")

        if submission.get("core_reference"):
            st.write(f"**Core reference:** `{submission['core_reference']}`")
        if submission.get("core_status"):
            st.write(f"**Latest core status:** `{submission['core_status']}`")
        if submission.get("last_error"):
            st.warning(submission["last_error"])

        if status == "prepared":
            st.warning(
                "This decision is prepared but has not been submitted. "
                "Check the claim's existing core status before sending it."
            )
            with st.form(f"core_submit_form_{selected_id}"):
                confirm_core_submission = st.checkbox(
                    "I have reviewed this officer-approved decision and authorize "
                    "its submission to the SOAP sandbox."
                )
                submit_core = st.form_submit_button(
                    "Submit approved decision to core",
                    type="primary",
                )

            if submit_core:
                if not confirm_core_submission:
                    st.error("Explicit confirmation is required.")
                else:
                    settings = load_soap_settings()
                    if not settings.username or not settings.password:
                        st.error(
                            "SOAP credentials are missing. Configure "
                            "STARR_SOAP_USERNAME and STARR_SOAP_PASSWORD."
                        )
                    else:
                        try:
                            with StarrSOAPClient(settings) as client:
                                result = submit_prepared_core_decision(
                                    PATHS["audit_db"], selected_id, client
                                )
                            st.success(
                                f"SOAP response received: {result.get('core_status')}"
                            )
                            st.rerun()
                        except (SubmissionError, ValueError) as exc:
                            st.error(str(exc))
                            st.rerun()
                        except Exception as exc:
                            st.error(
                                f"SOAP submission error: {type(exc).__name__}: {exc}"
                            )
                            st.rerun()

        elif status in {"submitting", "unknown", "accepted", "failed", "mismatch"}:
            st.warning(
                "Do not submit again. Use read-only status reconciliation first."
            )
            if st.button(
                "Reconcile with SOAP core",
                key=f"reconcile_core_{selected_id}",
            ):
                settings = load_soap_settings()
                if not settings.username or not settings.password:
                    st.error("SOAP credentials are missing from the environment.")
                else:
                    try:
                        with StarrSOAPClient(settings) as client:
                            result = reconcile_core_submission(
                                PATHS["audit_db"], selected_id, client
                            )
                        if result["status"] == "reconciled":
                            st.success("Core status and payable amount reconciled.")
                        elif result["status"] == "mismatch":
                            st.error(
                                "Core result differs from the officer-approved decision. "
                                "Manual investigation is required."
                            )
                        else:
                            st.warning(
                                f"Reconciliation result: {result['status']}. "
                                "Do not resubmit automatically."
                            )
                        st.rerun()
                    except Exception as exc:
                        st.error(
                            f"Reconciliation error: {type(exc).__name__}: {exc}"
                        )

        elif status == "reconciled":
            st.success(
                "Core decision reconciled. The core payable matches the "
                "saved officer-approved amount."
            )
        else:
            st.error(
                f"Unhandled submission state: {status}. "
                "Manual review is required."
            )

st.subheader("Session audit history (temporary)" if PUBLIC_CLOUD_MODE else "Immutable audit history")
events = list_audit_events(PATHS["audit_db"], selected_id)
if events:
    st.dataframe([{
        "Time (UTC)": e["created_at"], "Action": e["action"],
        "Machine decision": e["machine_decision"], "Machine payable": money(e["machine_payable"]),
        "Officer decision": e["officer_decision"], "Officer payable": money(e["officer_payable"]),
        "Officer": e["officer_id"], "Reason": e["reason"], "Ruleset": e["ruleset_version"],
        "Event ID": e["event_id"],
    } for e in events], use_container_width=True, hide_index=True)
else:
    st.caption("No officer actions have been recorded for this claim.")

if PUBLIC_CLOUD_MODE:
    st.caption(
        "Public competition instance. Claim documents, processed records and session "
        "review history use temporary per-session storage and are not durable. "
        "This is not a production claims system. SOAP decision submission is disabled."
    )
else:
    st.caption("Stage 7 workbench is a local pilot interface. Decisions are not pushed to Starr's SOAP core from this screen. Core submission should be enabled only after role controls, audit persistence, and end-to-end reconciliation are validated.")
