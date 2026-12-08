-- Pharmacy Bills, Consultation Context & Privacy Hardening
-- Stores user-confirmed pharmacy bill OCR records alongside original bill images
-- with strict per-user Row-Level Security (RLS) and private storage isolation.

ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS first_name TEXT;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS last_name TEXT;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS consented_at TIMESTAMPTZ;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS privacy_version TEXT DEFAULT 'v2';

CREATE TABLE IF NOT EXISTS public.pharmacy_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    doctor_name TEXT,
    symptom_or_diagnosis TEXT NOT NULL,
    notes TEXT,
    pharmacy_name TEXT,
    bill_date DATE,
    medicines JSONB NOT NULL DEFAULT '[]'::jsonb,
    image_path TEXT,
    image_data_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_pharmacy_records_user_date
    ON public.pharmacy_records (user_id, bill_date DESC, created_at DESC);

ALTER TABLE public.pharmacy_records ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Users can manage own pharmacy records" ON public.pharmacy_records;
CREATE POLICY "Users can manage own pharmacy records"
    ON public.pharmacy_records
    FOR ALL
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

-- Private storage bucket for original pharmacy bill photos
INSERT INTO storage.buckets (id, name, public)
VALUES ('pharmacy-bills', 'pharmacy-bills', false)
ON CONFLICT (id) DO NOTHING;

DROP POLICY IF EXISTS "Users can access own pharmacy bill files" ON storage.objects;
CREATE POLICY "Users can access own pharmacy bill files"
    ON storage.objects
    FOR ALL
    USING (
        bucket_id = 'pharmacy-bills'
        AND auth.uid()::text = (storage.foldername(name))[1]
    )
    WITH CHECK (
        bucket_id = 'pharmacy-bills'
        AND auth.uid()::text = (storage.foldername(name))[1]
    );

-- Single-row keepalive table (service-role only) to prevent free-tier inactivity pause
CREATE TABLE IF NOT EXISTS public.keepalive (
    id INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    is_alive BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.keepalive ENABLE ROW LEVEL SECURITY;

INSERT INTO public.keepalive (id, is_alive)
VALUES (1, TRUE)
ON CONFLICT (id) DO NOTHING;
