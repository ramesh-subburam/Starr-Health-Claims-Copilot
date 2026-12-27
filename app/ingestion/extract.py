from __future__ import annotations

import re
from difflib import SequenceMatcher
from datetime import datetime
from typing import Any

DATE_PATTERNS = [
    re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b"),
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
    re.compile(r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b"),
]

PERSON_BLOCKLIST = {
    "presented", "symptoms", "patient", "diagnosis", "procedure", "history",
    "medical", "management", "recovery", "uneventful", "discharged",
    "stable", "condition", "review", "after", "days", "pneumonia",
    "cataract", "fracture", "typhoid", "dengue", "fever", "acute",
}


def _normalise_date(raw: str) -> str | None:
    candidates = ["%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%m-%d-%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y"]
    for fmt in candidates:
        try:
            parsed = datetime.strptime(raw.strip(), fmt)
            if parsed.year < 1900 or parsed.year > 2100:
                return None
            return parsed.date().isoformat()
        except ValueError:
            continue
    for fmt in ("%d/%m/%y", "%d-%m-%y"):
        try:
            parsed = datetime.strptime(raw.strip(), fmt)
            if parsed.year < 1900 or parsed.year > 2100:
                return None
            return parsed.date().isoformat()
        except ValueError:
            continue
    return None


def _find_labeled_value(text: str, labels: tuple[str, ...], max_len: int = 120) -> str | None:
    """Find values only after an explicit delimiter; avoids 'Patient presented…' false matches."""
    for label in labels:
        pattern = re.compile(
            rf"(?im)^\s*(?:{label})\s*[:#]\s*([^\r\n]{{2,{max_len}}})"
        )
        match = pattern.search(text)
        if match:
            value = match.group(1).strip(" :\t-|;")
            if value:
                return value
    return None


def _date_near_label(text: str, labels: tuple[str, ...]) -> str | None:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        low = line.lower()
        if any(re.search(label, low) for label in labels):
            window = " ".join(lines[index : min(index + 3, len(lines))])
            for date_pattern in DATE_PATTERNS:
                match = date_pattern.search(window)
                if match:
                    normalized = _normalise_date(match.group(1))
                    if normalized:
                        return normalized
    return None


def _money(raw: str) -> int | float | None:
    """Parse INR amounts, tolerating OCR spacing such as '107 , 800.00'."""
    cleaned = str(raw or "").replace("₹", "").replace("INR", "")
    cleaned = re.sub(r"(?i)Rs\.?", "", cleaned)
    cleaned = re.sub(r"(?<=\d)\s*,\s*(?=\d{3}(?:\D|$))", ",", cleaned)
    cleaned = re.sub(r"(?<=\d)\s+(?=\d{3}(?:\.\d{1,2})?\b)", "", cleaned)
    cleaned = cleaned.replace(",", "")
    match = re.search(r"-?\d+(?:\.\d{1,2})?", cleaned)
    if not match:
        return None
    try:
        value = round(float(match.group(0)), 2)
        return int(value) if value.is_integer() else value
    except ValueError:
        return None


def _is_bill_page(page: dict[str, Any]) -> bool:
    if str(page.get("document_type", "")).strip().lower() == "bill":
        return True
    text = str(page.get("text", ""))
    return bool(re.search(r"\b(?:final\s+bill|invoice)\b", text, re.I))


def _find_total_billed(text: str) -> float | None:
    """Only parse an explicit invoice-total row; never 'Total WBC' or lab measurements."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    patterns = (
        re.compile(r"^\s*(?:grand\s+)?total(?:\s+(?:bill|amount|charges))?\s*[:\-]?\s*(.*)$", re.I),
        re.compile(r"^\s*(?:net\s+payable|amount\s+payable|bill\s+amount)\s*[:\-]?\s*(.*)$", re.I),
    )
    for index, line in enumerate(lines):
        for pattern in patterns:
            match = pattern.match(line)
            if not match:
                continue
            tail = match.group(1).strip()
            amount = _money(tail)
            if amount is None and index + 1 < len(lines):
                amount = _money(lines[index + 1])
            if amount is not None:
                return float(amount)
    return None


def _normalise_diagnosis(raw: str) -> str:
    cleaned = re.sub(r"\s*\([A-Z]\d{2}(?:\.\d+)?\)\s*$", "", raw.strip(), flags=re.I)
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalise_name_candidate(raw: str) -> str | None:
    value = re.sub(r"\s+", " ", raw).strip(" .,:;|-")
    tokens = value.split()
    if not 2 <= len(tokens) <= 4:
        return None
    normalised = [re.sub(r"[^A-Za-z'-]", "", token).lower() for token in tokens]
    if any(not token or token in PERSON_BLOCKLIST for token in normalised):
        return None
    # A person-name field should consist of alphabetic name tokens, not narrative.
    if not all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]*", token) for token in tokens):
        return None
    return value


def _patient_name_candidates(pages: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any], int]]:
    candidates: list[tuple[str, dict[str, Any], int]] = []
    # The priority is deliberate: bill/discharge/member records outrank prescriptions.
    priority = {"id": 5, "bill": 4, "discharge": 4, "other": 2, "prescription": 1}
    label_re = re.compile(
        r"^\s*(?:patient\s+name|name\s+of\s+patient|insured\s+name|member\s+name|patient|member|name)\s*[:#]\s*(.*?)\s*$",
        re.I,
    )
    stop_re = re.compile(r"\s+(?:age\s*/?\s*sex|age\b|sex\b|policy\s+no\b|admitted\b|discharged\b|collected\b|dob\b|date\b).*?$", re.I)
    for page in pages:
        doc_type = str(page.get("document_type", "other")).lower()
        rank = priority.get(doc_type, 0)
        for line in str(page.get("text", "")).splitlines():
            match = label_re.match(line)
            if not match:
                continue
            raw = stop_re.split(match.group(1))[0]
            name = _normalise_name_candidate(raw)
            if name:
                evidence = {
                    "source_file": page.get("source_file"),
                    "page_number": page.get("page_number"),
                    "matched_text": line.strip()[:300],
                    "extraction_method": page.get("extraction_method"),
                }
                candidates.append((name, evidence, rank))
    return candidates


def _invoice_identity(page: dict[str, Any]) -> tuple[str, str] | None:
    text = str(page.get("text", ""))
    match = re.search(
        r"(?im)^\s*(?:bill\s*(?:no|number|na)|invoice\s*(?:no|number|#))\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]{3,})",
        text,
    )
    if not match:
        return None
    invoice = re.sub(r"[^A-Z0-9]", "", match.group(1).upper())
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]
    provider = re.sub(r"[^a-z0-9]+", " ", lines[0].lower()).strip() if lines else ""
    if not provider:
        return None
    return provider, invoice


def _parse_full_page_bill_rows(text: str, page: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    # Separators introduced by OCR between a description and its amount are removed.
    rows = [line.strip() for line in text.splitlines()]
    amount_pattern = re.compile(
        r"^(?P<description>[A-Za-z][A-Za-z0-9 /().&+\-]{1,90}?)\s+"
        r"(?:₹|INR\s*|Rs\.?\s*)?(?P<amount>\d{1,3}(?:\s*,\s*\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*[:;|.]?$",
        re.I,
    )
    amount_only = re.compile(r"^\s*(?:₹|INR\s*|Rs\.?\s*)?(\d{1,3}(?:\s*,\s*\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*[:;|.]?\s*$", re.I)
    description_only = re.compile(r"^[A-Za-z][A-Za-z0-9 /().&+\-]{1,90}?[.:;|]?$")
    excluded_starts = ("total", "grand total", "subtotal", "net payable", "amount payable", "balance")

    def append(description: str, raw_amount: str, matched: str) -> None:
        amount = _money(raw_amount)
        description = re.sub(r"\s+", " ", description).strip(" .:;|-")
        if amount is None or not description or description.lower().startswith(excluded_starts):
            return
        items.append({
            "description": description,
            "amount": amount,
            "evidence": {
                "source_file": page.get("source_file"),
                "page_number": page.get("page_number"),
                "matched_text": matched[:300],
                "extraction_method": page.get("extraction_method"),
            },
        })

    index = 0
    while index < len(rows):
        raw_line = rows[index]
        if not raw_line:
            index += 1
            continue
        line = re.sub(r"\s+[;|:]\s+(?=(?:₹|INR\s*|Rs\.?\s*)?\d)", " ", raw_line)
        line = re.sub(r"[\s:;|]+$", "", line).strip()
        low = line.lower()
        if low.startswith(excluded_starts):
            index += 1
            continue
        match = amount_pattern.match(line)
        if match:
            append(match.group("description"), match.group("amount"), raw_line)
            index += 1
            continue
        # OCR frequently places a description and its amount on adjacent rows.
        if description_only.match(line) and index + 1 < len(rows):
            desc = re.sub(r"[.:;|]+$", "", line).strip()
            next_match = amount_only.match(rows[index + 1])
            if next_match and not desc.lower().startswith(excluded_starts):
                append(desc, next_match.group(1), raw_line + " | " + rows[index + 1])
                index += 2
                continue
        index += 1
    return items



def _parse_bill_rows(text: str, page: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse bill rows, tolerating minor leading/trailing OCR artifacts.

    The high-resolution PSM-4 table pass often returns a clean row label and
    amount but may retain stray punctuation or words after the amount. We use
    the right-most amount token on each row and retain the exact OCR line as
    evidence. Separate description/amount lines are also supported.
    """
    items: list[dict[str, Any]] = []
    rows = [str(line).strip() for line in text.splitlines()]
    amount_token = re.compile(
        r"(?<![A-Za-z])(?:₹\s*|INR\s*|Rs\.?\s*)?"
        r"(?P<amount>\d{1,3}(?:\s*,\s*\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)",
        re.I,
    )
    amount_only = re.compile(
        r"^\s*(?:₹\s*|INR\s*|Rs\.?\s*)?"
        r"(\d{1,3}(?:\s*,\s*\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
        r"\s*[:;|.]?\s*$",
        re.I,
    )
    excluded_starts = (
        "total", "grand total", "subtotal", "net payable", "amount payable",
        "balance", "particulars", "description", "amount (", "amount rs",
    )

    def append(description: str, raw_amount: str, matched: str) -> None:
        amount = _money(raw_amount)
        description = re.sub(r"\s+", " ", description).strip(" .:;|-_~\"'`|")
        description = re.sub(r"^[^A-Za-z]+", "", description).strip()
        if amount is None or len(description) < 2:
            return
        if description.lower().startswith(excluded_starts):
            return
        # Avoid treating obvious non-item table labels as charge rows.
        if re.fullmatch(r"(?i)(?:amount|particulars|description|qty|quantity)", description):
            return
        items.append({
            "description": description,
            "amount": amount,
            "evidence": {
                "source_file": page.get("source_file"),
                "page_number": page.get("page_number"),
                "matched_text": matched[:300],
                "extraction_method": page.get("extraction_method"),
            },
        })

    index = 0
    while index < len(rows):
        raw_line = rows[index]
        if not raw_line:
            index += 1
            continue
        line = raw_line.strip()
        # Tesseract sometimes separates a two-digit decimal group with a space:
        # "600 00" is normalized to "600.00" before parsing.
        line = re.sub(r"(?<=\d)\s+(\d{2})\s*[|.]?\s*$", r".\1", line)
        cleaned_start = re.sub(r"^[^A-Za-z]+", "", line).strip()
        low = cleaned_start.lower()
        if low.startswith(excluded_starts):
            index += 1
            continue

        matches = list(amount_token.finditer(line))
        if matches:
            # Select the right-most monetary token; trailing OCR debris after
            # the amount is ignored, while the text before it supplies the item.
            match = matches[-1]
            description = line[:match.start()]
            description = re.sub(r"[\s:;|_~\"'`—–-]+$", "", description)
            description = re.sub(r"^[^A-Za-z]+", "", description).strip()
            if description and not description.lower().startswith(excluded_starts):
                append(description, match.group("amount"), raw_line)
                index += 1
                continue

        # Handle layouts where a description and its amount occupy adjacent rows.
        if index + 1 < len(rows) and re.match(r"^[A-Za-z][A-Za-z0-9 /().&+\-]{1,90}[.:;|]?$", cleaned_start):
            next_line = re.sub(r"(?<=\d)\s+(\d{2})\s*[|.]?\s*$", r".\1", rows[index + 1].strip())
            next_match = amount_only.match(next_line)
            if next_match:
                append(cleaned_start, next_match.group(1), raw_line + " | " + rows[index + 1])
                index += 2
                continue
        index += 1
    return items



def _normalise_item_key(description: str) -> str:
    """Normalize OCR spacing/punctuation for matching item labels only."""
    return re.sub(r"[^a-z0-9]+", "", str(description).lower())


def _is_room_rent_description(description: str) -> bool:
    """Recognize both 'Room rent' and OCR's joined form 'Roomrent'."""
    return _normalise_item_key(description) in {"roomrent", "roomcharge", "roomcharges"}


def _parse_amount_only_line(line: str) -> float | None:
    """Parse a line containing only an amount plus OCR punctuation/debris."""
    cleaned = str(line or "").strip()
    # OCR prefixes/suffixes such as '-. 9,000.00 —' are not part of the amount.
    cleaned = re.sub(r"^[^0-9₹]+", "", cleaned)
    cleaned = re.sub(r"[^0-9.)]+$", "", cleaned)
    cleaned = re.sub(r"(?<=\d)\s+(\d{2})$", r".\1", cleaned)
    if not re.fullmatch(r"(?:₹\s*|INR\s*|Rs\.?\s*)?\d[\d,]*(?:\.\d{1,2})?", cleaned, re.I):
        return None
    value = _money(cleaned)
    return float(value) if value is not None else None


def _match_table_label_to_baseline(
    line: str, baseline_items: list[dict[str, Any]], used: set[int]
) -> tuple[int, str] | None:
    """Match a standalone OCR table label to a previously extracted bill label.

    Baseline labels supply vocabulary only; the amount is always taken from the
    independent high-resolution table OCR pass.
    """
    cleaned = re.sub(r"^[^A-Za-z]+", "", str(line)).strip()
    cleaned = re.sub(r"[^A-Za-z]+$", "", cleaned).strip()
    key = _normalise_item_key(cleaned)
    if not key or key in {"total", "grandtotal", "subtotal", "particulars", "description", "amount", "amountrs"}:
        return None

    best: tuple[float, int, str] | None = None
    for index, item in enumerate(baseline_items):
        if index in used:
            continue
        base_description = str(item.get("description", "")).strip()
        base_key = _normalise_item_key(base_description)
        if not base_key:
            continue
        score = 1.0 if key == base_key else SequenceMatcher(None, key, base_key).ratio()
        # Reject short/noisy fragments. Long description labels need strong support.
        threshold = 0.82 if min(len(key), len(base_key)) >= 6 else 0.92
        if score >= threshold and (best is None or score > best[0]):
            best = (score, index, base_description)
    if best is None:
        return None
    return best[1], best[2]


def _parse_bill_columns_by_order(
    text: str,
    page: dict[str, Any],
    baseline_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Pair a vertically separated amount column with its label column.

    Some scanned invoices are read by Tesseract in column order: all amounts
    first, then all descriptions. This parser only accepts a one-to-one ordered
    pairing against independently recognized baseline labels. It does not
    infer a value from the printed total or insert claim-specific corrections.
    """
    if not baseline_items:
        return []

    labels: list[tuple[str, str]] = []
    used: set[int] = set()
    rows = [str(line).strip() for line in str(text).splitlines() if str(line).strip()]
    total_seen = False
    amounts: list[tuple[float, str]] = []

    for raw_line in rows:
        line = re.sub(r"\s+", " ", raw_line).strip()
        normalized_line = re.sub(r"[^a-z]+", "", line.lower())
        if normalized_line.startswith(("total", "grandtotal", "subtotal", "netpayable", "amountpayable")):
            total_seen = True
            continue
        if total_seen:
            # The invoice total row is not a line item.
            continue

        amount = _parse_amount_only_line(line)
        if amount is not None:
            amounts.append((amount, raw_line))
            continue

        matched = _match_table_label_to_baseline(line, baseline_items, used)
        if matched is not None:
            index, description = matched
            used.add(index)
            labels.append((description, raw_line))

    # Only use this parser when the complete label and amount columns pair up.
    if len(labels) < 2 or len(labels) != len(amounts):
        return []

    parsed: list[dict[str, Any]] = []
    method = page.get("bill_table_extraction_method", "tesseract_ocr_bill_table_columns")
    for (description, label_text), (amount, amount_text) in zip(labels, amounts):
        parsed.append({
            "description": description,
            "amount": int(amount) if amount.is_integer() else amount,
            "evidence": {
                "source_file": page.get("source_file"),
                "page_number": page.get("page_number"),
                "matched_text": f"{label_text.strip()} | {amount_text.strip()}"[:300],
                "extraction_method": method,
            },
        })
    return parsed

def _refine_table_descriptions(
    baseline_items: list[dict[str, Any]], table_items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Use cleaner baseline labels when they match a high-resolution table row.

    The amount remains sourced from the independently OCR'd table row. This
    only removes stray OCR tokens from descriptions (for example,
    ``Consumables ian`` -> ``Consumables``) when there is strong token overlap.
    Both evidence paths are retained.
    """
    used: set[int] = set()
    refined: list[dict[str, Any]] = []
    for table_item in table_items:
        current_tokens = set(re.findall(r"[a-z]+", str(table_item.get("description", "")).lower()))
        best_index = None
        best_score = 0.0
        for index, base_item in enumerate(baseline_items):
            if index in used:
                continue
            base_tokens = set(re.findall(r"[a-z]+", str(base_item.get("description", "")).lower()))
            if not current_tokens or not base_tokens:
                continue
            score = len(current_tokens & base_tokens) / max(len(current_tokens), len(base_tokens))
            if score > best_score:
                best_score, best_index = score, index
        item = dict(table_item)
        if best_index is not None and best_score >= 0.50:
            base_item = baseline_items[best_index]
            if str(base_item.get("description", "")).strip():
                item["description"] = base_item["description"]
                item["description_evidence"] = base_item.get("evidence")
                used.add(best_index)
        refined.append(item)
    return refined


def _line_signature(items: list[dict[str, Any]]) -> tuple[tuple[str, float], ...]:
    return tuple(sorted((re.sub(r"[^a-z0-9]+", " ", str(x["description"]).lower()).strip(), round(float(x["amount"]), 2)) for x in items))


def _description_overlap_ratio(baseline_items: list[dict[str, Any]], table_items: list[dict[str, Any]]) -> float:
    """Measure how many baseline row labels are supported by the table pass.

    The baseline may have missed some rows, so compare in the baseline-to-table
    direction rather than penalizing additional table rows that complete it.
    """
    if not baseline_items:
        return 1.0
    table_labels = [
        set(re.findall(r"[a-z]+", str(item.get("description", "")).lower()))
        for item in table_items
    ]
    if not table_labels:
        return 0.0
    matched_baseline = 0
    for base_item in baseline_items:
        tokens = set(re.findall(r"[a-z]+", str(base_item.get("description", "")).lower()))
        if not tokens:
            continue
        best = max(
            (len(tokens & candidate) / max(1, len(tokens | candidate)) for candidate in table_labels),
            default=0.0,
        )
        if best >= 0.45:
            matched_baseline += 1
    return matched_baseline / max(1, len(baseline_items))


def _extract_line_items(pages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Use the proven full-page parser by default; accept table OCR only on exact reconciliation.

    Crucially, a table pass that is merely *closer* to the printed total is not
    sufficient. It must independently reconcile within one paisa, contain a
    plausible number of rows, and have reasonable description overlap. This
    prevents noisy OCR digits or metadata from replacing a previously reliable
    extraction.
    """
    items: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], tuple[tuple[tuple[str, float], ...], str]] = {}
    bill_pages = [page for page in pages if _is_bill_page(page)]

    for page in bill_pages:
        # Preserve the known-good, anchored line parser for full-page OCR.
        baseline_items = _parse_full_page_bill_rows(str(page.get("text", "")), page)
        page_items = baseline_items
        selection_reason = "retained_full_page_parser_by_default"

        table_text = page.get("bill_table_text")
        invoice_total = _find_total_billed(str(page.get("text", "")))
        if isinstance(table_text, str) and table_text.strip() and invoice_total is not None:
            table_page = dict(page)
            table_page["extraction_method"] = page.get(
                "bill_table_extraction_method", "tesseract_ocr_bill_table_psm4"
            )
            candidate_items = _parse_bill_rows(table_text, table_page)
            # When OCR emits the amount column first and the description column
            # second (PSM 4), pair the two ordered columns using baseline labels.
            min_rows = max(2, min(5, len(baseline_items) if baseline_items else 5))
            if len(candidate_items) < min_rows:
                column_items = _parse_bill_columns_by_order(table_text, table_page, baseline_items)
                if len(column_items) >= min_rows:
                    candidate_items = column_items
                    selection_reason = "column_order_pairing_candidate"
            candidate_items = _refine_table_descriptions(baseline_items, candidate_items)

            # The table OCR may misread a decimal tail (e.g. 12,000.90). Apply
            # the existing, explicitly recorded sub-₹1 OCR normalization only
            # when one fractional row can be reconciled to the printed total.
            candidate_items, candidate_sum, candidate_adjustment = _normalise_small_money_difference(
                candidate_items, float(invoice_total)
            )
            exact_reconcile = abs(candidate_sum - float(invoice_total)) <= 0.01
            enough_rows = len(candidate_items) >= min_rows
            overlap = _description_overlap_ratio(baseline_items, candidate_items)
            labels_supported = overlap >= 0.80

            if exact_reconcile and enough_rows and labels_supported:
                page_items = candidate_items
                page["bill_table_selected"] = True
                page["bill_table_selection_reason"] = (
                    "table_pass_exactly_reconciles_and_labels_are_supported"
                    + ("_with_logged_sub_rupee_normalization" if candidate_adjustment else "")
                )
                if candidate_adjustment:
                    page["bill_table_rounding_adjustment"] = candidate_adjustment
            else:
                page["bill_table_selected"] = False
                selection_reason = (
                    "rejected_table_pass: "
                    f"exact_reconcile={exact_reconcile}, rows={len(candidate_items)}, "
                    f"description_overlap={overlap:.3f}"
                )
                page["bill_table_selection_reason"] = selection_reason

        identity = _invoice_identity(page)
        signature = _line_signature(page_items)
        identity_key = identity if identity else None
        if identity_key and identity_key in seen:
            old_signature, old_source = seen[identity_key]
            if old_signature == signature:
                duplicates.append({
                    "source_file": page.get("source_file"),
                    "page_number": page.get("page_number"),
                    "duplicate_of": old_source,
                    "provider": identity[0],
                    "invoice_number": identity[1],
                    "reason": "same provider, invoice number and identical extracted line-item signature",
                })
                continue
            duplicates.append({
                "source_file": page.get("source_file"),
                "page_number": page.get("page_number"),
                "duplicate_of": old_source,
                "provider": identity[0],
                "invoice_number": identity[1],
                "reason": "same invoice identity but differing line-item signature; retained for officer review",
                "conflicting_copy": True,
            })
        elif identity_key:
            seen[identity_key] = (signature, str(page.get("source_file", "")))

        items.extend(page_items)

    # Recover a room-rent row if OCR dropped the item row but the same bill page
    # clearly states a daily rate and number of days. The derivation is explicit.
    # OCR may join the words as "Roomrent". Recognize that as an existing
    # room-rent line so the room-rate fallback does not add it a second time.
    has_room = any(_is_room_rent_description(str(item.get("description", ""))) for item in items)
    if not has_room:
        for page in bill_pages:
            text = str(page.get("text", ""))
            room_match = re.search(
                r"\bRoom\b[^\n:]*:\s*(?P<kind>[^@\n]+)?@\s*(?:₹|INR\s*|Rs\.?\s*)?(?P<rate>[\d, ]+(?:\.\d{1,2})?)\s*/\s*day\s*x\s*(?P<days>\d+)",
                text,
                re.I,
            )
            if room_match:
                rate = _money(room_match.group("rate"))
                days = int(room_match.group("days"))
                if rate is not None and days > 0:
                    amount = round(float(rate) * days, 2)
                    items.insert(0, {
                        "description": "Room rent",
                        "amount": int(amount) if float(amount).is_integer() else amount,
                        "evidence": {
                            "source_file": page.get("source_file"),
                            "page_number": page.get("page_number"),
                            "matched_text": room_match.group(0)[:300],
                            "extraction_method": "derived_from_room_rate_and_days",
                        },
                    })
                    break
    # Defensive guard: if a room-rent line was recovered from the room-rate
    # summary and the same source page already contains an OCR/table room-rent
    # row with the same amount, retain the direct bill row and drop only the
    # derived duplicate. Other repeated line descriptions are left untouched.
    direct_room_keys = {
        (str(item.get("evidence", {}).get("source_file", "")),
         item.get("evidence", {}).get("page_number"),
         round(float(item.get("amount", 0)), 2))
        for item in items
        if _is_room_rent_description(str(item.get("description", "")))
        and item.get("evidence", {}).get("extraction_method") != "derived_from_room_rate_and_days"
    }
    filtered_items: list[dict[str, Any]] = []
    for item in items:
        evidence = item.get("evidence", {})
        key = (
            str(evidence.get("source_file", "")),
            evidence.get("page_number"),
            round(float(item.get("amount", 0)), 2),
        )
        if (
            _is_room_rent_description(str(item.get("description", "")))
            and evidence.get("extraction_method") == "derived_from_room_rate_and_days"
            and key in direct_room_keys
        ):
            continue
        filtered_items.append(item)

    return filtered_items, duplicates

def _normalise_small_money_difference(items: list[dict[str, Any]], total: float | None) -> tuple[list[dict[str, Any]], float, dict[str, Any] | None]:
    """Normalize sub-₹1 OCR rounding drift, preserving original values and provenance."""
    line_sum = round(sum(float(item["amount"]) for item in items), 2)
    if total is None:
        return items, line_sum, None
    delta = round(float(total) - line_sum, 2)
    if abs(delta) < 0.005 or abs(delta) > 1.00 or not items:
        return items, line_sum, None

    adjusted_items = [dict(item) for item in items]
    adjustment: dict[str, Any]
    # When invoice total is integer but line sum has a fractional OCR tail, correct
    # the fractional row by the exact residual (e.g. 4,800.90 -> 4,800.00).
    if float(total).is_integer():
        candidates = [
            i for i, item in enumerate(adjusted_items)
            if abs(float(item["amount"]) - round(float(item["amount"]))) > 0.005
        ]
        if candidates:
            idx = min(candidates, key=lambda i: abs(abs(float(adjusted_items[i]["amount"]) - round(float(adjusted_items[i]["amount"]))) - abs(delta)))
            before = float(adjusted_items[idx]["amount"])
            after = round(before + delta, 2)
            if after >= 0:
                adjusted_items[idx]["original_amount"] = before
                adjusted_items[idx]["amount"] = int(after) if after.is_integer() else after
                adjusted_items[idx]["amount_normalization"] = {
                    "type": "sub_rupee_ocr_rounding_reconciliation",
                    "delta_inr": delta,
                    "reason": "Adjusted fractional OCR amount to match explicit invoice total within ₹1.00.",
                }
                adjustment = {"type": "line_item_rounding", "description": adjusted_items[idx]["description"], "before": before, "after": after, "delta_inr": delta}
            else:
                return items, line_sum, None
        else:
            return items, line_sum, None
    else:
        # If line items are integral and only the printed total has an OCR decimal tail,
        # prefer the reconciled sum of independently extracted bill rows.
        adjustment = {"type": "invoice_total_rounding", "before": float(total), "after": line_sum, "delta_inr": -delta}
        total = line_sum
    new_sum = round(sum(float(item["amount"]) for item in adjusted_items), 2)
    return adjusted_items, new_sum, adjustment


def _field(value: Any, source_page: dict[str, Any] | None, matched_text: str | None = None) -> dict[str, Any]:
    if value is None:
        return {"value": None, "evidence": None}
    evidence = None
    if source_page:
        evidence = {
            "source_file": source_page.get("source_file"),
            "page_number": source_page.get("page_number"),
            "matched_text": (matched_text or "")[:300],
            "extraction_method": source_page.get("extraction_method"),
        }
    return {"value": value, "evidence": evidence}


def extract_claim_fields(pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract claim fields from relevant documents with evidence and duplicate handling."""
    # Patient name is resolved by repeated labelled evidence; ID/bill/discharge
    # documents outrank a prescription, which may contain handwritten OCR noise.
    name_candidates = _patient_name_candidates(pages)
    patient_value = None
    patient_page = None
    if name_candidates:
        counts: dict[str, int] = {}
        for name, _, _ in name_candidates:
            key = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            counts[key] = counts.get(key, 0) + 1
        selected = max(name_candidates, key=lambda item: (counts[re.sub(r"[^a-z0-9]+", " ", item[0].lower()).strip()], item[2]))
        patient_value, patient_evidence, _ = selected
        patient_page = next((p for p in pages if p.get("source_file") == patient_evidence.get("source_file") and p.get("page_number") == patient_evidence.get("page_number")), None)

    admission = None
    admission_page = None
    discharge = None
    discharge_page = None
    # Prefer discharge summaries and bills over prescriptions/lab reports.
    ordered_pages = sorted(pages, key=lambda p: ({"discharge": 4, "bill": 3, "id": 2, "other": 1, "prescription": 0}.get(str(p.get("document_type", "other")).lower(), 0)), reverse=True)
    for page in ordered_pages:
        page_text = page.get("text", "")
        if admission is None:
            admission = _date_near_label(page_text, (r"date\s*of\s*admission", r"admission\s*date", r"admitted\s*on", r"admitted"))
            if admission:
                admission_page = page
        if discharge is None:
            discharge = _date_near_label(page_text, (r"date\s*of\s*discharge", r"discharge\s*date", r"discharged\s*on", r"discharged"))
            if discharge:
                discharge_page = page

    diagnosis_value = None
    diagnosis_page = None
    diagnosis_labels = (r"final\s*diagnosis", r"discharge\s*diagnosis", r"diagnosis", r"provisional\s*diagnosis")
    for page in ordered_pages:
        doc_type = str(page.get("document_type", "")).lower()
        if doc_type and doc_type not in {"discharge", "bill"}:
            continue
        value = _find_labeled_value(page.get("text", ""), diagnosis_labels)
        if value:
            diagnosis_value, diagnosis_page = _normalise_diagnosis(value), page
            break

    line_items, duplicate_bill_pages = _extract_line_items(pages)
    line_items_sum = round(sum(float(item["amount"]) for item in line_items), 2)

    # Extract the explicit total from bill pages only. Lab values such as 'Total WBC 7658'
    # must never be interpreted as an invoice total.
    total_candidates: list[tuple[float, dict[str, Any], str]] = []
    for page in pages:
        if not _is_bill_page(page):
            continue
        text = str(page.get("text", ""))
        value = _find_total_billed(text)
        if value is not None:
            line = next((x.strip() for x in text.splitlines() if re.match(r"^\s*(?:(?:grand\s+)?total|net\s+payable|amount\s+payable|bill\s+amount)\b", x, re.I)), str(value))
            total_candidates.append((float(value), page, line))
    total = None
    total_page = None
    total_evidence_text = None
    if total_candidates:
        total, total_page, total_evidence_text = min(total_candidates, key=lambda candidate: abs(candidate[0] - line_items_sum))

    line_items, line_items_sum, rounding_adjustment = _normalise_small_money_difference(line_items, total)
    if rounding_adjustment and rounding_adjustment.get("type") == "invoice_total_rounding":
        total = line_items_sum
        total_evidence_text = f"{total_evidence_text}; normalized by line-item sum within ₹1.00 OCR tolerance"
    line_items_sum = round(sum(float(item["amount"]) for item in line_items), 2)
    reconcile = abs(line_items_sum - float(total)) <= 0.01 if total is not None and line_items else None

    return {
        "patient_name": _field(patient_value, patient_page, patient_value),
        "admission_date": _field(admission, admission_page, admission),
        "discharge_date": _field(discharge, discharge_page, discharge),
        "diagnosis": _field(diagnosis_value, diagnosis_page, diagnosis_value),
        "total_billed": _field(total, total_page, total_evidence_text or (str(total) if total is not None else None)),
        "line_items": line_items,
        "line_items_sum": int(line_items_sum) if float(line_items_sum).is_integer() else line_items_sum,
        "line_items_reconcile_with_total": reconcile,
        "duplicate_bill_pages": duplicate_bill_pages,
        "rounding_adjustment": rounding_adjustment,
    }
