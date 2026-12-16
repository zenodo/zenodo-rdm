# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read community records for RePEc ReDIF export."""

from flask import current_app
from flask_principal import AnonymousIdentity, identity_changed
from invenio_access.permissions import any_user
from invenio_communities.communities.records.models import CommunityMetadata
from invenio_db import db
from invenio_rdm_records.proxies import current_rdm_records_service


def read_community_records(community_slug):
    """Return the total count and a lazy stream of latest records in a community.

    Includes public latest versions as well as tombstoned (deleted) records so
    that previously published RePEc handles can be converted to withdrawn stubs.
    """
    row = (
        db.session.query(CommunityMetadata.id)
        .filter(CommunityMetadata.slug == community_slug)
        .one_or_none()
    )
    if row is None:
        raise ValueError(f"Community '{community_slug}' not found")
    community_id = row[0]

    identity = AnonymousIdentity()
    with current_app.test_request_context():
        identity_changed.send(current_app, identity=identity)
        identity.provides.add(any_user)

    records = current_rdm_records_service
    params = {"allversions": False, "include_deleted": True}
    records.require_permission(identity, "search")
    search = records._search(
        "scan",
        identity,
        params,
        None,
        q=f"parent.communities.ids:{community_id}",
    )
    total = search[:0].extra(track_total_hits=True).execute().hits.total.value
    result = search.params(scroll="15m").scan()
    hits = records.result_list(
        records,
        identity,
        result,
        params,
        links_tpl=None,
        links_item_tpl=records.links_item_tpl,
        expandable_fields=records.expandable_fields,
        expand=False,
    ).hits
    return total, hits
