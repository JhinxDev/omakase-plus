"""Package Receipts routes: inspect torrent/file provenance and trigger 1-click re-downloads."""

from __future__ import annotations

import json
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from omakase.plus import connections, package_receipts
from omakase.plus.deps import get_db
from omakase.plus.master_key import require_readable_connections
from omakase.plus.middleware import require_user
from omakase.plus.request_limits import bounded_form_route
from omakase.plus.web_security import csrf_token, require_csrf

_HEADERS = {"Cache-Control": "private, no-store", "Vary": "Cookie"}


def create_receipts_router(templates, context_factory=None) -> APIRouter:
    router = APIRouter(route_class=bounded_form_route(4096, "Receipt request is too large"))

    @router.get("/receipts", response_class=HTMLResponse)
    async def receipts_page(
        request: Request,
        domain: str = Query("all", max_length=24),
        status: str = Query("all", max_length=24),
        q: str = Query("", max_length=120),
        notice: str = Query("", max_length=240),
        error: str = Query("", max_length=240),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        items = package_receipts.list_receipts(db, user.id, domain=domain, status=status, query=q)
        total_bytes = sum(int(item["total_bytes"] or 0) for item in items)
        ctx = (
            context_factory(request, user, active_page="receipts")
            if context_factory
            else {"email": user.email, "active_page": "receipts", "csrf_token": csrf_token(request)}
        )
        return templates.TemplateResponse(
            request,
            "receipts.html",
            {
                **ctx,
                "receipts": items,
                "domain_filter": domain,
                "status_filter": status,
                "query": q,
                "total_size_label": package_receipts._format_size(total_bytes),
                "active_count": sum(1 for item in items if item["status"] == "active"),
                "deleted_count": sum(1 for item in items if item["status"] == "deleted"),
                "redownloading_count": sum(
                    1 for item in items if item["status"] == "redownloading"
                ),
                "notice": notice,
                "error": error,
                "prowlarr_configured": bool(connections._read(db, user.id, "prowlarr_url")),
            },
            headers=_HEADERS,
        )

    @router.post("/receipts/{receipt_id}/redownload")
    async def redownload_receipt_action(
        request: Request,
        receipt_id: int,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        receipt = package_receipts.get_receipt(db, user.id, receipt_id)
        if receipt is None:
            raise HTTPException(404, "Package receipt not found", headers=_HEADERS)
        require_readable_connections(db, user.id)
        qbit = connections.qbittorrent_provider_for_user(db, user.id)
        arr = None
        if receipt["domain"] == "movie":
            arr = connections.radarr_client_for_user(db, user.id)
        elif receipt["domain"] == "tv":
            arr = connections.sonarr_client_for_user(db, user.id)
        try:
            updated = await package_receipts.redownload_receipt(
                db, user.id, receipt_id, qbit=qbit, arr_client=arr
            )
        except Exception as exc:
            return RedirectResponse(
                f"/plus/receipts?error={quote(str(exc), safe='')}",
                status_code=303,
                headers=_HEADERS,
            )
        finally:
            if qbit is not None and hasattr(qbit, "close"):
                await qbit.close()
        return RedirectResponse(
            f"/plus/receipts?notice={quote('Queued re-download for ' + updated['title'], safe='')}",
            status_code=303,
            headers=_HEADERS,
        )

    @router.get("/receipts/{receipt_id}/export")
    async def export_receipt(receipt_id: int, user=Depends(require_user), db=Depends(get_db)):
        receipt = package_receipts.get_receipt(db, user.id, receipt_id)
        if receipt is None:
            raise HTTPException(404, "Package receipt not found", headers=_HEADERS)
        slug = package_receipts._slug(receipt["title"])
        body = (json.dumps(receipt, indent=2) + "\n").encode("utf-8")
        return Response(
            body,
            media_type="application/json",
            headers=_HEADERS
            | {"Content-Disposition": f'attachment; filename="receipt-{slug}-{receipt_id}.json"'},
        )

    return router
