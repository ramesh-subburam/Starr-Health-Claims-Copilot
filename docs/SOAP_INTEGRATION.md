# Starr Health SOAP Integration

The SOAP integration connects the claims workbench to the Starr Health SOAP 1.1 sandbox.

The integration supports authenticated policy and claim-status queries, explicit submission of officer-approved claim decisions, persistent submission tracking, and reconciliation against the core system.

The implementation is divided into:

- `app/integration/soap_client.py` — SOAP communication, authentication, session management, and response handling.
- `app/workbench/core_submission.py` — submission preparation, validation, persistence, duplicate protection, and reconciliation.
- `app/workbench/service.py` — officer decision and audit persistence.
- `app/workbench/ui.py` — officer-facing submission and reconciliation workflow.

## 1. Configuration

Configure the SOAP connection through the local `.env` file.

```dotenv
STARR_SOAP_URL=<SOAP_SANDBOX_BASE_URL>
STARR_SOAP_USERNAME=<SANDBOX_USERNAME>
STARR_SOAP_PASSWORD=<SANDBOX_PASSWORD>
STARR_SOAP_TIMEOUT_SECONDS=20
STARR_SOAP_MAX_RETRIES=3
```

Do not commit `.env` or expose sandbox credentials in source control, screenshots, or logs.

The adapter appends `/core` to the configured base URL.

It sends SOAP 1.1 XML using:

- `Content-Type: text/xml`
- SOAPAction values based on `http://starrhealth.example/core/v1/{Operation}`

The connection settings are loaded through the integration configuration module.

## 2. Supported Operations

The SOAP client supports:

| Operation | Purpose |
|---|---|
| Login | Authenticate with the sandbox |
| GetPolicy | Retrieve policy and member information |
| GetClaimStatus | Retrieve the current core-system claim status |
| SubmitClaimDecision | Submit an approved claim decision |

The SOAP client is implemented separately from the officer workbench so the communication layer can be tested independently.

## 3. Fetch Policy Information

Policy retrieval is a read-only operation and is useful when checking the fields returned by the core system.

From the project root, run:

```powershell
.\.venv\Scripts\python.exe -m app.integration.cli get-policy --policy-number <POLICY_NUMBER> --output data/processed/policy.json
```

Replace `<POLICY_NUMBER>` with the policy number associated with the claim.

The normalized policy response includes fields used by the adjudication workflow, such as:

- `policy_number`
- `plan`
- `member_name`
- `age`
- `gender`
- `date_of_birth`
- `sum_insured`
- `first_policy_start_date`

The integration validates required policy fields and fails closed when required information is missing.

## 4. Retrieve Core Claim Status

The claim-status operation retrieves the latest status recorded by the core system.

Run:

```powershell
.\.venv\Scripts\python.exe -m app.integration.cli get-status --claim-id <CLAIM_ID>
```

Replace `<CLAIM_ID>` with the relevant claim identifier.

This operation is also used by the reconciliation workflow after a decision has been submitted.

## 5. Session Management

The SOAP client manages authenticated sessions.

Current session-management behavior:

- Authenticates before protected operations.
- Refreshes a session before its five-minute lifetime expires, with a safety margin.
- Refreshes after 25 service calls.
- Handles `SESSION_EXPIRED` by logging in again and retrying the affected operation once.

The session lifetime and call-count thresholds are maintained by the SOAP client.

Passwords and session tokens must not be written to application logs.

## 6. Error Handling and Retry Behavior

The SOAP client handles documented sandbox response conditions.

### SESSION_EXPIRED

When the sandbox reports an expired session, the client refreshes the session and retries the operation once.

### SYSTEM_BUSY

The client uses bounded exponential backoff for the documented `SYSTEM_BUSY` response, subject to the configured retry count.

### SOAP faults

Explicit SOAP faults are surfaced as integration errors so that the calling service can record the failure.

### Transport errors during submission

A transport failure during a decision submission can be ambiguous: the sandbox may have received the request even though the client did not receive a usable response.

The submission service therefore records an ambiguous submission as `unknown` and requires reconciliation.

It does not automatically send the same decision again merely because the client encountered a transport failure.

This prevents unsafe blind retries when the result of the original submission is uncertain.

## 7. Officer Approval and Submission Workflow

Submitting a decision is a separate operation from recording an officer decision.

The workbench requires an officer decision to be saved before a core submission can be prepared.

The submission workflow is:

1. The officer reviews the claim and adjudication result.
2. The officer records an approval or partial approval with remarks.
3. The submission service prepares a submission snapshot.
4. The officer explicitly authorizes and initiates the submission.
5. The service validates that the current officer decision still matches the prepared snapshot.
6. The SOAP client sends the decision to the sandbox.
7. The service persists the submission response.
8. The officer can reconcile the submission against the core-system claim status.

The application does not silently submit every saved officer decision.

## 8. Submission Snapshot Validation

Before submission, the service validates the prepared decision against the current officer approval.

The snapshot contains the relevant decision information, including:

- Claim identifier.
- Decision.
- Payable amount.
- Officer identifier.
- Officer remarks.
- Approval update timestamp.

If the decision or other material approval details change after preparation, the service rejects the stale submission.

A timestamp refresh is permitted only when the decision snapshot is otherwise unchanged, the submission remains in the `prepared` state, and no submission attempt has occurred.

This prevents a previously prepared decision from being submitted after a materially different approval has been recorded.

## 9. Request Identifiers and Duplicate Protection

Each prepared submission receives a deterministic request identifier.

The identifier is generated from the claim identifier, decision, and payable amount.

The same decision details therefore produce a stable identifier.

The submission service persists the identifier and submission state in the local SQLite database.

The service also:

