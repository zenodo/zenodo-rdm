# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ownership transfer service functions."""

from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_records_resources.services.errors import PermissionDeniedError
from invenio_records_resources.services.uow import unit_of_work
from invenio_requests.proxies import current_requests_service
from marshmallow import ValidationError

from .requests import OwnershipTransfer
from .utils import get_user, is_enabled, open_request_link, search_receivers


def _resolve_record(identity, record_id):
    """Resolve a published record that identity may transfer.

    Allowed for the record owner, or anyone with ``manage`` permission. The
    request's create action additionally requires the owner.
    """
    if not is_enabled():
        raise PermissionDeniedError()
    service = current_rdm_records_service
    record = service.record_cls.pid.resolve(record_id)
    try:
        owner_id = record.parent.access.owned_by.owner_id
    except AttributeError:
        owner_id = None
    if owner_id is None or str(owner_id) != str(identity.id):
        service.require_permission(identity, "manage", record=record)
    return record


def read_status(identity, record_id):
    """Return the open transfer request of a record, if any."""
    record = _resolve_record(identity, record_id)
    return {"existing_request": open_request_link(record)}


def search_users(identity, record_id, q=None, size=10):
    """Search users that can receive the record."""
    _resolve_record(identity, record_id)
    return search_receivers(q, size)


@unit_of_work()
def request_transfer(identity, record_id, data=None, uow=None):
    """Create and submit an ownership transfer request.

    ``data`` is ``{"receiver": "<user id>"}`` or
    ``{"receiver": {"user": "<user id>"}}``.
    """
    record = _resolve_record(identity, record_id)

    receiver = (data or {}).get("receiver")
    if isinstance(receiver, dict):
        receiver = receiver.get("user")
    if not receiver:
        raise ValidationError({"receiver": ["A receiving user is required."]})
    receiver_user = get_user(receiver)
    if receiver_user is None:
        raise ValidationError({"receiver": ["Receiving user not found."]})

    request = current_requests_service.create(
        identity,
        data={},
        request_type=OwnershipTransfer,
        receiver=receiver_user,
        creator=identity.user,
        topic=record,
        uow=uow,
    )
    return current_requests_service.execute_action(
        identity, request.id, "submit", uow=uow
    )
