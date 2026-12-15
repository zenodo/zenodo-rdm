# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Record ownership transfer request type."""

from invenio_drafts_resources.services.records.uow import ParentRecordCommitOp
from invenio_i18n import gettext
from invenio_i18n import lazy_gettext as _
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_rdm_records.requests.base import BaseRequest
from invenio_records_resources.services.uow import RecordIndexOp
from invenio_requests.customizations import actions
from marshmallow import ValidationError

from .utils import (
    REQUEST_TYPE_ID,
    accepts_ownership_transfers,
    get_user,
    has_open_request,
    is_enabled,
    lock_parent,
)


def _receiver_id(request):
    """Return the receiver user id, or None."""
    return (request.get("receiver") or {}).get("user")


def _owner_id(record):
    """Return the record owner's id, or None."""
    try:
        return record.parent.access.owned_by.owner_id
    except AttributeError:
        return None


def _check_receiver(request):
    """Return the receiver id after checking the feature flag and opt-in."""
    if not is_enabled():
        raise ValidationError(_("Ownership transfers are disabled."))
    receiver_id = _receiver_id(request)
    if not receiver_id:
        raise ValidationError(_("A receiving user is required."))
    if not accepts_ownership_transfers(get_user(receiver_id)):
        raise ValidationError(
            _(
                "The selected user does not allow ownership transfer requests. "
                "They need a public profile and must enable 'Allow ownership "
                "transfer requests' in their profile settings."
            )
        )
    return receiver_id


class CreateAction(actions.CreateAction):
    """Create a transfer request, checking ownership and receiver opt-in."""

    def execute(self, identity, uow):
        """Verify preconditions and create the request."""
        receiver_id = _check_receiver(self.request)
        if str(receiver_id) == str(identity.id):
            raise ValidationError(_("You cannot transfer ownership to yourself."))

        record = self.request.topic.resolve()
        owner_id = _owner_id(record)
        if owner_id is None or str(owner_id) != str(identity.id):
            raise ValidationError(_("Only the record owner can transfer ownership."))

        # Serialize concurrent submissions for the same record (all versions)
        # on the parent row, then check the database while holding the lock.
        lock_parent(record)
        if has_open_request(record):
            raise ValidationError(
                _("An ownership transfer request for this record already exists.")
            )

        title = (record.metadata or {}).get("title")
        self.request["title"] = (
            gettext('Ownership transfer request for "%(title)s"', title=title)
            if title
            else gettext("Ownership transfer request")
        )
        super().execute(identity, uow)


class AcceptAction(actions.AcceptAction):
    """Accept the request and make the receiver the record owner."""

    def execute(self, identity, uow):
        """Transfer ownership to the receiver."""
        # Re-check: the receiver may have hidden their profile meanwhile.
        receiver_id = _check_receiver(self.request)

        # Ownership lives on the parent, so this covers all versions.
        record = self.request.topic.resolve()
        creator_id = (self.request.created_by.reference_dict or {}).get("user")
        owner_id = _owner_id(record)
        if owner_id is None or str(creator_id) != str(owner_id):
            raise ValidationError(
                _("The request creator no longer owns the record.")
            )
        record.parent.access.owned_by = {"user": int(receiver_id)}
        uow.register(
            ParentRecordCommitOp(
                record.parent,
                indexer_context={"service": current_rdm_records_service},
            )
        )
        uow.register(
            RecordIndexOp(
                record,
                indexer=current_rdm_records_service.indexer,
                index_refresh=True,
            )
        )
        super().execute(identity, uow)


class OwnershipTransfer(BaseRequest):
    """Request to transfer ownership of a record to another user."""

    type_id = REQUEST_TYPE_ID
    name = _("Ownership transfer")

    creator_can_be_none = False
    topic_can_be_none = False
    receiver_can_be_none = False
    allowed_creator_ref_types = ["user"]
    allowed_receiver_ref_types = ["user"]
    allowed_topic_ref_types = ["record"]
    needs_context = {"record_permission": "preview"}
    resolve_topic_needs = True

    available_actions = {
        "create": CreateAction,
        "submit": actions.SubmitAction,
        "delete": actions.DeleteAction,
        "accept": AcceptAction,
        "decline": actions.DeclineAction,
        "cancel": actions.CancelAction,
        "expire": actions.ExpireAction,
    }
