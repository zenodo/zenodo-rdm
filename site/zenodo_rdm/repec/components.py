# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Community service component managing server-side RePEc opt-in generations."""

from __future__ import annotations

from uuid import uuid4

from invenio_i18n import lazy_gettext as _
from invenio_records_resources.services.records.components import ServiceComponent
from marshmallow import ValidationError

from zenodo_rdm.repec.api import get_published_series_types
from zenodo_rdm.repec.custom_fields import REPEC_SETTINGS_FIELD


def _validate_published_series_types(slug, settings):
    """Reject reusing an already-published series code for a different ReDIF type."""
    archive_code = settings.get("archive_code") or ""
    if not slug or not archive_code or not settings.get("enabled"):
        return
    published_types = get_published_series_types(slug, archive_code)
    if not published_types:
        return

    field_errors = {}
    checks = (
        ("paper_series_code", settings.get("paper_series_code") or "", "ReDIF-Paper"),
        (
            "software_series_code",
            settings.get("software_series_code") or "",
            "ReDIF-Software",
        ),
    )
    for field_key, code, expected_type in checks:
        prev_type = published_types.get(code)
        if code and prev_type and prev_type != expected_type:
            field_errors[field_key] = [
                _(
                    "Series code '%(code)s' was previously published as "
                    "%(prev_type)s and cannot be reused for %(new_type)s. "
                    "Choose a new series code so the prior series can retire "
                    "with its original type.",
                    code=code,
                    prev_type=prev_type,
                    new_type=expected_type,
                )
            ]
    if field_errors:
        raise ValidationError({"custom_fields": {REPEC_SETTINGS_FIELD: field_errors}})


class RePEcCommunityComponent(ServiceComponent):
    """Manage server-side ``opt_in_generation`` and published series checks.

    Ensures both the HTML Community Settings UI and the Communities REST API
    rotate ``opt_in_generation`` on disabled-to-enabled transitions and archive
    code changes without trusting client-supplied generation values, and
    rejects reusing a previously published series code with a different type.
    """

    def create(self, identity, data=None, record=None, errors=None, **kwargs):
        """Initialize ``opt_in_generation`` when a community is created opted in."""
        cf = dict(record.custom_fields or {})
        settings = cf.get(REPEC_SETTINGS_FIELD)
        if not isinstance(settings, dict):
            return
        _validate_published_series_types(getattr(record, "slug", None), settings)
        updated = dict(settings)
        updated["opt_in_generation"] = uuid4().hex if updated.get("enabled") else ""
        cf[REPEC_SETTINGS_FIELD] = updated
        record.custom_fields = cf

    def update(self, identity, data=None, record=None, **kwargs):
        """Validate series types and rotate/preserve ``opt_in_generation``."""
        prev_json = (record.model.json if record.model is not None else None) or {}
        prev_cf = prev_json.get("custom_fields") or {}
        prev = prev_cf.get(REPEC_SETTINGS_FIELD)
        prev = prev if isinstance(prev, dict) else {}

        cf = dict(record.custom_fields or {})
        settings = cf.get(REPEC_SETTINGS_FIELD)
        if not isinstance(settings, dict):
            return

        updated = dict(settings)
        enabled_now = bool(updated.get("enabled"))
        was_enabled = bool(prev.get("enabled"))
        prev_gen = prev.get("opt_in_generation") or ""
        prev_code = prev.get("archive_code") or ""
        new_code = updated.get("archive_code") or ""

        prev_series_state = (
            was_enabled,
            prev_code,
            prev.get("paper_series_code") or "",
            prev.get("software_series_code") or "",
        )
        new_series_state = (
            enabled_now,
            new_code,
            updated.get("paper_series_code") or "",
            updated.get("software_series_code") or "",
        )
        if enabled_now and new_series_state != prev_series_state:
            _validate_published_series_types(getattr(record, "slug", None), updated)

        if enabled_now and (not was_enabled or not prev_gen or new_code != prev_code):
            updated["opt_in_generation"] = uuid4().hex
        elif enabled_now:
            updated["opt_in_generation"] = prev_gen
        else:
            updated["opt_in_generation"] = ""

        cf[REPEC_SETTINGS_FIELD] = updated
        record.custom_fields = cf
