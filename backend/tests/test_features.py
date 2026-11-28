"""
AI Health Companion - Feature Acceptance Tests (F1, F2, F3, F5, F7, Scheduler)
Sections 7 to 10 of Design Spec v2.

Tests:
- F1: Natural-Language Reminders (Timing resolution, Timezones, Ambiguity)
- F2: Grounded Medication Check (Indian brand map, OpenFDA grounding, Source citations)
- F3: Symptom & Habit Journal (Parsing, n>=10 honest statistics guardrail)
- F5: Morning Digest (Idempotency key)
- F7: Commands & Data Sovereignty (/timezone, /export)
- Scheduler: HMAC signed callbacks, fire_key idempotency, late misfire policy
"""

import pytest
import json
from datetime import datetime, date, time, timezone, timedelta
from zoneinfo import ZoneInfo
from llm.schemas import ReminderIntent, MedCheckIntent, JournalIntent
from tools.reminders import resolve_reminder_timing
from tools.meds import (
    resolve_drug_name,
    check_medication_interaction,
    INDIAN_BRAND_MAP
)
from tools.journal import parse_quick_journal_text, compute_honest_journal_statistics
from tools.digest import build_morning_digest
from tools.commands import handle_timezone_command, format_export_data
from scheduler.callbacks import sign_callback_payload, verify_callback_payload
from scheduler.tick import evaluate_due_reminder, apply_snooze_action

# ============================================================================
# 1. F1 NATURAL LANGUAGE REMINDERS ACCEPTANCE TESTS
# ============================================================================

def test_reminder_relative_minutes():
    now_utc = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    intent = ReminderIntent(title="Take vitamin", kind="once", relative_minutes=45)
    
    target_utc, msg, ambiguity = resolve_reminder_timing(intent, "Asia/Kolkata", now_utc=now_utc)
    assert ambiguity is None
    assert target_utc == datetime(2026, 11, 27, 10, 45, 0, tzinfo=timezone.utc)
    assert "in 45 minutes" in msg
    assert "Take vitamin" in msg

def test_reminder_ambiguity_triggers_clarification():
    intent = ReminderIntent(
        title="Dentist visit",
        kind="once",
        local_time=time(8, 0),
        ambiguity=["am_pm"]
    )
    target_utc, msg, clarification = resolve_reminder_timing(intent, "Asia/Kolkata")
    assert target_utc is None
    assert clarification is not None
    assert "Did you mean 8:00 AM or 8:00 PM?" in clarification["question"]
    assert len(clarification["options"]) == 2

def test_reminder_specific_time_in_future():
    now_utc = datetime(2026, 11, 27, 4, 0, 0, tzinfo=timezone.utc) # 9:30 AM IST
    intent = ReminderIntent(
        title="Lunch pill",
        kind="once",
        local_time=time(14, 0) # 2:00 PM IST
    )
    target_utc, msg, ambiguity = resolve_reminder_timing(intent, "Asia/Kolkata", now_utc=now_utc)
    assert ambiguity is None
    assert target_utc == datetime(2026, 11, 27, 8, 30, 0, tzinfo=timezone.utc) # 2:00 PM IST in UTC
    assert "2:00 PM" in msg

def test_reminder_recurring_rrule_daily():
    now_utc = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    intent = ReminderIntent(
        title="Drink water",
        kind="recurring",
        local_time=time(9, 0),
        rrule="FREQ=DAILY"
    )
    target_utc, msg, ambiguity = resolve_reminder_timing(intent, "Asia/Kolkata", now_utc=now_utc)
    assert ambiguity is None
    assert target_utc > now_utc
    assert "recurring" in msg.lower()

# ============================================================================
# 2. F2 MEDICATION CHECK ACCEPTANCE TESTS
# ============================================================================

def test_indian_brand_resolution_requires_confirmation():
    gen, d_class, needs_conf = resolve_drug_name("Ecosprin")
    assert gen == "aspirin"
    assert needs_conf is True

    # Exact generic needs no brand confirmation
    gen_asp, _, needs_conf_asp = resolve_drug_name("aspirin")
    assert gen_asp == "aspirin"
    assert needs_conf_asp is False

