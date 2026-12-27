from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from pathlib import Path
from typing import Any

import fitz
import pytesseract
from PIL import Image, ImageOps
from pytesseract import Output

from app.ingestion.config import OCRConfig, configure_tesseract

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}


def _tesseract_layout_config() -> str:
    """Return the configurable baseline page-layout mode (default PSM 6)."""
    raw_psm = os.getenv("TESSERACT_PSM", "6").strip()
    try:
        psm = int(raw_psm)
    except ValueError as exc:
        raise ValueError("TESSERACT_PSM must be an integer from 0 to 13") from exc
    if not 0 <= psm <= 13:
        raise ValueError("TESSERACT_PSM must be an integer from 0 to 13")
    return f"--oem 3 --psm {psm}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mean_confidence(data: dict[str, Any]) -> float | None:
    values: list[float] = []
    for raw in data.get("conf", []):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value >= 0:
            values.append(value)
    return round(sum(values) / len(values), 2) if values else None


def _ocr_image(image: Image.Image, config: OCRConfig) -> tuple[str, float | None]:
    """Baseline full-page OCR used for document classification and field extraction."""
    normalized = ImageOps.exif_transpose(image).convert("RGB")
    layout_config = _tesseract_layout_config()
    text = pytesseract.image_to_string(
        normalized, lang=config.language, config=layout_config
    )
    data = pytesseract.image_to_data(
        normalized, lang=config.language, config=layout_config, output_type=Output.DICT
    )
    return text.strip(), _mean_confidence(data)


def _looks_like_bill(text: str) -> bool:
    return bool(re.search(
        r"\b(?:final\s+bill|invoice|particulars|room\s+rent|net\s+payable)\b",
        text,
        re.I,
    ))


