"""Offline API integration tests. No network, real credentials or patient data."""
import asyncio
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

import main
from tools.pharmacy import delete_all_user_data

OWNER = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
AUTH = {"Authorization": "Bearer example"}
AUDIO = {"audio": ("note.webm", b"example", "audio/webm")}
URGENT = "severe chest pain and pressure in my chest"


@pytest.fixture
def db(monkeypatch, tmp_path):
    database = MagicMock()
    database.auth.get_user.return_value.user.id = OWNER
    database.auth.get_user.return_value.user.email = "sample@example.org"
    monkeypatch.setattr(main, "supabase", database)
    monkeypatch.setattr(main, "supabase_initialized", True)
    monkeypatch.setattr(main, "AUDIO_DIR", str(tmp_path))
    for name in ("analyze_text_only", "analyze_image_with_query", "text_to_speech_elevenLabs",
                 "transcribe_with_groq", "extract_bill_data"):
        monkeypatch.setattr(main, name, Mock(side_effect=AssertionError(name)))
    return database


@pytest.fixture
def client(db):
    with TestClient(main.app) as api:
        yield api


@pytest.mark.parametrize("method,url,payload", [
    ("GET", f"/medical-consultation?user_id={OTHER}", {}),
    ("POST", "/medical-consultation", {"data": {"text_input": "test", "user_id": OTHER}}),
    ("GET", f"/api/health-insights/{OTHER}", {}),
    ("POST", "/api/health-insights", {"json": {"user_id": OTHER}}),
    ("POST", "/api/health-insights/chat", {"json": {"user_id": OTHER, "message": "test"}}),
    ("DELETE", f"/api/health-insights/example?user_id={OTHER}", {}),
])
def test_history_requires_matching_session(client, db, method, url, payload):
    assert client.request(method, url, **payload).status_code == 401
    assert client.request(method, url, headers=AUTH, **payload).status_code == 403
    db.table.assert_not_called()


def test_empty_history_uses_one_query_and_errors_are_distinct(client, db):
    table = db.table.return_value
    execute = table.select.return_value.eq.return_value.order.return_value.limit.return_value.execute
    execute.return_value.data = []
    response = client.post("/api/health-insights", headers=AUTH, json={"user_id": OWNER})
    assert response.json() == {"insights": [], "source": "empty", "consultation_count": 0}
    execute.assert_called_once()
    table.select.return_value.eq.assert_called_once_with("user_id", OWNER)
    execute.side_effect = RuntimeError("database offline")
    assert client.get(f"/api/health-insights/{OWNER}", headers=AUTH).status_code == 503


def test_combines_voice_and_text_without_speech_generation(client, monkeypatch):
    monkeypatch.setattr(main, "transcribe_with_groq", Mock(return_value="audio note"))
    analyze = Mock(return_value="**Example summary.**")
    monkeypatch.setattr(main, "analyze_text_only", analyze)
    res = client.post("/medical-consultation", files=AUDIO,
                      data={"text_input": "typed note", "include_audio": "false"})
    assert res.status_code == 200
    assert res.json()["transcription"] == "typed note\naudio note"
    assert "typed note\naudio note" in analyze.call_args.args[0]
    assert res.json()["analysis"] == "Example summary."
    assert res.json()["audio_url"] is None
    main.text_to_speech_elevenLabs.assert_not_called()


def test_red_flags_precede_speech_and_chat_history(client, db):
    result = client.post("/medical-consultation", files=AUDIO, data={"text_input": URGENT})
    assert result.json()["is_emergency"]
    chat = client.post("/api/health-insights/chat", headers=AUTH, json={"message": URGENT, "user_id": OWNER})
    assert chat.json()["is_emergency"]
    main.transcribe_with_groq.assert_not_called()
    main.analyze_text_only.assert_not_called()
    db.table.assert_not_called()


def test_voice_also_checked_when_text_supplied(client, monkeypatch):
    monkeypatch.setattr(main, "transcribe_with_groq", Mock(return_value=URGENT))
    res = client.post("/medical-consultation", files=AUDIO, data={"text_input": "another note"})
    assert res.json()["is_emergency"]
    main.analyze_text_only.assert_not_called()


