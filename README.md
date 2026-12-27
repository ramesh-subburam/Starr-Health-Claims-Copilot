# Starr Health Claims Copilot

An AI-assisted health insurance claims processing prototype developed as part of the India AI Open by AccioJob competition, addressing the Starr Health claims-processing challenge. The application processes claim documents, extracts structured information using OCR, applies deterministic policy rules, identifies potential fraud indicators, and provides an officer workbench for reviewing and recording claim decisions.

It also includes an integration layer for communicating with the Starr SOAP sandbox and an evaluation hook for asynchronous claim processing.
> 🚀 **Live Demo:** https://starr-health-claims-copilot.streamlit.app/
>
> **Source Code:** https://github.com/ramesh-subburam/Starr-Health-Claims-Copilot
>
> **Competition:** India AI Open by AccioJob
> > **Project status:** Deployed Streamlit Community Cloud application featuring
> multi-document uploads, OCR-based extraction, deterministic policy
> adjudication, fraud and quality indicators, and a human-review workbench.
> Latest local validation: 111 automated tests passed.
> >
> > ## Live Demo and Deployment

The application is deployed using Streamlit Community Cloud.

- **Live URL:** https://starr-health-claims-copilot.streamlit.app/
- **Entrypoint:** `app/workbench/ui.py`
- **OCR dependency:** Tesseract OCR
- **System dependency:** `packages.txt`
- **Python dependencies:** `requirements.txt`

### Upload limits

- Maximum 10 documents per claim.
- Maximum 15 MB per file.
- Maximum 40 MB combined per claim.

### Public demo limitations

