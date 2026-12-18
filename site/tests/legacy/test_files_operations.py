# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test legacy REST API file operations on both endpoint variants.

Covers ``/api/deposit/depositions/<id>/files`` (old-style deposit files API)
and ``/api/files/<bucket_id>/<key>`` (Files-REST API).
"""

import os
from io import BytesIO
from uuid import uuid4

from invenio_db import db
from invenio_files_rest.models import Bucket, FileInstance
from invenio_files_rest.storage.pyfs import PyFSFileStorage

from zenodo_rdm.legacy import upload

DEPOSIT_DATA = {
    "metadata": {
        "upload_type": "dataset",
        "title": "Legacy files operations",
        "creators": [{"name": "Doe, John"}],
        "publication_date": "2020-01-01",
        "description": "Legacy files operations test",
        "access_right": "open",
    }
}


def test_deposit_files_operations(client, deposit_url, headers, uploader):
    """Upload, list, read and delete files via /api/deposit/depositions."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    files_url = res.json["links"]["files"]

    # Upload two files
    res = client.post(
        files_url,
        data={"name": "one.txt", "file": (BytesIO(b"one"), "one.txt")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.json
    file_one = res.json
    assert file_one["filename"] == "one.txt"
    assert file_one["filesize"] == 3
    assert file_one["checksum"] == "f97c5d29941bfb1b2fdab0874906ab82"
    assert {"self", "download"} <= file_one["links"].keys()

    res = client.post(
        files_url,
        data={"name": "two.txt", "file": (BytesIO(b"two"), "two.txt")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.json
    file_two = res.json

    # List files
    res = client.get(files_url, headers=headers)
    assert res.status_code == 200
    assert sorted(f["filename"] for f in res.json) == ["one.txt", "two.txt"]

    # Read a single file
    res = client.get(file_one["links"]["self"], headers=headers)
    assert res.status_code == 200
    assert res.json["id"] == file_one["id"]
    assert res.json["filename"] == "one.txt"
    assert res.json["checksum"] == "f97c5d29941bfb1b2fdab0874906ab82"

    # Delete a file
    res = client.delete(file_one["links"]["self"], headers=headers)
    assert res.status_code == 204
    assert res.data == b""

    # Reading and deleting it again is a 404
    res = client.get(file_one["links"]["self"], headers=headers)
    assert res.status_code == 404
    res = client.delete(file_one["links"]["self"], headers=headers)
    assert res.status_code == 404

    # Listing reflects the deletion
    res = client.get(files_url, headers=headers)
    assert res.status_code == 200
    assert [f["filename"] for f in res.json] == ["two.txt"]
    assert res.json[0]["id"] == file_two["id"]


def test_files_rest_operations(client, deposit_url, headers, files_headers, uploader):
    """Upload, list, download and delete files via /api/files/<bucket_id>."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]

    # Upload a file
    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        data=BytesIO(b"1, 2, 3"),
    )
    assert res.status_code == 201, res.json
    data = res.json
    assert {"created", "updated"} <= data.keys()
    assert data["version_id"]
    assert data["key"] == "data.txt"
    assert data["size"] == 7
    assert data["checksum"] == "md5:66ce05ea43c73b8e33c74c12d0371bc9"
    assert data["mimetype"] == "text/plain"
    assert data["is_head"] is True
    assert data["delete_marker"] is False
    assert {"self", "uploads", "version"} <= data["links"].keys()

    # Download the file
    res = client.get(f"{bucket_url}/data.txt")
    assert res.status_code == 200
    assert res.data == b"1, 2, 3"

    # Overwrite the same key (delete + recreate under the hood)
    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        data=BytesIO(b"4, 5, 6, 7"),
    )
    assert res.status_code == 201, res.json
    assert res.json["size"] == 10
    assert res.json["checksum"] == "md5:eaf1424a3bb9fafc4c7bb85c75806fd5"

    res = client.get(f"{bucket_url}/data.txt")
    assert res.status_code == 200
    assert res.data == b"4, 5, 6, 7"

    # List files in the bucket (Files-REST style "contents" envelope)
    res = client.get(bucket_url, headers=headers)
    assert res.status_code == 200, res.text
    contents = res.json["contents"]
    assert len(contents) == 1
    assert contents[0]["key"] == "data.txt"
    assert contents[0]["size"] == 10
    assert contents[0]["checksum"] == "md5:eaf1424a3bb9fafc4c7bb85c75806fd5"
    assert contents[0]["is_head"] is True
    assert {"self", "uploads", "version"} <= contents[0]["links"].keys()

    # Delete the file (regression: serializing the empty 204 body crashed
    # with "TypeError: string indices must be integers")
    res = client.delete(f"{bucket_url}/data.txt", headers=headers)
    assert res.status_code == 204, res.text
    assert res.data == b""

    # Downloading and deleting it again is a 404
    res = client.get(f"{bucket_url}/data.txt")
    assert res.status_code == 404
    res = client.delete(f"{bucket_url}/data.txt", headers=headers)
    assert res.status_code == 404


def test_files_rest_bad_bucket_id(client, files_rest_url):
    """A bucket ID that isn't a known UUID is a 404, not a 500."""
    for bucket_id in (uuid4(), "5840260"):
        res = client.get(f"{files_rest_url}/{bucket_id}")
        assert res.status_code == 404, res.text
        res = client.get(f"{files_rest_url}/{bucket_id}/data.xlsx")
        assert res.status_code == 404, res.text


def _api_app(app):
    """The REST API app, which the UI app mounts under ``/api``."""
    return app.wsgi_app.mounts["/api"]


def _detached_file_instances():
    return FileInstance.query.filter(
        FileInstance.readable.is_(False), ~FileInstance.objects.any()
    ).count()


def _list_keys(client, bucket_url, headers):
    res = client.get(bucket_url, headers=headers)
    assert res.status_code == 200, res.text
    return [f["key"] for f in res.json["contents"]]


def test_files_rest_failed_transfer_leaves_no_file(
    client, deposit_url, headers, files_headers, uploader
):
    """A dropped connection while streaming removes the initialized file."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]

    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        data=BytesIO(b"1, 2, 3"),
        # The body ends before the announced length, as on a dropped connection.
        environ_overrides={"CONTENT_LENGTH": "100"},
    )
    assert res.status_code == 400, res.text
    assert _list_keys(client, bucket_url, headers) == []
    assert _detached_file_instances() == 0


def test_files_rest_size_limit_leaves_no_file(
    client, deposit_url, headers, files_headers, uploader
):
    """A file over the bucket limit is rejected before streaming, without leftovers."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]
    bucket = Bucket.get(bucket_url.rsplit("/", 1)[-1])
    bucket.max_file_size = 3
    db.session.commit()

    data = BytesIO(b"1, 2, 3")
    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        input_stream=data,
        content_length=7,
    )
    assert res.status_code == 400, res.text
    assert data.tell() == 0
    assert _list_keys(client, bucket_url, headers) == []
    assert _detached_file_instances() == 0


def test_files_rest_failed_commit_leaves_no_file(
    client, deposit_url, headers, files_headers, uploader, monkeypatch
):
    """A file rejected at commit time is deleted again."""
    monkeypatch.setitem(
        _api_app(client.application).config,
        "RECORDS_RESOURCES_ALLOW_EMPTY_FILES",
        False,
    )
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]

    res = client.put(f"{bucket_url}/empty.txt", headers=files_headers, data=b"")
    assert res.status_code == 400, res.text
    assert _list_keys(client, bucket_url, headers) == []
    assert _detached_file_instances() == 0

    # The key is free again for a proper upload.
    res = client.put(
        f"{bucket_url}/empty.txt", headers=files_headers, data=BytesIO(b"abc")
    )
    assert res.status_code == 201, res.json
    assert _list_keys(client, bucket_url, headers) == ["empty.txt"]


def test_files_rest_failed_replace_keeps_old_file(
    client, deposit_url, headers, files_headers, uploader
):
    """A replacement that fails mid-transfer leaves the old file in place."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]
    res = client.put(
        f"{bucket_url}/data.txt", headers=files_headers, data=BytesIO(b"1, 2, 3")
    )
    assert res.status_code == 201, res.json

    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        data=BytesIO(b"4, 5"),
        environ_overrides={"CONTENT_LENGTH": "100"},
    )
    assert res.status_code == 400, res.text
    res = client.get(f"{bucket_url}/data.txt")
    assert res.data == b"1, 2, 3"
    assert _detached_file_instances() == 0


def test_files_rest_replace_near_quota(
    client, deposit_url, headers, files_headers, uploader
):
    """The replaced file's size doesn't count against the bucket quota."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]
    bucket = Bucket.get(bucket_url.rsplit("/", 1)[-1])
    bucket.quota_size = 10
    db.session.commit()
    res = client.put(
        f"{bucket_url}/data.txt", headers=files_headers, data=BytesIO(b"1, 2, 3")
    )
    assert res.status_code == 201, res.json

    res = client.put(
        f"{bucket_url}/data.txt", headers=files_headers, data=BytesIO(b"4, 5, 6")
    )
    assert res.status_code == 201, res.json
    res = client.get(f"{bucket_url}/data.txt")
    assert res.data == b"4, 5, 6"
    assert Bucket.get(bucket.id).size == 7

    res = client.put(
        f"{bucket_url}/data.txt", headers=files_headers, data=BytesIO(b"7, 8, 9!!")
    )
    assert res.status_code == 201, res.json
    res = client.get(f"{bucket_url}/data.txt")
    assert res.data == b"7, 8, 9!!"
    assert Bucket.get(bucket.id).size == 9

    # Over the quota even with the old file's space, so rejected before streaming.
    data = BytesIO(b"1, 2, 3, 45")
    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        input_stream=data,
        content_length=11,
    )
    assert res.status_code == 400, res.text
    assert data.tell() == 0
    res = client.get(f"{bucket_url}/data.txt")
    assert res.data == b"7, 8, 9!!"
    assert Bucket.get(bucket.id).size == 9
    assert _detached_file_instances() == 0

    # Deleting the file frees its space for a new one.
    res = client.delete(f"{bucket_url}/data.txt", headers=headers)
    assert res.status_code == 204, res.text
    assert Bucket.get(bucket.id).size == 0
    res = client.put(
        f"{bucket_url}/other.txt", headers=files_headers, data=BytesIO(b"1234567890")
    )
    assert res.status_code == 201, res.json
    assert _list_keys(client, bucket_url, headers) == ["other.txt"]
    assert Bucket.get(bucket.id).size == 10


def test_killed_upload_keeps_old_file(
    client, deposit_url, headers, files_headers, uploader, monkeypatch
):
    """A request that dies mid-transfer leaves the record untouched."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]
    res = client.put(
        f"{bucket_url}/data.txt", headers=files_headers, data=BytesIO(b"1, 2, 3")
    )
    assert res.status_code == 201, res.json

    # A killed worker runs no cleanup.
    monkeypatch.setattr(upload, "_discard_file", lambda *args: None)
    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        data=BytesIO(b"4, 5"),
        environ_overrides={"CONTENT_LENGTH": "100"},
    )
    assert res.status_code == 400, res.text
    res = client.get(f"{bucket_url}/data.txt")
    assert res.data == b"1, 2, 3"
    assert _detached_file_instances() == 1


def test_failed_discard_is_retried_by_task(
    client, deposit_url, headers, files_headers, uploader, monkeypatch
):
    """If the inline cleanup fails, the cleanup task removes the file instance."""

    def fail(*args):
        raise OSError("storage unavailable")

    monkeypatch.setattr(upload, "discard_failed_upload", fail)
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    bucket_url = res.json["links"]["bucket"]

    res = client.put(
        f"{bucket_url}/data.txt",
        headers=files_headers,
        data=BytesIO(b"1, 2, 3"),
        environ_overrides={"CONTENT_LENGTH": "100"},
    )
    assert res.status_code == 400, res.text
    assert _detached_file_instances() == 0


def test_uploads_hold_no_transaction_while_streaming(
    client, deposit_url, headers, files_headers, uploader, monkeypatch
):
    """Bytes are written to storage outside of any DB transaction."""
    in_transaction = []
    save = PyFSFileStorage.save

    def spy(self, *args, **kwargs):
        in_transaction.append(db.session().in_transaction())
        return save(self, *args, **kwargs)

    monkeypatch.setattr(PyFSFileStorage, "save", spy)
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    links = res.json["links"]

    res = client.put(
        f"{links['bucket']}/put.txt", headers=files_headers, data=BytesIO(b"abc")
    )
    assert res.status_code == 201, res.json
    res = client.post(
        links["files"],
        data={"name": "post.txt", "file": (BytesIO(b"abc"), "post.txt")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.json

    assert in_transaction == [False, False]


def test_prepare_leaves_nothing_on_storage(
    client, deposit_url, headers, files_headers, uploader, monkeypatch
):
    """The file is only created on storage by the transfer, after prepare commits."""
    on_storage = []
    save = PyFSFileStorage.save

    def spy(self, *args, **kwargs):
        on_storage.append(os.path.exists(self.fileurl))
        return save(self, *args, **kwargs)

    monkeypatch.setattr(PyFSFileStorage, "save", spy)
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json

    res = client.put(
        f"{res.json['links']['bucket']}/data.txt",
        headers=files_headers,
        data=BytesIO(b"abc"),
    )
    assert res.status_code == 201, res.json
    assert on_storage == [False]


def test_pending_file_serializes_without_checksum(
    client, deposit_url, headers, uploader, test_app
):
    """A file initialized but never uploaded has a null checksum, not a 500."""
    client = uploader.api_login(client)
    res = client.post(deposit_url, json=DEPOSIT_DATA, headers=headers)
    assert res.status_code == 201, res.json
    deposit = res.json
    draft_url = f"{test_app.config['SITE_API_URL']}/records/{deposit['id']}/draft"

    # Initialize via the RDM files API, without uploading content or committing
    res = client.post(f"{draft_url}/files", json=[{"key": "big.zip"}], headers=headers)
    assert res.status_code == 201, res.json

    res = client.get(deposit["links"]["self"], headers=headers)
    assert res.status_code == 200, res.json
    assert [(f["filename"], f["checksum"]) for f in res.json["files"]] == [
        ("big.zip", None)
    ]

    res = client.get(deposit["links"]["files"], headers=headers)
    assert res.status_code == 200, res.json
    assert [(f["filename"], f["checksum"]) for f in res.json] == [("big.zip", None)]

    res = client.get(draft_url, headers=headers)
    assert res.status_code == 200, res.json
    assert [(f["key"], f["checksum"]) for f in res.json["files"]] == [("big.zip", None)]
