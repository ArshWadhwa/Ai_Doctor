"""
AI Health Companion - F5 Morning Digest
Section 7 of Design Spec v2.

Builds idempotent daily morning summary for a user's local date.
Prevents duplicate sends with (user_id, local_date) idempotency key.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional

def build_morning_digest(
    user_id: str,
    user_tz_str: str,
    today_reminders: List[Dict[str, Any]],
    pending_followups: List[Dict[str, Any]],
    aqi_summary: Optional[str] = None
) -> Dict[str, Any]:
    """
    Construct morning digest with idempotent day key.
    """
    try:
        user_tz = ZoneInfo(user_tz_str)
    except Exception:
        user_tz = ZoneInfo("Asia/Kolkata")

    now_local = datetime.now(timezone.utc).astimezone(user_tz)
    local_date_str = now_local.strftime("%Y-%m-%d")
    formatted_date = now_local.strftime("%A, %b %d")

    idempotency_key = f"digest:{user_id}:{local_date_str}"

    lines = [f"🌅 **Morning Digest — {formatted_date}**"]

    if today_reminders:
        lines.append("\n📅 **Today's Reminders:**")
        for r in today_reminders:
            time_str = r.get("time_str", "Today")
            lines.append(f"• {time_str}: {r.get('title', 'Reminder')}")
    else:
        lines.append("\n📅 No scheduled reminders for today.")

    if pending_followups:
        lines.append("\n🩺 **Follow-ups:**")
        for f in pending_followups:
            lines.append(f"• {f.get('note', 'Check-in on previous symptom')}")

    if aqi_summary:
        lines.append(f"\n🌫️ **Environment:** {aqi_summary}")

    lines.append("\nHave a healthy and productive day! Reply anytime to set a new task.")

    return {
        "idempotency_key": idempotency_key,
        "local_date": local_date_str,
        "message": "\n".join(lines),
        "total_items": len(today_reminders) + len(pending_followups)
    }
