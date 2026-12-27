from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx
import pytest

from app.integration.soap_client import (
    CORE_NS,
    SOAP_NS,
    SOAPClientError,
    SOAPFaultError,
    SOAPSettings,
    StarrSOAPClient,
    normalize_policy_response,
    stable_request_id,
)


def envelope(operation: str, children: str) -> bytes:
    return f'''<?xml version="1.0"?>
    <soapenv:Envelope xmlns:soapenv="{SOAP_NS}" xmlns:core="{CORE_NS}">
      <soapenv:Body><core:{operation}Response>{children}</core:{operation}Response></soapenv:Body>
    </soapenv:Envelope>'''.encode()


def fault(code: str, message: str = "fault") -> bytes:
    return f'''<?xml version="1.0"?>
    <soapenv:Envelope xmlns:soapenv="{SOAP_NS}">
      <soapenv:Body><soapenv:Fault><faultcode>soap:Server</faultcode>
      <faultstring>{message}</faultstring><detail>{code}</detail></soapenv:Fault></soapenv:Body>
    </soapenv:Envelope>'''.encode()


POLICY_XML = """
<Policy>
 <PolicyNumber>STH2400074</PolicyNumber><Plan>Starr Smart Health</Plan>
 <MemberName>Geeta Menon</MemberName><Age>52</Age><Gender>F</Gender>
 <DateOfBirth>1974-03-09</DateOfBirth><SumInsured>500000</SumInsured>
 <FirstPolicyStartDate>2024-06-01</FirstPolicyStartDate>
</Policy>"""


def settings(**overrides):
    values = dict(
        base_url="https://sandbox.example",
        username="sandbox",
        password="starr-sandbox",
        max_retries=2,
        retry_base_seconds=0,
    )
    values.update(overrides)
    return SOAPSettings(**values)


def make_client(handler):
    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport)
    return StarrSOAPClient(settings(), http_client=http, sleep=lambda _: None), http


def test_policy_login_and_normalized_get_policy():
    seen = []

    def handler(request):
        body = request.content.decode()
        seen.append((request.headers.get("SOAPAction"), body))
        if "<core:Login>" in body:
            return httpx.Response(200, content=envelope("Login", "<SessionToken>abc123</SessionToken>"))
        assert "<core:GetPolicy>" in body
        assert "<core:SessionToken>abc123</core:SessionToken>" in body
        return httpx.Response(200, content=envelope("GetPolicy", POLICY_XML))

    client, http = make_client(handler)
    try:
        result = client.get_policy("STH2400074")
    finally:
        client.close()
        http.close()

    assert result == {
        "policy_number": "STH2400074",
        "plan": "Starr Smart Health",
        "member_name": "Geeta Menon",
        "age": 52,
        "gender": "F",
        "date_of_birth": "1974-03-09",
        "sum_insured": 500000.0,
        "first_policy_start_date": "2024-06-01",
    }
    assert len(seen) == 2
    assert "/Login\"" in seen[0][0]
    assert "/GetPolicy\"" in seen[1][0]


def test_session_expired_relogs_and_retries_once():
    calls = {"login": 0, "policy": 0}

    def handler(request):
        body = request.content.decode()
        if "<core:Login>" in body:
            calls["login"] += 1
            token = f"token{calls['login']}"
            return httpx.Response(200, content=envelope("Login", f"<SessionToken>{token}</SessionToken>"))
        calls["policy"] += 1
        if calls["policy"] == 1:
            return httpx.Response(500, content=fault("SESSION_EXPIRED", "expired"))
        assert "<core:SessionToken>token2</core:SessionToken>" in body
        return httpx.Response(200, content=envelope("GetPolicy", POLICY_XML))

    client, http = make_client(handler)
    try:
        result = client.get_policy("STH2400074")
    finally:
        client.close()
        http.close()
    assert result["member_name"] == "Geeta Menon"
    assert calls == {"login": 2, "policy": 2}


def test_system_busy_retried_with_same_operation():
    calls = {"login": 0, "policy": 0}

    def handler(request):
        body = request.content.decode()
        if "<core:Login>" in body:
            calls["login"] += 1
            return httpx.Response(200, content=envelope("Login", "<SessionToken>t</SessionToken>"))
        calls["policy"] += 1
        if calls["policy"] == 1:
            return httpx.Response(500, content=fault("SYSTEM_BUSY", "busy"))
        return httpx.Response(200, content=envelope("GetPolicy", POLICY_XML))

    client, http = make_client(handler)
    try:
        assert client.get_policy("STH2400074")["policy_number"] == "STH2400074"
    finally:
        client.close()
        http.close()
    assert calls == {"login": 1, "policy": 2}


