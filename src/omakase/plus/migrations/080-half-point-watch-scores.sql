-- The anime pages offer half points such as 8.5, so stored scores accept them.
-- NUMERIC keeps a whole score as an integer and a half score as a number.
-- The tables stay where they are: a column is added, filled, and takes the old name,
-- which keeps every row, id, reference and any other column as it was.
DROP INDEX IF EXISTS idx_notification_anime_score;

DROP INDEX IF EXISTS idx_watch_events_user_rating;

-- Watch events are append-only. The guard is lifted only for this copy and put
-- back below, inside the same transaction.
DROP TRIGGER IF EXISTS trg_watch_events_immutable;

ALTER TABLE watch_events ADD COLUMN score_080 NUMERIC CHECK (score_080 IS NULL OR (typeof(score_080) IN ('integer','real') AND score_080 BETWEEN 1 AND 10 AND score_080 * 2 = CAST(score_080 * 2 AS INTEGER) AND source = 'manual' AND kind = 'completed'));

UPDATE watch_events SET score_080 = score_ten WHERE score_ten IS NOT NULL;

ALTER TABLE watch_events DROP COLUMN score_ten;

ALTER TABLE watch_events RENAME COLUMN score_080 TO score_ten;

CREATE TRIGGER trg_watch_events_immutable
BEFORE UPDATE ON watch_events
BEGIN
    SELECT RAISE(ABORT, 'watch events are append-only');
END;

ALTER TABLE tracker_sync_outbox ADD COLUMN score_080 NUMERIC CHECK (score_080 IS NULL OR (typeof(score_080) IN ('integer','real') AND score_080 BETWEEN 1 AND 10 AND score_080 * 2 = CAST(score_080 * 2 AS INTEGER) AND action = 'complete'));

UPDATE tracker_sync_outbox SET score_080 = score_ten WHERE score_ten IS NOT NULL;

ALTER TABLE tracker_sync_outbox DROP COLUMN score_ten;

ALTER TABLE tracker_sync_outbox RENAME COLUMN score_080 TO score_ten;

CREATE INDEX idx_notification_anime_score
 ON watch_events(watch_entry_id,user_id,id DESC)
 WHERE disposition='accepted' AND score_ten IS NOT NULL;

CREATE INDEX idx_watch_events_user_rating
    ON watch_events(user_id, disposition, observed_at DESC, id DESC)
    WHERE score_ten IS NOT NULL;

-- The scheduler asks for the last row about one release before it writes another.
CREATE INDEX IF NOT EXISTS idx_media_candidate_attempts_release
    ON media_candidate_attempts(monitor_id, torrent_hash, search_alias);