def test_provider_failure_is_not_a_completed_consultation(client):
    assert client.post("/medical-consultation", files=AUDIO).status_code == 502
    assert client.post("/medical-consultation", data={"text_input": "check"}).status_code == 502
    main.text_to_speech_elevenLabs.assert_not_called()


def test_image_route_reads_form_and_applies_output_validator(client, monkeypatch):
    model = Mock(return_value="You definitely have test condition.")
    monkeypatch.setattr(main, "analyze_image_with_query", model)
    res = client.post("/analyze-image", files={"image": ("photo.png", b"test", "image/png")},
                      data={"transcription": "typed note"})
    assert res.status_code == 200
    assert "typed note" in model.call_args.args[0]
    assert model.call_args.kwargs["mime_type"] == "image/png"
    assert res.json()["analysis"] == main.validate_output(model.return_value).sanitized_text


def test_playback_cleans_up_file(client, tmp_path, monkeypatch):
    def generate(input_text, output_filepath):
        with open(output_filepath, "wb") as out:
            out.write(b"simulated audio")
    monkeypatch.setattr(main, "text_to_speech_elevenLabs", generate)
    res = client.post("/text-to-speech", json={"text": "sample"})
    assert res.content == b"simulated audio"
    assert res.headers["cache-control"] == "no-store"
    assert not list(tmp_path.iterdir())


def test_bill_batch_signing_scopes_and_maps_by_path(db):
    paths = [f"{OWNER}/one.jpg", f"{OWNER}/two.webp", f"{OTHER}/three.png"]
    records = [{"image_path": path} for path in paths]
    sign = db.storage.from_.return_value.create_signed_urls
    sign.return_value = [{"path": paths[1], "signedURL": "two"}, {"path": paths[0], "signedUrl": "one"}]
    main._add_bill_previews(OWNER, records)
    sign.assert_called_once_with(paths[:2], 3600)
    assert [record["preview_url"] for record in records] == ["one", "two", None]


def test_rejects_invalid_bill_before_storage_or_ocr(client, db):
    response = client.post("/api/pharmacy/scan", headers=AUTH,
                           files={"image": ("bill.jpg", b"invalid", "image/jpeg")})
    assert response.status_code == 400
    main.extract_bill_data.assert_not_called()
    response = client.post("/api/pharmacy/records", headers=AUTH,
                           json={"image_path": f"{OTHER}/receipt.jpg", "symptom_or_diagnosis": "note"})
    assert response.status_code == 400
    db.storage.from_.assert_not_called()


def test_link_requires_single_use_token(client, db, monkeypatch):
    monkeypatch.setattr(main, "TELEGRAM_BOT_TOKEN", "mock")
    monkeypatch.setattr(main, "TELEGRAM_WEBHOOK_SECRET", "mock")
    assert client.post("/api/telegram/link").status_code == 401
    token = client.post("/api/telegram/link", headers=AUTH).json()["token"]
    assert not main._consume_link("user_" + OWNER, 123)
    table = db.table.return_value
    match = table.delete.return_value.eq.return_value
    match.gt.return_value.execute.side_effect = [Mock(data=[{"user_id": OWNER}]), Mock(data=[])]
    table.update.return_value.eq.return_value.execute.return_value.data = [{"id": OWNER}]
    assert main._consume_link(token, 123)
    assert not main._consume_link(token, 123)
    table.update.assert_called_once_with({"telegram_chat_id": "123"})
    assert match.gt.call_args.args[0] == "expires_at"


def test_webhook_without_secret_cannot_process_messages(client, monkeypatch):
    monkeypatch.setattr(main, "TELEGRAM_WEBHOOK_SECRET", None)
    assert client.post("/telegram/webhook", json={"message": {"text": "/start"}}).status_code == 503


def test_slow_provider_does_not_stall_health_probe(db, monkeypatch):
    import threading
    started, release = threading.Event(), threading.Event()

    def slow_provider(prompt):
        started.set()
        release.wait(timeout=2)
        return "Example summary."

    monkeypatch.setattr(main, "analyze_text_only", slow_provider)

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as api:
            pending = asyncio.create_task(api.post("/medical-consultation",
                data={"text_input": "sample", "include_audio": "false"}))
            try:
                assert await asyncio.to_thread(started.wait, 1)
                assert (await api.get("/health")).status_code == 200
                assert not pending.done()
            finally:
                release.set()
            assert (await pending).status_code == 200

    asyncio.run(check())


