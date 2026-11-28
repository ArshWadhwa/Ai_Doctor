# Data Sources and Attribution

This document describes all external data sources, APIs, and datasets used in the **Medly AI Health Companion** (Design Spec v2), along with their licensing, retrieval dates, caching strategies, and limitations.

---

## 1. openFDA Drug Label API

- **Provider**: U.S. Food and Drug Administration (FDA)
- **Endpoint**: `https://api.fda.gov/drug/label.json`
- **Fields Queried**: `drug_interactions`, `warnings`, `contraindications`, `boxed_warning`
- **Terms / License**: Public domain / US Government Work (Creative Commons Zero / CC0). Requires clear attribution: *"Source: openFDA drug label"*.
- **Use in System**:
  - Grounding medication interaction checks (Feature F2).
  - The model or tool is forbidden from asserting interaction claims without an active quote from the drug label payload.
  - Claims format: `openfda:<application_number_or_ndc>#<section>`.
- **Key Limitations**:
  - US-centric: Reflects FDA-approved labeling. Many drugs marketed in India have different brand names, formulations, or combination regimens.
  - System mitigation: User is explicitly warned that information is based on US FDA labeling, and Indian brand names are resolved to generic active ingredients before query.

---

## 2. NLM RxNorm & RxNav

- **Provider**: National Library of Medicine (NLM), National Institutes of Health (NIH)
- **Endpoint**: `https://rxnav.nlm.nih.gov/REST/rxcui.json`
- **Terms / License**: Free for research and clinical health applications. UMLS license agreement applies to proprietary vocabulary subsets; RxNorm base concepts are free to use.
- **Use in System**:
  - Drug name normalization to RxCUI (RxNorm Concept Unique Identifier).
- **Important Technical Note**:
  - The legacy NLM RxNav Drug-Drug Interaction API was officially retired in 2024. Therefore, Medly uses RxNorm **only** for name normalization and relies on openFDA label text and structured interaction datasets for interactions.

---

## 3. Curated Indian Brand-to-Generic Map

- **Provider**: Internal curated dictionary (`backend/tools/meds.py`)
- **Key Mappings**:
  - `Ecosprin` $\to$ `Aspirin`
  - `Dolo` / `Calpol` $\to$ `Paracetamol`
  - `Augmentin` $\to$ `Amoxicillin and Clavulanate`
  - `Glycomet` $\to$ `Metformin`
  - `Pantocid` / `Pan-D` $\to$ `Pantoprazole`
  - `Telma` $\to$ `Telmisartan`
  - `Cifran` $\to$ `Ciprofloxacin`
  - `Azithral` $\to$ `Azithromycin`
- **Design Rule**:
  - The system **never silently guesses**.
  - When an Indian brand name is encountered, the bot generates a user confirmation prompt: *"Ecosprin contains Aspirin. Is that correct?"* before performing interaction checks.

---

## 4. Open-Meteo Air Quality & Weather API

- **Provider**: Open-Meteo GmbH
- **Endpoint**: `https://air-quality-api.open-meteo.com/v1/air-quality`
- **Terms / License**: Non-commercial / Attribution required (CC BY 4.0). Free tier requires no API key.
- **Fields Used**: `pm2_5`, `pm10`, `european_aqi`, `us_aqi`
- **Use in System**:
  - Optional morning digest (Feature F5) and environmental alerts (Feature F6).
  - Wording is strictly generic (e.g. *"Air quality is poor today (AQI 185). Consider limiting intense outdoor exertion"*). Never infers or asserts clinical causality (e.g. *"Because of your asthma"*).

---

## 5. Emergency Helplines & Verified Contacts

- **112**: All-in-one National Emergency Helpline (Police, Fire, Ambulance in India and European Union).
- **14416**: Tele-MANAS (Tele Mental Health Assistance and Networking Across States) — Government of India national 24/7 toll-free mental health support.
- **911**: Standard United States / North America Emergency Services.
- **988**: Suicide & Crisis Lifeline (US & Canada).
- **Safety Directive**:
  - Emergency numbers are presented as **clear, static informational labels**.
  - Direct one-click auto-calling links (`tel:`) are intentionally omitted to prevent accidental pocket-dialing or browser triggering without deliberate user confirmation.
