# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for validating the JSON bodies sent to the ORCHA resource."""

import pytest
import requests
from invenio_rdm_records.proxies import current_rdm_records

from zenodo_rdm.orcha import extraction

BASE_URL = "https://127.0.0.1:5000"
ORCHA_URL = "https://orcha.test"
PID_VALUE = "abcd-1234"
WORKFLOW_ID = "wf-1234"

VALID_FEEDBACK = {
    "workflowId": WORKFLOW_ID,
    "fieldPath": "metadata.title",
    "rating": "positive",
    "comment": "Spot on",
}

NOT_AN_OBJECT = [["file.pdf"], [], "file.pdf", 42, True]


def _workflow_url(pid_value=PID_VALUE):
    """URL of the route that starts an extraction workflow for a draft."""
    return f"{BASE_URL}/uploads/{pid_value}/orcha"


def _feedback_url(pid_value=PID_VALUE):
    """URL of the feedback route for a draft."""
    return f"{BASE_URL}/uploads/{pid_value}/orcha/feedback"


class FakeResponse:
    """Minimal stand-in for a ``requests`` response from ORCHA."""

    def __init__(self, status_code, json_data):
        """Constructor."""
        self.status_code = status_code
        self._json = json_data

    def json(self):
        """Return the JSON body."""
        return self._json

    def raise_for_status(self):
        """Raise like ``requests`` does for error statuses."""
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class FakeOrcha:
    """Records the requests sent to ORCHA and the draft files asked for."""

    def __init__(self):
        """Constructor."""
        self.calls = []
        self.file_keys = []

    def post(self, url, **kwargs):
        """Replace ``requests.post`` for both the workflow and the feedback."""
        self.calls.append({"url": url, **kwargs})
        if url.endswith("/feedback"):
            return FakeResponse(201, {"id": 1, "rating": kwargs["json"]["rating"]})
        return FakeResponse(201, {"public_id": WORKFLOW_ID})

    def file_download_url(self, pid_value, orcha, key=None):
        """Replace the signed draft file URL lookup."""
        self.file_keys.append(key)
        return f"{BASE_URL}/uploads/{pid_value}/orcha/files/{key or 'first.pdf'}"


@pytest.fixture()
def orcha_config(app, monkeypatch):
    """Enable ORCHA against a local instance with authentication off."""
    config = {
        "RDM_ORCHA_ENABLED": True,
        "RDM_ORCHA_DEV_MODE": True,
        "RDM_ORCHA_URL": ORCHA_URL,
        "RDM_ORCHA_PUBLIC_URL": "/orcha-proxy",
    }
    for key, value in config.items():
        monkeypatch.setitem(app.config, key, value)
    return config


@pytest.fixture()
def fake_orcha(monkeypatch):
    """Intercept the requests sent to ORCHA and the draft file lookup."""
    orcha = FakeOrcha()
    monkeypatch.setattr(requests, "post", orcha.post)
    monkeypatch.setattr(extraction, "_file_download_url", orcha.file_download_url)
    return orcha


@pytest.fixture()
def logged_in_client(client, test_user, orcha_config, fake_orcha):
    """Client logged in as a user who can use ORCHA."""
    test_user.login(client)
    return client


@pytest.fixture()
def draft_pid(test_user, running_app, db, minimal_record):
    """A real draft owned by the test user, for the feedback route."""
    service = current_rdm_records.records_service
    draft = service.create(test_user.identity, minimal_record)
    return draft.id


@pytest.mark.parametrize("body", NOT_AN_OBJECT)
def test_workflow_rejects_body_that_is_not_an_object(
    logged_in_client, fake_orcha, body
):
    """A JSON body that isn't an object is rejected before a workflow starts."""
    res = logged_in_client.post(_workflow_url(), json=body)

    assert res.status_code == 400
    assert res.json["errors"] == [
        {"field": "_schema", "messages": ["Invalid input type."]}
    ]
    assert fake_orcha.file_keys == []
    assert fake_orcha.calls == []


