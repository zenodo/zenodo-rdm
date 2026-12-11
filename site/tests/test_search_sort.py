# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test the sorting of search results."""

from copy import deepcopy
from datetime import datetime, timezone

import pytest
from invenio_rdm_records.proxies import current_rdm_records_service as records_service

SNOW_TITLE = "Glacier snow"
ICE_TITLE = "Glacier ice"
WATER_TITLE = "Glacier water"

# Text scores vary a bit between runs, so boosts make one title a clearly better match
ICE_OVER_SNOW = "glacier OR ice^5 OR water^25"
SNOW_OVER_ICE = "glacier OR snow^5 OR water^25"


@pytest.fixture(scope="module")
def app_config(app_config):
    """Application config."""
    app_config["RDM_SEARCH_SORT_BY_VERIFIED"] = True
    return app_config


@pytest.fixture()
def search_url(test_app):
    """Search API URL."""
    host = test_app.config["SITE_API_URL"]
    return f"{host}/records"


@pytest.fixture()
def create_user(UserFixture, app, db):
    """Factory: create a user."""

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
def snow_user(create_user):
    """Owner of the snow record."""
    return create_user("snow@example.org", is_verified=True)


@pytest.fixture()
def ice_user(create_user):
    """Owner of the ice record."""
    return create_user("ice@example.org", is_verified=False)


@pytest.fixture()
def water_user(create_user):
    """Owner of the water record."""
    return create_user("water@example.org", is_verified=False)


@pytest.fixture()
def publish_record_as(running_app, minimal_record):
    """Factory: publish a record owned by the given user."""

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
def records_by_owner(
    search_clear,
    publish_record_as,
    snow_user,
    ice_user,
    water_user,
):
    """Publish one record per user, from oldest to newest."""
    publish_record_as(snow_user, SNOW_TITLE)
    publish_record_as(ice_user, ICE_TITLE)
    publish_record_as(water_user, WATER_TITLE)


@pytest.fixture()
def search_titles(client, search_url):
    """Factory: search records and return the titles in the order they come."""

    def _search(**params):
        res = client.get(search_url, query_string=params)
        assert res.status_code == 200
        return [hit["metadata"]["title"] for hit in res.json["hits"]["hits"]]

    return _search


@pytest.mark.parametrize(
    "params",
    [
        {"sort": "newest"},
        {"q": "glacier", "sort": "newest"},
        {"q": ICE_OVER_SNOW, "sort": "bestmatch"},
    ],
)
def test_sort_for_owner(records_by_owner, ice_user, client, search_titles, params):
    """Test the results of an owner."""
    ice_user.api_login(client)

    assert search_titles(**params) == [
        ICE_TITLE,
        SNOW_TITLE,
        WATER_TITLE,
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"q": "glacier", "sort": "oldest"},
        {"q": SNOW_OVER_ICE, "sort": "bestmatch"},
    ],
)
def test_sort_for_owner_other_order(
    records_by_owner, ice_user, client, search_titles, params
):
    """Test the results of an owner when another record comes first."""
    ice_user.api_login(client)

    assert search_titles(**params) == [
        SNOW_TITLE,
        ICE_TITLE,
        WATER_TITLE,
    ]


def test_sort_keeps_query(records_by_owner, ice_user, client, search_titles):
    """Test that sorting does not add results."""
    ice_user.api_login(client)

    assert search_titles(q="snow", sort="newest") == [SNOW_TITLE]
    assert search_titles(q="snow", sort="bestmatch") == [SNOW_TITLE]


@pytest.mark.parametrize(
    "params",
    [
        {"q": "glacier", "sort": "newest"},
        {"q": ICE_OVER_SNOW, "sort": "bestmatch"},
    ],
)
@pytest.mark.parametrize("is_logged_in", [False, True])
def test_sort_for_other_users(
    records_by_owner, snow_user, client, search_titles, is_logged_in, params
):
    """Test the results of other users."""
    if is_logged_in:
        snow_user.api_login(client)

    assert search_titles(**params) == [
        SNOW_TITLE,
        WATER_TITLE,
        ICE_TITLE,
    ]
