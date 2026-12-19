# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test profile picture management and the existing user avatar endpoint."""

from io import BytesIO

import pytest
from invenio_db.uow import UnitOfWork
from invenio_records_resources.services.errors import PermissionDeniedError
from lxml import html
from PIL import Image

from zenodo_rdm.avatars import ProfilePicture, _thumbnail, profile_pictures

BASE_URL = "https://127.0.0.1:5000"
PROFILE_URL = f"{BASE_URL}/account/settings/profile"
PICTURE_URL = f"{PROFILE_URL}/picture"


def _png(color):
    """Create a non-square image to exercise cropping and resizing."""
    stream = BytesIO()
    Image.new("RGB", (400, 300), color).save(stream, "PNG")
    return stream.getvalue()


def _upload(client, data, **fields):
    """Submit a picture through the profile form."""
    return client.post(
        PICTURE_URL,
        data={
            "action": "upload",
            "picture": (BytesIO(data), "photo.png", "image/png"),
            **fields,
        },
    )


@pytest.mark.parametrize("format_", ["JPEG", "PNG", "WEBP"])
def test_thumbnail_applies_orientation_and_discards_metadata(format_):
    """Rotate phone photos before stripping their metadata."""
    image = Image.new("RGB", (100, 200), "red")
    image.paste("blue", (0, 100, 100, 200))
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90 degrees clockwise.
    exif[270] = "private description"
    source = BytesIO()
    image.save(source, format_, exif=exif.tobytes())
    source.seek(0)
    with Image.open(BytesIO(_thumbnail(source))) as picture:
        assert not picture.getexif()
        assert picture.getpixel((64, 128))[2] > 200
        assert picture.getpixel((192, 128))[0] > 200


def test_upload_replace_and_remove_picture(client, test_user):
    """The avatar URL reflects changes even when the browser has a cached copy."""
    client = test_user.login(client)
    avatar_url = f"{BASE_URL}/api/users/{test_user.id}/avatar.svg"
    profile = client.get(PROFILE_URL)
    assert profile.status_code == 200
    assert b'name="profile_form"' in profile.data
    assert b"Upload picture" in profile.data
    assert b"Remove picture" not in profile.data
    assert f"/api/users/{test_user.id}/avatar.svg".encode() in profile.data
    initials = client.get(avatar_url)
    assert initials.mimetype == "image/svg+xml"
    assert initials.cache_control.private and initials.cache_control.no_cache

    assert _upload(client, _png("red")).status_code == 303
    assert b"Remove picture" in client.get(PROFILE_URL).data
    dashboard = client.get(f"{BASE_URL}/me/uploads")
    assert f"/api/users/{test_user.id}/avatar.svg".encode() in dashboard.data
    picture = client.get(
        avatar_url, headers={"If-None-Match": initials.headers["ETag"]}
    )
    assert picture.status_code == 200
    assert picture.mimetype == "image/png"
    assert picture.cache_control.private and picture.cache_control.no_cache
    with Image.open(BytesIO(picture.data)) as image:
        assert image.size == (256, 256)
        assert image.getpixel((128, 128))[:3] == (255, 0, 0)
        assert image.getpixel((0, 0))[3] == 0

    headers = {"If-None-Match": picture.headers["ETag"]}
    assert client.get(avatar_url, headers=headers).status_code == 304
    assert _upload(client, _png("blue")).status_code == 303
    replacement = client.get(avatar_url, headers=headers)
    assert replacement.status_code == 200
    assert replacement.headers["ETag"] != picture.headers["ETag"]
    with Image.open(BytesIO(replacement.data)) as image:
        assert image.getpixel((128, 128))[:3] == (0, 0, 255)

    assert client.post(PICTURE_URL, data={"action": "remove"}).status_code == 303
    assert client.get(avatar_url).data == initials.data
    assert b"Remove picture" not in client.get(PROFILE_URL).data


def test_picture_service_checks_ownership_and_joins_unit_of_work(
    db, test_user, community_owner
):
    """Only the owner can write, and the caller can roll the change back."""
    user_id = test_user.user.id
    data = _thumbnail(BytesIO(_png("red")))
    for value in (data, None):
        with pytest.raises(PermissionDeniedError):
            profile_pictures.update(community_owner.identity, user_id, value)

    with UnitOfWork() as uow:
        profile_pictures.update(test_user.identity, user_id, data, uow=uow)
        assert uow.session.get(ProfilePicture, user_id).data == data
        uow.rollback()
    assert db.session.get(ProfilePicture, user_id) is None


def test_picture_preconditions_and_ranges(client, test_user):
    """Evaluate If-Match and byte offsets against the selected representation."""
    client = test_user.login(client)
    url = f"{BASE_URL}/api/users/{test_user.id}/avatar.svg"
    initials = client.get(url)
    offset = len(initials.data)
    byte_range = {"Range": f"bytes={offset}-"}
    assert client.get(url, headers=byte_range).status_code == 416

    assert _upload(client, _png("red")).status_code == 303
    picture = client.get(url)
    assert len(picture.data) > offset
    current = {"If-Match": picture.headers["ETag"]}
    stale = {"If-Match": initials.headers["ETag"]}
    matched = client.get(url, headers=current)
    assert matched.status_code == 200
    assert matched.data == picture.data
    assert client.head(url, headers=current).status_code == 200
    assert client.get(url, headers=stale).status_code == 412
    partial = client.get(url, headers=byte_range)
    assert partial.status_code == 206
    assert partial.data == picture.data[offset:]
    assert partial.content_range.length == len(picture.data)
    invalid = {"Range": f"bytes={len(picture.data)}-"}
    assert client.get(url, headers=invalid).status_code == 416


