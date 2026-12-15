# SPDX-FileCopyrightText: 2023-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo RDM entrypoint."""

from .users import remove_preferences_locale_field

remove_preferences_locale_field()
