-- Android TV and Android phones pair like the Apple apps. SQLite cannot change a CHECK
-- in place, so the table is rebuilt and every row and column is copied. The two household
-- triggers name this table, so they are dropped first and made again afterwards.
DROP TRIGGER native_tv_device_hide_on_member_revoke;
DROP TRIGGER native_tv_device_hide_on_member_delete;

CREATE TABLE native_tv_devices_rebuilt (
    token_digest TEXT PRIMARY KEY CHECK(length(token_digest)=64),
    code_digest TEXT UNIQUE CHECK(code_digest IS NULL OR length(code_digest)=64),
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    browser_session TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    library_id TEXT REFERENCES libraries(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL,
    display_name TEXT NOT NULL DEFAULT 'Apple TV'
        CHECK(length(display_name) BETWEEN 1 AND 40),
    last_seen_at INTEGER,
    network_hint TEXT,
    shared_household_id TEXT REFERENCES libraries(id) ON DELETE SET NULL,
    device_kind TEXT NOT NULL DEFAULT 'apple-tv'
        CHECK(device_kind IN ('apple-tv', 'iphone', 'android-tv', 'android-phone')),
    CHECK (
        (code_digest IS NOT NULL AND user_id IS NULL AND browser_session IS NULL AND library_id IS NULL)
        OR (code_digest IS NULL AND user_id IS NOT NULL AND browser_session IS NOT NULL AND library_id IS NOT NULL)
    )
);

INSERT INTO native_tv_devices_rebuilt (
    token_digest, code_digest, user_id, browser_session, library_id, expires_at,
    display_name, last_seen_at, network_hint, shared_household_id, device_kind
)
SELECT
    token_digest, code_digest, user_id, browser_session, library_id, expires_at,
    display_name, last_seen_at, network_hint, shared_household_id, device_kind
FROM native_tv_devices;

DROP TABLE native_tv_devices;
ALTER TABLE native_tv_devices_rebuilt RENAME TO native_tv_devices;

CREATE INDEX native_tv_devices_owner ON native_tv_devices(user_id, expires_at);
CREATE INDEX native_tv_devices_household ON native_tv_devices(shared_household_id, expires_at)
    WHERE shared_household_id IS NOT NULL;

CREATE TRIGGER native_tv_device_hide_on_member_revoke
AFTER UPDATE OF state ON household_memberships
WHEN OLD.state='active' AND NEW.state='revoked'
BEGIN
    UPDATE native_tv_devices SET shared_household_id=NULL
        WHERE shared_household_id=OLD.library_id AND user_id=OLD.user_id;
END;

CREATE TRIGGER native_tv_device_hide_on_member_delete
AFTER DELETE ON household_memberships
BEGIN
    UPDATE native_tv_devices SET shared_household_id=NULL
        WHERE shared_household_id=OLD.library_id AND user_id=OLD.user_id;
END;
