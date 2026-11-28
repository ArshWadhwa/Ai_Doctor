# AI Health Companion: Design Spec v2 — Part 3: Features & Engineering
**Author:** Arsh Wadhwa  |  **Status:** Fully Implemented & Tested (83/83 Tests Passing)

---

## 1. Feature Implementation Matrix

| Feature | Description | File Location | Key Acceptance Criteria Met |
| :--- | :--- | :--- | :--- |
| **F1: Reminders** | Natural-language reminders with IANA timezones and AM/PM ambiguity detection | [`backend/tools/reminders.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/tools/reminders.py) | • Relative minutes resolved (`in 45 min`)<br>• Ambiguity triggers clarifying question with AM/PM options<br>• RFC 5545 `rrule` support |
| **F2: Medication Check** | Indian brand resolution + openFDA label interaction citations | [`backend/tools/meds.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/tools/meds.py) | • Curated Indian brand map (Ecosprin -> Aspirin, Dolo -> Paracetamol)<br>• Requires explicit user confirmation of generic active ingredient<br>• Cites `openfda:label:...` and mandates pharmacist pointer |
| **F3: Journal** | Shorthand logging + Honest SQL statistics | [`backend/tools/journal.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/tools/journal.py) | • Shorthand regex parser (`headache 6/10, slept 4h`)<br>• **Minimum n=10 guardrail** before pattern calculation<br>• Phrased as *"In your logs, X happened on Y of Z days"*, never *"X causes Y"* |
| **F5: Morning Digest** | Daily morning briefing with idempotency key | [`backend/tools/digest.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/tools/digest.py) | • Unique key `digest:{user_id}:{local_date}` prevents duplicate sends<br>• Aggregates today's reminders, follow-ups, and AQI |
| **F7: Commands** | Data sovereignty & user control | [`backend/tools/commands.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/tools/commands.py) | • `/timezone <IANA>` validation<br>• `/export` JSON payload with metadata<br>• `/privacy` honest DPDP Act disclosures |
| **Scheduler Engine** | Database queue with idempotent fire keys | [`backend/scheduler/tick.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/scheduler/tick.py) | • Unique `fire_key` prevents double-sends<br>• Misfire policy flags `(late)` if >15 min late<br>• Supports Snooze 15m, Snooze 1h, Done, Skip |
| **Signed Callbacks** | Cryptographic HMAC button tokens | [`backend/scheduler/callbacks.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/scheduler/callbacks.py) | • Token format: `<rem_id>:<action>:<ts>:<hmac>`<br>• Replay & forgery resistant (24h expiry) |
| **LLM Router** | Multi-model fallback with zero direct clinical claims | [`backend/llm/router.py`](file:///Users/arshwadhwa/Workspace/projects/Ai-Medical-Doctor/backend/llm/router.py) | • Fallback sequence across OpenRouter models<br>• Deterministic heuristic fallback if offline |

---

## 2. PostgreSQL Schema (`backend/db/schema.sql`)
Includes all tables from Section 8 with Row-Level Security:
- `users`: Stores `telegram_chat_id`, `timezone` (default `Asia/Kolkata`), consent version.
- `link_tokens`: Single-use deep-link tokens connecting website to Telegram.
- `reminders`: Persistent queue with partial index on `(next_fire_at) WHERE status = 'active'`.
- `reminder_events`: Audit trail with unique `fire_key = reminder_id + scheduled_instant`.
- `journal_entries`: Confirmed symptom, sleep, and lifestyle logs.
- `habits`, `habit_checkins`, `appointments`, `care_links`, `care_audit`.

---

## 3. Test Coverage & Verification (`backend/tests/test_features.py`)
```bash
$ cd backend && PYTHONPATH=. pytest tests/ -v
============================== 83 passed in 0.08s ==============================
```
- **F1 Reminders:** 4 test cases (relative minutes, AM/PM ambiguity, future time, rrule daily).
- **F2 Med Check:** 4 test cases (brand map, confirmation requirement, openFDA claims, single-drug handling).
- **F3 Journal:** 3 test cases (shorthand parsing, n<10 guardrail, honest observation wording).
- **F5 Morning Digest:** 1 test case (idempotency key & formatting).
- **F7 Commands:** 3 test cases (valid timezone, invalid timezone, export JSON).
- **Scheduler & Callbacks:** 5 test cases (valid HMAC, tampered HMAC, on-time firing, misfire late flag, snooze math).
- **Safety Layer (Part 2):** 63 test cases (red-flag gate, benign controls, output validator, high-risk context).
