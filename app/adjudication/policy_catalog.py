from __future__ import annotations

from copy import deepcopy
from typing import Any

# Values and clause descriptions transcribed from the supplied policy PDFs.
# Do not infer missing terms from these summaries; use the cited clause text.

COMMON_CLAUSES = {
    "1.3": "Sum insured is the maximum amount payable in a policy year.",
    "1.1": "Hospitalisation means admission for at least 24 consecutive hours, except day care procedures listed in Annexure II.",
    "3.1": "Expenses for any illness contracted within 30 days of the first policy start date are not payable. This does not apply to accidents.",
    "3.2": "Treatment of cataract, inguinal hernia, knee replacement, hysterectomy and kidney stones is payable only after 24 months of continuous coverage from the first policy start date.",
    "4.2": "If the insured stays in a room with rent above the limit, room rent is paid up to the limit, and nursing charges, doctor visit charges, surgeon fees, anaesthetist fees and OT charges are paid in the same proportion as the room rent limit bears to the room rent actually charged. Pharmacy, implants, consumables and diagnostics are not reduced.",
    "5.1": "The following are not payable: admission kit, toiletries, attendant charges, documentation charges, gloves, diet charges for attendant, telephone charges, cosmetic charges.",
    "5.2": "Cosmetic treatment, self-inflicted injury and treatment outside India are excluded.",
    "7.4": "Claims supported by duplicate, altered or inconsistent documents will be investigated and may be denied.",
}

POLICIES: dict[str, dict[str, Any]] = {
    "smart": {
        "display_name": "Starr Smart Health",
        "aliases": ("smart", "starr smart health", "smart health"),
        "room_rent_normal_per_day": "0.01*sum_insured",
        "room_rent_icu_per_day": "0.02*sum_insured",
        "cataract_limit_per_eye": 40000,
        "age_copay": {"kind": "threshold", "age": 61, "rate": 0.10},
        "clauses": {
            **COMMON_CLAUSES,
            "2.1": "In-patient treatment: room rent, nursing, doctor and surgeon fees, OT charges, medicines, implants, consumables and diagnostics incurred during hospitalisation, subject to the limits in Section 4.",
            "4.1": "Room rent is payable up to 1% of the sum insured per day for a normal room and 2% of the sum insured per day for ICU.",
            "4.3": "Cataract surgery is paid up to INR 40,000 per eye, inclusive of all charges, after other deductions.",
            "6.1": "A co-payment of 10% applies when the insured person is aged 61 or above at admission, after all other deductions and sub-limits.",
        },
    },
    "family": {
        "display_name": "Starr Family Floater",
        "aliases": ("family", "starr family floater", "family floater"),
        "room_rent_normal_per_day": 6000,
        "room_rent_icu_per_day": 12000,
        "cataract_limit_per_eye": 35000,
        "age_copay": {"kind": "none", "age": None, "rate": 0.0},
        "clauses": {
            **COMMON_CLAUSES,
            "2.1": "In-patient treatment: room rent, nursing, doctor and surgeon fees, OT charges, medicines, implants, consumables and diagnostics incurred during hospitalisation, subject to the limits in Section 4.",
            "4.1": "Room rent is payable up to INR 6,000 per day for a normal room and INR 12,000 per day for ICU.",
            "4.3": "Cataract surgery is paid up to INR 35,000 per eye, inclusive of all charges, after other deductions.",
            "6.1": "No co-payment applies.",
        },
    },
    "senior": {
        "display_name": "Starr Senior Care",
        "aliases": ("senior", "starr senior care", "senior care"),
        "room_rent_normal_per_day": 5000,
        "room_rent_icu_per_day": 10000,
        "cataract_limit_per_eye": 30000,
        "age_copay": {"kind": "fixed", "age": None, "rate": 0.20},
        "clauses": {
            **COMMON_CLAUSES,
            "2.1": "In-patient treatment: room rent, nursing, doctor and surgeon fees, OT charges, medicines, implants, consumables and diagnostics incurred during hospitalisation, subject to the limits in Section 4.",
            "4.1": "Room rent is payable up to INR 5,000 per day for a normal room and INR 10,000 per day for ICU.",
            "4.3": "Cataract surgery is paid up to INR 30,000 per eye, inclusive of all charges, after other deductions.",
            "6.1": "A co-payment of 20% applies to every admissible claim, after all other deductions and sub-limits.",
        },
    },
}


def normalise_plan(plan: str | None) -> str | None:
    if not plan:
        return None
    candidate = " ".join(str(plan).strip().lower().replace("-", " ").split())
    for key, config in POLICIES.items():
        if candidate in config["aliases"]:
            return key
    return None


def get_policy(plan: str | None) -> dict[str, Any] | None:
    key = normalise_plan(plan)
    return deepcopy(POLICIES[key]) if key else None
