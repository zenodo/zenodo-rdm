# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test the ownership transfer opt-in inside the profile preferences form."""

import re

import pytest

# The test session cookie is bound to this domain.
BASE_URL = "https://127.0.0.1:5000"
PROFILE_URL = f"{BASE_URL}/account/settings/profile"

TOGGLE = "preferences-accept_ownership_transfers"


@pytest.fixture()
def user(UserFixture, app, db):
    """User whose profile visibility the tests change."""
    u = UserFixture(
        email="optin@inveniosoftware.org",
        password="optin",
        preferences={"visibility": "public", "email_visibility": "restricted"},
        base_url=BASE_URL,
    )
    u.create(app, db)
    return u


def _preferences_data(user, **overrides):
    """POST data for the upstream preferences form."""
    data = {
        "submit": "preferences",
        "preferences-visibility": user.user.preferences.get("visibility"),
        "preferences-email_visibility": user.user.preferences.get(
            "email_visibility", "restricted"
        ),
    }
    data.update(overrides)
    return data


def _set_visibility(user, db, visibility):
    user.user.preferences = {**user.user.preferences, "visibility": visibility}
    db.session.commit()


def test_profile_page_shows_toggle_in_preferences(test_app, client, user):
    """The toggle renders inside Preferences, replacing the locale field."""
    client = user.login(client)
    res = client.get(PROFILE_URL)
    assert res.status_code == 200
    assert b"Allow ownership transfer requests" in res.data
    assert b"preferences-locale" not in res.data


def test_toggle_disabled_when_hidden(test_app, client, db, user):
    """The page disables the toggle while the profile visibility is hidden."""
    _set_visibility(user, db, "restricted")
    client = user.login(client)
    res = client.get(PROFILE_URL)
    assert res.status_code == 200
    # Wiring script: disables the toggle for "restricted" and re-enables
    # it live when Public is selected.
    assert b"preferences-accept_ownership_transfers" in res.data
    assert b"preferences-visibility" in res.data
    assert b"transferInput.disabled" in res.data


def test_enable_with_public_profile(test_app, client, db, user):
    """A public profile can opt in and out."""
    client = user.login(client)

    res = client.post(PROFILE_URL, data=_preferences_data(user, **{TOGGLE: "y"}))
    assert res.status_code == 303
    assert user.user.preferences["accept_ownership_transfers"] is True

    res = client.post(PROFILE_URL, data=_preferences_data(user))
    assert res.status_code == 303
    assert user.user.preferences["accept_ownership_transfers"] is False


def test_cannot_enable_with_hidden_profile(test_app, client, db, user):
    """Hiding the profile auto-clears the toggle instead of failing."""
    user.user.preferences = {
        **user.user.preferences,
        "visibility": "restricted",
        "accept_ownership_transfers": True,
    }
    db.session.commit()
    client = user.login(client)

    res = client.post(
        PROFILE_URL,
        data={
            "submit": "preferences",
            "preferences-visibility": "restricted",
            "preferences-email_visibility": "restricted",
            TOGGLE: "y",
        },
    )
    assert res.status_code == 303
    assert user.user.preferences.get("accept_ownership_transfers") is False


def test_toggle_requires_login(test_app, client):
    """Anonymous users are redirected to log in."""
    res = client.get(PROFILE_URL)
    assert res.status_code in (302, 401)


def test_disabled(test_app, client, user):
    """The toggle is gone when the feature is disabled; posts are ignored."""
    test_app.config["ZENODO_OWNERSHIP_TRANSFER_ENABLED"] = False
    try:
        client = user.login(client)
        res = client.get(PROFILE_URL)
        assert b"Allow ownership transfer requests" not in res.data

        res = client.post(PROFILE_URL, data=_preferences_data(user, **{TOGGLE: "y"}))
        assert res.status_code == 303
        assert not user.user.preferences.get("accept_ownership_transfers")
    finally:
        test_app.config["ZENODO_OWNERSHIP_TRANSFER_ENABLED"] = True


def test_csrf(test_app, client, user):
    """With CSRF on, only the rendered token is accepted."""
    client = user.login(client)  # before enabling CSRF, which the login form needs
    test_app.config["WTF_CSRF_ENABLED"] = True
    try:
        res = client.post(PROFILE_URL, data=_preferences_data(user, **{TOGGLE: "y"}))
        assert res.status_code == 200
        assert not user.user.preferences.get("accept_ownership_transfers")

        page = client.get(PROFILE_URL).get_data(as_text=True)
        token = re.search(
            r'name="preferences-csrf_token"[^>]*value="([^"]+)"', page
        ).group(1)
        res = client.post(
            PROFILE_URL,
            data={
                **_preferences_data(user, **{TOGGLE: "y"}),
                "preferences-csrf_token": token,
            },
        )
        assert res.status_code == 303
        assert user.user.preferences["accept_ownership_transfers"] is True
    finally:
        test_app.config["WTF_CSRF_ENABLED"] = False
