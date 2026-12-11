# SPDX-FileCopyrightText: 2023-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Implements the schemas for the support form of ZenodoRDM."""

import json
import re

from flask import current_app
from marshmallow import (
    RAISE,
    Schema,
    ValidationError,
    fields,
    validate,
    validates,
    validates_schema,
)
from marshmallow_utils.fields import SanitizedUnicode
from werkzeug.local import LocalProxy
from werkzeug.utils import cached_property

max_length_config = LocalProxy(
    lambda: current_app.config["SUPPORT_DESCRIPTION_MAX_LENGTH"]
)

min_length_config = LocalProxy(
    lambda: current_app.config["SUPPORT_DESCRIPTION_MIN_LENGTH"]
)

loaded_categories = LocalProxy(lambda: current_app.config["SUPPORT_ISSUE_CATEGORIES"])

DOI_REGEX = re.compile(r"^(?:doi:\s*)?(10\.\d{4,9}/\S+)$", re.IGNORECASE)
RECORD_ID_REGEX = re.compile(r"^\d+$")
URL_REGEX = re.compile(r"^https?://\S+$", re.IGNORECASE)
# A host and path without the scheme, e.g. "zenodo.org/records/123".
SCHEMELESS_URL_REGEX = re.compile(r"^(?:www\.)?[\w-]+(?:\.[\w-]+)+/\S*$")


def record_link_url(value, site_url):
    """Return a URL for a record link entered by a user, or None.

    Accepts a full URL, a DOI (with or without the "doi:" prefix), a record
    id or a URL without its scheme.
    """
    value = value.strip()
    if URL_REGEX.match(value):
        return value
    doi = DOI_REGEX.match(value)
    if doi:
        return f"https://doi.org/{doi.group(1)}"
    if RECORD_ID_REGEX.match(value):
        return f"{site_url.rstrip('/')}/records/{value}"
    if SCHEMELESS_URL_REGEX.match(value):
        return f"https://{value}"
    return None


class SupportFormSchema(Schema):
    """Represents support form schema."""

    class Meta:
        """Meta class."""

        unknown = RAISE

    name = fields.String(required=True)
    email = fields.String(required=True, validate=validate.Email())
    description = SanitizedUnicode(required=True)
    subject = fields.String(required=True)
    category = fields.String(required=True)
    sysInfo = fields.Boolean()
    files = fields.List(fields.Raw(type="file"))
    # JSON-encoded dict of category-specific field values
    extra_fields = fields.String(load_default="{}")

    @validates("description")
    def validate_description(self, data, **kwargs):
        """Validates if a description is within the character limits."""
        if len(data) < min_length_config:
            raise ValidationError(
                "Description length must be bigger than {} characters".format(
                    min_length_config
                )
            )
        if len(data) > max_length_config:
            raise ValidationError(
                "Description length must be smaller than {} characters".format(
                    max_length_config
                )
            )

    @validates("category")
    def validate_category(self, data, **kwargs):
        """Validates if a category is allowed."""
        if data not in self.allowed_categories:
            raise ValidationError("{} is not a valid support category".format(data))

    @validates_schema(skip_on_field_errors=False)
    def validate_extra_fields(self, data, **kwargs):
        """Validates and parses the category's extra fields."""
        expected_fields = self.categories_by_key.get(data.get("category"), {}).get(
            "extra_fields", []
        )

        try:
            submitted = json.loads(data.get("extra_fields") or "{}")
        except ValueError:
            submitted = None
        if not isinstance(submitted, dict):
            raise ValidationError(
                "Invalid extra fields payload.", field_name="extra_fields"
            )

        errors = {}
        parsed = {}
        for extra_field in expected_fields:
            key = extra_field["key"]
            error_key = f"extraFields.{key}"
            label = extra_field.get("label", key)
            raw_value = submitted.get(key)
            value = raw_value.strip() if isinstance(raw_value, str) else ""

            required = extra_field.get("required")
            if required and not value:
                errors[error_key] = [f"{label} is required."]
            elif key == "link" and value:
                site_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org")
                entries = [v.strip() for v in re.split(r"[,\n]+", value) if v.strip()]
                resolved = []
                for entry in entries:
                    url = record_link_url(entry, site_url)
                    if url is None:
                        msg = f"{label} must be a valid URL, DOI, or record ID, comma-separated."
                        errors[error_key] = [msg]
                        break
                    resolved.append(entry if url == entry else f"{entry} - {url}")
                else:
                    if required and not resolved:
                        errors[error_key] = [f"{label} is required."]
                    value = ", ".join(resolved)
            parsed[key] = value

        if errors:
            raise ValidationError(errors)

        data["extra_fields"] = parsed

    @cached_property
    def allowed_categories(self):
        """Allowed categories property."""
        return [c.get("key") for c in loaded_categories]

    @cached_property
    def categories_by_key(self):
        """Support categories keyed by their key."""
        return {c["key"]: c for c in loaded_categories}
