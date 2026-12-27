from __future__ import annotations

import re
from typing import Any

# Intentionally transparent, explainable baseline classifier. It is not a
# learned classifier; we'll evaluate and improve it against labelled documents.
PATTERNS: dict[str, tuple[str, ...]] = {
    "bill": (
        r"\binvoice\b", r"\bbill no\b", r"\bfinal bill\b", r"\bgrand total\b",
        r"\btotal amount\b", r"\bnet payable\b", r"\broom rent\b", r"\bpharmacy\b",
    ),
    "discharge": (
        r"\bdischarge summary\b", r"\bdate of admission\b", r"\bdate of discharge\b",
        r"\bdischarge diagnosis\b", r"\bcondition at discharge\b",
    ),
    "prescription": (
        r"\bprescription\b", r"\brx\b", r"\bmedication\b", r"\bdosage\b",
        r"\bdoctor's advice\b", r"\bdoctor advice\b",
    ),
    "id": (
        r"\bmember id\b", r"\bmember\s*:", r"\bhealth id\b", r"\bpolicy holder\b", r"\binsured person\b",
        r"\bpolicy no\b", r"\bsum insured\b", r"\bdate of birth\b", r"\bdob\b", r"\bidentity card\b",
    ),
}


def classify_document(text: str) -> dict[str, Any]:
    normalized = re.sub(r"\s+", " ", text.lower())
    scores = {
        label: sum(1 for pattern in patterns if re.search(pattern, normalized))
        for label, patterns in PATTERNS.items()
    }
    best_label = max(scores, key=scores.get) if scores else "other"
    best_score = scores.get(best_label, 0)
    if best_score == 0:
        return {"document_type": "other", "classification_score": 0, "scores": scores}
    # Require a meaningful margin; ambiguous pages remain 'other' for review.
    ordered = sorted(scores.values(), reverse=True)
    if len(ordered) > 1 and best_score == ordered[1]:
        return {"document_type": "other", "classification_score": best_score, "scores": scores}
    return {"document_type": best_label, "classification_score": best_score, "scores": scores}
