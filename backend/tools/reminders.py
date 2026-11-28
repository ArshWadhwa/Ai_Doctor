"""
AI Health Companion - F1 Natural-Language Reminders
Section 7 of Design Spec v2.

Converts structured ReminderIntent into concrete UTC next_fire_at timestamps.
Handles:
- IANA timezones (default Asia/Kolkata)
- Relative minute offsets ("in 45 minutes")
- RFC 5545 recurrence rules (rrule)
- AM/PM and time ambiguity clarification
"""

import re
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Optional, Tuple, Dict, Any, List
try:
    from dateutil import rrule
except ImportError:
    rrule = None
from llm.schemas import ReminderIntent

DEFAULT_TIMEZONE = "Asia/Kolkata"

def resolve_reminder_timing(
    intent: ReminderIntent,
    user_tz_str: str = DEFAULT_TIMEZONE,
    now_utc: Optional[datetime] = None
) -> Tuple[Optional[datetime], Optional[str], Optional[Dict[str, Any]]]:
    """
    Resolve ReminderIntent to concrete UTC datetime.
    
    Returns:
        (next_fire_at_utc, confirmation_message, ambiguity_clarification)
    """
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)

    try:
        user_tz = ZoneInfo(user_tz_str)
    except Exception:
        user_tz = ZoneInfo(DEFAULT_TIMEZONE)

    now_local = now_utc.astimezone(user_tz)

    # 1. Check for Ambiguity first
    if intent.ambiguity:
        if "am_pm" in intent.ambiguity and intent.local_time:
            hour_12 = intent.local_time.hour % 12
            hour_12 = 12 if hour_12 == 0 else hour_12
            clarification = {
                "question": f"Did you mean {hour_12}:00 AM or {hour_12}:00 PM?",
                "options": [
                    {"label": f"{hour_12}:00 AM", "payload": f"confirm_time:{hour_12}:00:AM"},
                    {"label": f"{hour_12}:00 PM", "payload": f"confirm_time:{hour_12}:00:PM"}
                ]
            }
            return None, None, clarification

    # 2. Case A: Relative Minutes ("in 45 minutes")
    if intent.relative_minutes is not None and intent.relative_minutes > 0:
        target_utc = now_utc + timedelta(minutes=intent.relative_minutes)
        target_local = target_utc.astimezone(user_tz)
        formatted_time = target_local.strftime("%I:%M %p").lstrip("0")
        msg = f"Got it! I will remind you to '{intent.title}' in {intent.relative_minutes} minutes (at {formatted_time})."
        return target_utc, msg, None

    # 3. Case B: Specific Time and Optional Date
    if intent.local_time is not None:
        target_date = intent.date or now_local.date()
        target_local = datetime.combine(target_date, intent.local_time, tzinfo=user_tz)

        # If time is in the past for today and no explicit date was provided, roll forward to tomorrow
        if intent.date is None and target_local <= now_local:
            target_local += timedelta(days=1)

        # Handle Recurring RFC 5545 rrules
        if intent.kind == "recurring" and intent.rrule and rrule is not None:
            try:
                # Parse rrule string
                rule_str = intent.rrule.upper()
                if not rule_str.startswith("RRULE:"):
                    rule_str = "RRULE:" + rule_str
                
                # Strip timezone naive dateutil rrule
                rule_set = rrule.rrulestr(rule_str, dtstart=target_local.replace(tzinfo=None))
                next_occurrence_naive = rule_set.after(now_local.replace(tzinfo=None), inc=True)
                if next_occurrence_naive:
                    target_local = next_occurrence_naive.replace(tzinfo=user_tz)
            except Exception:
                pass # Fall back to computed target_local

        target_utc = target_local.astimezone(timezone.utc)
        formatted_date = target_local.strftime("%A, %b %d")
        formatted_time = target_local.strftime("%I:%M %p").lstrip("0")
        
        if intent.kind == "recurring":
            msg = f"Scheduled recurring reminder: '{intent.title}' starting {formatted_date} at {formatted_time} ({user_tz_str})."
        else:
            msg = f"Scheduled reminder: '{intent.title}' for {formatted_date} at {formatted_time} ({user_tz_str})."

        return target_utc, msg, None

    # Default fallback: 1 hour if nothing resolved
    fallback_utc = now_utc + timedelta(hours=1)
    return fallback_utc, f"Reminder set for '{intent.title}' in 1 hour.", None
