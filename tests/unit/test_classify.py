from app.ingestion.classify import classify_document


def test_bill_classification():
    result = classify_document("FINAL BILL\nRoom Rent\nGrand Total Rs 5000")
    assert result["document_type"] == "bill"


def test_discharge_classification():
    result = classify_document("DISCHARGE SUMMARY\nDate of Admission\nDate of Discharge")
    assert result["document_type"] == "discharge"


def test_unknown_document_is_other():
    result = classify_document("A page with no recognizable claim document terms")
    assert result["document_type"] == "other"


def test_member_card_classification():
    result = classify_document("STARR HEALTH INSURANCE\nMember: Geeta Menon\nPolicy No: STH2400074\nSum insured: Rs 500,000")
    assert result["document_type"] == "id"
