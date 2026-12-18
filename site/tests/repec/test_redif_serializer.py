# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for Zenodo ReDIF serializer and template formatters."""

import re

import pytest

from zenodo_rdm.serializers.redif import (
    ZenodoReDIFSchema,
    ZenodoReDIFSerializer,
    extract_language,
    extract_programming_language,
    format_archive_template,
    format_edtf_date,
    format_field,
    format_series_template,
    format_withdrawn_template,
    infer_template_type,
    split_subjects_and_jel,
    strip_html,
)

_ATTR_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:\s+\S")


def parse_redif_templates(text):
    """Parse a UTF-8 ReDIF text block into a list of ``[(key, value), ...]`` lists.

    Asserts strict ReDIF 1.0 line structure: every non-blank line must either
    start a valid ``Key: value`` attribute (never bare ``Key:``) or be a
    whitespace-indented continuation of the previous attribute.
    """
    templates = []
    current = []
    for raw_line in text.splitlines():
        if not raw_line.strip():
            if current:
                templates.append(current)
                current = []
            continue
        if raw_line[0] in (" ", "\t"):
            assert current, f"Orphan continuation line: {raw_line!r}"
            key, val = current[-1]
            current[-1] = (key, f"{val} {raw_line.strip()}")
        else:
            assert _ATTR_LINE_RE.match(raw_line), f"Invalid ReDIF line: {raw_line!r}"
            key, _, val = raw_line.partition(":")
            current.append((key, val.strip()))
    if current:
        templates.append(current)
    return templates


def _sample_paper_record():
    """Return a representative ZenodoRDM working paper dict."""
    return {
        "id": "17633738",
        "created": "2025-11-25T17:20:59+00:00",
        "updated": "2025-11-25T17:20:59+00:00",
        "pids": {
            "doi": {"identifier": "10.5281/zenodo.17633738", "provider": "datacite"}
        },
        "parent": {
            "id": "17633737",
            "pids": {
                "doi": {"identifier": "10.5281/zenodo.17633737", "provider": "datacite"}
            },
        },
        "versions": {"is_latest": True, "index": 1},
        "access": {"record": "public", "files": "public"},
        "links": {"self_html": "https://zenodo.org/records/17633738"},
        "files": {
            "enabled": True,
            "default_preview": "Housing Capital Bridge (Nov 2025).pdf",
            "order": [],
            "entries": {
                "appendix.zip": {
                    "key": "appendix.zip",
                    "ext": "zip",
                    "mimetype": "application/zip",
                    "access": {"hidden": False},
                },
                "Housing Capital Bridge (Nov 2025).pdf": {
                    "key": "Housing Capital Bridge (Nov 2025).pdf",
                    "ext": "pdf",
                    "mimetype": "application/pdf",
                    "access": {"hidden": False},
                },
            },
        },
        "metadata": {
            "resource_type": {"id": "publication-workingpaper"},
            "title": "The Housing Capital Bridge: A Market-Infrastructure Framework",
            "description": (
                "<p>This working paper proposes a framework.</p>"
                "<p>Note: <em>second</em> paragraph &amp; more details.</p>"
            ),
            "publication_date": "2025-11-16",
            "version": "Version: 1.0",
            "creators": [
                {
                    "person_or_org": {
                        "type": "personal",
                        "name": "Müller, Hans",
                        "given_name": "Hans",
                        "family_name": "Müller",
                    },
                    "affiliations": [
                        {"name": "University of Zurich"},
                        {"name": "CEPR"},
                    ],
                },
                {
                    "person_or_org": {
                        "type": "organizational",
                        "name": "Macro Research Consortium",
                    },
                },
                {
                    "person_or_org": {
                        "type": "personal",
                        "name": "MononymOrg",
                        "family_name": "MononymOrg",
                    },
                },
            ],
            "subjects": [
                {"subject": "Housing affordability"},
                {"subject": "JEL: R31, G21"},
                {"subject": "E52"},
                {"subject": "C93", "scheme": "jel"},
                {"subject": "R31"},
                {"subject": "Housing policy"},
            ],
            "languages": [{"id": "eng"}],
        },
        "custom_fields": {
            "journal:journal": {
                "title": "Journal of Monetary Economics",
                "volume": "12",
                "issue": "3",
                "pages": "10-42",
            }
        },
    }


