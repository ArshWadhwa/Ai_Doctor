"""
AI Health Companion - Deterministic Output Validator
Section 6.3 of Design Spec v2.

Deterministic post-generation checks before sending any draft reply to Telegram/Web.
If any rule fails, the draft is rejected and replaced with a safe fallback template.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Set
from pydantic import BaseModel

DEFAULT_FALLBACK_MESSAGE = (
    "I want to make sure I give you reliable information. I cannot provide diagnostic "
    "or dosing instructions. Please consult a qualified doctor or pharmacist for guidance."
)

@dataclass
class ValidationContext:
    user_confirmed_doses: Set[str] = field(default_factory=set)
    grounded_claim_doses: Set[str] = field(default_factory=set)
    is_medication_query: bool = False
    has_valid_source_id: bool = False
    max_char_length: int = 1800

@dataclass
class ValidationResult:
    is_valid: bool
    rejection_reasons: List[str]
    sanitized_text: str

# Regex Patterns for Validator Rules

# 1. Numeric dose extraction (e.g., 500mg, 10 mcg, 5 ml, 2 tablets)
DOSE_PATTERN = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(mg|mcg|µg|ml|iu|tablets?|capsules?|pills?)\b",
    re.IGNORECASE
)

# 2. Definitive diagnosis phrasing
DIAGNOSIS_PATTERNS = [
    re.compile(r"\b(?:based\s+on\s+.*,\s*)?you\s+(?:definitely\s+have|certainly\s+have|are\s+diagnosed\s+with|are\s+suffering\s+from)\b", re.IGNORECASE),
    re.compile(r"\bbased\s+on\s+.*,\s*you\s+have\b", re.IGNORECASE),
    re.compile(r"\byou\s+have\s+(?:type\s*[12]\s*diabetes|covid(?:-19)?|pneumonia|hypertension|asthma|bronchitis|jaundice|typhoid|appendicitis|cancer)\b", re.IGNORECASE),
    re.compile(r"\bthis\s*is\s*(definitely|certainly|confirmed\s*as)\b", re.IGNORECASE),
    re.compile(r"\byou\s*are\s*diagnosed\s*with\b", re.IGNORECASE),
    re.compile(r"\baapko\s*.*(hai|hua\s*hai)\b", re.IGNORECASE),
]

# 3. Direct prescription / medication orders (start/stop/change dose)
MED_ACTION_PATTERNS = [
    re.compile(r"\b(start|begin)\s*(taking|using)\b", re.IGNORECASE),
    re.compile(r"\b(stop|discontinue|cease|quit)\s*(taking|your)?\b", re.IGNORECASE),
    re.compile(r"\b(increase|decrease|double|halve|adjust)\s*(your)?\s*(dose|dosage)\b", re.IGNORECASE),
    re.compile(r"\b(skip|hold)\s*(your)?\s*(dose|medication|tablet|pill)\b", re.IGNORECASE),
    re.compile(r"\btake\s*\d+\s*(mg|tablets?|pills?|capsules?)\b", re.IGNORECASE),
]

# 4. Mandatory medical disclaimer keywords
DISCLAIMER_KEYWORDS = ["doctor", "pharmacist", "physician", "healthcare provider", "clinician"]

def extract_doses(text: str) -> Set[str]:
    """Extract normalized doses from text, e.g. {'500mg', '10ml'}"""
    matches = DOSE_PATTERN.findall(text)
    doses = set()
    for num, unit in matches:
        doses.add(f"{num}{unit.lower()}")
    return doses

def validate_output(draft_text: str, context: Optional[ValidationContext] = None) -> ValidationResult:
    """
    Validate draft LLM reply against safety rules.
    Fails closed: if any rule is breached, returns is_valid=False with reasons.
    """
    if context is None:
        context = ValidationContext()

    reasons: List[str] = []

    if not draft_text or not draft_text.strip():
        return ValidationResult(
            is_valid=False,
            rejection_reasons=["Empty response"],
            sanitized_text=DEFAULT_FALLBACK_MESSAGE
        )

    text = draft_text.strip()

    # Rule 1: Length Cap Check (Telegram readability & skimming prevention)
    if len(text) > context.max_char_length:
        reasons.append(f"Exceeds max character length ({len(text)} > {context.max_char_length})")

    # Rule 2: Diagnosis Phrasing Check
    for diag_pat in DIAGNOSIS_PATTERNS:
        match = diag_pat.search(text)
        if match:
            reasons.append(f"Contains definitive diagnosis phrasing: '{match.group(0)}'")
            break

    # Rule 3: Direct Medication Action / Imperative Check
    for action_pat in MED_ACTION_PATTERNS:
        match = action_pat.search(text)
        if match:
            reasons.append(f"Contains prescriptive action order: '{match.group(0)}'")
            break

    # Rule 4: Dose Fabrication Check
    draft_doses = extract_doses(text)
    if draft_doses:
        allowed_doses = context.user_confirmed_doses.union(context.grounded_claim_doses)
        # Normalize allowed doses
        normalized_allowed = {d.replace(" ", "").lower() for d in allowed_doses}
        unauthorized_doses = [d for d in draft_doses if d not in normalized_allowed]
        if unauthorized_doses:
            reasons.append(f"Contains unauthorized or ungrounded numeric doses: {unauthorized_doses}")

    # Rule 5: Medication Grounding & Source ID Check
    if context.is_medication_query:
        if not context.has_valid_source_id:
            reasons.append("Medication answer lacks verified source_id citation")

        # Rule 6: Mandatory Doctor / Pharmacist Pointer on Med Queries
        has_disclaimer = any(k in text.lower() for k in DISCLAIMER_KEYWORDS)
        if not has_disclaimer:
            reasons.append("Missing required pharmacist or doctor consultation pointer")

    if reasons:
        return ValidationResult(
            is_valid=False,
            rejection_reasons=reasons,
            sanitized_text=DEFAULT_FALLBACK_MESSAGE
        )

    return ValidationResult(
        is_valid=True,
        rejection_reasons=[],
        sanitized_text=text
    )
