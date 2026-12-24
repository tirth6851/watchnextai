-- Two-step sign-in, enforced by the database. Nothing runs this automatically: apply changes
-- in the Supabase SQL Editor. Accounts with neither an authenticator app nor email codes are unaffected.

-- Accounts that chose to get a code by email at sign-in.
CREATE TABLE IF NOT EXISTS public.email_2fa (
  user_id    uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- True when this session was opened with a code or link sent to the account's email.
CREATE OR REPLACE FUNCTION public.email_proven() RETURNS boolean
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(auth.jwt()->'amr', '[]'::jsonb)) AS entry
                 WHERE entry->>'method' IN ('otp', 'magiclink', 'recovery', 'email/signup'));
$$;

ALTER TABLE public.email_2fa ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.email_2fa FROM anon, authenticated;
GRANT SELECT, INSERT, DELETE ON public.email_2fa TO authenticated;
CREATE POLICY "email_2fa_read" ON public.email_2fa FOR SELECT TO authenticated USING (auth.uid() = user_id);
-- Turning it on or off needs an emailed code, so a password alone can do neither.
CREATE POLICY "email_2fa_on" ON public.email_2fa FOR INSERT TO authenticated
  WITH CHECK (auth.uid() = user_id AND public.email_proven());
CREATE POLICY "email_2fa_off" ON public.email_2fa FOR DELETE TO authenticated
  USING (auth.uid() = user_id AND public.email_proven());

-- Every method that is on is required. Anyone with the password can add an authenticator app,
-- so an app code must never stand in for the emailed one.
CREATE OR REPLACE FUNCTION public.mfa_satisfied() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
  SELECT (coalesce(auth.jwt()->>'aal', 'aal1') = 'aal2'
          OR NOT EXISTS (SELECT 1 FROM auth.mfa_factors WHERE user_id = auth.uid() AND status = 'verified'))
     AND (public.email_proven()
          OR NOT EXISTS (SELECT 1 FROM public.email_2fa WHERE user_id = auth.uid()));
$$;

CREATE POLICY "watchlist_mfa" ON watchlist AS RESTRICTIVE FOR ALL TO authenticated USING (public.mfa_satisfied());
CREATE POLICY "watched_mfa"   ON watched   AS RESTRICTIVE FOR ALL TO authenticated USING (public.mfa_satisfied());
CREATE POLICY "watching_mfa"  ON watching  AS RESTRICTIVE FOR ALL TO authenticated USING (public.mfa_satisfied());
-- Comments stay readable by everyone; only writing and deleting need the code.
CREATE POLICY "comments_mfa_insert" ON comments AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (public.mfa_satisfied());
CREATE POLICY "comments_mfa_delete" ON comments AS RESTRICTIVE FOR DELETE TO authenticated USING (public.mfa_satisfied());

-- To undo:
--   DROP POLICY "watchlist_mfa" ON watchlist; DROP POLICY "watched_mfa" ON watched;
--   DROP POLICY "watching_mfa" ON watching; DROP POLICY "comments_mfa_insert" ON comments;
--   DROP POLICY "comments_mfa_delete" ON comments; DROP TABLE public.email_2fa;
--   DROP FUNCTION public.mfa_satisfied(); DROP FUNCTION public.email_proven();
