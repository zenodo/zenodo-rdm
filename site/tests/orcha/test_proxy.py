# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the ORCHA proxy route."""

import socket

import pytest
import requests

from zenodo_rdm.orcha import extraction

BASE_URL = "https://127.0.0.1:5000"
ORCHA_URL = "https://orcha.test"
PROXY_URL = f"{BASE_URL}/orcha-proxy/workflows/wf-1234"


class FakeStreamResponse:
    """Minimal stand-in for a streamed ``requests`` response from ORCHA."""

    def __init__(self, chunks, status_code=200, content_type="text/event-stream"):
        """Constructor."""
        self.status_code = status_code
        self.headers = {"Content-Type": content_type}
        self.chunks = chunks
        self.chunk_size = "not read"
        self.yielded = 0
        self.closed = False

    def iter_content(self, chunk_size=1):
        """Yield the body chunks, counting how many were read."""
        self.chunk_size = chunk_size
        for chunk in self.chunks:
            self.yielded += 1
            yield chunk

    def close(self):
        """Release the connection."""
        self.closed = True


class FakeOrcha:
    """Records proxied requests and replies with ``response`` or raises ``error``."""

    def __init__(self):
        """Constructor."""
        self.calls = []
        self.response = FakeStreamResponse([b"data: one\n\n", b"", b"data: two\n\n"])
        self.error = None

    def get(self, url, **kwargs):
        """Replace ``requests.get``."""
        self.calls.append({"url": url, **kwargs})
        if self.error is not None:
            raise self.error
        return self.response


@pytest.fixture()
def orcha_config(app, monkeypatch):
    """Enable ORCHA with authentication on."""
    config = {
        "RDM_ORCHA_ENABLED": True,
        "RDM_ORCHA_DEV_MODE": False,
        "RDM_ORCHA_URL": ORCHA_URL,
        "RDM_ORCHA_SSL_VERIFY": True,
    }
    for key, value in config.items():
        monkeypatch.setitem(app.config, key, value)
    return config


@pytest.fixture()
def fake_orcha(monkeypatch):
    """Intercept the requests the proxy route sends to ORCHA."""
    orcha = FakeOrcha()
    monkeypatch.setattr(extraction.requests, "get", orcha.get)
    return orcha


def test_proxy_streams_successful_response(client, test_user, orcha_config, fake_orcha):
    """A reachable ORCHA is streamed through, not read upfront."""
    test_user.login(client)
    upstream = fake_orcha.response
    res = client.get(PROXY_URL, buffered=False)
    try:
        assert res.status_code == 200
        assert res.mimetype == "text/event-stream"
        assert res.headers["Cache-Control"] == "no-cache"
        assert res.headers["X-Accel-Buffering"] == "no"

        call = fake_orcha.calls[0]
        assert call["url"] == f"{ORCHA_URL}/workflows/wf-1234"
        assert call["stream"] is True
        # The test client pulls the first chunk to start the response; the
        # rest is only read from ORCHA as the client consumes the body.
        assert upstream.yielded < len(upstream.chunks)

        assert res.get_data() == b"data: one\n\ndata: two\n\n"
    finally:
        # Closing ends the stream, which releases its request context.
        res.close()

    assert upstream.chunk_size is None
    assert upstream.yielded == len(upstream.chunks)
    assert upstream.closed


def test_proxy_passes_through_upstream_status(
    client, test_user, orcha_config, fake_orcha
):
    """An ORCHA error that has a response is relayed as-is."""
    test_user.login(client)
    fake_orcha.response = FakeStreamResponse(
        [b'{"detail": "Not found"}'], status_code=404, content_type="application/json"
    )

    res = client.get(PROXY_URL)

    assert res.status_code == 404
    assert res.json == {"detail": "Not found"}


@pytest.mark.parametrize(
    "error,expected_status,expected_error",
    [
        (
            requests.ConnectionError("Connection refused"),
            503,
            "Workflow service unavailable.",
        ),
        (
            requests.exceptions.SSLError("certificate verify failed"),
            503,
            "Workflow service unavailable.",
        ),
        # Both a ``ConnectionError`` and a ``Timeout``: must report as a timeout.
        (
            requests.ConnectTimeout("connect timed out"),
            504,
            "Workflow service timed out.",
        ),
        (
            requests.ReadTimeout("read timed out"),
            504,
            "Workflow service timed out.",
        ),
    ],
)
def test_proxy_upstream_failure(
    client, test_user, orcha_config, fake_orcha, error, expected_status, expected_error
):
    """Failing to reach ORCHA returns a controlled JSON error."""
    test_user.login(client)
    fake_orcha.error = error

    res = client.get(PROXY_URL)

    assert res.status_code == expected_status
    assert res.json == {"error": expected_error}


def test_proxy_refused_connection(client, test_user, app, orcha_config, monkeypatch):
    """A real refused connection, with nothing mocked, returns a 503."""
    test_user.login(client)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
    monkeypatch.setitem(app.config, "RDM_ORCHA_URL", f"http://127.0.0.1:{closed_port}")

    res = client.get(PROXY_URL)

    assert res.status_code == 503
    assert res.json == {"error": "Workflow service unavailable."}


def test_proxy_requires_authentication(client, orcha_config, fake_orcha):
    """Anonymous callers are rejected before anything is sent to ORCHA."""
    res = client.get(PROXY_URL)

    assert res.status_code == 401
    assert fake_orcha.calls == []


@pytest.mark.parametrize("bad_subpath", ["admin/x", "workflows/a/../../admin"])
def test_proxy_rejects_other_paths(
    client, test_user, orcha_config, fake_orcha, bad_subpath
):
    """Only workflow status and stream paths are proxied."""
    test_user.login(client)

    res = client.get(f"{BASE_URL}/orcha-proxy/{bad_subpath}")

    assert res.status_code == 404
    assert fake_orcha.calls == []


def test_proxy_moves_token_to_authorization_header(
    client, test_user, orcha_config, fake_orcha
):
    """The ?token= query param becomes the upstream Authorization header."""
    test_user.login(client)

    res = client.get(f"{PROXY_URL}?token=SECRET&other=1")
    try:
        assert res.status_code == 200
        assert res.get_data() == b"data: one\n\ndata: two\n\n"
    finally:
        res.close()

    assert len(fake_orcha.calls) == 1
    call = fake_orcha.calls[0]
    assert call["url"] == f"{ORCHA_URL}/workflows/wf-1234"
    assert call["headers"]["Authorization"] == "Bearer SECRET"
    assert "token" not in call["params"]
    assert call["params"] == {"other": ["1"]}
