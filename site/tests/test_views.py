# SPDX-FileCopyrightText: 2025-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test views."""

from datetime import datetime, timedelta

import pytest
from flask.ctx import _cv_request
from flask.globals import request_ctx
from invenio_access.permissions import system_identity
from invenio_cache import current_cache
from invenio_communities.proxies import current_communities
from invenio_search.api import dsl

from zenodo_rdm.theme.api import cache_key, latest_blog_posts
from zenodo_rdm.theme.tasks import warm_frontpage_cache

SAMPLE_ATOM_FEED = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Zenodo Blog</title>
  <entry>
    <title>Zenodo's new features</title>
    <link href="https://blog.zenodo.org/2026/12/01/features/" rel="alternate"/>
    <updated>2026-12-01T00:00:00Z</updated>
  </entry>
  <entry>
    <title>Exciting events coming soon</title>
    <link href="https://blog.zenodo.org/2026/05/21/events/" rel="alternate"/>
    <updated>2026-05-21T00:00:00Z</updated>
  </entry>
</feed>
"""

MALFORMED_DATE_ATOM_FEED = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Zenodo Blog</title>
  <entry>
    <title>Zenodo's new features</title>
    <link href="https://blog.zenodo.org/2026/12/01/features/" rel="alternate"/>
    <updated>not-a-valid-date</updated>
  </entry>
  <entry>
    <title>Exciting events coming soon</title>
    <link href="https://blog.zenodo.org/2026/05/21/events/" rel="alternate"/>
    <updated>2026-05-21T00:00:00Z</updated>
  </entry>
</feed>
"""

NON_ATOM_RESPONSE_BODY = "<html><body>Temporarily unavailable</body></html>"


def _mock_blog_feed_response(mocker, content=SAMPLE_ATOM_FEED, raise_error=None):
    """Mock ``requests.get`` for the blog feed fetch."""
    if raise_error is not None:
        return mocker.patch(
            "zenodo_rdm.theme.api.requests.get", side_effect=raise_error
        )

    response = mocker.Mock()
    response.status_code = 200
    response.content = content.encode("utf-8")
    response.headers = {}
    response.raise_for_status = mocker.Mock()
    return mocker.patch("zenodo_rdm.theme.api.requests.get", return_value=response)


@pytest.fixture()
def mock_blog_feed(mocker):
    """Mock the blog feed fetch so homepage tests never reach the network."""
    _mock_blog_feed_response(mocker)


def test_latest_blog_posts_parses_feed(test_app, mocker):
    """Latest blog posts are parsed from the Atom feed and cached."""
    current_cache.delete(cache_key("latest-blog-posts"))
    _mock_blog_feed_response(mocker)

    posts = latest_blog_posts(refresh_cache=True)

    assert posts == [
        {
            "title": "Zenodo's new features",
            "url": "https://blog.zenodo.org/2026/12/01/features/",
            "date": "01 December 2026",
        },
        {
            "title": "Exciting events coming soon",
            "url": "https://blog.zenodo.org/2026/05/21/events/",
            "date": "21 May 2026",
        },
    ]
    assert current_cache.get(cache_key("latest-blog-posts")) == posts


def test_latest_blog_posts_falls_back_to_cache_on_error(test_app, mocker):
    """A failed feed fetch falls back to the last cached value."""
    key = cache_key("latest-blog-posts")
    stale_posts = [
        {
            "title": "Old post",
            "url": "https://blog.zenodo.org/old/",
            "date": "01 January 2020",
        }
    ]
    current_cache.set(key, stale_posts, timeout=60)
    _mock_blog_feed_response(mocker, raise_error=ConnectionError("unreachable"))

    assert latest_blog_posts(refresh_cache=True) == stale_posts


def test_latest_blog_posts_falls_back_to_empty_without_cache(test_app, mocker):
    """A failed feed fetch with no prior cache returns an empty list."""
    current_cache.delete(cache_key("latest-blog-posts"))
    _mock_blog_feed_response(mocker, raise_error=ConnectionError("unreachable"))

    assert latest_blog_posts(refresh_cache=True) == []


def test_latest_blog_posts_falls_back_on_non_atom_root(test_app, mocker):
    """A 200 response with a non-Atom root doesn't overwrite the good cache."""
    key = cache_key("latest-blog-posts")
    stale_posts = [
        {
            "title": "Old post",
            "url": "https://blog.zenodo.org/old/",
            "date": "01 January 2020",
        }
    ]
    current_cache.set(key, stale_posts, timeout=60)
    _mock_blog_feed_response(mocker, content=NON_ATOM_RESPONSE_BODY)

    assert latest_blog_posts(refresh_cache=True) == stale_posts
    assert current_cache.get(key) == stale_posts


