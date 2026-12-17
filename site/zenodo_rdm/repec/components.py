# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Community service component managing server-side RePEc opt-in generations."""

from __future__ import annotations

from uuid import uuid4

from invenio_records_resources.services.records.components import ServiceComponent

from zenodo_rdm.repec.custom_fields import REPEC_SETTINGS_FIELD


class RePEcCommunityComponent(ServiceComponent):
    """Manage server-side ``opt_in_generation`` tokens for RePEc settings.

    Ensures both the HTML Community Settings UI and the Communities REST API
    rotate ``opt_in_generation`` on disabled-to-enabled transitions and archive
    code changes without trusting client-supplied generation values.
    """

    def create(self, identity, data=None, record=None, errors=None, **kwargs):
        """Initialize ``opt_in_generation`` when a community is created opted in."""
        cf = dict(record.custom_fields or {})
        settings = cf.get(REPEC_SETTINGS_FIELD)
        if not isinstance(settings, dict):
            return
        updated = dict(settings)
        updated["opt_in_generation"] = uuid4().hex if updated.get("enabled") else ""
        cf[REPEC_SETTINGS_FIELD] = updated
        record.custom_fields = cf

    def update(self, identity, data=None, record=None, **kwargs):
        """Rotate or preserve ``opt_in_generation`` on community updates."""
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

        if enabled_now and (not was_enabled or not prev_gen or new_code != prev_code):
            updated["opt_in_generation"] = uuid4().hex
        elif enabled_now:
            updated["opt_in_generation"] = prev_gen
        else:
            updated["opt_in_generation"] = ""

        cf[REPEC_SETTINGS_FIELD] = updated
        record.custom_fields = cf
