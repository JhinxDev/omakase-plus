-- Cover _anime_metadata_map rating lookup without scanning all user watch events.
CREATE INDEX IF NOT EXISTS idx_watch_events_user_rating
    ON watch_events(user_id, disposition, observed_at DESC, id DESC)
    WHERE score_ten IS NOT NULL;
