from datetime import datetime, timezone
from unittest.mock import MagicMock, Mock
from uuid import uuid4
import pytest

from scheduler import companion as c


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(c, "utcnow", lambda: datetime(2026, 12, 23, 10, tzinfo=timezone.utc))
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
        dict(id="owner", timezone="Asia/Kolkata")]
    return db


def test_dated_proposal_waits_for_confirmation(db):
    table = db.table.return_value
    rid = str(uuid4())
    table.insert.return_value.execute.return_value.data = [{"id":rid}]
    text, keys = c.proposal(db, 3, dict(title="Visit", date="2026-12-24", time_str="9 AM"), "update:1")
    assert "24 Dec 2026" in text and "Asia/Kolkata" in text
    saved = table.insert.call_args.args[0]
    assert saved["status"] == "paused" and saved["scheduled_for"] == "2026-12-24T03:30:00+00:00"
    assert saved["confirm_by"] == "2026-12-23T10:15:00+00:00"
    cb = keys["inline_keyboard"][0][0]["callback_data"]
    query = table.update.return_value.eq.return_value.eq.return_value.eq.return_value.gt
    query.return_value.execute.side_effect = [Mock(data=[saved]), Mock(data=[])]
    assert c.respond(db, 3, cb) == "Reminder scheduled"
    query.assert_called_with("confirm_by", c.utcnow().isoformat())
    assert c.respond(db, 3, cb) is None
    table.update.return_value.eq.assert_called_with("user_id", "owner")


@pytest.mark.parametrize("args", [{}, {"time_str":"noon-ish"}, {"delay_minutes":-2},
                                   {"date":"2026-12-23","time_str":"9 AM"}])
def test_ambiguous_or_past_time_never_defaults_to_one_minute(db, args):
    with pytest.raises(ValueError):
        c.proposal(db, 3, dict(title="Visit", **args), "update:1")
    db.table.return_value.insert.assert_not_called()


def test_cards_are_private_distinct_and_replay_safe(db):
    row = dict(id=str(uuid4()), purpose="recovery", title="PRIVATE")
    key, text, markup = c.card(row, c.utcnow())
    assert "PRIVATE" not in text and "PRIVATE" not in str(markup)
    assert c.card(row, c.utcnow())[0] == key
    assert c.card(row, c.utcnow()+c.timedelta(days=1))[0] != key
    table = db.table.return_value
    owner = table.select.return_value.eq.return_value.eq
    owned = owner.return_value.limit.return_value.execute
    owned.return_value.data = []
    assert c.respond(db, 3, "m:snooze:"+key) is None
    owner.assert_called_with("reminders.user_id", "owner")
    table.update.assert_not_called()
    owned.return_value.data = [{"reminders":row}]
    assert c.respond(db, 3, "m:done:"+key) is None
    change = table.update.return_value.eq.return_value.is_
    change.return_value.execute.side_effect = [Mock(data=[row]), Mock(data=[])]
    assert c.respond(db, 3, "m:snooze:"+key) == "Snoozed for 15 minutes"
    assert c.respond(db, 3, "m:skip:"+key) is None
    change.assert_called_with("response","null")


def test_daily_schedule_honors_local_time_and_end_date():
    start = c.parse_time("2026-03-07T14:00:00Z")
    zone = c.ZoneInfo("America/New_York")
    rem = dict(schedule_zone=str(zone), rrule=c.daily_rule(start, zone, 2))
    next_day = c.next_slot(rem, start, start, "scheduled_for", "completed")
    assert next_day == {"scheduled_for":"2026-03-08T09:00:00-04:00"}
    last = c.parse_time(next_day["scheduled_for"])
    assert c.next_slot(rem, last, last, "scheduled_for", "completed") == {"status":"completed"}
