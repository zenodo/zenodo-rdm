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
from invenio_pidstore.errors import PIDDeletedError, PIDDoesNotExistError
from invenio_records_resources.services.errors import (
    PermissionDenied,
    PermissionDeniedError,
)
from markupsafe import escape
from marshmallow import ValidationError as MarshmallowValidationError
from wtforms import ValidationError as WTFormsValidationError

from zenodo_rdm.repec.api import community_key_prefix, get_community_export_status
from zenodo_rdm.repec.custom_fields import (
    REPEC_SETTINGS_FIELD,
    RePEcSettingsSchema,
    community_repec_to_archive_config,
)
from zenodo_rdm.repec.readers import get_repec_community

REDIF_FILENAME_RE = re.compile(r"^[a-z0-9_-]+\.redif$")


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


def _get_series_cfg(archive_code, series_code):
    """Look up an admin-configured RePEc series or abort 404."""
    archive_cfg = _get_archive_cfg(archive_code)
    series_cfg = (archive_cfg.get("series") or {}).get(series_code)
    if not series_cfg:
        abort(404)
    return series_cfg


def _get_opted_in_community_archive(community_slug, archive_code=None):
    """Resolve an opted-in community's RePEc archive config or abort 404."""
    if not current_app.config.get("REPEC_COMMUNITY_OPT_IN_ENABLED", True):
        abort(404)
    info = get_repec_community(community_slug)
    if info is None:
        abort(404)
    site_ui_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org")
    code, archive_cfg, _ = community_repec_to_archive_config(
        community_slug=info["slug"],
        community_title=info["title"],
        community_description=info["description"],
        settings=info["settings"],
        site_ui_url=site_ui_url,
    )
    if not code or not archive_cfg.get("series"):
        abort(404)
    if archive_code is not None and code != archive_code:
        abort(404)
    return code, archive_cfg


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


def _serve_archive_directory(storage_prefix, archive_code, archive_cfg, title_path):
    """Render simulated directory listing for an archive stored at ``storage_prefix``."""
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    existing_keys = {ov.key for ov in ObjectVersion.get_by_bucket(bucket).all()}
    arch_file = f"{archive_code}arch.redif"
    seri_file = f"{archive_code}seri.redif"
    if f"{storage_prefix}/{arch_file}" not in existing_keys:
        abort(404)

    entries = [arch_file]
    if f"{storage_prefix}/{seri_file}" in existing_keys:
        entries.append(seri_file)
    for series_code in sorted(archive_cfg.get("series") or {}):
        entries.append(f"{series_code}/")

    return _render_directory_listing(f"Index of {title_path}", entries)


