-- Stops direct writes to public.comments from skipping the server's filters.
-- Run this after schema.sql, and again every time schema.sql is re-run (that restores the old function).
-- Mirrors _is_clean and _public_name in backend/app.py. The comments_guard trigger is in schema.sql.
CREATE OR REPLACE FUNCTION public.guard_comment() RETURNS trigger
LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  NEW.created_at := now();
  IF (SELECT count(*) FROM public.comments
      WHERE user_id = NEW.user_id AND created_at > now() - interval '15 minutes') >= 10 THEN
    RAISE EXCEPTION 'Too many comments. Please wait a few minutes.';
  END IF;
  -- Whole words only, split on the same whitespace as Python's str.split().
  IF regexp_split_to_array(lower(NEW.content),
       '[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+')
     && ARRAY['fuck','shit','bitch','asshole','cunt','nigger','faggot','retard','whore','slut'] THEN
    RAISE EXCEPTION 'Your comment was flagged. Please keep it respectful.';
  END IF;
  IF lower(regexp_replace(NEW.username, '([a-z])([A-Z])', '\1 \2', 'g'))
     ~ '(?<![a-z])(?:a[^a-z]*d[^a-z]*m[^a-z]*i[^a-z]*n|a[^a-z]*d[^a-z]*m[^a-z]*i[^a-z]*n[^a-z]*i[^a-z]*s[^a-z]*t[^a-z]*r[^a-z]*a[^a-z]*t[^a-z]*o[^a-z]*r|m[^a-z]*o[^a-z]*d[^a-z]*e[^a-z]*r[^a-z]*a[^a-z]*t[^a-z]*o[^a-z]*r|m[^a-z]*o[^a-z]*d|s[^a-z]*t[^a-z]*a[^a-z]*f[^a-z]*f|o[^a-z]*f[^a-z]*f[^a-z]*i[^a-z]*c[^a-z]*i[^a-z]*a[^a-z]*l|s[^a-z]*u[^a-z]*p[^a-z]*p[^a-z]*o[^a-z]*r[^a-z]*t)s?(?![a-z])|w[^a-z]*a[^a-z]*t[^a-z]*c[^a-z]*h[^a-z]*n[^a-z]*e[^a-z]*x[^a-z]*t' THEN
    NEW.username := 'Anonymous';
  END IF;
  RETURN NEW;
END $$;
