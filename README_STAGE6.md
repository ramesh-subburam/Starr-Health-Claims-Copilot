# Stage 6 — Fraud and document-quality signals (M4)

This overlay adds explainable M4 signals to the existing StarrClaimsCopilot project.

## Signals

The detector returns the exact contract flag values:

- `duplicate_bill`: identical bill-file SHA-256 across claims, or a repeated provider + invoice-number identity.
- `impossible_dates`: discharge before admission, or conflicting explicit admission/discharge dates across source pages.
- `total_mismatch`: extracted bill total differs from the sum of extracted line items.
- `name_age_mismatch`: conflicting patient names across labelled source evidence, or an explicit document age conflicts with DOB-derived age at admission.

A flag is a review signal, not a fraud finding. The detector never automatically rejects a claim. It returns `automated_disposition: query` when signals exist.

## Install

Extract this ZIP into the project root and merge `app/` and `tests/`. Do not overwrite `.env` or claim data.

Run:

```powershell
python -m pytest -q
```

The new tests cover clean OCR noise, amount mismatches, impossible dates, name mismatch, age-vs-DOB mismatch, cross-claim duplicate bills, false-positive control for same totals with different invoice numbers, and no automatic rejection.

## Analyze one claim

```powershell
python -m app.fraud.detector --claim-file data/processed/CLM001.json --processed-dir data/processed --output data/processed/CLM001_fraud.json
```

Run the command for a claim after other claims have been ingested to enable cross-claim duplicate comparison. If only one claim is present, cross-claim duplicate detection is necessarily incomplete.

## Important implementation notes

- SHA-256 duplicate detection requires the bill page's file hash to be present in OCR page records.
- Invoice identity matching is conservative and requires both provider and invoice number.
- Total mismatch only fires when the total and line items are available. Missing amounts remain an extraction/review gap rather than a fraud flag.
- Age text like `S27F` is intentionally not parsed as age; it is treated as ambiguous OCR output. The detector compares clear age values to DOB instead.
- The simple baseline does not perform image-forensics or detect sophisticated visual tampering. That remains a quality enhancement.

## Validation performed in the build environment

- Combined regression suite: 51 passed (40 existing Stage 2–5 tests + 11 M4 tests).
- CLM001 real OCR JSON: no fraud flags; this is the expected clean-claim behavior.
- Raw claims pack scan: 286 files scanned for byte-identical hashes across distinct claim folders; none were found. The invoice-identity path remains necessary for rescanned/recompressed versions.

This module is an M4 baseline. It does not yet include advanced image-tamper forensics, perceptual image hashing, or a trained fraud model. Those should be added only with clear validation data and measured false-positive rates.
