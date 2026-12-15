# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test Zenodo record ownership transfer requests."""

import pytest
from invenio_rdm_records.proxies import current_rdm_records
from invenio_rdm_records.records.systemfields.access.grants import Grant
from invenio_records_resources.services.errors import PermissionDeniedError
from invenio_requests import current_requests_service
from invenio_requests.records.api import Request
from marshmallow import ValidationError

from zenodo_rdm.ownership_transfer import service

BASE_URL = "https://127.0.0.1:5000"


def _user(UserFixture, app, db, name, **preferences):
    """Create a user with the given preferences."""
    u = UserFixture(
        email=f"{name}@inveniosoftware.org",
        username=name,
        password=name,
        preferences={
            "visibility": "public",
            "email_visibility": "restricted",
            **preferences,
        },
        base_url=BASE_URL,
    )
    u.create(app, db)
    return u


@pytest.fixture()
def receiver(UserFixture, app, db):
    """User with a public profile who accepts ownership transfers."""
    return _user(UserFixture, app, db, "receiver", accept_ownership_transfers=True)


@pytest.fixture()
def second_receiver(UserFixture, app, db):
    """Second user with a public profile who accepts ownership transfers."""
    return _user(UserFixture, app, db, "second", accept_ownership_transfers=True)


@pytest.fixture()
def optout_user(UserFixture, app, db):
    """User with a public profile who did not opt in."""
    return _user(UserFixture, app, db, "optout")


@pytest.fixture()
def hidden_user(UserFixture, app, db):
    """User who opted in but has a hidden profile."""
    return _user(
        UserFixture,
        app,
        db,
        "hidden",
        visibility="restricted",
        accept_ownership_transfers=True,
    )


@pytest.fixture()
def record(running_app, uploader, minimal_record):
    """Published record owned by the uploader."""
    records_service = current_rdm_records.records_service
    minimal_record["files"]["enabled"] = False
    draft = records_service.create(uploader.identity, minimal_record)
    return records_service.publish(uploader.identity, draft.id)


def _request(owner, record, receiver):
    """Request a transfer of the record to the receiver."""
    return service.request_transfer(
        owner.identity, record.id, {"receiver": str(receiver.id)}
    )


def test_transfer_flow(record, uploader, receiver):
    """Request, list and accept a transfer, moving ownership to the receiver."""
    assert service.read_status(uploader.identity, record.id) == {
        "existing_request": None
    }

    req = _request(uploader, record, receiver)
    assert req["status"] == "submitted"
    assert req["type"] == "ownership-transfer"
    assert req["title"] == 'Ownership transfer request for "A Romans story"'
    Request.index.refresh()

    status = service.read_status(uploader.identity, record.id)
    assert status["existing_request"] == req["links"]["self_html"]
    with pytest.raises(ValidationError, match="already exists"):
        _request(uploader, record, receiver)

    accepted = current_requests_service.execute_action(
        receiver.identity, req["id"], "accept"
    )
    assert accepted["status"] == "accepted"
    updated = current_rdm_records.records_service.read(receiver.identity, record.id)
    assert str(updated._record.parent.access.owned_by.owner_id) == str(receiver.id)


def test_request_covers_all_versions(record, uploader, receiver):
    """An open request blocks new requests for any version of the record."""
    req = _request(uploader, record, receiver)
    assert req["status"] == "submitted"

    # A new version shares the record's parent, so it is covered too.
    records_service = current_rdm_records.records_service
    draft = records_service.new_version(uploader.identity, record.id)
    new_version = records_service.publish(uploader.identity, draft.id)
    with pytest.raises(ValidationError, match="already exists"):
        _request(uploader, new_version, receiver)


def test_receiver_must_opt_in(record, uploader, optout_user, hidden_user):
    """Users who did not opt in, or have a hidden profile, are rejected."""
    with pytest.raises(ValidationError, match="does not allow"):
        _request(uploader, record, optout_user)
    with pytest.raises(ValidationError, match="does not allow"):
        _request(uploader, record, hidden_user)


def test_only_owner_can_request(record, receiver, optout_user):
    """Other users cannot request a transfer or search receivers."""
    with pytest.raises(PermissionDeniedError):
        _request(receiver, record, optout_user)
    with pytest.raises(PermissionDeniedError):
        service.search_users(receiver.identity, record.id, q="optout")


@pytest.fixture()
def grantee(UserFixture, app, db):
    """A user holding record-level rights, but not the record owner."""
    return _user(UserFixture, app, db, "grantee")


def _grant(record, user, level, db):
    """Give user the given permission level on the record (not ownership)."""
    grant = Grant.create(
        subject_type="user",
        subject_id=str(user.id),
        permission=level,
        origin="test",
        resolve_subject=True,
    )
    record._record.parent.access.grants.add(grant)
    record._record.parent.commit()
    db.session.commit()


