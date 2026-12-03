# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for zenodo_rdm.subcommunities.request."""

from invenio_access.models import ActionUsers
from invenio_records_resources.services.uow import UnitOfWork

from zenodo_rdm.permissions import orcha_access_action
from zenodo_rdm.subcommunities.request import _enable_compare_metadata_if_orcha_owner


def _compare_metadata_check(community_id):
    from invenio_checks.models import CheckConfig

    return CheckConfig.query.filter_by(
        community_id=community_id, check_id="compare_metadata"
    ).one_or_none()


def test_enable_compare_metadata_if_orcha_owner(
    app, db, community, community_owner, UserFixture
):
    """The check is only enabled when an owner of the community has orcha-access."""
    other_user = UserFixture(
        email="orcha@inveniosoftware.org",
        password="password123",
        base_url="https://127.0.0.1:5000",
    )
    other_user.create(app, db)

    _enable_compare_metadata_if_orcha_owner(community, uow=UnitOfWork())
    assert _compare_metadata_check(community.id) is None

    # Granting orcha-access to a non-owner member does nothing.
    db.session.add(ActionUsers.allow(orcha_access_action, user_id=other_user.user.id))
    db.session.commit()
    _enable_compare_metadata_if_orcha_owner(community, uow=UnitOfWork())
    assert _compare_metadata_check(community.id) is None

    # Granting orcha-access to the owner enables the check.
    db.session.add(
        ActionUsers.allow(orcha_access_action, user_id=community_owner.user.id)
    )
    db.session.commit()
    _enable_compare_metadata_if_orcha_owner(community, uow=UnitOfWork())
    db.session.commit()

    check = _compare_metadata_check(community.id)
    assert check is not None
    assert check.enabled is True
