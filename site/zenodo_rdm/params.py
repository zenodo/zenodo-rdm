# SPDX-FileCopyrightText: 2023 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo search params."""

from functools import partial

from flask import current_app, request
from flask_login import current_user
from invenio_rdm_records.resources.config import RDMSearchRequestArgsSchema
from invenio_rdm_records.services.config import RDMSearchOptions
from invenio_rdm_records.services.sort import VerifiedRecordsSortParam
from invenio_records_resources.services.records.params.base import ParamInterpreter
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


VERIFIED_OR_OWN_RECORD_SCRIPT = """
boolean isVerified = doc['parent.is_verified'].size() > 0
    && doc['parent.is_verified'].value;
boolean isOwnRecord = doc['parent.access.owned_by.user'].size() > 0
    && doc['parent.access.owned_by.user'].value == params.user_id;
if (isVerified || isOwnRecord) {
    return 1;
}
return 0;
"""


def verified_or_own_record_sort(user_id):
    """Build a sort that puts verified records and the user's own records first."""
    script = {
        "source": VERIFIED_OR_OWN_RECORD_SCRIPT,
        "params": {"user_id": str(user_id)},
    }
    return {"_script": {"type": "number", "order": "desc", "script": script}}


def is_unverified_user(identity):
    """Check if the identity is a logged-in user who is not verified yet."""
    user = getattr(identity, "user", None)
    if user is None or not user.is_authenticated:
        return False
    return user.verified_at is None


class VerifiedOrOwnRecordsSortParam(VerifiedRecordsSortParam):
    """Sort verified records first, together with the user's own records.

    Anonymous visitors and verified users get the same order as
    ``VerifiedRecordsSortParam``: verified records first, then the rest.

    A logged-in user who is not verified yet also gets their own records in the
    first group. Inside each group, the sort option the user picked decides the
    order, so their records are placed like any verified record.
    """

    def apply(self, identity, search, params):
        """Evaluate the sort parameter on the search."""
        if not self._puts_own_records_first(identity):
            return super().apply(identity, search, params)

        sort_fields = self._compute_sort_fields(params)
        first_group = verified_or_own_record_sort(identity.user.id)
        return search.sort(first_group, *sort_fields)

    def _puts_own_records_first(self, identity):
        """Check if the user's own records go in the first group."""
        sort_by_verified = current_app.config["RDM_SEARCH_SORT_BY_VERIFIED"]
        if not sort_by_verified or not self.config.verified_sorting_enabled:
            return False
        return is_unverified_user(identity)


def use_own_records_sort(params_interpreters):
    """Return the interpreters with ``VerifiedRecordsSortParam`` replaced by ours."""
    result = []
    for interpreter in params_interpreters:
        if interpreter is VerifiedRecordsSortParam:
            result.append(VerifiedOrOwnRecordsSortParam)
        else:
            result.append(interpreter)
    return result


class ZenodoSearchOptions(RDMSearchOptions):
    """Zenodo search options class.

    We override to add legacy search parameters, and to sort the user's own
    records together with the verified ones.
    """

    params_interpreters_cls = [
        *use_own_records_sort(RDMSearchOptions.params_interpreters_cls),
        LegacyCommunitiesParam,
        LegacyTypeSubtypeParam,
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
