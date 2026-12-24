-- "Report a bug" (backend/bug_report.py). Nothing runs this automatically: apply it in the
-- Supabase SQL Editor before the page goes live. Safe to re-run. Undo SQL is at the bottom.

CREATE TABLE IF NOT EXISTS public.bug_reports (
  id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  message    text        NOT NULL CHECK (char_length(message) BETWEEN 10 AND 2000),
  page       text        NOT NULL DEFAULT '' CHECK (char_length(page) <= 200),
  email      text        CHECK (char_length(email) <= 254),
  browser    text        NOT NULL DEFAULT '' CHECK (char_length(browser) <= 300),
  created_at timestamptz NOT NULL DEFAULT now()
);

-- No policies: only the server, with the service role key, can read or write.
ALTER TABLE public.bug_reports ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.bug_reports FROM anon, authenticated;
GRANT ALL ON public.bug_reports TO service_role;

-- Undo:
--   DROP TABLE IF EXISTS public.bug_reports;
