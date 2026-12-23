"""
Pharmacy bill OCR extraction, semantic history search, and user data erasure.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

from brain_of_doc import analyze_image_with_query, analyze_text_only

logger = logging.getLogger(__name__)

OCR_EXTRACTION_PROMPT = """You are reading a printed pharmacy bill, receipt, or prescription photo.
Extract ALL visible details into strict JSON with NO extra text or markdown fences.

Return exactly this JSON shape:
{
  "pharmacy_name": "string or null",
  "bill_date": "YYYY-MM-DD or null",
  "doctor_name": "prescribing doctor name if printed (e.g. Dr. Sharma), else null",
  "symptom_or_diagnosis": "diagnosis or symptom if printed, else null",
  "notes": "any dosage/how-to-take instructions printed (e.g. 1 tab after dinner x 5 days), else null",
  "medicines": [
    {
      "name": "medicine name",
      "strength": "e.g. 500mg, 650mg, 100ml or empty string",
      "quantity": "e.g. 10 tabs, 1 strip, 1 bottle or empty string"
    }
  ],
  "raw_ocr_text": "brief transcription of key printed lines"
}

Rules:
- Extract every field that is actually printed or written on the image.
- Normalize dates (like 12/10/2026 or 12-10-26) into YYYY-MM-DD.
- Only list medicines actually present on the image.
- If a field is not present or unclear, use null or "".
- Return valid JSON only."""


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _normalize_date(raw_date: Any) -> Optional[str]:
    if not raw_date:
        return None
    val = str(raw_date).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", val):
        return val
    from datetime import datetime
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(val, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def parse_ocr_json(raw_response: str) -> Dict[str, Any]:
    """Parse and normalize structured JSON returned by vision OCR."""
    fallback = {
        "pharmacy_name": None,
        "bill_date": None,
        "doctor_name": None,
        "symptom_or_diagnosis": None,
        "notes": None,
        "medicines": [],
        "raw_ocr_text": (raw_response or "").strip()[:1000],
    }
    try:
        parsed = json.loads(_strip_json_fences(raw_response))
    except Exception:
        return fallback

    if not isinstance(parsed, dict):
        return fallback

    meds = []
    for item in parsed.get("medicines") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        meds.append(
            {
                "name": name,
                "strength": str(item.get("strength") or "").strip(),
                "quantity": str(item.get("quantity") or "").strip(),
            }
        )

    def _clean_opt(key: str) -> Optional[str]:
        val = parsed.get(key)
        if val is None:
            return None
        s = str(val).strip()
        return s if s and s.lower() != "null" else None

    return {
        "pharmacy_name": _clean_opt("pharmacy_name"),
        "bill_date": _normalize_date(parsed.get("bill_date")),
        "doctor_name": _clean_opt("doctor_name"),
        "symptom_or_diagnosis": _clean_opt("symptom_or_diagnosis"),
        "notes": _clean_opt("notes"),
        "medicines": meds,
        "raw_ocr_text": str(parsed.get("raw_ocr_text") or "").strip()[:1000],
    }


def extract_bill_data(encoded_image: str) -> Dict[str, Any]:
    """Run vision OCR + structured JSON extraction on a base64 pharmacy bill image."""
    raw = analyze_image_with_query(OCR_EXTRACTION_PROMPT, encoded_image=encoded_image)
    return parse_ocr_json(raw)


def format_record_summary(record: Dict[str, Any]) -> str:
    """Format a single confirmed record (pharmacy bill or web consultation) into a strict retrieval-only response."""
    if record.get("_source") == "consultation":
        date_label = str(record.get("created_at") or "")[:10] or "an earlier session"
        complaint = (record.get("transcription") or "your symptoms").strip()
        analysis = (record.get("analysis") or "").strip()
        snippet = analysis[:280].rstrip() + ("..." if len(analysis) > 280 else "")
        line = f"On {date_label} (Medly web consultation), you consulted about: \"{complaint}\"."
        if snippet:
            line += f"\nSummary from that session: {snippet}"
        return line

    date_label = record.get("bill_date") or (str(record.get("created_at") or "")[:10]) or "an earlier visit"
    doctor = (record.get("doctor_name") or "").strip()
    symptom = (record.get("symptom_or_diagnosis") or "this").strip()
    notes = (record.get("notes") or "").strip()

    med_parts = []
    for m in record.get("medicines") or []:
        if isinstance(m, dict):
            name = (m.get("name") or "").strip()
            strength = (m.get("strength") or "").strip()
            qty = (m.get("quantity") or "").strip()
            label = " ".join(part for part in [name, strength] if part)
            if qty:
                label = f"{label} ({qty})"
            if label:
                med_parts.append(label)

    meds_text = ", ".join(med_parts) if med_parts else "no medicines recorded"
    clean_doc = re.sub(r"^dr\.?\s*", "", doctor, flags=re.IGNORECASE).strip()
    who = f"Dr. {clean_doc}" if clean_doc else "your doctor"

    line = f"Last time ({date_label}), {who} prescribed {meds_text} for {symptom}."
    if notes:
        line += f"\nNote you saved: {notes}"
    return line


def _keyword_fallback_match(records: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 2]
    if not tokens:
        return []
    scored = []
    for rec in records:
        haystack = " ".join(
            [
                str(rec.get("symptom_or_diagnosis") or ""),
                str(rec.get("doctor_name") or ""),
                str(rec.get("notes") or ""),
                str(rec.get("pharmacy_name") or ""),
                str(rec.get("transcription") or ""),
                str(rec.get("analysis") or ""),
                " ".join(str(m.get("name") or "") for m in (rec.get("medicines") or []) if isinstance(m, dict)),
            ]
        ).lower()
        score = sum(1 for t in tokens if t in haystack)
        if score > 0:
            scored.append((score, rec))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [pair[1] for pair in scored[:3]]


def semantic_search_records(
    records: List[Dict[str, Any]],
    query: str,
    consultations: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Search a user's own pharmacy bills and platform consultations semantically.
    Retrieves matching records only; never recommends or guesses.
    """
    clean_query = (query or "").strip()
    combined: List[Dict[str, Any]] = []
    for rec in records or []:
        combined.append({**rec, "_source": "pharmacy"})
    for con in consultations or []:
        combined.append({**con, "_source": "consultation"})

    if not combined:
        return {
            "matched": False,
            "matches": [],
            "answer": "You don't have any saved consultations or pharmacy bills in your history yet.",
        }
    if not clean_query:
        return {
            "matched": False,
            "matches": [],
            "answer": "Please tell me what symptom, medicine, or doctor you want to look up.",
        }

    # Broad medication/history lookup (e.g. "what are my current meds?", "latest bill")
    broad_queries = {"meds", "medications", "medicines", "my meds", "my medications", "my medicines", "latest", "all", "history"}
    if clean_query.lower() in broad_queries and records:
        latest = [{**rec, "_source": "pharmacy"} for rec in records[:3]]
        summaries = []
        for idx, rec in enumerate(latest):
            prefix = "[MOST RECENT PRESCRIPTION] " if idx == 0 else f"[OLDER RECORD #{idx + 1}] "
            summaries.append(prefix + format_record_summary(rec))
        return {
            "matched": True,
            "matches": latest,
            "answer": "\n\n".join(summaries) + "\n\nIf it's different or worse, see a doctor.",
        }

    compact_records = []
    by_id: Dict[str, Dict[str, Any]] = {}
    for idx, rec in enumerate(combined[:60]):
        rid = str(rec.get("id") or idx)
        by_id[rid] = rec
        if rec.get("_source") == "consultation":
            compact_records.append(
                {
                    "id": rid,
                    "type": "web_consultation",
                    "date": str(rec.get("created_at") or "")[:10],
                    "symptom_or_query": rec.get("transcription"),
                    "summary": str(rec.get("analysis") or "")[:300],
                }
            )
        else:
            compact_records.append(
                {
                    "id": rid,
                    "type": "pharmacy_bill",
                    "date": rec.get("bill_date") or str(rec.get("created_at") or "")[:10],
                    "doctor": rec.get("doctor_name"),
                    "symptom": rec.get("symptom_or_diagnosis"),
                    "medicines": [
                        f"{m.get('name', '')} {m.get('strength', '')}".strip()
                        for m in (rec.get("medicines") or [])
                        if isinstance(m, dict)
                    ],
                    "notes": rec.get("notes"),
                    "pharmacy": rec.get("pharmacy_name"),
                }
            )

    prompt = (
        "You are matching a user's question against ONLY their own saved medical history (pharmacy bills and web consultations).\n"
        "Understand medical synonyms (e.g. 'throat pain' matches 'sore throat' or 'pharyngitis'; "
        "'high temp' matches 'viral fever'; 'runny nose' matches 'cold' or 'rhinitis').\n"
        "Return strict JSON only: {\"matched_ids\": [\"id1\", ...]}\n"
        "If nothing in the records is genuinely relevant, return {\"matched_ids\": []}. Never guess.\n\n"
        f"User question: {clean_query}\n"
        f"Records: {json.dumps(compact_records, default=str)}"
    )

    matched_records: List[Dict[str, Any]] = []
    try:
        raw = analyze_text_only(prompt)
        parsed = json.loads(_strip_json_fences(raw))
        ids = parsed.get("matched_ids") or []
        for mid in ids:
            key = str(mid)
            if key in by_id and by_id[key] not in matched_records:
                matched_records.append(by_id[key])
    except Exception as err:
        logger.warning(f"LLM semantic search fallback triggered: {err}")
        matched_records = _keyword_fallback_match(combined, clean_query)

    if not matched_records:
        return {
            "matched": False,
            "matches": [],
            "answer": "I couldn't find anything similar in your saved history.",
        }

    summaries = [format_record_summary(rec) for rec in matched_records[:3]]
    answer = "\n\n".join(summaries) + "\n\nIf it's different or worse, see a doctor."
    return {
        "matched": True,
        "matches": matched_records[:3],
        "answer": answer,
    }


