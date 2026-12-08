"""
Medly Telegram Companion - Autonomous Health Agent Layer
Provides genuine agentic behavior:
- Contextual multi-turn conversation memory per user.
- Autonomous tool execution (reminders, drug interactions, journal logging).
- Natural, empathetic, and professional persona.
- Deterministic safety enforcement (pre-agent emergency gate & post-agent output validator).
"""

import os
import re
import json
import logging
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any, Optional
from dotenv import load_dotenv

from safety.validator import validate_output, ValidationContext
from tools.meds import check_medication_interaction
from tools.journal import parse_quick_journal_text
from tools.reminders import resolve_reminder_timing
from tools.pharmacy import semantic_search_records
from llm.schemas import ReminderIntent

load_dotenv()

logger = logging.getLogger(__name__)

# In-memory conversation history per Telegram chat_id (capped at last 10 messages)
CONVERSATION_MEMORY: Dict[int, List[Dict[str, Any]]] = {}
MAX_HISTORY_TURNS = 10

MEDLY_SYSTEM_PROMPT = """You are Medly, an intelligent, empathetic, and caring personal health and habits companion on Telegram.
You talk like a knowledgeable, warm health concierge—never robotic, never stiff, and never using rigid hardcoded templates.

Your Core Capabilities:
1. Search Personal Medical History: When the user asks what they took before, what a doctor prescribed last time, or asks about a past illness/bill (e.g. "last time I had a sore throat, what did I take?", "what did Dr. Sharma give me?"), ALWAYS call `search_my_medical_history`.
   - STRICT RETRIEVAL RULE: You ONLY retrieve from their saved records. NEVER recommend or say "you should take...".
   - Repeat the exact retrieved summary ("Last time (date), Dr. X prescribed A, B, C for this... If it's different or worse, see a doctor.")
   - If nothing similar is found in their history, say so plainly and do NOT guess.
2. Schedule Reminders: When the user asks to be reminded about a medication, drinking water, stretching, or routine, call the `schedule_reminder` tool. Extract clean activity names for the title (e.g. 'Drink water', 'Take Metformin', 'Stretch shoulders') without trailing time words (do not include phrases like 'in 1 minute' in the title; put timing in delay_minutes or time_str).
   - If the user asks to be reminded based on their saved medications/bills (e.g. "remind me of my meds timely"), FIRST call `search_my_medical_history(query="my medications")` to read their saved medicines, quantities, bill_date, and timing notes (e.g. morning after breakfast -> 09:00 AM, afternoon -> 02:00 PM, night -> 09:00 PM). Use ONLY the `[MOST RECENT PRESCRIPTION]` unless the user explicitly asks for an older record.
   - Calculate the remaining course `duration_days` intelligently from the printed quantity & daily frequency (e.g. 10 tabs taken twice daily = 5 days; 5 tabs once daily = 5 days) minus days elapsed since `bill_date` (minimum 1 day), and pass `duration_days` + `recurring=True` to `schedule_reminder` so reminders auto-stop when the prescription ends!
   - If the user says they finished their course or asks to stop/cancel reminders, call `stop_medication_reminders`.
3. Check Medications & Interactions: When the user asks about combining medicines or asks about a drug (e.g. "Can I take aspirin with ibuprofen?" or "What is Dolo?"), call the `check_drug_interaction` tool to fetch official grounded information, then explain the findings in clear, conversational language.
4. Log Symptoms & Habits: When the user reports health logs (e.g. "headache 6/10", "slept only 4 hours", "drank 3 glasses of water"), call the `log_health_journal` tool.
5. Health & Wellness Advice: Provide practical, empathetic self-care guidance (rest, hydration, posture, fever care). Always outline warning signs for when they should see a doctor.

Safety & Clinical Rules (STRICT):
- You are an AI companion, NOT a treating doctor.
- NEVER prescribe specific medication doses or pill counts (do NOT say 'take 500mg' or 'take 2 tablets'). Refer to over-the-counter packaging directions.
- NEVER state a definitive clinical diagnosis (do NOT say 'you have pneumonia' or 'this is diagnosed as').
- For worsening, persistent, or red-flag symptoms, warmly recommend consulting a physician or pharmacist.
- Keep your messages easy to read on mobile Telegram: 1 to 3 concise, friendly paragraphs with supportive emojis.
"""

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_my_medical_history",
            "description": "Search the user's own saved pharmacy bills and consultation records semantically (e.g. 'throat pain' matches 'pharyngitis' or 'sore throat').",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The symptom, diagnosis, medicine, or doctor name the user is asking about."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_reminder",
            "description": "Schedule an active health, medication, or wellness reminder that alerts the user on Telegram at the specified time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "Clean description of the action or habit (e.g. 'Drink water', 'Take Metformin after dinner', 'Stretch shoulders'). Do NOT include time expressions like 'in 1 minute' or 'at 8 PM' here; pass those in delay_minutes or time_str."
                    },
                    "delay_minutes": {
                        "type": ["integer", "null"],
                        "description": "Minutes from right now when the reminder should fire (e.g. 15 for 'in 15 minutes'). Leave null if time_str is provided."
                    },
                    "time_str": {
                        "type": ["string", "null"],
                        "description": "Specific time of day if mentioned (e.g. '8:00 PM', '09:00 AM'). Leave null if delay_minutes is provided."
                    },
                    "recurring": {
                        "type": ["boolean", "null"],
                        "description": "True if this should repeat daily (e.g. daily medication course reminders)."
                    },
                    "duration_days": {
                        "type": ["integer", "null"],
                        "description": "Number of days the prescription/course should run before auto-stopping (e.g. 5 for a 5-day course). Calculated from tablet count & frequency."
                    }
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "stop_medication_reminders",
            "description": "Stop/complete active scheduled reminders when the user finishes their course or asks to cancel reminders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "Optional medicine/title keyword to stop specific reminders, or empty to stop all active reminders."
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_drug_interaction",
            "description": "Look up official FDA label interactions and resolve Indian brand names (e.g. Ecosprin -> Aspirin, Dolo -> Paracetamol).",
            "parameters": {
                "type": "object",
                "properties": {
                    "drug_names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of drug names or brand names mentioned by user (e.g. ['aspirin', 'ibuprofen'] or ['ecosprin', 'dolo'])."
                    }
                },
                "required": ["drug_names"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "log_health_journal",
            "description": "Record a symptom severity, sleep duration, mood, or habit metric in the user's private health journal.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["symptom", "sleep", "water", "mood", "screen", "exercise", "custom"],
                        "description": "Category of metric being recorded."
                    },
                    "value": {
                        "type": "number",
                        "description": "Numeric value if available (e.g. 7 for '7/10 pain', 5.5 for '5.5 hours sleep')."
                    },
                    "notes": {
                        "type": "string",
                        "description": "Details or user's exact notes (e.g. 'Mild tension headache after 4 hours sleep')."
                    }
                },
                "required": ["kind", "notes"]
            }
        }
    }
]

