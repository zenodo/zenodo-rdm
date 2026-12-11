# SPDX-FileCopyrightText: 2023 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo search params."""

from functools import partial

from flask import current_app, request
from flask_login import current_user
from invenio_rdm_records.resources.config import RDMSearchRequestArgsSchema
from invenio_rdm_records.services.config import RDMSearchOptions
from invenio_records_resources.services.records.params.base import ParamInterpreter
from invenio_records_resources.services.records.params.sort import SortParam
from invenio_search.engine import dsl
from marshmallow import ValidationError, fields, pre_load, validates


class LegacyAllVersionsParam(ParamInterpreter):
    """Evaluates the 'all_versions' parameter."""

    def __init__(self, field_name, config):
        """Construct."""
        self.field_name = field_name
        super().__init__(config)

    @classmethod
    def factory(cls, field):
        """Create a new filter parameter."""
        return partial(cls, field)

    def apply(self, identity, search, params):
        """Evaluate the allversions parameter on the search."""
        all_versions = params.get("all_versions")
        if all_versions is not None:
            params["allversions"] = all_versions
        return search


class LegacyCommunitiesParam(ParamInterpreter):
    """Evaluates the 'communities' parameter."""

    def apply(self, identity, search, params):
        """Evaluate the allversions parameter on the search."""
        from invenio_communities.communities.records.api import Community

        community_slug_names = params.get("communities", [])
        community_ids = []
        for slug in community_slug_names:
            try:
                community = Community.pid.resolve(slug)  # Ensure community's existence
                community_ids.append(community.id)
            except Exception:
                # we show only results from communities that resolve
                pass

        if community_ids:
            search = search.filter("terms", **{"parent.communities.ids": community_ids})
        return search


class LegacyTypeSubtypeParam(ParamInterpreter):
    """Evaluates the 'type' and 'subtype' parameters."""

    def apply(self, identity, search, params):
        """Evaluate the allversions parameter on the search."""
        type = params.get("type")
        subtype = params.get("subtype")

        if type:
            search = search.filter(
                "term", **{"metadata.resource_type.props.type": type}
            )
            if subtype:
                subtype_id = f"{type}-{subtype}"
                search = search.filter(
                    "term", **{"metadata.resource_type.props.subtype": subtype_id}
                )
        return search


SORT_BOOST = 10_000


def has_default_sort(identity):
    """Check if the identity gets the default sort."""
    user = getattr(identity, "user", None)
    if user is None or not user.is_authenticated:
        return True
    return user.verified_at is not None


class ZenodoSortParam(SortParam):
    """Zenodo sort parameter."""

    def apply(self, identity, search, params):
        """Evaluate the sort parameter on the search."""
        sort_by_verified = current_app.config["RDM_SEARCH_SORT_BY_VERIFIED"]
        if not sort_by_verified or has_default_sort(identity):
            return search

        is_verified = dsl.Q("term", **{"parent.is_verified": True})
        is_owner = dsl.Q("term", **{"parent.access.owned_by.user": identity.user.id})
        sort_boost = dsl.Q(
            "constant_score", filter=is_verified | is_owner, boost=SORT_BOOST
        )

        query = search.query.to_dict()
        sort_fields = self._compute_sort_fields(params)
        if "_score" in sort_fields:
            search.query = dsl.Q("bool", must=[query], should=[sort_boost])
        else:
            search.query = dsl.Q("bool", filter=[query], should=[sort_boost])

        return search.sort("_score", *sort_fields)


class ZenodoSearchOptions(RDMSearchOptions):
    """Zenodo search options class.

    We override to add legacy search parameters and sorting.
    """

    params_interpreters_cls = RDMSearchOptions.params_interpreters_cls + [
        LegacyCommunitiesParam,
        LegacyTypeSubtypeParam,
        ZenodoSortParam,
    ]


class ZenodoArgsSchema(RDMSearchRequestArgsSchema):
    """Zenodo search schema."""

    all_versions = fields.Boolean()
    communities = fields.List(fields.String())
    status = fields.String()
    type = fields.String()
    subtype = fields.String()

    MAX_PAGE_SIZE_AUTHENTICATED = 100
    MAX_PAGE_SIZE_GUEST = 25

    @validates("size")
    def validate_max_page_size(self, value):
        """Validate maximum page size based on user authentication."""
        if request and current_user.is_authenticated:
            if value > self.MAX_PAGE_SIZE_AUTHENTICATED:
                raise ValidationError(
                    f"Page size cannot be greater than {self.MAX_PAGE_SIZE_AUTHENTICATED}."
                )
        else:
            if value > self.MAX_PAGE_SIZE_GUEST:
                raise ValidationError(
                    f"Page size cannot be greater than {self.MAX_PAGE_SIZE_GUEST}. "
                    f"Please use authenticated requests to increase the limit to {self.MAX_PAGE_SIZE_AUTHENTICATED}."
                )

    @pre_load
    def load_all_versions(self, data, **kwargs):
        """Load legacy `all_versions` param and feed the new `allversions` one."""
        if "all_versions" in data:
            if not data["all_versions"]:
                # allow ?all_versions without explicit value
                data["allversions"] = True
            else:
                data["allversions"] = data["all_versions"]
            data.pop("all_versions", None)
        return data