def test_med_check_unconfirmed_brand_asks_first():
    result = check_medication_interaction(["Ecosprin", "ibuprofen"], user_confirmed_pairs=False)
    assert result.status == "ambiguous"
    assert "Ecosprin" in result.notes
    assert "aspirin" in result.notes
    assert "Is this correct?" in result.notes

def test_med_check_confirmed_pair_returns_grounded_claims():
    result = check_medication_interaction(["aspirin", "ibuprofen"], user_confirmed_pairs=True)
    assert result.status == "found"
    assert len(result.claims) > 0
    claim = result.claims[0]
    assert "gastrointestinal" in claim.text.lower()
    assert "openfda:label:" in claim.source_id

    # Test formatted safe reply contains pharmacist pointer
    safe_reply = result.get_safe_response()
    assert "openfda:label:" in safe_reply
    assert "doctor or pharmacist" in safe_reply

def test_med_check_single_drug_fails_gracefully():
    result = check_medication_interaction(["paracetamol"])
    assert result.status == "ambiguous"
    assert "at least two medications" in result.notes

# ============================================================================
# 3. F3 SYMPTOM & HABIT JOURNAL ACCEPTANCE TESTS
# ============================================================================

def test_journal_shorthand_parsing():
    raw_text = "Severe headache 7/10, slept 4.5h, screen 9h"
    entries = parse_quick_journal_text(raw_text)
    kinds = [e.kind for e in entries]
    assert "symptom" in kinds
    assert "sleep" in kinds
    assert "screen" in kinds

    symptom_entry = next(e for e in entries if e.kind == "symptom")
    assert symptom_entry.value == 7.0
    assert symptom_entry.unit == "/10"

    sleep_entry = next(e for e in entries if e.kind == "sleep")
    assert sleep_entry.value == 4.5

def test_journal_stats_enforces_minimum_n10():
    small_dataset = [
        {"kind": "symptom", "value": 6.0, "occurred_at": "2026-11-20T10:00:00"},
        {"kind": "sleep", "value": 4.0, "occurred_at": "2026-11-20T10:00:00"}
    ]
    stats = compute_honest_journal_statistics(small_dataset)
    assert stats["sample_size"] == 2
    assert stats["has_pattern_insight"] is False
    assert "minimum of 10 confirmed entries is required" in stats["message"]

def test_journal_stats_with_sufficient_data_honest_wording():
    # Construct 12 entries
    dataset = []
    for day in range(1, 13):
        dt_str = f"2026-11-{day:02d}T09:00:00"
        dataset.append({"kind": "sleep", "value": 4.0 if day <= 4 else 7.5, "occurred_at": dt_str})
        dataset.append({"kind": "symptom", "value": 6.0 if day <= 4 else 1.0, "occurred_at": dt_str})

    stats = compute_honest_journal_statistics(dataset)
    assert stats["sample_size"] == 24
    assert stats["has_pattern_insight"] is True
    # Wording check: Spec v2 mandates "In your logs, X happened on Y of Z days", never "causes"
    pattern = stats["honest_pattern_observation"]
    assert "In your logs" in pattern
    assert "causes" not in pattern.lower()

# ============================================================================
# 4. F5 MORNING DIGEST ACCEPTANCE TESTS
# ============================================================================

def test_morning_digest_generation_and_idempotency_key():
    user_id = "user-1234"
    reminders = [{"title": "Thyroid tablet", "time_str": "8:00 AM"}]
    followups = [{"note": "Check in on fever"}]
    
    digest = build_morning_digest(user_id, "Asia/Kolkata", reminders, followups, aqi_summary="AQI 180 (Moderate)")
    assert digest["idempotency_key"].startswith("digest:user-1234:")
    assert "Thyroid tablet" in digest["message"]
    assert "AQI 180" in digest["message"]
    assert digest["total_items"] == 2

# ============================================================================
# 5. F7 COMMANDS & DATA CONTROL TESTS
# ============================================================================

def test_timezone_command_valid():
    res = handle_timezone_command("/timezone Europe/London")
    assert res["success"] is True
    assert res["timezone"] == "Europe/London"

def test_timezone_command_invalid():
    res = handle_timezone_command("/timezone Mars/City")
    assert res["success"] is False
    assert "not recognized" in res["message"]

