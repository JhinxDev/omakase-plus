CREATE TABLE IF NOT EXISTS package_receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    domain TEXT NOT NULL
        CHECK (domain IN ('anime', 'anime_movie', 'movie', 'tv')),
    canonical_id TEXT NOT NULL,
    monitor_id INTEGER,
    title TEXT NOT NULL,
    year INTEGER,
    season_number INTEGER NOT NULL DEFAULT 0,
    library_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'deleted', 'redownloading')),
    total_bytes INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    source_provider TEXT NOT NULL DEFAULT 'local',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    redownloaded_at TEXT,
    UNIQUE (user_id, domain, canonical_id, season_number)
);

CREATE TABLE IF NOT EXISTS package_receipt_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL REFERENCES package_receipts(id) ON DELETE CASCADE,
    btih TEXT NOT NULL DEFAULT '',
    magnet_uri TEXT NOT NULL DEFAULT '',
    torrent_name TEXT NOT NULL DEFAULT '',
    indexer TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    release_group TEXT NOT NULL DEFAULT '',
    resolution TEXT NOT NULL DEFAULT '',
    provider_kind TEXT NOT NULL DEFAULT '',
    provider_item_id TEXT NOT NULL DEFAULT '',
    bytes INTEGER NOT NULL DEFAULT 0,
    episodes_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS package_receipt_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL REFERENCES package_receipts(id) ON DELETE CASCADE,
    source_id INTEGER REFERENCES package_receipt_sources(id) ON DELETE SET NULL,
    season_number INTEGER,
    episode_number INTEGER,
    relative_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_package_receipts_user_status
    ON package_receipts (user_id, status, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_package_receipt_sources_receipt
    ON package_receipt_sources (receipt_id, id);

CREATE INDEX IF NOT EXISTS idx_package_receipt_files_receipt
    ON package_receipt_files (receipt_id, season_number, episode_number, id);
