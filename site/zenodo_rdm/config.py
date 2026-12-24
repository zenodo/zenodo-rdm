# SPDX-FileCopyrightText: 2023-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Custom code config."""

from invenio_administration.permissions import administration_permission
from invenio_search.api import dsl

from .params import ZenodoArgsSchema, ZenodoSearchOptions
from .redirector import (
    communities_detail_view_function,
    communities_records_search,
    communities_requests_view_function,
    communities_settings_view_function,
    deposit_view_function,
    legacy_record_export_view,
    record_export_view,
    record_file_download_view,
    record_view_function,
    redirect_access_request,
    redirect_deposit_new_view,
    redirect_deposit_own_view,
    redirect_formats_to_media_files_view,
    redirect_github_badge_index,
    redirect_github_badge_index_legacy,
    redirect_github_latest_doi,
    redirect_github_latest_doi_legacy,
    redirect_licenses,
    redirect_record_file_preview_view,
    redirect_record_thumbnail_view,
    redirect_records_search_slash,
    search_view_function,
)
from .schema import ZenodoRecordSchema
from .support.schema import RECORD_LINK_ENTRY_PATTERN

# I18N_TRANSLATIONS_PATHS = [os.path.abspath("./site/zenodo_rdm/translations")]

# API endpoint to Zammad instance
SUPPORT_ZAMMAD_ENDPOINT = "http://localhost:8080/api/v1"

# Zammad token
SUPPORT_ZAMMAD_HTTPTOKEN = "changeme"