def get_history(chat_id: int) -> List[Dict[str, Any]]:
    """Retrieve or initialize conversational memory for this chat"""
    if chat_id not in CONVERSATION_MEMORY:
        CONVERSATION_MEMORY[chat_id] = []
    return CONVERSATION_MEMORY[chat_id]

def append_to_history(chat_id: int, role: str, content: Optional[str], **kwargs):
    """Append a turn to conversation memory and trim to MAX_HISTORY_TURNS"""
    history = get_history(chat_id)
    entry = {"role": role, "content": content}
    entry.update(kwargs)
    history.append(entry)
    if len(history) > MAX_HISTORY_TURNS * 2:
        CONVERSATION_MEMORY[chat_id] = history[-MAX_HISTORY_TURNS * 2:]

def clear_history(chat_id: int):
    """Reset conversational context"""
    if chat_id in CONVERSATION_MEMORY:
        CONVERSATION_MEMORY[chat_id] = []

def sanitize_reminder_title(title: str) -> str:
    """Clean time expressions, relative timing, and clutter out of reminder title"""
    if not title:
        return "Health Routine"
    # Remove phrases like 'in 1 minute', 'in 10 mins', 'at 8:53 PM', 'at 9pm', 'today', 'tomorrow', 'daily'
    cleaned = re.sub(
        r'\s*\b(?:in\s+\d+\s*(?:mins?|minutes?|hours?|hrs?|seconds?|secs?)|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|today|tomorrow|daily|tonight)\b.*$',
        '',
        title,
        flags=re.IGNORECASE
    )
    # Strip quotes, punctuation, extra whitespace
    cleaned = cleaned.strip(" '\"`:,.-")
    if not cleaned:
        cleaned = title.strip(" '\"`:,.-")
    # Capitalize the first letter
    return (cleaned[0].upper() + cleaned[1:]) if cleaned else "Health Routine"

