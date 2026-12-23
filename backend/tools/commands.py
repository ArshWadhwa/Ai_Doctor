"""
AI Health Companion - F7 Commands & Data Control
Section 7 & Section 13 of Design Spec v2.

Implements user data sovereignty:
/timezone, /pause, /resume, /export, /delete_my_data, /help, /privacy
"""

import json
from zoneinfo import ZoneInfo, available_timezones
from typing import Dict, Any, List

HELP_TEXT = """
🤖 **AI Health Companion — Available Commands**

• `/link` — Learn how to connect from your Medly dashboard
• `/timezone <Asia/Kolkata>` — View or update your local timezone
• `/reminders` — Review or cancel upcoming reminders
• `/pause` — Pause all active reminders immediately
• `/resume` — Resume paused upcoming reminders
• `/clear` — Clear conversation memory
• `/delete_my_data` — Permanently delete all your records from the database
• `/privacy` — Read our data handling policy and security disclosures
• `/help` — Show this command reference

You can also type naturally:
- *"Remind me in 30 minutes to drink water"*
- *"Can I take Dolo with Combiflam?"*
- *"Logged 6h sleep, feeling energized"*
"""

PRIVACY_TEXT = """
🔒 **AI Health Companion — Privacy & Data Disclosure**
1. **What we store:** Linked account, timezone, reminder drafts, schedules and your responses.
2. **Notifications:** Routine details are hidden until you request them. Recovery prompts ask how you feel.
3. **Telegram:** Bot chats use Telegram cloud storage. Avoid sharing highly sensitive details.
4. **AI:** Messages and relevant records may be processed by AI providers.
5. **Right to Erasure:** You can run `/delete_my_data` at any time to purge all your records.
"""

def handle_timezone_command(user_input: str) -> Dict[str, Any]:
    """Parse and validate IANA timezone, e.g. /timezone Asia/Kolkata"""
    parts = user_input.strip().split()
    if len(parts) < 2:
        return {
            "success": False,
            "message": "Please specify a valid timezone name, e.g. `/timezone Asia/Kolkata` or `/timezone Europe/London`."
        }
    
    tz_candidate = parts[1].strip()
    try:
        ZoneInfo(tz_candidate)
        return {
            "success": True,
            "timezone": tz_candidate,
            "message": f"Timezone successfully updated to **{tz_candidate}**."
        }
    except Exception:
        return {
            "success": False,
            "message": f"'{tz_candidate}' is not recognized. Please use standard IANA timezones (e.g. `Asia/Kolkata`, `America/New_York`)."
        }

def format_export_data(
    user_id: str,
    user_record: Dict[str, Any],
    reminders: List[Dict[str, Any]],
    journal_entries: List[Dict[str, Any]]
) -> str:
    """Export complete user data payload conforming to Spec v2 /export command"""
    payload = {
        "export_metadata": {
            "user_id": user_id,
            "exported_at": "now",
            "format_version": "v2.0"
        },
        "user_profile": user_record,
        "reminders": reminders,
        "journal_entries": journal_entries
    }
    return json.dumps(payload, indent=2, default=str)
