# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo-RDM VCS release errors."""

from invenio_i18n import lazy_gettext as _
from invenio_vcs.errors import CustomVCSReleaseNoRetryError


class InvalidMetadataFileError(CustomVCSReleaseNoRetryError):
    """A metadata file could not be parsed in its expected format."""

    def __init__(self, file_name, parse_format, exc):
        """Constructor."""
        self.file_name = file_name
        self.parse_format = parse_format
        self.detail = str(exc)
        self.message = _(
            "The %(file_name)s file is not valid %(parse_format)s: %(detail)s",
            file_name=file_name,
            parse_format=parse_format,
            detail=self.detail,
        )
        super().__init__(message=self.message)


class InvalidMetadataError(CustomVCSReleaseNoRetryError):
    """A metadata file failed schema validation."""

    def __init__(self, file_name, exc):
        """Constructor."""
        self.file_name = file_name
        self.messages = exc.messages
        self.message = _(
            "Invalid %(file_name)s: %(messages)s",
            file_name=file_name,
            messages=exc.messages,
        )
        super().__init__(message=self.message)
