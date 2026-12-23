"""Shared scheduling and Telegram actions. All mutations are scoped to a linked user."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid5, NAMESPACE_URL
from zoneinfo import ZoneInfo

from scheduler.tick import reminder_columns

TITLES = {'followup': 'Doctor follow-up', 'recovery': 'Recovery check-in', 'medicine': 'Medicine reminder'}
RESPONSES = {'done': 'Done', 'skip': 'Skipped', 'snooze': 'Snoozed for 15 minutes',
             'better': 'Feeling better', 'same': 'About the same', 'worse': 'Feeling worse'}


def utcnow():
    return datetime.now(timezone.utc)


def parse_time(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not stamp.tzinfo:
        raise ValueError('Timezone required')
    return stamp.astimezone(timezone.utc)


def linked(db, chat):
    rows = db.table('users').select('id,timezone').eq('telegram_chat_id', str(chat)).limit(1).execute().data
    if not rows:
        raise ValueError('Connect Telegram from your Medly dashboard first.')
    return rows[0]


def create(db, uid, title, when, *, purpose='routine', visit=None, zone=None, rule=None, key=None, draft=False):
    col, _ = reminder_columns(db)
    row = dict(user_id=uid, title=title, purpose=purpose, consultation_id=visit, schedule_zone=zone,
               rrule=rule, request_key=key, status='paused' if draft else 'active')
    if draft:
        row['confirm_by'] = min(when, utcnow() + timedelta(minutes=15)).isoformat()
    row[col] = when.isoformat()
    if col == 'scheduled_for':
        row['kind'] = 'recurring' if rule else 'once'
    return db.table('reminders').insert(row).execute().data[0]


def daily_rule(when, zone, days):
    end = when.astimezone(zone) + timedelta(days=days-1)
    return 'FREQ=DAILY;UNTIL=' + end.astimezone(timezone.utc).isoformat()


def proposal(db, chat, args, key):
    user = linked(db, chat)
    zone = ZoneInfo(user['timezone'])
    now = utcnow()
    local = now.astimezone(zone)
    delay = args.get('delay_minutes')
    if delay is not None and (args.get('time_str') or args.get('date')):
        raise ValueError('Choose one time.')
    if type(delay) is int and 0 < delay <= 525600:
        when = now + timedelta(minutes=delay)
    else:
        for fmt in ('%I:%M %p', '%I:%M%p', '%I %p', '%H:%M'):
            try:
                clock = datetime.strptime(str(args.get('time_str')).strip().upper(), fmt).time()
                break
            except ValueError:
                continue
        else:
            raise ValueError('What time should I remind you?')
        day = args.get('date')
        date = datetime.strptime(day, '%Y-%m-%d').date() if day else local.date()
        target = datetime.combine(date, clock, zone)
        if not day and target <= local:
            target += timedelta(days=1)
        when = target.astimezone(timezone.utc)
        if when <= now or when.astimezone(zone) != target:
            raise ValueError('Please choose a valid future time.')
    days = args.get('duration_days')
    rule = None
    repeat = 'Once'
    if args.get('recurring') is True:
        rule = 'FREQ=DAILY'
        repeat = 'Daily until cancelled'
        if days is not None:
            if type(days) is not int or not 1 <= days <= 365:
                raise ValueError('How many days should this repeat?')
            rule = daily_rule(when, zone, days)
            repeat = f'Daily for {days} day(s)'
    title = ' '.join(args['title'].split())[:100]
    if not title:
        raise ValueError('Missing reminder title.')
    row = create(db, user['id'], title, when, zone=str(zone), rule=rule, key=key, draft=True)
    label = when.astimezone(zone).strftime('%d %b %Y, %I:%M %p')
    return (f'Review reminder · {title}\n{label} ({zone})\n{repeat}\nConfirm before the start time, within 15 minutes.',
            buttons(row['id'], [('Confirm', 'confirm'), ('Discard', 'discard')]))


def buttons(identifier, choices):
    return {'inline_keyboard': [[{'text': label, 'callback_data': f'm:{action}:{identifier}'}
                                 for label, action in choices]]}


def upcoming(db, uid, limit=50, visit=None):
    col, _ = reminder_columns(db)
    query = (db.table('reminders').select(f'id,title,rrule,consultation_id,when:{col}')
            .eq('user_id', uid).eq('status', 'active'))
    if visit:
        query = query.eq('consultation_id', visit)
    return query.order(col).limit(limit).execute().data


def agenda(db, chat):
    user = linked(db, chat)
    rows = upcoming(db, user['id'], 10)
    zone = ZoneInfo(user['timezone'])
    lines = [f'Upcoming · {zone}' if rows else 'No active reminders.']
    keys = []
    for i, item in enumerate(rows, 1):
        date = parse_time(item['when']).astimezone(zone).strftime('%d %b, %I:%M %p')
        lines.append(f"{i}. {item['title']} · {date}" + (' · Daily' if item['rrule'] else ''))
        keys += buttons(item['id'], [(f"Cancel #{i}", 'review')])['inline_keyboard']
    return '\n'.join(lines), {'inline_keyboard': keys} if keys else None


def respond(db, chat, payload):
    _, action, identifier = payload.split(':')
    identifier = str(UUID(identifier))
    owner = linked(db, chat)
    uid = owner['id']
    now = utcnow().isoformat()
    if action == 'keep':
        return 'No changes made'
    if action == 'view':
        rows = (db.table('reminder_cards').select('due_at,reminders!inner(user_id,title)')
                .eq('id', identifier).eq('reminders.user_id', uid).limit(1).execute().data)
        if not rows:
            return None
        zone = ZoneInfo(owner['timezone'])
        due = parse_time(rows[0]['due_at']).astimezone(zone).strftime('%d %b %Y, %I:%M %p')
        return (f"{rows[0]['reminders']['title']} · {due} ({zone})", None)
    if action in RESPONSES:
        rows = (db.table('reminder_cards').select('reminders!inner(user_id,purpose)')
                .eq('id', identifier).eq('reminders.user_id', uid).limit(1).execute().data)
        if not rows:
            return None
        recovery = rows[0]['reminders']['purpose'] == 'recovery'
        if action not in ('skip','snooze') and recovery != (action in ('better','same','worse')):
            return None
        changed = (db.table('reminder_cards').update(dict(response=action, responded_at=now))
                   .eq('id', identifier).is_('response', 'null').execute().data)
        if changed and action == 'worse':
            return 'Feeling worse recorded. Please contact a healthcare professional. Medly does not notify a doctor.'
        return RESPONSES[action] if changed else None
    if action not in ('confirm', 'discard', 'cancel', 'review'):
        return None
    _, completed = reminder_columns(db)
    if action == 'review':
        row = (db.table('reminders').select('title').eq('user_id', uid).eq('id', identifier)
               .eq('status', 'active').limit(1).execute().data)
        if row:
            return (f"Cancel reminders for {row[0]['title']}?",
                    buttons(identifier, [('Yes, cancel', 'cancel'), ('Keep', 'keep')]))
        return None
    query = (db.table('reminders').update(dict(status='active' if action == 'confirm' else completed,
                                               confirm_by=None)).eq('user_id', uid).eq('id', identifier))
    if action == 'cancel':
        query = query.eq('status','active')
    else:
        query = query.eq('status','paused').gt('confirm_by', now)
    if query.execute().data:
        return {'confirm':'Reminder scheduled', 'discard':'Draft discarded', 'cancel':'Reminder cancelled'}[action]


def card(rem, due):
    identifier = str(uuid5(NAMESPACE_URL, f"medly/{rem['id']}/{due.isoformat()}"))
    recovery = rem.get('purpose') == 'recovery'
    message = 'How are you feeling since your consultation?' if recovery else 'Medly · Your scheduled reminder'
    options = [('Better','better'), ('Same','same'), ('Worse','worse')] if recovery else [('View details','view'),('Done','done')]
    markup = buttons(identifier, options)
    markup['inline_keyboard'] += buttons(identifier, [('Snooze 15 min','snooze'), ('Skip','skip')])['inline_keyboard']
    return identifier, message, markup


def next_slot(rem, due, now, col, completed):
    rule = rem.get('rrule') or ''
    if 'FREQ=DAILY' in rule:
        zone = ZoneInfo(rem.get('schedule_zone') or 'UTC')
        local = due.astimezone(zone)
        today = now.astimezone(zone)
        target = local + timedelta(days=max(1, (today.date() - local.date()).days))
        if target <= today:
            target += timedelta(days=1)
        if 'UNTIL=' not in rule or target <= parse_time(rule.split('UNTIL=')[1].split(';')[0]):
            return {col: target.isoformat()}
    return {'status': completed}


def claim(db, rem, col, completed):
    now = utcnow()
    due = parse_time(rem[col])
    advance = next_slot(rem, due, now, col, completed)
    lease = (now + timedelta(minutes=2)).isoformat()
    claimed = (db.table('reminders').update({'lease_until':lease}).eq('id', rem['id'])
               .eq('status','active').eq(col,rem[col]).lte('lease_until',now.isoformat()).execute())
    if not claimed.data:
        return None
    user = db.table('users').select('telegram_chat_id').eq('id',rem['user_id']).limit(1).execute().data
    if not user or not user[0].get('telegram_chat_id'):
        return None
    identifier, message, markup = card(rem, due)
    cards = db.table('reminder_cards')
    rows = cards.upsert(dict(id=identifier,reminder_id=rem['id'],due_at=due.isoformat()),
                        ignore_duplicates=True).execute().data
    if not rows:
        prior = cards.select('sent_at,response').eq('id',identifier).execute().data[0]
        if prior['sent_at'] or prior['response']:
            settle(db, rem['id'], lease, advance)
            return None
    if now - due > timedelta(minutes=15):
        message = 'Delayed alert · ' + message
    if now - due >= timedelta(days=1):
        # A stale notification must not look like a current instruction.
        message = 'Medly · A past reminder was delayed. Review your schedule before acting.'
        markup = buttons(identifier, [('View details', 'view'), ('Dismiss', 'skip')])
    return int(user[0]['telegram_chat_id']), message, markup, identifier, lease, advance


def settle(db, rid, lease, advance, identifier=None):
    if identifier:
        db.table('reminder_cards').update({'sent_at':utcnow().isoformat()}).eq('id',identifier).execute()
    (db.table('reminders').update(dict(advance, lease_until='-infinity')).eq('id',rid)
     .eq('status','active').eq('lease_until',lease).execute())