@pytest.mark.parametrize("failure", ["storage", "table", "user"])
def test_incomplete_erasure_is_not_success(db, failure):
    db.storage.from_.return_value.list.return_value = []
    if failure == "storage":
        db.storage.from_.return_value.list.side_effect = RuntimeError("offline")
    elif failure == "table":
        db.table.return_value.delete.return_value.eq.return_value.execute.side_effect = RuntimeError("offline")
    else:
        def table(name):
            if name == "users":
                raise RuntimeError("offline")
            return MagicMock()
        db.table.side_effect = table
    assert delete_all_user_data(db, OWNER)["deleted"] is False
    if failure != "user":
        assert all(call.args[0] != "users" for call in db.table.call_args_list)


@pytest.mark.parametrize("legacy", [False, True])
def test_reminders_support_both_repository_schemas(db, legacy):
    from scheduler.tick import save_reminder

    table = db.table.return_value
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [{"id": OWNER}]
    if legacy:
        error = RuntimeError("missing scheduled_for")
        error.code = "42703"
        table.select.return_value.limit.return_value.execute.side_effect = error
    target = main.datetime.now(main.timezone.utc)
    assert save_reminder(db, 123, "Sample", "FREQ=DAILY", target)
    row = table.insert.call_args.args[0]
    if legacy:
        assert row["next_fire_at"] == target.isoformat() and "kind" not in row
    else:
        assert row["scheduled_for"] == target.isoformat() and row["kind"] == "recurring"


@pytest.mark.parametrize("delivered", [False, True])
def test_tick_claims_once_and_retries_when_lease_expires(client, db, monkeypatch, delivered):
    from unittest.mock import AsyncMock
    from scheduler import companion

    send = AsyncMock(side_effect=[delivered, True])
    monkeypatch.setattr(main, "send_telegram_reply", send)
    table = db.table.return_value
    select = table.select.return_value.eq.return_value
    select.limit.return_value.execute.return_value.data = [{"telegram_chat_id": "123"}]
    row = {"id":OTHER, "scheduled_for":"2026-01-01T10:00:00+00:00", "user_id":OWNER}
    select.lte.return_value.lte.return_value.order.return_value.limit.return_value.execute.return_value.data = [row]
    updates = table.update.return_value.eq.return_value.eq.return_value.eq.return_value
    updates.lte.return_value.execute.side_effect = [Mock(data=[row]), Mock(data=[]), Mock(data=[row])]
    table.upsert.return_value.execute.return_value.data = [{"id": OTHER}]
    assert client.post("/tick").json()["dispatched_reminders"] == int(delivered)
    assert client.post("/tick").json()["dispatched_reminders"] == 0
    send.assert_awaited_once()
    if not delivered:
        updates.execute.assert_not_called()
        later = companion.utcnow() + main.timedelta(minutes=3)
        monkeypatch.setattr(companion, "utcnow", lambda: later)
        assert client.post("/tick").json()["dispatched_reminders"] == 1
        assert send.await_args_list[0] == send.await_args_list[1]
    updates.execute.assert_called_once()
    table.update.assert_any_call({"status":"completed", "lease_until":"-infinity"})