# Support form categories
SUPPORT_ISSUE_CATEGORIES = [
    {
        "key": "partnerships",
        "title": "Partnerships and outreach",
        "description": (
            "<p>For organisations: journals, conferences or institutions planning to use Zenodo; bulk uploads or migrations; integrations; research about Zenodo, talks and press.</p>"
            "<p>Tell us who you are, what you plan, and how many records. We don't reply to sales offers.</p>"
        ),
    },
    {
        "key": "record-deletion",
        "title": "Delete a record",
        "description": (
            '<div class="ui warning visible message">'
            '<div class="header">Deleting a record</div>'
            "<ul>"
            '<li><strong>Published within the last 30 days:</strong> Follow the <a href="https://help.zenodo.org/docs/deposit/manage-records/#delete">deletion guide</a> to delete your record.</li>'
            '<li><strong>Published more than 30 days ago:</strong> Deletion is no longer possible. You can <a href="https://help.zenodo.org/docs/deposit/create-new-upload/#visibility">restrict public access to files</a>, <a href="https://help.zenodo.org/docs/deposit/describe-records/descriptions/">add a public note</a>, and optionally <a href="https://help.zenodo.org/docs/deposit/manage-versions/">upload a new version</a> if needed.</li>'
            "</ul>"
            "<p>For copyright issues, select <strong>Take-down notice</strong> from the category above. For personal data exposure, select <strong>Report personal data exposure</strong>.</p>"
            "</div>"
        ),
        "form_disabled": True,
    },
    {
        "key": "user-deletion",
        "title": "Delete account",
        "description": (
            "Please make sure you <strong>log in before you send the request</strong>."
        ),
    },
    {
        "key": "feature-request",
        "title": "Suggest a feature",
        "description": (
            "<p>Is this a feature request or a different problem?</p>"
            "<ul>"
            "<li>If something is broken or not working as you expect: please use the <strong>Report a bug</strong> category.</li>"
            "<li>If you found a security issue, spam content, or have a request about a specific record or account: please select the <strong>matching category</strong>.</li>"
            "</ul>"
        ),
    },
    {
        "key": "file-modification",
        "title": "Modify files",
        "description": (
            '<div class="ui warning visible message">'
            '<div class="header">Modifying record files</div>'
            "<ul>"
            '<li><strong>Published within the last 30 days:</strong> Follow the <a href="https://help.zenodo.org/docs/deposit/manage-files/#modify">file modification guide</a> to edit your published files.</li>'
            '<li><strong>Published more than 30 days ago:</strong> File modification is no longer possible. You can <a href="https://help.zenodo.org/docs/deposit/create-new-upload/#visibility">restrict public access to files</a>, <a href="https://help.zenodo.org/docs/deposit/describe-records/descriptions/">add a public note</a>, and <a href="https://help.zenodo.org/docs/deposit/manage-versions/">upload a new version</a> with the corrected files.</li>'
            "</ul>"
            "<p>For copyright issues, select <strong>Take-down notice</strong> from the category above. For personal data exposure, select <strong>Report personal data exposure</strong>.</p>"
            "</div>"
        ),
        "form_disabled": True,
    },
    {
        "key": "quota-increase",
        "title": "Storage quota increase",
        "description": (
            '<div class="ui warning visible message">'
            '<div class="header">Increasing your storage quota</div>'
            '<p>Follow the <a href="https://help.zenodo.org/docs/deposit/manage-quota/">storage quota guide</a> to manage the storage quota of your drafts.</p>'
            "</div>"
        ),
        "form_disabled": True,
    },
    {
        "key": "account-login",
        "title": "Account and login problems",
        "description": (
            '<p>Before writing, try <a href="https://support.zenodo.org/help/en-gb/22/207">resetting your password</a> and <a href="https://support.zenodo.org/help/en-gb/22/46">resending the confirmation email</a>.'
            "<p>Use this if your account is blocked or restricted, you still can't log in, or an ORCID or GitHub login is linked to the wrong account. If possible, submit the ticket with the email on your account."
        ),
    },
    {
        "key": "security-report",
        "title": "Report a security vulnerability",
        "description": (
            "<p>Please provide as detailed information as possible for a security report. Before submitting, please make sure this is the right category (you found a vulnerability in Zenodo).</p>"
            "<ul>"
            "<li>If your ticket is concerned with personal data exposed in a record, please select the <strong>personal data exposure</strong> category instead.</li>"
            "<li>For spam or abuse, please use the <strong>spam</strong> category.</li>"
            "<li>For general bugs, select the <strong>report a bug</strong> category.</li>"
        ),
    },
    {
        "key": "problem-report",
        "title": "Report a bug",
        "description": "Please provide direct links to pages and screenshots if possible. Include the <strong>error identifier</strong> if shown.",
        "extra_fields": [
            {"key": "error_id", "label": "Error identifier", "required": False},
        ],
    },
    {
        "key": "personal-data-report",
        "title": "Report personal data exposure",
        "description": (
            "<p>Please provide the following information:</p>"
            "<ul>"
            "<li><strong>Link:</strong> A direct link to the record containing personal data.</li>"
            "<li><strong>Reason:</strong> A description of where the personal data appears (which file and line, if applicable).</li>"
            "</ul>"
        ),
        "extra_fields": [
            {
                "key": "link",
                "label": "Record link or DOI",
                "required": True,
                "type": "record_link",
                "pattern": RECORD_LINK_ENTRY_PATTERN,
            },
        ],
    },
    {
        "key": "spam-report",
        "title": "Report spam",
        "description": (
            "<p>Please provide the following information:</p>"
            "<ul>"
            "<li><strong>Link:</strong> A direct link to the spam record/community.</li>"
            "<li><strong>Reason:</strong> A short description of why the record is spam.</li>"
            "</ul>"
        ),
        "extra_fields": [
            {
                "key": "link",
                "label": "Record link or DOI",
                "required": True,
                "type": "record_link",
                "pattern": RECORD_LINK_ENTRY_PATTERN,
            },
        ],
    },
    {
        "key": "take-down",
        "title": "Take-down notice",
        "description": (
            "<p>Content uploaded by someone else: copyright, plagiarism, fraud, duplicates. To delete your own record, see Delete a record.</p>"
            "<p> For take-down requests, please provide the following information:</p>"
            "<ul>"
            "<li><strong>Link:</strong> A direct link to the record or community to request us to take down.</li>"
            "<li><strong>Reason:</strong> A short description of the reason for the take-down.</li>"
            "</ul>"
        ),
        "extra_fields": [
            {
                "key": "link",
                "label": "Record link or DOI",
                "required": True,
                "type": "record_link",
                "pattern": RECORD_LINK_ENTRY_PATTERN,
            },
        ],
    },
    {
        "key": "ownership-transfer",
        "title": "Transfer ownership",
        "description": (
            '<div class="ui warning visible message">'
            '<div class="header">Transferring ownership</div>'
            "<ul>"
            '<li><strong>Transfer ownership of community:</strong> Follow the <a href="https://help.zenodo.org/docs/communities/manage-members/transfer-ownership/">steps here</a> to transfer community ownership.</li>'
            '<li><strong>Transfer ownership of record:</strong> Consider sharing access with <a href="https://help.zenodo.org/docs/share/user-sharing/">another user</a>, or via <a href="https://help.zenodo.org/docs/share/link-sharing/">link sharing</a>.</li>'
            "</ul>"
            "</div>"
        ),
        "extra_fields": [
            {
                "key": "link",
                "label": "Record link or DOI",
                "required": True,
                "type": "record_link",
                "pattern": RECORD_LINK_ENTRY_PATTERN,
            },
        ],
    },
    {
        "key": "access-blocked-403",
        "title": "Access blocked (403 Forbidden)",
        "description": (
            '<div class="ui warning visible message">'
            '<div class="header">Access blocked due to unusual traffic</div>'
            "If you encountered a blank page with a <strong>403</strong> error when visiting Zenodo, we recommend that you upgrade your web browser or operating system, as older or insecure versions may not be supported.</p>"
            "<p>If the issue persists or you are unable to update your browser, kindly include the following details in your request:</p>"
            "<ul>"
            "<li><strong>Reference ID:</strong> The reference code shown on the error page.</li>"
            "<li><strong>Timestamp:</strong> The timestamp displayed with the error.</li>"
            "<li><strong>Browser and version:</strong> The browser you are using and its version.</li>"
            "</ul>"
            "</div>"
        ),
        "extra_fields": [
            {"key": "reference_id", "label": "Reference ID", "required": True},
        ],
    },
]