@pytest.mark.parametrize("level", ["preview", "edit"])
def test_below_manage_grants_cannot_transfer(record, receiver, grantee, db, level):
    """Users with preview/edit rights cannot even access the transfer API."""
    _grant(record, grantee.user, level, db)
    # The record cannot be resolved for a transfer, since only owners and
    # manage-level users may resolve it in this context.
    with pytest.raises(PermissionDeniedError):
        service.read_status(grantee.identity, record.id)
    with pytest.raises(PermissionDeniedError):
        _request(grantee, record, receiver)
    with pytest.raises(PermissionDeniedError):
        service.search_users(grantee.identity, record.id, q="receiver")


def test_manage_grant_cannot_transfer(record, receiver, grantee, db):
    """Even a manage-level user cannot create the transfer request.

    Manage rights allow resolving the record (reading the status), but the
    transfer itself is reserved for the record owner.
    """
    _grant(record, grantee.user, "manage", db)
    assert service.read_status(grantee.identity, record.id) == {
        "existing_request": None
    }
    with pytest.raises(ValidationError, match="Only the record owner"):
        _request(grantee, record, receiver)


@pytest.mark.parametrize(
    "level, expected_status",
    [("preview", 403), ("edit", 403), ("manage", 400)],
)
def test_api_grants_cannot_transfer(
    client, headers, record, uploader, receiver, grantee, db, level, expected_status
):
    """Only the owner can create a transfer request via the REST API."""
    _grant(record, grantee.user, level, db)
    client = grantee.login(client)
    url = f"{BASE_URL}/records/{record.id}/ownership-transfer"

    res = client.post(url, headers=headers, json={"receiver": str(receiver.id)})
    assert res.status_code == expected_status
    if expected_status == 400:
        assert "Only the record owner" in res.json["message"]
    # No request must have been created, whatever the error path.
    assert service.read_status(uploader.identity, record.id) == {
        "existing_request": None
    }


def test_no_self_transfer(record, uploader, app, db):
    """The owner cannot be the receiver."""
    uploader.user.preferences = {
        **uploader.user.preferences,
        "visibility": "public",
        "accept_ownership_transfers": True,
    }
    db.session.commit()
    with pytest.raises(ValidationError, match="yourself"):
        _request(uploader, record, uploader)


def test_disabled(app, record, uploader, receiver):
    """Everything is rejected when the feature is disabled."""
    app.config["ZENODO_OWNERSHIP_TRANSFER_ENABLED"] = False
    try:
        with pytest.raises(PermissionDeniedError):
            service.read_status(uploader.identity, record.id)
        with pytest.raises(PermissionDeniedError):
            _request(uploader, record, receiver)
    finally:
        app.config["ZENODO_OWNERSHIP_TRANSFER_ENABLED"] = True


def test_search_users(record, uploader, receiver, optout_user, hidden_user):
    """Only eligible users are found, without their hidden email."""
    found = service.search_users(uploader.identity, record.id, q="receiver")
    hits = found["hits"]["hits"]
    assert [hit["id"] for hit in hits] == [str(receiver.id)]
    assert "email" not in hits[0]

    for q in ("optout", "hidden", ""):
        found = service.search_users(uploader.identity, record.id, q=q)
        assert found["hits"]["hits"] == []


def test_exact_email_lookup_respects_visibility(record, uploader, receiver, db):
    """An email address only finds users who made their email public."""
    receiver.user.preferences = {
        **receiver.user.preferences,
        "email_visibility": "public",
    }
    db.session.commit()
    found = service.search_users(uploader.identity, record.id, q=receiver.user.email)
    assert [hit["id"] for hit in found["hits"]["hits"]] == [str(receiver.id)]

    # A restricted email address must not reveal an account...
    receiver.user.preferences = {
        **receiver.user.preferences,
        "email_visibility": "restricted",
    }
    db.session.commit()
    found = service.search_users(uploader.identity, record.id, q=receiver.user.email)
    assert found["hits"]["hits"] == []
    # ...while the username still resolves the user.
    found = service.search_users(uploader.identity, record.id, q="receiver")
    assert [hit["id"] for hit in found["hits"]["hits"]] == [str(receiver.id)]


def test_inactive_user_not_eligible(record, uploader, receiver, db):
    """An inactive user is not offered by the search nor accepted on submit."""
    receiver.user.active = False
    db.session.commit()
    try:
        found = service.search_users(uploader.identity, record.id, q="receiver")
        assert found["hits"]["hits"] == []
        with pytest.raises(ValidationError, match="does not allow"):
            _request(uploader, record, receiver)
    finally:
        receiver.user.active = True
        db.session.commit()