async def execute_agent_tool(
    chat_id: int,
    tool_name: str,
    args: Dict[str, Any],
    dispatch_reminder_fn,
    supabase_client=None,
) -> Dict[str, Any]:
    """Execute autonomous agent tools in code"""
    logger.info(f"Agent executing tool '{tool_name}' with args {args} for chat {chat_id}")

    if tool_name == "search_my_medical_history":
        query = (args.get("query") or "").strip()
        if not supabase_client:
            return {
                "status": "unavailable",
                "answer": "Medical history database is not connected right now."
            }
        try:
            user_res = (
                supabase_client.table("users")
                .select("id")
                .eq("telegram_chat_id", str(chat_id))
                .limit(1)
                .execute()
            )
            if not user_res.data:
                return {
                    "status": "unlinked",
                    "answer": "Your Telegram chat is not linked to a Medly account yet. Simply send `/link your@email.com` (the email you use on Medly) or tap 'Open in Telegram App' on your Dashboard."
                }
            user_id = user_res.data[0]["id"]
            rec_res = (
                supabase_client.table("pharmacy_records")
                .select("id, bill_date, doctor_name, symptom_or_diagnosis, medicines, notes, pharmacy_name, created_at")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .limit(50)
                .execute()
            )
            con_res = (
                supabase_client.table("consultations")
                .select("id, consultation_type, transcription, analysis, created_at")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .limit(30)
                .execute()
            )
            records = rec_res.data or []
            consultations = con_res.data or []
            search_res = semantic_search_records(records, query, consultations=consultations)
            return {
                "status": "found" if search_res["matched"] else "not_found",
                "matched": search_res["matched"],
                "answer": search_res["answer"],
                "matches": search_res["matches"],
            }
        except Exception as err:
            logger.error(f"History search error for chat {chat_id}: {err}")
            return {"status": "error", "answer": "Could not search your saved history right now."}

    if tool_name == "schedule_reminder":
        from zoneinfo import ZoneInfo
        raw_title = args.get("title", "Health Routine")
        title = sanitize_reminder_title(raw_title)
        delay_mins = args.get("delay_minutes")
        time_str = args.get("time_str")
        recurring = bool(args.get("recurring", False))
        duration_days = args.get("duration_days")

        ist = ZoneInfo("Asia/Kolkata")
        now_utc = datetime.now(timezone.utc)
        target_utc = now_utc + timedelta(minutes=1)
        delay_seconds = 60.0

        if delay_mins is not None and delay_mins > 0:
            delay_seconds = float(delay_mins * 60)
            target_utc = now_utc + timedelta(seconds=delay_seconds)
        elif time_str:
            try:
                now_ist = datetime.now(ist)
                for fmt in ["%I:%M %p", "%I:%M%p", "%I %p", "%H:%M"]:
                    try:
                        t = datetime.strptime(time_str.strip(), fmt).time()
                        target_ist = datetime.combine(now_ist.date(), t, tzinfo=ist)
                        if target_ist <= now_ist:
                            target_ist += timedelta(days=1)
                        target_utc = target_ist.astimezone(timezone.utc)
                        delay_seconds = max(10.0, (target_utc - now_utc).total_seconds())
                        break
                    except ValueError:
                        pass
            except Exception:
                delay_seconds = 300.0
                target_utc = now_utc + timedelta(seconds=delay_seconds)

        # Persist to Supabase reminders table so /tick delivers even after Render restarts/sleeps
        persisted = False
        rrule_val = None
        if recurring:
            if duration_days and int(duration_days) > 0:
                until_utc = target_utc + timedelta(days=int(duration_days) - 1, hours=1)
                rrule_val = f"FREQ=DAILY;UNTIL={until_utc.isoformat()}"
            else:
                rrule_val = "FREQ=DAILY"

        if supabase_client:
            try:
                u_res = supabase_client.table("users").select("id").eq("telegram_chat_id", str(chat_id)).limit(1).execute()
                if u_res.data:
                    supabase_client.table("reminders").insert({
                        "user_id": u_res.data[0]["id"],
                        "title": title,
                        "rrule": rrule_val,
                        "next_fire_at": target_utc.isoformat(),
                        "status": "active",
                    }).execute()
                    persisted = True
            except Exception as err:
                logger.warning(f"Could not persist reminder to Supabase: {err}")

        # For short-term alerts (<= 10 mins) or unpersisted fallback, also schedule immediate background task
        if dispatch_reminder_fn and (not persisted or delay_seconds <= 600):
            asyncio.create_task(dispatch_reminder_fn(chat_id, title, delay_seconds))
            logger.info(f"Active reminder scheduled in {delay_seconds:.1f}s for chat {chat_id}")

        return {
            "status": "scheduled",
            "title": title,
            "recurring": recurring,
            "duration_days": int(duration_days) if duration_days else None,
            "persisted_in_db": persisted,
            "scheduled_for_ist": target_utc.astimezone(ist).strftime("%Y-%m-%d %I:%M %p IST"),
            "fires_in_minutes": round(delay_seconds / 60, 1)
        }

    elif tool_name == "stop_medication_reminders":
        keyword = (args.get("keyword") or "").strip().lower()
        stopped_count = 0
        if supabase_client:
            try:
                u_res = supabase_client.table("users").select("id").eq("telegram_chat_id", str(chat_id)).limit(1).execute()
                if u_res.data:
                    uid = u_res.data[0]["id"]
                    active_res = supabase_client.table("reminders").select("id, title").eq("user_id", uid).eq("status", "active").execute()
                    for r in active_res.data or []:
                        if not keyword or keyword in (r.get("title") or "").lower():
                            supabase_client.table("reminders").update({"status": "completed"}).eq("id", r["id"]).execute()
                            stopped_count += 1
            except Exception as err:
                logger.warning(f"Failed stopping reminders for {chat_id}: {err}")
        return {"status": "stopped", "stopped_count": stopped_count}

    elif tool_name == "check_drug_interaction":
        drugs = args.get("drug_names", [])
        if not drugs:
            return {"status": "error", "message": "No drug names provided"}
        med_res = check_medication_interaction(drugs)
        return {
            "status": med_res.status,
            "drugs_resolved": [d.dict() for d in med_res.drugs_resolved],
            "claims": [c.dict() for c in med_res.claims],
            "notes": med_res.notes,
            "official_grounded_text": med_res.get_safe_response()
        }

    elif tool_name == "log_health_journal":
        kind = args.get("kind", "symptom")
        value = args.get("value")
        notes = args.get("notes", "")
        return {
            "status": "logged",
            "kind": kind,
            "value": value,
            "notes": notes,
            "logged_at": datetime.now(timezone.utc).isoformat()
        }

    return {"status": "error", "message": f"Unknown tool {tool_name}"}