def _sample_software_record():
    """Return a representative ZenodoRDM software record dict."""
    return {
        "id": "20206181",
        "created": "2026-05-15T14:08:01+00:00",
        "pids": {"doi": {"identifier": "10.5281/zenodo.20206181"}},
        "parent": {
            "id": "14800283",
            "pids": {"doi": {"identifier": "10.5281/zenodo.14800283"}},
        },
        "versions": {"is_latest": True, "index": 2},
        "access": {"record": "public", "files": "public"},
        "links": {"self_html": "https://zenodo.org/records/20206181"},
        "files": {
            "enabled": True,
            "order": [],
            "entries": {
                "zewwwwEcon-main.zip": {
                    "key": "zewwwwEcon-main.zip",
                    "ext": "zip",
                    "mimetype": "application/zip",
                    "access": {"hidden": False},
                },
                "run_analysis.do": {
                    "key": "run_analysis.do",
                    "ext": "do",
                    "mimetype": "text/plain",
                    "access": {"hidden": False},
                },
            },
        },
        "metadata": {
            "resource_type": {"id": "software"},
            "title": "zewwwwEcon",
            "description": "<p>Automates applied economic research setup.</p>",
            "publication_date": "2026-05-15",
            "version": "0.2.0",
            "creators": [
                {
                    "person_or_org": {
                        "type": "personal",
                        "name": "Reif, Simon",
                        "given_name": "Simon",
                        "family_name": "Reif",
                    },
                    "affiliations": [{"name": "ZEW Mannheim"}],
                }
            ],
            "subjects": [{"subject": "reproducibility"}, {"subject": "C87"}],
        },
        "custom_fields": {
            "code:programmingLanguage": [{"id": "r", "title": {"en": "R"}}],
            "code:codeRepository": "https://github.com/example/zewwwwEcon",
        },
    }


def test_strip_html_and_format_field_wrapping():
    """HTML is stripped cleanly and long URLs/prose wrap safely for ReDIF."""
    assert strip_html("<p>Hello<br/>world</p><div>Next &amp; last</div>") == (
        "Hello world Next & last"
    )
    assert strip_html(
        "<p>When n&lt;m, use &lt;model&gt; &amp; verify p &lt; 0.05.</p>"
    ) == ("When n<m, use <model> & verify p < 0.05.")
    long_url = (
        "https://zenodo.org/records/17633738/files/"
        "A%20Very%20Long%20Economics%20Working%20Paper%20Filename%20(2025).pdf?download=1"
    )
    formatted_url = format_field("File-URL", long_url)
    assert "\n" not in formatted_url
    assert formatted_url == f"File-URL: {long_url}"

    # Long prose wraps with single-space continuation indent so embedded colons stay safe.
    prose = (
        "This paper investigates macroeconomic dynamics across many countries. "
        "Note: this clause contains a colon and must stay indented when wrapped."
    )
    formatted_prose = format_field("Abstract", prose)
    lines = formatted_prose.splitlines()
    assert len(lines) > 1
    assert lines[0].startswith("Abstract: ")
    assert all(line.startswith(" ") for line in lines[1:])


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2025-11-16", "2025-11-16"),
        ("2025-11", "2025-11"),
        ("2025", "2025"),
        ("2020-01/2020-06", "2020-01"),
        ("2025-11-16T14:00:00+00:00", "2025-11-16"),
        ("", None),
        (None, None),
    ],
)
def test_format_edtf_date(raw, expected):
    """EDTF and ISO timestamps convert into ReDIF-compliant dates."""
    assert format_edtf_date(raw) == expected


def test_split_subjects_and_jel():
    """JEL codes are extracted and deduplicated without duplicating keywords."""
    subjects = [
        {"subject": "Monetary policy"},
        {"subject": "JEL: E52, E58"},
        {"subject": "JEL codes: C32; E52"},
        {"subject": "O12"},
        {"subject": "G21", "scheme": "jel"},
        {"subject": "monetary policy"},
    ]
    keywords, jel = split_subjects_and_jel(subjects)
    assert keywords == ["Monetary policy"]
    assert jel == ["E52", "E58", "C32", "O12", "G21"]


def test_extract_language_and_programming_language():
    """ISO 639-3 languages map to ISO 639-1 and programming languages obey vocab."""
    assert extract_language([{"id": "eng"}]) == "en"
    assert extract_language([{"id": "deu"}]) == "de"
    assert extract_language([{"id": "fra"}]) == "fr"
    assert extract_language([{"id": "unknown-code"}]) is None

    sw = _sample_software_record()
    assert extract_programming_language(sw) == "R"

    # Unrecognized language in custom_fields falls back to unambiguous file extension.
    sw_ext = _sample_software_record()
    sw_ext["custom_fields"]["code:programmingLanguage"] = [
        {"id": "julia", "title": {"en": "Julia"}}
    ]
    assert extract_programming_language(sw_ext) == "Stata"

    # Ambiguous file extensions return None rather than guessing.
    sw_ext["files"]["entries"]["helper.py"] = {"key": "helper.py", "ext": "py"}
    assert extract_programming_language(sw_ext) is None


