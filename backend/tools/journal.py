"""
AI Health Companion - F3 Symptom & Habit Journal with Honest Statistics
Section 7 of Design Spec v2.

Computes mathematical counts, averages, and rates without LLM storytelling.
Guardrails:
- Minimum 10 entries required before any pattern/correlation is shown.
- Always reports sample size 'n'.
- Strict phrasing: 'In your logs, X happened on Y of Z days', never 'X causes Y'.
"""

import re
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field

class JournalEntryRecord(BaseModel):
    kind: str
    value: Optional[float] = None
    unit: Optional[str] = None
    note: Optional[str] = None
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

def parse_quick_journal_text(text: str) -> List[JournalEntryRecord]:
    """
    Parse shorthand text like 'headache 6/10, slept 4h, 3 cups coffee'
    into structured journal entries.
    """
    entries = []
    
    # 1. Symptom rating, e.g. headache 6/10 or pain 7/10
    rating_match = re.search(r'\b(headache|migraine|back pain|stomach ache|pain|fever)\s*(\d{1,2})\s*/\s*10\b', text, re.I)
    if rating_match:
        entries.append(JournalEntryRecord(
            kind="symptom",
            value=float(rating_match.group(2)),
            unit="/10",
            note=rating_match.group(1).title()
        ))

    # 2. Sleep duration, e.g. slept 4h or 6.5 hours sleep
    sleep_match = re.search(r'\b(slept\s*(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours?)|(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours?)\s*sleep)\b', text, re.I)
    if sleep_match:
        val = sleep_match.group(2) or sleep_match.group(3)
        entries.append(JournalEntryRecord(
            kind="sleep",
            value=float(val),
            unit="hours",
            note="Nightly sleep duration"
        ))

    # 3. Screen time, e.g. screen 8h or 9 hours screen
    screen_match = re.search(r'\b(screen\s*(?:time)?\s*(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours?)|(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours?)\s*screen)\b', text, re.I)
    if screen_match:
        val = screen_match.group(2) or screen_match.group(3)
        entries.append(JournalEntryRecord(
            kind="screen",
            value=float(val),
            unit="hours",
            note="Daily screen exposure"
        ))

    # 4. Mood rating, e.g. mood 8/10
    mood_match = re.search(r'\bmood\s*(\d{1,2})\s*/\s*10\b', text, re.I)
    if mood_match:
        entries.append(JournalEntryRecord(
            kind="mood",
            value=float(mood_match.group(1)),
            unit="/10",
            note="Self-reported mood"
        ))

    return entries

def compute_honest_journal_statistics(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Calculate pure statistical metrics on journal entries.
    Enforces minimum n=10 before reporting comparative patterns.
    """
    total_count = len(entries)
    
    if total_count < 10:
        return {
            "sample_size": total_count,
            "has_pattern_insight": False,
            "message": (
                f"You have logged {total_count} entry(ies). A minimum of 10 confirmed entries is "
                f"required before statistical summaries and patterns can be calculated."
            )
        }

    # Group by kind
    symptom_days = [e for e in entries if e.get("kind") == "symptom"]
    sleep_entries = [e for e in entries if e.get("kind") == "sleep" and e.get("value") is not None]

    avg_sleep = round(sum(e["value"] for e in sleep_entries) / len(sleep_entries), 1) if sleep_entries else None
    
    # Check co-occurrence of symptoms with low sleep (< 5 hours)
    low_sleep_dates = {e.get("occurred_at", "")[:10] for e in sleep_entries if e["value"] < 5.0}
    symptom_on_low_sleep = sum(1 for e in symptom_days if e.get("occurred_at", "")[:10] in low_sleep_dates)

    insight_lines = []
    if sleep_entries and symptom_days and low_sleep_dates:
        n_low_sleep = len(low_sleep_dates)
        insight_lines.append(
            f"In your logs (n={total_count} entries), symptoms occurred on {symptom_on_low_sleep} of {n_low_sleep} days "
            f"where sleep was under 5 hours."
        )

    return {
        "sample_size": total_count,
        "has_pattern_insight": bool(insight_lines),
        "average_sleep_hours": avg_sleep,
        "total_symptom_entries": len(symptom_days),
        "honest_pattern_observation": insight_lines[0] if insight_lines else None,
        "disclaimer": "This is an observation from your personal logs, not a clinical causal diagnosis."
    }
