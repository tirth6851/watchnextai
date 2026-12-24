-- Recommendation emails (backend/digest.py). Nothing runs this automatically: apply it in the
-- Supabase SQL Editor when you are ready to switch the feature on, because the opt-in card on the
-- Profile page appears as soon as the table exists. Safe to re-run. Undo SQL is at the bottom.

-- A row means the account opted in. No row means no email.
CREATE TABLE IF NOT EXISTS public.digest_prefs (
  user_id     uuid        PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  frequency   text        NOT NULL DEFAULT 'weekly' CHECK (frequency IN ('weekly', 'biweekly')),
  next_due_at timestamptz NOT NULL DEFAULT now(),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS digest_prefs_due ON public.digest_prefs (next_due_at);

-- One row per email attempted. The primary key is what stops a retry from sending twice.
CREATE TABLE IF NOT EXISTS public.digest_sends (
  user_id    uuid        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  slot       timestamptz NOT NULL,
  status     text        NOT NULL DEFAULT 'claimed' CHECK (status IN ('claimed', 'sent', 'failed')),
  items      jsonb       NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, slot)
);

ALTER TABLE public.digest_prefs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.digest_sends ENABLE ROW LEVEL SECURITY;  -- no policies: the server only

REVOKE ALL ON public.digest_prefs, public.digest_sends FROM anon, authenticated;
GRANT ALL ON public.digest_prefs, public.digest_sends TO service_role;
-- Users choose whether and how often. They cannot set when the next email is due.
GRANT SELECT, DELETE ON public.digest_prefs TO authenticated;
GRANT INSERT (user_id, frequency), UPDATE (user_id, frequency) ON public.digest_prefs TO authenticated;

DROP POLICY IF EXISTS "digest_prefs_select" ON public.digest_prefs;
DROP POLICY IF EXISTS "digest_prefs_insert" ON public.digest_prefs;
DROP POLICY IF EXISTS "digest_prefs_update" ON public.digest_prefs;
DROP POLICY IF EXISTS "digest_prefs_delete" ON public.digest_prefs;
CREATE POLICY "digest_prefs_select" ON public.digest_prefs FOR SELECT TO authenticated
  USING (auth.uid() = user_id);
CREATE POLICY "digest_prefs_insert" ON public.digest_prefs FOR INSERT TO authenticated
  WITH CHECK (auth.uid() = user_id);
CREATE POLICY "digest_prefs_update" ON public.digest_prefs FOR UPDATE TO authenticated
  USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
CREATE POLICY "digest_prefs_delete" ON public.digest_prefs FOR DELETE TO authenticated
  USING (auth.uid() = user_id);

-- Welcome email: a row means never send one to this account (sent, or unsubscribed).
CREATE TABLE IF NOT EXISTS public.welcome_log (
  user_id    uuid        PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Check-in reminders: one per opted-in user. Turning emails off deletes it through the cascade.
CREATE TABLE IF NOT EXISTS public.checkin_queue (
  user_id    uuid        PRIMARY KEY REFERENCES public.digest_prefs(user_id) ON DELETE CASCADE,
  media_type text        NOT NULL CHECK (media_type IN ('movie', 'tv')),
  media_id   integer     NOT NULL,
  send_after timestamptz NOT NULL,
  status     text        NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'done'))
);

ALTER TABLE public.welcome_log ENABLE ROW LEVEL SECURITY;    -- no policies: the server only
ALTER TABLE public.checkin_queue ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.welcome_log, public.checkin_queue FROM anon, authenticated;
GRANT ALL ON public.welcome_log, public.checkin_queue TO service_role;

-- If two-step sign-in is installed (mfa_policies.sql), it applies to this setting too.
DO $$
BEGIN
  IF to_regprocedure('public.mfa_satisfied()') IS NOT NULL THEN
    DROP POLICY IF EXISTS "digest_prefs_mfa" ON public.digest_prefs;
    CREATE POLICY "digest_prefs_mfa" ON public.digest_prefs AS RESTRICTIVE FOR ALL TO authenticated
      USING (public.mfa_satisfied());
  END IF;
END $$;

-- If you apply mfa_policies.sql after this file, run this file again. Before undoing that one,
-- DROP POLICY "digest_prefs_mfa" ON public.digest_prefs;
--
-- To undo (deletes every opt-in, unsubscribe record and the send history):
--   DROP TABLE IF EXISTS public.checkin_queue;
--   DROP TABLE IF EXISTS public.welcome_log;
--   DROP TABLE IF EXISTS public.digest_sends;
--   DROP TABLE IF EXISTS public.digest_prefs;