def test_picture_validators_precede_ranges(client, test_user):
    """Check the PNG validator before serving or rejecting a requested range."""
    client = test_user.login(client)
    url = f"{BASE_URL}/api/users/{test_user.id}/avatar.svg"
    assert _upload(client, _png("red")).status_code == 303
    picture = client.get(url)
    etag = picture.headers["ETag"]
    requested = {"Range": "bytes=0-1"}
    for headers, status in [
        ({"If-Match": '"stale"'}, 412),
        ({"If-Match": f"W/{etag}"}, 412),
        ({"If-None-Match": etag}, 304),
        ({"If-None-Match": f"W/{etag}"}, 304),
        ({"If-Match": etag, "If-None-Match": "*"}, 304),
    ]:
        response = client.get(url, headers={**requested, **headers})
        assert response.status_code == status
        assert response.headers["ETag"] == etag
        assert "Content-Range" not in response.headers
        assert not response.data

    for headers in ({"If-Match": etag}, {"If-Match": "*"}, {"If-Range": etag}):
        partial = client.get(url, headers={**requested, **headers})
        assert partial.status_code == 206
        assert partial.data == picture.data[:2]

    for stale in ('"stale"', f"W/{etag}"):
        full = client.get(url, headers={**requested, "If-Range": stale})
        assert full.status_code == 200
        assert full.data == picture.data
    assert client.head(url, headers=requested).status_code == 200
    invalid = {"Range": f"bytes={len(picture.data)}-", "If-None-Match": etag}
    assert client.get(url, headers=invalid).status_code == 304


@pytest.mark.parametrize(
    "invalid, message",
    [("spoofed", b"Choose a valid"), ("oversized", b"5 MB or less")],
)
def test_invalid_upload_keeps_existing_picture(client, test_user, invalid, message):
    """Reject invalid content and a valid PNG padded beyond the size limit."""
    client = test_user.login(client)
    avatar_url = f"{BASE_URL}/api/users/{test_user.id}/avatar.svg"
    assert _upload(client, _png("red")).status_code == 303
    original = client.get(avatar_url)
    assert original.mimetype == "image/png"
    data = b"not a PNG"
    if invalid == "oversized":
        data = _png("blue").ljust(5 * 1024 * 1024 + 1, b"\0")
    assert _upload(client, data).status_code == 303
    assert message in client.get(PROFILE_URL).data
    assert client.get(avatar_url).data == original.data


def test_picture_visibility(app, client, test_user, community_owner):
    """Other viewers lose access when the owner hides their profile."""
    client = test_user.login(client)
    avatar_url = f"{BASE_URL}/api/users/{test_user.id}/avatar.svg"
    assert _upload(client, _png("red")).status_code == 303
    preferences = {
        "submit": "preferences",
        "preferences-visibility": "public",
        "preferences-email_visibility": "restricted",
    }
    assert client.post(PROFILE_URL, data=preferences).status_code == 303
    assert app.test_client().get(avatar_url).status_code == 404
    viewer = community_owner.login(app.test_client())
    picture = viewer.get(avatar_url)
    assert picture.mimetype == "image/png"
    preferences["preferences-visibility"] = "restricted"
    assert client.post(PROFILE_URL, data=preferences).status_code == 303
    headers = {"If-None-Match": picture.headers["ETag"]}
    assert viewer.get(avatar_url, headers=headers).status_code == 404
    assert viewer.get(avatar_url, headers={"Range": "bytes=500-"}).status_code == 404
    assert client.get(avatar_url).mimetype == "image/png"
    client.get(f"{BASE_URL}/logout/", follow_redirects=True)
    assert client.get(avatar_url).status_code == 404


def test_picture_csrf(client, test_user, app, monkeypatch):
    """Require the token rendered in the picture form for both actions."""
    client = test_user.login(client)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", True)
    profile = html.fromstring(client.get(PROFILE_URL).data)
    token = profile.xpath('//input[@name="picture-csrf_token"]/@value')[0]
    assert _upload(client, _png("red")).status_code == 400
    fields = {"picture-csrf_token": token}
    assert _upload(client, _png("red"), **fields).status_code == 303
    assert client.post(PICTURE_URL, data={"action": "remove"}).status_code == 400
    assert b"Remove picture" in client.get(PROFILE_URL).data


def test_read_only_profile_disallows_changes(client, test_user, app, monkeypatch):
    """Enforce read-only mode both in the form and on direct submissions."""
    client = test_user.login(client)
    monkeypatch.setitem(app.config, "USERPROFILES_READ_ONLY", True)
    assert b"Upload picture" not in client.get(PROFILE_URL).data
    assert _upload(client, _png("red")).status_code == 403
    assert client.post(PICTURE_URL, data={"action": "remove"}).status_code == 403
