# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Error handlers for VCS release processing failures.

Consumed by `current_vcs.release_error_handlers` in invenio-vcs's `process_release`
task. Each handler receives the release and the matched exception, and is
responsible for setting a user-facing message.
"""

from invenio_i18n import lazy_gettext as _
from invenio_records.systemfields.relations.errors import InvalidRelationValue
from invenio_vcs.errors import CustomVCSReleaseNoRetryError
from invenio_vcs.tasks import release_default_exception_handler

from zenodo_rdm.vcs.errors import InvalidMetadataError, InvalidMetadataFileError

GENERIC_RELEASE_ERROR = _(
    "Something went wrong when we tried to publish your release. If your "
    "release has not been published within the next hour, please check our "
    "FAQ or contact us via our support form to resolve this issue."
)


def invalid_relation_value_error(release, ex: InvalidRelationValue):
    """Handler for a metadata reference (e.g. funder/award) not found in the vocabulary.

    Raised by record commit. Displays a localized generic relation-error message.
    """
    exception = _(
        "A reference in your repository's metadata, such as a funder or award "
        "ID, was not recognized."
    )
    release_default_exception_handler(release, exception)


def generic_no_retry_error(release, ex):
    """Fallback for other no-retry errors raised upstream."""
    release_default_exception_handler(release, str(ex) or GENERIC_RELEASE_ERROR)


def generic_release_error(release, ex):
    """Fallback for any other, unexpected release processing failure."""
    release_default_exception_handler(release, GENERIC_RELEASE_ERROR)


VCS_ERROR_HANDLERS = [
    (InvalidMetadataFileError, release_default_exception_handler),
    (InvalidMetadataError, release_default_exception_handler),
    (InvalidRelationValue, invalid_relation_value_error),
    (CustomVCSReleaseNoRetryError, generic_no_retry_error),
    (Exception, generic_release_error),
]