def test_visit_schedule_checks_owner_and_user_duration(client, db):
    table = db.table.return_value
    payload = dict(consultation_id=OTHER, purpose="medicine", days=3,
                   when="2099-01-01T10:00:00+05:30", zone="Asia/Kolkata")
    assert client.post("/api/reminders", json=payload).status_code == 401
    assert client.get("/api/reminders").status_code == 401
    assert client.delete("/api/reminders/" + OTHER).status_code == 401
    for change in ({"days":0}, {"days":True}, {"when":"2099-01-01T12:00"}, {"zone":"invalid"},
                   {"when":"2000-01-01T12:00:00Z"}, {"purpose":"recovery"}):
        assert client.post("/api/reminders", json={**payload, **change}, headers=AUTH).status_code == 400
    select = table.select.return_value.eq.return_value
    owned = select.eq.return_value.limit.return_value.execute
    owned.return_value.data = []
    assert client.post("/api/reminders", json=payload, headers=AUTH).status_code == 404
    table.select.return_value.eq.assert_called_with("user_id", OWNER)
    owned.return_value.data = [{"id":OTHER}]
    select.limit.return_value.execute.return_value.data = []
    assert client.post("/api/reminders", json=payload, headers=AUTH).status_code == 409
    table.insert.assert_not_called()
    select.limit.return_value.execute.return_value.data = [{"telegram_chat_id":"123"}]
    table.insert.return_value.execute.return_value.data = [{"id": OTHER}]
    assert client.post("/api/reminders", json=payload, headers=AUTH).status_code == 200
    row = table.insert.call_args.args[0]
    assert row["user_id"] == OWNER and row["consultation_id"] == OTHER
    assert row["rrule"] == "FREQ=DAILY;UNTIL=2099-01-03T04:30:00+00:00"


def test_history_restates_records_without_inventing_diagnoses():
    notes = main.extract_meaningful_insights([
        {"id": "latest", "transcription": "Headache", "analysis": "Sample summary."},
        {"id": "earlier", "transcription": " headache "},
        {"id": "other", "transcription": "Headache after lunch"},
    ])
    assert len(notes) == 2
    assert notes[0]["issue"] == "Headache"
    assert notes[0]["consultation_count"] == 2
    assert notes[0]["advice"] == "Sample summary."
    assert notes[0]["urgency"] is None
    assert notes[1]["consultation_count"] == 1


def test_openapi_operation_ids_are_unique():
    operations = [op["operationId"] for route in main.app.openapi()["paths"].values()
                  for op in route.values()]
    assert len(operations) == len(set(operations))


def test_tick_can_be_restricted_to_the_scheduler(client, db, monkeypatch):
    monkeypatch.setenv("TICK_SECRET","local-test")
    assert client.post("/tick").status_code == 403
    assert client.get("/tick",headers={"X-Tick-Secret":"wrong"}).status_code == 403
    db.table.assert_not_called()


def test_tick_respects_telegram_reminders_disabled(client, db, monkeypatch):
    monkeypatch.setenv("TELEGRAM_REMINDERS_ENABLED", "false")
    res = client.post("/tick")
    assert res.status_code == 200
    assert res.json()["status"] == "disabled"
    assert res.json()["dispatched_reminders"] == 0
    db.table.assert_not_called()


def test_reminder_feed_and_opt_in_use_scoped_postgrest_requests(client, db, monkeypatch):
    from postgrest import SyncPostgrestClient
    import json
    def serve(request):
        path = request.url.path
        params = request.url.params
        if path == "/users":
            assert params["id"] == "eq." + OWNER
            if request.method == "PATCH":
                assert params["telegram_chat_id"] == "not.is.null"
                assert json.loads(request.content) == {"auto_checkin":True}
            return httpx.Response(200,json=[{"telegram_chat_id":"123","auto_checkin":True}])
        if path == "/reminder_cards":
            assert params["reminders.user_id"] == "eq." + OWNER
            assert params["reminders.consultation_id"] == "eq." + OTHER
            assert params["sent_at"] == "not.is.null"
        elif params.get("limit") != "0":
            assert path == "/reminders" and params["user_id"] == "eq." + OWNER
            assert params["consultation_id"] == "eq." + OTHER
            assert params["status"] == "eq.active"
        return httpx.Response(200,json=[])

    store = SyncPostgrestClient("https://test.invalid")
    monkeypatch.setattr(store.session, "_transport", httpx.MockTransport(serve))
    db.table.side_effect = store.table
    assert client.put("/api/reminders/checkins",headers=AUTH,json={"enabled":"yes"}).status_code == 400
    assert client.put("/api/reminders/checkins",headers=AUTH,json={"enabled":True}).status_code == 200
    assert client.get("/api/reminders?visit="+OTHER,headers=AUTH).json() == {
        "connected":True,"automatic":True,"upcoming":[],"recent":[]}
