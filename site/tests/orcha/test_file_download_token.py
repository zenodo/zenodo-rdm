# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the ORCHA file download token verification."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from zenodo_rdm.orcha import extraction

BASE_URL = "https://127.0.0.1:5000"
ORCHA_URL = "https://orcha.test"
TENANT = "zenodo-test"
KEY_ID = "kid-test"
PID_VALUE = "abcd-1234"
FILE_KEY = "article.pdf"


def _download_url(pid_value=PID_VALUE, key=FILE_KEY, token=None):
    """URL of the file download route for a draft file."""
    url = f"{BASE_URL}/uploads/{pid_value}/orcha/files/{key}"
    return f"{url}?token={token}" if token else url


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
def served_file(monkeypatch):
    """Serve a fake draft file without touching the database."""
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
    return looked_up


def _mint_token(
    private_key,
    pid_value=PID_VALUE,
    key=FILE_KEY,
    scope="orcha:file-download",
    expiry=timedelta(minutes=30),
):
    """Mint a file download token like ``_file_download_token`` does."""
    return jwt.encode(
        {
            "scope": scope,
            "pid": pid_value,
            "key": key,
            "iss": TENANT,
            "exp": datetime.now(UTC) + expiry,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": KEY_ID},
    )


def test_file_download_valid_token(
    client, orcha_config, served_file, orcha_private_key
):
    """A valid token serves the draft file."""
    token = _mint_token(orcha_private_key)

    res = client.get(_download_url(token=token))

    assert res.status_code == 200
    assert res.data == b"%PDF-1.7"
    assert served_file == [(PID_VALUE, FILE_KEY)]


def test_file_download_missing_token(client, orcha_config, served_file):
    """No token is rejected before the draft is looked up."""
    res = client.get(_download_url())

    assert res.status_code == 401
    assert served_file == []


def test_file_download_expired_token(
    client, orcha_config, served_file, orcha_private_key
):
    """An expired token is rejected before the draft is looked up."""
    token = _mint_token(orcha_private_key, expiry=timedelta(minutes=-30))

    res = client.get(_download_url(token=token))

    assert res.status_code == 401
    assert served_file == []


def test_file_download_invalid_signature(client, orcha_config, served_file):
    """A token signed by another key is rejected before the draft is looked up."""
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = _mint_token(other_key)

    res = client.get(_download_url(token=token))

    assert res.status_code == 401
    assert served_file == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"key": "other.pdf"},
        {"pid_value": "other-1234"},
        {"scope": "other-scope"},
    ],
)
def test_file_download_token_for_other_file(
    client, orcha_config, served_file, orcha_private_key, kwargs
):
    """A token minted for another scope, pid or key is rejected."""
    token = _mint_token(orcha_private_key, **kwargs)

    res = client.get(_download_url(token=token))

    assert res.status_code == 403
    assert served_file == []


def test_file_download_ignores_per_user_orcha_gate(
    client, orcha_config, served_file, monkeypatch, app, orcha_private_key
):
    """The worker has no user session, so its signed URL must not need it."""
    monkeypatch.setitem(app.config, "RDM_ORCHA_ENABLED", lambda: False)
    token = _mint_token(orcha_private_key)

    res = client.get(_download_url(token=token))

    assert res.status_code == 200
    assert res.data == b"%PDF-1.7"
    assert served_file == [(PID_VALUE, FILE_KEY)]
