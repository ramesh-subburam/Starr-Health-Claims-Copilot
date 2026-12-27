from app.ingestion.extract import _extract_line_items, extract_claim_fields


def _page(text: str, table_text: str | None = None):
    page = {
        "source_file": "bill.pdf",
        "source_path": "bill.pdf",
        "page_number": 1,
        "extraction_method": "tesseract_ocr",
        "document_type": "bill",
        "text": text,
    }
    if table_text is not None:
        page["bill_table_text"] = table_text
        page["bill_table_extraction_method"] = "tesseract_ocr_bill_table_psm4"
    return page


def test_table_candidate_that_is_only_closer_is_rejected():
    page = _page(
        "FINAL BILL\nParticulars Amount (Rs)\nRoom rent 100.00\nPharmacy 50.00\nTOTAL 150.00",
        "Particulars Amount (Rs)\nRoom rent 100.00\nPharmacy 40.00\nTOTAL 150.00",
    )
    items, _ = _extract_line_items([page])
    assert sum(float(x["amount"]) for x in items) == 150.0
    assert page["bill_table_selected"] is False
    assert "exact_reconcile=False" in page["bill_table_selection_reason"]


def test_exactly_reconciling_table_candidate_can_be_selected():
    baseline = "\n".join([
        "FINAL BILL",
        "Room rent 4,500.00",
        "Nursing charges 800.00",
        "Doctor visit charges 1,200.00",
        "Surgeon fees 25,900.00",
        "Anaesthetist fees 9,000.00",
        "TOTAL 84,500.00",
    ])
    table = "\n".join([
        "Particulars Amount (Rs)",
        "Room rent 4,500.00",
        "Nursing charges 800.00",
        "Doctor visit charges 1,200.00",
        "Surgeon fees 25,000.00",
        "Anaesthetist fees 9,000.00",
        "OT charges 12,000.00",
        "Implants 15,000.00",
        "Pharmacy 5,700.00",
        "Diagnostics 7,700.00",
        "Consumables 3,000.00",
        "Diet charges for attendant 600.00",
        "TOTAL 84,500.00",
    ])
    page = _page(baseline, table)
    items, _ = _extract_line_items([page])
    assert page["bill_table_selected"] is True
    assert sum(float(x["amount"]) for x in items) == 84_500.0
    implant = next(x for x in items if x["description"].lower() == "implants")
    assert implant["amount"] == 15_000.0
    assert implant["evidence"]["extraction_method"] == "tesseract_ocr_bill_table_psm4"


def test_full_page_parser_does_not_turn_metadata_numbers_into_bill_rows():
    page = _page(
        "Apollo Clinic\nFINAL BILL / INVOICE\nBill No: APO/2026/12345\n"
        "Age / Sex: 52/F\nPolicy No: STH2400074\nAdmitted: 2026-11-21\n"
        "Room rent 30,000.00\nNursing charges 4,800.00\nTOTAL 34,800.00"
    )
    items, _ = _extract_line_items([page])
    assert [(x["description"], float(x["amount"])) for x in items] == [
        ("Room rent", 30000.0),
        ("Nursing charges", 4800.0),
    ]


def test_table_candidate_with_too_few_rows_is_rejected_even_if_sum_matches():
    page = _page(
        "FINAL BILL\nRoom rent 100.00\nTOTAL 100.00",
        "Particulars Amount (Rs)\nRoom rent 100.00\nTOTAL 100.00",
    )
    _extract_line_items([page])
    assert page["bill_table_selected"] is False
    assert "rows=1" in page["bill_table_selection_reason"]


def test_clm013_style_table_correction_reconciles_to_printed_total():
    baseline = "\n".join([
        "FINAL BILL / INVOICE",
        "Room rent 4,500.00",
        "Nursing charges 800.00",
        "Doctor visit charges 1,200.00",
        "Surgeon fees 25,000.00",
        "Anaesthetist fees 9,000.00",
        "OT charges 12,000.00",
        "Implants 15,900.00",
        "Pharmacy 5,700.00",
        "Diagnostics 7,700.00",
        "Consumables 3,000.00",
        "Diet charges for attendant 600.00",
        "TOTAL 84,500.00",
    ])
    table = baseline.replace("Implants 15,900.00", "Implants - 15,000.00")
    page = _page(baseline, table)
    fields = extract_claim_fields([page])
    assert fields["total_billed"]["value"] == 84_500.0
    assert fields["line_items_sum"] == 84_500
    assert fields["line_items_reconcile_with_total"] is True
    assert next(x for x in fields["line_items"] if x["description"].lower() == "implants")["amount"] == 15_000.0