#: Maximum size of attachment in contact form.
SUPPORT_ATTACHMENT_MAX_SIZE = 1000 * 1000 * 10  # 10 MB

#: Description maximum length.
SUPPORT_DESCRIPTION_MAX_LENGTH = 5000

#: Description minimum length.
SUPPORT_DESCRIPTION_MIN_LENGTH = 100

# Support url endpoint
SUPPORT_ENDPOINT = "/support"

# Valid referrer to access the support form.
# Set a value (e.g. "https://help.zenodo.org/") to enable this feature.
SUPPORT_VALID_REFERRER = None

# Search query of recent uploads
# Defaults to newest records search

ZENODO_FRONTPAGE_RECENT_UPLOADS_QUERY = dsl.query.Bool(
    must=[
        dsl.Q(
            "terms",
            **{
                "metadata.resource_type.id": [
                    "dataset",
                    "software",
                    "poster",
                    "presentation",
                ]
            },
        ),
        dsl.Q("exists", field="parent.communities"),
        dsl.Q("term", **{"access.files": "public"}),
    ]
)

ZENODO_FRONTPAGE_CACHE_TIMEOUT = 60 * 30

# Seasonal theme
# ==============
ZENODO_SEASONAL_THEME = None
"""Active seasonal UI theme, or ``None`` for none.

Supported values: ``"christmas"`` (hat logo and snow). Each theme lives in
``templates/semantic-ui/zenodo_rdm/seasonal/<name>.html`` with styles scoped
to ``html.season-<name>``. Unknown values are ignored (with a warning).
"""


# Citations
# =========
ZENODO_RECORDS_UI_CITATIONS_ENDPOINT = (
    "https://zenodo-broker-qa.web.cern.ch/api/relationships"
)

# Redirection
# ===========

ZENODO_RECORD_EXPORTERS_LEGACY = {
    "hx": "bibtex",
    "dcite4": "datacite-xml",
    "xd": "dublincore",
    "xm": "marcxml",
    "dcat": "DCAT-AP",
}

