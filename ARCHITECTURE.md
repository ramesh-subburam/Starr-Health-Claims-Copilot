# Architecture — Starr Health Claims Copilot

**Competition:** India AI Open by AccioJob  
**Challenge:** Starr Health Claims Processing

## 1. System Overview

Starr Health Claims Copilot is a human-in-the-loop claims-processing application. It ingests claim documents, extracts structured information, evaluates claims against deterministic policy rules, identifies potential fraud indicators, and provides an officer workbench for reviewing and recording decisions.

## 2. High-Level Architecture

```mermaid
flowchart TD
    A[Claim PDFs and Images] --> B[FastAPI API and Ingestion]
    B --> C[Job Store and Background Worker]
    C --> D[OCR Processing]
    D --> E[Document Classification]
    E --> F[Structured Field Extraction]
    F --> G[Claim Data]
    G --> H[Deterministic Policy Engine]
    G --> I[Fraud Indicator Analysis]
    H --> J[Adjudication Results]
    I --> J
    J --> K[SQLite Persistence]
    J --> L[Streamlit Officer Workbench]
    L --> M[Human Review and Approval]
    M --> N[Audit and Submission Service]
    N --> O[SOAP Client]
    O --> P[Starr Health SOAP Sandbox]
    P --> Q[Core Status Reconciliation]
    Q --> L
```

## 3. Application Components

| Component | Location | Responsibility |
|---|---|---|
| API | `app/api/` | FastAPI endpoints and asynchronous evaluation workflow |
| Ingestion | `app/ingestion/` | OCR, document classification, extraction, job processing |
| Adjudication | `app/adjudication/` | Deterministic policy evaluation and payable calculation |
| Fraud | `app/fraud/` | Potential fraud indicator analysis |
| Integration | `app/integration/` | SOAP client, authentication and core-system communication |
| Workbench | `app/workbench/` | Officer decisions, audit records, submission and reconciliation |
| Evaluations | `evals/` | Gold-set and M7 synthetic evaluation runners |
| Tests | `tests/unit/` | Automated unit and integration tests |

## 4. Document Processing

The ingestion workflow supports PDF and image-based claim documents.

1. Documents are accepted and associated with a claim.
2. OCR extracts text from scanned documents using Tesseract.
3. PDF and image processing components prepare document content.
4. Document classification identifies relevant document types.
5. Field extraction builds structured claim information.
6. Extracted information proceeds to policy evaluation and fraud analysis.

OCR and extraction results can require human verification, particularly for scanned or inconsistent source documents.

## 5. Policy Adjudication

The adjudication engine applies deterministic rules using the available claim and policy information.

It evaluates relevant conditions such as:

- Policy eligibility and coverage periods.
- Waiting periods.
- Room-rent limits.
- Proportionate deductions.
- Non-payable expenses.
- Age-based co-payment.
- Network-related co-payment.
- Policy effective dates.

The M7 policy changes apply to admissions from January 1, 2027, according to the implemented effective-date selection.

The engine produces an adjudication decision and calculated payable amount.

## 6. Fraud Indicator Analysis

The fraud component evaluates available claim data for potential inconsistencies and unusual patterns.

Its output is intended to support officer review. A fraud indicator is not proof of fraudulent activity.

## 7. Officer Workbench and Audit

The Streamlit workbench allows an officer to:

- Review extracted claim information.
- Inspect adjudication calculations.
- Review fraud indicators.
- Record approval or partial approval.
- Add decision remarks.
- Inspect audit history.
- Prepare and explicitly submit a core-system decision.
- Reconcile the result against the core system.

Saving an officer decision and submitting a decision to the SOAP sandbox are separate actions.

## 8. SOAP Integration

The SOAP integration consists of:

- `app/integration/soap_client.py`
- `app/workbench/core_submission.py`

The integration supports authentication, policy retrieval, claim-status retrieval, decision submission, persistent submission tracking, duplicate protection, and reconciliation.

A stable request identifier is used for a prepared decision. Ambiguous submission outcomes require reconciliation rather than blind resubmission.

A successful reconciliation confirms that the sandbox recorded the matching decision and amount. It does not establish payment settlement.

## 9. Persistence

The current implementation uses local SQLite persistence for job processing, workbench audit history, and SOAP submission records.

Claim documents and processing outputs use configurable local directories.

These storage choices are suitable for the current prototype but require additional deployment and resilience planning for production.

## 10. Evaluation

The latest recorded validation includes:

| Validation | Result |
|---|---:|
| Automated tests | 110 passed |
| M7 synthetic scenarios | 8/8 passed |
| Gold-set decision accuracy | 20/20 (100%) |
| Exact gold-set payable matches | 13/20 (65%) |

Decision accuracy and exact payable matching are different evaluation metrics.

## 11. Technology Stack

- Python
- FastAPI
- Streamlit
- Tesseract OCR
- PyMuPDF
- Pillow
- SQLite
- HTTPX
- Pytest
- SOAP 1.1 integration

## 12. Current Scope and Limitations

This is a competition prototype rather than a production-ready insurance platform.

Known areas requiring further work include authenticated users and role-based access control, stronger evidence traceability, production monitoring, resilient storage, backup and recovery, and deployment hardening.

The current policy adjudication is deterministic. The architecture does not claim a production-grade LLM policy interpretation system.
