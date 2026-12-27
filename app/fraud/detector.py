from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

DATE_PATTERNS = (
    "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%d %b %Y", "%d %B %Y",
)


def _value(fields: dict[str, Any], key: str) -> Any:
    raw = fields.get(key)
    return raw.get("value") if isinstance(raw, dict) and "value" in raw else raw


def _parse_date(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    text = str(raw).strip()
    for fmt in DATE_PATTERNS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _pages(claim: dict[str, Any]) -> list[dict[str, Any]]:
    pages = claim.get("pages") or []
    return [p for p in pages if isinstance(p, dict)]


def _bill_pages(claim: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in _pages(claim) if str(p.get("document_type", "")).lower() == "bill"]


def _bill_identity(page: dict[str, Any]) -> tuple[str, str] | None:
    """Return conservative (provider, invoice-number) identity from OCR text."""
    text = str(page.get("text", ""))
    invoice_patterns = (
        r"(?im)^\s*(?:bill\s*(?:no|number|na)|invoice\s*(?:no|number)|invoice\s*#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]{3,})\s*$",
        r"(?im)^\s*(?:bill\s*(?:no|number|na)|invoice\s*(?:no|number)|invoice\s*#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]{3,})",
    )
    invoice = None
    for pattern in invoice_patterns:
        match = re.search(pattern, text)
        if match:
            invoice = _norm(match.group(1)).replace(" ", "")
            break
    if not invoice:
        return None

    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]
    provider = ""
    for line in lines[:8]:
        low = line.lower()
        if any(token in low for token in ("hospital", "clinic", "medical centre", "medical center")):
            provider = _norm(line)
            break
    if not provider and lines:
        # Avoid treating generic headers as a provider name.
        first = _norm(lines[0])
        if first not in {"final bill invoice", "invoice", "final bill"}:
            provider = first
    if not provider:
        return None
    return provider, invoice