REDIRECTOR_RULES = {
    "redirect_communities_about_legacy": {
        "source": "/communities/about/<id>",
        "rule_options": {"strict_slashes": False},
        "target": communities_detail_view_function,
    },
    "redirect_communities_search_legacy": {
        "source": "/collection/<type>",
        "rule_options": {"strict_slashes": False},
        "target": search_view_function,
    },
    "redirect_collections_about": {
        "source": "/collection/user-<id>",
        "rule_options": {"strict_slashes": False},
        "target": communities_detail_view_function,
    },
    "redirect_communities_curate": {
        "source": "/communities/<community_id>/curate",
        "rule_options": {"strict_slashes": False},
        "target": communities_requests_view_function,
    },
    "redirect_communities_edt": {
        "source": "/communities/<community_id>/edit",
        "rule_options": {"strict_slashes": False},
        "target": communities_settings_view_function,
    },
    "redirect_communities_search": {
        "source": "/communities/<community_id>/search",
        "rule_options": {"strict_slashes": False},
        "target": communities_records_search,
    },
    "redirect_dev": {
        "source": "/dev",
        "rule_options": {"strict_slashes": False},
        "target": "http://developers.zenodo.org",
    },
    "redirect_faq": {
        "source": "/faq",
        "rule_options": {"strict_slashes": False},
        "target": "http://help.zenodo.org",
    },
    "redirect_features": {
        "source": "/features",
        "rule_options": {"strict_slashes": False},
        "target": "http://help.zenodo.org/features/",
    },
    "redirect_whatsnew": {
        "source": "/whatsnew",
        "rule_options": {"strict_slashes": False},
        "target": "http://help.zenodo.org/whatsnew/",
    },
    "redirect_about": {
        "source": "/about",
        "rule_options": {"strict_slashes": False},
        "target": "http://about.zenodo.org",
    },
    "redirect_contact": {
        "source": "/contact",
        "rule_options": {"strict_slashes": False},
        "target": "http://about.zenodo.org/contact/",
    },
    "redirect_policies": {
        "source": "/policies",
        "rule_options": {"strict_slashes": False},
        "target": "http://about.zenodo.org/policies/",
    },
    "redirect_privacy-policy": {
        "source": "/privacy-policy",
        "rule_options": {"strict_slashes": False},
        "target": "http://about.zenodo.org/privacy-policy/",
    },
    "redirect_terms": {
        "source": "/terms",
        "rule_options": {"strict_slashes": False},
        "target": "http://about.zenodo.org/terms/",
    },
    "redirect_donate": {
        "source": "/donate",
        "rule_options": {"strict_slashes": False},
        "target": "https://donate.cernandsocietyfoundation.cern/zenodo/~my-donation?_cv=1",
    },
    "redirect_deposit_id": {
        "source": "/deposit/<pid_value>",
        "rule_options": {"strict_slashes": False},
        "target": deposit_view_function,
    },
    "redirect_record_detail": {
        "source": "/record/<pid_value>",
        "rule_options": {"strict_slashes": False},
        "target": record_view_function,
    },
    "redirect_record_export": {
        "source": "/record/<pid_value>/export/<export_format>",
        "rule_options": {"strict_slashes": False},
        "target": record_export_view,
    },
    "redirect_record_file_download": {
        "source": "/record/<pid_value>/files/<path:filename>",
        "rule_options": {"strict_slashes": False},
        "target": record_file_download_view,
    },
    "redirect_deposit_own": {
        "source": "/deposit",
        "rule_options": {"strict_slashes": False},
        "target": redirect_deposit_own_view,
    },
    "redirect_deposit_new": {
        "source": "/deposit/new",
        "rule_options": {"strict_slashes": False},
        "target": redirect_deposit_new_view,
    },
    "redirect_record_file_preview": {
        "source": "/record/<pid_value>/preview/<path:filename>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_record_file_preview_view,
    },
    "redirect_record_thumbnail": {
        "source": "/record/<pid_value>/thumb<size>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_record_thumbnail_view,
    },
    "redirect_formats_to_media_files": {
        "source": "/record/<pid_value>/formats",
        "rule_options": {"strict_slashes": False},
        "target": redirect_formats_to_media_files_view,
    },
    "redirect_access_request": {
        "source": "/account/settings/sharedlinks/accessrequest/<number>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_access_request,
    },
    "redirect_github_badge_index": {
        "source": "/badge/<int:repo_github_id>.svg",
        "rule_options": {"strict_slashes": False},
        "target": redirect_github_badge_index,
    },
    "redirect_github_badge_index_legacy": {
        "source": "/badge/<int:user_id>/<path:repo_name>.svg",
        "rule_options": {"strict_slashes": False},
        "target": redirect_github_badge_index_legacy,
    },
    "redirect_github_latest_doi": {
        "source": "/badge/latestdoi/<int:github_id>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_github_latest_doi,
    },
    "redirect_github_latest_doi_legacy": {
        "source": "/badge/latestdoi/<int:user_id>/<path:repo_name>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_github_latest_doi_legacy,
    },
    "redirect_github_latest_doi_unprefixed": {
        "source": "/latestdoi/<int:github_id>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_github_latest_doi,
    },
    "redirect_github_latest_doi_legacy_unprefixed": {
        "source": "/latestdoi/<int:user_id>/<path:repo_name>",
        "rule_options": {"strict_slashes": False},
        "target": redirect_github_latest_doi_legacy,
    },
    "redirect_github_settings": {
        "source": "/account/settings/github",
        "rule_options": {"strict_slashes": False},
        "target": "/account/settings/vcs/github/",
    },
}


