# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc HTTP directory browsing, ReDIF file serving, and Settings UI.

Implements RePEc's simulated HTTP directory browsing convention
(https://ideas.repec.org/t/httpserver.html) for both admin-configured
``REPEC_ARCHIVES`` (under ``/RePEc/<code>/``) and self-service opted-in
communities (under ``/communities/<slug>/RePEc/<code>/``), plus a Community
Settings UI tab at ``/communities/<slug>/settings/repec``.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from flask import Blueprint, Response, abort, current_app, g, request
from flask_wtf.csrf import generate_csrf, validate_csrf
from invenio_communities.errors import CommunityDeletedError
from invenio_communities.proxies import current_communities
from invenio_communities.views.communities import (
    PRIVATE_PERMISSIONS,
    render_community_theme_template,
)
from invenio_communities.views.decorators import pass_community
from invenio_communities.views.ui import (
    not_found_error,
    record_permission_denied_error,
    record_tombstone_error,
)
from invenio_db import db
from invenio_files_rest.models import ObjectVersion, as_bucket
from invenio_i18n import gettext as _
from invenio_pidstore.errors import PIDDeletedError, PIDDoesNotExistError
from invenio_records_resources.services.errors import (
    PermissionDenied,
    PermissionDeniedError,
)
from markupsafe import escape
from marshmallow import ValidationError as MarshmallowValidationError
from wtforms import ValidationError as WTFormsValidationError

from zenodo_rdm.repec.api import (
    community_key_prefix,
    get_community_export_status,
    load_published_metadata,
)
from zenodo_rdm.repec.custom_fields import (
    REPEC_SETTINGS_FIELD,
    RePEcSettingsSchema,
    community_repec_to_archive_config,
)
from zenodo_rdm.repec.readers import get_repec_community

REDIF_FILENAME_RE = re.compile(r"^[a-z0-9_-]+\.redif$")
SITE_DEFAULT_SENTINEL = "__default__"


def _get_bucket():
    """Return the configured RePEc bucket, or None if not yet initialized."""
    bucket_uuid = current_app.config["REPEC_BUCKET_UUID"]
    return as_bucket(bucket_uuid)


def _get_archive_cfg(archive_code):
    """Look up an admin-configured RePEc archive or abort 404."""
    archives = current_app.config.get("REPEC_ARCHIVES") or {}
    cfg = archives.get(archive_code)
    if not cfg:
        abort(404)
    return cfg


def _load_published_snapshot(storage_prefix, archive_code, expected_generation=None):
    """Load the completed published snapshot for ``storage_prefix`` or abort 404."""
    bucket = _get_bucket()
    if bucket is None:
        abort(404)
    published = load_published_metadata(bucket, storage_prefix)
    if published is None:
        abort(404)
    if expected_generation is not None:
        if not expected_generation or (
            published.get("opt_in_generation") != expected_generation
        ):
            abort(404)
    files_map = published.get("files")
    series_list = published.get("series")
    if (
        not isinstance(files_map, dict)
        or not isinstance(series_list, list)
        or f"{archive_code}arch.redif" not in files_map
    ):
        abort(404)
    return published


def _get_published_admin_archive(archive_code):
    """Return the published snapshot for an admin-configured archive or abort 404."""
    _get_archive_cfg(archive_code)
    return _load_published_snapshot(archive_code, archive_code)


def _get_published_community_archive(community_slug, archive_code=None):
    """Resolve an eligible, exported community RePEc snapshot or abort 404.

    Checks live community opt-in, public visibility, and verification status,
    then requires a completed ``.published.json`` matching the server-managed
    ``opt_in_generation`` so re-enabling RePEc never exposes a stale pre-disable
    export and crawlers always read one consistent snapshot of series and files.
    """
    if not current_app.config.get("REPEC_COMMUNITY_OPT_IN_ENABLED", True):
        abort(404)
    info = get_repec_community(community_slug)
    if info is None:
        abort(404)
    site_ui_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org")
    settings = info["settings"]
    code, archive_cfg, _dataset_override = community_repec_to_archive_config(
        community_slug=info["slug"],
        community_title=info["title"],
        community_description=info["description"],
        settings=settings,
        site_ui_url=site_ui_url,
    )
    if not code or not archive_cfg.get("series"):
        abort(404)
    if archive_code is not None and code != archive_code:
        abort(404)

    storage_prefix = community_key_prefix(community_slug, code)
    expected_gen = settings.get("opt_in_generation") or ""
    published = _load_published_snapshot(
        storage_prefix, code, expected_generation=expected_gen
    )
    if not published.get("series"):
        abort(404)
    return code, published


def _apply_cache_headers(response, revalidate=False):
    """Apply cache-control headers appropriate for admin vs community routes."""
    response.cache_control.public = True
    if revalidate:
        response.cache_control.no_cache = True
        response.cache_control.must_revalidate = True
    else:
        response.cache_control.max_age = current_app.config["REPEC_CACHE_MAX_AGE"]
    response.headers["X-Content-Type-Options"] = "nosniff"


def _render_directory_listing(title, entries, revalidate=False):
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
    _apply_cache_headers(response, revalidate=revalidate)
    return response


def _parse_snapshot_timestamp(published, rel_path):
    """Return the logical UTC publication timestamp for ``rel_path``, or None."""
    file_modified = published.get("file_modified")
    if not isinstance(file_modified, dict):
        return None
    raw = file_modified.get(rel_path)
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _as_utc_seconds(dt):
    """Normalize a datetime to whole-second aware UTC for HTTP-date comparisons."""
    if dt is None:
        return None
    utc_dt = (
        dt.astimezone(timezone.utc)
        if dt.tzinfo is not None
        else dt.replace(tzinfo=timezone.utc)
    )
    return utc_dt.replace(microsecond=0)


def _evaluate_preconditions(etag, last_modified):
    """Evaluate HTTP conditional headers in exact RFC 9110 §13.2.2 order.

    Returns ``412`` (Precondition Failed), ``304`` (Not Modified), or ``None``
    when the request should proceed to normal response generation.
    """
    last_mod_utc = _as_utc_seconds(last_modified)

    # Step 1: If-Match (strong comparison).
    if request.if_match:
        if not (etag and request.if_match.contains(etag)):
            return 412
    # Step 2: If-Unmodified-Since (only when If-Match is absent).
    elif request.if_unmodified_since is not None:
        ius_utc = _as_utc_seconds(request.if_unmodified_since)
        if last_mod_utc is not None and last_mod_utc > ius_utc:
            return 412

    # Step 3: If-None-Match (weak comparison).
    if request.if_none_match:
        if etag and request.if_none_match.contains_weak(etag):
            return 304
        return None

    # Step 4: If-Modified-Since (only when If-None-Match is absent, GET/HEAD).
    if (
        request.method in ("GET", "HEAD")
        and request.if_modified_since is not None
        and last_mod_utc is not None
    ):
        ims_utc = _as_utc_seconds(request.if_modified_since)
        if last_mod_utc <= ims_utc:
            return 304

    return None


def _serve_redif_object(ov, revalidate=False, last_modified=None):
    """Serve a resolved ``.redif`` ObjectVersion directly as UTF-8 plain text."""
    checksum = ov.file.checksum
    etag = checksum.split(":", 1)[1] if checksum and ":" in checksum else checksum
    size = ov.file.size

    precondition_status = _evaluate_preconditions(etag, last_modified)
    if precondition_status == 412:
        response = Response(b"", status=412)
        _apply_cache_headers(response, revalidate=revalidate)
        return response

    if precondition_status == 304:
        response = Response(b"", status=304)
        if etag:
            response.set_etag(etag)
        if last_modified:
            response.last_modified = last_modified
        _apply_cache_headers(response, revalidate=revalidate)
        return response

    # Satisfy HEAD from DB metadata without opening storage.
    if request.method == "HEAD":
        response = Response(b"", mimetype="text/plain; charset=utf-8")
        if etag:
            response.set_etag(etag)
        if last_modified:
            response.last_modified = last_modified
        response.content_length = size
        _apply_cache_headers(response, revalidate=revalidate)
        return response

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
    _apply_cache_headers(response, revalidate=revalidate)
    return response


def _serve_archive_directory(archive_code, published, title_path, revalidate=False):
    """Render simulated directory listing from one completed snapshot."""
    files_map = published["files"]
    arch_file = f"{archive_code}arch.redif"
    seri_file = f"{archive_code}seri.redif"
    if arch_file not in files_map:
        abort(404)

    entries = [arch_file]
    if seri_file in files_map:
        entries.append(seri_file)
    for series_code in sorted(published["series"]):
        entries.append(f"{series_code}/")

    return _render_directory_listing(
        _("Index of %(path)s", path=title_path),
        entries,
        revalidate=revalidate,
    )


def _serve_series_directory(series_code, published, title_path, revalidate=False):
    """Render simulated directory listing of ``.redif`` files for one series."""
    if series_code not in published["series"]:
        abort(404)

    series_prefix = f"{series_code}/"
    entries = sorted(
        rel_path[len(series_prefix) :]
        for rel_path in published["files"]
        if rel_path.startswith(series_prefix)
        and "/" not in rel_path[len(series_prefix) :]
        and REDIF_FILENAME_RE.fullmatch(rel_path[len(series_prefix) :])
    )
    return _render_directory_listing(
        _("Index of %(path)s", path=title_path),
        entries,
        revalidate=revalidate,
    )


def _serve_published_file(rel_path, published, revalidate=False, reload_snapshot=None):
    """Serve one ``.redif`` file from the completed snapshot's file map.

    Performs a single ``ObjectVersion.get`` lookup per attempt and passes the
    resolved object straight to ``_serve_redif_object``. If that lookup misses
    after a concurrent blob sweep, reloads the eligible snapshot once and
    retries before returning 404.
    """
    active_snapshot = published
    blob_key = active_snapshot["files"].get(rel_path)
    if not blob_key:
        abort(404)
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    ov = ObjectVersion.get(bucket, blob_key)
    if ov is None and reload_snapshot is not None:
        db.session.expire_all()
        fresh_published = reload_snapshot()
        if not fresh_published:
            abort(404)
        active_snapshot = fresh_published
        blob_key = active_snapshot["files"].get(rel_path)
        if not blob_key:
            abort(404)
        bucket = _get_bucket()
        if bucket is None:
            abort(404)
        ov = ObjectVersion.get(bucket, blob_key)
    if ov is None:
        abort(404)
    last_modified = _parse_snapshot_timestamp(active_snapshot, rel_path)
    return _serve_redif_object(ov, revalidate=revalidate, last_modified=last_modified)


#
# Admin-configured REPEC_ARCHIVES views (/RePEc/...)
#
def list_archives():
    """Serve simulated directory listing of configured, exported RePEc archives."""
    archives = current_app.config.get("REPEC_ARCHIVES") or {}
    if not archives:
        abort(404)
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    entries = []
    for code in sorted(archives):
        published = load_published_metadata(bucket, code)
        if published and f"{code}arch.redif" in (published.get("files") or {}):
            entries.append(f"{code}/")
    if not entries:
        abort(404)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _render_directory_listing(_("Index of %(path)s", path=f"{prefix}/"), entries)


def list_archive(archive_code):
    """Serve simulated directory listing for a single admin-configured archive."""
    published = _get_published_admin_archive(archive_code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_archive_directory(
        archive_code, published, f"{prefix}/{archive_code}/"
    )


def get_archive_file(archive_code, filename):
    """Serve an archive-level ``.redif`` file (``xxxarch.redif`` / ``xxxseri.redif``)."""
    published = _get_published_admin_archive(archive_code)
    if not REDIF_FILENAME_RE.fullmatch(filename):
        abort(404)
    allowed = {f"{archive_code}arch.redif", f"{archive_code}seri.redif"}
    if filename not in allowed:
        abort(404)
    return _serve_published_file(
        filename,
        published,
        reload_snapshot=lambda: _get_published_admin_archive(archive_code),
    )


def list_series(archive_code, series_code):
    """Serve simulated directory listing of ``.redif`` files for a series."""
    published = _get_published_admin_archive(archive_code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_series_directory(
        series_code, published, f"{prefix}/{archive_code}/{series_code}/"
    )


def get_series_file(archive_code, series_code, filename):
    """Serve a series-level ``.redif`` file."""
    published = _get_published_admin_archive(archive_code)
    if series_code not in published["series"]:
        abort(404)
    if not REDIF_FILENAME_RE.fullmatch(filename):
        abort(404)
    return _serve_published_file(
        f"{series_code}/{filename}",
        published,
        reload_snapshot=lambda: _get_published_admin_archive(archive_code),
    )


#
# Per-community self-service RePEc views (/communities/<slug>/RePEc/...)
#
def list_community_archives(community_slug):
    """Serve simulated directory listing for a community's RePEc root."""
    code, _published = _get_published_community_archive(community_slug)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _render_directory_listing(
        _("Index of %(path)s", path=f"/communities/{community_slug}{prefix}/"),
        [f"{code}/"],
        revalidate=True,
    )


def list_community_archive(community_slug, archive_code):
    """Serve simulated directory listing for a community's RePEc archive."""
    code, published = _get_published_community_archive(community_slug, archive_code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_archive_directory(
        code,
        published,
        f"/communities/{community_slug}{prefix}/{code}/",
        revalidate=True,
    )


def get_community_archive_file(community_slug, archive_code, filename):
    """Serve a community archive's ``xxxarch.redif`` or ``xxxseri.redif``."""
    code, published = _get_published_community_archive(community_slug, archive_code)
    if not REDIF_FILENAME_RE.fullmatch(filename):
        abort(404)
    allowed = {f"{code}arch.redif", f"{code}seri.redif"}
    if filename not in allowed:
        abort(404)
    return _serve_published_file(
        filename,
        published,
        revalidate=True,
        reload_snapshot=lambda: _get_published_community_archive(
            community_slug, archive_code
        )[1],
    )


def list_community_series(community_slug, archive_code, series_code):
    """Serve simulated directory listing for a community's RePEc series."""
    code, published = _get_published_community_archive(community_slug, archive_code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_series_directory(
        series_code,
        published,
        f"/communities/{community_slug}{prefix}/{code}/{series_code}/",
        revalidate=True,
    )


def get_community_series_file(community_slug, archive_code, series_code, filename):
    """Serve a ``.redif`` file from a community's RePEc series."""
    _code, published = _get_published_community_archive(community_slug, archive_code)
    if series_code not in published["series"]:
        abort(404)
    if not REDIF_FILENAME_RE.fullmatch(filename):
        abort(404)
    return _serve_published_file(
        f"{series_code}/{filename}",
        published,
        revalidate=True,
        reload_snapshot=lambda: _get_published_community_archive(
            community_slug, archive_code
        )[1],
    )


#
# Community Settings -> RePEc self-service UI (/communities/<slug>/settings/repec)
#
def _default_form_data(existing_settings):
    """Build template form state from stored ``repec:settings`` or sensible defaults."""
    if isinstance(existing_settings, dict) and existing_settings:
        raw_dt = existing_settings.get("dataset_series_type")
        return {
            "enabled": bool(existing_settings.get("enabled", False)),
            "archive_code": existing_settings.get("archive_code") or "",
            "maintainer_name": existing_settings.get("maintainer_name") or "",
            "maintainer_email": existing_settings.get("maintainer_email") or "",
            "provider_name": existing_settings.get("provider_name") or "",
            "provider_homepage": existing_settings.get("provider_homepage") or "",
            "provider_institution": existing_settings.get("provider_institution") or "",
            "paper_series_code": existing_settings.get("paper_series_code") or "",
            "paper_series_name": existing_settings.get("paper_series_name") or "",
            "software_series_code": existing_settings.get("software_series_code") or "",
            "software_series_name": existing_settings.get("software_series_name") or "",
            "dataset_series_type": None if raw_dt is None else str(raw_dt),
        }
    return {
        "enabled": False,
        "archive_code": "",
        "maintainer_name": "",
        "maintainer_email": "",
        "provider_name": "",
        "provider_homepage": "",
        "provider_institution": "",
        "paper_series_code": "wpaper",
        "paper_series_name": "",
        "software_series_code": "esoftw",
        "software_series_name": "",
        "dataset_series_type": None,
    }


@pass_community(serialize=True)
def community_settings(pid_value, community, community_ui):
    """Self-service Community Settings UI for opting into RePEc export."""
    if not current_app.config.get("REPEC_COMMUNITY_OPT_IN_ENABLED", True):
        abort(404)

    permissions = community.has_permissions_to(PRIVATE_PERMISSIONS)
    if not permissions["can_update"]:
        raise PermissionDeniedError()

    slug = community_ui["slug"]
    site_ui_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org").rstrip(
        "/"
    )
    url_prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    default_homepage = f"{site_ui_url}/communities/{slug}"
    supported_series_types = tuple(current_app.config["REPEC_SUPPORTED_SERIES_TYPES"])
    require_verified = bool(current_app.config["REPEC_REQUIRE_VERIFIED_COMMUNITY"])

    existing = (community.to_dict().get("custom_fields") or {}).get(
        REPEC_SETTINGS_FIELD
    )
    persisted = dict(existing) if isinstance(existing, dict) else {}
    form_data = _default_form_data(persisted)
    errors = {}
    saved = False
    status_code = 200

    if request.method == "POST":
        if current_app.config.get("WTF_CSRF_ENABLED", True):
            try:
                validate_csrf(request.form.get("csrf_token"))
            except WTFormsValidationError:
                abort(400)

        raw_dataset_type = request.form.get("dataset_series_type")
        if raw_dataset_type in (None, SITE_DEFAULT_SENTINEL):
            parsed_dataset_type = None
        else:
            parsed_dataset_type = raw_dataset_type

        enabled_now = request.form.get("enabled") in ("1", "true", "on", "yes")
        submitted = {
            "enabled": enabled_now,
            "archive_code": request.form.get("archive_code", ""),
            "maintainer_name": request.form.get("maintainer_name", ""),
            "maintainer_email": request.form.get("maintainer_email", ""),
            "provider_name": request.form.get("provider_name", ""),
            "provider_homepage": request.form.get("provider_homepage", ""),
            "provider_institution": request.form.get("provider_institution", ""),
            "paper_series_code": request.form.get("paper_series_code", ""),
            "paper_series_name": request.form.get("paper_series_name", ""),
            "software_series_code": request.form.get("software_series_code", ""),
            "software_series_name": request.form.get("software_series_name", ""),
            "dataset_series_type": parsed_dataset_type,
        }
        try:
            validated = RePEcSettingsSchema().load(submitted)
        except MarshmallowValidationError as exc:
            form_data = submitted
            errors = exc.messages
            status_code = 400
        else:
            payload = community.to_dict()
            custom_fields = dict(payload.get("custom_fields") or {})
            custom_fields[REPEC_SETTINGS_FIELD] = validated
            payload["custom_fields"] = custom_fields
            try:
                updated = current_communities.service.update(
                    g.identity, community.id, payload
                )
            except MarshmallowValidationError as exc:
                form_data = submitted
                repec_errors = (
                    (exc.messages.get("custom_fields") or {}).get(REPEC_SETTINGS_FIELD)
                    if isinstance(exc.messages, dict)
                    else None
                )
                errors = (
                    repec_errors
                    if isinstance(repec_errors, dict)
                    else {"_schema": [str(exc)]}
                )
                status_code = 400
            else:
                community = updated
                persisted = dict(
                    (updated.to_dict().get("custom_fields") or {}).get(
                        REPEC_SETTINGS_FIELD
                    )
                    or {}
                )
                form_data = _default_form_data(persisted)
                saved = True

    community_dict = community.to_dict()
    is_public = (community_dict.get("access") or {}).get("visibility") == "public"
    is_verified = bool(getattr(community._record, "is_verified", False))
    is_publicly_eligible = is_public and (is_verified or not require_verified)

    archive_url = None
    export_status = None
    export_status_unavailable = False
    if (
        persisted.get("enabled")
        and persisted.get("archive_code")
        and is_publicly_eligible
    ):
        archive_url = (
            f"{site_ui_url}/communities/{slug}{url_prefix}/"
            f"{persisted['archive_code']}/"
        )
        try:
            export_status = get_community_export_status(
                slug,
                persisted["archive_code"],
                opt_in_generation=persisted.get("opt_in_generation") or "",
            )
        except Exception:
            db.session.rollback()
            current_app.logger.warning(
                "Could not load RePEc export status for community '%s'",
                slug,
                exc_info=True,
            )
            export_status_unavailable = True

    field_labels = {
        "enabled": _("Enable RePEc metadata export"),
        "archive_code": _("RePEc archive code"),
        "maintainer_name": _("Maintainer name"),
        "maintainer_email": _("Maintainer email"),
        "provider_name": _("Provider name"),
        "provider_homepage": _("Provider homepage"),
        "provider_institution": _("Provider institution (EDIRC handle, optional)"),
        "paper_series_code": _("Paper series code (ReDIF-Paper)"),
        "paper_series_name": _("Paper series name"),
        "software_series_code": _("Software series code (ReDIF-Software)"),
        "software_series_name": _("Software series name"),
        "dataset_series_type": _("Dataset mapping"),
        "_schema": _("RePEc settings"),
    }

    csrf_field = current_app.config.get("WTF_CSRF_FIELD_NAME", "csrf_token")
    g.pop(csrf_field, None)

    rendered = render_community_theme_template(
        "zenodo_rdm/repec/settings.html",
        theme=community_ui.get("theme", {}),
        community_ui=community_ui,
        community=community,
        permissions=permissions,
        active_menu_tab="settings",
        form_data=form_data,
        errors=errors,
        field_labels=field_labels,
        saved=saved,
        csrf_token=generate_csrf(),
        default_homepage=default_homepage,
        supported_series_types=supported_series_types,
        require_verified=require_verified,
        is_verified=is_verified,
        is_public=is_public,
        archive_url=archive_url,
        export_status=export_status,
        export_status_unavailable=export_status_unavailable,
    )
    return rendered, status_code


def create_blueprint(app):
    """Create and configure the RePEc blueprint."""
    url_prefix = "/" + app.config.get("REPEC_URL_PREFIX", "/RePEc").strip("/")
    blueprint = Blueprint(
        "zenodo_repec",
        __name__,
    )
    # Admin-configured REPEC_ARCHIVES endpoints.
    blueprint.add_url_rule(
        f"{url_prefix}/",
        view_func=list_archives,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"{url_prefix}/<string:archive_code>/",
        view_func=list_archive,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"{url_prefix}/<string:archive_code>/<string:filename>",
        view_func=get_archive_file,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"{url_prefix}/<string:archive_code>/<string:series_code>/",
        view_func=list_series,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"{url_prefix}/<string:archive_code>/<string:series_code>/<string:filename>",
        view_func=get_series_file,
        methods=["GET", "HEAD"],
    )

    # Per-community self-service RePEc crawler endpoints.
    blueprint.add_url_rule(
        f"/communities/<string:community_slug>{url_prefix}/",
        view_func=list_community_archives,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"/communities/<string:community_slug>{url_prefix}/<string:archive_code>/",
        view_func=list_community_archive,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"/communities/<string:community_slug>{url_prefix}/<string:archive_code>/<string:filename>",
        view_func=get_community_archive_file,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"/communities/<string:community_slug>{url_prefix}/<string:archive_code>/<string:series_code>/",
        view_func=list_community_series,
        methods=["GET", "HEAD"],
    )
    blueprint.add_url_rule(
        f"/communities/<string:community_slug>{url_prefix}/<string:archive_code>/<string:series_code>/<string:filename>",
        view_func=get_community_series_file,
        methods=["GET", "HEAD"],
    )

    # Community Settings -> RePEc self-service UI.
    blueprint.add_url_rule(
        "/communities/<pid_value>/settings/repec",
        view_func=community_settings,
        methods=["GET", "POST"],
    )

    blueprint.register_error_handler(PermissionDenied, record_permission_denied_error)
    blueprint.register_error_handler(
        PermissionDeniedError, record_permission_denied_error
    )
    blueprint.register_error_handler(CommunityDeletedError, record_tombstone_error)
    blueprint.register_error_handler(PIDDeletedError, record_tombstone_error)
    blueprint.register_error_handler(PIDDoesNotExistError, not_found_error)
    return blueprint
