-- ==============================================================================
-- AI Health Companion - Spec v2 PostgreSQL Schema (Supabase)
-- Implements Section 8: Data model with Row-Level Security (RLS)
-- ==============================================================================

-- 1. Users table (Telegram Identity & Timezone)
CREATE TABLE IF NOT EXISTS users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  telegram_chat_id BIGINT UNIQUE,
  timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
  consent_version TEXT NOT NULL DEFAULT 'v2.0',
  consented_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Website to Telegram deep-link tokens
CREATE TABLE IF NOT EXISTS link_tokens (
  token TEXT PRIMARY KEY,
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ
);

-- 3. Reminders Queue (F1 Natural-Language Reminders)
CREATE TABLE IF NOT EXISTS reminders (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  rrule TEXT,                          -- NULL = one-off, RFC 5545 string for recurring
  next_fire_at TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'done')),
  snoozed_until TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Partial index for high-speed scheduler polling
CREATE INDEX IF NOT EXISTS idx_active_reminders ON reminders (next_fire_at) WHERE status = 'active';

-- 4. Reminder Events (Audit + Idempotency Enforcement)
CREATE TABLE IF NOT EXISTS reminder_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  reminder_id UUID REFERENCES reminders(id) ON DELETE CASCADE,
  fire_key TEXT UNIQUE NOT NULL,       -- reminder_id + scheduled instant (prevents double firing)
  outcome TEXT CHECK (outcome IN ('sent', 'done', 'snoozed', 'skipped', 'missed')),
  at TIMESTAMPTZ DEFAULT NOW()
);

-- 5. Symptom & Habit Journal (F3)
CREATE TABLE IF NOT EXISTS journal_entries (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('symptom', 'sleep', 'screen', 'mood', 'habit', 'custom')),
  value NUMERIC,
  unit TEXT,
  note TEXT,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  confirmed BOOLEAN NOT NULL DEFAULT false
);

-- 6. Lab Rows (F4 Design Spec)
CREATE TABLE IF NOT EXISTS lab_rows (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  report_id UUID,
  test_name TEXT NOT NULL,
  value NUMERIC,
  unit TEXT,
  ref_low NUMERIC,
  ref_high NUMERIC,
  user_confirmed BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 7. Safety Events (Audit without storing raw text)
CREATE TABLE IF NOT EXISTS safety_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID,
  category TEXT NOT NULL,
  handled_by TEXT NOT NULL DEFAULT 'red_flag_gate',
  at TIMESTAMPTZ DEFAULT NOW()
);

-- 8. Habits & Streaks (F8)
CREATE TABLE IF NOT EXISTS habits (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  reminder_id UUID REFERENCES reminders(id) ON DELETE SET NULL,
  active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS habit_checkins (
  habit_id UUID REFERENCES habits(id) ON DELETE CASCADE,
  local_date DATE NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('done', 'skipped')),
  PRIMARY KEY (habit_id, local_date)
);

-- 9. Appointments & Refills (F9)
CREATE TABLE IF NOT EXISTS appointments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  place TEXT,
  starts_at TIMESTAMPTZ NOT NULL,
  kind TEXT NOT NULL DEFAULT 'appointment' CHECK (kind IN ('appointment', 'refill'))
);

-- 10. Caregiver Mode (F11 Design Spec)
CREATE TABLE IF NOT EXISTS care_links (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  caregiver_id UUID REFERENCES users(id) ON DELETE CASCADE,
  recipient_id UUID REFERENCES users(id) ON DELETE CASCADE,
  scope TEXT[] NOT NULL DEFAULT '{reminders,outcomes}',
  accepted_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS care_audit (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  link_id UUID REFERENCES care_links(id) ON DELETE CASCADE,
  action TEXT NOT NULL,
  at TIMESTAMPTZ DEFAULT NOW()
);

-- ==============================================================================
-- Row-Level Security (RLS) Policies
-- ==============================================================================
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE reminders ENABLE ROW LEVEL SECURITY;
ALTER TABLE reminder_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE journal_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_rows ENABLE ROW LEVEL SECURITY;
ALTER TABLE habits ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;

-- Note: The backend service key (SUPABASE_SERVICE_KEY) bypasses RLS for scheduled cron tasks.
