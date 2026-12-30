# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test ``Transfer-Encoding: chunked`` and invalid bodies in the legacy API."""

from copy import deepcopy
from io import BytesIO

import pytest

DEPOSIT_DATA = {
    "metadata": {
        "upload_type": "dataset",
        "title": "Chunked",
        "creators": [{"name": "Doe, John"}],
        "publication_date": "2020-01-01",
        "description": "Chunked requests test",
        "access_right": "open",
    }
}

# nginx passes the decoded body and its length, but keeps the client's header.
CHUNKED = {"HTTP_TRANSFER_ENCODING": "chunked"}
CHUNKED_NO_LENGTH = {**CHUNKED, "CONTENT_LENGTH": ""}


@pytest.fixture()
def deposit(client, deposit_url, headers, uploader):
    """Create a deposit, with a logged-in client."""
    uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    return res.json


def test_chunked_create_and_update(client, deposit_url, headers, uploader):
    """Metadata sent in chunked requests is saved."""
    client = uploader.api_login(client)
    res = client.post(
        deposit_url, json=DEPOSIT_DATA, headers=headers, environ_overrides=CHUNKED
    )
    assert res.status_code == 201, res.json
    assert res.json["metadata"]["title"] == "Chunked"

    data = deepcopy(DEPOSIT_DATA)
    data["metadata"]["title"] = "Updated"
    res = client.put(
        res.json["links"]["self"],
        json=data,
        headers=headers,
        environ_overrides=CHUNKED,
    )
    assert res.status_code == 200, res.json
    assert res.json["metadata"]["title"] == "Updated"


def test_chunked_file_upload(client, deposit, files_headers):
    """Files sent in chunked requests are stored in full, also when replaced."""
    url = f"{deposit['links']['bucket']}/data.txt"
    for content in (b"1, 2, 3", b"4, 5, 6, 7"):
        res = client.put(
            url,
            headers=files_headers,
            data=BytesIO(content),
            environ_overrides=CHUNKED,
        )
        assert res.status_code == 201, res.json
        assert res.json["size"] == len(content)
        assert client.get(url).data == content


def test_chunked_multipart_upload(client, deposit):
    """Files sent in chunked multipart requests are stored in full."""
    res = client.post(
        deposit["links"]["files"],
        data={"name": "one.txt", "file": (BytesIO(b"one"), "one.txt")},
        content_type="multipart/form-data",
        environ_overrides=CHUNKED,
    )
    assert res.status_code == 201, res.json
    assert res.json["filesize"] == 3


def test_chunked_upload_without_length(client, deposit, files_headers):
    """An unreadable upload is rejected and doesn't touch the existing file."""
    url = f"{deposit['links']['bucket']}/data.txt"
    res = client.put(url, headers=files_headers, data=BytesIO(b"1, 2, 3"))
    assert res.status_code == 201, res.json

    res = client.put(
        url,
        headers=files_headers,
        data=BytesIO(b"4, 5"),
        environ_overrides=CHUNKED_NO_LENGTH,
    )
    assert res.status_code == 411
    assert client.get(url).data == b"1, 2, 3"


@pytest.mark.parametrize("body", [b"", b"null", b"[]", b'"text"'])
def test_body_not_an_object(client, deposit, deposit_url, headers, body):
    """Bodies that aren't JSON objects are a client error."""
    res = client.post(deposit_url, data=body, headers=headers)
    assert res.status_code == 400, res.json
    res = client.put(deposit["links"]["self"], data=body, headers=headers)
    assert res.status_code == 400, res.json
