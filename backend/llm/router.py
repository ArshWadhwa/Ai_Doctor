"""
AI Health Companion - Router LLM Layer
Section 10 of Design Spec v2.

Routes incoming user messages to structured tools:
- F1: schedule_reminder
- F2: check_medication_interaction
- F3: log_symptom_journal
- F5: morning_digest
- F7: commands (/timezone, /export, etc.)

Rules:
1. Short rule-based system prompt.
2. Never answers health questions directly with ungrounded text.
3. Multi-model fallback across resilient OpenRouter models.
4. Structured JSON output matching Pydantic schemas.
"""

import os
import re
import json
import logging
import datetime as dt
import requests
from dotenv import load_dotenv
from typing import Optional, Dict, Any, List
from llm.schemas import RouterIntent, ReminderIntent, MedCheckIntent, JournalIntent

load_dotenv()

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

FALLBACK_MODELS = [
    "openrouter/free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
    "liquid/lfm-3-1.7b:free"
]

ROUTER_SYSTEM_PROMPT = """You are the Intent Router for AI Health Companion.
Your sole job is to classify the user's intent into a structured JSON payload.
You MUST NEVER provide direct clinical diagnosis, prescriptions, or dosing advice.

Supported Intent Types:
1. 'reminder': Scheduling a one-off or recurring reminder or habit nudge (e.g. "remind me to take medicine at 8pm").
2. 'med_check': Inquiring about a medication, brand name, or drug-drug interaction (e.g. "can I take aspirin with ibuprofen").
3. 'journal': ONLY for recording tracking logs (e.g. "headache 6/10", "slept 4h", "log: felt dizzy this morning"). If the user is asking a question or seeking advice (e.g. "what should I do?", "how to treat fever?"), you MUST classify it as 'general_chat', NOT 'journal'.
4. 'command': System commands starting with / (e.g. /timezone, /export, /delete_my_data, /help, /privacy).
5. 'general_chat': Health questions, symptom guidance inquiries, greetings, or conversational questions.

CRITICAL: Return ONLY valid JSON adhering strictly to the schema below without markdown formatting or preamble:
{
  "intent": "reminder" | "med_check" | "journal" | "command" | "general_chat",
  "confidence": 1.0,
  "reminder": {
    "title": "task description",
    "kind": "once" | "recurring",
    "local_time": "HH:MM:SS" or null,
    "date": "YYYY-MM-DD" or null,
    "rrule": "FREQ=DAILY" or null,
    "relative_minutes": 45 or null,
    "ambiguity": ["am_pm" | "date" | "time" | "recurrence"]
  },
  "med_check": {
    "drug_names": ["drug1", "drug2"],
    "raw_query": "user text"
  },
  "journal": {
    "kind": "symptom" | "sleep" | "screen" | "mood" | "habit" | "custom",
    "value": 6.0,
    "unit": "/10" or "hours",
    "note": "details"
  },
  "command": "/help",
  "reply_text": "text for general_chat only"
}
"""

