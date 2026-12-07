# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM Theme module."""

from flask import current_app
from invenio_administration.permissions import administration_permission

SEASONAL_THEMES = ("christmas",)
"""Seasonal themes with a template in ``zenodo_rdm/seasonal/<name>.html``."""


def seasonal_theme():
    """Return the active seasonal theme (``ZENODO_SEASONAL_THEME``), or None."""
    season = current_app.config.get("ZENODO_SEASONAL_THEME")
    return season if season in SEASONAL_THEMES else None


class ZenodoTheme:
    """Zenodo Theme extension."""

    def __init__(self, app=None):
        """Extension initialization."""
        if app:
            self.init_app(app)

    def init_app(self, app):
        """Flask application initialization."""
        app.extensions["zenodo-theme"] = self
        app.jinja_env.globals["is_admin"] = administration_permission.can
        app.jinja_env.globals["seasonal_theme"] = seasonal_theme

        season = app.config.get("ZENODO_SEASONAL_THEME")
        if season and season not in SEASONAL_THEMES:
            app.logger.warning(
                "Ignoring unknown ZENODO_SEASONAL_THEME %r (supported: %s).",
                season,
                ", ".join(SEASONAL_THEMES),
            )
