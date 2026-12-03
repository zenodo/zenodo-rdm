# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for zenodo_rdm.permissions."""

from invenio_access.models import ActionRoles, ActionUsers
from invenio_accounts.models import Role

from zenodo_rdm.permissions import get_orcha_access_user_ids, orcha_access_action


def _create_user(UserFixture, app, db, email):
    u = UserFixture(email=email, password="password123", base_url="https://127.0.0.1:5000")
    u.create(app, db)
    return u.user


def test_get_orcha_access_user_ids_no_grants(app, db):
    """No grants at all means no one has access."""
    assert get_orcha_access_user_ids() == set()


def test_get_orcha_access_user_ids_direct_user_grant(UserFixture, app, db):
    """A direct ActionUsers allow grant is picked up."""
    user = _create_user(UserFixture, app, db, "orcha@inveniosoftware.org")
    db.session.add(ActionUsers.allow(orcha_access_action, user_id=user.id))
    db.session.commit()

    assert user.id in get_orcha_access_user_ids()


def test_get_orcha_access_user_ids_role_grant(UserFixture, app, db):
    """A role-based allow grant expands to all of that role's members."""
    member = _create_user(UserFixture, app, db, "orcha-role-member@inveniosoftware.org")
    non_member = _create_user(
        UserFixture, app, db, "orcha-role-outsider@inveniosoftware.org"
    )

    role = Role(name="orcha-user-role-grant-test")
    db.session.add(role)
    db.session.add(ActionRoles.allow(orcha_access_action, role=role))
    db.session.commit()

    datastore = app.extensions["security"].datastore
    datastore.add_role_to_user(member, role)
    db.session.commit()

    user_ids = get_orcha_access_user_ids()
    assert member.id in user_ids
    assert non_member.id not in user_ids


def test_get_orcha_access_user_ids_explicit_deny_overrides_role_grant(
    UserFixture, app, db
):
    """An explicit per-user deny overrides an allow granted via their role."""
    denied_member = _create_user(UserFixture, app, db, "orcha-denied@inveniosoftware.org")
    allowed_member = _create_user(
        UserFixture, app, db, "orcha-allowed@inveniosoftware.org"
    )

    role = Role(name="orcha-user-deny-test")
    db.session.add(role)
    db.session.add(ActionRoles.allow(orcha_access_action, role=role))
    db.session.commit()

    datastore = app.extensions["security"].datastore
    datastore.add_role_to_user(denied_member, role)
    datastore.add_role_to_user(allowed_member, role)
    db.session.commit()

    db.session.add(ActionUsers.deny(orcha_access_action, user_id=denied_member.id))
    db.session.commit()

    user_ids = get_orcha_access_user_ids()
    assert allowed_member.id in user_ids
    assert denied_member.id not in user_ids
