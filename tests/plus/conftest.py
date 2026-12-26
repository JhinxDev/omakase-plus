"""Keep ordinary route fixtures offline; synopsis transport has its own mocked tests."""

import pytest


@pytest.fixture(autouse=True)
def cached_title_synopses_only(monkeypatch):
    from omakase.plus import routes
    from omakase.plus.anime_synopsis import cached_synopsis

    async def fixture_synopsis(db, *, user_id, anilist_id):
        return cached_synopsis(db, anilist_id)

    monkeypatch.setattr(routes, "ensure_anime_synopsis", fixture_synopsis)


@pytest.fixture(autouse=True)
def fresh_master_key(monkeypatch):
    """The app keeps its key for the whole process, so no test may inherit another one's key."""
    from omakase.plus import secrets

    monkeypatch.setattr(secrets, "_KEY", None)


@pytest.fixture(autouse=True)
def no_real_anilist(monkeypatch):
    """Saving a user name asks AniList. Without a transport of its own, a test gets no answer."""
    from omakase.plus import setup_status

    pin = setup_status.pin_destination

    async def pinned(url, *, transport=None, **options):
        if transport is None and url == setup_status._ANILIST_ENDPOINT:
            raise setup_status.OutboundError("offline in tests")
        return await pin(url, transport=transport, **options)

    monkeypatch.setattr(setup_status, "pin_destination", pinned)


@pytest.fixture(autouse=True)
def fresh_signup_limit():
    """Every test client has one address, so start each test with no sign-up attempts."""
    from omakase.plus.routes import _signup_attempts

    _signup_attempts.clear()