def test_get_policy_missing_required_field_fails_closed():
    def handler(request):
        if "<core:Login>" in request.content.decode():
            return httpx.Response(200, content=envelope("Login", "<SessionToken>t</SessionToken>"))
        return httpx.Response(200, content=envelope("GetPolicy", "<Policy><PolicyNumber>STH1</PolicyNumber></Policy>"))

    client, http = make_client(handler)
    try:
        with pytest.raises(SOAPClientError, match="missing required"):
            client.get_policy("STH1")
    finally:
        client.close()
        http.close()


def test_submit_decision_uses_stable_request_id_and_correct_amount():
    captured = {}

    def handler(request):
        body = request.content.decode()
        if "<core:Login>" in body:
            return httpx.Response(200, content=envelope("Login", "<SessionToken>t</SessionToken>"))
        captured["body"] = body
        return httpx.Response(200, content=envelope("SubmitClaimDecision", "<ReferenceNumber>REF-1</ReferenceNumber><Status>ACCEPTED</Status>"))

    client, http = make_client(handler)
    try:
        result = client.submit_claim_decision(
            claim_id="CLM001", decision="approve", payable_amount="51300", remarks="Payable as per policy"
        )
    finally:
        client.close()
        http.close()
    rid = stable_request_id("CLM001", "APPROVE", "51300.00")
    assert result == {
        "claim_id": "CLM001",
        "request_id": rid,
        "reference_number": "REF-1",
        "status": "ACCEPTED",
    }
    assert f"<core:RequestId>{rid}</core:RequestId>" in captured["body"]
    assert "<core:Decision>APPROVE</core:Decision>" in captured["body"]
    assert "<core:PayableAmount>51300.00</core:PayableAmount>" in captured["body"]


def test_same_decision_generates_same_request_id():
    first = stable_request_id("CLM001", "approve", "51300")
    second = stable_request_id("CLM001", "APPROVE", "51300.00")
    assert first == second


def test_different_decision_generates_different_request_id():
    assert stable_request_id("CLM001", "approve", 100) != stable_request_id("CLM001", "partial", 100)


def test_invalid_decision_rejected_before_network_call():
    client, http = make_client(lambda _: pytest.fail("network must not be called"))
    try:
        with pytest.raises(ValueError, match="decision must be"):
            client.submit_claim_decision(
                claim_id="CLM001", decision="maybe", payable_amount=100, remarks="x"
            )
    finally:
        client.close()
        http.close()


def test_normalize_policy_response_handles_pascal_and_snake_case():
    normalized = normalize_policy_response({
        "policy_number": "P1", "plan": "Starr Senior Care", "member_name": "A B",
        "age": "70", "sum_insured": "250000", "date_of_birth": "1956-01-01",
        "first_policy_start_date": "2020-01-01",
    })
    assert normalized["age"] == 70
    assert normalized["sum_insured"] == 250000.0


def test_session_refreshes_at_call_limit():
    calls = {"login": 0, "policy": 0}

    def handler(request):
        body = request.content.decode()
        if "<core:Login>" in body:
            calls["login"] += 1
            return httpx.Response(200, content=envelope("Login", f"<SessionToken>t{calls['login']}</SessionToken>"))
        calls["policy"] += 1
        return httpx.Response(200, content=envelope("GetPolicy", POLICY_XML))

    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport)
    client = StarrSOAPClient(settings(max_session_calls=1), http_client=http, sleep=lambda _: None)
    try:
        client.get_policy("STH2400074")
        client.get_policy("STH2400074")
    finally:
        client.close()
        http.close()
    assert calls["login"] == 2
    assert calls["policy"] == 2


def test_response_soap_fault_is_exposed():
    def handler(request):
        body = request.content.decode()
        if "<core:Login>" in body:
            return httpx.Response(200, content=envelope("Login", "<SessionToken>t</SessionToken>"))
        return httpx.Response(500, content=fault("POLICY_NOT_FOUND", "No such policy"))

    client, http = make_client(handler)
    try:
        with pytest.raises(SOAPFaultError) as exc:
            client.get_policy("BAD")
    finally:
        client.close()
        http.close()
    assert exc.value.code == "POLICY_NOT_FOUND"
