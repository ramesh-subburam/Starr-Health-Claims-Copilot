# Starr Health Claims Copilot â€“ M7 Change Request

**M7 implementation date:** 2026-12-26
**Scope:** Admission-date ruleset versioning, day-care classification, non-network co-pay, evaluation test hook, and regression evaluations.

## Install the M7 overlay

1. Stop the API server, ingestion worker and Streamlit workbench.
2. Extract `StarrClaimsCopilot_M7_Change_Request.zip` into the existing `D:\StarrClaimsCopilot` project root and merge/overwrite the listed source files.
3. Keep the existing `.env`, `data/raw`, `data/processed`, `data/jobs.sqlite3` and `data/workbench_audit.sqlite3`. The queue schema change is additive and is created by `init_db()` when the API/worker starts.
4. Run `python -m pytest -q` and `python -m evals.run_m7_evals` from the project root.
5. Restart the API, worker and Streamlit workbench using the existing Stage 3/7 commands.

No new Python package is required beyond the existing Stage 2â€“7 requirements. Do not replace the local `.env` with a package example or upload it to GitHub.

## What changed

### Admission-date ruleset selection

The deterministic adjudication engine selects the policy ruleset using the claim's **admission date**:

- Admission before `2027-01-01`: `legacy_2026` rules. Network co-pay is not applied; the legacy room-rent and proportionate-deduction rules remain unchanged.
- Admission on or after `2027-01-01`: `starr_2027_m7` rules.

A job's upload time or queue time does not determine the ruleset. Therefore a claim that was already waiting in the queue still receives the correct rules when it is adjudicated: the admission date controls. Existing officer audit records are not modified by this code change.

### Day-care classification

For M7 admissions, the engine returns `claim_type` as `daycare` when either:

1. A page classified as a discharge summary (or whose text identifies it as a discharge summary) contains `day care` or `day-care`; or
2. Admission and discharge dates are the same calendar date.

Otherwise it returns `inpatient`. Day-care claims skip both room-rent capping and the related proportionate deduction. Non-payables, 30-day and 24-month waiting periods, cataract sub-limits, sum-insured limits and co-pay still run.

The engine does not infer day-care from diagnosis or procedure names alone.

### Non-network co-pay

For M7 claims only:

- `network=true`: no additional network co-pay.
- `network=false`: add 15% to the plan's age-based co-pay.
- Apply the combined co-pay after non-payables, room-rent rules (where applicable), cataract sub-limits and sum-insured cap.
- Cap the combined rate at 30%.

Examples on an admissible amount of â‚¹50,000:

- Senior Care + non-network: requested 20% + 15% = 35%; applied 30%; payable â‚¹35,000.
- Smart Health age 61+ + non-network: 10% + 15% = 25%; payable â‚¹37,500.
- Family Floater + non-network: 0% + 15% = 15%; payable â‚¹42,500.

If an M7 claim has unknown network status, adjudication returns `query` and requires officer input. The workbench can use `data/hospital_network.json` (hospital name to boolean map) where an authoritative hospital directory is available. When no directory match or incoming network value exists, the officer must select In network or Non-network before recalculation. Network changes are locked after an officer decision to preserve the decision/audit chain.

## Test hook

The competition test hook is disabled by default. Enable it explicitly in the API deployment environment by setting `EVAL_HOOK_ENABLED=true`. This prevents the public evaluation-download endpoint from being exposed unintentionally. The existing worker processes queued evaluation jobs. The hook downloads the provided HTTPS file URLs, queues the claim, then runs OCR, policy retrieval from the SOAP core, deterministic adjudication, and fraud/quality analysis.

Add this setting to the deployment `.env` (do not commit `.env`):

```text
EVAL_HOOK_ENABLED=true
```

For local development, keep it unset or set it to `false` unless you are actively testing the competition hook.

Request:

```http
POST /api/eval/claims
Content-Type: application/json

{
  "claim_id": "CLM901",
  "policy_number": "POLICY901",
  "files": ["https://files.example/claim-bill.pdf", "https://files.example/discharge.jpg"],
  "network": false
}
```

The POST response remains exactly:

```json
{"status_url":"/api/eval/claims/<job-id>"}
```

Poll the returned URL. While running, the status response is `{"status":"queued|processing","result":null}`. When ready, `result` contains the existing result fields plus `claim_type`:

