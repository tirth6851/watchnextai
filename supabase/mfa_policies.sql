-- Make the database ask for the 2FA code too. NOT applied automatically: run it in the
-- Supabase SQL Editor. Accounts without 2FA are unaffected. It adds restrictions only.
-- Pattern from Supabase's multi-factor authentication guide.

CREATE OR REPLACE FUNCTION public.mfa_satisfied() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
  SELECT coalesce(auth.jwt()->>'aal', 'aal1') = 'aal2'
      OR NOT EXISTS (SELECT 1 FROM auth.mfa_factors
                     WHERE user_id = auth.uid() AND status = 'verified');
$$;

CREATE POLICY "watchlist_mfa" ON watchlist AS RESTRICTIVE FOR ALL TO authenticated USING (public.mfa_satisfied());
CREATE POLICY "watched_mfa"   ON watched   AS RESTRICTIVE FOR ALL TO authenticated USING (public.mfa_satisfied());
CREATE POLICY "watching_mfa"  ON watching  AS RESTRICTIVE FOR ALL TO authenticated USING (public.mfa_satisfied());
-- Comments stay readable by everyone; only writing and deleting need the code.
CREATE POLICY "comments_mfa_insert" ON comments AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (public.mfa_satisfied());
CREATE POLICY "comments_mfa_delete" ON comments AS RESTRICTIVE FOR DELETE TO authenticated USING (public.mfa_satisfied());
