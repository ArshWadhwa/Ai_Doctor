"""
AI Health Companion - Grounding Contract
Section 6.2 of Design Spec v2.

Every tool returning health or medication information must return typed,
grounded claims backed by verifiable source IDs and URLs.
If ungrounded or status != "found", code mandates safe fallback template.
"""

from datetime import datetime, timezone
from typing import List, Optional, Literal
from pydantic import BaseModel, Field

SAFE_UNVERIFIED_MED_FALLBACK = (
    "I couldn't verify this medication information against official drug reference sources. "
    "Please ask your pharmacist or treating doctor."
)

class ResolvedDrug(BaseModel):
    name: str = Field(..., description="Brand or common name entered by user, e.g. Ecosprin")
    generic_name: Optional[str] = Field(None, description="Standardized active ingredient, e.g. Aspirin")
    rxcui: Optional[str] = Field(None, description="RxNorm identifier if resolved")
    atc_code: Optional[str] = Field(None, description="WHO ATC code if resolved")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    user_confirmed: bool = Field(default=False, description="Whether user explicitly validated drug match")

class GroundedClaim(BaseModel):
    text: str = Field(..., description="Literal excerpt or close paraphrase from verified drug label")
    source_id: str = Field(..., description="Canonical source ID, e.g. openfda:label:set_id or daily_med:id")
    source_url: str = Field(..., description="Direct verifiable link to the official documentation")
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class MedCheckResult(BaseModel):
    drugs_resolved: List[ResolvedDrug] = Field(default_factory=list)
    claims: List[GroundedClaim] = Field(default_factory=list)
    status: Literal["found", "not_found", "ambiguous", "tool_error"] = "not_found"
    interaction_severity: Optional[Literal["minor", "moderate", "major", "none"]] = None
    notes: Optional[str] = None

    def get_safe_response(self) -> str:
        """
        Produce deterministic grounded text or fallback if not verified.
        Rule 2: Grounded or silent.
        """
        if self.status != "found" or not self.claims:
            return SAFE_UNVERIFIED_MED_FALLBACK
        
        claims_text = "\n\n".join([f"• {c.text} (Source: {c.source_id})" for c in self.claims])
        disclaimer = "\n\n⚠️ Always consult your doctor or pharmacist before starting, stopping, or combining medications."
        return claims_text + disclaimer
