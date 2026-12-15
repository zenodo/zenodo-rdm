# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ownership transfer API views."""

from .resource import OwnershipTransferResource, OwnershipTransferResourceConfig


def create_api_blueprint(app):
    """Create the ownership transfer API blueprint."""
    return OwnershipTransferResource(OwnershipTransferResourceConfig()).as_blueprint()
