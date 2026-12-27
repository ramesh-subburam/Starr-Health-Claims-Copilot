from __future__ import annotations

import hashlib
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Callable

import httpx

SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
CORE_NS = "http://starrhealth.example/core/v1"
NS = {"soap": SOAP_NS, "core": CORE_NS}


class SOAPClientError(RuntimeError):
    """Transport, XML or response-shape error from the SOAP core."""


class SOAPFaultError(SOAPClientError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"SOAP fault {code}: {message}")


@dataclass(frozen=True)
class SOAPSettings:
    base_url: str
    username: str
    password: str
    timeout_seconds: float = 20.0
    max_retries: int = 3
    session_ttl_seconds: float = 300.0
    max_session_calls: int = 25
    retry_base_seconds: float = 0.5

    @property
    def endpoint(self) -> str:
        value = self.base_url.rstrip("/")
        return value if value.endswith("/core") else f"{value}/core"


class StarrSOAPClient:
    """SOAP 1.1 client with session refresh and bounded retries.

    A single instance should be used by one worker/process. Do not share it
    across processes. The `RequestId` used for submission is deterministic so
    retries and process restarts can safely repeat the same submission.
    """

    def __init__(
        self,
        settings: SOAPSettings,
        *,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not settings.base_url.strip():
            raise ValueError("SOAP base_url is required")
        if not settings.username or not settings.password:
            raise ValueError("SOAP username and password are required")
        if settings.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        self.settings = settings
        self._http = http_client or httpx.Client(timeout=settings.timeout_seconds)
        self._owns_http = http_client is None
        self._sleep = sleep
        self._monotonic = monotonic
        self._session_token: str | None = None
        self._session_created_at = 0.0
        self._session_calls = 0

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "StarrSOAPClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def session_token(self) -> str | None:
        return self._session_token

    def login(self) -> str:
        """Explicitly authenticate and return the current session token."""
        self._login_with_retry()
        assert self._session_token is not None
        return self._session_token

    def get_policy(self, policy_number: str) -> dict[str, Any]:
        if not policy_number or not policy_number.strip():
            raise ValueError("policy_number is required")
        response = self._call(
            "GetPolicy",
            {"PolicyNumber": policy_number.strip()},
        )
        policy = _find_element(response, "Policy")
        if policy is None:
            # Some SOAP implementations return the policy properties directly.
            policy = response
        raw = {
            "PolicyNumber": _find_text(policy, "PolicyNumber"),
            "Plan": _find_text(policy, "Plan"),
            "MemberName": _find_text(policy, "MemberName"),
            "Age": _find_text(policy, "Age"),
            "Gender": _find_text(policy, "Gender"),
            "DateOfBirth": _find_text(policy, "DateOfBirth"),
            "SumInsured": _find_text(policy, "SumInsured"),
            "FirstPolicyStartDate": _find_text(policy, "FirstPolicyStartDate"),
        }
        required = ("PolicyNumber", "Plan", "MemberName", "SumInsured", "FirstPolicyStartDate")
        missing = [key for key in required if raw[key] in (None, "")]
        if missing:
            raise SOAPClientError(
                "GetPolicy response is missing required field(s): " + ", ".join(missing)
            )
        return normalize_policy_response(raw)

    def get_claim_status(self, claim_id: str) -> dict[str, Any]:
        if not claim_id or not claim_id.strip():
            raise ValueError("claim_id is required")
        response = self._call("GetClaimStatus", {"ClaimId": claim_id.strip()})
        return {
            "claim_id": claim_id.strip(),
            "status": _find_text(response, "Status"),
            "reference_number": _find_text(response, "ReferenceNumber"),
            "payable_amount": _optional_decimal(_find_text(response, "PayableAmount")),
        }

    def submit_claim_decision(
        self,
        *,
        claim_id: str,
        decision: str,
        payable_amount: int | float | str | Decimal,
        remarks: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Submit an adjudication decision with a stable idempotency key."""
        decision_upper = str(decision).strip().upper()
        if decision_upper not in {"APPROVE", "PARTIAL", "REJECT", "QUERY"}:
            raise ValueError("decision must be approve, partial, reject or query")
        if not claim_id or not claim_id.strip():
            raise ValueError("claim_id is required")
        amount = _to_money(payable_amount)
        if amount < 0:
            raise ValueError("payable_amount cannot be negative")
        rid = request_id or stable_request_id(claim_id, decision_upper, amount)
        response = self._call(
            "SubmitClaimDecision",
            {
                "ClaimId": claim_id.strip(),
                "Decision": decision_upper,
                "PayableAmount": f"{amount:.2f}",
                "Remarks": remarks or "",
                "RequestId": rid,
            },
        )
        return {
            "claim_id": claim_id.strip(),
            "request_id": rid,
            "reference_number": _find_text(response, "ReferenceNumber"),
            "status": _find_text(response, "Status"),
        }

    def _session_is_stale(self) -> bool:
        if not self._session_token:
            return True
        age = self._monotonic() - self._session_created_at
        # Refresh slightly before the documented five-minute expiry.
        return age >= min(self.settings.session_ttl_seconds - 5.0, 295.0) or (
            self._session_calls >= self.settings.max_session_calls
        )

    def _ensure_session(self) -> None:
        if self._session_is_stale():
            self._login_with_retry()

    def _login_with_retry(self) -> None:
        last_error: Exception | None = None
        for attempt in range(self.settings.max_retries + 1):
            try:
                root = self._raw_call(
                    "Login",
                    {"Username": self.settings.username, "Password": self.settings.password},
                )
                token = _find_text(root, "SessionToken")
                if not token:
                    raise SOAPClientError("Login response did not contain SessionToken")
                self._session_token = token
                self._session_created_at = self._monotonic()
                self._session_calls = 0
                return
            except SOAPFaultError as exc:
                last_error = exc
                if exc.code != "SYSTEM_BUSY" or attempt >= self.settings.max_retries:
                    raise
                self._sleep(self.settings.retry_base_seconds * (2**attempt))
            except (httpx.HTTPError, SOAPClientError) as exc:
                last_error = exc
                if isinstance(exc, SOAPFaultError) or attempt >= self.settings.max_retries:
                    raise
                self._sleep(self.settings.retry_base_seconds * (2**attempt))
        raise SOAPClientError(f"Login failed: {last_error}")

    def _call(self, operation: str, fields: dict[str, str]) -> ET.Element:
        session_retried = False
        busy_retries = 0
        while True:
            self._ensure_session()
            payload = {"SessionToken": self._session_token or "", **fields}
            self._session_calls += 1
            try:
                return self._raw_call(operation, payload)
            except SOAPFaultError as exc:
                if exc.code == "SESSION_EXPIRED" and not session_retried:
                    self._session_token = None
                    self._login_with_retry()
                    session_retried = True
                    continue
                if exc.code == "SYSTEM_BUSY" and busy_retries < self.settings.max_retries:
                    self._sleep(self.settings.retry_base_seconds * (2**busy_retries))
                    busy_retries += 1
                    continue
                raise

    def _raw_call(self, operation: str, fields: dict[str, str]) -> ET.Element:
        envelope = _build_envelope(operation, fields)
        action = f"{CORE_NS}/{operation}"
        try:
            response = self._http.post(
                self.settings.endpoint,
                content=envelope,
                headers={
                    "Content-Type": "text/xml; charset=utf-8",
                    "SOAPAction": f'"{action}"',
                },
                timeout=self.settings.timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise SOAPClientError(f"SOAP transport error during {operation}: {exc}") from exc
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            raise SOAPClientError(
                f"SOAP server returned non-XML response for {operation} (HTTP {response.status_code})"
            ) from exc
        fault = _find_element(root, "Fault")
        if fault is not None:
            code = _find_text(fault, "faultcode") or _find_text(fault, "Code") or "SOAP_FAULT"
            message = _find_text(fault, "faultstring") or _find_text(fault, "Text") or "Unspecified SOAP fault"
            # Some SOAP stacks put the application fault token in detail text.
            detail_text = " ".join((fault.itertext()))
            for known in ("SESSION_EXPIRED", "SYSTEM_BUSY", "POLICY_NOT_FOUND", "INVALID_REQUEST"):
                if known in detail_text:
                    code = known
                    break
            raise SOAPFaultError(code, message)
        if response.status_code >= 400:
            raise SOAPClientError(f"HTTP {response.status_code} from SOAP operation {operation}")
        return root


def _build_envelope(operation: str, fields: dict[str, str]) -> bytes:
    ET.register_namespace("soapenv", SOAP_NS)
    ET.register_namespace("core", CORE_NS)
    envelope = ET.Element(f"{{{SOAP_NS}}}Envelope")
    ET.SubElement(envelope, f"{{{SOAP_NS}}}Header")
    body = ET.SubElement(envelope, f"{{{SOAP_NS}}}Body")
    op = ET.SubElement(body, f"{{{CORE_NS}}}{operation}")
    for name, value in fields.items():
        child = ET.SubElement(op, f"{{{CORE_NS}}}{name}")
        child.text = str(value)
    return ET.tostring(envelope, encoding="utf-8", xml_declaration=True)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_element(root: ET.Element, name: str) -> ET.Element | None:
    for element in root.iter():
        if _local_name(element.tag) == name:
            return element
    return None


def _find_text(root: ET.Element, name: str) -> str | None:
    element = _find_element(root, name)
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _to_money(value: int | float | str | Decimal) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("payable_amount must be a valid number") from exc
    if not amount.is_finite():
        raise ValueError("payable_amount must be finite")
    return amount


def _optional_decimal(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(Decimal(value.strip()))
    except InvalidOperation:
        return None


def normalize_policy_response(raw: dict[str, Any]) -> dict[str, Any]:
    """Map SOAP's PascalCase fields into keys expected by the Stage 4 engine."""
    def get(*names: str) -> Any:
        for name in names:
            if raw.get(name) not in (None, ""):
                return raw[name]
        return None

    age = get("Age", "age")
    sum_insured = get("SumInsured", "sum_insured")
    return {
        "policy_number": get("PolicyNumber", "policy_number"),
        "plan": get("Plan", "plan"),
        "member_name": get("MemberName", "member_name"),
        "age": int(age) if age not in (None, "") else None,
        "gender": get("Gender", "gender"),
        "date_of_birth": get("DateOfBirth", "date_of_birth"),
        "sum_insured": float(Decimal(str(sum_insured))) if sum_insured not in (None, "") else None,
        "first_policy_start_date": get("FirstPolicyStartDate", "first_policy_start_date"),
    }


def stable_request_id(claim_id: str, decision: str, payable_amount: Any) -> str:
    """Stable across retries/restarts for the same claim outcome."""
    amount = _to_money(payable_amount)
    canonical = f"{claim_id.strip()}|{decision.strip().upper()}|{amount:.2f}"
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
    return f"starr-{digest}"