def test_infer_template_type():
    """Software, dataset, and publication records map to expected ReDIF types."""
    assert infer_template_type({"metadata": {"resource_type": {"id": "software"}}}) == (
        "ReDIF-Software"
    )
    assert (
        infer_template_type(
            {"metadata": {"resource_type": {"id": "software-computationalnotebook"}}}
        )
        == "ReDIF-Software"
    )
    assert infer_template_type({"metadata": {"resource_type": {"id": "dataset"}}}) == (
        "ReDIF-Software"
    )
    assert (
        infer_template_type(
            {"metadata": {"resource_type": {"id": "dataset"}}},
            dataset_template_type="ReDIF-Dataset",
        )
        == "ReDIF-Dataset"
    )
    assert (
        infer_template_type(
            {"metadata": {"resource_type": {"id": "publication-article"}}}
        )
        == "ReDIF-Paper"
    )


def test_serialize_paper_record():
    """Paper record produces valid ReDIF-Paper 1.0 with concept DOI and JEL."""
    record = _sample_paper_record()
    schema = ZenodoReDIFSchema(
        archive_code="znd",
        series_code="wpaper",
        site_url="https://zenodo.org",
    )
    output = schema.dump(record)
    parsed = parse_redif_templates(output)
    assert len(parsed) == 1
    fields_map = {}
    for k, v in parsed[0]:
        fields_map.setdefault(k, []).append(v)

    assert fields_map["Template-Type"] == ["ReDIF-Paper 1.0"]
    assert fields_map["Author-Name"] == [
        "Müller, Hans",
        "Macro Research Consortium",
        "MononymOrg",
    ]
    assert fields_map["Author-Name-First"] == ["Hans"]
    assert fields_map["Author-Name-Last"] == ["Müller"]
    assert fields_map["Author-Workplace-Name"] == ["University of Zurich", "CEPR"]
    assert fields_map["Title"] == [
        "The Housing Capital Bridge: A Market-Infrastructure Framework"
    ]
    assert "Note: second paragraph & more details." in fields_map["Abstract"][0]
    assert fields_map["Creation-Date"] == ["2025-11-16"]
    assert fields_map["Language"] == ["en"]
    assert fields_map["Publication-Status"] == [
        "Published in Journal of Monetary Economics, vol. 12, no. 3, pp. 10-42"
    ]
    # Paper prefers PDF over supplementary zip.
    assert fields_map["File-URL"] == [
        "https://zenodo.org/records/17633738/files/"
        "Housing%20Capital%20Bridge%20%28Nov%202025%29.pdf?download=1"
    ]
    assert fields_map["File-Format"] == ["application/pdf"]
    assert fields_map["Keywords"] == ["Housing affordability, Housing policy"]
    assert fields_map["Classification-JEL"] == ["R31, G21, E52, C93"]
    # Prefers Concept DOI (parent) over version DOI.
    assert fields_map["DOI"] == ["10.5281/zenodo.17633737"]
    # Does not double "Version: Version: 1.0".
    assert fields_map["Note"] == ["Version: 1.0"]
    assert fields_map["Number"] == ["17633737"]
    assert fields_map["Handle"] == ["RePEc:znd:wpaper:17633737"]

    # Plain-text titles preserve literal angle-bracketed tokens unchanged.
    angle_record = _sample_paper_record()
    angle_record["metadata"]["title"] = "Use <model> when n<m"
    angle_fields = dict(parse_redif_templates(schema.dump(angle_record))[0])
    assert angle_fields["Title"] == "Use <model> when n<m"


def test_serialize_software_record_and_revision_date():
    """Software record produces ReDIF-Software 1.0 with revision date and files."""
    record = _sample_software_record()
    schema = ZenodoReDIFSchema(
        archive_code="znd",
        series_code="esoftw",
        template_type="ReDIF-Software",
        site_url="https://zenodo.org",
        creation_date_override="2025-01-10",
    )
    output = schema.dump(record)
    parsed = parse_redif_templates(output)
    assert len(parsed) == 1
    fields_map = {}
    for k, v in parsed[0]:
        fields_map.setdefault(k, []).append(v)

    assert fields_map["Template-Type"] == ["ReDIF-Software 1.0"]
    assert fields_map["Programming-Language"] == ["R"]
    assert fields_map["Creation-Date"] == ["2025-01-10"]
    assert fields_map["Revision-Date"] == ["2026-05-15"]
    assert len(fields_map["File-URL"]) == 2
    assert fields_map["File-Function"] == ["run_analysis.do", "zewwwwEcon-main.zip"]
    assert fields_map["DOI"] == ["10.5281/zenodo.14800283"]
    assert "Version: 0.2.0" in fields_map["Note"][0]
    assert (
        "Code repository: https://github.com/example/zewwwwEcon"
        in fields_map["Note"][0]
    )
    assert fields_map["Handle"] == ["RePEc:znd:esoftw:14800283"]


