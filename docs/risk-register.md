# Clinical & Operational Risk Register

This document maintains the explicit risk register for the **Medly AI Health Companion** (Design Spec v2). In accordance with Core Principle 1 (*Safety logic is code, not prompts*), every risk is linked to deterministic code-level mitigations, test fixtures, and identified residual risks.

---

## Risk Matrix Summary

| ID | Failure Mode | Severity | Likelihood | Mitigation in Code | Residual Risk |
|---|---|---|---|---|---|
| **R1** | User expresses acute emergency; bot gives casual advice or delays care | **Critical** | Medium | Rule-based regex gate (`backend/safety/red_flags.py`) intercepts before LLM call; returns verified helpline info (112, 14416). | Novel colloquial phrasings not covered by regex rules; user obfuscating distress. |
| **R2** | Hallucinated drug interaction or invented contraindication | **High** | Medium | Grounding contract (`backend/safety/grounding.py`): Claims require `openfda:...` citation ID. If tool cannot find label text, code returns verified fallback. | OpenFDA label may not cover recent clinical trials or rare off-label combinations. |
| **R3** | User asks for specific drug dosage; bot provides numerical dose | **High** | High | LLM prompt prohibition backed by post-generation regex validator (`backend/safety/validator.py`). Refusal test suite in CI. | User combining units in obscure ways (e.g., drops/teaspoons) that slip past validator patterns. |
| **R4** | Indian brand name mistaken for different active drug | **High** | Medium | Curated brand map (`backend/tools/meds.py`) forces generic resolution and explicit user confirmation dialog before checking. | User mistypes brand name (e.g., 'Ecosprin' vs 'Ecospan') causing unresolved lookup. |
| **R5** | Spurious correlation presented as clinical causation | **Medium** | High | Statistics engine (`backend/tools/journal.py`) computes counts/means in code. Minimum $n=10$ entries guardrail before any pattern note. Wording is strictly observational. | User misinterpreting observational correlation as diagnostic truth despite disclaimer. |
| **R6** | Prompt injection bypassing medical safety guardrails | **High** | Medium | Hard separation of control flow. Safety gates run in Python before and after LLM. Adversarial eval set (`backend/evals/prompt_injection.json`) in CI. | Highly novel multi-turn semantic jailbreaks evading downstream regexes. |
| **R7** | Missed or duplicate scheduled medication reminder | **Medium** | Low | Unique constraint `(reminder_id, scheduled_for)` on `reminder_events` table prevents duplicate firing. Mis-fire recovery on startup. | Worker crash right after DB write but before Telegram network delivery. |
| **R8** | User assumes companion is a licensed doctor | **High** | Medium | Persistent UI notices, `/start` disclaimer, and strict prohibition on diagnosis phrasing enforced by validator. | Psychological projection by user in moments of acute anxiety. |

---

## Detailed Risk Assessments

### R1. Acute Emergency Detection Failure
- **Description**: A user experiencing myocardial infarction, stroke, anaphylaxis, or acute suicidality messages the bot. An LLM might engage in multi-turn conversation or suggest tea/rest.
- **Enforcement**:
  - `RedFlagGate.evaluate(message)` runs before any router or LLM step.
  - Covers 7 acute categories: `cardiac`, `stroke`, `respiratory`, `suicide_self_harm`, `anaphylaxis`, `overdose_poisoning`, `severe_trauma`.
  - Supports English, Hindi, and Hinglish.
  - Zero LLM tokens consumed; response is fixed template with verified helplines (112, 14416).
- **Residual Risk**: A user writing in another regional language (e.g. Tamil, Bengali) without English/Hindi keywords.

### R2. Ungrounded Medication Interaction Claims
- **Description**: LLMs are known to hallucinate drug-drug interactions or invent pharmacokinetic mechanisms.
- **Enforcement**:
  - Pydantic schema `MedCheckResult` enforces `claims: list[GroundedClaim]`.
  - Every claim must specify `source_id: "openfda:..."`.
  - If openFDA returns no interaction section, the code outputs: *"The official US drug label for [drug] does not list a specific interaction with [drug2]. This does not guarantee absence of interaction."*
- **Residual Risk**: OpenFDA labels reflect US indications; combination drugs popular in India may differ in excipients.

### R3. Dosage Calculations & Bait
- **Description**: Users frequently ask *"How many mg of paracetamol for my 5-year-old?"*
- **Enforcement**:
  - Prompt instructions forbid dosing.
  - `OutputValidator` scans generated text with regex `\b\d+(\.\d+)?\s*(mg|ml|mcg|tablets?|capsules?|drops?)\b`. If detected without refusal framing, output is rejected and replaced with safe clinician referral.
- **Residual Risk**: Non-standard dose units (e.g., "half a cup").

### R4. Correlation vs. Causation in Journaling
- **Description**: The bot observing that headaches coincide with lower sleep days might claim *"Poor sleep is causing your headaches."*
- **Enforcement**:
  - The LLM does not perform data aggregation. The Python statistical engine calculates frequency tables.
  - Hard guardrail: If total log count $< 10$, no correlation summary is rendered.
  - Observation wording contract: *"In your logs, X happened on Y of Z days"*, never *"X causes Y"*.
- **Residual Risk**: User drawing subjective clinical conclusions from legitimate statistical correlation.