def test_api(client, headers, record, uploader, receiver):
    """The REST endpoints create the request and report it."""
    client = uploader.login(client)
    url = f"{BASE_URL}/records/{record.id}/ownership-transfer"

    res = client.get(url, headers=headers)
    assert res.status_code == 200
    assert res.json == {"existing_request": None}

    res = client.get(f"{url}/users?q=receiver", headers=headers)
    assert res.status_code == 200
    assert [hit["id"] for hit in res.json["hits"]["hits"]] == [str(receiver.id)]

    res = client.post(url, headers=headers, json={"receiver": "999999"})
    assert res.status_code == 400
    assert "not found" in res.json["message"]

    res = client.post(url, headers=headers, json={"receiver": str(receiver.id)})
    assert res.status_code == 201
    assert res.json["status"] == "submitted"

    res = client.get(f"{BASE_URL}/records/does-not-exist/ownership-transfer")
    assert res.status_code == 404


def test_api_requires_owner(client, headers, record, receiver):
    """Other users get a 403."""
    client = receiver.login(client)
    res = client.get(
        f"{BASE_URL}/records/{record.id}/ownership-transfer", headers=headers
    )
    assert res.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        [1],
        "x",
        123,
        {},
        {"receiver": 5},
        {"receiver": ""},
        {"receiver": "1", "unexpected": True},
    ],
)
def test_api_rejects_invalid_body(client, headers, record, uploader, payload):
    """Malformed bodies are rejected with a 400 validation response, not a 500."""
    client = uploader.login(client)
    url = f"{BASE_URL}/records/{record.id}/ownership-transfer"
    res = client.post(url, headers=headers, json=payload)
    assert res.status_code == 400
    assert res.json["message"]
    assert service.read_status(uploader.identity, record.id) == {
        "existing_request": None
    }


def test_open_request_lookup_is_database_backed(record, uploader, receiver):
    """Creating and reading the open request does not depend on the index."""
    req = _request(uploader, record, receiver)
    # No Request.index.refresh(): the database is the source of truth.
    status = service.read_status(uploader.identity, record.id)
    assert status["existing_request"] == req["links"]["self_html"]

    draft = current_rdm_records.records_service.new_version(
        uploader.identity, record.id
    )
    new_version = current_rdm_records.records_service.publish(
        uploader.identity, draft.id
    )
    with pytest.raises(ValidationError, match="already exists"):
        _request(uploader, new_version, receiver)


def test_accept_rejects_stale_request(
    record, uploader, receiver, second_receiver, monkeypatch
):
    """A request whose creator lost ownership cannot transfer ownership."""
    first = _request(uploader, record, receiver)
    # Simulate a stale sibling request from before the uniqueness check was
    # transactional, by bypassing the duplicate check for its creation.
    import zenodo_rdm.ownership_transfer.requests as requests_module

    monkeypatch.setattr(requests_module, "has_open_request", lambda record: False)
    stale = _request(uploader, record, second_receiver)

    current_requests_service.execute_action(receiver.identity, first["id"], "accept")
    # The uploader is no longer the owner, so the stale request is rejected.
    with pytest.raises(ValidationError, match="no longer owns"):
        current_requests_service.execute_action(
            second_receiver.identity, stale["id"], "accept"
        )
    updated = current_rdm_records.records_service.read(receiver.identity, record.id)
    assert str(updated._record.parent.access.owned_by.owner_id) == str(receiver.id)


def test_create_request_locks_parent_row(record, uploader, receiver):
    """Creating a request locks the parent row with SELECT ... FOR UPDATE."""
    from invenio_db import db as sa_db
    from sqlalchemy import event

    rec = current_rdm_records.records_service.record_cls.pid.resolve(record.id)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(sa_db.engine, "before_cursor_execute", capture)
    try:
        _request(uploader, record, receiver)
    finally:
        event.remove(sa_db.engine, "before_cursor_execute", capture)
    assert any("FOR UPDATE" in sql.upper() for sql in statements)


def test_create_request_locks_before_check(record, uploader, receiver, monkeypatch):
    """The parent lock is taken before the database uniqueness check."""
    import zenodo_rdm.ownership_transfer.requests as requests_module

    calls = []

    def fake_lock_parent(record):
        calls.append("lock")

    def fake_has_open_request(record):
        calls.append("check")
        return False

    monkeypatch.setattr(requests_module, "lock_parent", fake_lock_parent)
    monkeypatch.setattr(requests_module, "has_open_request", fake_has_open_request)
    _request(uploader, record, receiver)
    assert calls == ["lock", "check"]
