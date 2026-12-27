# Validation Notes

Last updated: December 27, 2026

This document records the latest verified automated test results, policy evaluation results, gold-set evaluation metrics, document-processing checks, and SOAP sandbox integration exercise.

## 1. Automated Test Suite

The full automated test suite was executed in the project's Windows virtual environment.

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Latest recorded result:

| Metric | Result |
|---|---:|
| Tests passed | 110 |
| Tests failed | 0 |
| Warnings | 1 |
| Execution time | 9.23 seconds |

All 110 tests passed.

The test run reported one non-blocking `StarletteDeprecationWarning` concerning the use of `httpx` with `starlette.testclient`. This warning did not cause any test failures.

## 2. M7 Policy Regression Evaluation

The M7 synthetic evaluation suite validates the policy changes effective for admissions on or after January 1, 2027.

The scenarios cover the updated day-care classification, room-rent and proportionate-deduction behavior, non-network co-payment, and the preservation of applicable policy limits and deductions.

Latest recorded result:

| Metric | Result |
|---|---:|
| Scenarios passed | 8 |
| Scenarios failed | 0 |
| Pass rate | 100% |

All 8 synthetic M7 scenarios passed in the latest recorded run.

These synthetic scenarios are separate from the 20-claim gold-set evaluation and the automated unit-test suite.

## 3. Gold-Set Evaluation

The full 20-claim gold-set evaluation was completed in the Windows environment.

Latest recorded results:

| Metric | Result |
|---|---:|
| Total claims | 20 |
| Correct decisions | 20 |
| Decision accuracy | 100% |
| Exact payable matches | 13 |
| Exact payable accuracy | 65% |
| Mean absolute payable error | INR 0.1075 |
| Field accuracy | 90/100 (90%) |

Decision accuracy and exact payable accuracy measure different outcomes.

All 20 claims received the correct reference decision. Thirteen claims had an exact payable-amount match. The remaining differences were small numerical discrepancies, reflected in the mean absolute payable error.

The gold-set metrics should be reported separately from M7 synthetic evaluation results.

## 4. Invoice Parser and Source-Document Validation

The invoice parser was exercised against source bill PDF pages from the supplied claims pack.

The parser recovered the correct bill totals and line sums for the evaluated claims and identified repeated invoice copies for CLM007 and CLM019.

These checks were used to validate document parsing and bill-table extraction against the supplied source evidence.

## 5. Source Evidence Discrepancy: CLM016

The supplied CLM016 gold discharge date of October 17, 2026, conflicts with the source documents.

The discharge summary, final bill, and prescription image each state October 14, 2026.

The implementation preserves the source-document evidence and flags the date inconsistency rather than silently changing the extracted date to match the supplied gold value.

This is an intentional evidence-preservation behavior.

## 6. SOAP Sandbox Integration Validation

A controlled SOAP sandbox decision-submission exercise was completed.

The verified workflow included:

1. Recording an officer decision through the workbench.
2. Preparing a submission with a stable request identifier.
3. Submitting the decision explicitly.
4. Retrieving the core-system claim status.
5. Reconciling the core-system decision and payable amount with the local submission record.

The submission reached the `reconciled` state after the core system returned a matching decision and payable amount.

The exercise validates decision recording and reconciliation in the sandbox. It does not establish that a claim payment was released or settled.

## 7. Interpretation and Scope

The results above represent separate validation activities:

- Automated tests validate application components and expected behavior.
- M7 synthetic evaluations validate the newly implemented policy scenarios.
- Gold-set evaluation measures agreement with the supplied 20-claim reference set.
- Source-document checks validate extraction behavior against original claim documents.
- SOAP sandbox testing validates the controlled external decision-submission and reconciliation workflow.

These results should not be combined into a single accuracy percentage.

The application remains a competition prototype. OCR and extraction results may require human verification, and fraud indicators are intended to support investigation rather than establish fraud.
