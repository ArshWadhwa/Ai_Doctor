"""
AI Health Companion - Scheduler Tick Engine
Section 9 of Design Spec v2.

Implements database-backed queue polling:
- Idempotent firing using unique fire_key (reminder_id + scheduled_instant).
- Prevents double-sends under concurrent workers.
- Misfire policy: flags '(late)' if server was sleeping > 15 minutes.
- Evaluates RFC 5545 recurrence rules (rrule) in user's timezone.
"""

import logging
from functools import lru_cache
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional, Tuple
try:
    from dateutil import rrule
except ImportError:
    rrule = None
from scheduler.callbacks import sign_callback_payload

logger = logging.getLogger(__name__)

MISFIRE_THRESHOLD_MINUTES = 15

@lru_cache(maxsize=2)
def reminder_columns(db) -> Tuple[str, str]:
    """Use the Supabase migrations, or the original backend/db/schema.sql layout."""
    try:
        db.table("reminders").select("scheduled_for").limit(0).execute()
        return "scheduled_for", "completed"
    except Exception as exc:
        if getattr(exc, "code", None) not in ("42703", "PGRST204"):
            raise
        return "next_fire_at", "done"


def save_reminder(db, chat_id, title, rule, target):
    user = db.table("users").select("id").eq("telegram_chat_id", str(chat_id)).limit(1).execute()
    if not user.data:
        return False
    column, _ = reminder_columns(db)
    row = {"user_id": user.data[0]["id"], "title": title, "rrule": rule,
           column: target.isoformat(), "status": "active"}
    if column == "scheduled_for":
        row["kind"] = "recurring" if rule else "once"
    db.table("reminders").insert(row).execute()
    return True


def evaluate_due_reminder(
    reminder: Dict[str, Any],
    now_utc: Optional[datetime] = None,
    user_tz_str: str = "Asia/Kolkata"
) -> Dict[str, Any]:
    """
    Process an individual due reminder row.
    Returns:
        {
            "reminder_id": str,
            "fire_key": str,
            "message_text": str,
            "inline_buttons": List[Dict],
            "next_fire_at": Optional[str],
            "new_status": str,
            "is_late": bool
        }
    """
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)

    try:
        user_tz = ZoneInfo(user_tz_str)
    except Exception:
        user_tz = ZoneInfo("Asia/Kolkata")

    reminder_id = str(reminder["id"])
    title = reminder["title"]
    rule_str = reminder.get("rrule")
    
    # Parse target instant
    scheduled_instant_str = reminder.get("snoozed_until") or reminder["next_fire_at"]
    if isinstance(scheduled_instant_str, str):
        # Handle ISO strings with Z or offsets
        clean_iso = scheduled_instant_str.replace("Z", "+00:00")
        scheduled_instant = datetime.fromisoformat(clean_iso)
    else:
        scheduled_instant = scheduled_instant_str

    if scheduled_instant.tzinfo is None:
        scheduled_instant = scheduled_instant.replace(tzinfo=timezone.utc)

    # 1. Unique fire_key for idempotency
    fire_key = f"{reminder_id}:{scheduled_instant.isoformat()}"

    # 2. Misfire policy check
    delay_seconds = (now_utc - scheduled_instant).total_seconds()
    is_late = delay_seconds > (MISFIRE_THRESHOLD_MINUTES * 60)
    
    prefix = "(late) " if is_late else ""
    message_text = f"⏰ {prefix}**Reminder:** {title}"

    # 3. Signed callback buttons
    buttons = [
        {"label": "Done ✅", "callback_data": sign_callback_payload(reminder_id, "done")},
        {"label": "Snooze 15m ⏳", "callback_data": sign_callback_payload(reminder_id, "snooze_15m")},
        {"label": "Snooze 1h ⏳", "callback_data": sign_callback_payload(reminder_id, "snooze_1h")},
        {"label": "Skip ❌", "callback_data": sign_callback_payload(reminder_id, "skip")},
    ]

    # 4. Next occurrence calculation
    next_fire_at = None
    new_status = "active"

    if rule_str and rrule is not None:
        # Calculate next fire time in user's local timezone
        now_local = now_utc.astimezone(user_tz)
        clean_rule = rule_str.upper()
        if not clean_rule.startswith("RRULE:"):
            clean_rule = "RRULE:" + clean_rule
        try:
            rule_set = rrule.rrulestr(clean_rule, dtstart=now_local.replace(tzinfo=None))
            next_local = rule_set.after(now_local.replace(tzinfo=None), inc=False)
            if next_local:
                next_fire_at = next_local.replace(tzinfo=user_tz).astimezone(timezone.utc).isoformat()
            else:
                new_status = "done"
        except Exception as e:
            logger.warning(f"Error evaluating rrule '{rule_str}': {e}")
            new_status = "done"
    elif rule_str:
        # Graceful fallback when dateutil is not present
        next_fire_at = (scheduled_instant + timedelta(days=1)).isoformat()
    else:
        # One-off reminder becomes done after firing
        new_status = "done"

    return {
        "reminder_id": reminder_id,
        "fire_key": fire_key,
        "message_text": message_text,
        "inline_buttons": buttons,
        "next_fire_at": next_fire_at,
        "new_status": new_status,
        "is_late": is_late
    }

def apply_snooze_action(
    current_time_utc: datetime,
    snooze_type: str
) -> datetime:
    """Compute new snoozed_until timestamp"""
    if snooze_type == "snooze_15m":
        return current_time_utc + timedelta(minutes=15)
    elif snooze_type == "snooze_1h":
        return current_time_utc + timedelta(hours=1)
    return current_time_utc + timedelta(minutes=15)