def test_latest_blog_posts_renews_ttl_after_failed_refresh(test_app, mocker):
    """A failed refresh renews the cached posts' TTL instead of letting it expire."""
    key = cache_key("latest-blog-posts")
    stale_posts = [
        {
            "title": "Old post",
            "url": "https://blog.zenodo.org/old/",
            "date": "01 January 2020",
        }
    ]
    current_cache.set(key, stale_posts, timeout=5)
    _mock_blog_feed_response(mocker, raise_error=ConnectionError("unreachable"))
    set_spy = mocker.spy(current_cache, "set")

    posts = latest_blog_posts(refresh_cache=True)

    assert posts == stale_posts
    full_timeout = test_app.config["ZENODO_FRONTPAGE_CACHE_TIMEOUT"]
    set_spy.assert_any_call(key, stale_posts, timeout=full_timeout)


def test_latest_blog_posts_handles_unparseable_entry_date(test_app, mocker):
    """A single unparseable entry date doesn't discard the whole feed refresh."""
    current_cache.delete(cache_key("latest-blog-posts"))
    _mock_blog_feed_response(mocker, content=MALFORMED_DATE_ATOM_FEED)

    posts = latest_blog_posts(refresh_cache=True)

    assert posts == [
        {
            "title": "Zenodo's new features",
            "url": "https://blog.zenodo.org/2026/12/01/features/",
            "date": "",
        },
        {
            "title": "Exciting events coming soon",
            "url": "https://blog.zenodo.org/2026/05/21/events/",
            "date": "21 May 2026",
        },
    ]


def test_frontpage_with_dsl_query(test_app, client, mock_blog_feed):
    """Test frontpage renders successfully with DSL query configuration."""
    # Ensure DSL query is configured
    query = test_app.config["ZENODO_FRONTPAGE_RECENT_UPLOADS_QUERY"]
    assert isinstance(query, dsl.query.Query)

    # Request the frontpage
    res = client.get("/")
    assert res.status_code == 200


@pytest.fixture()
def frontpage_records(publish_record, minimal_record, community):
    """Publish records that match the frontpage query and feature the community."""
    base = dict(
        minimal_record,
        access={"record": "public", "files": "public"},
        files={"enabled": False},
    )
    published = [
        publish_record(
            dict(
                base,
                metadata=dict(
                    base["metadata"], title=title, resource_type={"id": rtype}
                ),
            ),
            community=community,
        )
        for title, rtype in [("Dataset one", "dataset"), ("Software one", "software")]
    ]

    current_communities.service.featured_create(
        system_identity,
        community.id,
        {"start_date": (datetime.utcnow() - timedelta(days=1)).isoformat()},
    )
    return published


def test_frontpage_cache_warmup(test_app, frontpage_records, mocker):
    """Warmup populates the cache with records, communities and blog posts.

    Runs without a request context to mirror the Celery worker, where the task
    is scheduled.
    """
    recent_uploads_key = cache_key("recent-uploads")
    featured_communities_key = cache_key("featured-communities")
    latest_blog_posts_key = cache_key("latest-blog-posts")
    current_cache.delete(recent_uploads_key)
    current_cache.delete(featured_communities_key)
    current_cache.delete(latest_blog_posts_key)
    _mock_blog_feed_response(mocker)

    # pytest-flask auto-pushes a test request context for tests using `app`.
    # Pop it to mirror the Celery worker, which only has an app context.
    popped = []
    while _cv_request.get(None) is not None:
        ctx = request_ctx._get_current_object()
        ctx.pop()
        popped.append(ctx)

    try:
        warm_frontpage_cache()
    finally:
        for ctx in reversed(popped):
            ctx.push()

    cached_records = current_cache.get(recent_uploads_key)
    cached_communities = current_cache.get(featured_communities_key)
    cached_blog_posts = current_cache.get(latest_blog_posts_key)
    assert len(cached_records) == 2
    assert {r["metadata"]["title"] for r in cached_records} == {
        "Dataset one",
        "Software one",
    }
    assert len(cached_communities) == 1
    assert len(cached_blog_posts) == 2


def test_frontpage_with_string_query(
    test_app, client, set_app_config_fn_scoped, mock_blog_feed
):
    """Test frontpage works with legacy string query configuration."""
    # Override config to use string query for backwards compatibility test
    set_app_config_fn_scoped(
        {
            "ZENODO_FRONTPAGE_RECENT_UPLOADS_QUERY": "type:(dataset OR software) AND access.files:public"
        }
    )

    # Request the frontpage
    res = client.get("/")
    assert res.status_code == 200
