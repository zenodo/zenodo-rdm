# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test file downloads."""

import os
from io import BytesIO

import pytest
from invenio_files_rest.models import FileInstance


@pytest.mark.parametrize(
    "url",
    [
        "{api}/records/{recid}/files/figure.png/content",
        "{ui}/records/{recid}/files/figure.png",
    ],
)
def test_head_answers_without_opening_the_file(
    url, test_app, location, uploader, client, headers
):
    """HEAD serves file metadata without opening the file."""
    api = test_app.config["SITE_API_URL"]
    client = uploader.api_login(client)
    res = client.post(
        f"{api}/deposit/depositions",
        headers=headers,
        json={
            "metadata": {
                "title": "HEAD",
                "upload_type": "dataset",
                "description": "HEAD",
                "creators": [{"name": "Doe, John", "affiliation": "Zenodo"}],
            }
        },
    )
    assert res.status_code == 201, res.json
    deposit_url = f"{api}/deposit/depositions/{res.json['id']}"
    res = client.post(
        f"{deposit_url}/files",
        headers=headers,
        data={"name": "figure.png", "file": (BytesIO(b"png bytes"), "figure.png")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.json
    res = client.post(f"{deposit_url}/actions/publish", headers=headers)
    assert res.status_code == 202, res.json
    recid = res.json["record_id"]
    uploader.logout(client)

    # Any attempt to open the file now fails
    (fileinstance,) = FileInstance.query.all()
    os.remove(fileinstance.uri)

    res = client.head(
        url.format(api=api, ui=test_app.config["SITE_UI_URL"], recid=recid)
    )

    assert res.status_code == 200
    assert res.data == b""
    assert res.headers["Content-Length"] == str(len(b"png bytes"))
    assert res.headers["Content-MD5"] == "847bee05ce221ee20516f48581e44313"
    assert res.headers["ETag"] == '"md5:847bee05ce221ee20516f48581e44313"'
    assert res.headers["Content-Type"] == "image/png"