@pytest.mark.parametrize("file_key", [["file.pdf"], {"key": "file.pdf"}, 42])
def test_workflow_rejects_file_key_that_is_not_a_string(
    logged_in_client, fake_orcha, file_key
):
    """``fileKey`` has to be a string."""
    res = logged_in_client.post(_workflow_url(), json={"fileKey": file_key})

    assert res.status_code == 400
    assert res.json["errors"][0]["field"] == "fileKey"
    assert fake_orcha.calls == []


def test_workflow_rejects_malformed_json(logged_in_client, fake_orcha):
    """A body that isn't JSON is rejected instead of being ignored."""
    res = logged_in_client.post(
        _workflow_url(), data="{not json", content_type="application/json"
    )

    assert res.status_code == 400
    assert fake_orcha.calls == []


def test_workflow_uses_requested_file(logged_in_client, fake_orcha):
    """A valid object body starts a workflow for the requested file."""
    res = logged_in_client.post(
        _workflow_url(), json={"fileKey": "article.pdf", "unused": "ignored"}
    )

    assert res.status_code == 200
    assert res.json == {
        "workflowId": WORKFLOW_ID,
        "streamUrl": f"/orcha-proxy/workflows/{WORKFLOW_ID}/stream",
        "workflowUrl": f"/orcha-proxy/workflows/{WORKFLOW_ID}",
    }
    assert fake_orcha.file_keys == ["article.pdf"]
    assert len(fake_orcha.calls) == 1
    assert fake_orcha.calls[0]["url"] == f"{ORCHA_URL}/workflows/"
    assert fake_orcha.calls[0]["json"]["params"] == {
        "url": f"{BASE_URL}/uploads/{PID_VALUE}/orcha/files/article.pdf"
    }


@pytest.mark.parametrize(
    "kwargs",
    [
        # The deposit form sends no body when no file is picked.
        {},
        {"json": {}},
        {"json": {"fileKey": None}},
    ],
)
def test_workflow_without_file_key_uses_first_file(
    logged_in_client, fake_orcha, kwargs
):
    """Without a ``fileKey`` the workflow runs on the draft's first file."""
    res = logged_in_client.post(_workflow_url(), **kwargs)

    assert res.status_code == 200
    assert res.json["workflowId"] == WORKFLOW_ID
    assert fake_orcha.file_keys == [None]


def test_workflow_requires_orcha_enabled(
    logged_in_client, fake_orcha, monkeypatch, app
):
    """Callers without ORCHA are refused before their body is looked at."""
    monkeypatch.setitem(app.config, "RDM_ORCHA_ENABLED", False)

    res = logged_in_client.post(_workflow_url(), json=["file.pdf"])

    assert res.status_code == 403
    assert fake_orcha.calls == []


@pytest.mark.parametrize("body", NOT_AN_OBJECT)
def test_feedback_rejects_body_that_is_not_an_object(
    logged_in_client, fake_orcha, body
):
    """A JSON body that isn't an object is rejected before anything is sent."""
    res = logged_in_client.post(_feedback_url(), json=body)

    assert res.status_code == 400
    assert res.json["errors"] == [
        {"field": "_schema", "messages": ["Invalid input type."]}
    ]
    assert fake_orcha.calls == []


@pytest.mark.parametrize(
    "body,field",
    [
        ({}, "workflowId"),
        ({**VALID_FEEDBACK, "workflowId": ""}, "workflowId"),
        ({**VALID_FEEDBACK, "workflowId": ["wf-1234"]}, "workflowId"),
        ({**VALID_FEEDBACK, "fieldPath": None}, "fieldPath"),
        ({**VALID_FEEDBACK, "fieldPath": {"path": "metadata.title"}}, "fieldPath"),
        ({**VALID_FEEDBACK, "rating": ""}, "rating"),
        ({**VALID_FEEDBACK, "rating": "meh"}, "rating"),
        ({**VALID_FEEDBACK, "comment": ["Spot on"]}, "comment"),
    ],
)
def test_feedback_rejects_invalid_fields(logged_in_client, fake_orcha, body, field):
    """Missing, empty and wrongly typed fields are rejected by name."""
    res = logged_in_client.post(_feedback_url(), json=body)

    assert res.status_code == 400
    assert field in {error["field"] for error in res.json["errors"]}
    assert fake_orcha.calls == []


