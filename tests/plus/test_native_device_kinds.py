"""Android TV and Android phones pair like the Apple apps.

The `system` fixture is imported from the module that defines it so pytest can
resolve it here; Ruff sees that as an unused redefinition, hence the file-level noqa.
"""

# ruff: noqa: F401, F811

import re
import shutil
import sqlite3

import pytest
from starlette.testclient import TestClient

from omakase.plus import db as manager
from omakase.plus import households
from omakase.plus import native_tv_devices as devices
from omakase.plus.auth import create_session, delete_session
from omakase.plus.web_playback_catalog import personal_scope
from tests.plus.test_native_tv_test import (
    DEVICES_PAGE,
    LIBRARY_API,
    ORIGIN,
    browser,
    system,
)

KINDS = {
    "apple-tv": ("Apple TV", "linked"),
    "iphone": ("iPhone", "iphone_linked"),
    "android-tv": ("Android TV", "android_tv_linked"),
    "android-phone": ("Android phone", "android_phone_linked"),
}


def test_the_new_kinds_migration_keeps_every_paired_device(tmp_path, monkeypatch):
    earlier = tmp_path / "earlier"
    earlier.mkdir()
    current = manager._MIGRATIONS_DIR
    for source in current.glob("*.sql"):
        if int(source.name.split("-", 1)[0]) <= 80:
            shutil.copy2(source, earlier / source.name)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    monkeypatch.setattr(manager, "_MIGRATIONS_DIR", earlier)
    manager.run_migrations(conn)
    for actor in (1, 2):
        conn.execute(
            "INSERT INTO users(id,email,password_hash) VALUES(?,?,'synthetic')",
            (actor, f"{actor}@example.invalid"),
        )
    conn.commit()
    session = create_session(conn, 2)
    household = households.create_household(conn, user_id=1, name="Home")
    owner = households.resolve_scope(conn, viewer_id=1, library_id=household)
    households.accept_invite(
        conn, viewer_id=2, token=households.create_invite(conn, owner)["token"]
    )
    library = personal_scope(conn, 2).library_id
    linked = (None, 2, session, library, 2_000_000_000)
    pending = (None, None, None, 2_000_000_000)
    seen = (1_900_000_000, "93.184.216.0/24", household)
    conn.executemany(
        """INSERT INTO native_tv_devices(
               token_digest,code_digest,user_id,browser_session,library_id,expires_at,
               display_name,last_seen_at,network_hint,shared_household_id,device_kind
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        [
            ("a" * 64, *linked, "Den", *seen, "apple-tv"),
            ("b" * 64, *linked, "Pocket", *seen, "iphone"),
            ("c" * 64, "d" * 64, *pending, "Apple TV", *seen, "apple-tv"),
            ("e" * 64, "f" * 64, *pending, "iPhone", *seen, "iphone"),
        ],
    )
    conn.commit()

    def snapshot():
        return {
            "rows": [
                dict(row)
                for row in conn.execute("SELECT * FROM native_tv_devices ORDER BY token_digest")
            ],
            "columns": [tuple(row) for row in conn.execute("PRAGMA table_info(native_tv_devices)")],
            "references": sorted(
                tuple(row)[2:] for row in conn.execute("PRAGMA foreign_key_list(native_tv_devices)")
            ),
            "indexes and triggers": sorted(
                (row["name"], row["sql"])
                for row in conn.execute(
                    """SELECT name,sql FROM sqlite_master
                       WHERE type IN ('index','trigger') AND sql IS NOT NULL
                         AND (tbl_name='native_tv_devices' OR name LIKE 'native_tv_device%')"""
                )
            ),
        }

    before = snapshot()
    assert len(before["rows"]) == 4 and len(before["indexes and triggers"]) == 4
    monkeypatch.setattr(manager, "_MIGRATIONS_DIR", current)
    manager.run_migrations(conn)
    manager.run_migrations(conn)
    assert snapshot() == before
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    insert = """INSERT INTO native_tv_devices(token_digest,code_digest,expires_at,device_kind)
                VALUES(?,?,2000000000,?)"""
    for index, kind in enumerate(("android-tv", "android-phone")):
        conn.execute(insert, (str(index) * 64, str(index + 2) * 64, kind))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("8" * 64, "9" * 64, "browser"))
    # The rebuilt table still follows a member who leaves and a session that ends.
    owner = households.resolve_scope(conn, viewer_id=1, library_id=household)
    households.leave_or_revoke(conn, owner, member_id=2)
    assert not conn.execute(
        "SELECT 1 FROM native_tv_devices WHERE user_id=2 AND shared_household_id IS NOT NULL"
    ).fetchone()
    delete_session(conn, session)
    assert not conn.execute("SELECT 1 FROM native_tv_devices WHERE user_id=2").fetchone()
    conn.close()


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_pairs_lists_and_renames(system, monkeypatch, kind):
    app, db, sessions, _ = system
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    label, result = KINDS[kind]
    owner, csrf = browser(app, sessions[1])
    native = TestClient(app, base_url=ORIGIN)
    pairing = native.post(LIBRARY_API + "/device", params={"kind": kind}).json()
    approved = owner.post(
        DEVICES_PAGE,
        data={"csrf_token": csrf, "action": "approve", "device_code": pairing["user_code"]},
        follow_redirects=False,
    )
    assert approved.cookies["omakase_device_result"] == result
    page = owner.get(DEVICES_PAGE).text
    assert f"{label} connected. Your library opens" in page
    assert f"<b>{label}</b>" in page
    phone = kind in {"iphone", "android-phone"}
    assert ('x="7" y="3"' in page) is phone and ('x="3" y="4.5"' in page) is not phone
    android = kind.startswith("android")
    assert ("on your TVs and phones." in page) is android
    assert ("on Apple TV and iPhone." in page) is not android

    native.headers["Authorization"] = "Bearer " + pairing["device_token"]
    assert native.get(LIBRARY_API + "/device").status_code == 200
    assert native.get(LIBRARY_API + "/profile").status_code == 200
    assert db.execute("SELECT device_kind FROM native_tv_devices").fetchone()[0] == kind

    reference = re.search(r'name="device_reference" value="([a-f0-9]{32})"', page)[1]
    rename = {"csrf_token": csrf, "action": "rename", "device_reference": reference}
    for name, shown in (("Bedroom", "Bedroom"), ("", label)):
        renamed = owner.post(DEVICES_PAGE, data=rename | {"device_name": name})
        assert "Device name updated." in renamed.text and f"<b>{shown}</b>" in renamed.text
    assert not devices.rename(
        db, 2, db.execute("SELECT token_digest FROM native_tv_devices").fetchone()[0], "Peer"
    )
