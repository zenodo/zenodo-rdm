# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test WSGI middleware."""

import pytest
from flask import Flask, request

from zenodo_rdm.wsgi import register_chunked_requests


@pytest.fixture()
def echo_client():
    """Client for a minimal app that returns the request body."""
    app = Flask("echo")
    app.post("/")(lambda: request.get_data())
    register_chunked_requests(app)
    return app.test_client()


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"HTTP_TRANSFER_ENCODING": "chunked"},
        {"HTTP_TRANSFER_ENCODING": "Chunked"},
        {"HTTP_TRANSFER_ENCODING": "gzip, chunked"},
        # The server terminates the stream itself
        {
            "HTTP_TRANSFER_ENCODING": "chunked",
            "CONTENT_LENGTH": "",
            "wsgi.input_terminated": True,
        },
    ],
)
def test_body_is_read(echo_client, environ):
    """The body is complete, chunked or not."""
    res = echo_client.post("/", data=b"content", environ_overrides=environ)
    assert res.status_code == 200
    assert res.data == b"content"


def test_empty_chunked_body(echo_client):
    """An empty chunked body has a known length of zero."""
    res = echo_client.post(
        "/",
        environ_overrides={"HTTP_TRANSFER_ENCODING": "chunked", "CONTENT_LENGTH": "0"},
    )
    assert res.status_code == 200
    assert res.data == b""


def test_unknown_length_is_rejected(echo_client):
    """A body that can't be read is rejected, rather than taken as empty."""
    res = echo_client.post(
        "/",
        data=b"content",
        environ_overrides={"HTTP_TRANSFER_ENCODING": "chunked", "CONTENT_LENGTH": ""},
    )
    assert res.status_code == 411
    assert res.json["status"] == 411