@pytest.mark.parametrize(
    "body,comment",
    [
        (VALID_FEEDBACK, "Spot on"),
        ({**VALID_FEEDBACK, "comment": None}, None),
        ({k: v for k, v in VALID_FEEDBACK.items() if k != "comment"}, None),
        ({**VALID_FEEDBACK, "unused": "ignored"}, "Spot on"),
    ],
)
def test_feedback_forwards_valid_object(
    logged_in_client, test_user, fake_orcha, draft_pid, body, comment
):
    """A valid object body is forwarded to ORCHA unchanged."""
    res = logged_in_client.post(_feedback_url(draft_pid), json=body)

    assert res.status_code == 201
    assert res.json == {"id": 1, "rating": "positive"}
    assert len(fake_orcha.calls) == 1
    assert fake_orcha.calls[0]["url"] == (
        f"{ORCHA_URL}/workflows/{WORKFLOW_ID}/feedback"
    )
    assert fake_orcha.calls[0]["json"] == {
        "field_path": "metadata.title",
        "rating": "positive",
        "comment": comment,
        "user_id": str(test_user.id),
    }


def test_feedback_requires_orcha_enabled(
    logged_in_client, fake_orcha, monkeypatch, app
):
    """Callers without ORCHA are refused before their body is looked at."""
    monkeypatch.setitem(app.config, "RDM_ORCHA_ENABLED", False)

    res = logged_in_client.post(_feedback_url(), json=["file.pdf"])

    assert res.status_code == 403
    assert fake_orcha.calls == []


class FakeStream:
    """Minimal stand-in for a streamed ``requests`` response from ORCHA."""

    status_code = 200
    headers = {"Content-Type": "text/event-stream"}

    def __init__(self):
        """Constructor."""
        self.closed = False

    def iter_content(self, chunk_size=None):
        """Yield the event stream."""
        yield b"data: one\n\n"
        yield b"data: two\n\n"

    def close(self):
        """Record that the stream was closed."""
        self.closed = True


def test_proxy_streams_to_event_source(logged_in_client, monkeypatch):
    """The proxy answers EventSource, which only accepts an event stream."""
    calls = []
    upstream = FakeStream()

    def fake_get(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return upstream

    monkeypatch.setattr(requests, "get", fake_get)

    res = logged_in_client.get(
        f"{BASE_URL}/orcha-proxy/workflows/{WORKFLOW_ID}/stream",
        headers={"Accept": "text/event-stream"},
    )

    assert res.status_code == 200
    assert res.mimetype == "text/event-stream"
    assert res.data == b"data: one\n\ndata: two\n\n"
    assert upstream.closed
    assert calls[0]["url"] == f"{ORCHA_URL}/workflows/{WORKFLOW_ID}/stream"


def test_file_download_serves_any_accept_header(client, orcha_config, monkeypatch):
    """ORCHA can download the draft file whatever ``Accept`` it sends."""
    looked_up = []

    class FakeObjectVersion:
        def send_file(self):
            return extraction.Response(b"%PDF-1.7", mimetype="application/pdf")

    class FakeRecordFile:
        object_version = FakeObjectVersion()

    def fake_record_file(pid_value, key=None, identity=None):
        looked_up.append((pid_value, key))
        return None, key, FakeRecordFile()

    monkeypatch.setattr(extraction, "_record_file", fake_record_file)

    res = client.get(
        f"/uploads/{PID_VALUE}/orcha/files/folder/article.pdf",
        headers={"Accept": "application/pdf"},
    )

    assert res.status_code == 200
    assert res.data == b"%PDF-1.7"
    assert looked_up == [(PID_VALUE, "folder/article.pdf")]
