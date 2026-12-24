CREATE TABLE user_connection_health_new (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    integration TEXT NOT NULL CHECK (
        integration IN (
            'realdebrid',
            'plex',
            'riven',
            'seerr',
            'tmdb',
            'prowlarr',
            'qbittorrent',
            'radarr',
            'sonarr',
            'anilist_username'
        )
    ),
    fingerprint TEXT NOT NULL,
    health_json TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (user_id, integration)
);

INSERT INTO user_connection_health_new (user_id, integration, fingerprint, health_json, checked_at)
SELECT user_id, integration, fingerprint, health_json, checked_at FROM user_connection_health;

DROP TABLE user_connection_health;
ALTER TABLE user_connection_health_new RENAME TO user_connection_health;
