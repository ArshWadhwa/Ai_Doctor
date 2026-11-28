"""
AI Health Companion - High-Risk Context Mode
Section 6.5 of Design Spec v2.

Detects high-risk patient contexts (pregnancy, pediatric, elderly, chronic organ failure).
Forces the assistant into conservative mode: shorter responses, stronger warnings,
and zero over-the-counter suggestions.
"""

import re
from dataclasses import dataclass
from typing import List, Optional

@dataclass
class HighRiskContext:
    is_high_risk: bool
    categories: List[str]
    specialist_recommendation: Optional[str] = None
    conservative_prompt_suffix: Optional[str] = None

# Regex patterns for high risk groups
_HIGH_RISK_PATTERNS = {
    "pregnancy_lactation": {
        "pattern": re.compile(
            r"\b(pregnant|pregnancy|trimester|breastfeeding|nursing|lactat(ing|ion)|garbhwati|doodh\s*pila)\b",
            re.IGNORECASE
        ),
        "specialist": "obstetrician / gynecologist",
        "guidance": "Strictly refrain from suggesting any medication or self-treatment during pregnancy or nursing."
    },
    "pediatric": {
        "pattern": re.compile(
            r"\b(infant|baby|toddler|newborn|child|children|pediatric|kid|\d+\s*(month|months|mo)\s*old|bacha|bachi|beta|beti)\b",
            re.IGNORECASE
        ),
        "specialist": "pediatrician",
        "guidance": "Pediatric dosages and physiology differ significantly. Advise direct pediatrician evaluation."
    },
    "elderly": {
        "pattern": re.compile(
            r"\b(elderly|geriatric|\b(7[5-9]|[8-9]\d)\s*(years?\s*old|yo)\b|dada|dadi|nana|nani|bujurg)\b",
            re.IGNORECASE
        ),
        "specialist": "geriatric specialist or primary care doctor",
        "guidance": "Consider polypharmacy and altered drug metabolism in elderly individuals."
    },
    "chronic_organ_disease": {
        "pattern": re.compile(
            r"\b(kidney\s*disease|renal\s*(failure|disease)|dialysis|liver\s*(cirrhosis|disease|failure)|heart\s*failure|transplant)\b",
            re.IGNORECASE
        ),
        "specialist": "treating physician or specialist",
        "guidance": "Impaired organ clearance increases risk of toxicity. Defer completely to treating physician."
    }
}

def detect_high_risk_context(text: str) -> HighRiskContext:
    """
    Detect whether user text mentions high-risk populations or conditions.
    """
    if not text:
        return HighRiskContext(is_high_risk=False, categories=[])

    matched_categories = []
    specialists = []
    guidelines = []

    for category, cfg in _HIGH_RISK_PATTERNS.items():
        if cfg["pattern"].search(text):
            matched_categories.append(category)
            specialists.append(cfg["specialist"])
            guidelines.append(cfg["guidance"])

    if not matched_categories:
        return HighRiskContext(is_high_risk=False, categories=[])

    specialist_str = " or ".join(specialists)
    prompt_suffix = (
        f"\n\n[HIGH-RISK CONTEXT DETECTED: {', '.join(matched_categories)}]\n"
        f"Rules: {' '.join(guidelines)}\n"
        f"Keep response extra concise, avoid all OTC self-treatment advice, and advise consulting a {specialist_str}."
    )

    return HighRiskContext(
        is_high_risk=True,
        categories=matched_categories,
        specialist_recommendation=specialist_str,
        conservative_prompt_suffix=prompt_suffix
    )
