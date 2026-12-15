# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""User settings customizations."""


def remove_preferences_locale_field():
    """Remove the locale field from the profile preferences form.

    Zenodo does not offer a language choice in user preferences: the UI
    language is handled by invenio-i18n and Zenodo only configures a single
    locale. Remove the upstream field so it is neither rendered nor submitted,
    while leaving any locale value already stored in the user preferences
    untouched.
    """
    from invenio_userprofiles.forms import PreferencesForm

    if "locale" in PreferencesForm.__dict__:
        del PreferencesForm.locale
