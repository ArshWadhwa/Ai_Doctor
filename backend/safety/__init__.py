"""
AI Health Companion - Safety Architecture v2
Core safety layer: rule-based red flag gate, grounding contract, deterministic output validator, and tool registry.
"""

from .red_flags import check_red_flags, RedFlagMatch, get_emergency_message
from .grounding import GroundedClaim, ResolvedDrug, MedCheckResult
from .validator import validate_output, ValidationResult, ValidationContext
from .high_risk import detect_high_risk_context, HighRiskContext
from .registry import ToolRegistry, ToolDefinition

__all__ = [
    "check_red_flags",
    "RedFlagMatch",
    "get_emergency_message",
    "GroundedClaim",
    "ResolvedDrug",
    "MedCheckResult",
    "validate_output",
    "ValidationResult",
    "ValidationContext",
    "detect_high_risk_context",
    "HighRiskContext",
    "ToolRegistry",
    "ToolDefinition",
]
