# SPDX-FileCopyrightText: 2023-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Custom fields."""

from invenio_i18n import lazy_gettext as _
from invenio_rdm_records.contrib.codemeta import (
    CODEMETA_CUSTOM_FIELDS,
    CODEMETA_CUSTOM_FIELDS_UI,
    CODEMETA_FACETS,
    CODEMETA_NAMESPACE,
)
from invenio_rdm_records.contrib.imprint import (
    IMPRINT_CUSTOM_FIELDS,
    IMPRINT_CUSTOM_FIELDS_UI,
    IMPRINT_NAMESPACE,
)
from invenio_rdm_records.contrib.journal import (
    JOURNAL_CUSTOM_FIELDS,
    JOURNAL_CUSTOM_FIELDS_UI,
    JOURNAL_NAMESPACE,
)
from invenio_rdm_records.contrib.meeting import (
    MEETING_CUSTOM_FIELDS,
    MEETING_CUSTOM_FIELDS_UI,
    MEETING_NAMESPACE,
)
from invenio_rdm_records.contrib.thesis import (
    THESIS_CUSTOM_FIELDS,
    THESIS_CUSTOM_FIELDS_UI,
    THESIS_NAMESPACE,
)

from invenio_records_resources.services.custom_fields import KeywordCF

from .domain_fields import (
    AUDIOVIS_FIELDS,
    AUDIOVIS_FIELDS_UI,
    BIODIV_FIELDS,
    BIODIVERSITY_FIELDS_UI,
)
from .legacy import LEGACY_CUSTOM_FIELDS
from .publishing import PUBLISHING_FIELDS_UI

NAMESPACES = {
    "dwc": "http://rs.tdwg.org/dwc/terms/",
    "gbif-dwc": "http://rs.gbif.org/terms/1.0/",
    "gbif": "http://rs.gbif.org/terms/1.0/DNADerivedData#",
    "mixs": "https://w3id.org/mixs/",
    "ac": "http://rs.tdwg.org/ac/terms/",
    "openbiodiv": "http://openbiodiv.net/ontology#",
    "obo": "http://purl.obolibrary.org/obo/",
    "dc": "http://purl.org/dc/terms/",
    "zenodo": "https://zenodo.org/terms/",
    "legacy": "",
    **CODEMETA_NAMESPACE,  # TODO enable when fixed (see https://github.com/zenodo/rdm-project/issues/217)
    **JOURNAL_NAMESPACE,
    **MEETING_NAMESPACE,
    **IMPRINT_NAMESPACE,
    **THESIS_NAMESPACE,
}


CUSTOM_FIELDS = [
    KeywordCF(name="zenodo:redirect_url"),
    *BIODIV_FIELDS,
    *AUDIOVIS_FIELDS,
    # codemeta,
    *CODEMETA_CUSTOM_FIELDS,
    # TODO enable when fixed (see https://github.com/zenodo/rdm-project/issues/217)
    # journal
    *JOURNAL_CUSTOM_FIELDS,
    # meeting
    *MEETING_CUSTOM_FIELDS,
    # imprint
    *IMPRINT_CUSTOM_FIELDS,
    # thesis
    *THESIS_CUSTOM_FIELDS,
    # legacy
    *LEGACY_CUSTOM_FIELDS,
]


# hide meeting section from Additional details in landing page
MEETING_CUSTOM_FIELDS_UI["hide_from_landing_page"] = True

# Custom fields UI components
CUSTOM_FIELDS_UI = [
    {
        "section": _("Record redirect"),
        "icon": "linkify",
        "hide_from_landing_page": True,
        "fields": [
            dict(
                field="zenodo:redirect_url",
                ui_widget="Input",
                props=dict(
                    label=_("Related work URL"),
                    description=_(
                        "Copy the HTTPS URL of your repository from Related works. "
                        "The URL sets the domain for this record. Leave blank to disable."
                    ),
                ),
            )
        ],
    },
    # codemeta
    CODEMETA_CUSTOM_FIELDS_UI,  # TODO enable when fixed (see https://github.com/zenodo/rdm-project/issues/217)
    # publishing information
    PUBLISHING_FIELDS_UI,
    # meeting
    MEETING_CUSTOM_FIELDS_UI,
    # zenodo custom fields
    BIODIVERSITY_FIELDS_UI,
    AUDIOVIS_FIELDS_UI,
]

# Custom fields facets

CUSTOM_FIELDS_FACETS = {
    # **CODEMETA_FACETS,  # TODO enable when fixed (see https://github.com/zenodo/rdm-project/issues/217)
}
