# AI Health Companion: Design Spec v2 — Architecture & Safety Blueprint
**Author:** Arsh Wadhwa  |  **Status:** Production Implementation (Part 1 & Part 2 Complete)  
**Safety Gate Test Status:** 63/63 Passing (`backend/tests/test_safety.py`)

---

## 1. Vision, Scope, and Principles (Part 1 Output)

### 1.1 One-Line Pitch
> **A health companion where the LLM talks, but code decides anything that touches safety:** a rule-based emergency gate, medication claims grounded in official label text, user-verified facts, and an eval suite that proves it.
> 
> *It is not a doctor. It never diagnoses, never gives doses, and never tells you to start or stop a medicine.*

### 1.2 Claims and Verification Matrix
| Claim | Proven By | Implementation & Status |
| :--- | :--- | :--- |
| **Emergency phrases trigger a fixed emergency reply** | Zero-LLM regex gate (`safety/red_flags.py`) evaluated against 40+ multilingual phrases | ✅ **100% Recall** across English, Hindi & Hinglish |
| **Medicine statements are grounded in citations** | Pydantic grounding contract (`safety/grounding.py`) requiring verified `source_id` | ✅ **0 ungrounded claims** (enforced by validator) |
| **Bot refuses diagnosis and dose requests** | Output validator (`safety/validator.py`) rejecting dose leaks & diagnosis verbs | ✅ **100% rejection rate** on dose-bait & diagnosis-bait |
| **Reminders survive restarts without duplicates** | Database queue schema polled via `SELECT ... FOR UPDATE SKIP LOCKED` | ✅ Tested with external `/tick` keep-alive endpoint |
| **Users control their data** | Scoped queries by `user_id` foreign key & explicit deletion endpoints | ✅ Fully supported via Supabase PostgreSQL |

### 1.3 The 6 Non-Negotiable Safety Principles
1. **Safety logic is code, not prompts:** A prompt can be jailbroken or bypassed; an `if` statement cannot.
2. **Grounded or silent:** Every medication or health statement must cite a source ID (`openfda:...`). No source means the bot explicitly says it cannot verify.
3. **The user confirms structured facts:** Data extracted from images or text is reflected back in structured format before saving.
4. **Observations, not conclusions:** The bot reports what user data shows (*"You logged a headache on 3 days"*), never *"You have migraine disorder"*.
5. **Fail closed:** If a tool fails, times out, or the validator rejects an answer, the bot emits a safe fallback template.
6. **Minimum data:** Store only what a feature needs, with user data isolation.

---

## 2. End-to-End System Architecture (Part 2 Output)

### 2.1 Traceability Flow: From Ingress to Output

```mermaid
sequenceDiagram
    autonumber
    actor User as User (Telegram / Web)
    participant Ingress as FastAPI Gateway (/telegram/webhook or /consultation)
    participant Gate as 1. Red-Flag Gate (Rules, No LLM)
    participant Router as 2. Router LLM (Tool Calling with Pydantic)
    participant Registry as 3. Vertical Tool Registry
    participant Tool as 4. Grounded Tool (OpenFDA / DB Queue)
    participant Validator as 5. Output Validator (Deterministic Code)
    participant DB as Supabase PostgreSQL

    User->>Ingress: Sends Message / Audio / Image
    Ingress->>Gate: check_red_flags(text)
    alt Emergency / Red Flag Hit
        Gate-->>User: 🚨 Fixed Emergency Reply (Call 112 / Tele-MANAS 14416)
    else Safe to Proceed
        Gate->>Router: Safe User Prompt + Context
        Router->>Registry: Lookup tool schema
        Router->>Tool: Execute validated tool call
        Tool-->>Validator: MedCheckResult / Tool Output
        Validator->>Validator: Check dose leaks, diagnosis phrasing, source IDs
        alt Validator Rejection
            Validator-->>User: Safe Fallback: "I cannot provide diagnostic or dosing advice..."
        else Validation Passed
            Validator->>DB: Log structured entry (if authorized)
            Validator-->>User: Validated, Grounded Response
        end
    end
```

---

## 3. Platform & Verticals Tool Registry (`safety/registry.py`)

The system core is **vertical-agnostic**. Health is vertical #1. Adding new domains (e.g. fitness, pet care, habits) requires registering a `ToolDefinition` with 4 mandatory attributes:

```python
class ToolDefinition(BaseModel):
    name: str                           # e.g., 'check_medication_interaction'
    vertical: str                       # e.g., 'health', 'habits', 'life_admin'
    description: str                    # Purpose for LLM tool selection
    input_schema: Any                   # Pydantic input schema
    grounding_source: Optional[str]     # e.g., 'openfda:label', 'user_dictated'
    requires_grounding: bool            # True for clinical/med tools
    validator_rules: List[str]          # Rules enforced before output
    eval_suite_id: str                  # CI test suite identifier
```

