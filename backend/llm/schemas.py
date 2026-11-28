"""
AI Health Companion - LLM Schemas
Section 7 & Section 10 of Design Spec v2.

Pydantic schemas for router intent classification and tool execution.
"""

import datetime as dt
from typing import Optional, List, Literal
from pydantic import BaseModel, Field, ConfigDict

class ReminderIntent(BaseModel):
    """F1: Natural-Language Reminder Intent"""
    model_config = ConfigDict(populate_by_name=True)

    title: str = Field(..., description="The task or action to be reminded of")
    kind: Literal["once", "recurring"] = Field(default="once")
    local_time: Optional[dt.time] = Field(None, description="Extracted clock time in local timezone")
    date: Optional[dt.date] = Field(None, description="Extracted calendar date")
    rrule: Optional[str] = Field(None, description="RFC 5545 recurrence rule, e.g. FREQ=WEEKLY;BYDAY=MO")
    relative_minutes: Optional[int] = Field(None, description="Relative offset in minutes, e.g. 45")
    ambiguity: List[Literal["am_pm", "date", "time", "recurrence"]] = Field(
        default_factory=list,
        description="Flags requiring user confirmation before saving"
    )

class MedCheckIntent(BaseModel):
    """F2: Medication Interaction and Info Query"""
    drug_names: List[str] = Field(default_factory=list, description="Extracted drug or brand names")
    raw_query: str = Field(..., description="User's original query text")

class JournalIntent(BaseModel):
    """F3: Symptom and Habit Journal Entry"""
    kind: Literal["symptom", "sleep", "screen", "mood", "habit", "custom"] = Field(...)
    value: Optional[float] = Field(None, description="Numeric quantity (e.g. 6 for 6/10 pain, 7 for 7 hours)")
    unit: Optional[str] = Field(None, description="Unit (e.g. '/10', 'hours', 'liters')")
    note: Optional[str] = Field(None, description="Qualitative details or descriptions")

class RouterIntent(BaseModel):
    """Top-Level Router Decision"""
    intent: Literal["reminder", "med_check", "journal", "digest", "command", "general_chat"]
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    reminder: Optional[ReminderIntent] = None
    med_check: Optional[MedCheckIntent] = None
    journal: Optional[JournalIntent] = None
    command: Optional[str] = None
    reply_text: Optional[str] = None
