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

• `/link <your@email.com>` — Connect your Medly web account in 1 step
• `/timezone <Asia/Kolkata>` — View or update your local timezone
• `/pause` — Temporarily pause all active reminders
• `/resume` — Resume all scheduled reminders
• `/export` — Download a JSON export of all your confirmed data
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
(Compliant with DPDP Act principles of purpose limitation and user control)

1. **What we store:** Your Telegram ID, timezone, confirmed reminders, and structured journal entries.
2. **What we NEVER store:** Raw message audio or unconfirmed clinical free-text.
3. **Telegram Cloud Note:** Telegram bot chats are stored on Telegram servers and are not end-to-end encrypted. Avoid sharing highly confidential clinical documents over chat.
4. **LLM Processing:** Your query text is processed by OpenRouter models under zero-data-retention APIs.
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