def _serve_series_directory(storage_prefix, archive_code, series_code, title_path):
    """Render simulated directory listing of ``.redif`` files for one series."""
    bucket = _get_bucket()
    if bucket is None:
        abort(404)

    series_prefix = f"{storage_prefix}/{series_code}/"
    all_keys = [ov.key for ov in ObjectVersion.get_by_bucket(bucket).all()]
    if f"{storage_prefix}/{archive_code}arch.redif" not in all_keys:
        abort(404)

    entries = sorted(
        key[len(series_prefix) :]
        for key in all_keys
        if key.startswith(series_prefix)
        and "/" not in key[len(series_prefix) :]
        and REDIF_FILENAME_RE.match(key[len(series_prefix) :])
    )
    return _render_directory_listing(f"Index of {title_path}", entries)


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
    """Serve simulated directory listing for a single admin-configured archive."""
    archive_cfg = _get_archive_cfg(archive_code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_archive_directory(
        archive_code, archive_code, archive_cfg, f"{prefix}/{archive_code}/"
    )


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
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_series_directory(
        archive_code,
        archive_code,
        series_code,
        f"{prefix}/{archive_code}/{series_code}/",
    )


def get_series_file(archive_code, series_code, filename):
    """Serve a series-level ``.redif`` file."""
    _get_series_cfg(archive_code, series_code)
    if not REDIF_FILENAME_RE.match(filename):
        abort(404)
    return _serve_redif_object(f"{archive_code}/{series_code}/{filename}")


#
# Per-community self-service RePEc views (/communities/<slug>/RePEc/...)
#
def list_community_archives(community_slug):
    """Serve simulated directory listing for a community's RePEc root."""
    code, _ = _get_opted_in_community_archive(community_slug)
    bucket = _get_bucket()
    if bucket is None:
        abort(404)
    storage_prefix = community_key_prefix(community_slug, code)
    if ObjectVersion.get(bucket, f"{storage_prefix}/{code}arch.redif") is None:
        abort(404)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _render_directory_listing(
        f"Index of /communities/{community_slug}{prefix}/", [f"{code}/"]
    )


def list_community_archive(community_slug, archive_code):
    """Serve simulated directory listing for a community's RePEc archive."""
    code, archive_cfg = _get_opted_in_community_archive(community_slug, archive_code)
    storage_prefix = community_key_prefix(community_slug, code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_archive_directory(
        storage_prefix,
        code,
        archive_cfg,
        f"/communities/{community_slug}{prefix}/{code}/",
    )


def get_community_archive_file(community_slug, archive_code, filename):
    """Serve a community archive's ``xxxarch.redif`` or ``xxxseri.redif``."""
    code, _ = _get_opted_in_community_archive(community_slug, archive_code)
    if not REDIF_FILENAME_RE.match(filename):
        abort(404)
    allowed = {f"{code}arch.redif", f"{code}seri.redif"}
    if filename not in allowed:
        abort(404)
    storage_prefix = community_key_prefix(community_slug, code)
    return _serve_redif_object(f"{storage_prefix}/{filename}")


def list_community_series(community_slug, archive_code, series_code):
    """Serve simulated directory listing for a community's RePEc series."""
    code, archive_cfg = _get_opted_in_community_archive(community_slug, archive_code)
    if series_code not in (archive_cfg.get("series") or {}):
        abort(404)
    storage_prefix = community_key_prefix(community_slug, code)
    prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    return _serve_series_directory(
        storage_prefix,
        code,
        series_code,
        f"/communities/{community_slug}{prefix}/{code}/{series_code}/",
    )


def get_community_series_file(community_slug, archive_code, series_code, filename):
    """Serve a ``.redif`` file from a community's RePEc series."""
    code, archive_cfg = _get_opted_in_community_archive(community_slug, archive_code)
    if series_code not in (archive_cfg.get("series") or {}):
        abort(404)
    if not REDIF_FILENAME_RE.match(filename):
        abort(404)
    storage_prefix = community_key_prefix(community_slug, code)
    return _serve_redif_object(f"{storage_prefix}/{series_code}/{filename}")


#
# Community Settings -> RePEc self-service UI (/communities/<slug>/settings/repec)
#
def _default_form_data(existing_settings):
    """Build template form state from stored ``repec:settings`` or sensible defaults."""
    if isinstance(existing_settings, dict) and existing_settings:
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
            "dataset_series_type": existing_settings.get("dataset_series_type") or "",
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
        "dataset_series_type": current_app.config.get("REPEC_DATASET_SERIES_TYPE")
        or "",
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
    is_verified = bool(getattr(community._record, "is_verified", False))

    existing = (community.to_dict().get("custom_fields") or {}).get(
        REPEC_SETTINGS_FIELD
    )
    form_data = _default_form_data(existing)
    errors = {}
    saved = False
    status_code = 200

    if request.method == "POST":
        if current_app.config.get("WTF_CSRF_ENABLED", True):
            try:
                validate_csrf(request.form.get("csrf_token"))
            except WTFormsValidationError:
                abort(400)

        submitted = {
            "enabled": request.form.get("enabled") in ("1", "true", "on", "yes"),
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
            "dataset_series_type": request.form.get("dataset_series_type", ""),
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
            updated = current_communities.service.update(
                g.identity, community.id, payload
            )
            community = updated
            form_data = _default_form_data(validated)
            saved = True

    archive_url = None
    export_status = None
    if form_data["enabled"] and form_data["archive_code"]:
        archive_url = (
            f"{site_ui_url}/communities/{slug}{url_prefix}/{form_data['archive_code']}/"
        )
        export_status = get_community_export_status(slug, form_data["archive_code"])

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
        saved=saved,
        csrf_token=generate_csrf(),
        default_homepage=default_homepage,
        supported_series_types=supported_series_types,
        require_verified=require_verified,
        is_verified=is_verified,
        archive_url=archive_url,
        export_status=export_status,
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
