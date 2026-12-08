from unittest.mock import MagicMock, patch

from tools.pharmacy import (
    delete_all_user_data,
    format_record_summary,
    parse_ocr_json,
    semantic_search_records,
)


def test_parse_ocr_json_handles_fences_and_normalizes():
    raw = """```json
    {
      "pharmacy_name": "Apollo Pharmacy",
      "bill_date": "2026-10-12",
      "medicines": [
        {"name": "Azithromycin", "strength": "500mg", "quantity": "3 tabs"},
        {"name": "", "strength": "10mg", "quantity": "1"}
      ],
      "raw_ocr_text": "APOLLO PHARMACY\\nAZITHROMYCIN 500MG"
    }
    ```"""
    parsed = parse_ocr_json(raw)
    assert parsed["pharmacy_name"] == "Apollo Pharmacy"
    assert parsed["bill_date"] == "2026-10-12"
    assert len(parsed["medicines"]) == 1
    assert parsed["medicines"][0]["name"] == "Azithromycin"
    assert parsed["medicines"][0]["strength"] == "500mg"


def test_parse_ocr_json_handles_malformed_text():
    parsed = parse_ocr_json("not valid json at all")
    assert parsed["medicines"] == []
    assert parsed["bill_date"] is None


def test_format_record_summary_retrieval_only():
    summary = format_record_summary(
        {
            "bill_date": "2026-10-12",
            "doctor_name": "Dr. Sharma",
            "symptom_or_diagnosis": "sore throat",
            "medicines": [
                {"name": "Azithromycin", "strength": "500mg", "quantity": "3 tabs"},
                {"name": "Dolo", "strength": "650mg", "quantity": "10 tabs"},
            ],
            "notes": "1 tab after dinner for 3 days",
        }
    )
    assert "Last time (2026-10-12), Dr. Sharma prescribed" in summary
    assert "Azithromycin 500mg (3 tabs)" in summary
    assert "you should take" not in summary.lower()


def test_semantic_search_records_matches_synonym_and_never_guesses():
    records = [
        {
            "id": "rec-1",
            "bill_date": "2026-10-12",
            "doctor_name": "Dr. Verma",
            "symptom_or_diagnosis": "Acute pharyngitis",
            "medicines": [{"name": "Strepsils", "strength": "", "quantity": "1 strip"}],
            "notes": "Warm salt gargle",
            "pharmacy_name": "MedPlus",
        }
    ]
    with patch("tools.pharmacy.analyze_text_only", return_value='{"matched_ids": ["rec-1"]}'):
        res = semantic_search_records(records, "last time I had throat pain, what did I take?")
        assert res["matched"] is True
        assert "Dr. Verma" in res["answer"]
        assert "If it's different or worse, see a doctor." in res["answer"]
        assert "you should take" not in res["answer"].lower()

    with patch("tools.pharmacy.analyze_text_only", return_value='{"matched_ids": []}'):
        empty_res = semantic_search_records(records, "ankle sprain")
        assert empty_res["matched"] is False
        assert "couldn't find" in empty_res["answer"].lower()


def test_semantic_search_includes_web_consultations():
    consultations = [
        {
            "id": "con-1",
            "created_at": "2025-09-27T14:40:25+00:00",
            "transcription": "I am seeing some hair loss.",
            "analysis": "Discuss scalp health and iron/vitamin levels with a dermatologist.",
        }
    ]
    with patch("tools.pharmacy.analyze_text_only", return_value='{"matched_ids": ["con-1"]}'):
        res = semantic_search_records([], "last time I asked about hair fall", consultations=consultations)
        assert res["matched"] is True
        assert "2025-09-27" in res["answer"]
        assert "hair loss" in res["answer"]
        assert "If it's different or worse, see a doctor." in res["answer"]


def test_delete_all_user_data_removes_storage_and_tables():
    mock_sb = MagicMock()
    mock_sb.storage.from_.return_value.list.return_value = [{"name": "bill1.jpg"}]
    res = delete_all_user_data(mock_sb, "user-123")
    assert res["deleted"] is True
    mock_sb.storage.from_.return_value.remove.assert_called_once_with(["user-123/bill1.jpg"])
    assert "pharmacy_records" in res["tables"]
    assert "users" in res["tables"]
