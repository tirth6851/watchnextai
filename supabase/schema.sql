-- WatchNextAI – Supabase schema
-- Run this in the Supabase SQL Editor (https://supabase.com/dashboard → SQL Editor)
--
-- WARNING: section 1 deletes every saved watchlist, watched and watching row. On a project
-- that already has users, run only the section you need. Section 6 is safe to run on its own.

-- 1. Clean slate (safe if tables don't exist yet)
DROP TABLE IF EXISTS watching  CASCADE;
DROP TABLE IF EXISTS watched   CASCADE;
DROP TABLE IF EXISTS watchlist CASCADE;

-- 2. watchlist
CREATE TABLE watchlist (
    id          uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id     uuid        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    media_id    integer     NOT NULL,
    media_type  text        NOT NULL,
    title       text,
    poster_path text,
    created_at  timestamptz DEFAULT now()
);
CREATE UNIQUE INDEX watchlist_user_media ON watchlist (user_id, media_id, media_type);

-- 3. watched
CREATE TABLE watched (
    id          uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id     uuid        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    media_id    integer     NOT NULL,
    media_type  text        NOT NULL,
    title       text,
    poster_path text,
    rating      integer,
    created_at  timestamptz DEFAULT now()
);
CREATE UNIQUE INDEX watched_user_media ON watched (user_id, media_id, media_type);

-- 4. watching (episode progress tracker)
CREATE TABLE watching (
    id              uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id         uuid        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    media_id        integer     NOT NULL,
    media_type      text        NOT NULL,
    title           text,
    poster_path     text,
    current_season  integer     DEFAULT 1,
    current_episode integer     DEFAULT 1,
    rating          integer,
    created_at      timestamptz DEFAULT now()
);
CREATE UNIQUE INDEX watching_user_media ON watching (user_id, media_id, media_type);

-- 5. Row Level Security
ALTER TABLE watchlist ENABLE ROW LEVEL SECURITY;
ALTER TABLE watched   ENABLE ROW LEVEL SECURITY;
ALTER TABLE watching  ENABLE ROW LEVEL SECURITY;

CREATE POLICY "watchlist_select" ON watchlist FOR SELECT USING (auth.uid() = user_id);
CREATE POLICY "watchlist_insert" ON watchlist FOR INSERT WITH CHECK (auth.uid() = user_id);
CREATE POLICY "watchlist_delete" ON watchlist FOR DELETE USING (auth.uid() = user_id);

CREATE POLICY "watched_select"   ON watched   FOR SELECT USING (auth.uid() = user_id);
CREATE POLICY "watched_insert"   ON watched   FOR INSERT WITH CHECK (auth.uid() = user_id);
CREATE POLICY "watched_delete"   ON watched   FOR DELETE USING (auth.uid() = user_id);

CREATE POLICY "watching_select"  ON watching  FOR SELECT USING (auth.uid() = user_id);
CREATE POLICY "watching_insert"  ON watching  FOR INSERT WITH CHECK (auth.uid() = user_id);
CREATE POLICY "watching_update"  ON watching  FOR UPDATE USING (auth.uid() = user_id);
CREATE POLICY "watching_delete"  ON watching  FOR DELETE USING (auth.uid() = user_id);

-- 6. comments (public to read, written by their author)
-- Safe to re-run: it never drops the table. An existing table keeps its columns and any
-- policies with other names, so check those by hand.
CREATE TABLE IF NOT EXISTS comments (
    id          uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id     uuid        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    media_id    integer     NOT NULL CHECK (media_id > 0),
    media_type  text        NOT NULL CHECK (media_type IN ('movie', 'tv', 'anime')),
    username    text        NOT NULL CHECK (char_length(username) BETWEEN 1 AND 40),
    content     text        NOT NULL CHECK (char_length(content) BETWEEN 1 AND 1000),
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS comments_media ON comments (media_type, media_id, created_at DESC);

ALTER TABLE comments ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "comments_select" ON comments;
DROP POLICY IF EXISTS "comments_insert" ON comments;
DROP POLICY IF EXISTS "comments_delete" ON comments;

CREATE POLICY "comments_select" ON comments FOR SELECT USING (true);
CREATE POLICY "comments_insert" ON comments FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id);
CREATE POLICY "comments_delete" ON comments FOR DELETE TO authenticated USING (auth.uid() = user_id);
-- No UPDATE policy: comments cannot be edited.

-- The app limits comments, but a signed-in user can write to the table directly.
ALTER TABLE comments DROP CONSTRAINT IF EXISTS comments_username_length;
ALTER TABLE comments ADD CONSTRAINT comments_username_length
  CHECK (username IS NULL OR char_length(username) <= 40) NOT VALID;

-- Then run comment_guard.sql (again after every re-run of this file): it replaces this function with a stricter one.
CREATE OR REPLACE FUNCTION public.guard_comment() RETURNS trigger
LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  NEW.created_at := now();
  IF (SELECT count(*) FROM public.comments
      WHERE user_id = NEW.user_id AND created_at > now() - interval '15 minutes') >= 10 THEN
    RAISE EXCEPTION 'Too many comments. Please wait a few minutes.';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS comments_guard ON comments;
CREATE TRIGGER comments_guard BEFORE INSERT ON comments
  FOR EACH ROW EXECUTE FUNCTION public.guard_comment();
