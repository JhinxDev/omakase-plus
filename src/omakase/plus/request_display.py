"""Product-grade display labels, tones, summaries, and category grouping for requests."""

from __future__ import annotations

CATEGORIES = ("active", "attention", "history")


def decorate_display(model, *, local_mode: bool = False, waiting: str = ""):
    """Attach clean product-grade labels, tones, summaries, and TV episode progress bars.

    ``waiting`` is why nothing can happen to an open request right now, if anything is.
    """
    if not isinstance(model, dict):
        return model
    kind = model.get("kind")
    state = model.get("state")
    category = model.get("category")
    status_label = str(model.get("status_label") or "")
    detail = str(model.get("detail") or "")
    resolved = bool(model.get("resolved"))
    removed = bool(model.get("removed"))
    tv_provider = model.get("tv_provider") or {}
    snap = tv_provider.get("snapshot") or {}
    is_local_tv = kind == "tv" and (
        snap.get("library_name") == "Local storage"
        or model.get("library_source") == "local_storage"
    )
    if is_local_tv and status_label in {
        "Riven is checking",
        "Waiting for Riven",
        "Received by Riven",
        "Queued in Riven",
        "Sending to Riven",
    }:
        status_label = "Checking local storage"
        model["status_label"] = status_label
        model["label"] = status_label
    if is_local_tv and detail in {
        "See the latest episode progress from Riven.",
        "Riven accepted this request. Check status for episode progress.",
        "This request is saved and waiting to be sent to Riven.",
    }:
        detail = "See the latest episode progress on local storage."
        model["detail"] = detail
    expected = int(snap.get("expected") or 0) if kind == "tv" else 0
    existing_progress = model.get("progress") if isinstance(model.get("progress"), dict) else None
    progress = existing_progress if kind == "anime" else None
    if expected > 0:
        ready = min(expected, max(0, int(snap.get("ready") or 0)))
        percent = min(100, round(ready * 100 / expected))
        progress = {"ready": ready, "expected": expected, "percent": percent}

    transfer = model.get("fallback_transfer") or {}
    transfer_state = str(transfer.get("state") or "")
    search = model.get("fallback_search") or {}

    if removed:
        display_tone = "muted"
    elif resolved or (progress and progress["ready"] >= progress["expected"] > 0):
        display_tone = "ready"
    elif category == "attention" or (
        kind == "movie" and transfer_state in {"exhausted", "download_failed"}
    ):
        display_tone = "attention"
        if kind == "movie" and transfer_state in {"exhausted", "download_failed"}:
            model["category"] = "attention"
            model["state"] = "needs_attention"
            model["can_retry"] = True
    elif transfer_state in {"submitting", "submitted", "selecting", "selected", "downloaded"} or (
        progress and progress["ready"] > 0
    ):
        display_tone = "progress"
    else:
        display_tone = "searching"

    if removed:
        display_label = "Removing" if status_label == "Removing" else "Removed"
    elif resolved:
        if kind == "tv":
            display_label = "Ready to Watch"
        elif state == "ready":
            display_label = "Ready to Play"
        else:
            display_label = "In your library"
    elif category == "attention" or (
        kind == "movie" and transfer_state in {"exhausted", "download_failed"}
    ):
        display_label = "Needs attention"
    elif transfer_state in {"submitting", "submitted", "selecting", "selected"}:
        display_label = "Downloading"
    elif transfer_state == "downloaded":
        display_label = "Preparing library"
    elif progress and progress["ready"] > 0:
        display_label = f"{progress['ready']} / {progress['expected']} Ready"
    elif status_label in {
        "Received by Riven",
        "Request saved",
        "Awaiting confirmation",
        "Queued",
        "Queued in Riven",
        "Sending to Riven",
        "Looking for episodes",
        "Checking releases",
        "Waiting for Riven",
    }:
        display_label = "Searching" if search.get("checked_at") else "Queued"
    elif status_label == "Preparing":
        display_label = "Preparing"
    else:
        display_label = status_label

    if removed:
        display_detail = detail
    elif kind == "tv" and progress:
        if progress["ready"] >= progress["expected"] > 0:
            display_detail = f"All {progress['expected']} episodes are ready to watch."
        elif progress["ready"] > 0:
            missing_eps = progress["expected"] - progress["ready"]
            display_detail = (
                f"{progress['ready']} of {progress['expected']} episodes ready · "
                f"{missing_eps} missing on local storage."
                if local_mode
                else f"{progress['ready']} of {progress['expected']} episodes ready to watch."
            )
        else:
            display_detail = "Searching configured sources for season packs and episodes."
    elif kind == "tv":
        if resolved:
            display_detail = "Ready in your TV library."
        elif category == "attention":
            display_detail = "No matching episodes confirmed yet. Check status or open details."
        elif detail == "Saved for review.":
            display_detail = detail
        else:
            display_detail = "Queued to find and prepare episodes for your library."
    elif kind == "movie":
        if resolved:
            display_detail = detail
        elif transfer_state in {"submitting", "submitted", "selecting", "selected"}:
            display_detail = "Matching copy found and transferring to your cloud library."
        elif transfer_state == "downloaded":
            display_detail = "Downloaded to cloud storage and preparing for playback."
        elif transfer_state in {"exhausted", "download_failed"}:
            elig = int(search.get("eligible") or 0)
            if elig > 0:
                noun = "release" if elig == 1 else "releases"
                display_detail = f"{elig} matching {noun} found, but transfers did not complete."
            else:
                display_detail = "Eligible releases were tried, but transfers did not complete."
        elif category == "attention":
            display_detail = (
                "No matching release confirmed yet. Try checking status or opening details."
            )
        elif int(search.get("eligible") or 0) > 0:
            elig = int(search["eligible"])
            noun = "release" if elig == 1 else "releases"
            if transfer_state in {
                "file_mismatch",
                "stalled",
                "provider_restricted",
                "provider_failed",
                "provider_missing",
            }:
                display_detail = f"{elig} matching {noun} found; checking alternatives."
            else:
                display_detail = f"{elig} matching {noun} found. Queuing cloud transfer."
        elif status_label in {
            "Received by Riven",
            "Request saved",
            "Awaiting confirmation",
            "Requested",
        }:
            display_detail = "Searching configured sources for a clean matching copy."
        else:
            display_detail = detail
    else:
        display_detail = detail

    display_subline = ""
    if removed:
        pass  # what was searched or downloading before the removal says nothing now
    elif transfer_state in {"submitting", "submitted", "selecting", "selected", "downloaded"}:
        display_subline = "Cloud transfer active"
    elif transfer_state in {
        "file_mismatch",
        "stalled",
        "provider_restricted",
        "provider_failed",
        "provider_missing",
    }:
        display_subline = {
            "file_mismatch": "Release file layout could not be matched; checking alternatives",
            "stalled": "Transfer stalled; checking alternatives",
            "provider_restricted": "Previous source restricted; checking alternatives",
            "provider_failed": "Previous transfer failed; checking alternatives",
            "provider_missing": "Previous transfer missing; checking alternatives",
        }[transfer_state]
    elif search and search.get("outcome") in {"complete", "partial"} and not resolved:
        found = int(search.get("found") or 0)
        elig = int(search.get("eligible") or 0)
        if elig > 0:
            display_subline = (
                f"Sources checked · {elig} {'match' if elig == 1 else 'matches'} eligible"
            )
        elif found > 0:
            display_subline = "Sources checked · Trying broader fallback tiers"

    if (
        local_mode
        and kind == "movie"
        and not resolved
        and transfer_state
        in {
            "submitting",
            "submitted",
            "selecting",
            "selected",
            "downloaded",
            "account_changed",
        }
    ):
        display_tone = "attention"
        display_label = "Needs Radarr search"
        display_detail = (
            "Previous cloud transfer is not on local storage. "
            "Retry with Radarr or delete this request."
        )
        display_subline = "Not queued in Radarr"
        model["category"] = "attention"
        model["state"] = "needs_attention"
        model["can_retry"] = True

    if (
        local_mode
        and kind == "tv"
        and not resolved
        and progress
        and 0 < progress["ready"] < progress["expected"]
        and not transfer_state
    ):
        display_subline = "Check Sonarr queue or retry search for missing episodes"

    if waiting and not resolved and not removed:
        display_tone, display_label, display_subline = "attention", "Waiting", ""
        display_detail = waiting
        model.update(
            label=display_label,
            status_label=display_label,
            detail=waiting,
            next_action=None,
            can_check=False,
            can_retry=False,
            paused=True,
        )

    model["progress"] = progress
    model["display_tone"] = display_tone
    model["display_label"] = display_label
    model["display_detail"] = display_detail
    model["display_subline"] = display_subline
    return model


def group(models):
    """Group model instances into the three dashboard categories."""
    grouped = {category: [] for category in CATEGORIES}
    for model in models:
        if model is None:
            continue
        grouped.setdefault(model["category"], []).append(model)
    for category in CATEGORIES:
        grouped[category].sort(
            key=lambda model: (
                model.get("last_confirmed_at") or "",
                model.get("title") or "",
            ),
            reverse=True,
        )
    return {
        "categories": [
            {
                "key": category,
                "title": {"active": "Active", "attention": "Needs attention", "history": "History"}[
                    category
                ],
                "requests": grouped[category],
            }
            for category in CATEGORIES
        ],
        "counts": {category: len(grouped[category]) for category in CATEGORIES},
    }


def empty_reason(model):
    """True when a stopped request has no verified reason to show."""
    return bool(model.get("stopped_at")) and bool(model.get("unknown_reason"))
