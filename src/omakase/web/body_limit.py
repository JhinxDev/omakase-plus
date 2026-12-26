"""Refuse oversized request bodies, whether or not the sender says how big they are.

Routes collect a body in memory (file parts go to disk), so an unlimited body lets a
visitor without an account fill either one. Every request gets a small limit. The
server names the few paths that really take more.

This is a plain ASGI middleware: it looks at the declared length before anything is
read, then counts the bytes as they arrive. Responses pass through untouched, so
streaming and range responses behave as before.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

# Plenty for every form and JSON call, including 12,000 characters of taste notes.
DEFAULT_MAX_BODY_BYTES = 1024 * 1024
_TOO_LARGE = "That request is too large."


def _json_error(request: Request, status_code: int, detail: str) -> Response:
    return JSONResponse(
        {"detail": detail}, status_code=status_code, headers={"Cache-Control": "no-store"}
    )


class _BodyTooLarge(HTTPException):
    """An HTTPException, so FastAPI passes it on instead of calling the body unreadable."""


class BodyLimitMiddleware:
    def __init__(
        self,
        app,
        *,
        max_bytes: int = DEFAULT_MAX_BODY_BYTES,
        path_limits: Mapping[str, tuple[int, str]] | None = None,
        respond: Callable[[Request, int, str], Response] = _json_error,
    ):
        self.app = app
        self.max_bytes = max_bytes
        self.path_limits = dict(path_limits or {})
        self.respond = respond

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"].removeprefix(scope.get("root_path", ""))
        max_bytes, detail = self.path_limits.get(path, (self.max_bytes, _TOO_LARGE))

        async def refuse(status_code: int, message: str):
            await self.respond(Request(scope), status_code, message)(scope, receive, send)

        declared = next(
            (value for name, value in scope["headers"] if name == b"content-length"), None
        )
        if declared is not None:
            if not declared.isdigit():
                await refuse(400, "Invalid request length.")
                return
            if int(declared) > max_bytes:
                await refuse(413, detail)
                return

        received = 0
        too_large = started = False

        async def counted_receive():
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    too_large = True
                    raise _BodyTooLarge(413, detail)
            return message

        async def guarded_send(message):
            nonlocal started
            # Whatever a route made of the failed read, the answer is "too large".
            if too_large and not started:
                return
            started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except _BodyTooLarge:
            if started:
                raise
        if too_large and not started:
            await refuse(413, detail)
