from app.ingestion.extract import _extract_line_items, extract_claim_fields


def _page(text: str, table_text: str | None = None):
    page = {
        "source_file": "scan_05.pdf",
        "source_path": "scan_05.pdf",
        "page_number": 1,
        "extraction_method": "tesseract_ocr",
        "document_type": "bill",
        "text": text,
    }
    if table_text is not None:
        page["bill_table_text"] = table_text
        page["bill_table_extraction_method"] = "tesseract_ocr_bill_table_psm4"
    return page


def test_amounts_first_table_is_paired_to_labels_and_reconciled():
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
    # Actual PSM-4 layout: amount column first, then label column.
    table = "\n".join([
        "| Particulars Amount (Rs) _",
        "4,500.00",
        "800.00",
        "1,200.00",
        "25,000.00 —",
        "-. 9,000.00",
        "12,000.90",
        "15,000.00 |",
        "5,700.00",
        "7,700.00",
        "3,000.00",
        "600.00",
        "Room rent",
        "Nursing charges",
        "_ Doctor visit charges",
        "- Surgeon fees",
        "Anaesthetist fees",
        "\"OT charges -",
        "Implants",
        "_ Pharmacy .",
        "Diagnostics",
        "Consumables ac",
        "Diet charges for attendant _",
        "TOTAL",
        "84,500.00 ©",
    ])
    page = _page(baseline, table)

    fields = extract_claim_fields([page])
    items = fields["line_items"]
    amounts = {item["description"].lower(): float(item["amount"]) for item in items}

    assert page["bill_table_selected"] is True
    assert amounts["implants"] == 15000.0
    assert amounts["ot charges"] == 12000.0
    assert fields["total_billed"]["value"] == 84500.0
    assert fields["line_items_sum"] == 84500
    assert fields["line_items_reconcile_with_total"] is True
    assert any(item.get("amount_normalization") for item in items if item["description"].lower() == "ot charges")


def test_roomrent_joined_word_does_not_trigger_derived_duplicate():
    text = "\n".join([
        "FINAL BILL / INVOICE",
        "Room: Single room @ Rs 3,500/day x 3",
        "Nursing charges 2,400.00",
        "Doctor visit charges 3,600.00",
        "TOTAL 133,450.00",
    ])
    table = "\n".join([
        "Particulars Amount (Rs)",
        "Roomrent 10,500.00",
        "Nursing charges 2,400.00",
        "Doctor visit charges 3,600.00",
        "Surgeon fees 45,000.00",
        "Anaesthetist fees 9,000.00",
        "OT charges 18,000.00",
        "Implants 28,000.00",
        "Pharmacy 5,300.00",
        "Diagnostics 7,700.00",
        "Consumables 1,900.00",
        "Documentation charges 1,200.00",
        "Admission kit 250.00",
        "Cosmetic charges 600.00",
        "TOTAL 133,450.00",
    ])
    page = _page(text, table)
    items, _ = _extract_line_items([page])
    room_rows = [x for x in items if "roomrent" == "".join(ch for ch in x["description"].lower() if ch.isalnum())]

    assert page["bill_table_selected"] is True
    assert len(room_rows) == 1
    assert float(room_rows[0]["amount"]) == 10500.0
    assert room_rows[0]["evidence"]["extraction_method"] != "derived_from_room_rate_and_days"


def test_duplicate_roomrent_guard_does_not_deduplicate_other_identical_lines():
    # The guard is intentionally specific to a derived room-rate row. It must
    # not collapse potentially legitimate repeated charge descriptions.
    page = _page(
        "FINAL BILL / INVOICE\nRoomrent 10,500.00\nPharmacy 500.00\nPharmacy 500.00\nTOTAL 11,500.00"
    )
    items, _ = _extract_line_items([page])
    pharmacy_rows = [x for x in items if x["description"].lower() == "pharmacy"]
    room_rows = [x for x in items if "roomrent" == "".join(ch for ch in x["description"].lower() if ch.isalnum())]

    assert len(room_rows) == 1
    assert len(pharmacy_rows) == 2
