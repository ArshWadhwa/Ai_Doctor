-- Apply after the web consultations table and companion migrations.
alter table public.reminders
  add column if not exists consultation_id uuid references public.consultations(id) on delete cascade,
  add column if not exists purpose text not null default 'routine'
    check (purpose in ('routine','followup','recovery','medicine')),
  add column if not exists schedule_zone text,
  add column if not exists lease_until timestamptz not null default '-infinity',
  add column if not exists request_key text unique,
  add column if not exists confirm_by timestamptz;

-- The two historical schemas use different due columns and event constraints.
-- Store a stable card per occurrence. Only the backend can write responses.
create table if not exists public.reminder_cards (
  id uuid primary key,
  reminder_id uuid not null references public.reminders(id) on delete cascade,
  due_at timestamptz not null,
  sent_at timestamptz,
  response text check (response in ('done','skip','snooze','better','same','worse')),
  responded_at timestamptz,
  unique(reminder_id, due_at)
);
alter table public.reminder_cards enable row level security;
create index if not exists visit_reminders on public.reminders(consultation_id);
do $$
declare
  col text := case when exists(select from information_schema.columns where table_schema='public'
    and table_name='reminders' and column_name='scheduled_for') then 'scheduled_for' else 'next_fire_at' end;
begin
  execute format('create index if not exists reminder_due on public.reminders (%I) where status = ''active''', col);
  execute format('create unique index if not exists visit_slot on public.reminders
    (user_id, consultation_id, purpose, %I) where consultation_id is not null and status = ''active''', col);
end $$;

-- Snooze and response commit together. Never shift a recurring schedule.
create or replace function public.snooze_card() returns trigger language plpgsql
set search_path = public, pg_temp as $$
declare r public.reminders;
begin
  select * into strict r from public.reminders where id = new.reminder_id;
  if to_jsonb(r) ? 'scheduled_for' then
    insert into public.reminders(user_id, title, consultation_id, purpose, kind, scheduled_for)
      values(r.user_id, r.title, r.consultation_id, r.purpose, 'once', now()+interval '15 minutes');
  else
    insert into public.reminders(user_id, title, consultation_id, purpose, next_fire_at)
      values(r.user_id, r.title, r.consultation_id, r.purpose, now()+interval '15 minutes');
  end if;
  return new;
end $$;
drop trigger if exists snooze_card on public.reminder_cards;
create trigger snooze_card after update of response on public.reminder_cards
for each row when (old.response is null and new.response='snooze')
execute function public.snooze_card();

-- Opt-in only. No consultation text or model output enters the reminder.
alter table public.users add column if not exists auto_checkin boolean not null default false;

create or replace function public.visit_checkin() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.status != 'completed' or not exists (
    select 1 from public.users where id=new.user_id and auto_checkin and telegram_chat_id is not null
  ) then return new; end if;
  if exists (select from information_schema.columns where table_schema='public'
             and table_name='reminders' and column_name='scheduled_for') then
    insert into public.reminders(user_id,title,consultation_id,purpose,kind,scheduled_for)
    values(new.user_id, 'Recovery check-in', new.id, 'recovery', 'once', now()+interval '24 hours');
  else
    insert into public.reminders(user_id,title,consultation_id,purpose,next_fire_at)
    values(new.user_id, 'Recovery check-in', new.id, 'recovery', now()+interval '24 hours');
  end if;
  return new;
end $$;
revoke execute on function public.visit_checkin() from public;
drop trigger if exists visit_checkin on public.consultations;
create trigger visit_checkin after insert on public.consultations
for each row execute function public.visit_checkin();
