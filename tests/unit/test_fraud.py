from app.fraud.detector import analyze_claim


def _page(name, text, kind, digest):
    return {
        "source_file": name,
        "page_number": 1,
        "document_type": kind,
        "file_sha256": digest,
        "text": text,
        "extraction_method": "tesseract_ocr",
    }


def clean_claim():
    return {
        "claim_id": "CLM001",
        "fields": {
            "patient_name": {"value": "Geeta Menon"},
            "admission_date": {"value": "2026-11-21"},
            "discharge_date": {"value": "2026-11-27"},
            "total_billed": {"value": 51950},
            "line_items": [{"description": "Room rent", "amount": 30000}, {"description": "Nursing", "amount": 21950}],
            "line_items_reconcile_with_total": True,
        },
        "pages": [
            _page("bill.pdf", "Apollo Lite Clinic\nFINAL BILL / INVOICE\nBill No: APO/2026/17113\nPatient: Geeta Menon\nAge / Sex: S27F\nAdmitted: 2026-11-21\nDischarged: 2026-11-27\nTOTAL 51,950", "bill", "billhash001"),
            _page("discharge.pdf", "DISCHARGE SUMMARY\nName: Geeta Menon\nAge: 52 years\nDate of admission: 2026-11-21\nDate of discharge: 2026-11-27", "discharge", "discharge001"),
            _page("id.jpg", "STARR HEALTH\nDOB:\n1974-03-09\nGeeta Menon", "id", "id001"),
        ],
    }


def test_clean_claim_has_no_fraud_flags_and_ignores_ocr_age_garble():
    result = analyze_claim(clean_claim())
    assert result["fraud_flags"] == []
    assert result["review_required"] is False


def test_total_mismatch_flag():
    claim = clean_claim()
    claim["fields"]["line_items"][1]["amount"] = 21000
    result = analyze_claim(claim)
    assert "total_mismatch" in result["fraud_flags"]
    assert result["reasons"]["total_mismatch"]["difference"] == 950


def test_impossible_dates_flag():
    claim = clean_claim()
    claim["fields"]["discharge_date"]["value"] = "2026-11-20"
    result = analyze_claim(claim)
    assert "impossible_dates" in result["fraud_flags"]


def test_name_mismatch_flag():
    claim = clean_claim()
    claim["pages"].append(_page("lab.jpg", "Patient: Ramesh Kumar Collected: 2026-11-21", "other", "lab001"))
    result = analyze_claim(claim)
    assert "name_age_mismatch" in result["fraud_flags"]


def test_age_mismatch_flag_against_dob():
    claim = clean_claim()
    claim["pages"][1]["text"] = claim["pages"][1]["text"].replace("Age: 52 years", "Age: 42 years")
    result = analyze_claim(claim)
    assert "name_age_mismatch" in result["fraud_flags"]
    assert result["reasons"]["name_age_mismatch"]["age_conflicts"]


def test_duplicate_bill_detected_by_same_file_hash_across_claims():
    claim = clean_claim()
    other = {"claim_id": "CLM045", "pages": [dict(claim["pages"][0])], "fields": {}}
    result = analyze_claim(claim, [other])
    assert "duplicate_bill" in result["fraud_flags"]


def test_duplicate_bill_detected_by_provider_and_invoice_identity():
    claim = clean_claim()
    other_page = dict(claim["pages"][0])
    other_page["file_sha256"] = "different-hash"
    other = {"claim_id": "CLM045", "pages": [other_page], "fields": {}}
    result = analyze_claim(claim, [other])
    assert "duplicate_bill" in result["fraud_flags"]
    assert result["reasons"]["duplicate_bill"][0]["match_type"] == "same_provider_and_invoice_number"


def test_same_total_with_different_invoice_is_not_duplicate():
    claim = clean_claim()
    other_page = dict(claim["pages"][0])
    other_page["file_sha256"] = "different-hash"
    other_page["text"] = other_page["text"].replace("APO/2026/17113", "APO/2026/99999")
    other = {"claim_id": "CLM045", "pages": [other_page], "fields": {}}
    result = analyze_claim(claim, [other])
    assert "duplicate_bill" not in result["fraud_flags"]


def test_fraud_signals_do_not_auto_reject():
    claim = clean_claim()
    claim["fields"]["discharge_date"]["value"] = "2026-11-20"
    result = analyze_claim(claim)
    assert result["automated_disposition"] == "query"
    assert "reject" not in result["automated_disposition"]


def test_source_document_date_inversion_is_flagged_even_when_selected_fields_are_valid():
    claim = clean_claim()
    claim["pages"].append(_page(
        "conflicting_discharge.pdf",
        "DISCHARGE SUMMARY\nDate of admission: 2026-11-21\nDate of discharge: 2026-11-20",
        "discharge",
        "conflict001",
    ))
    result = analyze_claim(claim)
    assert "impossible_dates" in result["fraud_flags"]
    assert any(r["type"] == "source_date_order_conflict" for r in result["reasons"]["impossible_dates"])


def test_different_document_ages_flag_when_dob_is_unavailable():
    claim = clean_claim()
    claim["pages"] = [
        _page("bill.pdf", "Bill\nAge: 52 years", "bill", "billhash001"),
        _page("discharge.pdf", "DISCHARGE SUMMARY\nAge: 42 years", "discharge", "discharge001"),
    ]
    claim["fields"]["patient_name"] = {"value": "Geeta Menon"}
    result = analyze_claim(claim)
    assert "name_age_mismatch" in result["fraud_flags"]
