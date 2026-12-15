# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo ownership transfer request type."""

from invenio_rdm_records.requests.ownership_transfer import OwnershipTransfer
from invenio_search.engine import dsl


class ZenodoOwnershipTransfer(OwnershipTransfer):
    """Ownership transfer type with Zenodo's receiver opt-in rule.

    Only users with a public profile who explicitly enabled the
    ``accept_ownership_transfers`` preference can receive transfer requests.
    Configured via ``RDM_OWNERSHIP_TRANSFER_REQUEST_CLS``.
    """

    @classmethod
    def receiver_allowed(cls, user):
        """Return True if the user may receive ownership transfer requests."""
        if not super().receiver_allowed(user):
            return False
        prefs = getattr(user, "preferences", None) or {}
        return bool(
            prefs.get("accept_ownership_transfers", False)
            and prefs.get("visibility", "restricted") == "public"
        )

    @classmethod
    def receiver_search_filter(cls):
        """Narrow indexed receiver candidates to users opted in to transfers."""
        return dsl.Q("term", **{"preferences.accept_ownership_transfers": True})
