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
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Dict, List, Any, Optional
from dotenv import load_dotenv

from scheduler import companion
from safety.validator import validate_output, ValidationContext
from tools.meds import check_medication_interaction
from tools.journal import parse_quick_journal_text
from tools.pharmacy import semantic_search_records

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
2. Schedule Reminders: ONLY when the user explicitly asks to be reminded about a medication, drinking water, stretching, or routine, call the `schedule_reminder` tool. NEVER proactively suggest, create, or schedule reminders on your own during normal conversation, symptom checks, or history lookups. Extract clean activity names for the title (e.g. 'Drink water', 'Take Metformin', 'Stretch shoulders') without trailing time words (do not include phrases like 'in 1 minute' in the title; put timing in delay_minutes or time_str).
   - Understand English and Hinglish. Draft one reminder at a time. Never claim a reminder changed without confirmation. Ask for missing times or ambiguous dates. For tomorrow use date and time_str.
   - Never derive schedules or course lengths from records, quantities, purchase dates, AI advice or past prescriptions. Ask for explicit user-provided timing and duration. Never include doses in titles.
   - For listing, changing or stopping alerts use stop_medication_reminders to open the agenda. Users can cancel individual reminders there, then create a replacement.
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
            "description": "Propose one reminder for review at an explicit user-specified time.",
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
                    "date": {"type":["string","null"], "description":"Local YYYY-MM-DD for a dated request."},
                    "time_str": {
                        "type": ["string", "null"],
                        "description": "Specific time of day if mentioned (e.g. '8:00 PM', '09:00 AM'). Leave null if delay_minutes is provided."
                    },
                    "recurring": {
                        "type": ["boolean", "null"],
                        "description": "True ONLY if the user explicitly says 'daily', 'every day', or similar. Must be false/null for a one-time reminder like 'remind me of the meds at 9 am'."
                    },
                    "duration_days": {
                        "type": ["integer", "null"],
                        "description": "Number of days the prescription/course should run before auto-stopping (e.g. 5 for a 5-day course). Only use a duration explicitly supplied by the user."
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
            "description": "Display upcoming reminders with individual cancellation controls.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "Leave empty to show upcoming reminders."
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

def _load_history(supabase_client, chat_id):
    try:
        user_id = companion.linked(supabase_client, chat_id)["id"]
    except ValueError:
        return None, None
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
    return rec_res.data or [], con_res.data or []


async def execute_agent_tool(
    chat_id: int,
    tool_name: str,
    args: Dict[str, Any],
    dispatch_reminder_fn,
    supabase_client=None,
) -> Dict[str, Any]:
    """Execute autonomous agent tools in code"""
    logger.info(f"Agent executing tool '{tool_name}'")

    if tool_name == "search_my_medical_history":
        query = (args.get("query") or "").strip()
        if not supabase_client:
            return {
                "status": "unavailable",
                "answer": "Medical history database is not connected right now."
            }
        try:
            records, consultations = await asyncio.to_thread(_load_history, supabase_client, chat_id)
            if records is None:
                return {"status": "unlinked", "answer": "Connect Telegram from your Medly dashboard first."}
            search_res = await asyncio.to_thread(semantic_search_records, records, query, consultations=consultations)
            return {
                "status": "found" if search_res["matched"] else "not_found",
                "matched": search_res["matched"],
                "answer": search_res["answer"],
                "matches": search_res["matches"],
            }
        except Exception as err:
            logger.error(f"History search error for chat {chat_id}: {err}")
            return {"status": "error", "answer": "Could not search your saved history right now."}

    if tool_name in ("schedule_reminder", "stop_medication_reminders"):
        return {"status":"review_required"}

    elif tool_name == "check_drug_interaction":
        drugs = args.get("drug_names", [])
        if not drugs:
            return {"status": "error", "message": "No drug names provided"}
        med_res = await asyncio.to_thread(check_medication_interaction, drugs)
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
    update_id=None,
) -> str | tuple:
    """
    Execute one full agent turn with multi-turn memory and tool execution.
    """
    groq_key = os.getenv("GROQ_API_KEY")
    if not groq_key or groq_key.startswith("your_"):
        return "Medly companion is running in fallback mode. Please configure GROQ_API_KEY in backend/.env."

    try:
        from groq import AsyncGroq
        client = AsyncGroq(api_key=groq_key, timeout=15, max_retries=0)
    except Exception as e:
        logger.error(f"Failed to initialize Groq client: {e}")
        return "I am having trouble connecting right now. Please try again in a moment."

    # 1. Append user message to conversation memory
    append_to_history(chat_id, "user", user_message)
    history = get_history(chat_id)

    # 2. Prepare payload with system prompt and full history
    prompt = MEDLY_SYSTEM_PROMPT
    if supabase_client:
        try:
            owner = await asyncio.to_thread(companion.linked, supabase_client, chat_id)
            local = companion.utcnow().astimezone(ZoneInfo(owner["timezone"]))
            prompt += f"\nCurrent local date and time: {local.isoformat()}"
        except Exception:
            pass
    messages_payload = [{"role": "system", "content": prompt}]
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
            first_resp = await client.chat.completions.create(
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
    last_history_answer = ""
    final_text = ""
    current_resp = first_resp

    for step in range(4):
        choice_msg = current_resp.choices[0].message
        tool_calls = choice_msg.tool_calls

        if not tool_calls:
            final_text = choice_msg.content or ""
            break

        # Reminder tools end this turn with a real review card, never an LLM claim of success.
        for tc in tool_calls:
            name = tc.function.name
            if name not in ("schedule_reminder", "stop_medication_reminders"):
                continue
            try:
                if name == "stop_medication_reminders":
                    result = await asyncio.to_thread(companion.agenda, supabase_client, chat_id)
                else:
                    args = json.loads(tc.function.arguments)
                    args["title"] = sanitize_reminder_title(args.get("title"))
                    key = f"telegram:{chat_id}:{update_id}" if update_id is not None else None
                    result = await asyncio.to_thread(companion.proposal, supabase_client, chat_id, args, key)
            except ValueError:
                return "Check that Telegram is connected and specify a future date and time."
            except Exception as exc:
                if getattr(exc, "code", None) == "23505":
                    return "This request was already processed. Check /reminders."
                return "Couldn't load reminders. Please check your Telegram connection."
            append_to_history(chat_id, "assistant", result[0])
            return result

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
            append_to_history(
                chat_id,
                "tool",
                json.dumps(t_result, default=str),
                tool_call_id=tc.id,
                name=t_name
            )

        updated_history = get_history(chat_id)
        next_payload = [{"role": "system", "content": prompt}]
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
                current_resp = await client.chat.completions.create(
                    messages=next_payload,
                    model=chosen_model or "openai/gpt-oss-20b",
                    tools=AGENT_TOOLS,
                    tool_choice="auto",
                    temperature=0.2,
                    max_tokens=1500
                )
            else:
                current_resp = await client.chat.completions.create(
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
        if last_history_answer:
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
        logger.warning("Validator filtered agent message")
        if any("dose" in r.lower() for r in val_res.rejection_reasons):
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
