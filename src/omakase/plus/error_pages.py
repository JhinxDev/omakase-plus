"""Show people the normal error page, and keep JSON for programs.

A browser asks for ``text/html`` when a person follows a link or sends a form. The
page's own scripts, the native apps and other API callers do not, so they keep the
machine readable answer they already understand.
"""

from __future__ import annotations

import re

from fastapi import FastAPI, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from starlette.exceptions import HTTPException

from omakase.plus.web_security import plus_content_security_policy

_PAGES = {
    400: ("That didn't work", "The request could not be read. Go back and try again."),
    401: ("Sign in again", "Your sign-in has ended. Sign in and try again."),
    403: ("That was not allowed", "Go back, reload the page and try again."),
    404: ("Page not found", "There is nothing at this address."),
    405: ("That didn't work", "This address does not take that kind of request."),
    409: ("That changed in the meantime", "Go back, reload the page and try again."),
    413: ("That is too large", "Send something smaller and try again."),
    422: ("Check what you entered", "Something was missing or not valid. Go back and try again."),
    429: ("Too many tries", "Wait a minute and try again."),
    503: ("Not available right now", "Wait a moment and try again."),
}
_FALLBACK = ("Something went wrong", "Go back and try again in a moment.")
# Internal codes and bare status names say nothing to a person.
_NOT_A_MESSAGE = re.compile(
    r"[A-Z0-9_]+|Not Found|Method Not Allowed|Authentication required|Invalid CSRF token"
)


def wants_page(request: Request) -> bool:
    path = request.url.path
    return (
        path.startswith("/plus/")
        and not path.startswith(("/plus/api/", "/plus/static/"))
        and "text/html" in request.headers.get("accept", "").lower()
    )


def _page(request: Request, status_code: int, detail, headers=None) -> Response:
    from omakase.plus.routes import templates

    title, message = _PAGES.get(status_code, _FALLBACK)
    if isinstance(detail, str) and detail and not _NOT_A_MESSAGE.fullmatch(detail):
        message = detail
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            # The page reads 503 as "the master key is the problem", which this is not.
            "status_code": 500 if status_code == 503 else status_code,
            "error_code": str(status_code),
            "title": title,
            "message": message,
            "signed_in": status_code != 401 and bool(request.cookies.get("omakase_session")),
        },
        status_code=status_code,
        headers={**(headers or {}), "Cache-Control": "private, no-store"},
    )


def error_response(request: Request, status_code: int, detail: str) -> Response:
    """For code that answers outside the routes, such as the request size limit."""
    if wants_page(request):
        return _page(request, status_code, detail)
    return JSONResponse(
        {"detail": detail}, status_code=status_code, headers={"Cache-Control": "no-store"}
    )


async def _http_error(request: Request, error: HTTPException) -> Response:
    if error.status_code >= 400 and wants_page(request):
        return _page(request, error.status_code, error.detail, error.headers)
    return await http_exception_handler(request, error)


async def _invalid_request(request: Request, error: RequestValidationError) -> Response:
    if wants_page(request):
        return _page(request, 422, None)
    return await request_validation_exception_handler(request, error)


async def _crash(request: Request, error: Exception) -> Response:
    """The server still logs the error: Starlette raises it again after this answer."""
    if not wants_page(request):
        return PlainTextResponse("Internal Server Error", status_code=500)
    # This answer is made outside the app's middleware, so it brings its own headers.
    return _page(
        request,
        500,
        None,
        {
            "Content-Security-Policy": plus_content_security_policy(),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "X-Frame-Options": "DENY",
        },
    )


def install_error_pages(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(Exception, _crash)
