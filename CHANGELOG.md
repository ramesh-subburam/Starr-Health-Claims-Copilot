# Changelog

## 2026-12-26 – M7 change request shipped

### Changed
- Added admission-date ruleset selection: claims admitted before 2027-01-01 retain `legacy_2026`; claims admitted on/after 2027-01-01 use `starr_2027_m7`.
- Added M7 day-care classification based on discharge-summary `day care`/`day-care` wording or same-date admission and discharge.
- Disabled room-rent capping and proportionate deduction for M7 day-care claims only; retained non-payables, waiting periods, cataract limits, sum-insured limits and co-pay.
- Added 15% non-network co-pay after other deductions, added to applicable age co-pay and capped at 30% total.
- Added `claim_type` to the deterministic adjudication output and to the competition eval-hook result.
- Implemented `POST /api/eval/claims` and its status endpoint using the existing async worker, with policy lookup, adjudication and fraud/quality processing.
- Added hospital-network lookup support in the officer workbench and an officer override path when status is unknown.
- Added eight synthetic M7 regression cases, unit tests, README documentation and machine-readable eval results.

### Why
Starr Health's approved policy-year changes apply by admission date from 1 January 2027. Versioned rules avoid changing the handling of pre-cutoff claims already in the queue. Day-care and network co-pay are deterministic contractual rules and therefore belong in the rules engine, not in an LLM prompt.

### Validation at ship time
- Combined automated suite: 77 passed.
- M7 synthetic regression evaluation: 8/8 passed (100% exact payable match on authored expected values).
- No decision is pushed to the SOAP core by the evaluation hook.

### Deployment date
2026-12-26


## 2026-12-26 – M7.1 test-hook hardening

### Changed
- Disabled `POST /api/eval/claims` by default; it now requires `EVAL_HOOK_ENABLED=true` in the deployment environment.
- Added a regression test proving the endpoint rejects requests without downloading files when disabled.

### Why
- The competition requires the evaluation hook to be enabled through an explicit deployment environment flag, rather than being unintentionally exposed in every deployment.

### Validation
- Updated M7 hook tests cover explicit enablement and disabled-by-default behavior.

## 2026-12-27 - M6 SOAP core integration

### Changed
- Added a persistent SOAP submission registry to the existing workbench audit database.
- Added officer-approval validation before core submission. Query decisions cannot be submitted.
- Persisted a deterministic RequestId and an immutable snapshot of the approved decision before transmission.
- Added explicit preparation, submission and reconciliation operations in the officer workbench.
- Added protection against resubmitting prepared, accepted or ambiguous submissions.
- Added approval-snapshot validation to prevent submission when the officer decision changes after preparation.
- Added handling for ambiguous network outcomes. These are marked unknown and require a read-only core status check before further action.
- Added core-reference, status and payable-amount reconciliation against the saved officer decision.

### Why
The local officer approval and the legacy SOAP core must remain separate, auditable operations. A decision must only reach the core after human approval. Persistent idempotency keys, submission state and independent reconciliation help prevent accidental duplicate or inconsistent decisions.

### Validation
- Full automated test suite: 110 passed, 1 non-blocking deprecation warning.
- Live SOAP sandbox: one officer-approved synthetic claim submitted successfully.
- Core status retrieved independently and matched against the locally approved payable amount.
- Local submission record reached reconciled state with one submission attempt and no recorded integration error.
- Existing officer approval and audit history remained intact.

### Deployment date
2026-12-27

### Known limitation
The current pilot officer identity is configuration-based. Production deployment requires authenticated users, role-based authorization and appropriate access controls before enabling core submission.
