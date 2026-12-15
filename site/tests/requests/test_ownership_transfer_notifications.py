# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test Zenodo inherits ownership transfer submission notifications."""

import pytest
from invenio_app import factory as app_factory
from invenio_notifications.proxies import current_notifications_manager
from invenio_rdm_records.notifications.builders import (
    OwnershipTransferSubmitNotificationBuilder,
)
from invenio_rdm_records.proxies import current_rdm_records_service as records_service

BASE_URL = "https://127.0.0.1:5000"

# Use the full app so notification settings routes are registered.
# pytest-invenio reads a module-level ``create_app`` attribute directly.
create_app = app_factory.create_app


def _user(UserFixture, app, db, name, **overrides):
    """Create a user with the given preferences."""
    preferences = {
        "visibility": "public",
        "email_visibility": "restricted",
        "notifications": {"enabled": True},
        **overrides.pop("preferences", {}),
    }
    params = {
        "email": f"{name}@inveniosoftware.org",
        "username": name,
        "password": name,
        "preferences": preferences,
        "active": True,
        "confirmed": True,
        "base_url": BASE_URL,
    }
    params.update(overrides)
    user = UserFixture(**params)
    user.create(app, db)
    return user


@pytest.fixture()
def receiver(UserFixture, app, db):
    """Opted-in receiver who accepts ownership transfers."""
    return _user(
        UserFixture,
        app,
        db,
        "receiver",
        preferences={"accept_ownership_transfers": True},
    )


@pytest.fixture()
def enabled(app):
    """Enable ownership transfers for the test."""
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = True
    yield
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = False


@pytest.fixture()
def record(enabled, running_app, uploader, minimal_record):
    """Published record owned by the uploader."""
    minimal_record["files"]["enabled"] = False
    draft = records_service.create(uploader.identity, minimal_record)
    return records_service.publish(uploader.identity, draft.id)


def test_inherited_submission_notification(
    record, uploader, receiver, running_app
):
    """Zenodo inherits the builder, type and template for record transfers."""
    builder = current_notifications_manager.builders["ownership-transfer.submit"]
    assert builder is OwnershipTransferSubmitNotificationBuilder
    assert builder.type == "ownership-transfer.submit"

    template = running_app.app.jinja_env.select_template(
        ["invenio_notifications/ownership-transfer.submit.jinja"]
    )
    assert template.name.endswith("ownership-transfer.submit.jinja")

    mail = running_app.app.extensions["mail"]
    assert mail

    with mail.record_messages() as outbox:
        result = records_service.ownership_transfer.request_ownership_transfer(
            uploader.identity, record.id, {"receiver": str(receiver.user.id)}
        )

    assert result["status"] == "submitted"
    assert result["type"] == "ownership-transfer"
    assert len(outbox) == 1

    sent_mail = outbox[0]
    assert sent_mail.recipients == [receiver.email]
    assert uploader.email not in sent_mail.recipients
    assert record.data["metadata"]["title"] in sent_mail.subject
    assert record.data["metadata"]["title"] in sent_mail.html
    assert result["links"]["self_html"] in sent_mail.html
    assert result["links"]["self_html"] in sent_mail.body
