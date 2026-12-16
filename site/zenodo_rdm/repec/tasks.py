# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc Celery tasks."""

from celery import shared_task

from zenodo_rdm.repec import api


@shared_task
def export_repec(archive_code=None):
    """Export one or all configured RePEc archives."""
    return api.export_repec(archive_code=archive_code)
