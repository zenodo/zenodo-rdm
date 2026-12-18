# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc Celery tasks."""

from celery import shared_task

from zenodo_rdm.repec import api


@shared_task
def export_repec(archive_code=None, community_slug=None):
    """Export configured RePEc archives and/or opted-in communities."""
    return api.export_repec(archive_code=archive_code, community_slug=community_slug)
