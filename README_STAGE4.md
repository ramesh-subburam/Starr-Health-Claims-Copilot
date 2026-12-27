# Starr Claims Copilot â€” Stage 4: deterministic policy adjudication

This is an overlay for the Stage 3 ingestion project. It adds a deterministic rules engine for the three supplied 2026 policy wordings, line-level explanations, policy clause citations, and unit tests. It does **not** yet call the SOAP service; the caller must pass a normalized `GetPolicy` response as `--policy-file`.

## Policy source mapping

Rules were transcribed from the three supplied one-page policy PDFs:

- **Starr Smart Health:** normal room limit 1% of sum insured/day; ICU limit 2%/day; cataract limit INR 40,000 per eye; 10% co-pay when age at admission is 61+.
- **Starr Family Floater:** normal room limit INR 6,000/day; ICU limit INR 12,000/day; cataract limit INR 35,000 per eye; no co-pay.
- **Starr Senior Care:** normal room limit INR 5,000/day; ICU limit INR 10,000/day; cataract limit INR 30,000 per eye; 20% co-pay.
- **All policies:** initial 30-day illness waiting period (accident exception), named 24-month specific waiting period, clause 4.2 proportionate deduction, clause 5.1 item exclusions, and clause 5.2 exclusions for cosmetic treatment, self-inflicted injury and treatment outside India.

The code maps every deduction to the applicable clause text and gives each bill line a payable amount and reason. All arithmetic is deterministic; no LLM is allowed to set the payable amount.

## Install

Merge the contents of this ZIP into the existing project root. It adds only:

- `app/adjudication/`
- `tests/unit/test_adjudication.py`
- `examples/policy_context.example.json`
- `README_STAGE4.md`

Run:

```powershell
python -m pytest -q
```

Expected combined result with the 12 Stage 2/3 tests: **29 passed**.

## Run adjudication

Create a normalized policy context file from the actual SOAP `GetPolicy` response. Do not invent `first_policy_start_date`, sum insured, DOB, age or plan. Example structure:

```json
{
  "policy_number": "EXAMPLE-POLICY-001",
  "plan": "Starr Smart Health",
  "member_name": "Example Member",
  "age": 52,
  "date_of_birth": "1974-03-09",
  "sum_insured": 500000,
  "first_policy_start_date": "YYYY-MM-DD"
}
```

Then run:

```powershell
python -m app.adjudication.cli --claim-file data/processed/CLM001.json --policy-file data/processed/CLM001_policy.json
```

Output defaults to `data/processed/CLM001_adjudication.json`.

Optional inputs:

- `--accident` bypasses only the initial 30-day illness waiting period.
- `--illness-onset-date YYYY-MM-DD` supplies the illness contraction date. If absent, admission date is used as an explicit proxy and the result records that basis.
- `--available-sum-insured` supplies the remaining policy-year balance, if core returns it.

Clause 5.2 facts can be passed from an officer-confirmed or validated document field to `adjudicate_claim(..., exclusion_flags={"cosmetic_treatment": true, "self_inflicted_injury": false, "treatment_outside_india": false})`. The engine intentionally does not infer these sensitive exclusion facts from free text alone.

## Guardrails and assumptions

- Admissions on or after **2027-01-01** are blocked by this legacy engine. M7 must be installed before those claims are adjudicated.
- Clause 3.1 concerns the date illness was contracted. If no explicit onset date is extracted, admission date is used as a documented proxy. Before production, add onset extraction or officer confirmation.
- The 24-month specific wait is evaluated against admission date and first policy start date.
- When DOB is available, Smart Health age co-pay uses age calculated on admission date, not a current age returned by core.
- Room-rent days default to the date difference between admission and discharge; explicit `room_days` overrides it.
- ICU is inferred from bill OCR text (`ICU` / `intensive care`) unless a later normalized field provides it.
- Cataract eye count defaults to one unless `cataract_eyes` is passed or document text says bilateral/both eyes.
- Sum insured uses the policy amount unless `available_sum_insured` is supplied by core.
- The supplied gold set treats claims with only clause 5.1 item exclusions as `approve`; this engine follows that convention. Additional policy limits, sub-limits or co-pay produce `partial`.
- Missing policy start date, missing sum insured, missing Smart Health age/DOB, inconsistent documents or impossible dates route to `query` rather than silently assuming a value.

## Not complete yet

- SOAP `Login` / `GetPolicy` retrieval, session refresh, retries and idempotent submission.
- LLM clause interpretation for ambiguous policy clauses with retrieved text citations (the deterministic rule engine remains authoritative for arithmetic).
- Cross-claim fraud checks, persistent audit events and full gold-set evaluation.
- M7 day-care and non-network co-pay rules. The legacy engine deliberately refuses post-cutoff admissions until the versioned M7 rules are installed.
