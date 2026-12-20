-- Composite indexes for hot catalog, sync, playback-resume, and TV watch queries.
CREATE INDEX IF NOT EXISTS idx_media_sync_runs_monitor_latest
    ON media_sync_runs(monitor_id, id DESC);

CREATE INDEX IF NOT EXISTS idx_web_playback_resumes_user_domain_updated
    ON web_playback_resumes(user_id, domain, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_tv_episodes_user_watched_source
    ON tv_episodes(user_id, watched, watch_source);

CREATE INDEX IF NOT EXISTS idx_tv_episodes_user_plex_present
    ON tv_episodes(user_id, plex_present);

CREATE INDEX IF NOT EXISTS idx_library_items_lookup
    ON library_items(library_id, domain, canonical_id, state);
