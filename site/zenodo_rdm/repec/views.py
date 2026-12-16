# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc HTTP directory browsing and ReDIF file serving views.

Implements RePEc's simulated HTTP directory browsing convention
(https://ideas.repec.org/t/httpserver.html) on top of pre-generated ``.redif``
objects stored in the RePEc storage bucket.
"""

from __future__ import annotations

import re

from flask import Blueprint, Response, abort, current_app, request
from invenio_db import db
from invenio_files_rest.models import ObjectVersion, as_bucket
from markupsafe import escape

REDIF_FILENAME_RE = re.compile(r"^[a-z0-9_-]+\.redif$")


def _get_bucket():
    """Return the configured RePEc bucket, or None if not yet initialized."""
    bucket_uuid = current_app.config["REPEC_BUCKET_UUID"]
    return as_bucket(bucket_uuid)


def _get_archive_cfg(archive_code):
    """Look up a configured RePEc archive or abort 404."""
    archives = current_app.config.get("REPEC_ARCHIVES") or {}
    cfg = archives.get(archive_code)
    if not cfg:
        abort(404)
    return cfg


def _get_series_cfg(archive_code, series_code):
    """Look up a configured RePEc series or abort 404."""
    archive_cfg = _get_archive_cfg(archive_code)
    series_cfg = (archive_cfg.get("series") or {}).get(series_code)
    if not series_cfg:
        abort(404)
    return series_cfg


def _render_directory_listing(title, entries):
    """Render a minimal HTML directory listing compatible with RePEc crawlers."""
    safe_title = escape(title)
    items = "\n".join(
        f'<li><a href="{escape(entry)}">{escape(entry)}</a></li>' for entry in entries
    )
    html_body = (
        "<!DOCTYPE html>\n"
        "<html>\n"
        f'<head><meta charset="utf-8"><title>{safe_title}</title></head>\n'
        "<body>\n"
        f"<h1>{safe_title}</h1>\n"
        "<ul>\n"
        f"{items}\n"
        "</ul>\n"
        "</body>\n"
        "</html>\n"
    )
    response = Response(html_body, mimetype="text/html; charset=utf-8")
    response.cache_control.public = True
    response.cache_control.max_age = current_app.config["REPEC_CACHE_MAX_AGE"]
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _serve_redif_object(key):
    """Serve a single ``.redif`` ObjectVersion directly as UTF-8 plain text."""
    bucket = _get_bucket()
    if bucket is None:
        abort(404)
    ov = ObjectVersion.get(bucket, key)
    if ov is None:
        abort(404)

    checksum = ov.file.checksum
    etag = checksum.split(":", 1)[1] if checksum and ":" in checksum else checksum
    size = ov.file.size
    last_modified = ov.updated
    max_age = current_app.config["REPEC_CACHE_MAX_AGE"]

    # Satisfy HEAD and conditional GET requests from DB metadata without
    # opening the underlying storage backend.
    if request.method == "HEAD" or (
        etag and request.if_none_match and etag in request.if_none_match
    ):
        response = Response(b"", mimetype="text/plain; charset=utf-8")
        if etag:
            response.set_etag(etag)
        if last_modified:
            response.last_modified = last_modified
        response.content_length = size
        response.cache_control.public = True
        response.cache_control.max_age = max_age
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response.make_conditional(request)

    storage = ov.file.storage()
    session = db.session()
    if not session.in_nested_transaction():
        session.rollback()

    with storage.open() as stream:
        payload = stream.read()

    response = Response(payload, mimetype="text/plain; charset=utf-8")
    if etag:
        response.set_etag(etag)
    if last_modified:
        response.last_modified = last_modified
    response.cache_control.public = True
    response.cache_control.max_age = max_age
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response.make_conditional(request)


def list_archives():
    """Serve simulated directory listing of configured, exported RePEc archives."""
    archives = current_app.config.get("REPEC_ARCHIVES") or {}
    if not archives:
        abort(404)
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    existing_keys = {ov.key for ov in ObjectVersion.get_by_bucket(bucket).all()}
    entries = [
        f"{code}/"
        for code in sorted(archives)
        if f"{code}/{code}arch.redif" in existing_keys
    ]
    if not entries:
        abort(404)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _render_directory_listing(f"Index of {prefix}/", entries)


def list_archive(archive_code):
    """Serve simulated directory listing for a single RePEc archive."""
    archive_cfg = _get_archive_cfg(archive_code)
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    existing_keys = {ov.key for ov in ObjectVersion.get_by_bucket(bucket).all()}
    arch_file = f"{archive_code}arch.redif"
    seri_file = f"{archive_code}seri.redif"
    if f"{archive_code}/{arch_file}" not in existing_keys:
        abort(404)

    entries = [arch_file]
    if f"{archive_code}/{seri_file}" in existing_keys:
        entries.append(seri_file)
    for series_code in sorted(archive_cfg.get("series") or {}):
        entries.append(f"{series_code}/")

    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _render_directory_listing(f"Index of {prefix}/{archive_code}/", entries)


def get_archive_file(archive_code, filename):
    """Serve an archive-level ``.redif`` file (``xxxarch.redif`` / ``xxxseri.redif``)."""
    _get_archive_cfg(archive_code)
    if not REDIF_FILENAME_RE.match(filename):
        abort(404)
    allowed = {f"{archive_code}arch.redif", f"{archive_code}seri.redif"}
    if filename not in allowed:
        abort(404)
    return _serve_redif_object(f"{archive_code}/{filename}")


def list_series(archive_code, series_code):
    """Serve simulated directory listing of ``.redif`` files for a series."""
    _get_series_cfg(archive_code, series_code)
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    series_prefix = f"{archive_code}/{series_code}/"
    all_keys = [ov.key for ov in ObjectVersion.get_by_bucket(bucket).all()]
    if f"{archive_code}/{archive_code}arch.redif" not in all_keys:
        abort(404)

    entries = sorted(
        key[len(series_prefix) :]
        for key in all_keys
        if key.startswith(series_prefix)
        and "/" not in key[len(series_prefix) :]
        and REDIF_FILENAME_RE.match(key[len(series_prefix) :])
    )
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _render_directory_listing(
        f"Index of {prefix}/{archive_code}/{series_code}/", entries
    )


def get_series_file(archive_code, series_code, filename):
    """Serve a series-level ``.redif`` file."""
    _get_series_cfg(archive_code, series_code)
    if not REDIF_FILENAME_RE.match(filename):
        abort(404)
    return _serve_redif_object(f"{archive_code}/{series_code}/{filename}")


def create_blueprint(app):
    """Create and configure the RePEc blueprint."""
    url_prefix = "/" + app.config.get("REPEC_URL_PREFIX", "/RePEc").strip("/")
    blueprint = Blueprint(
        "zenodo_repec",
        __name__,
        url_prefix=url_prefix,
    )
    blueprint.add_url_rule("/", view_func=list_archives, methods=["GET", "HEAD"])
    blueprint.add_url_rule(
        "/<string:archive_code>/",
        view_func=list_archive,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        "/<string:archive_code>/<string:filename>",
        view_func=get_archive_file,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        "/<string:archive_code>/<string:series_code>/",
        view_func=list_series,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        "/<string:archive_code>/<string:series_code>/<string:filename>",
        view_func=get_series_file,
        methods=["GET", "HEAD"],
    )
    return blueprint
