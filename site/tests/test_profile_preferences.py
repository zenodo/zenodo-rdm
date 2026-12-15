# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test the profile preferences settings page."""

from invenio_userprofiles.forms import PreferencesForm

BASE_URL = "https://127.0.0.1:5000"
PROFILE_URL = f"{BASE_URL}/account/settings/profile"


def test_preferences_form_has_no_locale_field(app):
    """The preferences form does not include the upstream locale field."""
    with app.test_request_context():
        form = PreferencesForm()
        assert "locale" not in form._fields


def test_profile_page_does_not_render_preferences_locale(client, test_user):
    """The profile settings page no longer shows a preferences locale field."""
    client = test_user.login(client)
    res = client.get(PROFILE_URL)
    assert res.status_code == 200
    assert b"Preferences locale" not in res.data
    assert b"preferences-locale" not in res.data
