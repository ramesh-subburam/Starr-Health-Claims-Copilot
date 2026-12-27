# Gold-set evaluation runner

This patch adds an end-to-end runner for the supplied `gold_set_20.json`. It uses the existing OCR ingestion, SOAP `GetPolicy`, deterministic adjudication and fraud modules. It writes a JSON report and a CSV claim-by-claim report.

## Install

Merge this ZIP into the project root. Preserve `.env`, raw data and databases. Ensure `.env` contains the existing SOAP sandbox credentials and Tesseract path.

## Dataset path

The runner uses a separate `data/processed_gold/` output directory by default so it does not overwrite the workbench data or officer audit databases. The runner expects the original archive extracted to:

```
data/raw/starr_claims_v1/
  claims/CLM001/...
  claims_index.json
  gold_set_20.json
```

## Run one claim first

```
python -m evals.run_gold_eval --claim-id CLM001 --limit 1
```

This will OCR CLM001 again, retrieve the policy from SOAP, run fraud checks and adjudication, and compare with the supplied gold record. It writes:

- `evals/results/gold_set_20_results.json`
- `evals/results/gold_set_20_results.csv`

For the one-claim smoke test, these filenames are still used; the report will say one selected claim.

## Run all 20 gold claims

```
python -m evals.run_gold_eval
```

The runner ingests the selected cohort first, then checks duplicate bills across those claims, fetches one `GetPolicy` response per unique policy number, adjudicates and compares results. SOAP calls are kept in one client session, with the existing session refresh/retry behavior.

## Metrics

- Decision accuracy: exact decision match among claims with completed adjudication.
- Payable exact-match rate: payable amount within ₹0.01 among claims with completed adjudication.
- Payable MAE: mean absolute rupee error among claims with completed adjudication.
- Field-level exact accuracy: five gold fields per claim; missing extracted values count as incorrect.
- Errors are reported separately and cause a non-zero process exit.

The 20 gold claims are 2026 claims. The date-versioning engine therefore selects `legacy_2026` for them. This runner does not submit claim decisions to the SOAP core.

The dataset README says policy dates and member details come from `GetPolicy`; the runner does not invent or infer these values. Network co-pay is not applied to these pre-cutoff gold claims.
