# Stage 5 â€” Starr Health SOAP core adapter

Overlay this directory into the existing Stage 3/4 project. It adds `app/integration/`, `tests/unit/test_soap_client.py`, and documentation. Keep the existing `.env`, data, ingestion and adjudication modules.

## Install

The existing Stage 3 requirements already include `httpx` and `python-dotenv`. If not, run:

```powershell
pip install "httpx>=0.27,<1.0" "python-dotenv>=1.0,<2.0"
```

## Configure and test

Follow `docs/SOAP_INTEGRATION.md`. First run the mocked tests, then fetch one policy from the live sandbox. Do not submit decisions until the live read flow, rules engine, gold-set evaluations, officer approval and audit trail have all been validated.

## Commands

```powershell
python -m pytest -q
python -m app.integration.cli get-policy --policy-number EXAMPLE-POLICY-001 --output data/processed/CLM001_policy.json
python -m app.integration.cli get-status --claim-id CLM001
```

## SOAP contract

The sandbox documents `Login`, `GetPolicy`, `SubmitClaimDecision`, and `GetClaimStatus` under namespace `http://starrhealth.example/core/v1`. Sessions expire after five minutes or 25 calls. `SYSTEM_BUSY` should be retried. The `RequestId` must be deterministic and reused because without it repeated submissions create duplicate records.
