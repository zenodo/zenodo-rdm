# SPDX-FileCopyrightText: 2023 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Implements the schemas for the support form of ZenodoRDM."""

from flask import current_app
from marshmallow import RAISE, Schema, ValidationError, fields, validate, validates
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
    recordLink = SanitizedUnicode(validate=validate.Length(max=500))
    sysInfo = fields.Boolean()
    files = fields.List(fields.Raw(type="file"))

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

    @cached_property
    def allowed_categories(self):
        """Allowed categories property."""
        return [c.get("key") for c in loaded_categories]
