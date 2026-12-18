# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZenodoRDM RePEc configuration defaults."""

from uuid import UUID

REPEC_BUCKET_UUID = UUID("00000000-0000-0000-0000-000000000002")
"""Bucket UUID storing generated ReDIF metadata trees and archive manifests."""

REPEC_ARCHIVES = {}
"""Configured RePEc archives and series.

Opt-in dictionary keyed by 3-character lowercase RePEc archive code assigned
by the RePEc team (``repec@repec.org``).  Example::

    REPEC_ARCHIVES = {
        "znd": {
            "name": "Zenodo Economics",
            "description": "Economics papers, software, and data on Zenodo.",
            "maintainer_name": "Zenodo Economics Community",
            "maintainer_email": "repec@example.org",
            "provider_name": "Zenodo",
            "provider_homepage": "https://zenodo.org/communities/economics",
            "series": {
                "wpaper": {
                    "community": "economics",
                    "name": "Zenodo Economics Working Papers",
                    "description": "Working papers and preprints in economics.",
                    "type": "ReDIF-Paper",
                },
                "esoftw": {
                    "community": "economics",
                    "name": "Zenodo Economics Software and Replication Materials",
                    "description": "Code and replication packages in economics.",
                    "type": "ReDIF-Software",
                },
            },
        },
    }
"""

REPEC_URL_PREFIX = "/RePEc"
"""Public URL prefix under which admin-configured RePEc archives are exposed."""

REPEC_COMMUNITY_OPT_IN_ENABLED = True
"""Allow community managers to opt in to RePEc via Community Settings."""

REPEC_REQUIRE_VERIFIED_COMMUNITY = True
"""Require a community to be verified before exporting its RePEc archive."""

REPEC_MAX_TEMPLATES_PER_FILE = 200
"""Maximum number of ReDIF record templates per generated ``.redif`` file."""

REPEC_MAX_FILES_PER_RECORD = 20
"""Maximum number of ``File-*`` clusters emitted for a single record."""

REPEC_CACHE_MAX_AGE = 3600
"""HTTP Cache-Control max-age in seconds for served ``.redif`` files."""

REPEC_NUMBER_VERSIONS_TO_KEEP = 2
"""Number of object versions retained per key in the RePEc storage bucket."""

REPEC_EXPORT_LOCK_TIMEOUT = 1800
"""Timeout in seconds for the per-archive cross-process export lock."""

REPEC_SUPPORTED_SERIES_TYPES = (
    "ReDIF-Paper",
    "ReDIF-Software",
)
"""Allowed ReDIF series ``Type`` values (extensible if RePEc adds new types)."""

REPEC_DATASET_SERIES_TYPE = "ReDIF-Software"
"""Default ReDIF series type that Zenodo ``dataset`` records map to.

RePEc does not currently define a dedicated ``ReDIF-Dataset`` template, so
datasets default to ``"ReDIF-Software"`` (alongside code and replication
packages).  Set to ``"ReDIF-Paper"``, ``None`` (to exclude datasets by
default), or a future RePEc series type such as ``"ReDIF-Dataset"`` once added
to ``REPEC_SUPPORTED_SERIES_TYPES``.  Individual series in ``REPEC_ARCHIVES``
can always override this via ``resource_types``.
"""

REPEC_DEFAULT_PAPER_RESOURCE_TYPES = (
    "publication",
    "publication-workingpaper",
    "publication-preprint",
    "publication-report",
    "publication-article",
    "publication-journal",
    "publication-book",
    "publication-section",
    "publication-conferencepaper",
    "publication-dissertation",
    "publication-thesis",
    "publication-technicalnote",
    "publication-datapaper",
    "publication-other",
)
"""Default Zenodo resource types included in a ``ReDIF-Paper`` series."""

REPEC_DEFAULT_SOFTWARE_RESOURCE_TYPES = (
    "software",
    "software-computationalnotebook",
)
"""Default Zenodo resource types included in a ``ReDIF-Software`` series."""
