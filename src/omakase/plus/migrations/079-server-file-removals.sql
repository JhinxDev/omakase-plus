-- Local files a person asked to delete, recorded before the first one is touched,
-- so a crash never leaves a deleted file recorded as present.
CREATE TABLE server_file_removals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    monitor_id INTEGER NOT NULL,
    removal_id INTEGER REFERENCES media_title_removals(id) ON DELETE CASCADE,
    receipt_domain TEXT NOT NULL CHECK (receipt_domain IN ('anime', 'anime_movie')),
    relative_path TEXT NOT NULL CHECK (length(relative_path) BETWEEN 1 AND 4096),
    version TEXT NOT NULL CHECK (length(version) = 64),
    outcome TEXT NOT NULL DEFAULT 'pending'
        CHECK (outcome IN ('pending', 'deleted', 'failed', 'retained')),
    requested_at TEXT NOT NULL
);
CREATE INDEX server_file_removals_open
    ON server_file_removals(removal_id) WHERE outcome IN ('pending', 'failed');
CREATE INDEX server_file_removals_removal ON server_file_removals(removal_id);

-- "Delete request & files" for an anime: it is not fetched again until it is asked for.
CREATE TABLE anime_request_stops (
    monitor_id INTEGER PRIMARY KEY REFERENCES media_monitors(id) ON DELETE CASCADE,
    stopped_at TEXT NOT NULL
);
