# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test the order of search results.

Four records, published in this order:

    "Glacier best"  verified user
    "Glacier good"  Alice (not verified)
    "Glacier okay"  Bob (not verified)
    "Glacier weak"  verified user

BEST_MATCH_QUERY makes "best" the best match, then "good", "okay" and "weak".
"""

from copy import deepcopy
from datetime import datetime, timezone

import pytest
from invenio_rdm_records.proxies import current_rdm_records_service as records_service

VERIFIED_BEST = "Glacier best"
ALICE_GOOD = "Glacier good"
BOB_OKAY = "Glacier okay"
VERIFIED_WEAK = "Glacier weak"

BEST_MATCH_QUERY = "best^1000 OR good^100 OR okay^10 OR weak"


@pytest.fixture(scope="module")
def app_config(app_config):
    """Application config."""
    app_config["RDM_SEARCH_SORT_BY_VERIFIED"] = True
    return app_config


@pytest.fixture()
def create_user(UserFixture, app, db):
    """Factory: create a verified or not verified user."""

    def _create(email, is_verified):
        user = UserFixture(email=email, password="password")
        user.create(app, db)
        if is_verified:
            user.user.verified_at = datetime.now(timezone.utc)
        else:
            user.user.verified_at = None
        db.session.commit()
        return user

    return _create


@pytest.fixture()
def verified_user(create_user):
    """Verified user."""
    return create_user("verified@example.org", is_verified=True)


@pytest.fixture()
def alice(create_user):
    """User who is not verified yet."""
    return create_user("alice@example.org", is_verified=False)


@pytest.fixture()
def bob(create_user):
    """Another user who is not verified yet."""
    return create_user("bob@example.org", is_verified=False)


@pytest.fixture()
def publish_record(running_app, minimal_record):
    """Factory: publish a record with the given title, owned by the given user."""

    def _publish(user, title):
        data = deepcopy(minimal_record)
        data["files"] = {"enabled": False}
        data["metadata"]["title"] = title
        draft = records_service.create(user.identity, data)
        record = records_service.publish(user.identity, draft.id)
        records_service.indexer.index(record._record, arguments={"refresh": True})
        return record

    return _publish


@pytest.fixture()
def records(search_clear, publish_record, verified_user, alice, bob):
    """Publish the four records, from oldest to newest."""
    publish_record(verified_user, VERIFIED_BEST)
    publish_record(alice, ALICE_GOOD)
    publish_record(bob, BOB_OKAY)
    publish_record(verified_user, VERIFIED_WEAK)


@pytest.fixture()
def search_titles(test_app, client):
    """Factory: search records and return their titles in order."""
    search_url = f"{test_app.config['SITE_API_URL']}/records"

    def _search(**params):
        res = client.get(search_url, query_string=params)
        assert res.status_code == 200
        return [hit["metadata"]["title"] for hit in res.json["hits"]["hits"]]

    return _search


def test_anonymous_visitor(records, search_titles):
    """Verified records first, then the rest."""
    assert search_titles(q=BEST_MATCH_QUERY, sort="bestmatch") == [
        VERIFIED_BEST,
        VERIFIED_WEAK,
        ALICE_GOOD,
        BOB_OKAY,
    ]
    assert search_titles(sort="newest") == [
        VERIFIED_WEAK,
        VERIFIED_BEST,
        BOB_OKAY,
        ALICE_GOOD,
    ]


def test_verified_user(records, verified_user, client, search_titles):
    """A verified user gets the same order as an anonymous visitor."""
    verified_user.api_login(client)

    assert search_titles(q=BEST_MATCH_QUERY, sort="bestmatch") == [
        VERIFIED_BEST,
        VERIFIED_WEAK,
        ALICE_GOOD,
        BOB_OKAY,
    ]
    assert search_titles(sort="newest") == [
        VERIFIED_WEAK,
        VERIFIED_BEST,
        BOB_OKAY,
        ALICE_GOOD,
    ]


def test_unverified_user_sees_own_records_with_verified_ones(
    records, alice, client, search_titles
):
    """Alice's record is placed among the verified records, not above them."""
    alice.api_login(client)

    assert search_titles(q=BEST_MATCH_QUERY, sort="bestmatch") == [
        VERIFIED_BEST,
        ALICE_GOOD,
        VERIFIED_WEAK,
        BOB_OKAY,
    ]
    assert search_titles(sort="newest") == [
        VERIFIED_WEAK,
        ALICE_GOOD,
        VERIFIED_BEST,
        BOB_OKAY,
    ]


def test_other_unverified_user(records, bob, client, search_titles):
    """Bob gets his own record with the verified ones, but not Alice's."""
    bob.api_login(client)

    assert search_titles(q=BEST_MATCH_QUERY, sort="bestmatch") == [
        VERIFIED_BEST,
        BOB_OKAY,
        VERIFIED_WEAK,
        ALICE_GOOD,
    ]
    assert search_titles(sort="newest") == [
        VERIFIED_WEAK,
        BOB_OKAY,
        VERIFIED_BEST,
        ALICE_GOOD,
    ]


def test_search_finds_the_same_records(records, alice, client, search_titles):
    """The order changes, but not which records are found."""
    alice.api_login(client)

    assert search_titles(q="okay", sort="newest") == [BOB_OKAY]
    assert search_titles(q="okay", sort="bestmatch") == [BOB_OKAY]
