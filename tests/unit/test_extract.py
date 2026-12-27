from app.ingestion.extract import extract_claim_fields


def test_extract_claim_fields_with_page_evidence():
    pages = [{
        "source_file": "discharge.pdf",
        "page_number": 1,
        "extraction_method": "tesseract_ocr",
        "text": (
            "Patient Name: Geeta Menon\n"
            "Date of Admission: 21/11/2026\n"
            "Date of Discharge: 27/11/2026\n"
            "Final Diagnosis: Dengue fever\n"
        ),
    }, {
        "source_file": "bill.pdf",
        "page_number": 1,
        "extraction_method": "tesseract_ocr",
        "text": "FINAL BILL\nGrand Total: Rs. 51,950.00\n",
    }]
    fields = extract_claim_fields(pages)
    assert fields["patient_name"]["value"] == "Geeta Menon"
    assert fields["admission_date"]["value"] == "2026-11-21"
    assert fields["discharge_date"]["value"] == "2026-11-27"
    assert fields["diagnosis"]["value"] == "Dengue fever"
    assert fields["total_billed"]["value"] == 51950.0
    assert fields["patient_name"]["evidence"]["source_file"] == "discharge.pdf"
    assert fields["total_billed"]["evidence"]["source_file"] == "bill.pdf"


def test_extracts_line_items_and_reconciles_total():
    pages = [{
        "source_file": "bill.pdf",
        "page_number": 1,
        "extraction_method": "tesseract_ocr",
        "document_type": "bill",
        "text": "FINAL BILL\nRoom rent 30,000.00\nNursing charges 4,800.00\nTOTAL 34,800.00",
    }]
    fields = extract_claim_fields(pages)
    assert fields["line_items"] == [
        {"description": "Room rent", "amount": 30000, "evidence": {
            "source_file": "bill.pdf", "page_number": 1,
            "matched_text": "Room rent 30,000.00", "extraction_method": "tesseract_ocr"
        }},
        {"description": "Nursing charges", "amount": 4800, "evidence": {
            "source_file": "bill.pdf", "page_number": 1,
            "matched_text": "Nursing charges 4,800.00", "extraction_method": "tesseract_ocr"
        }},
    ]
    assert fields["total_billed"]["value"] == 34800
    assert fields["line_items_sum"] == 34800
    assert fields["line_items_reconcile_with_total"] is True