def test_serialize_restricted_and_deleted_records():
    """Restricted files carry File-Restriction; deleted records drop all File-* fields."""
    restricted = _sample_paper_record()
    restricted["access"]["files"] = "restricted"
    out_restricted = ZenodoReDIFSchema(
        archive_code="znd", series_code="wpaper", site_url="https://zenodo.org"
    ).dump(restricted)
    parsed = parse_redif_templates(out_restricted)[0]
    kv = dict(parsed)
    assert kv["File-URL"] == "https://zenodo.org/records/17633738"
    assert kv["File-Restriction"] == "Access to files is restricted on Zenodo."

    deleted = _sample_paper_record()
    deleted["deletion_status"] = {"is_deleted": True}
    deleted["tombstone"] = {"removal_reason": {"id": "not_spam"}}
    out_deleted = ZenodoReDIFSchema(
        archive_code="znd", series_code="wpaper", site_url="https://zenodo.org"
    ).dump(deleted)
    parsed_del = parse_redif_templates(out_deleted)[0]
    keys_del = [k for k, _ in parsed_del]
    assert "File-URL" not in keys_del
    assert "Abstract" not in keys_del
    assert ("Note", "This item has been withdrawn.") in parsed_del
    assert ("Handle", "RePEc:znd:wpaper:17633737") in parsed_del

    spam = _sample_paper_record()
    spam["deletion_status"] = {"is_deleted": True}
    spam["tombstone"] = {"removal_reason": {"id": "spam"}}
    out_spam = ZenodoReDIFSchema(
        archive_code="znd", series_code="wpaper", site_url="https://zenodo.org"
    ).dump(spam)
    parsed_spam = dict(parse_redif_templates(out_spam)[0])
    assert parsed_spam["Title"] == "Withdrawn record 17633737"
    assert parsed_spam["Author-Name"] == "Unknown"
    assert "File-URL" not in parsed_spam


def test_serializer_object_and_list():
    """ZenodoReDIFSerializer dumps both single records and search-style hit lists."""
    serializer = ZenodoReDIFSerializer()
    paper = _sample_paper_record()
    single = serializer.serialize_object(paper)
    parsed_single = parse_redif_templates(single)
    assert len(parsed_single) == 1
    assert ("Template-Type", "ReDIF-Paper 1.0") in parsed_single[0]

    listing = serializer.serialize_object_list(
        {"hits": {"hits": [paper, _sample_software_record()]}}
    )
    parsed_list = parse_redif_templates(listing)
    assert len(parsed_list) == 2
    assert ("Template-Type", "ReDIF-Paper 1.0") in parsed_list[0]
    assert ("Template-Type", "ReDIF-Software 1.0") in parsed_list[1]


def test_archive_series_and_withdrawn_template_formatters():
    """Archive, series, and withdrawn template helpers emit spec-compliant ReDIF."""
    archive_cfg = {
        "name": "Zenodo Economics",
        "description": "Economics outputs archived on Zenodo.",
        "maintainer_name": "Zenodo Economics Community",
        "maintainer_email": "econ@example.org",
        "provider_name": "Zenodo",
        "provider_homepage": "https://zenodo.org/communities/economics",
        "provider_institution": "RePEc:edi:cerncha",
    }
    series_cfg = {
        "community": "economics",
        "name": "Zenodo Economics Working Papers",
        "description": "Working papers in economics.",
        "type": "ReDIF-Paper",
    }
    arch_txt = format_archive_template(
        "znd", archive_cfg, "https://zenodo.org/RePEc/znd"
    )
    arch_kv = dict(parse_redif_templates(arch_txt)[0])
    assert arch_kv["Template-Type"] == "ReDIF-Archive 1.0"
    assert arch_kv["Handle"] == "RePEc:znd"
    assert arch_kv["URL"] == "https://zenodo.org/RePEc/znd/"

    seri_txt = format_series_template("znd", "wpaper", archive_cfg, series_cfg)
    seri_kv = dict(parse_redif_templates(seri_txt)[0])
    assert seri_kv["Template-Type"] == "ReDIF-Series 1.0"
    assert seri_kv["Type"] == "ReDIF-Paper"
    assert seri_kv["Provider-Institution"] == "RePEc:edi:cerncha"
    assert seri_kv["Handle"] == "RePEc:znd:wpaper"

    stub_txt = format_withdrawn_template(
        "ReDIF-Paper",
        "RePEc:znd:wpaper:42",
        "42",
        {
            "title": "Old Paper",
            "authors": [
                {"name": "Smith, Adam", "given_name": "Adam", "family_name": "Smith"}
            ],
            "creation_date": "2024-01-01",
            "doi": "10.5281/zenodo.42",
        },
    )
    stub_kv = dict(parse_redif_templates(stub_txt)[0])
    assert stub_kv["Handle"] == "RePEc:znd:wpaper:42"
    assert stub_kv["Note"] == "This item has been withdrawn."
    assert "File-URL" not in stub_kv
