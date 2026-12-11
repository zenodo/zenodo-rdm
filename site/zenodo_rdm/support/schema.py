# SPDX-FileCopyrightText: 2023-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Implements the schemas for the support form of ZenodoRDM."""

import json
import re
from functools import lru_cache

from flask import current_app
from marshmallow import (
    EXCLUDE,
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
RECORD_LINK_ENTRY_PATTERN = "|".join(
    f"(?:{p.pattern})"
    for p in (URL_REGEX, DOI_REGEX, RECORD_ID_REGEX, SCHEMELESS_URL_REGEX)
)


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


class ExtraField(fields.String):
    """Base type for a SUPPORT_ISSUE_CATEGORIES "extra_fields" value."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = value.strip() if isinstance(value, str) else ""
        if self.required and not value:
            raise self.make_error("required")
        return value


class RecordLinkField(ExtraField):
    """A "link" extra field: one or more record links, DOIs or ids."""

    default_error_messages = {
        "invalid": "Must be a valid URL, DOI, or record ID, comma-separated.",
    }

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if not value:
            return value

        site_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org")
        entries = [v.strip() for v in re.split(r"[,\n]+", value) if v.strip()]
        if not entries:
            if self.required:
                raise self.make_error("required")
            return ""

        resolved = []
        for entry in entries:
            url = record_link_url(entry, site_url)
            if url is None:
                raise self.make_error("invalid")
            resolved.append(entry if url == entry else f"{entry} - {url}")
        return ", ".join(resolved)


# Field types available to a category's "extra_fields" config entries.
EXTRA_FIELD_TYPES = {
    "text": ExtraField,
    "record_link": RecordLinkField,
}


@lru_cache
def _build_extra_fields_schema(category_key):
    """Builds (and caches) a Schema from a category's "extra_fields" config."""
    category_config = next(
        (c for c in loaded_categories if c.get("key") == category_key), {}
    )
    schema_fields = {}
    for extra_field in category_config.get("extra_fields", []):
        key = extra_field["key"]
        label = extra_field.get("label", key)
        required = bool(extra_field.get("required"))
        field_cls = EXTRA_FIELD_TYPES.get(extra_field.get("type", "text"), ExtraField)
        schema_fields[key] = field_cls(
            required=required,
            error_messages={"required": f"{label} is required."},
        )

    return Schema.from_dict(schema_fields)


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
                "Please describe your request in at least {} characters.".format(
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
        try:
            submitted = json.loads(data.get("extra_fields") or "{}")
        except ValueError:
            submitted = None
        if not isinstance(submitted, dict):
            raise ValidationError(
                "Invalid extra fields payload.", field_name="extra_fields"
            )

        extra_fields_schema = _build_extra_fields_schema(data.get("category"))
        try:
            parsed = extra_fields_schema().load(submitted, unknown=EXCLUDE)
        except ValidationError as error:
            raise ValidationError(
                {f"extraFields.{key}": msgs for key, msgs in error.messages.items()}
            )

        data["extra_fields"] = parsed

    @cached_property
    def allowed_categories(self):
        """Allowed categories property."""
        return [c.get("key") for c in loaded_categories]