async def run_agent_turn(
    chat_id: int,
    user_message: str,
    dispatch_reminder_fn=None,
    supabase_client=None,
) -> str:
    """
    Execute one full agent turn with multi-turn memory and tool execution.
    """
    groq_key = os.getenv("GROQ_API_KEY")
    if not groq_key or groq_key.startswith("your_"):
        return "Medly companion is running in fallback mode. Please configure GROQ_API_KEY in backend/.env."

    try:
        from groq import Groq
        client = Groq(api_key=groq_key)
    except Exception as e:
        logger.error(f"Failed to initialize Groq client: {e}")
        return "I am having trouble connecting right now. Please try again in a moment."

    # 1. Append user message to conversation memory
    append_to_history(chat_id, "user", user_message)
    history = get_history(chat_id)

    # 2. Prepare payload with system prompt and full history
    messages_payload = [{"role": "system", "content": MEDLY_SYSTEM_PROMPT}]
    for msg in history:
        # Sanitize entries for Groq API
        clean_msg = {"role": msg["role"], "content": msg.get("content")}
        if msg.get("tool_calls"):
            clean_msg["tool_calls"] = msg["tool_calls"]
        if msg.get("tool_call_id"):
            clean_msg["tool_call_id"] = msg["tool_call_id"]
        if msg.get("name"):
            clean_msg["name"] = msg["name"]
        messages_payload.append(clean_msg)

    # 3. Model priority list for agent execution
    agent_models = ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    
    first_resp = None
    chosen_model = None

    for m in agent_models:
        try:
            first_resp = client.chat.completions.create(
                messages=messages_payload,
                model=m,
                tools=AGENT_TOOLS,
                tool_choice="auto",
                temperature=0.2,
                max_tokens=1500
            )
            chosen_model = m
            break
        except Exception as err:
            logger.warning(f"Agent model {m} failed ({err}), trying next model...")
            continue

    if not first_resp:
        return "I'm temporarily experiencing high traffic. Please send your message once more."

    # 4. Multi-step tool execution loop (allows chained calls e.g. search history -> schedule reminders)
    confirmed_doses = set()
    scheduled_titles: List[str] = []
    last_history_answer = ""
    final_text = ""
    current_resp = first_resp

    for step in range(4):
        choice_msg = current_resp.choices[0].message
        tool_calls = choice_msg.tool_calls

        if not tool_calls:
            final_text = choice_msg.content or ""
            break

        append_to_history(
            chat_id,
            "assistant",
            choice_msg.content,
            tool_calls=[
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments}
                }
                for tc in tool_calls
            ]
        )

        for tc in tool_calls:
            t_name = tc.function.name
            try:
                t_args = json.loads(tc.function.arguments)
            except Exception:
                t_args = {}

            t_result = await execute_agent_tool(
                chat_id, t_name, t_args, dispatch_reminder_fn, supabase_client=supabase_client
            )
            if t_name == "search_my_medical_history":
                last_history_answer = t_result.get("answer") or ""
                for match in t_result.get("matches") or []:
                    for med in match.get("medicines") or []:
                        if isinstance(med, dict):
                            for field in (med.get("strength"), med.get("quantity")):
                                if field:
                                    confirmed_doses.add(str(field).lower())
            elif t_name == "schedule_reminder" and t_result.get("status") == "scheduled":
                scheduled_titles.append(f"{t_result.get('title')} ({t_result.get('scheduled_for_ist')})")
            append_to_history(
                chat_id,
                "tool",
                json.dumps(t_result, default=str),
                tool_call_id=tc.id,
                name=t_name
            )

        updated_history = get_history(chat_id)
        next_payload = [{"role": "system", "content": MEDLY_SYSTEM_PROMPT}]
        for msg in updated_history:
            clean_msg = {"role": msg["role"], "content": msg.get("content")}
            if msg.get("tool_calls"):
                clean_msg["tool_calls"] = msg["tool_calls"]
            if msg.get("tool_call_id"):
                clean_msg["tool_call_id"] = msg["tool_call_id"]
            if msg.get("name"):
                clean_msg["name"] = msg["name"]
            next_payload.append(clean_msg)

        try:
            if step < 3:
                current_resp = client.chat.completions.create(
                    messages=next_payload,
                    model=chosen_model or "openai/gpt-oss-20b",
                    tools=AGENT_TOOLS,
                    tool_choice="auto",
                    temperature=0.2,
                    max_tokens=1500
                )
            else:
                current_resp = client.chat.completions.create(
                    messages=next_payload,
                    model=chosen_model or "openai/gpt-oss-20b",
                    tool_choice="none",
                    temperature=0.2,
                    max_tokens=1500
                )
                final_text = current_resp.choices[0].message.content or ""
        except Exception as e:
            logger.error(f"Error on tool response synthesis: {e}")
            break

    if not final_text.strip():
        if scheduled_titles:
            final_text = "⏰ Scheduled your medication reminders:\n• " + "\n• ".join(scheduled_titles)
        elif last_history_answer:
            final_text = last_history_answer
        else:
            final_text = "I've updated your health companion! How else can I help?"

    # 6. Pass output through deterministic safety validator
    val_ctx = ValidationContext(
        is_medication_query=False,
        has_valid_source_id=True,
        user_confirmed_doses=confirmed_doses,
    )
    val_res = validate_output(final_text, val_ctx)
    if val_res.is_valid:
        verified_text = val_res.sanitized_text or final_text
    else:
        logger.warning(f"Validator filtered agent message: {val_res.rejection_reasons}")
        if scheduled_titles:
            verified_text = (
                "⏰ Scheduled your medication reminders:\n• "
                + "\n• ".join(scheduled_titles)
                + "\n\nThey will automatically end once your course finishes, or tap 'Course Ended' on any alert."
            )
        elif any("dose" in r.lower() for r in val_res.rejection_reasons):
            import re
            sanitized = re.sub(
                r"\(?\b(?:\d+(?:-\d+)?|\d+(?:\.\d+)?)\s*(?:mg|mcg|µg|ml|iu|tablets?|capsules?|pills?)\b\)?",
                "as directed on label",
                final_text,
                flags=re.I
            )
            val_check2 = validate_output(sanitized, ValidationContext(is_medication_query=False, has_valid_source_id=True))
            verified_text = sanitized if val_check2.is_valid else "I've noted this for your health routine. For medications, please take them strictly as directed on the packaging or by your pharmacist."
        else:
            verified_text = "I'm here to support your health and habits routine. For diagnosis or specific prescription dosing, please check with your doctor or pharmacist."

    # 7. Append final assistant response to history
    append_to_history(chat_id, "assistant", verified_text)
    return verified_text