def test_export_data_formatting():
    export_json = format_export_data(
        user_id="user-xyz",
        user_record={"timezone": "Asia/Kolkata"},
        reminders=[{"id": "r1", "title": "Med"}],
        journal_entries=[{"id": "j1", "kind": "sleep"}]
    )
    parsed = json.loads(export_json)
    assert parsed["export_metadata"]["user_id"] == "user-xyz"
    assert len(parsed["reminders"]) == 1
    assert len(parsed["journal_entries"]) == 1

# ============================================================================
# 6. SCHEDULER & HMAC CALLBACK ACCEPTANCE TESTS
# ============================================================================

def test_signed_callback_token_valid():
    reminder_id = "rem-555"
    token = sign_callback_payload(reminder_id, "snooze_15m")
    
    is_valid, extracted_id, action = verify_callback_payload(token)
    assert is_valid is True
    assert extracted_id == reminder_id
    assert action == "snooze_15m"

def test_signed_callback_token_tampered():
    token = sign_callback_payload("rem-555", "done")
    tampered = token[:-4] + "ffff" # Tamper HMAC
    is_valid, _, _ = verify_callback_payload(tampered)
    assert is_valid is False

def test_evaluate_due_reminder_on_time():
    now_utc = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    reminder = {
        "id": "rem-101",
        "title": "Eye drops",
        "next_fire_at": "2026-11-27T10:00:00+00:00",
        "snoozed_until": None,
        "rrule": None
    }
    res = evaluate_due_reminder(reminder, now_utc=now_utc)
    assert res["is_late"] is False
    assert res["fire_key"] == "rem-101:2026-11-27T10:00:00+00:00"
    assert "Eye drops" in res["message_text"]
    assert "(late)" not in res["message_text"]
    assert len(res["inline_buttons"]) == 4

def test_evaluate_due_reminder_misfire_late():
    now_utc = datetime(2026, 11, 27, 12, 0, 0, tzinfo=timezone.utc) # 2 hours late
    reminder = {
        "id": "rem-102",
        "title": "Blood pressure check",
        "next_fire_at": "2026-11-27T10:00:00+00:00",
        "snoozed_until": None,
        "rrule": None
    }
    res = evaluate_due_reminder(reminder, now_utc=now_utc)
    assert res["is_late"] is True
    assert "(late)" in res["message_text"]

def test_apply_snooze():
    now = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    snooze_15 = apply_snooze_action(now, "snooze_15m")
    assert snooze_15 == now + timedelta(minutes=15)

    snooze_1h = apply_snooze_action(now, "snooze_1h")
    assert snooze_1h == now + timedelta(hours=1)

def test_sanitize_reminder_title():
    from llm.telegram_agent import sanitize_reminder_title
    assert sanitize_reminder_title("drink water in 1 minute") == "Drink water"
    assert sanitize_reminder_title("take metformin in 30 mins") == "Take metformin"
    assert sanitize_reminder_title("walk for 10 minutes at 6:00 pm") == "Walk for 10 minutes"
    assert sanitize_reminder_title("Take Vitamin D") == "Take Vitamin D"
    assert sanitize_reminder_title("stretch shoulders daily") == "Stretch shoulders"
    assert sanitize_reminder_title("") == "Health Routine"

def test_webhook_secret_verification():
    from fastapi.testclient import TestClient
    from unittest.mock import patch
    from main import app

    client = TestClient(app)
    # Without secret set in environment, accepts update
    with patch("main.TELEGRAM_WEBHOOK_SECRET", None):
        res = client.post("/telegram/webhook", json={"update_id": 100})
        assert res.status_code == 200

    # With secret set in environment, enforces token
    with patch("main.TELEGRAM_WEBHOOK_SECRET", "secret_token_abc"):
        res_bad = client.post("/telegram/webhook", json={"update_id": 100}, headers={"X-Telegram-Bot-Api-Secret-Token": "bad"})
        assert res_bad.status_code == 403

        res_ok = client.post("/telegram/webhook", json={"update_id": 100}, headers={"X-Telegram-Bot-Api-Secret-Token": "secret_token_abc"})
        assert res_ok.status_code == 200

