# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional redirects for public record landing pages."""

import re
from urllib.parse import urlsplit

from flask import current_app, has_request_context, redirect, request
from werkzeug.exceptions import HTTPException

FIELD = "zenodo:redirect_url"


def allowed_domain(host):
    """Check the publisher's hostname locally without resolving it."""
    if not host.isascii() or len(host) > 253:
        return False
    labels = host.split(".")
    if len(labels) < 2 or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1]):
        return False
    if not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in labels
    ):
        return False

    blocked = {"localhost", "local", "internal", "home.arpa", "doi.org"}
    blocked.update(
        domain.lower().rstrip(".")
        for domain in current_app.config.get("RDM_RELATED_REDIRECT_BLOCKED_DOMAINS", [])
        if domain
    )
    site = urlsplit(current_app.config.get("SITE_UI_URL") or "").hostname
    if site:
        blocked.add(site.rstrip("."))
    return not any(host == domain or host.endswith("." + domain) for domain in blocked)


def destination(record):
    """Recheck the exact authority and related work even after publication."""
    url = record.get("custom_fields", {}).get(FIELD)
    if not isinstance(url, str) or not url.startswith("https://"):
        return
    if len(url) > 2048 or "\\" in url or any(
        c.isspace() or not c.isprintable() for c in url
    ):
        return
    try:
        authority = urlsplit(url).netloc
        if not authority.isascii():
            return
        host = authority.lower()
    except ValueError:
        return
    if not allowed_domain(host):
        return
    for item in record.get("metadata", {}).get("related_identifiers", []):
        if item.get("scheme") == "url" and item.get("identifier") == url:
            return url


def redirect_landing_page(record):
    """Short-circuit the UI read after permission checks, before loading files."""
    if (
        not has_request_context()
        or request.endpoint != "invenio_app_rdm_records.record_detail"
        or request.method not in ("GET", "HEAD")
        or request.args
        or request.view_args.get("pid_value") != record.pid.pid_value
        or record.get("access", {}).get("record") != "public"
        or record.deletion_status.is_deleted
    ):
        return
    url = destination(record)
    if url and urlsplit(url).netloc.lower() != request.host.lower().split(":")[0]:
        response = redirect(url, code=302)
        response.cache_control.no_store = True
        response.headers["Referrer-Policy"] = "no-referrer"
        raise HTTPException(response=response)
