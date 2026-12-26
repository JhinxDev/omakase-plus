-- Automatic removal of finished titles from this server. Nobody has it until they choose it:
-- the Real-Debrid setting covers the copies at Real-Debrid and nothing else.
CREATE TABLE completion_server_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    -- Only titles finished after it was switched on leave by themselves.
    enabled_at TEXT NOT NULL
);

-- Removals that this setting started. Like those for Real-Debrid they are checked once more
-- right before each deletion.
CREATE TABLE completion_server_removals (
    removal_id INTEGER PRIMARY KEY REFERENCES media_title_removals(id) ON DELETE CASCADE
);

-- Finished movies and shows whose files wait to be removed. Anime waits in
-- deferred_completion_cleanup.
CREATE TABLE finished_title_removals (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('movie', 'tv')),
    canonical_id TEXT NOT NULL CHECK (length(canonical_id) BETWEEN 1 AND 32),
    finished_at TEXT NOT NULL,
    PRIMARY KEY (user_id, kind, canonical_id)
);

-- Files that an automatic removal of a movie or show is about to delete. After a restart the
-- removal starts over and asks everything again, so these are never finished on their own.
ALTER TABLE server_file_removals
    ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0 CHECK (automatic IN (0, 1));

-- A download that somebody else had started at Real-Debrid when Omakase found it.
ALTER TABLE movie_fallback_transfers
    ADD COLUMN found_there INTEGER NOT NULL DEFAULT 0 CHECK (found_there IN (0, 1));

-- Shows whose request ended or whose copies were deleted. Nothing is fetched for them until
-- somebody asks for the show again, not even new episodes. Anime has anime_request_stops.
CREATE TABLE show_request_stops (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tmdb_id INTEGER NOT NULL CHECK (tmdb_id > 0),
    stopped_at TEXT NOT NULL,
    PRIMARY KEY (user_id, tmdb_id)
);

-- Earlier versions asked Real-Debrid whether a qBittorrent copy was gone, and noted "absent"
-- when it did not know the copy. Say what is known: nobody has deleted it.
UPDATE media_assets SET status = 'quarantined', last_error = 'USER_REMOVAL_REQUESTED'
WHERE status = 'removed' AND id IN (
    SELECT asset_id FROM media_title_removal_assets
    WHERE provider_kind = 'qbittorrent' AND outcome = 'absent'
);
UPDATE media_title_removal_assets
SET outcome = 'retained', detail = 'Kept: an earlier version did not ask qBittorrent'
WHERE provider_kind = 'qbittorrent' AND outcome = 'absent';
