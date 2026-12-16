# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc CLI commands."""

import click
from flask.cli import with_appcontext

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
    help="Export only a specific 3-character RePEc archive code.",
)
@with_appcontext
def export_command(archive_code):
    """Export configured RePEc archive(s) to the RePEc storage bucket."""
    try:
        summary = export_repec(archive_code=archive_code)
    except Exception as exc:
        raise click.ClickException(f"Error exporting RePEc archives: {exc}") from exc

    for code, stats in summary.items():
        click.secho(
            f"Exported RePEc:{code}: "
            f"{stats['records']} active, {stats['withdrawn']} withdrawn, "
            f"{stats['files_written']} file(s) updated.",
            fg="green",
        )