def parse_intent_heuristic(text: str) -> RouterIntent:
    """
    Deterministic fast heuristic router fallback when external LLM API is unavailable.
    Guarantees zero-downtime routing.
    """
    cleaned = text.strip()
    lower = cleaned.lower()

    # Commands
    if cleaned.startswith("/"):
        cmd = cleaned.split()[0].lower()
        return RouterIntent(intent="command", command=cmd)

    # Reminders
    if any(k in lower for k in ["remind", "reminder", "alarm", "wake me", "notify me", "after lunch", "in 10 min", "in 15 min", "in 30 min", "in 45 min", "every day", "daily"]):
        title = cleaned
        for phrase in ["remind me to", "remind me", "set reminder to", "reminder:"]:
            if lower.startswith(phrase):
                title = cleaned[len(phrase):].strip()
                break

        rel_mins = None
        # Match "in X minutes"
        min_m = re.search(r'\bin\s+(\d+)\s*(?:min|mins|minute|minutes)\b', lower)
        if min_m:
            rel_mins = int(min_m.group(1))
        # Match "in X hours"
        hr_m = re.search(r'\bin\s+(\d+)\s*(?:hour|hours|hr|hrs)\b', lower)
        if hr_m:
            rel_mins = int(hr_m.group(1)) * 60

        # Match "at 8pm", "at 9:30 am", etc.
        loc_time = None
        time_m = re.search(r'\bat\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b', lower)
        if time_m:
            t_str = time_m.group(1).replace(" ", "")
            for fmt in ["%I:%M%p", "%I%p", "%H:%M"]:
                try:
                    loc_time = dt.datetime.strptime(t_str, fmt).time()
                    break
                except ValueError:
                    pass

        return RouterIntent(
            intent="reminder",
            reminder=ReminderIntent(
                title=title or "Task Reminder",
                kind="recurring" if any(w in lower for w in ["every", "daily", "weekly"]) else "once",
                relative_minutes=rel_mins,
                local_time=loc_time
            )
        )

    # Medication queries
    if any(k in lower for k in ["take with", "interact", "side effect", "aspirin", "dolo", "ecosprin", "combiflam", "ibuprofen", "metformin", "paracetamol", "medicine"]):
        words = [w.strip(",.?") for w in lower.split()]
        drugs = [w for w in words if w in ["aspirin", "ibuprofen", "dolo", "ecosprin", "combiflam", "paracetamol", "metformin", "telma", "pan-d"]]
        return RouterIntent(
            intent="med_check",
            med_check=MedCheckIntent(drug_names=drugs, raw_query=cleaned)
        )

    # Journaling (only when not asking an advice question)
    is_question = "?" in cleaned or any(q in lower for q in [
        "what should", "what to do", "what can", "how to", "how do", "should i", 
        "can i", "is it", "why", "help", "advice", "treatment", "tell me"
    ])

    if not is_question and (any(k in lower for k in ["slept", "/10"]) or lower.startswith("log:") or lower.startswith("record:")):
        return RouterIntent(
            intent="journal",
            journal=JournalIntent(kind="symptom", note=cleaned)
        )

    # Greetings vs General Health Inquiries
    clean_msg = lower.strip("!.?, ")
    if clean_msg in ["hi", "hello", "hey", "hola", "namaste", "good morning", "good evening", "who are you"]:
        return RouterIntent(
            intent="general_chat",
            reply_text="Hello! I am your AI Health Companion. I can help schedule reminders, check medication label interactions, or log symptoms in your personal journal."
        )

    return RouterIntent(
        intent="general_chat",
        reply_text=None
    )

def route_user_message(text: str) -> RouterIntent:
    """
    Route message using fast deterministic heuristics first for instant response (<1ms),
    then Groq JSON classification, with OpenRouter fallback.
    """
    # Fast-path for clear commands, structured reminders, and distinct drug checks
    fast_parsed = parse_intent_heuristic(text)
    if fast_parsed.intent == "command":
        return fast_parsed
    if fast_parsed.intent == "reminder" and fast_parsed.reminder and (fast_parsed.reminder.relative_minutes is not None or fast_parsed.reminder.local_time is not None):
        return fast_parsed
    if fast_parsed.intent == "med_check" and fast_parsed.med_check and len(fast_parsed.med_check.drug_names) >= 2:
        return fast_parsed

    # Try Groq for intelligent classification of ambiguous requests
    groq_key = os.getenv("GROQ_API_KEY") or GROQ_API_KEY
    if groq_key and not groq_key.startswith("your_"):
        try:
            from groq import Groq
            client = Groq(api_key=groq_key)
            comp = client.chat.completions.create(
                messages=[
                    {"role": "system", "content": ROUTER_SYSTEM_PROMPT},
                    {"role": "user", "content": text}
                ],
                model="openai/gpt-oss-20b",
                temperature=0.1,
                max_tokens=400,
                response_format={"type": "json_object"}
            )
            raw = comp.choices[0].message.content
            if raw:
                data = json.loads(raw)
                return RouterIntent(**data)
        except Exception as groq_err:
            logger.debug(f"Groq router failed ({groq_err}), falling back to OpenRouter...")

    if not OPENROUTER_API_KEY:
        return fast_parsed

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "messages": [
            {"role": "system", "content": ROUTER_SYSTEM_PROMPT},
            {"role": "user", "content": text}
        ],
        "temperature": 0.1,
        "max_tokens": 400
    }

    for model in FALLBACK_MODELS:
        payload["model"] = model
        try:
            resp = requests.post("https://openrouter.ai/api/v1/chat/completions", headers=headers, json=payload, timeout=6)
            if resp.status_code == 200:
                choice_msg = resp.json().get("choices", [{}])[0].get("message", {})
                content = (choice_msg.get("content") or "").strip()
                if not content:
                    continue
                # Clean any markdown code fences
                if content.startswith("```"):
                    content = content.strip("`")
                    if content.startswith("json"):
                        content = content[4:].strip()
                data = json.loads(content)
                return RouterIntent(**data)
        except Exception as e:
            logger.warning(f"Router model {model} failed ({e}), trying next fallback...")
            continue

    # Deterministic fallback
    return parse_intent_heuristic(text)