def _name_candidates(claim: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Extract only plausible names from explicit person-name labels.

    Earlier logic treated lines such as "Patient presented with symptoms..." as
    names because the label delimiter was optional and the capture was unbounded.
    """
    candidates: list[tuple[str, dict[str, Any]]] = []
    fields = claim.get("fields") or {}
    main_name = _value(fields, "patient_name")
    if main_name:
        ev = fields.get("patient_name", {}).get("evidence") if isinstance(fields.get("patient_name"), dict) else None
        candidates.append((str(main_name), ev or {}))

    labels = re.compile(
        r"^\s*(?:patient\s+name|name\s+of\s+patient|insured\s+name|member\s+name|patient|member|name)\s*[:#]\s*(.*?)\s*$",
        re.I,
    )
    stop = re.compile(r"\s+(?:age\s*/?\s*sex|age\b|sex\b|policy\s+no\b|admitted\b|discharged\b|collected\b|dob\b|date\b).*?$", re.I)
    blocked = {
        "presented", "symptoms", "patient", "diagnosis", "procedure", "history",
        "medical", "management", "recovery", "uneventful", "discharged", "stable",
        "condition", "review", "after", "days", "pneumonia", "cataract", "fracture",
        "typhoid", "dengue", "fever", "acute", "collected", "haemoglobin",
    }
    for page in _pages(claim):
        text = str(page.get("text", ""))
        for line in text.splitlines():
            match = labels.match(line)
            if not match:
                continue
            name = re.sub(r"\s+", " ", stop.split(match.group(1))[0]).strip(" .:-")
            tokens = name.split()
            if not 2 <= len(tokens) <= 4:
                continue
            norm_tokens = [_norm(token) for token in tokens]
            if any(not token or token in blocked for token in norm_tokens):
                continue
            if not all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]*", token) for token in tokens):
                continue
            candidates.append((name, {
                "source_file": page.get("source_file"),
                "page_number": page.get("page_number"),
                "matched_text": line[:240],
            }))

    dedup: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for name, evidence in candidates:
        key = (_norm(name), str(evidence.get("source_file", "")))
        if key[0]:
            dedup[key] = (name, evidence)
    return list(dedup.values())


def _names_conflict(claim: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    candidates = _name_candidates(claim)
    if len(candidates) < 2:
        return False, []
    # The longest non-noisy name is used as the comparison anchor. Token
    # overlap tolerates middle initials and OCR punctuation without masking
    # a genuine first/last-name disagreement.
    anchor = max(candidates, key=lambda item: len(_norm(item[0]).split()))
    anchor_tokens = set(_norm(anchor[0]).split())
    conflicts = []
    for name, evidence in candidates:
        tokens = set(_norm(name).split())
        if name == anchor[0]:
            continue
        overlap = len(tokens & anchor_tokens) / max(1, min(len(tokens), len(anchor_tokens)))
        if overlap < 0.5:
            conflicts.append({"name": name, "evidence": evidence})
    if conflicts:
        conflicts.append({"name": anchor[0], "evidence": anchor[1]})
    return bool(conflicts), conflicts


def _extract_doc_ages_and_dob(claim: dict[str, Any]) -> tuple[list[tuple[int, dict[str, Any]]], list[tuple[date, dict[str, Any]]]]:
    ages: list[tuple[int, dict[str, Any]]] = []
    dobs: list[tuple[date, dict[str, Any]]] = []
    age_patterns = (
        r"(?im)\bage\s*[:\-]?\s*(\d{1,3})\s*(?:years?|yrs?\b)?",
        r"(?im)\bage\s*/\s*sex\s*[:\-]?\s*(\d{1,3})\s*[MF]\b",
        r"(?im)\bage\s*[:\-]?\s*(\d{1,3})\s*[MF]\b",
    )
    for page in _pages(claim):
        text = str(page.get("text", ""))
        evidence_base = {"source_file": page.get("source_file"), "page_number": page.get("page_number")}
        for pattern in age_patterns:
            for match in re.finditer(pattern, text):
                age = int(match.group(1))
                if 0 <= age <= 120:
                    ages.append((age, {**evidence_base, "matched_text": match.group(0)[:120]}))
        # DOB may appear on the same line or on the next OCR line after the label.
        dob_match = re.search(r"(?im)\b(?:dob|date\s+of\s+birth)\b\s*[:\-]?\s*(?:\n\s*)?(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})", text)
        if dob_match:
            parsed = _parse_date(dob_match.group(1))
            if parsed:
                dobs.append((parsed, {**evidence_base, "matched_text": dob_match.group(0)[:120]}))
    return ages, dobs


def _age_at(dob: date, on_date: date) -> int:
    return on_date.year - dob.year - ((on_date.month, on_date.day) < (dob.month, dob.day))


def _impossible_dates(claim: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    fields = claim.get("fields") or {}
    admission = _parse_date(_value(fields, "admission_date"))
    discharge = _parse_date(_value(fields, "discharge_date"))
    reasons: list[dict[str, Any]] = []
    if admission and discharge and discharge < admission:
        reasons.append({"type": "discharge_before_admission", "admission_date": admission.isoformat(), "discharge_date": discharge.isoformat(), "source": "normalized_claim_fields"})

    # Read labelled values from every source page. A claim can have one
    # internally plausible document and a second document with impossible
    # dates; checking only the selected normalized fields would miss that.
    admissions: set[str] = set()
    discharges: set[str] = set()
    admission_labels = ("date of admission", "admission date", "admit date", "admitted on", "date admitted")
    discharge_labels = ("date of discharge", "discharge date", "discharged on", "date discharged")
    date_re = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})\b")
    for page in _pages(claim):
        lines = str(page.get("text", "")).splitlines()
        for index, line in enumerate(lines):
            low = line.lower()
            label_type = None
            if any(label in low for label in admission_labels):
                label_type = "admission"
            elif any(label in low for label in discharge_labels):
                label_type = "discharge"
            if not label_type:
                continue
            window_parts = [line]
            for follow_index in range(index + 1, min(index + 3, len(lines))):
                follow_line = lines[follow_index]
                follow_low = follow_line.lower()
                if any(label in follow_low for label in admission_labels + discharge_labels):
                    break
                window_parts.append(follow_line)
            window = " ".join(window_parts)
            parsed = [_parse_date(m.group(0)) for m in date_re.finditer(window)]
            values = {d.isoformat() for d in parsed if d}
            if label_type == "admission":
                admissions.update(values)
            else:
                discharges.update(values)

    if len(admissions) > 1:
        reasons.append({"type": "conflicting_admission_dates", "values": sorted(admissions)})
    if len(discharges) > 1:
        reasons.append({"type": "conflicting_discharge_dates", "values": sorted(discharges)})

    # Any source explicitly stating a discharge earlier than an admission is
    # a date-integrity conflict, even if the best-selected fields look valid.
    inversions = [
        {"admission_date": a, "discharge_date": d}
        for a in sorted(admissions)
        for d in sorted(discharges)
        if _parse_date(d) and _parse_date(a) and _parse_date(d) < _parse_date(a)
    ]
    if inversions and not any(r.get("type") == "source_date_order_conflict" for r in reasons):
        reasons.append({"type": "source_date_order_conflict", "conflicts": inversions})

    return bool(reasons), reasons


def _total_mismatch(claim: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    fields = claim.get("fields") or {}
    total = _value(fields, "total_billed")
    lines = fields.get("line_items") or []
    if total is None or not lines:
        return False, None
    try:
        total_value = round(float(total), 2)
        line_sum = round(sum(float(line.get("amount", 0) or 0) for line in lines), 2)
    except (TypeError, ValueError):
        return False, None
    # OCR can introduce sub-rupee rounding tails (for example 4,800.90 vs
    # 4,800.00). These are normalized by ingestion and are not fraud signals.
    # A material discrepancy greater than ₹1.00 remains a review signal.
    mismatch = abs(total_value - line_sum) > 1.00
    if not mismatch:
        return False, None
    return True, {"invoice_total": total_value, "line_items_sum": line_sum, "difference": round(total_value - line_sum, 2)}


def _claim_bill_hashes(claim: dict[str, Any]) -> set[str]:
    return {str(p.get("file_sha256")) for p in _bill_pages(claim) if p.get("file_sha256")}


def _duplicate_bill(claim: dict[str, Any], other_claims: Iterable[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    current_id = str(claim.get("claim_id", "UNKNOWN"))
    current_hashes = _claim_bill_hashes(claim)
    current_identities = {_bill_identity(p) for p in _bill_pages(claim)} - {None}
    matches: list[dict[str, Any]] = []
    for other in other_claims:
        other_id = str(other.get("claim_id", "UNKNOWN"))
        if other_id == current_id:
            continue
        other_hashes = _claim_bill_hashes(other)
        shared_hashes = sorted(current_hashes & other_hashes)
        for shared in shared_hashes:
            matches.append({"other_claim_id": other_id, "match_type": "identical_bill_file_sha256", "file_sha256": shared})
        for page in _bill_pages(other):
            identity = _bill_identity(page)
            if identity and identity in current_identities and not shared_hashes:
                matches.append({
                    "other_claim_id": other_id,
                    "match_type": "same_provider_and_invoice_number",
                    "provider": identity[0],
                    "invoice_number": identity[1],
                    "source_file": page.get("source_file"),
                })
    return bool(matches), matches


def analyze_claim(claim: dict[str, Any], other_claims: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """Generate explainable M4 signals; never auto-reject a claim.

    Flags deliberately use the contract values expected by the competition:
    duplicate_bill, impossible_dates, total_mismatch, name_age_mismatch.
    """
    flags: list[str] = []
    reasons: dict[str, Any] = {}
    duplicate, duplicate_matches = _duplicate_bill(claim, other_claims)
    if duplicate:
        flags.append("duplicate_bill")
        reasons["duplicate_bill"] = duplicate_matches

    impossible, date_reasons = _impossible_dates(claim)
    if impossible:
        flags.append("impossible_dates")
        reasons["impossible_dates"] = date_reasons

    mismatch, mismatch_detail = _total_mismatch(claim)
    if mismatch:
        flags.append("total_mismatch")
        reasons["total_mismatch"] = mismatch_detail

    name_conflict, name_details = _names_conflict(claim)
    ages, dobs = _extract_doc_ages_and_dob(claim)
    admission = _parse_date(_value(claim.get("fields") or {}, "admission_date"))
    age_conflicts: list[dict[str, Any]] = []
    if dobs and admission:
        expected_ages = {_age_at(dob, admission) for dob, _ in dobs}
        for age, evidence in ages:
            if not any(abs(age - expected) <= 1 for expected in expected_ages):
                age_conflicts.append({"document_age": age, "expected_age_from_dob": sorted(expected_ages), "evidence": evidence})
    elif len({age for age, _ in ages}) > 1:
        distinct_ages = sorted({age for age, _ in ages})
        if distinct_ages[-1] - distinct_ages[0] > 1:
            age_conflicts.append({"document_ages": distinct_ages, "evidence": [evidence for _, evidence in ages]})
    if name_conflict or age_conflicts:
        flags.append("name_age_mismatch")
        reasons["name_age_mismatch"] = {"name_conflicts": name_details, "age_conflicts": age_conflicts}

    # Review requirement is separate from allegation: no flag directly denies.
    return {
        "claim_id": str(claim.get("claim_id", "UNKNOWN")),
        "fraud_flags": flags,
        "reasons": reasons,
        "review_required": bool(flags),
        "automated_disposition": "query" if flags else "no_fraud_signal_detected",
        "disclaimer": "Signals require officer review; they are not a finding of fraud and must not independently trigger claim rejection.",
    }


def analyze_claim_directory(processed_dir: Path, claim_id: str) -> dict[str, Any]:
    """Analyze one processed claim against all other processed claim JSON files."""
    target = processed_dir / f"{claim_id}.json"
    if not target.is_file():
        raise FileNotFoundError(target)
    claim = json.loads(target.read_text(encoding="utf-8"))
    others = []
    for path in sorted(processed_dir.glob("CLM*.json")):
        if path == target or path.name.endswith("_adjudication.json") or path.name.endswith("_policy.json"):
            continue
        try:
            other = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(other, dict) and "pages" in other:
            others.append(other)
    return analyze_claim(claim, others)


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze fraud and document-quality signals")
    parser.add_argument("--claim-file", type=Path, required=True)
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    claim = json.loads(args.claim_file.read_text(encoding="utf-8"))
    others = []
    for path in sorted(args.processed_dir.glob("CLM*.json")):
        if path.resolve() == args.claim_file.resolve() or path.name.endswith(("_adjudication.json", "_policy.json")):
            continue
        try:
            other = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(other, dict) and "pages" in other:
            others.append(other)
    result = analyze_claim(claim, others)
    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
        print(f"Saved: {args.output}")
    print(rendered)


if __name__ == "__main__":
    main()
