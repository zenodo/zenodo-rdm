# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""User preferences schema with the ownership transfer opt-in."""

from invenio_app_rdm.users.schemas import UserPreferencesNotificationsSchema
from marshmallow import fields


class ZenodoUserPreferencesSchema(UserPreferencesNotificationsSchema):
    """InvenioRDM preferences plus the ownership transfer opt-in.

    Only declares the field so it can be stored: whether a user can actually
    receive transfers also depends on a public profile, which is checked
    where the preference is read (see
    ``zenodo_rdm.ownership_transfer.requests.ZenodoOwnershipTransfer``).
    """

    accept_ownership_transfers = fields.Boolean(load_default=False)
