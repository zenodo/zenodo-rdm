# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read community records and opted-in communities for RePEc ReDIF export."""

from flask import current_app
from flask_principal import AnonymousIdentity, identity_changed
from invenio_access.permissions import any_user
from invenio_communities.communities.records.api import Community
from invenio_communities.communities.records.models import CommunityMetadata
from invenio_communities.communities.records.systemfields.deletion_status import (
    CommunityDeletionStatusEnum,
)
from invenio_db import db
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_rdm_records.records.models import (
    RDMParentCommunity,
    RDMRecordMetadata,
    RDMVersionsState,
    RecordDeletionStatusEnum,
)

from zenodo_rdm.repec.custom_fields import REPEC_SETTINGS_FIELD


def _extract_opted_in_community(model, require_verified=True):
    """Return normalized community dict if eligible for RePEc export, else None."""
    if model is None or not model.slug:
        return None
    data = model.json or {}
    access = data.get("access") or {}
    if access.get("visibility") != "public":
        return None
    custom_fields = data.get("custom_fields") or {}
    settings = custom_fields.get(REPEC_SETTINGS_FIELD)
    if not isinstance(settings, dict) or not settings.get("enabled"):
        return None
    is_verified = bool(Community(data, model=model).is_verified)
    if require_verified and not is_verified:
        return None
    metadata = data.get("metadata") or {}
    return {
        "id": str(model.id),
        "slug": model.slug,
        "title": metadata.get("title") or model.slug,
        "description": metadata.get("description") or "",
        "is_verified": is_verified,
        "settings": settings,
    }


def get_repec_community(community_slug, require_verified=None):
    """Return opted-in RePEc metadata for one community slug, or None."""
    if require_verified is None:
        require_verified = current_app.config["REPEC_REQUIRE_VERIFIED_COMMUNITY"]
    model = (
        db.session.query(CommunityMetadata)
        .filter(
            CommunityMetadata.slug == community_slug,
            CommunityMetadata.deletion_status == CommunityDeletionStatusEnum.PUBLISHED,
        )
        .one_or_none()
    )
    return _extract_opted_in_community(model, require_verified=require_verified)


def iter_repec_communities(community_slug=None, require_verified=None):
    """Yield public opted-in communities configured for self-service RePEc export."""
    if require_verified is None:
        require_verified = current_app.config["REPEC_REQUIRE_VERIFIED_COMMUNITY"]
    query = db.session.query(CommunityMetadata).filter(
        CommunityMetadata.deletion_status == CommunityDeletionStatusEnum.PUBLISHED,
        CommunityMetadata.slug.isnot(None),
        CommunityMetadata.json["custom_fields"][REPEC_SETTINGS_FIELD]["enabled"]
        .as_boolean()
        .is_(True),
    )
    if community_slug is not None:
        query = query.filter(CommunityMetadata.slug == community_slug)
    query = query.order_by(CommunityMetadata.slug.asc())

    for model in query.all():
        info = _extract_opted_in_community(model, require_verified=require_verified)
        if info is not None:
            yield info


def community_has_live_records(community_slug, resource_types=None):
    """Return True if PostgreSQL has any live latest public record in ``community_slug``.

    Matches the ``allversions=False`` latest-version scope of
    :func:`read_community_records` by joining :class:`RDMVersionsState` on
    ``latest_id``, so restricting or deleting a record's latest version while
    an older version remains public does not falsely trip the zero-live guard.
    When ``resource_types`` is given, narrows the check to records whose
    ``metadata.resource_type.id`` is in ``resource_types``.
    """
    query = (
        db.session.query(RDMRecordMetadata.id)
        .join(
            RDMVersionsState,
            RDMVersionsState.latest_id == RDMRecordMetadata.id,
        )
        .join(
            RDMParentCommunity,
            RDMParentCommunity.record_id == RDMRecordMetadata.parent_id,
        )
        .join(
            CommunityMetadata,
            CommunityMetadata.id == RDMParentCommunity.community_id,
        )
        .filter(
            CommunityMetadata.slug == community_slug,
            RDMRecordMetadata.deletion_status == RecordDeletionStatusEnum.PUBLISHED,
            RDMRecordMetadata.json["access"]["record"].as_string() == "public",
        )
    )
    if resource_types is not None:
        rtypes = sorted(resource_types)
        if not rtypes:
            return False
        query = query.filter(
            RDMRecordMetadata.json["metadata"]["resource_type"]["id"]
            .as_string()
            .in_(rtypes)
        )
    return query.first() is not None


def read_community_records(community_slug):
    """Return a lazy stream of latest records in a community.

    Uses an anonymous identity with ``include_deleted=True`` (intentionally
    bypassing ``read_deleted``) so that tombstoned latest versions are still
    observed and converted into RePEc withdrawn stubs without exposing
    restricted non-public records.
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
    result = search.params(scroll="15m").scan()
    return records.result_list(
        records,
        identity,
        result,
        params,
        links_tpl=None,
        links_item_tpl=records.links_item_tpl,
        expandable_fields=records.expandable_fields,
        expand=False,
    ).hits
