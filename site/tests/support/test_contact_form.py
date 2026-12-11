# SPDX-FileCopyrightText: 2022-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test support contact form."""

import json

import pytest
from marshmallow import ValidationError

from zenodo_rdm.support.views import ZenodoSupport


@pytest.fixture
def support_view(test_app):
    return ZenodoSupport()


@pytest.fixture
def support_email_service(support_view):
    return support_view.email_service


@pytest.fixture
def form_json_data():
    return {
        "name": "John Doe",
        "email": "john_doe@invenio.org",
        "category": "file-modification",
        "description": (
            "Hi! I need some help with my record. The file I uploaded is the wrong "
            "version and I would like to replace it with the corrected one."
        ),
        "subject": "Record file is wrong",
        "sysInfo": False,
        "files": [],
    }


@pytest.fixture
def valid_referrer(app, monkeypatch):
    """Enable the referrer check on the support form."""
    referrer = "https://help.example.com/"
    monkeypatch.setitem(app.config, "SUPPORT_VALID_REFERRER", referrer)
    return referrer


@pytest.fixture
def skip_render(monkeypatch):
    """Skip rendering the support page, which needs the instance's templates."""
    monkeypatch.setattr(
        "zenodo_rdm.support.views.render_template", lambda *args, **kwargs: ""
    )


def test_form_validation_valid(form_json_data, support_view, test_app):
    """Tests form with valid data."""
    validated_data = support_view.validate_form(form_json_data)
    assert validated_data
    assert isinstance(validated_data, dict)
    # "file-modification" has no extra_fields declared
    assert validated_data == {**form_json_data, "extra_fields": {}}


def test_form_validation_invalid_unknown_fields(form_json_data, support_view):
    """Tests invalid form with unknown fields."""
    invalid_data = {**form_json_data, "unknown": "Unknown field"}
    with pytest.raises(ValidationError):
        support_view.validate_form(invalid_data)


def test_form_validation_invalid_description(form_json_data, support_view, test_app):
    """Tests form with invalid description."""
    min_length = test_app.config["SUPPORT_DESCRIPTION_MIN_LENGTH"]
    # Small description should fail
    invalid_data = {**form_json_data, "description": "a" * (min_length - 1)}
    with pytest.raises(ValidationError):
        support_view.validate_form(invalid_data)

    max_length = test_app.config["SUPPORT_DESCRIPTION_MAX_LENGTH"]
    # Large description should fail
    invalid_data = {**form_json_data, "description": "a" * (max_length + 1)}
    with pytest.raises(ValidationError):
        support_view.validate_form(invalid_data)


def test_form_validation_invalid_categories(form_json_data, support_view):
    """Tests form with invalid category."""
    # Invalid category should fail
    invalid_data = {**form_json_data, "category": "invalid-category"}
    with pytest.raises(ValidationError):
        support_view.validate_form(invalid_data)


def test_form_validation_invalid_required_fields(form_json_data, support_view):
    """Tests form with missing required field."""
    invalid_data = {**form_json_data, "name": None}
    with pytest.raises(ValidationError):
        support_view.validate_form(invalid_data)


def test_support_page_with_valid_referrer(client, valid_referrer, skip_render):
    """Accessing the form from the valid referrer shows it."""
    res = client.get("/support", headers={"Referer": valid_referrer})
    assert res.status_code == 200


def test_support_page_redirects_without_valid_referrer(client, valid_referrer):
    """Accessing the form without a valid referrer redirects to the help pages."""
    res = client.get("/support")
    assert res.status_code == 302


def test_support_page_with_blocked_ref(client, valid_referrer, skip_render):
    """Blocked users with a reference ID can access the form."""
    res = client.get("/support", query_string={"ref": "a" * 32})
    assert res.status_code == 200


def test_support_page_from_faq(client, valid_referrer, skip_render):
    """Links from the FAQ can access the form."""
    res = client.get("/support", query_string={"source": "faq"})
    assert res.status_code == 200


def test_support_page_redirects_from_faq_invalid(client, valid_referrer):
    """Links without the FAQ source still redirect to the help pages."""
    res = client.get("/support", query_string={"source": "other"})
    assert res.status_code == 302


def test_form_validation_extra_fields_required_missing(form_json_data, support_view):
    """Tests a category with a required extra field that's missing."""
    invalid_data = {**form_json_data, "category": "personal-data-report"}
    with pytest.raises(ValidationError):
        support_view.validate_form(invalid_data)


def test_form_validation_extra_fields_link_multiple(
    form_json_data, support_view, test_app
):
    """Tests the link extra field accepts multiple comma-separated values."""
    site_url = test_app.config.get("SITE_UI_URL", "https://zenodo.org").rstrip("/")
    data = {
        **form_json_data,
        "category": "personal-data-report",
        "extra_fields": json.dumps({"link": "123456, 10.5281/zenodo.123"}),
    }
    validated_data = support_view.validate_form(data)
    assert validated_data["extra_fields"]["link"] == (
        f"123456 - {site_url}/records/123456"
        ", 10.5281/zenodo.123 - https://doi.org/10.5281/zenodo.123"
    )


def test_form_validation_extra_fields_link_invalid(form_json_data, support_view):
    """Tests an unrecognizable link value fails validation."""
    data = {
        **form_json_data,
        "category": "personal-data-report",
        "extra_fields": json.dumps({"link": "not a valid link"}),
    }
    with pytest.raises(ValidationError):
        support_view.validate_form(data)


def test_form_validation_extra_fields_link_one_invalid_among_valid(
    form_json_data, support_view
):
    """Tests one invalid entry fails validation even if others are valid."""
    data = {
        **form_json_data,
        "category": "personal-data-report",
        "extra_fields": json.dumps({"link": "123456, not a valid link"}),
    }
    with pytest.raises(ValidationError):
        support_view.validate_form(data)


def test_form_validation_extra_fields_junk_only_required(form_json_data, support_view):
    """Tests a required link made only of separators still fails as required."""
    data = {
        **form_json_data,
        "category": "personal-data-report",
        "extra_fields": json.dumps({"link": ",,,"}),
    }
    with pytest.raises(ValidationError):
        support_view.validate_form(data)


def test_form_validation_extra_fields_ignored_for_other_categories(
    form_json_data, support_view
):
    """Tests extra fields not declared for a category are dropped, not errored."""
    data = {
        **form_json_data,
        "category": "file-modification",
        "extra_fields": json.dumps({"link": "123456"}),
    }
    validated_data = support_view.validate_form(data)
    assert validated_data["extra_fields"] == {}


def test_form_validation_extra_fields_optional_can_be_empty(
    form_json_data, support_view
):
    """Tests an optional extra field can be left empty."""
    data = {
        **form_json_data,
        "category": "problem-report",
        "extra_fields": json.dumps({"error_id": ""}),
    }
    validated_data = support_view.validate_form(data)
    assert validated_data["extra_fields"]["error_id"] == ""


def test_form_validation_extra_fields_required_among_multiple(
    form_json_data, support_view
):
    """Tests a missing required field fails even when others are optional."""
    data = {
        **form_json_data,
        "category": "access-blocked-403",
        "extra_fields": json.dumps({}),
    }
    with pytest.raises(ValidationError):
        support_view.validate_form(data)
