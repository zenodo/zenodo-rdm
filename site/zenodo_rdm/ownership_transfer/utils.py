# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ownership transfer helpers."""

from flask import current_app
from invenio_access.permissions import system_identity
from invenio_accounts.models import User
from invenio_accounts.proxies import current_datastore
from invenio_db import db
from invenio_requests.customizations import RequestState, RequestType
from invenio_requests.proxies import current_requests_service
from invenio_requests.records.models import RequestMetadata
from invenio_users_resources.proxies import current_users_service

PREFERENCE = "accept_ownership_transfers"
"""User preference key holding the opt-in."""

REQUEST_TYPE_ID = "ownership-transfer"

OPEN_STATUSES = [
    status
    for status, state in RequestType.available_statuses.items()
    if state == RequestState.OPEN
]
"""Statuses of the ownership transfer request type that count as open."""


def is_enabled():
    """Return True if ownership transfers are enabled."""
    return current_app.config.get("ZENODO_OWNERSHIP_TRANSFER_ENABLED", False)


def accepts_ownership_transfers(user):
    """Return True if requests may target the user.

    Requires the opt-in *and* a public profile: hidden profiles never accept
    transfers, even if the opt-in is still stored from when they were public.
    The account must also be active and confirmed, matching what the
    receiver search would offer the owner.
    """
    if user is None:
        return False
    prefs = user.preferences or {}
    return (
        user.active
        and user.confirmed_at is not None
        and bool(prefs.get(PREFERENCE, False))
        and prefs.get("visibility", "restricted") == "public"
    )


def get_user(user_id):
    """Return the user with the given id, or None."""
    try:
        return current_datastore.get_user_by_id(int(user_id))
    except (TypeError, ValueError):
        return None


def _open_request_rows(record):
    """Return the database rows of open transfer requests for all versions.

    Ownership is stored on the parent record, so a transfer covers all
    versions: open requests are matched across every version of the record.
    The database is queried directly (not the search index) so the result is
    consistent inside the creating transaction.
    """
    version_ids = [
        row.json["id"]
        for row in record.model.__class__.query.filter_by(
            parent_id=record.parent.id
        ).all()
        if row.json and row.json.get("id")
    ]
    return RequestMetadata.query.filter(
        RequestMetadata.json["type"].as_string() == REQUEST_TYPE_ID,
        RequestMetadata.json["status"].as_string().in_(OPEN_STATUSES),
        RequestMetadata.json["topic"]["record"].as_string().in_(version_ids),
    ).all()


def has_open_request(record):
    """Return True if any version of the record has an open transfer request."""
    return bool(_open_request_rows(record))


def lock_parent(record):
    """Serialize transfer request changes for the record's parent.

    Locks the parent record row until the current transaction ends, so two
    concurrent submissions cannot both pass the open-request check.
    """
    (
        db.session.query(type(record.parent.model))
        .filter_by(id=record.parent.id)
        .with_for_update()
        .one()
    )


def open_request_link(record):
    """Return the HTML link of the record's open transfer request, or None."""
    rows = _open_request_rows(record)
    if not rows:
        return None
    item = current_requests_service.read(system_identity, str(rows[0].id))
    return item.to_dict()["links"]["self_html"]


def _user_hit(user):
    """Serialize a receiver candidate without leaking a hidden email."""
    profile = user.user_profile or {}
    hit = {
        "id": str(user.id),
        "username": user.username,
        "profile": {
            "full_name": profile.get("full_name"),
            "affiliations": profile.get("affiliations"),
        },
        "links": {},
    }
    if (user.preferences or {}).get("email_visibility") == "public":
        hit["email"] = user.email
    try:
        hit["links"]["avatar"] = current_users_service.links_item_tpl.expand(
            system_identity, user
        )["avatar"]
    except Exception:
        pass
    return hit


def search_receivers(q, size=10):
    """Search users that can receive an ownership transfer.

    The users index is only used to match names; eligibility (active,
    confirmed, opted in, public profile) is read from the database, since the
    index lags behind preference changes. Exact username or email matches are
    looked up directly so a user who just opted in is found immediately.
    """
    query = (q or "").strip()
    if not query:
        return {"hits": {"hits": [], "total": 0}}

    candidate_ids = []
    for params in ({"suggest": query}, {"q": query}):
        try:
            result = current_users_service.search(
                system_identity, params={**params, "size": 50}
            )
        except Exception:
            # Invalid query syntax etc.: keep the dropdown neutral.
            current_app.logger.debug("User search failed", exc_info=True)
            continue
        candidate_ids += [int(hit["id"]) for hit in result.hits]

    exact_matches = [current_datastore.find_user(username=query.lower())]
    if "@" in query:
        # An email address may only be used to find a user who made their
        # email public; restricted addresses must not reveal an account.
        user = current_datastore.find_user(email=query.lower())
        if user and (user.preferences or {}).get("email_visibility") == "public":
            exact_matches.append(user)
    candidate_ids = [u.id for u in exact_matches if u] + candidate_ids

    # De-duplicate while keeping the ranking.
    ordered_ids = list(dict.fromkeys(candidate_ids))
    users = (
        {u.id: u for u in User.query.filter(User.id.in_(ordered_ids)).all()}
        if ordered_ids
        else {}
    )

    hits = []
    for user_id in ordered_ids:
        user = users.get(user_id)
        # Eligibility (active, confirmed, opted in, public profile) is
        # shared with submission via `accepts_ownership_transfers`.
        if user is not None and accepts_ownership_transfers(user):
            hits.append(_user_hit(user))
    return {"hits": {"hits": hits[:size], "total": len(hits)}}
