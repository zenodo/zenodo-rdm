# SPDX-License-Identifier: GPL-3.0-or-later
"""Landing page redirect tests."""

from types import SimpleNamespace

import pytest
from flask import Flask

from zenodo_rdm.related_redirect import FIELD, redirect_landing_page

URL = "https://repository.ruangkarya.id/book/antropologi-budaya-sebagai-ilmu-bantu-sejarah/"
PATH = "/records/25821722"


class Record(dict):
    """Minimal record returned by a permitted service read."""

    pid = SimpleNamespace(pid_value="25821722")


@pytest.fixture
def record():
    """Published public metadata."""
    item = Record(
        access={"record": "public"},
        custom_fields={FIELD: URL},
        metadata={"related_identifiers": [{"scheme": "url", "identifier": URL}]},
    )
    item.deletion_status = SimpleNamespace(is_deleted=False)
    return item


@pytest.fixture
def client(record):
    """Exercise Flask's response handling around the service hook."""
    app = Flask(__name__)
    app.config["RDM_RELATED_REDIRECT_HOSTS"] = ["repository.ruangkarya.id"]

    @app.route("/records/<pid_value>", endpoint="invenio_app_rdm_records.record_detail")
    @app.route("/api/records/<pid_value>")
    def detail(pid_value):
        redirect_landing_page(record)
        return "normal"

    return app.test_client()


def test_redirect(client):
    """A canonical GET or HEAD skips rendering."""
    for method in (client.get, client.head):
        response = method(PATH)
        assert response.status_code == 302
        assert response.location == URL
        assert response.cache_control.no_store


@pytest.mark.parametrize(
    "path", [PATH + "?preview=1", PATH + "?view=1", "/api" + PATH, "/records/2"]
)
def test_other_views(client, path):
    """Other requests remain unchanged."""
    assert client.get(path).data == b"normal"


@pytest.mark.parametrize(
    "url",
    [
        "",
        URL.replace("https:", "http:"),
        URL.replace(".id/", ".id.evil.org/"),
        URL.replace(".id/", ".id@evil.org/"),
        URL + "\n",
        "https://[bad",
    ],
)
def test_invalid(client, record, url):
    """Even matching related links must be safe."""
    record["custom_fields"][FIELD] = url
    record["metadata"]["related_identifiers"][0]["identifier"] = url
    assert client.get(PATH).status_code == 200


def test_fallback(client, record):
    """Keep the normal handling for deleted, restricted and unmatched records."""
    record.deletion_status.is_deleted = True
    assert client.get(PATH).status_code == 200
    record.deletion_status.is_deleted = False
    record["access"]["record"] = "restricted"
    assert client.get(PATH).status_code == 200
    record["access"]["record"] = "public"
    record["metadata"].clear()
    assert client.get(PATH).status_code == 200


def test_revoked_host(client):
    """Removing a host immediately disables existing redirects."""
    client.application.config["RDM_RELATED_REDIRECT_HOSTS"] = []
    assert client.get(PATH).data == b"normal"


def test_no_opt_in(client, record):
    """A related work alone never enables redirection."""
    record.pop("custom_fields")
    assert client.get(PATH).data == b"normal"


def test_same_site(client):
    """Prevent redirects back to the configured repository."""
    client.application.config["SITE_UI_URL"] = "https://repository.ruangkarya.id"
    assert client.get(PATH).data == b"normal"
