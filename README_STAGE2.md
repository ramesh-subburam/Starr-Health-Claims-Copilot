# Starr Claims Copilot — Stage 2 ingestion baseline

This milestone implements a local, explainable OCR pipeline for one claim folder.

## Prerequisites

- Python 3.12
- Tesseract OCR installed locally (English language data)
- The claims pack extracted under `data/raw/starr_claims_v1/`, so that claim folders are at `data/raw/starr_claims_v1/claims/CLM001/`.

## Install

```powershell
pip install -r requirements.txt
Copy-Item .env.example .env
```

If Tesseract is not on PATH, edit `.env` and set `TESSERACT_CMD` to the full path of `tesseract.exe`, for example:

```text
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
```

Restart the terminal after installing Tesseract so PATH changes take effect.

## Run one claim

From the project root:

```powershell
python -m app.ingestion.cli --claim-id CLM001
```

If your claims folder is elsewhere:

```powershell
python -m app.ingestion.cli --claim-id CLM001 --claims-dir "D:\StarrClaimsCopilot\data\raw\starr_claims_v1\claims"
```

The output is written to `data/processed/CLM001.json`. It includes one record per source page, OCR text, classification, extraction method, OCR confidence (when available), and field-to-page evidence.

## Tests

```powershell
python -m pytest -q
```

## Important limitations of this first baseline

- The classifier uses transparent keyword rules, not a trained model.
- Field extraction is conservative and leaves ambiguous/missing fields null.
- Line-item extraction, cross-claim duplicate matching, async job processing, API endpoints, and officer review are later milestones.
- OCR output is not authoritative. All extracted values must be validated against source pages; low-confidence or conflicting values should go to officer review.
- Do not commit real or synthetic claim documents, OCR JSON, `.env`, credentials, or personal data to the public repository.

## CLM001 validation notes

The local reference run processed all five supplied files and extracted five pages with zero file-processing errors. The OCR baseline identified one prescription image, one member ID image, one bill PDF, one discharge-summary PDF, and one laboratory PDF (`other`). It recovered the gold-set values for patient name, admission date, discharge date, diagnosis (normalized from `Dengue fever (A90)` to `Dengue fever`), and total billed (₹51,950). It identified eight bill line items totalling ₹51,950, matching the invoice total. The expected gold payable remains ₹51,300; payable calculation is a later adjudication milestone, not part of OCR.
