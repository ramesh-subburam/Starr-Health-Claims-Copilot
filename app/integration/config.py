from __future__ import annotations

import os
from dotenv import load_dotenv

load_dotenv()


def load_soap_settings():
    from .soap_client import SOAPSettings

    base_url = os.getenv("STARR_SOAP_URL", "https://d1zpa9eaxy19y4.cloudfront.net").strip()
    username = os.getenv("STARR_SOAP_USERNAME", "").strip()
    password = os.getenv("STARR_SOAP_PASSWORD", "").strip()
    return SOAPSettings(
        base_url=base_url,
        username=username,
        password=password,
        timeout_seconds=float(os.getenv("STARR_SOAP_TIMEOUT_SECONDS", "20")),
        max_retries=max(0, int(os.getenv("STARR_SOAP_MAX_RETRIES", "3"))),
    )
