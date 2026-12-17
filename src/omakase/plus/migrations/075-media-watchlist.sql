CREATE TABLE IF NOT EXISTS media_watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('movie', 'tv')),
    canonical_id TEXT NOT NULL,
    media_id INTEGER,
    title TEXT NOT NULL,
    poster_url TEXT,
    year INTEGER,
    added_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, kind, canonical_id)
);

CREATE INDEX IF NOT EXISTS idx_media_watchlist_user_added
    ON media_watchlist(user_id, added_at DESC, id DESC);
