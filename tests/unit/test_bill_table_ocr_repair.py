from PIL import Image

from app.ingestion import ocr
from app.ingestion.extract import _extract_line_items, _parse_bill_rows


def test_detect_bill_table_crop_uses_header_and_total_coordinates(monkeypatch):
    def fake_image_to_data(*args, **kwargs):
        return {
            "text": ["Particulars", "Amount", "Room", "TOTAL"],
            "top": [300, 302, 400, 850],
            "height": [30, 30, 25, 35],
        }

    monkeypatch.setattr(ocr.pytesseract, "image_to_data", fake_image_to_data)
    image = Image.new("L", (1200, 1000), color=255)
    crop = ocr._detect_bill_table_crop(image)
    assert crop is not None
    assert crop.width < image.width
    assert crop.height < image.height
    assert crop.height > 400


def test_bill_table_second_pass_uses_psm4(monkeypatch):
    crop = Image.new("L", (900, 500), color=255)
    monkeypatch.setattr(ocr, "_detect_bill_table_crop", lambda *a, **k: crop)
    calls = {}

    def fake_string(image, **kwargs):
        calls["config"] = kwargs.get("config")
        return "Room rent 4,500.00\nNursing charges 800.00\nImplants 15,000.00\nTOTAL 84,500.00"

    def fake_data(*args, **kwargs):
        return {"conf": [90, 95, -1]}

    monkeypatch.setattr(ocr.pytesseract, "image_to_string", fake_string)
    monkeypatch.setattr(ocr.pytesseract, "image_to_data", fake_data)
    text, confidence = ocr._extract_bill_table_text(Image.new("RGB", (1000, 3000), "white"))
    assert "Implants 15,000.00" in text
    assert calls["config"] == "--oem 3 --psm 4"
    assert confidence == 92.5


def test_bill_table_parser_tolerates_punctuation_and_trailing_noise():
    page = {"source_file": "scan.pdf", "page_number": 1, "extraction_method": "ocr"}
    text = """wd Particulars |
Amount (Rs)
Room rent 4,500.00
_ Doctor visit charges 1,200.00 |
Surgeon fees 25,000.00 aie
\u201cOT charges \u2014 12,000.00
Implants - 15,000.00
Diet charges for attendant | 600 00
TOTAL 84,500.00
"""
    items = _parse_bill_rows(text, page)
    parsed = {item["description"]: item["amount"] for item in items}
    assert parsed["Room rent"] == 4500
    assert parsed["Doctor visit charges"] == 1200
    assert parsed["Surgeon fees"] == 25000
    assert parsed["OT charges"] == 12000
    assert parsed["Implants"] == 15000
    assert parsed["Diet charges for attendant"] == 600
    assert not any(name.lower().startswith("total") for name in parsed)


def test_table_pass_wins_when_independent_rows_reconcile_to_invoice_total():
    page = {
        "source_file": "scan.pdf",
        "page_number": 1,
        "document_type": "bill",
        "extraction_method": "tesseract_ocr",
        "text": "FINAL BILL / INVOICE\nTOTAL 18,000.00\nImplants 15,900.00\nConsumables 3,000.00",
        "bill_table_text": "Particulars Amount (Rs)\nImplants 15,000.00\nConsumables ian 3,000.00\nTOTAL 18,000.00",
        "bill_table_extraction_method": "tesseract_ocr_bill_table_psm4",
    }
    items, duplicates = _extract_line_items([page])
    assert round(sum(float(item["amount"]) for item in items), 2) == 18000.0
    assert page["bill_table_selected"] is True
    by_name = {item["description"]: item["amount"] for item in items}
    assert by_name["Implants"] == 15000
    assert by_name["Consumables"] == 3000
    assert duplicates == []


def test_table_pass_does_not_override_baseline_when_it_is_not_better():
    page = {
        "source_file": "scan.pdf",
        "page_number": 1,
        "document_type": "bill",
        "extraction_method": "tesseract_ocr",
        "text": "FINAL BILL / INVOICE\nTOTAL 18,000.00\nImplants 15,000.00\nConsumables 3,000.00",
        "bill_table_text": "Particulars Amount (Rs)\nImplants 15,900.00\nConsumables 3,000.00\nTOTAL 18,900.00",
        "bill_table_extraction_method": "tesseract_ocr_bill_table_psm4",
    }
    items, _ = _extract_line_items([page])
    assert round(sum(float(item["amount"]) for item in items), 2) == 18000.0
    assert page["bill_table_selected"] is False
