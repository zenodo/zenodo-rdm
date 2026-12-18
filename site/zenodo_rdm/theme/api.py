# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later

"""Theme API."""

from datetime import datetime

import requests
from defusedxml import ElementTree
from flask import current_app
from flask_principal import AnonymousIdentity
from invenio_access.permissions import any_user
from invenio_cache import current_cache
from invenio_communities.proxies import current_communities
from invenio_rdm_records.proxies import current_rdm_records
from invenio_rdm_records.resources.serializers import UIJSONSerializer
from invenio_search.api import dsl

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def _format_entry_date(updated):
    """Return the post date as `%d %B %Y`, or an empty string if unparseable."""
    if not updated:
        return ""
    try:
        return datetime.fromisoformat(updated).strftime("%d %B %Y")
    except ValueError:
        return ""


def cache_key(name):
    """Build a deploy-aware frontpage cache key."""
    timestamp = current_app.config.get("IMAGE_BUILD_TIMESTAMP", "")
    return f"frontpage:{timestamp}:{name}"


def recent_uploads(refresh_cache=False):
    """Return cached recent upload records."""
    key = cache_key("recent-uploads")

    if not refresh_cache:
        records = current_cache.get(key)
        if records is not None:
            return records

    identity = AnonymousIdentity()
    identity.provides.add(any_user)
    search_kwargs = {
        "params": {"sort": "newest", "size": 10},
    }

    query = current_app.config["ZENODO_FRONTPAGE_RECENT_UPLOADS_QUERY"]
    if isinstance(query, str):
        search_kwargs["params"]["q"] = query
    elif isinstance(query, dsl.query.Query):
        search_kwargs["extra_filter"] = query

    recent_records = current_rdm_records.records_service.search(
        identity=identity,
        search_preference=None,
        expand=False,
        **search_kwargs,
    )

    serializer = UIJSONSerializer()
    records = [serializer.dump_obj(record) for record in recent_records]

    current_cache.set(
        key,
        records,
        timeout=current_app.config["ZENODO_FRONTPAGE_CACHE_TIMEOUT"],
    )
    return records


def featured_communities(refresh_cache=False):
    """Return cached featured communities."""
    key = cache_key("featured-communities")

    if not refresh_cache:
        communities = current_cache.get(key)
        if communities is not None:
            return communities

    identity = AnonymousIdentity()
    identity.provides.add(any_user)
    communities = current_communities.service.featured_search(
        identity=identity,
        params=None,
        search_preference=None,
    )
    communities = list(communities)

    current_cache.set(
        key,
        communities,
        timeout=current_app.config["ZENODO_FRONTPAGE_CACHE_TIMEOUT"],
    )
    return communities


def latest_blog_posts(refresh_cache=False):
    """Return cached latest posts from the Zenodo blog's Atom feed.

    Never fetches on a cache miss when `refresh_cache` is false. Only
    `warm_frontpage_cache` hits the network; `index()` only reads the cache.
    """
    key = cache_key("latest-blog-posts")
    etag_key = cache_key("latest-blog-posts-etag")
    timeout = current_app.config["ZENODO_FRONTPAGE_CACHE_TIMEOUT"]

    if not refresh_cache:
        return current_cache.get(key) or []

    cached_posts = current_cache.get(key)
    etag = current_cache.get(etag_key) if cached_posts is not None else None

    try:
        url = current_app.config["ZENODO_FRONTPAGE_BLOG_FEED_URL"]
        headers = {"If-None-Match": etag} if etag else {}

        response = requests.get(url, timeout=10, headers=headers)
        if response.status_code == 304:
            # Renew both entries' TTL
            current_cache.set(etag_key, etag, timeout=timeout)
            current_cache.set(key, cached_posts, timeout=timeout)
            return cached_posts

        response.raise_for_status()
        feed = ElementTree.fromstring(response.content)
        if feed.tag != f"{{{ATOM_NS['atom']}}}feed":
            raise ValueError(f"Unexpected feed root element: {feed.tag!r}")

        posts = []
        for entry in feed.findall("atom:entry", ATOM_NS):
            link = next(
                (
                    candidate
                    for candidate in entry.findall("atom:link", ATOM_NS)
                    if candidate.get("rel", "alternate") == "alternate"
                ),
                None,
            )
            updated = entry.findtext("atom:updated", default="", namespaces=ATOM_NS)
            posts.append(
                {
                    "title": entry.findtext(
                        "atom:title", default="", namespaces=ATOM_NS
                    ),
                    "url": link.get("href") if link is not None else "",
                    "date": _format_entry_date(updated),
                }
            )
    except Exception as exc:
        # Fall back to the last known-good cache, renewing its TTL
        current_app.logger.warning(
            "Failed to fetch latest blog posts: %(error)s",
            {"error": str(exc)},
            extra={"error": str(exc)},
        )
        if cached_posts is not None:
            current_cache.set(key, cached_posts, timeout=timeout)
        return cached_posts or []

    current_cache.set(key, posts, timeout=timeout)
    current_cache.set(etag_key, response.headers.get("ETag"), timeout=timeout)
    return posts
