# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Profile pictures for Zenodo accounts."""

from io import BytesIO

from flask import Blueprint, abort, current_app, flash, redirect, request, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm
from invenio_db import db
from invenio_i18n import gettext as _
from PIL import Image, ImageDraw, ImageOps
from werkzeug.exceptions import RequestEntityTooLarge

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
        ProfilePicture.query.filter_by(user_id=current_user.id).delete()
        db.session.commit()
        flash(_("Profile picture removed."), "success")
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
        else:
            db.session.merge(ProfilePicture(user_id=current_user.id, data=data))
            db.session.commit()
            flash(_("Profile picture updated."), "success")
    else:
        abort(400)
    return redirect(url_for("invenio_userprofiles.profile"), code=303)


def register_avatar_handler(app):
    """Serve pictures through Invenio's existing, permission-checked avatar URL."""

    @app.after_request
    def user_avatar(response):
        # Leave authorization, hidden users, and group avatars to Invenio.
        if (
            request.endpoint != "users.avatar"
            or request.method not in ("GET", "HEAD")
            or response.status_code not in (200, 206, 304)
            or response.mimetype != "image/svg+xml"
            or request.view_args["id"] is None
        ):
            return response

        picture = db.session.get(ProfilePicture, int(request.view_args["id"]))
        if picture is not None:
            # A 304 for the initials may be stale after the first upload.
            response.close()
            response = app.response_class(picture.data, mimetype="image/png")
            response.headers["Content-Disposition"] = "inline; filename=avatar.png"
            response.add_etag()
            response.make_conditional(request)

        # Revalidate both representations on change of image or viewer.
        response.headers["Cache-Control"] = "private, no-cache"
        response.headers.pop("Expires", None)
        return response
