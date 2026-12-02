CREATE TABLE IF NOT EXISTS completion_prompt_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1
        CHECK (typeof(enabled) = 'integer' AND enabled IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_notification_movie_submissions_owner
    ON movie_submissions(cleanup_owner_id, imdb_id)
    WHERE cleanup_tag IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_notification_movie_cleanup_jobs
    ON movie_cleanup_jobs(user_id, imdb_id, cleanup_tag, stage);

CREATE INDEX IF NOT EXISTS idx_notification_movie_fallback
    ON movie_fallback_transfers(user_id, imdb_id, state);
