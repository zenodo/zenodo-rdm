# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test Zenodo ownership transfer receiver search privacy and opt-in pagination."""

import pytest
from invenio_rdm_records.proxies import current_rdm_records_service as records_service
from invenio_users_resources.proxies import current_users_service

BASE_URL = "https://127.0.0.1:5000"


def _user(UserFixture, app, db, name, **overrides):
    """Create a user with the given preferences and profile."""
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


def _index_users():
    """Index queued users and refresh the users alias."""
    current_users_service.indexer.process_bulk_queue()
    current_users_service.record_cls.index.refresh()


@pytest.fixture()
def record(running_app, uploader, minimal_record):
    """Published record owned by the uploader."""
    minimal_record["files"]["enabled"] = False
    draft = records_service.create(uploader.identity, minimal_record)
    return records_service.publish(uploader.identity, draft.id)


def _search(identity, record, query, size=10):
    """Search eligible receivers for the record."""
    return records_service.ownership_transfer.search_ownership_transfer_users(
        identity, record.id, q=query, size=size
    )["hits"]["hits"]


def test_receiver_search_filter_targets_opt_in():
    """The index filter narrows candidates to users who opted in."""
    from zenodo_rdm.ownership_transfer.requests import ZenodoOwnershipTransfer

    assert ZenodoOwnershipTransfer.receiver_search_filter().to_dict() == {
        "term": {"preferences.accept_ownership_transfers": True}
    }


def test_search_hides_restricted_profiles(record, uploader, UserFixture, app, db):
    """Restricted profiles are hidden by exact username/email and full name."""
    restricted = _user(
        UserFixture,
        app,
        db,
        "hiddensearch",
        preferences={
            "visibility": "restricted",
            "email_visibility": "public",
            "accept_ownership_transfers": True,
        },
        user_profile={
            "full_name": "Hidden Search Profile",
            "affiliations": "Secret Org",
        },
    )
    _index_users()

    for query in (
        restricted.username,
        "Hidden Search Profile",
        restricted.user.email,
    ):
        assert _search(uploader.identity, record, query) == []


def test_search_returns_more_than_ten_eligible(record, uploader, UserFixture, app, db):
    """More than ten opted-in public matches are returned when requested."""
    receivers = [
        _user(
            UserFixture,
            app,
            db,
            f"matchuser{i}",
            preferences={"accept_ownership_transfers": True},
            user_profile={"full_name": "Pagination Zenodo Match"},
        )
        for i in range(12)
    ]
    _index_users()

    hits = _search(uploader.identity, record, "Pagination Zenodo Match", size=20)
    assert {hit["id"] for hit in hits} == {
        str(receiver.user.id) for receiver in receivers
    }


def test_opted_out_higher_ranked_do_not_hide_opted_in(
    record, uploader, UserFixture, app, db
):
    """Opted-out matches are excluded in the index query, not just post-filtered."""
    for i in range(12):
        _user(
            UserFixture,
            app,
            db,
            f"optoutfilter{i}",
            user_profile={"full_name": "optoutfilter target"},
        )
    eligible = _user(
        UserFixture,
        app,
        db,
        "lateroptin",
        preferences={"accept_ownership_transfers": True},
        user_profile={"full_name": "optoutfilter target"},
    )
    _index_users()

    hits = _search(uploader.identity, record, "optoutfilter target")
    assert [hit["id"] for hit in hits] == [str(eligible.user.id)]
