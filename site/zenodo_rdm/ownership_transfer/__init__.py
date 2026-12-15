# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Record ownership transfer requests.

The current owner of a record asks another user to take it over. The
receiver has to opt in via the ``accept_ownership_transfers`` preference and
have a public profile, otherwise no request can target them.
"""

from .forms import patch_preferences_form

patch_preferences_form()
