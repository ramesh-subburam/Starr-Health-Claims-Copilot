from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load local development settings. Existing process environment variables take
# precedence over values in .env (python-dotenv default behavior).
load_dotenv()


@dataclass(frozen=True)
class OCRConfig:
    language: str = "eng"
    dpi: int = 220
    text_threshold: int = 35
    tesseract_cmd: str | None = None


def load_ocr_config() -> OCRConfig:
    """Read OCR settings from environment variables and .env."""
    cmd = os.getenv("TESSERACT_CMD", "").strip() or None
    return OCRConfig(
        language=os.getenv("TESSERACT_LANG", "eng").strip() or "eng",
        dpi=max(120, int(os.getenv("OCR_DPI", "220"))),
        text_threshold=max(0, int(os.getenv("OCR_TEXT_THRESHOLD", "35"))),
        tesseract_cmd=cmd,
    )


def configure_tesseract(config: OCRConfig) -> None:
    """Configure the Tesseract executable path when supplied."""
    if config.tesseract_cmd:
        import pytesseract

        executable = Path(config.tesseract_cmd).expanduser()
        if not executable.exists():
            raise FileNotFoundError(
                f"TESSERACT_CMD points to a file that does not exist: {executable}"
            )
        pytesseract.pytesseract.tesseract_cmd = str(executable)
