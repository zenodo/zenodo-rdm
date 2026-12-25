# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test VCS schemas."""

import pytest

from zenodo_rdm.vcs.schemas import CitationMetadataSchema


@pytest.mark.parametrize(
    "author,expected",
    [
        (
            {"family-names": "Rijn", "given-names": "Sander", "name-particle": "van"},
            "van Rijn, Sander",
        ),
        (
            {"family-names": "Veld", "given-names": "Noor", "name-particle": "van der"},
            "van der Veld, Noor",
        ),
        ({"family-names": "Rijn", "name-particle": "van"}, "van Rijn"),
        ({"family-names": "van der Veld", "given-names": "Noor"}, "van der Veld, Noor"),
        ({"family-names": "Veld", "given-names": "Noor"}, "Veld, Noor"),
        ({"given-names": "Sander", "name-particle": "van"}, "Sander"),
        ({"name": "Research Group"}, "Research Group"),
        ({"alias": "svr"}, "svr"),
    ],
)
def test_citation_author_name(author, expected):
    """Test the creator name built from a CITATION.cff author."""
    data = CitationMetadataSchema().load(
        {"title": "Test software", "authors": [author]}
    )
    assert data["creators"][0]["name"] == expected