- Prevents normal duplicate submission after acceptance or reconciliation.
- Validates the saved approval before sending a prepared submission.
- Records submission attempts.
- Requires reconciliation when the submission outcome is uncertain.
- Preserves the original request identifier for the prepared submission.

The stable request identifier supports the core system's idempotency mechanism. Local duplicate protection is an additional safeguard; it does not replace the sandbox's own idempotency handling.

## 10. Persistent Submission Records

Submission state is maintained in the `soap_submissions` table.

The record contains information such as:

- Claim identifier.
- Request identifier.
- Decision and payable amount.
- Officer identifier.
- Approval snapshot timestamp.
- Submission status.
- Core-system reference.
- Core-system status.
- Core-system payable amount.
- Last error.
- Number of submission attempts.
- Creation and update timestamps.

The submission record is separate from the officer decision and audit history.

### Submission states

| State | Meaning |
|---|---|
| `prepared` | A submission snapshot has been prepared and is awaiting explicit submission |
| `submitting` | A submission attempt has started |
| `accepted` | The SOAP operation returned an accepted submission response |
| `unknown` | The outcome is uncertain and requires reconciliation |
| `reconciled` | Core-system status and payable amount match the local submission |
| `failed` | An explicit submission failure was recorded |
| `mismatch` | The core-system result does not match the submitted decision |

An `accepted` response is not equivalent to a reconciled decision. Reconciliation is a separate verification step.

## 11. Core-System Reconciliation

After submission, the workbench can query the core system using the claim-status operation.

The reconciliation service compares the returned core status and payable amount with the saved local submission.

Expected behavior:

| Core-system response | Local result |
|---|---|
| Decision status and payable amount match | `reconciled` |
| Decision status or amount does not match | `mismatch` |
| Core system has not recorded the decision yet | Remains available for later reconciliation |
| Core-system query fails | Reconciliation error is reported; no blind resubmission occurs |

The workflow does not assume that a submission has succeeded merely because a request was sent.

A reconciled decision confirms that the sandbox recorded the matching decision and amount. It does not prove that payment has been released or settled.

## 12. Submission Lifecycle

```mermaid
flowchart TD
    A[Officer Reviews Claim] --> B[Save Officer Decision]
    B --> C[Prepare Core Submission]
    C --> D[Validate Approval Snapshot]
    D --> E[Prepared]
    E --> F[Explicit Submit Action]
    F --> G[Submitting]
    G --> H{SOAP Response}
    H -->|Accepted response| I[Accepted]
    H -->|Explicit SOAP fault| J[Failed]
    H -->|Ambiguous transport error| K[Unknown]
    I --> L[Reconcile]
    K --> L
    L --> M[Get Core Claim Status]
    M --> N{Compare Decision and Amount}
    N -->|Match| O[Reconciled]
    N -->|Mismatch| P[Mismatch]
    N -->|Not yet recorded| Q[Retry Reconciliation Later]
```

## 13. Testing

The SOAP client and submission service have automated tests.

### SOAP client tests

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest .\tests\unit\test_soap_client.py -q
```

The SOAP client tests use `httpx.MockTransport` to exercise behavior such as:

- SOAP envelope construction.
- Response normalization.
- Authentication and session handling.
- Session refresh.
- `SESSION_EXPIRED` handling.
- `SYSTEM_BUSY` retries.
- Missing required policy fields.
- SOAP faults.
- Stable request identifiers.

### Submission workflow tests

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest .\tests\unit\test_core_submission.py -q
```

These tests cover submission preparation, approval snapshot validation, persistence, duplicate protection, error handling, and reconciliation behavior.

### Full test suite

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Latest recorded full-suite result:

- 110 tests passed.
- 0 tests failed.
- 1 non-blocking deprecation warning.

Mock-based tests validate application behavior but do not replace a live sandbox integration exercise.

## 14. Live Sandbox Validation

A controlled decision-submission and reconciliation exercise was completed against the Starr SOAP sandbox.

The verified workflow included:

1. Processing a claim and reviewing the extracted bill information.
2. Recording an officer decision through the workbench.
3. Preparing a submission with a stable request identifier.
4. Explicitly submitting the decision once.
5. Retrieving the core-system claim status.
6. Reconciling the core-system decision and payable amount with the local submission record.

The final local submission record reached `reconciled`.

The local record confirmed a matching core-system decision and payable amount, with one submission attempt and no recorded submission error.

This validates a controlled sandbox decision-submission workflow. It does not establish payment settlement or production-system readiness.

## 15. Security and Operational Considerations

- Keep sandbox credentials in the local environment configuration.
- Never commit `.env`, passwords, session tokens, or private claim documents.
- Avoid placing patient information or sensitive claim data in public logs or screenshots.
- Use approved test data for demonstrations.
- Protect the local SQLite database because it contains decision and submission records.
- Review officer authorization and identity controls before any production deployment.
- Do not treat the configured local officer identifier as enterprise authentication or role-based access control.

## 16. Known Limitations

The SOAP integration is a competition prototype.

Known limitations include:

- The current officer identity configuration is not a substitute for authenticated enterprise users and role-based access control.
- Submission records and audit history are persisted locally in SQLite.
- The integration has been exercised against the competition sandbox, not a production insurance core system.
- An ambiguous submission requires reconciliation; it is not automatically resent.
- Production monitoring, secret management, database resilience, and deployment controls require additional implementation.
- A reconciled sandbox decision does not indicate that a payment has been released or settled.

## 17. Related Documentation

- `README.md` — Project overview, setup, architecture, and validation results.
- `README_M7.md` — M7 policy changes and synthetic evaluation.
- `README_GOLD_EVAL.md` — Gold-set evaluation process and metrics.
- `docs/VALIDATION_NOTES.md` — Consolidated testing and validation results.
- `CHANGELOG.md` — Project change history.