def delete_all_user_data(supabase_client: Any, user_id: str) -> Dict[str, Any]:
    """Permanently purge all database rows and uploaded bill images for a single user."""
    if not supabase_client or not user_id:
        return {"deleted": False, "error": "Database not configured"}

    deleted_tables: List[str] = []

    # Delete each page before listing again. Never lose the account link on partial failure.
    try:
        bucket = supabase_client.storage.from_("pharmacy-bills")
        previous = None
        while True:
            files = bucket.list(user_id)
            paths = [f"{user_id}/{item['name']}" for item in (files or []) if isinstance(item, dict) and item.get("name")]
            if not paths or paths == previous:
                if paths:
                    raise RuntimeError("Storage deletion did not advance")
                break
            bucket.remove(paths)
            if len(files) < 100:
                break
            previous = paths
    except Exception:
        logger.warning("Bill storage cleanup failed")
        return {"deleted": False, "error": "Bill cleanup incomplete. Please retry."}

    # 2. Delete user-scoped rows from all application tables
    user_tables = [
        "pharmacy_records",
        "health_metrics",
        "health_insights",
        "consultations",
        "journal_entries",
        "lab_rows",
        # Both schemas cascade check-ins when their parent habit is deleted.
        "habits",
        "appointments",
        "reminders",
        "link_tokens",
    ]
    for table in user_tables:
        try:
            supabase_client.table(table).delete().eq("user_id", user_id).execute()
            deleted_tables.append(table)
        except Exception as err:
            if getattr(err, "code", None) not in ("42P01", "PGRST205"):
                logger.warning("Record cleanup failed for table %s", table)
                return {"deleted": False, "error": "Record cleanup incomplete. Please retry."}

    try:
        supabase_client.table("users").delete().eq("id", user_id).execute()
        deleted_tables.append("users")
    except Exception as err:
        logger.warning("User row cleanup failed")
        return {"deleted": False, "error": "User cleanup incomplete. Please retry."}

    return {"deleted": True, "tables": deleted_tables}