def _detect_bill_table_crop(gray: Image.Image, language: str = "eng") -> Image.Image | None:
    """Find a bill's item table from OCR word coordinates, not fixed page percentages.

    PSM 11 is used only to locate the table header and final TOTAL row. The crop
    is then OCR'd separately with PSM 4, which performed better on the supplied
    claims pack's two-column bill tables.
    """
    if gray.width < 500 or gray.height < 500:
        return None

    locator_data = pytesseract.image_to_data(
        gray,
        lang=language,
        config="--oem 3 --psm 11",
        output_type=Output.DICT,
    )

    header_words = {"particulars", "particular", "description", "item", "items"}
    header_positions: list[int] = []
    total_positions: list[int] = []
    for index, raw_word in enumerate(locator_data.get("text", [])):
        word = re.sub(r"[^a-z]", "", str(raw_word).lower())
        try:
            top = int(locator_data["top"][index])
            height = int(locator_data["height"][index])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if not word:
            continue
        if word in header_words:
            header_positions.append(top)
        if word in {"total", "grandtotal"}:
            total_positions.append(top + max(height, 1) // 2)

    if not header_positions or not total_positions:
        return None

    # Prefer the first table header which has a TOTAL row clearly below it.
    selected: tuple[int, int] | None = None
    for header_y in sorted(header_positions):
        later_totals = [y for y in total_positions if y > header_y + int(gray.height * 0.06)]
        if later_totals:
            total_y = max(later_totals)
            if total_y - header_y >= int(gray.height * 0.10):
                selected = (header_y, total_y)
                break
    if selected is None:
        return None

    header_y, total_y = selected
    # Relative margins scale with page resolution; x margins retain the invoice
    # table while avoiding narrow page borders and scan shadows.
    y0 = max(0, header_y - int(gray.height * 0.018))
    y1 = min(gray.height, total_y + int(gray.height * 0.040))
    x0 = int(gray.width * 0.035)
    x1 = int(gray.width * 0.970)
    if y1 <= y0 or x1 <= x0:
        return None
    return gray.crop((x0, y0, x1, y1))


def _extract_bill_table_text(
    image: Image.Image, language: str = "eng"
) -> tuple[str | None, float | None]:
    """Run a second, high-resolution OCR pass on a dynamically detected bill table.

    Returns no table text when the page does not contain a recognizable table
    header and final total row. This avoids inventing line items from non-bill pages.
    """
    gray = ImageOps.autocontrast(
        ImageOps.grayscale(ImageOps.exif_transpose(image))
    )

    # Ensure low-resolution phone images are not sent to OCR at a smaller scale
    # than the 400-DPI PDF pass. Do not downscale high-resolution photographs.
    if gray.height < 2600:
        scale = 2600 / gray.height
        if scale <= 1.6:
            gray = gray.resize(
                (int(gray.width * scale), 2600), Image.Resampling.LANCZOS
            )

    crop = _detect_bill_table_crop(gray, language=language)
    if crop is None:
        return None, None

    table_config = "--oem 3 --psm 4"
    table_text = pytesseract.image_to_string(
        crop, lang=language, config=table_config
    ).strip()
    if not table_text:
        return None, None

    # The locator pass already anchored the crop to the printed TOTAL row. PSM 4
    # sometimes omits the word TOTAL while retaining the total amount, so we do
    # not require that label to reappear in this second OCR pass.
    # Require several amount-like tokens as a sanity check; a header-only crop
    # is not useful as an item table.
    amount_tokens = re.findall(
        r"(?<![A-Za-z])\d{1,3}(?:,\s*\d{3})+(?:\.\d{1,2})?|(?<![A-Za-z])\d+(?:\.\d{1,2})?",
        table_text,
    )
    if len(amount_tokens) < 4:
        return None, None

    data = pytesseract.image_to_data(
        crop, lang=language, config=table_config, output_type=Output.DICT
    )
    return table_text, _mean_confidence(data)


def _add_bill_table_pass(
    image: Image.Image,
    page_result: dict[str, Any],
    language: str,
) -> None:
    """Attach secondary table OCR when the full-page pass indicates a bill."""
    if not _looks_like_bill(str(page_result.get("text", ""))):
        return
    table_text, table_confidence = _extract_bill_table_text(image, language=language)
    if table_text:
        page_result["bill_table_text"] = table_text
        page_result["bill_table_ocr_confidence"] = table_confidence
        page_result["bill_table_extraction_method"] = "tesseract_ocr_bill_table_psm4"


def extract_file_pages(path: Path, config: OCRConfig) -> list[dict[str, Any]]:
    """Extract page text and optional bill-table OCR with source-page provenance.

    The first pass preserves the established full-page OCR behaviour. For likely
    bill pages, a second 400-DPI-equivalent grayscale table pass is attached as
    separate evidence. The extractor chooses between passes only after comparing
    their independently parsed line items with the explicit printed invoice total.
    """
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError(f"Unsupported file type: {path.suffix}")

    configure_tesseract(config)
    content_hash = sha256_file(path)
    results: list[dict[str, Any]] = []

    if path.suffix.lower() == ".pdf":
        document = fitz.open(path)
        try:
            for page_index, page in enumerate(document, start=1):
                native_text = page.get_text("text").strip()
                result: dict[str, Any] = {
                    "source_file": path.name,
                    "source_path": str(path),
                    "page_number": page_index,
                    "file_sha256": content_hash,
                }
                if len(native_text) >= config.text_threshold:
                    result.update({
                        "extraction_method": "native_pdf_text",
                        "ocr_confidence": None,
                        "text": native_text,
                    })
                    if _looks_like_bill(native_text):
                        pix_400 = page.get_pixmap(matrix=fitz.Matrix(400 / 72, 400 / 72), alpha=False)
                        high_image = Image.open(io.BytesIO(pix_400.tobytes("png")))
                        _add_bill_table_pass(high_image, result, config.language)
                else:
                    pixmap = page.get_pixmap(
                        matrix=fitz.Matrix(config.dpi / 72, config.dpi / 72),
                        alpha=False,
                    )
                    image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                    text, ocr_confidence = _ocr_image(image, config)
                    result.update({
                        "extraction_method": "tesseract_ocr",
                        "ocr_confidence": ocr_confidence,
                        "text": text,
                    })
                    if _looks_like_bill(text):
                        pix_400 = page.get_pixmap(matrix=fitz.Matrix(400 / 72, 400 / 72), alpha=False)
                        high_image = Image.open(io.BytesIO(pix_400.tobytes("png")))
                        _add_bill_table_pass(high_image, result, config.language)
                results.append(result)
        finally:
            document.close()
    else:
        with Image.open(path) as image:
            text, ocr_confidence = _ocr_image(image, config)
            result = {
                "source_file": path.name,
                "source_path": str(path),
                "page_number": 1,
                "file_sha256": content_hash,
                "extraction_method": "tesseract_ocr",
                "ocr_confidence": ocr_confidence,
                "text": text,
            }
            if _looks_like_bill(text):
                _add_bill_table_pass(image, result, config.language)
        results.append(result)
    return results
