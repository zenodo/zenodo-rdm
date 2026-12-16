# SPDX-FileCopyrightText: 2024-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo serializers."""

from .bibtex import ZenodoBibtexSerializer
from .cff import ZenodoCFFSerializer
from .codemeta import ZenodoCodemetaSerializer
from .datacite import ZenodoDataciteJSONSerializer, ZenodoDataciteXMLSerializer
from .redif import ZenodoReDIFSerializer

__all__ = (
    "ZenodoBibtexSerializer",
    "ZenodoCodemetaSerializer",
    "ZenodoDataciteJSONSerializer",
    "ZenodoDataciteXMLSerializer",
    "ZenodoCFFSerializer",
    "ZenodoReDIFSerializer",
)
