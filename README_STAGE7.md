# Stage 7 — Claims Officer Workbench (M5)

This overlay adds a local Streamlit workbench and an append-only SQLite audit log. It reads Stage 2/3 processed claim JSON, the Stage 4 adjudication JSON, the Stage 5 normalized policy JSON, Stage 6 fraud JSON, and Stage 3's optional `data/jobs.sqlite3` queue database.

## Install

Extract this ZIP into the existing project root and merge `app/` and `tests/`. Keep `.env`, claim files, and existing databases.

Install the additional UI dependency:

```powershell
pip install "streamlit>=1.40,<2.0"
```

## Start the workbench

From `D:\StarrClaimsCopilot`:

```powershell
.
venv\Scripts\Activate.ps1
streamlit run app/workbench/ui.py
```

If your virtual environment is `.venv`, use:

```powershell
.\.venv\Scripts\Activate.ps1
```

Open the local URL printed by Streamlit, normally `http://localhost:8501`.

## Configuration

Optional environment variables:

- `STARR_PROJECT_ROOT`: project root (defaults to current directory)
- `PROCESSED_DIR`: defaults to `data/processed`
- `CLAIMS_DIR`: defaults to `data/raw/starr_claims_v1/claims`
- `JOBS_DB_PATH`: defaults to `data/jobs.sqlite3`
- `WORKBENCH_AUDIT_DB`: defaults to `data/workbench_audit.sqlite3`
- `STARR_OFFICER_ID`: defaults to `local-officer`

## Features

- Claims queue merged from processed claim records and latest ingestion job state.
- Claim view with member/claim fields and source filename/page references.
- Download links for original source files, plus OCR text and confidence by page.
- Bill-line payable breakdown, deductions and policy-clause citations.
- Fraud flags and their non-accusatory disclaimer.
- Confirm, override, or query actions. Every action requires a reason.
- Append-only `audit_events` history plus a latest `officer_decisions` projection.
- Queue metrics including claims known, completed ingestions, officer decisions, and median ingestion time where job timestamps exist.

## Safety and scope

- This local Stage 7 screen records officer decisions locally. It intentionally does **not** submit claims to the SOAP core. SOAP submission should be enabled only after role-based access, audit durability, decision validation, and `GetClaimStatus` reconciliation are integrated and tested.
- Fraud signals are review indicators, not fraud findings, and never automatically reject a claim.
- The SQLite audit log is append-only through this application; production deployment should use a centrally managed database with access controls, backups, retention policies, and tamper-evident logging.
- Source links identify the source filename and page, and the UI provides the original file for download. OCR page images/precise bounding-box highlights are not yet implemented.
- The current UI is a single-officer pilot workbench, not a production multi-tenant or role-controlled system.

## Tests

```powershell
python -m pytest -q
```

The service tests cover artifacts, safe source resolution, queue aggregation, officer confirmation, override logging, mandatory reasons, and decision/payable consistency. The UI itself should also be smoke-tested in the local browser.
