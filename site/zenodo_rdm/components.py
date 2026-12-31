# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Custom Metadata component."""

from invenio_drafts_resources.services.records.components import ServiceComponent
from invenio_i18n import gettext as _
from marshmallow import ValidationError

from .related_redirect import FIELD, destination, redirect_landing_page


class CustomMetadataComponent(ServiceComponent):
    """Service component for custom metadata.

    This component comes in handy for migrations/custom updates for the Zenodo instance.
    """

    def _update_thesis_to_dissertation(self, record):
        """Update 'publication-thesis' to 'publication-dissertation'."""
        if record.metadata.get("resource_type", {}).get("id") == "publication-thesis":
            record.metadata["resource_type"]["id"] = "publication-dissertation"

    def create(self, identity, data=None, record=None, **kwargs):
        """Update record metadata."""
        self._update_thesis_to_dissertation(record)

    def update_draft(self, identity, data=None, record=None, **kwargs):
        """Update record metadata."""
        self._update_thesis_to_dissertation(record)

    def read(self, identity, record=None, **kwargs):
        """Handle optional public redirects."""
        redirect_landing_page(record)

    def publish(self, identity, draft=None, record=None, **kwargs):
        """Update record metadata."""
        self._update_thesis_to_dissertation(record)
        if record.get("custom_fields", {}).get(FIELD) and not destination(record):
            raise ValidationError(
                {
                    "custom_fields": {
                        FIELD: [
                            _(
                                "Use an HTTPS URL from Related works with a valid, "
                                "unblocked external domain."
                            )
                        ]
                    }
                }
            )

    def edit(self, identity, draft=None, record=None, **kwargs):
        """Update record metadata."""
        self._update_thesis_to_dissertation(record)
