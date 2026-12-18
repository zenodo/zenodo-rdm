# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc CLI commands."""

import click
from flask.cli import with_appcontext
from invenio_i18n import lazy_gettext as _

from zenodo_rdm.repec.tasks import export_repec


@click.group()
def repec():
    """RePEc integration commands."""


@repec.command("export")
@click.option(
    "-a",
    "--archive",
    "archive_code",
    type=str,
    default=None,
    help=_("Export only a specific admin-configured 3-character RePEc archive code."),
)
@click.option(
    "-c",
    "--community",
    "community_slug",
    type=str,
    default=None,
    help=_("Export only a specific opted-in community by slug."),
)
@with_appcontext
def export_command(archive_code, community_slug):
    """Export configured RePEc archives and opted-in communities."""
    try:
        summary = export_repec(archive_code=archive_code, community_slug=community_slug)
    except Exception as exc:
        raise click.ClickException(f"Error exporting RePEc archives: {exc}") from exc

    for key, stats in summary.items():
        click.secho(
            f"Exported RePEc:{key}: "
            f"{stats['records']} active, {stats['withdrawn']} withdrawn, "
            f"{stats['files_written']} file(s) updated.",
            fg="green",
        )
