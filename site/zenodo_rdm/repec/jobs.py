# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc scheduled jobs."""

from invenio_i18n import lazy_gettext as _
from invenio_jobs.jobs import JobType

from zenodo_rdm.repec.tasks import export_repec


class ExportRePEc(JobType):
    """Scheduled job to rebuild configured and opted-in RePEc ReDIF archives.

    Operators schedule a recurring run of ``repec_export`` through the enabled
    ``invenio-jobs`` admin UI on deployment and verify the first run completes.
    """

    task = export_repec
    description = _("Generate ReDIF metadata trees for configured RePEc archives")
    title = _("Export RePEc Archives")
    id = "repec_export"

    @classmethod
    def build_task_arguments(cls, job_obj, since=None, **kwargs):
        """Generate default job arguments."""
        return {
            "archive_code": kwargs.get("archive_code"),
            "community_slug": kwargs.get("community_slug"),
        }
