# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for proxying workflow suggestion feedback to ORCHA."""

import jwt
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from invenio_rdm_records.proxies import current_rdm_records

from zenodo_rdm.orcha import extraction

BASE_URL = "https://127.0.0.1:5000"
ORCHA_URL = "https://orcha.test"
TENANT = "zenodo-test"
KEY_ID = "kid-test"
WORKFLOW_ID = "wf-1234"

VALID_FEEDBACK = {
    "workflowId": WORKFLOW_ID,
    "fieldPath": "metadata.title",
    "rating": "positive",
    "comment": "Spot on",
}


def _feedback_url(pid_value="abcd-1234"):
    """URL of the feedback route for a draft."""
    return f"{BASE_URL}/uploads/{pid_value}/orcha/feedback"


class FakeResponse:
    """Minimal stand-in for a ``requests`` response from ORCHA."""

    def __init__(self, status_code, json_data=None):
        """Constructor."""
        self.status_code = status_code
        self._json = json_data if json_data is not None else {}

    def json(self):
        """Return the JSON body."""
        return self._json

    def raise_for_status(self):
        """Raise like ``requests`` does for error statuses."""
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class FakeOrcha:
    """Records feedback requests sent to ORCHA and replies with ``response``."""

    def __init__(self):
        """Constructor."""
        self.calls = []
        self.response = FakeResponse(201, {"id": 1, "rating": "positive"})

    def post(self, url, **kwargs):
        """Replace ``requests.post``."""
        self.calls.append({"url": url, **kwargs})
        return self.response


@pytest.fixture()
def orcha_private_key():
    """RSA key the tests sign ORCHA tokens with."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture()
def orcha_config(app, monkeypatch, tmp_path, orcha_private_key):
    """Enable ORCHA with authentication on, signing with a throwaway key."""
    key_path = tmp_path / "orcha_private_key.pem"
    key_path.write_bytes(
        orcha_private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    config = {
        "RDM_ORCHA_ENABLED": True,
        "RDM_ORCHA_DEV_MODE": False,
        "RDM_ORCHA_KEY_PATH": str(key_path),
        "RDM_ORCHA_KID": KEY_ID,
        "RDM_ORCHA_TENANT": TENANT,
        "RDM_ORCHA_URL": ORCHA_URL,
        "RDM_ORCHA_SSL_VERIFY": True,
    }
    for key, value in config.items():
        monkeypatch.setitem(app.config, key, value)
    return config


@pytest.fixture()
def fake_orcha(monkeypatch):
    """Intercept the requests the feedback route sends to ORCHA."""
    orcha = FakeOrcha()
    monkeypatch.setattr(extraction.requests, "post", orcha.post)
    return orcha


@pytest.fixture()
def draft_pid(test_user, running_app, db, minimal_record):
    """A real draft owned by the test user, for the feedback route."""
    service = current_rdm_records.records_service
    draft = service.create(test_user.identity, minimal_record)
    return draft.id


def _bearer_token(call):
    """Extract the bearer token from a recorded ORCHA request."""
    scheme, _, token = call["headers"]["Authorization"].partition(" ")
    assert scheme == "Bearer"
    return token


@pytest.mark.parametrize("workflow_id", [WORKFLOW_ID, "another-workflow"])
def test_feedback_token_is_scoped_to_requested_workflow(
    client, test_user, orcha_config, fake_orcha, orcha_private_key, draft_pid,
    workflow_id,
):
    """The token sent to ORCHA only grants access to the rated workflow."""
    test_user.login(client)

    res = client.post(
        _feedback_url(draft_pid),
        json={**VALID_FEEDBACK, "workflowId": workflow_id},
    )

    assert res.status_code == 201
    assert res.json == {"id": 1, "rating": "positive"}

    assert len(fake_orcha.calls) == 1
    call = fake_orcha.calls[0]
    assert call["url"] == f"{ORCHA_URL}/workflows/{workflow_id}/feedback"

    token = _bearer_token(call)
    assert jwt.get_unverified_header(token)["kid"] == KEY_ID
    claims = jwt.decode(
        token,
        orcha_private_key.public_key(),
        algorithms=["RS256"],
        issuer=TENANT,
    )
    assert claims["workflow_id"] == workflow_id


def test_feedback_identifies_caller_to_orcha(
    client, test_user, orcha_config, fake_orcha, draft_pid
):
    """ORCHA receives the caller's user ID so it can check workflow ownership."""
    test_user.login(client)

    res = client.post(_feedback_url(draft_pid), json=VALID_FEEDBACK)

    assert res.status_code == 201
    assert fake_orcha.calls[0]["json"] == {
        "field_path": VALID_FEEDBACK["fieldPath"],
        "rating": VALID_FEEDBACK["rating"],
        "comment": VALID_FEEDBACK["comment"],
        "user_id": str(test_user.id),
    }


