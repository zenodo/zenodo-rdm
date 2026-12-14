# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test file downloads through the EOS HTTP gateway."""

import time
from io import BytesIO
from urllib.parse import quote

import pytest
from invenio_app import factory as app_factory
from invenio_files_rest.proxies import current_files_rest

from zenodo_rdm.files import EOSFilesOffload, gateway_storage_factory

BASE_URL = "https://127.0.0.1:5000"
GATEWAY_URL = "https://gateway.test"
EOS_HOST = "https://eos.test"
TOKEN = "zteos64:MDAwMDAx-_%3d%3d"


class FakeEOSResponse:
    """Response of the EOS REST API."""

    def __init__(self, body, status_code=200):
        self.body = body
        self.status_code = status_code
        self.ok = status_code < 400
        self.text = str(body)

    def json(self):
        return self.body


class FakeEOSSession:
    """Session that answers EOS token requests and records them."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


# Test against the API app, where the downloads are (read by pytest-invenio)
create_app = app_factory.create_api


@pytest.fixture()
def eos_session(monkeypatch):
    """Answer EOS token requests with a token."""
    session = FakeEOSSession(
        FakeEOSResponse({"retc": "0", "stdErr": "", "stdOut": f"{TOKEN}\n"})
    )
    monkeypatch.setattr(EOSFilesOffload, "_get_auth_session", lambda self: session)
    return session


@pytest.fixture()
def gateway(test_app, location, set_app_config_fn_scoped, monkeypatch):
    """Serve the test location's files through the gateway."""
    set_app_config_fn_scoped(
        {
            "ZENODO_EOS_GATEWAY_URL": GATEWAY_URL,
            "ZENODO_EOS_GATEWAY_ROOT_PATH": location.uri,
            "ZENODO_EOS_GATEWAY_TOKEN_TTL": 300,
            "ZENODO_EOS_OFFLOAD_HTTPHOST": EOS_HOST,
            "ZENODO_EOS_OFFLOAD_ENABLED": False,
            "FILES_REST_XSENDFILE_ENABLED": False,
        }
    )
    # The factory is read once and cached, so FILES_REST_STORAGE_FACTORY can't
    # be changed per test
    monkeypatch.setattr(
        current_files_rest._get_current_object(),
        "storage_factory",
        gateway_storage_factory,
    )
    return location


@pytest.fixture()
def record_urls(test_app, uploader, client, headers):
    """Publish a record with "figure.png" and an extra format, and get its URLs."""
    client = uploader.login(client)
    res = client.post(
        f"{BASE_URL}/deposit/depositions",
        headers=headers,
        json={
            "metadata": {
                "title": "Gateway downloads",
                "upload_type": "dataset",
                "description": "Gateway downloads",
                "creators": [{"name": "Doe, John", "affiliation": "Zenodo"}],
            }
        },
    )
    assert res.status_code == 201
    deposit_url = f"{BASE_URL}/deposit/depositions/{res.json['id']}"

    res = client.post(
        f"{deposit_url}/files",
        headers=headers,
        data={"name": "figure.png", "file": (BytesIO(b"png bytes"), "figure.png")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201

    res = client.put(
        f"{deposit_url}/formats",
        data=BytesIO(b"custom xml"),
        headers={"Content-Type": "application/custom+xml"},
    )
    assert res.status_code == 200

    res = client.post(f"{deposit_url}/actions/publish", headers=headers)
    assert res.status_code == 202
    recid = res.json["record_id"]
    uploader.logout(client)

    return {
        "content": f"{BASE_URL}/records/{recid}/files/figure.png/content",
        "formats": f"{BASE_URL}/records/{recid}/formats",
    }


def _expected_location(eos_path, root, disposition, mimetype="image/png"):
    query = (
        f"response-content-type={quote(mimetype, safe='')}"
        f"&response-content-disposition={quote(disposition, safe='')}"
    )
    return f"{GATEWAY_URL}{eos_path[len(root) :]}?{query}&{TOKEN}"


def test_download_redirects_to_gateway(gateway, eos_session, record_urls, client):
    """A download redirects to the gateway, with a token for that file."""
    res = client.get(record_urls["content"])

    assert res.status_code == 302
    assert res.headers["Cache-Control"] == "no-store"

    assert len(eos_session.calls) == 1
    url, kwargs = eos_session.calls[0]
    assert url == f"{EOS_HOST}/v1/eos/rest/gateway/token_cmd"
    assert kwargs["timeout"] == 5
    token_request = kwargs["json"]
    eos_path = token_request.pop("path")
    assert eos_path.startswith(f"{gateway.uri}/")
    assert eos_path.endswith("/data")
    expires = int(token_request.pop("expires"))
    assert 295 <= expires - time.time() <= 300
    assert token_request == {"permission": "r", "allowtree": False}

    assert res.headers["Location"] == _expected_location(
        eos_path, gateway.uri, "inline; filename=figure.png"
    )


def test_extra_format_redirects_to_gateway(gateway, eos_session, record_urls, client):
    """Legacy extra format downloads keep the gateway redirect."""
    res = client.get(
        record_urls["formats"], query_string={"mimetype": "application/custom+xml"}
    )

    assert res.status_code == 302
    eos_path = eos_session.calls[0][1]["json"]["path"]
    # The file is named "custom+xml", with no known extension, so it's sent
    # as an attachment
    assert res.headers["Location"] == _expected_location(
        eos_path,
        gateway.uri,
        "attachment; filename=custom+xml",
        mimetype="application/octet-stream",
    )


def test_head_is_not_redirected(gateway, eos_session, record_urls, client):
    """HEAD requests are answered here, with the file's headers."""
    res = client.head(record_urls["content"])

    assert res.status_code == 200
    assert eos_session.calls == []
    assert res.headers["Content-Length"] == str(len(b"png bytes"))
    assert res.headers["Content-MD5"] == "847bee05ce221ee20516f48581e44313"
    assert res.headers["ETag"] == '"md5:847bee05ce221ee20516f48581e44313"'


def test_token_error_falls_back(gateway, eos_session, record_urls, client):
    """If EOS refuses the token, the file is sent from here, with all its headers."""
    eos_session.response = FakeEOSResponse(
        {"retc": "22", "stdErr": "error: no permission!", "stdOut": ""}
    )

    res = client.get(record_urls["content"])

    assert res.status_code == 200
    assert res.data == b"png bytes"
    assert len(eos_session.calls) == 1
    assert res.headers["Content-MD5"] == "847bee05ce221ee20516f48581e44313"
    assert res.headers["ETag"] == '"md5:847bee05ce221ee20516f48581e44313"'
    assert res.headers["Content-Type"] == "image/png"


def test_token_http_error_falls_back(gateway, eos_session, record_urls, client):
    """If the EOS REST API fails, the file is sent from here."""
    eos_session.response = FakeEOSResponse("Not Implemented", status_code=501)

    res = client.get(record_urls["content"])

    assert res.status_code == 200
    assert res.data == b"png bytes"


def test_file_outside_gateway_root_falls_back(
    gateway, eos_session, record_urls, client, set_app_config_fn_scoped
):
    """Files the gateway doesn't serve are sent from here, without asking for a token."""
    set_app_config_fn_scoped({"ZENODO_EOS_GATEWAY_ROOT_PATH": "/eos/elsewhere"})

    res = client.get(record_urls["content"])

    assert res.status_code == 200
    assert res.data == b"png bytes"
    assert eos_session.calls == []
