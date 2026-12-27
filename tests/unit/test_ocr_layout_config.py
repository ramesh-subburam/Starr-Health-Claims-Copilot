import pytest
from app.ingestion.ocr import _tesseract_layout_config


def test_default_document_layout_uses_psm6(monkeypatch):
    monkeypatch.delenv("TESSERACT_PSM", raising=False)
    assert _tesseract_layout_config() == "--oem 3 --psm 6"


def test_psm_can_be_overridden(monkeypatch):
    monkeypatch.setenv("TESSERACT_PSM", "3")
    assert _tesseract_layout_config() == "--oem 3 --psm 3"


def test_invalid_psm_is_rejected(monkeypatch):
    monkeypatch.setenv("TESSERACT_PSM", "20")
    with pytest.raises(ValueError, match="TESSERACT_PSM"):
        _tesseract_layout_config()
