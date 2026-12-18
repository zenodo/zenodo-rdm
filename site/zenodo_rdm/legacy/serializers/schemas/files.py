# SPDX-FileCopyrightText: 2023 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo legacy files schemas."""

from marshmallow import Schema, fields, post_dump
from marshmallow_utils.fields import SanitizedUnicode


class LegacyFileSchema(Schema):
    """Legacy file schema."""

    id = SanitizedUnicode(attribute="file_id")
    filename = SanitizedUnicode(attribute="key")
    filesize = fields.Number(attribute="size")
    # Files whose upload hasn't completed yet have no checksum
    checksum = fields.Function(
        lambda v: v["checksum"].split(":", 1)[1] if v.get("checksum") else None
    )
    links = fields.Method("dump_links", dump_only=True)

    def dump_links(self, obj):
        """Dump links with the prefix `draft_files.``."""
        return {
            k.split("draft_files.")[1]: v
            for k, v in obj["links"].items()
            if k.startswith("draft_files.")
        }


class LegacyFilesRESTSchema(Schema):
    """Legacy Files-REST schema."""

    created = SanitizedUnicode()
    updated = SanitizedUnicode()

    version_id = SanitizedUnicode()
    key = SanitizedUnicode()
    size = fields.Integer()
    mimetype = SanitizedUnicode()
    checksum = SanitizedUnicode()

    is_head = fields.Constant(True)
    delete_marker = fields.Constant(False)

    links = fields.Method("dump_links", dump_only=True)

    def dump_links(self, obj):
        """Dump links with the prefix `files_rest.``."""
        return {
            k.split("files_rest.")[1]: v
            for k, v in obj["links"].items()
            if k.startswith("files_rest.")
        }


class LegacyFilesRESTListSchema(Schema):
    """Files-REST bucket listing schema."""

    entries = fields.List(fields.Nested(LegacyFilesRESTSchema), dump_only=True)

    def __init__(self, object_schema_cls=None, **kwargs):
        """
        Initialize the schema.

        The object_schema_cls parameter is accepted (and ignored) for
        compatibility with MarshmallowSerializer which always passes it
        when instantiating list schemas (we hardcode the schema in entries).
        """
        super().__init__(**kwargs)

    @post_dump()
    def wrap(self, data, many, **kwargs):
        """Wrap entries in a Files-REST style envelope."""
        return {"contents": data.get("entries", [])}


class LegacyFileListSchema(Schema):
    """Files list schema."""

    entries = fields.List(fields.Nested(LegacyFileSchema), dump_only=True)

    def __init__(self, object_schema_cls=None, **kwargs):
        """
        Initialize the schema.

        The object_schema_cls parameter is accepted (and ignored) for
        compatibility with MarshmallowSerializer which always passes it
        when instantiating list schemas (we hardcode the schema in entries).
        """
        super().__init__(**kwargs)

    @post_dump()
    def unwrap(self, data, many, **kwargs):
        """Unwrap into a top-level array."""
        return data.get("entries", [])
