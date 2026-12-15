# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test Zenodo ownership transfer receiver opt-in rules."""

import pytest
from invenio_access.utils import get_identity
from invenio_db import db
from invenio_rdm_records.proxies import current_rdm_records_service as records_service
from invenio_requests import current_requests_service
from marshmallow import ValidationError

BASE_URL = "https://127.0.0.1:5000"


def _user(UserFixture, app, db, name, **overrides):
    """Create a user with the given preferences."""
    preferences = {
        "visibility": "public",
        "email_visibility": "restricted",
        **overrides.pop("preferences", {}),
    }
    params = {
        "email": f"{name}@inveniosoftware.org",
        "username": name,
        "password": name,
        "preferences": preferences,
        "active": True,
        "confirmed": True,
        "base_url": BASE_URL,
    }
    params.update(overrides)
    user = UserFixture(**params)
    user.create(app, db)
    return user


@pytest.fixture()
def receiver(UserFixture, app, db):
    """User with a public profile who accepts ownership transfers."""
    return _user(
        UserFixture,
        app,
        db,
        "receiver",
        preferences={"accept_ownership_transfers": True},
    )


@pytest.fixture()
def optout_user(UserFixture, app, db):
    """User with a public profile who did not opt in."""
    return _user(UserFixture, app, db, "optout")


@pytest.fixture()
def hidden_user(UserFixture, app, db):
    """User who opted in but has a hidden profile."""
    return _user(
        UserFixture,
        app,
        db,
        "hidden",
        preferences={
            "visibility": "restricted",
            "accept_ownership_transfers": True,
        },
    )


@pytest.fixture()
def inactive_user(UserFixture, app, db):
    """User who opted in but is inactive."""
    return _user(
        UserFixture,
        app,
        db,
        "inactive",
        active=False,
        preferences={"accept_ownership_transfers": True},
    )


@pytest.fixture()
def record(running_app, uploader, minimal_record):
    """Published record owned by the uploader."""
    minimal_record["files"]["enabled"] = False
    draft = records_service.create(uploader.identity, minimal_record)
    return records_service.publish(uploader.identity, draft.id)


def _request(identity, record, receiver):
    """Request a transfer of the record to the receiver."""
    return records_service.ownership_transfer.request_ownership_transfer(
        identity, record.id, {"receiver": str(receiver.user.id)}
    )


def _search(identity, record, query):
    """Search eligible receivers for the record."""
    return records_service.ownership_transfer.search_ownership_transfer_users(
        identity, record.id, q=query
    )["hits"]["hits"]


def test_optin_user_can_receive_transfer(record, uploader, receiver):
    """An opted-in user with a public profile is found and can receive."""
    hits = _search(uploader.identity, record, "receiver")
    assert [hit["id"] for hit in hits] == [str(receiver.user.id)]

    result = _request(uploader.identity, record, receiver)
    assert result["status"] == "submitted"
    assert result["type"] == "ownership-transfer"

    accepted = current_requests_service.execute_action(
        get_identity(receiver.user), result["id"], "accept"
    )
    assert accepted["status"] == "accepted"
    updated = records_service.record_cls.pid.resolve(record.id)
    assert str(updated.parent.access.owned_by.owner_id) == str(receiver.user.id)


def test_receiver_must_opt_in_and_be_public(
    record, uploader, optout_user, hidden_user
):
    """Users who did not opt in, or have a hidden profile, are rejected."""
    for candidate in (optout_user, hidden_user):
        assert _search(uploader.identity, record, candidate.username) == []
        with pytest.raises(ValidationError, match="cannot receive"):
            _request(uploader.identity, record, candidate)


def test_inactive_optin_user_is_not_eligible(record, uploader, inactive_user):
    """An inactive opted-in user is neither offered nor accepted."""
    assert _search(uploader.identity, record, inactive_user.username) == []
    with pytest.raises(ValidationError, match="cannot receive"):
        _request(uploader.identity, record, inactive_user)


def test_hidden_after_selection_rejects_acceptance(record, uploader, receiver, db):
    """A receiver that hides their profile after selection cannot accept."""
    result = _request(uploader.identity, record, receiver)
    original_preferences = dict(receiver.user.preferences)
    receiver.user.preferences = {
        **receiver.user.preferences,
        "visibility": "restricted",
        "accept_ownership_transfers": True,
    }
    db.session.commit()
    try:
        assert _search(uploader.identity, record, "receiver") == []
        with pytest.raises(ValidationError, match="cannot receive"):
            current_requests_service.execute_action(
                get_identity(receiver.user), result["id"], "accept"
            )
    finally:
        receiver.user.preferences = original_preferences
        db.session.commit()