- No officer authentication or role-based access control.
- Temporary, isolated per-session storage.
- Public-mode officer decisions are temporary review records, not official claim decisions.
- SOAP decision submission and reconciliation are disabled in public mode.
- Only authorized, sanitized competition documents should be uploaded.
- Do not upload real patient information or production PHI.
---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Architecture](#architecture)
- [Technology Stack](#technology-stack)
- [Claim Processing Workflow](#claim-processing-workflow)
- [Policy Rules](#policy-rules)
- [M7 Policy Changes](#m7-policy-changes)
- [Fraud Indicators](#fraud-indicators)
- [Officer Workbench](#officer-workbench)
- [SOAP Sandbox Integration](#soap-sandbox-integration)
- [Evaluation and Testing](#evaluation-and-testing)
- [Installation](#installation)
- [Running the Application](#running-the-application)
- [Evaluation API](#evaluation-api)
- [Project Structure](#project-structure)
- [Documentation](#documentation)
- [Data Handling and Security](#data-handling-and-security)
- [Known Limitations](#known-limitations)
- [Future Improvements](#future-improvements)

---

## Overview

Health insurance claim processing involves reviewing multiple documents, extracting claim information, checking policy coverage, calculating eligible amounts, identifying potential inconsistencies, and recording decisions.

This project demonstrates an automated claims-processing workflow designed to assist insurance officers.

The application combines:

1. Document ingestion and OCR.
2. Claim document classification.
3. Structured field extraction.
4. Deterministic policy-rule evaluation.
5. Claim amount calculation.
6. Fraud indicator analysis.
7. Officer review and decision recording.
8. SOAP sandbox communication.
9. Evaluation and validation.

The system is designed to support human review rather than replace the claims officer's final responsibility.

---

## Key Features

### 1. Multi-document claim ingestion

- Accepts multiple documents associated with a claim.
- Processes PDF and image-based claim documents.
- Uses OCR to extract text from scanned documents.
- Supports document classification and structured information extraction.
- Maintains processed claim information for subsequent stages.

### 2. Claim information extraction

Extracts relevant information from claim documents, including:

- Patient and policy information.
- Admission and discharge dates.
- Diagnosis information.
- Hospital details.
- Hospital bill amounts.
- Individual bill components.
- Supporting document information.

Extracted values can be reviewed and corrected during the processing workflow.

### 3. Deterministic policy adjudication

The policy engine evaluates claim information against configured policy rules.

It considers relevant factors such as:

- Policy coverage.
- Policy start date.
- Waiting periods.
- Room rent limits.
- Proportionate deductions.
- Non-payable items.
- Age-based co-payment.
- Network-related co-payment.
- Applicable policy changes.

The adjudication output includes the decision and calculated payable amount.

### 4. Fraud indicator analysis

The fraud analysis component evaluates available claim information for potential inconsistencies and unusual patterns.

The results are intended to support further investigation. A fraud indicator is not, by itself, proof of fraud.

### 5. Officer workbench

The Streamlit-based workbench provides an interface for reviewing claims and recording officer decisions.

It supports:

- Claim review.
- Extracted field inspection.
- Adjudication result review.
- Approval and partial approval workflows.
- Officer remarks.
- Decision audit history.
- Separate SOAP submission and reconciliation actions.

### 6. SOAP integration

The integration layer communicates with the Starr SOAP sandbox.

It supports:

- Authentication and session management.
- Policy and claim-status queries.
- Claim decision submission.
- Stable request identifiers.
- Duplicate-submission protection.
- Submission status persistence.
- Reconciliation against the core system.

### 7. Asynchronous evaluation hook

An API hook accepts claim information and document URLs, starts asynchronous processing, and provides a status URL for retrieving the result.

The hook can be explicitly enabled or disabled through configuration.

---

## Architecture

```mermaid
flowchart TD
    A[Claim Documents] --> B[Document Ingestion]
    B --> C[OCR Processing]
    C --> D[Document Classification]
    D --> E[Field Extraction]
    E --> F[Structured Claim Data]
    F --> G[Policy Rule Engine]
    F --> H[Fraud Indicator Analysis]
    G --> I[Adjudication Result]
    H --> I
    I --> J[Officer Workbench]
    J --> K[Officer Review and Decision]
    K --> L[Audit History]
    K --> M[SOAP Submission Service]
    M --> N[Starr SOAP Sandbox]
    N --> O[Core Status Reconciliation]
```

### Main processing stages

| Stage | Responsibility |
|---|---|
| Ingestion | Accept and organize claim documents |
| OCR | Extract readable text from scanned documents |
| Classification | Identify document types |
| Extraction | Build structured claim information |
| Adjudication | Apply policy rules and calculate eligible amounts |
| Fraud analysis | Identify potential inconsistencies |
| Workbench | Present claim information for officer review |
| Audit | Maintain decision and action history |
| Integration | Submit decisions to the SOAP sandbox |
| Reconciliation | Verify the recorded decision against core status |

---

## Technology Stack

| Component | Technology |
|---|---|
| Programming language | Python |
| API framework | FastAPI |
| Officer interface | Streamlit |
| OCR | Tesseract OCR |
| PDF processing | PyMuPDF |
| Image processing | Pillow |
| HTTP communication | HTTPX |
| SOAP integration | Python SOAP integration layer |
| Data persistence | SQLite |
| Testing | Pytest |
| Configuration | Environment variables and python-dotenv |

---

## Claim Processing Workflow

The application follows a staged processing workflow.

### Step 1: Document ingestion

Claim documents are collected and associated with a claim.

The system accepts PDF and image documents and prepares them for processing.

### Step 2: OCR processing

Tesseract OCR extracts text from scanned documents and images.

PDF documents are processed using the PDF-processing components.

### Step 3: Document classification

The extracted document content is classified into relevant document categories so that the information can be processed appropriately.

### Step 4: Field extraction

Relevant claim fields are extracted into structured data.

Examples include:

- Policy number.
- Patient information.
- Admission and discharge dates.
- Diagnosis.
- Hospital information.
- Bill totals.
- Individual expense components.

### Step 5: Policy evaluation

The deterministic policy engine evaluates the extracted claim data against the applicable policy rules and effective dates.

### Step 6: Fraud analysis

The fraud analysis component checks available information for potential inconsistencies and generates indicators for review.

### Step 7: Adjudication result

The system produces an adjudication result containing the decision, calculated payable amount, extracted information, and relevant indicators.

### Step 8: Officer review

The officer reviews the result through the Streamlit workbench and records an approval or partial approval with remarks.

### Step 9: Core-system submission

The approved decision can be prepared and submitted to the SOAP sandbox through a separate, explicit action.

### Step 10: Reconciliation

The integration layer queries the core system to verify the recorded decision and payable amount.

---

## Policy Rules

The policy engine uses deterministic rules to calculate eligible claim amounts.

The rules include the following categories:

| Rule category | Purpose |
|---|---|
| Policy eligibility | Check the applicable policy and coverage period |
| Waiting periods | Evaluate applicable waiting-period conditions |
| Room rent limits | Apply the relevant room category and policy limits |
| Proportionate deductions | Apply proportionate reductions where applicable |
| Non-payable items | Exclude expenses not covered by the policy |
| Age-based co-payment | Apply the applicable age-based co-payment |
| Network status | Evaluate network-related co-payment rules |
| Effective dates | Select the correct policy-rule version |

The applicable rule version is selected using the claim's relevant dates and policy conditions.

---

## M7 Policy Changes

M7 introduces policy changes effective for admissions on or after **January 1, 2027**.

### 1. Day-care classification

A claim is treated as day-care when the applicable discharge information identifies day-care treatment or when admission and discharge occur on the same calendar date.

For qualifying day-care claims:

- Room-rent caps are skipped.
- Room-rent-related proportionate deductions are skipped.
- Non-payable items continue to apply.
- Waiting-period rules continue to apply.
- Applicable cataract limits continue to apply.
- Applicable co-payment rules continue to apply.

### 2. Non-network co-payment

A 15% non-network co-payment is introduced.

The non-network co-payment is combined with the applicable age-based co-payment, subject to a maximum combined co-payment of 30%.

### 3. Effective-date handling

The policy engine selects the applicable rules based on the admission date:

| Admission date | Rule version |
|---|---|
| Before January 1, 2027 | Legacy policy rules |
| January 1, 2027 or later | M7 policy rules |

The M7 implementation includes synthetic evaluation scenarios to validate the changed rules.

**M7 synthetic evaluation result:** 8 out of 8 scenarios passed in the latest recorded run.

More information is available in [`README_M7.md`](README_M7.md).

---

## Fraud Indicators

The fraud analysis component provides indicators that can help an officer identify claims requiring additional attention.

Examples of areas that may be reviewed include:

- Inconsistencies between claim information and supporting documents.
- Unusual bill component values.
- Missing or conflicting information.
- Patterns that may require further investigation.

Fraud indicators are intended to assist human review. They do not independently establish fraudulent activity or automatically replace an officer's assessment.

---

## Officer Workbench

The Streamlit workbench provides the interface for reviewing processed claims.

It separates the officer's claim decision from the external core-system submission process.

### Main capabilities

- View claim information and extracted fields.
- Review adjudication calculations.
- Inspect fraud indicators.
- Record approval or partial approval.
- Add officer remarks.
- Maintain decision audit history.
- Prepare a SOAP submission.
- Submit a prepared decision explicitly.
- Reconcile a submission with the core system.

### Submission safety

A claim decision must first be recorded through the officer workflow.

The SOAP integration then uses a prepared submission snapshot. Before submission, the service checks that the current officer decision still matches that snapshot.

The workbench does not silently submit every officer decision to the core system.

---

## SOAP Sandbox Integration

The SOAP integration is implemented in:

- `app/integration/soap_client.py`
- `app/workbench/core_submission.py`

The integration supports communication with the Starr SOAP sandbox.

### Supported operations

- Authentication.
- Policy retrieval.
- Claim-status retrieval.
- Claim decision submission.
- Submission reconciliation.

### Session management

The SOAP client manages session validity using configured time and request-count limits.

The implementation refreshes the session when its configured lifetime or call threshold is reached.

It also handles the sandbox's session-expiration response by refreshing the session and retrying the affected operation once.

### Retry and error handling

The client handles the documented `SYSTEM_BUSY` response using bounded exponential backoff.

Submission transport failures are handled cautiously.

If a submission may have reached the core system but the client cannot establish the response, the local submission is marked as unknown and requires reconciliation rather than an automatic blind resubmission.

### Idempotency and duplicate protection

The submission service generates a stable request identifier from the claim decision details.

It persists the submission state locally and prevents an already accepted or reconciled submission from being submitted again through the normal workflow.

### Submission lifecycle

```mermaid
flowchart TD
    A[Officer Decision Saved] --> B[Prepare Submission]
    B --> C[Validate Decision Snapshot]
    C --> D[Prepared]
    D --> E[Explicit Submit Action]
    E --> F[Submitting]
    F --> G{Response}
    G -->|Accepted| H[Accepted]
    G -->|Explicit SOAP Fault| I[Failed]
    G -->|Ambiguous Transport Error| J[Unknown]
    H --> K[Reconcile with Core]
    J --> K
    K --> L{Core Status and Amount}
    L -->|Match| M[Reconciled]
    L -->|Mismatch| N[Mismatch]
```

### Verified sandbox exercise

A controlled sandbox submission was completed successfully.

The verified workflow included:

1. Reviewing and correcting the claim's structured bill extraction.
2. Recording an officer decision.
3. Preparing a submission using a stable request identifier.
4. Submitting the decision once to the SOAP sandbox.
5. Retrieving the core-system status.
6. Reconciling the recorded decision and payable amount.

The local submission record reached the `reconciled` state after the core system reported a matching decision and amount.

The verified sandbox exercise recorded a decision; it does **not** establish that a payment was made or settled.

More information is available in [`docs/SOAP_INTEGRATION.md`](docs/SOAP_INTEGRATION.md).

---

## Evaluation and Testing

The project includes unit tests, M7-specific synthetic scenarios, and a separate gold-set evaluation workflow.

### Automated tests

Latest recorded full test-suite result:

| Metric | Result |
|---|---:|
| Tests passed | 110 |
| Tests failed | 0 |
| Warnings | 1 |

The warning was a Starlette deprecation warning relating to the use of `httpx` with `starlette.testclient`. It did not cause the test run to fail.

Run the test suite with:

```powershell
python -m pytest -q
```

### M7 synthetic evaluation

The M7 synthetic evaluation contains eight scenarios covering the new policy behavior.

Latest recorded result:

| Metric | Result |
|---|---:|
| Scenarios passed | 8 |
| Scenarios failed | 0 |

### Gold-set evaluation

The gold-set evaluation was performed against the provided 20-claim reference set.

Latest recorded results:

| Metric | Result |
|---|---:|
| Decision accuracy | 20/20 (100%) |
| Exact payable matches | 13/20 (65%) |
| Mean absolute payable error | INR 0.1075 |
| Field accuracy | 90/100 (90%) |

Decision accuracy and exact payable matching are separate metrics.

A claim can have the correct decision while its calculated payable amount differs slightly from the reference amount. The gold-set results therefore report both measures.

The gold-set evaluation is separate from the M7 synthetic evaluation and the automated unit-test suite.

See [`README_GOLD_EVAL.md`](README_GOLD_EVAL.md) for the evaluation process and metric definitions.

---

## Installation

### Prerequisites

- Windows, Linux, or macOS.
- Python 3.12 recommended for the current development environment.
- Git, if cloning the repository.
- Tesseract OCR installed and available on the system PATH.
- Access to the Starr SOAP sandbox for integration testing.

### 1. Clone the repository

```powershell
git clone https://github.com/ramesh-subburam/Starr-Health-Claims-Copilot.git
cd Starr-Health-Claims-Copilot
```

If you are already working in the project directory, skip this step.

### 2. Create a virtual environment

```powershell
python -m venv .venv
```

### 3. Activate the environment

For Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

### 4. Upgrade pip

```powershell
python -m pip install --upgrade pip
```

### 5. Install dependencies

```powershell
pip install -r requirements.txt
```

### 6. Verify Tesseract OCR

Install Tesseract OCR separately using the appropriate installer for your operating system.

Verify the installation:

```powershell
tesseract --version
```

If Tesseract is installed but cannot be found, add its installation directory to the system PATH or configure the executable location for the OCR component.

### 7. Configure environment variables

Create a local `.env` file using the available `.env.example` as a reference, if present.

Configure the required sandbox connection settings and other application settings locally.

Do not commit `.env`, sandbox credentials, or other secrets to Git.

The evaluation hook must remain disabled unless explicitly required:

```env
EVAL_HOOK_ENABLED=false
```

Set it to `true` only when intentionally testing the evaluation hook.

---

## Running the Application

### 1. Start the FastAPI application

The application uses FastAPI for its API layer.

A typical development command is:

```powershell
python -m uvicorn app.api.main:app --reload --host 127.0.0.1 --port 8000
```

This command assumes that the FastAPI application instance is exposed as `app` in `app/main.py`. If the entry-point module is located elsewhere in the project, use the corresponding module path.

When available, the FastAPI interactive API documentation can be accessed at:

```text
http://127.0.0.1:8000/docs
```

### 2. Start the Streamlit workbench

Open another PowerShell window, activate the same virtual environment, and run:

```powershell
.\.venv\Scripts\python.exe -m streamlit run .\app\workbench\ui.py
```

Streamlit will display the local workbench URL in the terminal.

### 3. Run the tests

```powershell
python -m pytest -q
```

---

## Evaluation API

The asynchronous evaluation hook is designed to accept a claim identifier, policy number, and document URLs.

The hook must be explicitly enabled with:

```env
EVAL_HOOK_ENABLED=true
```

### Submit a claim for evaluation

**Endpoint**

```http
POST /api/eval/claims
```

**Request body**

```json
{
  "claim_id": "CLAIM001",
  "policy_number": "POLICY001",
  "files": [
    "https://example.com/claim-document-1.pdf",
    "https://example.com/claim-document-2.pdf"
  ],
  "network": true
}
```

The `files` values must be HTTPS URLs accessible to the running application.

The `network` field indicates whether the claim is being evaluated as a network claim.

### Response

The request returns a status URL for tracking the asynchronous processing job.

### Retrieve evaluation status

Use the returned `status_url` to retrieve the job's current status and, when processing is complete, its result.

The completed result includes information such as:

- Processing status.
- Adjudication decision.
- Payable amount.
- Extracted claim fields.
- Fraud indicators.
- Claim type.

The precise response is governed by the API implementation.

---

## Project Structure

The following is a high-level view of the project components:

```text
StarrClaimsCopilot/
│
├── app/
│   ├── integration/
│   │   └── soap_client.py
│   │
│   └── workbench/
│       ├── service.py
│       ├── core_submission.py
│       └── ui.py
│
├── docs/
│   ├── SOAP_INTEGRATION.md
│   └── VALIDATION_NOTES.md
│
├── tests/
│   └── unit/
│       └── test_core_submission.py
│

├── requirements.txt
├── requirements-stage7.txt
├── .gitignore
├── CHANGELOG.md
│
├── README.md
├── README_M7.md
├── README_GOLD_EVAL.md
├── README_STAGE2.md
├── README_STAGE3.md
├── README_STAGE4.md
├── README_STAGE5.md
├── README_STAGE6.md
└── README_STAGE7.md
```

Additional application modules, test files, and local data directories are omitted from this simplified view.

Local claim documents, processed files, databases, evaluation outputs, and environment files should remain outside the public source-controlled repository unless they have been explicitly reviewed and sanitized.

---

## Documentation

Additional documentation is available in the repository:

| Document | Description |
|---|---|
| `README_M7.md` | M7 policy changes and implementation |
| `README_GOLD_EVAL.md` | Gold-set evaluation process and metrics |
| `README_STAGE2.md` | Stage 2 implementation notes |
| `README_STAGE3.md` | Stage 3 implementation notes |
| `README_STAGE4.md` | Stage 4 implementation notes |
| `README_STAGE5.md` | Stage 5 implementation notes |
| `README_STAGE6.md` | Stage 6 implementation notes |
| `README_STAGE7.md` | Stage 7 implementation notes |
| `docs/SOAP_INTEGRATION.md` | SOAP client, submission, and reconciliation |
| `docs/VALIDATION_NOTES.md` | Validation and testing notes |
| `CHANGELOG.md` | Project change history |

---

## Data Handling and Security

This repository is a competition prototype and should be treated accordingly.

Important precautions:

- Do not commit `.env` files or sandbox credentials.
- Do not publish real patient information or identifiable claim documents.
- Keep raw claim documents and processed claim files out of public Git repositories.
- Keep local SQLite databases and temporary files out of source control.
- Do not expose private sandbox URLs, credentials, tokens, or session information in screenshots or logs.
- Use synthetic or explicitly approved test data when sharing examples.
- Review all files before publishing the repository.

The application includes local audit and submission records, but this should not be interpreted as a complete enterprise security or compliance implementation.

---

## Known Limitations

The current implementation is a competition prototype, not a production-ready insurance platform.

Known limitations include:

1. **OCR and extraction accuracy:** Scanned documents, low-quality images, and inconsistent layouts can result in inaccurate or incomplete extracted values. Human review and correction remain important.

2. **Manual correction:** Certain extracted claim values may require officer verification and correction before adjudication.

3. **Policy interpretation:** The adjudication rules are deterministic. This README does not claim that a production-grade LLM-based policy interpretation and clause-grounding system has been implemented.

4. **Fraud analysis:** Fraud indicators support review but are not proof of fraud or a substitute for a dedicated fraud investigation process.

5. **Authentication and authorization:** The current officer identity configuration is not equivalent to enterprise-grade authentication, role-based access control, or independently verified officer identity.

6. **Production deployment:** Docker-based deployment, production orchestration, and a complete on-premises deployment configuration are not established features of the current implementation.

7. **Operational resilience:** Production-grade monitoring, distributed job processing, backup and disaster recovery, and high-availability controls require additional implementation and validation.

8. **Payment settlement:** Recording a decision in the SOAP sandbox does not mean that a claim payment has been released or settled.

---

## Future Improvements

Potential next steps include:

- Improve OCR and structured extraction accuracy across varied document formats.
- Expand policy-rule test coverage and edge-case evaluation.
- Add stronger evidence traceability between extracted fields and source-document locations.
- Introduce authenticated users and role-based access control.
- Add production-grade monitoring and structured logging.
- Improve background job management and operational recovery.
- Add containerized deployment and environment-specific configuration.
- Expand SOAP integration testing for additional failure and recovery scenarios.
- Strengthen data protection, retention, and audit controls.
- Evaluate performance against larger and more diverse claim datasets.

---

## Project Summary

Starr Health Claims Copilot demonstrates an end-to-end prototype for assisted health insurance claim processing.

The implementation brings together OCR-based document processing, structured claim extraction, deterministic policy adjudication, fraud indicators, an officer review workbench, audit records, and SOAP sandbox integration.

The latest recorded validation includes:

- 110 automated tests passed.
- 8/8 M7 synthetic evaluation scenarios passed.
- 20/20 correct decisions in the recorded 20-claim gold-set run.
- One controlled SOAP sandbox decision submission successfully reconciled with the core-system status.

The project focuses on explainable rule-based processing, controlled officer approval, and cautious external-system integration.
