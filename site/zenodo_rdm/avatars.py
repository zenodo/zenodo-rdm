# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Profile pictures for Zenodo accounts."""

from functools import wraps
from io import BytesIO

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    request,
    url_for,
)
from flask_login import current_user, login_required
from flask_principal import UserNeed
from flask_wtf import FlaskForm
from invenio_db import db
from invenio_db.uow import unit_of_work
from invenio_i18n import gettext as _
from invenio_records_resources.services.errors import PermissionDeniedError
from PIL import Image, ImageDraw, ImageOps
from sqlalchemy.dialects.postgresql import insert
from werkzeug.exceptions import RequestedRangeNotSatisfiable, RequestEntityTooLarge
from werkzeug.http import generate_etag

blueprint = Blueprint("zenodo_profile_picture", __name__)
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 20_000_000
SIZE = 256


class ProfilePicture(db.Model):
    """Keep one thumbnail per account, outside the searchable user profile."""

    __tablename__ = "zenodo_profile_picture"

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("accounts_user.id", ondelete="CASCADE"),
        primary_key=True,
    )
    data = db.Column(db.LargeBinary, nullable=False)


class ProfilePictureService:
    """Manage the current account's profile picture."""

    def check_permission(self, identity, user_id):
        """Only the owner of an editable profile may change its picture."""
        return (
            not current_app.config["USERPROFILES_READ_ONLY"]
            and identity.id is not None
            and identity.id == user_id
            and UserNeed(user_id) in identity.provides
        )

    @unit_of_work()
    def update(self, identity, user_id, data, uow=None):
        """Store a normalized thumbnail, or remove it when data is None."""
        if not self.check_permission(identity, user_id):
            raise PermissionDeniedError("update_profile_picture")

        if data is None:
            uow.session.execute(
                db.delete(ProfilePicture).where(ProfilePicture.user_id == user_id)
            )
            return

        # Two first uploads can race. Let PostgreSQL serialize them on the key.
        stmt = insert(ProfilePicture).values(user_id=user_id, data=data)
        uow.session.execute(
            stmt.on_conflict_do_update(
                index_elements=[ProfilePicture.user_id],
                set_={"data": stmt.excluded.data},
            )
        )


profile_pictures = ProfilePictureService()


def _thumbnail(upload):
    """Decode a bounded still image and retain only the cropped pixels."""
    data = upload.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise RequestEntityTooLarge()

    with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
        pixels = image.width * image.height
        if pixels > MAX_PIXELS or getattr(image, "is_animated", False):
            raise ValueError("Expected a still image of at most 20 megapixels.")
        # Decode large JPEGs at reduced resolution when the codec supports it.
        image.draft("RGB", (SIZE * 2, SIZE * 2))
        ImageOps.exif_transpose(image, in_place=True)
        cropped = ImageOps.fit(image, (SIZE, SIZE), method=Image.Resampling.LANCZOS)

    # Match the circular initials even where the UI has no avatar styling.
    mask = Image.new("L", (SIZE, SIZE))
    ImageDraw.Draw(mask).ellipse((0, 0, SIZE - 1, SIZE - 1), fill=255)
    picture = Image.new("RGBA", (SIZE, SIZE))
    picture.paste(cropped.convert("RGBA"), mask=mask)
    output = BytesIO()
    picture.save(output, format="PNG")
    return output.getvalue()


@blueprint.app_template_global()
def profile_picture_form():
    """Build the picture form without loading the existing image bytes."""
    picture_id = (
        db.session.query(ProfilePicture.user_id)
        .filter_by(user_id=current_user.id)
        .scalar()
    )
    return FlaskForm(formdata=None, prefix="picture"), picture_id is not None


@blueprint.errorhandler(RequestEntityTooLarge)
def picture_too_large(error):
    """Send the user back to their profile with the file limit."""
    flash(_("Choose a profile picture of 5 MB or less."), "error")
    return redirect(url_for("invenio_userprofiles.profile"), code=303)


@blueprint.post("/account/settings/profile/picture")
@login_required
def update_picture():
    """Replace or remove the signed-in user's picture."""
    if current_app.config["USERPROFILES_READ_ONLY"]:
        abort(403)

    # Allow for multipart framing while retaining any stricter site limit.
    limit = MAX_BYTES + 64 * 1024
    request.max_content_length = min(request.max_content_length or limit, limit)
    if not FlaskForm(prefix="picture").validate_on_submit():
        abort(400)

    action = request.form.get("action")
    if action == "remove":
        data = None
        message = _("Profile picture removed.")
    elif action == "upload":
        upload = request.files.get("picture")
        try:
            if not upload:
                raise ValueError("Missing file.")
            data = _thumbnail(upload)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            flash(
                _(
                    "Choose a valid JPEG, PNG or WebP image up to 20 megapixels. "
                    "Animated images are not supported."
                ),
                "error",
            )
            return redirect(url_for("invenio_userprofiles.profile"), code=303)
        message = _("Profile picture updated.")
    else:
        abort(400)

    try:
        profile_pictures.update(g.identity, current_user.id, data)
    except PermissionDeniedError:
        abort(403)
    flash(message, "success")
    return redirect(url_for("invenio_userprofiles.profile"), code=303)


def _picture_response(data):
    """Check PNG preconditions before considering a partial GET (RFC 9110 §13.2.2)."""
    etag = generate_etag(data)
    response = current_app.response_class(mimetype="image/png")
    response.set_etag(etag)
    if request.if_match and not request.if_match.contains(etag):
        response.status_code = 412
        return response
    if request.if_none_match.contains_weak(etag):
        response.status_code = 304
        return response

    response.set_data(data)
    response.headers["Content-Disposition"] = "inline; filename=avatar.png"
    response.accept_ranges = "bytes"
    if (
        request.method == "GET"
        and "Range" in request.headers
        and request.headers.get("If-Range") in (None, response.headers["ETag"])
    ):
        # Werkzeug processes Range first. Pass only the range after checking
        # the validators above, including the strong comparison for If-Range.
        response.make_conditional(
            {"REQUEST_METHOD": "GET", "HTTP_RANGE": request.headers["Range"]},
            accept_ranges=True,
            complete_length=len(data),
        )
    return response


def register_avatar_handler(app):
    """Serve pictures through Invenio's existing, permission-checked avatar URL."""
    original = app.view_functions["users.avatar"]

    @app.endpoint("users.avatar")
    @wraps(original)
    def user_avatar(**kwargs):
        if kwargs["id"] is None:
            return original(**kwargs)

        user_id = int(kwargs["id"])
        try:
            # Invenio authorizes the viewer before sending the initials.
            response = original(**kwargs)
        except RequestedRangeNotSatisfiable:
            # A byte offset beyond the SVG can still be valid for the PNG.
            picture = db.session.get(ProfilePicture, user_id)
            if picture is None:
                raise
        else:
            if response.mimetype != "image/svg+xml" or response.status_code not in (
                200,
                206,
                304,
                412,
            ):
                return response
            picture = db.session.get(ProfilePicture, user_id)
            if picture is not None:
                response.close()

        if picture is not None:
            response = _picture_response(picture.data)

        # Revalidate both representations on change of image or viewer.
        response.headers["Cache-Control"] = "private, no-cache"
        response.headers.pop("Expires", None)
        return response
