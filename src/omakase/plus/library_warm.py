"""Read the local media folder in a thread before a page needs it.

``local_library`` keeps its folder listing for a short time and reads the disk
again on the first call after that. Pages make that call from the event loop, so
with one server worker a large folder made everyone wait. Refreshing the listing
here first means the page finds it ready.
"""

from __future__ import annotations

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from omakase.plus import local_library

_LOG = logging.getLogger(__name__)
# Looking up any well-formed address refreshes an expired listing.
_PROBE = "local://v1/" + "0" * 64


# These never show the library, so they do not wait for the disk either.
_WITHOUT_LIBRARY = ("/plus/static/", "/plus/health", "/plus/login", "/plus/signup", "/plus/logout")


def _may_read_library(path: str) -> bool:
    return path.startswith("/plus/") and not path.startswith(_WITHOUT_LIBRARY)


class LocalLibraryWarmMiddleware:
    """Keep the folder listing fresh without blocking other requests."""

    def __init__(self, app):
        self.app = app
        # One reader at a time. Others wait here without holding a thread.
        self._lock = asyncio.Lock()

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] == "http"
            and _may_read_library(scope["path"])
            and local_library.library_root() is not None
        ):
            async with self._lock:
                try:
                    await run_in_threadpool(local_library.resolve_local_uri, _PROBE)
                except Exception as error:
                    # The page reports its own trouble with the folder.
                    _LOG.warning("Could not read the media folder: %s", type(error).__name__)
        await self.app(scope, receive, send)
