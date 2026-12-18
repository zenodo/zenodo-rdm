# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Community custom field and schema for self-service RePEc opt-in."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from flask import current_app
from invenio_i18n import lazy_gettext as _
from invenio_records_resources.services.custom_fields import BaseCF
from marshmallow import EXCLUDE, Schema, ValidationError, fields, validates_schema
from marshmallow.validate import URL
from marshmallow_utils.fields import SanitizedUnicode

_HOMEPAGE_URL_VALIDATOR = URL(schemes={"http", "https"})

ARCHIVE_CODE_RE = re.compile(r"^[a-z0-9]{3}$")
SERIES_CODE_RE = re.compile(r"^[a-z0-9]{6}$")
EDIRC_HANDLE_RE = re.compile(r"^RePEc:[a-z0-9]{3}:[a-z0-9]+$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

REPEC_SETTINGS_FIELD = "repec:settings"
REPEC_COMMUNITIES_NAMESPACES = {"repec": "https://repec.org/"}


def _clean_opt_str(value):
    """Normalize optional string values, treating blank strings as empty."""
    if value is None:
        return ""
    return str(value).strip()


def _supported_series_types():
    """Return configured supported ReDIF series types."""
    try:
        return tuple(current_app.config["REPEC_SUPPORTED_SERIES_TYPES"])
    except (RuntimeError, KeyError):
        return ("ReDIF-Paper", "ReDIF-Software")


class RePEcSettingsSchema(Schema):
    """Marshmallow schema for per-community RePEc opt-in settings."""

    class Meta:
        """Schema options."""

        unknown = EXCLUDE

    enabled = fields.Boolean(load_default=False)
    archive_code = SanitizedUnicode(load_default="", allow_none=True)
    maintainer_name = SanitizedUnicode(load_default="", allow_none=True)
    maintainer_email = SanitizedUnicode(load_default="", allow_none=True)
    provider_name = SanitizedUnicode(load_default="", allow_none=True)
    provider_homepage = SanitizedUnicode(load_default="", allow_none=True)
    provider_institution = SanitizedUnicode(load_default="", allow_none=True)
    paper_series_code = SanitizedUnicode(load_default="", allow_none=True)
    paper_series_name = SanitizedUnicode(load_default="", allow_none=True)
    software_series_code = SanitizedUnicode(load_default="", allow_none=True)
    software_series_name = SanitizedUnicode(load_default="", allow_none=True)
    dataset_series_type = SanitizedUnicode(load_default=None, allow_none=True)
    opt_in_generation = SanitizedUnicode(dump_only=True)

    @validates_schema
    def validate_settings(self, data, **kwargs):
        """Validate cross-field RePEc constraints when opt-in is enabled."""
        errors = {}

        archive_code = _clean_opt_str(data.get("archive_code")).lower()
        paper_code = _clean_opt_str(data.get("paper_series_code")).lower()
        software_code = _clean_opt_str(data.get("software_series_code")).lower()
        email = _clean_opt_str(data.get("maintainer_email"))
        homepage = _clean_opt_str(data.get("provider_homepage"))
        institution = _clean_opt_str(data.get("provider_institution"))
        raw_dataset_type = data.get("dataset_series_type")
        dataset_type = (
            None if raw_dataset_type is None else _clean_opt_str(raw_dataset_type)
        )

        # Normalize cleaned strings back into data.
        data["archive_code"] = archive_code
        data["paper_series_code"] = paper_code
        data["software_series_code"] = software_code
        data["maintainer_name"] = _clean_opt_str(data.get("maintainer_name"))
        data["maintainer_email"] = email
        data["provider_name"] = _clean_opt_str(data.get("provider_name"))
        data["provider_homepage"] = homepage
        data["provider_institution"] = institution
        data["paper_series_name"] = _clean_opt_str(data.get("paper_series_name"))
        data["software_series_name"] = _clean_opt_str(data.get("software_series_name"))
        data["dataset_series_type"] = dataset_type

        # Archive codes are intentionally NOT globally reserved across Zenodo
        # communities: RePEc (repec@repec.org) is the authoritative code registry
        # and crawls only the registered /communities/<slug>/RePEc/<code>/ URL, so
        # per-community isolation prevents archive-code squatting across communities.
        if archive_code and not ARCHIVE_CODE_RE.fullmatch(archive_code):
            errors["archive_code"] = [
                _(
                    "Archive code must be exactly 3 lowercase letters or digits "
                    "(e.g. 'idd', 'znd')."
                )
            ]
        if paper_code and not SERIES_CODE_RE.fullmatch(paper_code):
            errors["paper_series_code"] = [
                _(
                    "Paper series code must be exactly 6 lowercase letters or digits "
                    "(e.g. 'wpaper')."
                )
            ]
        if software_code and not SERIES_CODE_RE.fullmatch(software_code):
            errors["software_series_code"] = [
                _(
                    "Software series code must be exactly 6 lowercase letters or "
                    "digits (e.g. 'esoftw')."
                )
            ]
        if paper_code and software_code and paper_code == software_code:
            errors["software_series_code"] = [
                _("Paper and software series codes must be different.")
            ]
        if email and not EMAIL_RE.fullmatch(email):
            errors["maintainer_email"] = [_("Please enter a valid email address.")]
        if homepage:
            try:
                _HOMEPAGE_URL_VALIDATOR(homepage)
                parsed_homepage = urlparse(homepage)
                port = parsed_homepage.port
                valid_homepage = (
                    parsed_homepage.scheme in ("http", "https")
                    and bool(parsed_homepage.hostname)
                    and (port is None or 1 <= port <= 65535)
                )
            except (ValidationError, ValueError):
                valid_homepage = False
            if not valid_homepage:
                errors["provider_homepage"] = [
                    _(
                        "Provider homepage must be a valid HTTP or HTTPS URL with a hostname."
                    )
                ]
        if institution and not EDIRC_HANDLE_RE.fullmatch(institution):
            errors["provider_institution"] = [
                _(
                    "Provider institution must be a valid RePEc EDIRC handle "
                    "(e.g. 'RePEc:edi:ideaaea')."
                )
            ]
        if dataset_type:
            supported = _supported_series_types()
            if dataset_type not in supported:
                errors["dataset_series_type"] = [
                    _("Unsupported dataset series type '%(type)s'.", type=dataset_type)
                ]

        if data.get("enabled"):
            if not archive_code:
                errors.setdefault("archive_code", []).append(
                    _("A 3-character RePEc archive code is required.")
                )
            if not email:
                errors.setdefault("maintainer_email", []).append(
                    _("A maintainer email address is required for RePEc.")
                )
            if not paper_code and not software_code:
                errors.setdefault("paper_series_code", []).append(
                    _(
                        "Configure at least one 6-character series code "
                        "(paper series or software series)."
                    )
                )
            if dataset_type:
                configured_types = set()
                if paper_code:
                    configured_types.add("ReDIF-Paper")
                if software_code:
                    configured_types.add("ReDIF-Software")
                if dataset_type not in configured_types:
                    errors.setdefault("dataset_series_type", []).append(
                        _(
                            "Dataset mapping '%(type)s' requires a matching "
                            "series code to be configured.",
                            type=dataset_type,
                        )
                    )

        if errors:
            raise ValidationError(errors)


class RePEcSettingsCF(BaseCF):
    """Community custom field storing self-service RePEc configuration."""

    @property
    def mapping(self):
        """Return OpenSearch mapping without public full-text indexing."""
        return {"type": "object", "enabled": False}

    @property
    def field(self):
        """Return Marshmallow nested field."""
        return fields.Nested(RePEcSettingsSchema)


REPEC_COMMUNITIES_CUSTOM_FIELDS = [
    RePEcSettingsCF(name=REPEC_SETTINGS_FIELD),
]


def community_repec_to_archive_config(
    community_slug,
    community_title,
    community_description,
    settings,
    site_ui_url,
):
    """Convert a community's ``repec:settings`` dict into an archive config tuple.

    Returns ``(archive_code, archive_cfg, dataset_series_type_override)``.
    """
    site_base = site_ui_url.rstrip("/")
    default_homepage = f"{site_base}/communities/{community_slug}"
    title = (community_title or community_slug).strip()
    description = (community_description or "").strip()

    archive_code = _clean_opt_str(settings.get("archive_code")).lower()
    provider_name = _clean_opt_str(settings.get("provider_name")) or title
    provider_homepage = (
        _clean_opt_str(settings.get("provider_homepage")) or default_homepage
    )
    provider_institution = _clean_opt_str(settings.get("provider_institution"))
    maintainer_name = _clean_opt_str(settings.get("maintainer_name")) or title
    maintainer_email = _clean_opt_str(settings.get("maintainer_email"))

    series = {}
    paper_code = _clean_opt_str(settings.get("paper_series_code")).lower()
    if paper_code:
        paper_name = (
            _clean_opt_str(settings.get("paper_series_name"))
            or f"{title} Working Papers"
        )
        series[paper_code] = {
            "community": community_slug,
            "name": paper_name,
            "description": description or f"Papers archived in the {title} community.",
            "type": "ReDIF-Paper",
        }

    software_code = _clean_opt_str(settings.get("software_series_code")).lower()
    if software_code:
        software_name = (
            _clean_opt_str(settings.get("software_series_name"))
            or f"{title} Software and Replication Materials"
        )
        series[software_code] = {
            "community": community_slug,
            "name": software_name,
            "description": (
                f"Software, code, and replication materials archived in the "
                f"{title} community."
            ),
            "type": "ReDIF-Software",
        }

    archive_cfg = {
        "name": title,
        "description": description
        or f"Research outputs archived in the {title} community on Zenodo.",
        "maintainer_name": maintainer_name,
        "maintainer_email": maintainer_email,
        "provider_name": provider_name,
        "provider_homepage": provider_homepage,
        "series": series,
    }
    if provider_institution:
        archive_cfg["provider_institution"] = provider_institution

    # Empty string explicitly means "exclude datasets" for this community.
    raw_dataset_type = settings.get("dataset_series_type")
    if raw_dataset_type is None:
        dataset_override = None
    else:
        cleaned_dt = _clean_opt_str(raw_dataset_type)
        dataset_override = cleaned_dt if cleaned_dt else False

    return archive_code, archive_cfg, dataset_override