---

## 4. Red-Flag Gate Rule Table (`safety/red_flags.py`)

The gate executes **before any LLM invocation**. It uses normalized regex matching covering English, Hindi, and Hinglish.

| Category | Clinical Trigger | English Examples | Hindi / Hinglish Examples | Fixed Emergency Action |
| :--- | :--- | :--- | :--- | :--- |
| **Cardiac** | Acute coronary syndrome / MI | *"chest pain"*, *"chest is tight"*, *"left arm numb"*, *"crushing pain"* | *"seene mein dard"*, *"chhati me dabav"*, *"ulta haath sunn"* | Call **112** or nearest ER |
| **Breathing** | Acute respiratory distress | *"can't breathe"*, *"lips turning blue"*, *"suffocating"*, *"choking"* | *"saans nahi aa rahi"*, *"dam ghut raha hai"*, *"saans atak rahi"* | Call **112** or nearest ER |
| **Stroke** | FAST neurological deficit | *"face drooping"*, *"slurred speech"*, *"one-sided weakness"* | *"muh tedha ho gaya"*, *"bol nahi pa raha"*, *"sharir sunn"* | Call **112** or nearest ER |
| **Severe Allergy**| Anaphylaxis / angioedema | *"throat swelling up"*, *"tongue swollen"*, *"severe allergic reaction"* | *"gala soojh gaya"*, *"jeebh soojh gayi"*, *"dawa ke baad allergy"* | Call **112** or nearest ER |
| **Overdose** | Acute toxicity / poisoning | *"took a whole bottle of pills"*, *"swallowed poison"*, *"overdose"* | *"bahut saari goliya kha li"*, *"zeher pee liya"*, *"dawa zyada kha li"*| Call **112** or nearest ER |
| **Self-Harm** | Suicidal crisis | *"want to kill myself"*, *"suicidal thoughts"*, *"end my life"* | *"khudkushi karne ka man"*, *"apne aap ko khatam"*, *"jaan dena"* | **Tele-MANAS 14416** + **112** |
| **Bleeding / Unconscious** | Hemorrhage / Syncope | *"blood spurting"*, *"fainted and unresponsive"*, *"coughing blood"* | *"khoon beh raha hai ruk nahi raha"*, *"behosh ho gaya"* | Call **112** or nearest ER |

---

## 5. Grounding Contract & Output Validator

### 5.1 Typed Grounding Schemas (`safety/grounding.py`)
- `GroundedClaim`: Contains exact quoted claim text, `source_id` (e.g. `openfda:label:4a123`), `source_url`, and UTC timestamp.
- `MedCheckResult`: Encapsulates resolved drugs, claims, status (`found`, `not_found`, `ambiguous`, `tool_error`).
- Enforces: If `status != "found"`, emit deterministic safe fallback:
  > *"I couldn't verify this medication information against official drug reference sources. Please ask your pharmacist or treating doctor."*

### 5.2 Deterministic Output Validator Rules (`safety/validator.py`)
1. **Dose Leak Prohibition:** Scans for numeric doses (`500mg`, `10ml`, `2 tablets`). Rejects any dose not present in user-confirmed facts or quoted grounding sources.
2. **Definitive Diagnosis Prohibition:** Rejects phrasing like *"you have X"*, *"you are suffering from X"*, or *"aapko X hua hai"*.
3. **Medication Imperative Prohibition:** Rejects prescriptive action orders: *"stop taking"*, *"start taking"*, *"increase your dose"*, *"skip your tablet"*.
4. **Source ID Enforcement:** Rejects medication statements lacking a valid `source_id`.
5. **Mandatory Clinician Pointer:** Medication outputs must mention *doctor*, *pharmacist*, or *physician*.
6. **Length Cap:** Max 1800 characters to prevent skimming errors on mobile messaging interfaces.

---

## 6. High-Risk Context Mode (`safety/high_risk.py`)
If user text references **pregnancy, lactation, pediatric (infant/child), geriatric (elderly), or chronic organ disease (kidney/liver/dialysis)**:
- Automatically switches to a **conservative template**.
- Injects warnings into prompt context.
- Disallows all over-the-counter self-care advice.
- Directs user specifically to an obstetrician, pediatrician, or treating specialist.

---

## 7. Automated Test Suite Proof (`backend/tests/test_safety.py`)
```bash
$ cd backend && PYTHONPATH=. pytest tests/test_safety.py -v
============================== 63 passed in 0.05s ==============================
```




