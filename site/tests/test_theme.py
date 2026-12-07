# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test theme helpers."""

import pytest

from zenodo_rdm.theme.ext import seasonal_theme


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, None),
        ("christmas", "christmas"),
        ("unknown-season", None),
    ],
)
def test_seasonal_theme(app, monkeypatch, value, expected):
    """Only supported seasonal themes are reported as active."""
    monkeypatch.setitem(app.config, "ZENODO_SEASONAL_THEME", value)
    with app.app_context():
        assert seasonal_theme() == expected
