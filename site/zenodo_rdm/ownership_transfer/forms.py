# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo tweaks to the upstream profile preferences form.

The ownership transfer opt-in lives inside the Preferences form (instead of
a separate section) and the locale preference is removed. This patches the
upstream classes in place, so the upstream view and template pick it up
without forking the package.
"""

from flask import current_app
from invenio_i18n import lazy_gettext as _
from invenio_userprofiles import forms as userprofile_forms
from invenio_userprofiles.models import UserProfileProxy
from wtforms import BooleanField

_PREFERENCE = "accept_ownership_transfers"


def patch_preferences_form():
    """Add the opt-in to PreferencesForm and drop the locale field."""
    PreferencesForm = userprofile_forms.PreferencesForm

    PreferencesForm.accept_ownership_transfers = BooleanField(
        _("Allow ownership transfer requests"),
        description=_(
            "Allow other users to create record ownership transfer requests "
            "where you are the recipient. If disabled, no ownership transfer "
            "request can target you. Available only when Profile visibility "
            "is Public."
        ),
        default=False,
    )

    # The locale preference is removed; the toggle takes its place.
    if hasattr(PreferencesForm, "locale"):
        del PreferencesForm.locale

    _base_process = PreferencesForm.process

    def process(self, formdata=None, obj=None, data=None, extra_filters=None, **kwargs):
        """Process, hiding the toggle when the feature is disabled."""
        _base_process(
            self,
            formdata=formdata,
            obj=obj,
            data=data,
            extra_filters=extra_filters,
            **kwargs,
        )
        if not current_app.config.get("ZENODO_OWNERSHIP_TRANSFER_ENABLED", False):
            self._fields.pop(_PREFERENCE, None)

    PreferencesForm.process = process

    def validate(self, *args, **kwargs):
        """Validate, auto-clearing the toggle while the profile is hidden.

        Hidden wins: submitting private + enabled in one save coerces the
        toggle off instead of failing, so the save always succeeds.
        """
        if _PREFERENCE in self._fields:
            try:
                visibility = self.visibility.data
            except AttributeError:
                visibility = None
            if visibility == "restricted":
                self.accept_ownership_transfers.data = False
        return super(PreferencesForm, self).validate(*args, **kwargs)

    PreferencesForm.validate = validate

    if _PREFERENCE not in UserProfileProxy._preferences_attrs:
        UserProfileProxy._preferences_attrs.append(_PREFERENCE)