@pytest.mark.parametrize(
    "orcha_status,expected_error",
    [
        (401, "Feedback service authorization failed."),
        (403, "Feedback service authorization failed."),
        (404, "Failed to send feedback"),
    ],
)
def test_feedback_rejected_by_orcha(
    client, test_user, orcha_config, fake_orcha, draft_pid, orcha_status,
    expected_error,
):
    """When ORCHA refuses the feedback (e.g. not the owner), so does Zenodo."""
    test_user.login(client)
    fake_orcha.response = FakeResponse(orcha_status, {"detail": "Not allowed"})

    res = client.post(_feedback_url(draft_pid), json=VALID_FEEDBACK)

    assert res.status_code == 502
    assert res.json == {"error": expected_error}


@pytest.mark.parametrize(
    "body,invalid_field",
    [
        ({}, "workflowId"),
        ({**VALID_FEEDBACK, "workflowId": ""}, "workflowId"),
        ({**VALID_FEEDBACK, "fieldPath": None}, "fieldPath"),
        ({**VALID_FEEDBACK, "rating": ""}, "rating"),
        ({**VALID_FEEDBACK, "rating": "meh"}, "rating"),
    ],
)
def test_feedback_invalid_body_is_not_forwarded(
    client, test_user, orcha_config, fake_orcha, body, invalid_field
):
    """Invalid feedback is rejected before anything is signed or sent."""
    test_user.login(client)

    res = client.post(_feedback_url(), json=body)

    assert res.status_code == 400
    assert invalid_field in {error["field"] for error in res.json["errors"]}
    assert fake_orcha.calls == []


def test_feedback_dev_mode_sends_no_token(
    client, test_user, orcha_config, fake_orcha, draft_pid, monkeypatch, app
):
    """A local ORCHA with authentication off gets no Authorization header."""
    monkeypatch.setitem(app.config, "RDM_ORCHA_DEV_MODE", True)
    test_user.login(client)

    res = client.post(_feedback_url(draft_pid), json=VALID_FEEDBACK)

    assert res.status_code == 201
    assert "Authorization" not in fake_orcha.calls[0]["headers"]


def test_feedback_requires_orcha_enabled(
    client, test_user, orcha_config, fake_orcha, monkeypatch, app
):
    """Nothing is sent to ORCHA when ORCHA is disabled for the caller."""
    monkeypatch.setitem(app.config, "RDM_ORCHA_ENABLED", False)
    test_user.login(client)

    res = client.post(_feedback_url(), json=VALID_FEEDBACK)

    assert res.status_code == 403
    assert fake_orcha.calls == []


def test_feedback_requires_authentication(
    client, orcha_config, fake_orcha, draft_pid
):
    """Anonymous callers are rejected before anything is sent to ORCHA."""
    res = client.post(_feedback_url(draft_pid), json=VALID_FEEDBACK)

    assert res.status_code == 401
    assert fake_orcha.calls == []


def test_feedback_requires_manage_permission(
    client, uploader, orcha_config, fake_orcha, draft_pid
):
    """Users without access to the draft are refused.

    ``read_draft`` masks drafts the caller cannot see as not found, so a user
    without any access gets a 404 and nothing is sent to ORCHA.
    """
    uploader.login(client)

    res = client.post(_feedback_url(draft_pid), json=VALID_FEEDBACK)

    assert res.status_code == 404
    assert fake_orcha.calls == []