```json
{
  "status": "ready",
  "result": {
    "decision": "partial",
    "payable_amount": 35000.0,
    "fields": {
      "patient_name": "Example Patient",
      "admission_date": "2027-01-02",
      "discharge_date": "2027-01-03",
      "diagnosis": "Example diagnosis",
      "total_billed": 50000
    },
    "fraud_flags": [],
    "claim_type": "inpatient"
  }
}
```

The hook's result object has exactly these five keys: `decision`, `payable_amount`, `fields`, `fraud_flags`, and the new `claim_type`. It does not submit a decision to the SOAP core.

The endpoint accepts HTTPS URLs only and enforces the configured per-file upload limit. SOAP credentials must be present in `.env` for the worker to retrieve policy details:

```text
STARR_SOAP_URL=https://d1zpa9eaxy19y4.cloudfront.net
STARR_SOAP_USERNAME=sandbox
STARR_SOAP_PASSWORD=YOUR_SANDBOX_PASSWORD
```

## Evals

Run:

```powershell
python -m pytest -q
python -m evals.run_m7_evals
```

The M7 synthetic evaluation uses eight cases authored for this change request. The `before` column replays the same synthetic line items under the legacy 2026 inpatient rules; `after` runs the admission-date-versioned engine. These are controlled rule regression cases, **not** the hidden competition claims and not the 20-claim gold set.

| Synthetic case | Before: legacy 2026 | After: M7/versioned | Key behavior |
|---|---:|---:|---|
| Day-care room-rent waiver | â‚¹27,500 | â‚¹35,000 | Day-care skips room cap and proportionate deduction |
| Senior non-network | â‚¹40,000 | â‚¹35,000 | 35% requested co-pay capped at 30% |
| Day-care + non-network Senior | â‚¹25,000 | â‚¹35,000 | Both changes apply together |
| Smart age 61+ non-network | â‚¹45,000 | â‚¹37,500 | 25% combined co-pay |
| Family Floater non-network | â‚¹50,000 | â‚¹42,500 | 15% network co-pay |
| Senior in-network | â‚¹40,000 | â‚¹40,000 | No additional network co-pay |
| Admission 2026-12-31, non-network | â‚¹40,000 | â‚¹40,000 | Legacy behavior preserved before cutoff |
| Explicit discharge-summary day-care phrase | â‚¹25,000 | â‚¹25,000 | Phrase classification works even when dates differ |

Latest local build evaluation: **8/8 synthetic M7 evaluation cases passed**, with 100% exact payable match against their constructed expected values. Combined unit suite before hook hardening: **77 tests passed**; the hardening patch adds a disabled-by-default endpoint guard and a regression test. Re-run both commands in the target Windows project after installing the patch.

Detailed machine-readable output: `evals/results/m7_eval_results.json`.

## Files changed

- `app/adjudication/engine.py`: admission-date routing, claim type, M7 co-pay and day-care exceptions.
- `app/adjudication/cli.py`: optional `--network true|false` input.
- `app/api/main.py`: competition test hook endpoints.
- `app/api/eval_pipeline.py`: eval orchestration, SOAP policy lookup, adjudication, fraud merge and exact hook result.
- `app/ingestion/job_store.py`: atomic eval metadata persisted with the queue job.
- `app/ingestion/worker.py`: eval jobs use the existing async worker and retry lifecycle.
- `app/workbench/ui.py` and `service.py`: claim type display and hospital network selection/recalculation.
- `tests/unit/`: date boundary, M7 rule, hook contract and worker tests.
- `evals/`: eight reproducible synthetic cases and results.
- `CHANGELOG.md`: M7 release record.

## Rollout safety

1. Deploy the code and database schema migration (additive `eval_job_metadata` table).
2. Keep the existing queue and processed artifacts; no bulk rewrite of old claims is performed.
3. For each adjudication, derive ruleset from admission date, not job creation date.
4. Confirm network status from the trusted hospital directory or officer before M7 adjudication.
5. Keep SOAP submission behind human confirmation; the evaluation hook never pushes decisions.
6. Run the complete historical regression suite and the M7 synthetic eval before enabling production traffic.

Fraud flags remain review signals; they do not independently cause claim rejection.