API_REDIRECTOR_RULES = {
    "redirect_records_search_slash": {
        "source": "/records/",
        "target": redirect_records_search_slash,
    },
    "redirect_licenses": {
        "source": "/licenses",
        "rule_options": {"strict_slashes": False},
        "target": redirect_licenses,
    },
}

EXPORT_REDIRECTS = {
    f"redirect_legacy_record_export_view_{key}": {
        "source": f"/records/<pid_value>/export/{key}",
        "rule_options": {"strict_slashes": False},
        "target": legacy_record_export_view,
    }
    for key in ZENODO_RECORD_EXPORTERS_LEGACY
}

REDIRECTOR_RULES.update(EXPORT_REDIRECTS)


def lock_edit_record_published_files(service, identity, record=None, draft=None):
    """Custom conditions for file bucket lock."""
    can_modify = service.check_permission(
        identity, "modify_locked_files", record=record
    )

    # Admins SHOULD NOT be allowed to automatically unlock files on edit, but instead
    # go through an explicit file modification process that is logged and tracked.
    # NOTE: We have to be explicit here, since admins usually have "superuser-access"
    # permissions, which bypass the above check.
    if administration_permission.allows(identity):
        return True

    if can_modify:
        return False

    return True


RDM_LOCK_EDIT_PUBLISHED_FILES = lock_edit_record_published_files
"""Lock editing already published files (enforce record versioning)."""

APP_RDM_RECORD_THUMBNAIL_SIZES = [
    10,
    50,
    100,
    250,
    750,
    1200,
]
"""Thumbnail sizes."""


RDM_SEARCH_OPTIONS_CLS = ZenodoSearchOptions
"""Zenodo search options class to support legacy search parameters."""


RDM_SEARCH_ARGS_SCHEMA = ZenodoArgsSchema
"""Zenodo search args schema to support legacy search parameters."""

THEME_MATHJAX_CDN = (
    "//cdnjs.cloudflare.com/ajax/libs/mathjax/3.2.2/es5/tex-mml-chtml.js"
    "?config=TeX-AMS-MML_HTMLorMML"
)


RDM_RECORD_SCHEMA = ZenodoRecordSchema
"""Base record schema."""


# Orcha (metadata extraction)
# ===========================
#

RDM_ORCHA_ENABLED = False
"""Enable ORCHA in the form."""

RDM_ORCHA_KEY_PATH = None
"""Path to the private key used to auhtenticate ORCHA requests."""

RDM_ORCHA_KID = None
"""Key ID."""

RDM_ORCHA_TENANT = None
"""ORCHA tenant used in JWT."""

RDM_ORCHA_URL = None
"""Internal ORHCA service URL."""

RDM_ORCHA_PUBLIC_URL = None
"""Public ORCHA URL."""

RDM_ORCHA_SSL_VERIFY = True
"""Verify ORCHA TLS certificates."""

RDM_ORCHA_DEV_MODE = False
"""Talk to a local ORCHA that runs with authentication off.

Sends no tokens and skips the draft file download check, so no keys are needed
on either side. ``RDM_ORCHA_URL`` still applies. Never enable this outside
local development.
"""
