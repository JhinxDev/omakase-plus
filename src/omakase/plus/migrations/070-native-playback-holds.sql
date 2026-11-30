CREATE TABLE IF NOT EXISTS native_playback_holds (
    media_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    library_id TEXT NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
    domain TEXT NOT NULL CHECK(domain IN ('anime','anime-film','movie','tv')),
    canonical_id TEXT NOT NULL,
    season_number INTEGER NOT NULL DEFAULT 0,
    episode_number INTEGER NOT NULL DEFAULT 0,
    media_version TEXT NOT NULL DEFAULT '',
    last_seen REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS native_playback_holds_lookup
    ON native_playback_holds(domain, canonical_id, season_number, expires_at);
