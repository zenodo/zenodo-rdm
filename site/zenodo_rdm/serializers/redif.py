# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo ReDIF (RePEc) serializer."""

from __future__ import annotations

import html
import mimetypes
import re
import textwrap
from html.parser import HTMLParser
from urllib.parse import quote

import pycountry
from babel_edtf import parse_edtf
from edtf.parser.grammar import ParseException
from edtf.parser.parser_classes import Date, Interval
from flask import current_app
from flask_resources import BaseListSchema, MarshmallowSerializer
from flask_resources.serializers import BaseSerializerSchema, SimpleSerializer
from marshmallow import fields, missing, post_dump

REDIF_WRAP_WIDTH = 78

# Official ReDIF-Software 1.0 controlled vocabulary for Programming-Language
# (https://openlib.org/acmes/root/docu/redif_1.html).
REDIF_PROGRAMMING_LANGUAGES = {
    "c": "C",
    "c++": "C++",
    "dos executable": "dos executable",
    "executable": "executable",
    "fortran": "FORTRAN",
    "gauss": "GAUSS",
    "gretl": "gretl",
    "java": "Java",
    "mathematica": "Mathematica",
    "matlab": "MATLAB",
    "octave": "Octave",
    "ox": "Ox",
    "perl": "perl",
    "python": "python",
    "r": "R",
    "rats": "RATS",
    "s-plus": "S-Plus",
    "shazam": "Shazam",
    "stata": "Stata",
    "tsp international": "TSP International",
}

_EXT_TO_LANGUAGE = {
    "ado": "Stata",
    "do": "Stata",
    "r": "R",
    "rmd": "R",
    "py": "python",
    "ipynb": "python",
    "m": "MATLAB",
    "ox": "Ox",
    "f": "FORTRAN",
    "f90": "FORTRAN",
    "f95": "FORTRAN",
    "cpp": "C++",
    "cxx": "C++",
    "cc": "C++",
    "c": "C",
    "pl": "perl",
    "java": "Java",
    "inp": "gretl",
    "nb": "Mathematica",
    "wl": "Mathematica",
}

# A single JEL classification code (e.g. C93, E52, O1).
_JEL_CODE_RE = re.compile(r"^[A-Z]\d{1,2}$")
# A subject/keyword consisting solely of JEL code(s), optionally prefixed with "JEL".
_JEL_KEYWORD_RE = re.compile(
    r"^(?:JEL(?:\s+codes?)?[:\s]+)?([A-Z]\d{1,2}(?:[,;\s]+[A-Z]\d{1,2})*)$",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_SOFTWARE_RESOURCE_TYPE_PREFIXES = ("software",)


class _HTMLTextExtractor(HTMLParser):
    """Strip HTML tags while preserving spaces across block-level elements."""

    _BLOCK_TAGS = frozenset(
        {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
    )

    def __init__(self):
        """Initialize extractor."""
        super().__init__()
        self._chunks = []

    def handle_data(self, data):
        """Collect text data."""
        self._chunks.append(data)

    def handle_starttag(self, tag, attrs):
        """Insert a separator before block tags."""
        if tag.lower() in self._BLOCK_TAGS:
            self._chunks.append(" ")

    def handle_endtag(self, tag):
        """Insert a separator after block tags."""
        if tag.lower() in self._BLOCK_TAGS:
            self._chunks.append(" ")


def strip_html(text):
    """Convert an HTML fragment into normalized single-line plain text."""
    if not text:
        return ""
    parser = _HTMLTextExtractor()
    parser.feed(html.unescape(str(text)))
    parser.close()
    return clean_value("".join(parser._chunks))


def clean_value(value):
    """Strip control characters and collapse whitespace for a ReDIF field value."""
    cleaned = _CONTROL_CHARS_RE.sub("", str(value))
    return re.sub(r"\s+", " ", cleaned).strip()


def format_field(key, value):
    """Format a single ReDIF ``Key: value`` attribute with safe continuation indent."""
    cleaned = clean_value(value)
    if not cleaned:
        return ""
    # Single-token values (URLs, DOIs, handles, emails) stay on the attribute line
    # so ReDIF parsers never encounter a bare ``Key:`` line followed by a wrapped token.
    if " " not in cleaned:
        return f"{key}: {cleaned}"
    text = f"{key}: {cleaned}"
    wrapped = textwrap.fill(
        text,
        width=REDIF_WRAP_WIDTH,
        subsequent_indent=" ",
        break_long_words=False,
        break_on_hyphens=False,
    )
    # Never leave a bare ``Key:`` on the first line when the first word is very long.
    first_line, sep, rest = wrapped.partition("\n")
    if sep and first_line == f"{key}:":
        first_word, _, remainder = cleaned.partition(" ")
        if remainder:
            tail = textwrap.fill(
                remainder,
                width=REDIF_WRAP_WIDTH - 1,
                initial_indent=" ",
                subsequent_indent=" ",
                break_long_words=False,
                break_on_hyphens=False,
            )
            return f"{key}: {first_word}\n{tail}"
        return f"{key}: {first_word}"
    return wrapped


def format_edtf_date(raw_date):
    """Convert an EDTF/ISO date string into ReDIF format (YYYY, YYYY-MM, YYYY-MM-DD)."""
    if not raw_date:
        return None
    raw_str = str(raw_date).strip()
    try:
        parsed = parse_edtf(raw_str)
        if isinstance(parsed, Interval):
            parsed = parsed.lower or parsed.upper
        if isinstance(parsed, Date) and parsed.year:
            year = f"{int(parsed.year):04d}"
            if parsed.month:
                month = f"{int(parsed.month):02d}"
                if parsed.day:
                    day = f"{int(parsed.day):02d}"
                    return f"{year}-{month}-{day}"
                return f"{year}-{month}"
            return year
    except (ParseException, ValueError, TypeError):
        pass

    match = _ISO_DATE_RE.match(raw_str)
    if not match:
        return None
    year, month, day = match.groups()
    if month and day:
        return f"{year}-{month}-{day}"
    if month:
        return f"{year}-{month}"
    return year


def split_subjects_and_jel(subjects):
    """Split InvenioRDM subjects into ``(keywords, jel_codes)`` lists."""
    keywords = []
    jel_codes = []
    seen_kw = set()
    seen_jel = set()

    for item in subjects or []:
        if isinstance(item, dict):
            raw = (item.get("subject") or "").strip()
            scheme = (item.get("scheme") or "").strip().lower()
        else:
            raw = str(item).strip()
            scheme = ""
        if not raw:
            continue

        if scheme == "jel":
            for token in re.split(r"[,;\s]+", raw):
                code = token.upper()
                if _JEL_CODE_RE.match(code) and code not in seen_jel:
                    seen_jel.add(code)
                    jel_codes.append(code)
            continue

        match = _JEL_KEYWORD_RE.match(raw)
        if match:
            for token in re.split(r"[,;\s]+", match.group(1)):
                code = token.upper()
                if _JEL_CODE_RE.match(code) and code not in seen_jel:
                    seen_jel.add(code)
                    jel_codes.append(code)
        else:
            cleaned = clean_value(raw)
            if cleaned and cleaned.lower() not in seen_kw:
                seen_kw.add(cleaned.lower())
                keywords.append(cleaned)

    return keywords, jel_codes


def extract_language(languages):
    """Map the first ISO 639-3 / ISO 639-1 language entry to an ISO 639-1 code."""
    for entry in languages or []:
        code = (entry.get("id") if isinstance(entry, dict) else str(entry)) or ""
        code = code.strip().lower()
        if not code:
            continue
        if len(code) == 2:
            lang = pycountry.languages.get(alpha_2=code)
            if lang:
                return lang.alpha_2
        elif len(code) == 3:
            lang = pycountry.languages.get(alpha_3=code) or pycountry.languages.get(
                bibliographic=code
            )
            if lang and hasattr(lang, "alpha_2"):
                return lang.alpha_2
    return None


def _normalize_programming_language(value):
    """Map a language name to the ReDIF-Software controlled vocabulary, or None."""
    if not value:
        return None
    key = clean_value(value).lower()
    return REDIF_PROGRAMMING_LANGUAGES.get(key)


def extract_programming_language(record):
    """Extract a ReDIF-valid programming language from custom fields or files."""
    custom_fields = record.get("custom_fields") or {}
    cf_langs = custom_fields.get("code:programmingLanguage") or []
    if isinstance(cf_langs, dict):
        cf_langs = [cf_langs]
    for entry in cf_langs:
        candidates = []
        if isinstance(entry, dict):
            title = entry.get("title")
            if isinstance(title, dict):
                candidates.append(title.get("en"))
            elif isinstance(title, str):
                candidates.append(title)
            candidates.append(entry.get("id"))
        else:
            candidates.append(str(entry))
        for candidate in candidates:
            normalized = _normalize_programming_language(candidate)
            if normalized:
                return normalized

    # Fallback: infer from file extensions when unambiguous.
    files = (record.get("files") or {}).get("entries") or {}
    inferred = set()
    for key, info in files.items():
        if isinstance(info, dict) and (info.get("access") or {}).get("hidden"):
            continue
        ext = ""
        if isinstance(info, dict) and info.get("ext"):
            ext = str(info["ext"]).lower().lstrip(".")
        elif "." in key:
            ext = key.rsplit(".", 1)[1].lower()
        lang = _EXT_TO_LANGUAGE.get(ext)
        if lang:
            inferred.add(lang)
    if len(inferred) == 1:
        return next(iter(inferred))
    return None


def infer_template_type(record, dataset_template_type=None):
    """Infer the ReDIF template type (e.g. ``ReDIF-Paper`` or ``ReDIF-Software``)."""
    rtype = ((record.get("metadata") or {}).get("resource_type") or {}).get("id") or ""
    if any(
        rtype == prefix or rtype.startswith(f"{prefix}-")
        for prefix in _SOFTWARE_RESOURCE_TYPE_PREFIXES
    ):
        return "ReDIF-Software"
    if rtype == "dataset":
        if dataset_template_type is not None:
            return dataset_template_type or "ReDIF-Paper"
        try:
            configured = current_app.config.get("REPEC_DATASET_SERIES_TYPE")
            if configured:
                return configured
        except RuntimeError:
            return "ReDIF-Software"
    return "ReDIF-Paper"


def format_archive_template(archive_code, archive_cfg, base_url):
    """Format a ``ReDIF-Archive 1.0`` template string."""
    url = base_url.rstrip("/") + "/"
    lines = [
        format_field("Template-Type", "ReDIF-Archive 1.0"),
        format_field("Handle", f"RePEc:{archive_code}"),
        format_field("Name", archive_cfg["name"]),
    ]
    if archive_cfg.get("maintainer_name"):
        lines.append(format_field("Maintainer-Name", archive_cfg["maintainer_name"]))
    lines.append(format_field("Maintainer-Email", archive_cfg["maintainer_email"]))
    if archive_cfg.get("description"):
        lines.append(format_field("Description", archive_cfg["description"]))
    lines.append(format_field("URL", url))
    return "\n".join(line for line in lines if line) + "\n"


def format_series_template(archive_code, series_code, archive_cfg, series_cfg):
    """Format a ``ReDIF-Series 1.0`` template string."""
    provider_name = series_cfg.get("provider_name") or archive_cfg["provider_name"]
    provider_homepage = (
        series_cfg.get("provider_homepage") or archive_cfg["provider_homepage"]
    )
    provider_institution = series_cfg.get("provider_institution") or archive_cfg.get(
        "provider_institution"
    )
    maintainer_name = series_cfg.get("maintainer_name") or archive_cfg.get(
        "maintainer_name"
    )
    maintainer_email = (
        series_cfg.get("maintainer_email") or archive_cfg["maintainer_email"]
    )

    lines = [
        format_field("Template-Type", "ReDIF-Series 1.0"),
        format_field("Name", series_cfg["name"]),
    ]
    if series_cfg.get("description"):
        lines.append(format_field("Description", series_cfg["description"]))
    lines.extend(
        [
            format_field("Type", series_cfg["type"]),
            format_field("Provider-Name", provider_name),
            format_field("Provider-Homepage", provider_homepage),
        ]
    )
    if provider_institution:
        lines.append(format_field("Provider-Institution", provider_institution))
    if maintainer_name:
        lines.append(format_field("Maintainer-Name", maintainer_name))
    lines.extend(
        [
            format_field("Maintainer-Email", maintainer_email),
            format_field("Handle", f"RePEc:{archive_code}:{series_code}"),
        ]
    )
    return "\n".join(line for line in lines if line) + "\n"


def format_withdrawn_template(template_type, handle, number, snapshot):
    """Format a RePEc-compliant withdrawn stub (no ``File-*`` cluster)."""
    lines = [format_field("Template-Type", f"{template_type} 1.0")]
    authors = snapshot.get("authors") or []
    if not authors:
        authors = [{"name": "Unknown"}]
    for author in authors:
        if isinstance(author, dict):
            name = author.get("name")
            if name:
                lines.append(format_field("Author-Name", name))
            if author.get("given_name"):
                lines.append(format_field("Author-Name-First", author["given_name"]))
            if author.get("family_name"):
                lines.append(format_field("Author-Name-Last", author["family_name"]))
        elif author:
            lines.append(format_field("Author-Name", str(author)))

    title = snapshot.get("title") or f"Withdrawn record {number}"
    lines.append(format_field("Title", title))
    if snapshot.get("creation_date"):
        lines.append(format_field("Creation-Date", snapshot["creation_date"]))
    if snapshot.get("doi"):
        lines.append(format_field("DOI", snapshot["doi"]))
    note = snapshot.get("note") or "This item has been withdrawn."
    lines.append(format_field("Note", note))
    lines.append(format_field("Number", str(number)))
    lines.append(format_field("Handle", handle))
    return "\n".join(line for line in lines if line) + "\n"


def _resolve_site_ui_url(explicit_url=None):
    """Return the base UI URL without trailing slash."""
    if explicit_url:
        return explicit_url.rstrip("/")
    try:
        configured = current_app.config.get("SITE_UI_URL")
        if configured:
            return configured.rstrip("/")
    except RuntimeError:
        pass
    return "https://zenodo.org"


def _format_publication_status(record):
    """Build a ReDIF ``Publication-Status`` string from journal custom fields."""
    journal = (record.get("custom_fields") or {}).get("journal:journal") or {}
    title = clean_value(journal.get("title", ""))
    if not title:
        return None
    parts = [title]
    vol = clean_value(journal.get("volume", ""))
    issue = clean_value(journal.get("issue", ""))
    pages = clean_value(journal.get("pages", ""))
    if vol:
        parts.append(f"vol. {vol}")
    if issue:
        parts.append(f"no. {issue}")
    if pages:
        parts.append(f"pp. {pages}")
    return f"Published in {', '.join(parts)}"


class ZenodoReDIFSchema(BaseSerializerSchema):
    """Marshmallow schema serializing a ZenodoRDM record into a ReDIF template."""

    template_type = fields.Method("get_template_type")
    authors = fields.Method("get_authors")
    title = fields.Method("get_title")
    abstract = fields.Method("get_abstract")
    creation_date = fields.Method("get_creation_date")
    revision_date = fields.Method("get_revision_date")
    language = fields.Method("get_language")
    publication_status = fields.Method("get_publication_status")
    programming_language = fields.Method("get_programming_language")
    files = fields.Method("get_files")
    keywords = fields.Method("get_keywords")
    jel = fields.Method("get_jel")
    doi = fields.Method("get_doi")
    note = fields.Method("get_note")
    number = fields.Method("get_number")
    handle = fields.Method("get_handle")

    def __init__(
        self,
        archive_code=None,
        series_code=None,
        template_type=None,
        site_url=None,
        max_files=20,
        creation_date_override=None,
        revision_date_override=None,
        **kwargs,
    ):
        """Initialize schema options."""
        super().__init__(**kwargs)
        self.archive_code = archive_code
        self.series_code = series_code
        self.explicit_template_type = template_type
        self.site_url = site_url
        self.max_files = max_files
        self.creation_date_override = creation_date_override
        self.revision_date_override = revision_date_override

    def _template_type_name(self, obj):
        return self.explicit_template_type or infer_template_type(obj)

    def _is_deleted(self, obj):
        return bool((obj.get("deletion_status") or {}).get("is_deleted", False))

    def _is_spam_deleted(self, obj):
        if not self._is_deleted(obj):
            return False
        reason = ((obj.get("tombstone") or {}).get("removal_reason") or {}).get("id")
        return reason == "spam"

    def _concept_id(self, obj):
        parent_id = (obj.get("parent") or {}).get("id")
        return str(parent_id or obj.get("id") or "")

    def get_template_type(self, obj):
        """Return ``ReDIF-Paper 1.0`` or ``ReDIF-Software 1.0``."""
        return f"{self._template_type_name(obj)} 1.0"

    def get_authors(self, obj):
        """Extract ordered creator clusters."""
        if self._is_spam_deleted(obj):
            return [{"name": "Unknown"}]
        creators = (obj.get("metadata") or {}).get("creators") or []
        authors = []
        for creator in creators:
            person = creator.get("person_or_org") or {}
            ctype = person.get("type")
            given = clean_value(person.get("given_name") or "")
            family = clean_value(person.get("family_name") or "")
            name = clean_value(person.get("name") or "")
            if not name and (given or family):
                name = f"{family}, {given}".strip(", ")
            if not name:
                continue
            entry = {"name": name}
            if ctype == "personal" and given and family:
                entry["given_name"] = given
                entry["family_name"] = family
            affiliations = [
                clean_value(aff.get("name") or "")
                for aff in (creator.get("affiliations") or [])
                if isinstance(aff, dict) and clean_value(aff.get("name") or "")
            ]
            if affiliations:
                entry["affiliations"] = affiliations
            authors.append(entry)
        if not authors and self._is_deleted(obj):
            return [{"name": "Unknown"}]
        return authors

    def get_title(self, obj):
        """Return plain-text title."""
        if self._is_spam_deleted(obj):
            return f"Withdrawn record {self._concept_id(obj)}"
        title = strip_html((obj.get("metadata") or {}).get("title") or "")
        if not title and self._is_deleted(obj):
            return f"Withdrawn record {self._concept_id(obj)}"
        return title or missing

    def get_abstract(self, obj):
        """Return plain-text abstract from description or abstract additional field."""
        if self._is_deleted(obj):
            return missing
        md = obj.get("metadata") or {}
        description = strip_html(md.get("description") or "")
        if description:
            return description
        for extra in md.get("additional_descriptions") or []:
            etype = (extra.get("type") or {}).get("id")
            if etype == "abstract":
                text = strip_html(extra.get("description") or "")
                if text:
                    return text
        return missing

    def get_creation_date(self, obj):
        """Return ReDIF-formatted creation date."""
        if self.creation_date_override:
            return format_edtf_date(self.creation_date_override) or missing
        pub_date = (obj.get("metadata") or {}).get("publication_date")
        formatted = format_edtf_date(pub_date)
        if not formatted:
            formatted = format_edtf_date(obj.get("created"))
        return formatted or missing

    def get_revision_date(self, obj):
        """Return ReDIF-formatted revision date for revised versions."""
        if self.revision_date_override:
            return format_edtf_date(self.revision_date_override) or missing
        versions = obj.get("versions") or {}
        index = versions.get("index") or 1
        if index <= 1:
            return missing
        creation = self.get_creation_date(obj)
        candidate = format_edtf_date(
            (obj.get("metadata") or {}).get("publication_date")
        )
        if not candidate or candidate == creation:
            candidate = format_edtf_date(obj.get("created"))
        if candidate and candidate != creation:
            return candidate
        return missing

    def get_language(self, obj):
        """Return ISO 639-1 language code for papers."""
        if self._template_type_name(obj) != "ReDIF-Paper":
            return missing
        lang = extract_language((obj.get("metadata") or {}).get("languages"))
        return lang or missing

    def get_publication_status(self, obj):
        """Return ``Published in ...`` for papers with journal metadata."""
        if self._template_type_name(obj) != "ReDIF-Paper" or self._is_deleted(obj):
            return missing
        return _format_publication_status(obj) or missing

    def get_programming_language(self, obj):
        """Return controlled-vocabulary language for software records."""
        if self._template_type_name(obj) != "ReDIF-Software" or self._is_deleted(obj):
            return missing
        return extract_programming_language(obj) or missing

    def get_files(self, obj):
        """Build ReDIF ``File-*`` clusters respecting access rights and withdrawals."""
        if self._is_deleted(obj):
            return []

        rec_id = obj.get("id")
        site_url = _resolve_site_ui_url(self.site_url)
        record_url = (obj.get("links") or {}).get("self_html") or (
            f"{site_url}/records/{rec_id}" if rec_id else ""
        )

        access = obj.get("access") or {}
        files_access = access.get("files", "public")
        files_block = obj.get("files") or {}
        files_enabled = files_block.get("enabled", False)
        entries = files_block.get("entries") or {}

        if files_access != "public":
            if record_url:
                return [
                    {
                        "url": record_url,
                        "format": "text/html",
                        "restriction": "Access to files is restricted on Zenodo.",
                    }
                ]
            return []

        if not files_enabled or not entries:
            if record_url:
                return [{"url": record_url, "format": "text/html"}]
            return []

        visible = [
            (key, info)
            for key, info in entries.items()
            if not (isinstance(info, dict) and (info.get("access") or {}).get("hidden"))
        ]
        if not visible:
            if record_url:
                return [{"url": record_url, "format": "text/html"}]
            return []

        # Respect explicit file ordering and default_preview when present.
        order = list(files_block.get("order") or [])
        default_preview = files_block.get("default_preview")
        visible_map = dict(visible)
        ordered_keys = []
        if default_preview and default_preview in visible_map:
            ordered_keys.append(default_preview)
        for key in order:
            if key in visible_map and key not in ordered_keys:
                ordered_keys.append(key)
        for key in sorted(visible_map):
            if key not in ordered_keys:
                ordered_keys.append(key)

        template_type = self._template_type_name(obj)
        if template_type == "ReDIF-Paper":
            pdf_keys = [k for k in ordered_keys if _is_pdf(k, visible_map[k])]
            selected_keys = pdf_keys if pdf_keys else ordered_keys
        else:
            selected_keys = ordered_keys

        if len(selected_keys) > self.max_files:
            if record_url:
                return [
                    {
                        "url": record_url,
                        "format": "text/html",
                        "function": f"Zenodo landing page ({len(selected_keys)} files)",
                    }
                ]
            return []

        clusters = []
        for key in selected_keys:
            info = visible_map[key] if isinstance(visible_map[key], dict) else {}
            mimetype = (
                info.get("mimetype")
                or mimetypes.guess_type(key)[0]
                or "application/octet-stream"
            )
            file_url = f"{site_url}/records/{rec_id}/files/{quote(key)}?download=1"
            cluster = {
                "url": file_url,
                "format": mimetype,
            }
            if template_type != "ReDIF-Paper" or len(selected_keys) > 1:
                cluster["function"] = key
            clusters.append(cluster)
        return clusters

    def get_keywords(self, obj):
        """Return non-JEL keywords."""
        if self._is_deleted(obj):
            return missing
        keywords, _ = split_subjects_and_jel(
            (obj.get("metadata") or {}).get("subjects")
        )
        return ", ".join(keywords) if keywords else missing

    def get_jel(self, obj):
        """Return JEL classification codes."""
        if self._is_deleted(obj):
            return missing
        _, jel = split_subjects_and_jel((obj.get("metadata") or {}).get("subjects"))
        return ", ".join(jel) if jel else missing

    def get_doi(self, obj):
        """Prefer concept DOI (version-stable), falling back to version DOI."""
        parent_doi = (
            (obj.get("parent") or {}).get("pids", {}).get("doi", {}).get("identifier")
        )
        version_doi = (obj.get("pids") or {}).get("doi", {}).get("identifier")
        return parent_doi or version_doi or missing

    def get_note(self, obj):
        """Build an optional ReDIF Note field."""
        if self._is_deleted(obj):
            return "This item has been withdrawn."
        notes = []
        version = clean_value((obj.get("metadata") or {}).get("version") or "")
        if version:
            if re.match(r"^version\b", version, re.IGNORECASE):
                notes.append(version)
            else:
                notes.append(f"Version: {version}")
        repo = clean_value(
            (obj.get("custom_fields") or {}).get("code:codeRepository") or ""
        )
        if repo:
            notes.append(f"Code repository: {repo}")
        return "; ".join(notes) if notes else missing

    def get_number(self, obj):
        """Return the stable concept record identifier."""
        return self._concept_id(obj) or missing

    def get_handle(self, obj):
        """Return full RePEc handle when archive and series codes are provided."""
        if not self.archive_code or not self.series_code:
            return missing
        concept_id = self._concept_id(obj)
        if not concept_id:
            return missing
        return f"RePEc:{self.archive_code}:{self.series_code}:{concept_id}"

    @post_dump
    def render_redif(self, data, **kwargs):
        """Render the dumped dictionary as a ReDIF 1.0 template string."""
        lines = [format_field("Template-Type", data["template_type"])]

        for author in data.get("authors") or []:
            lines.append(format_field("Author-Name", author["name"]))
            if author.get("given_name"):
                lines.append(format_field("Author-Name-First", author["given_name"]))
            if author.get("family_name"):
                lines.append(format_field("Author-Name-Last", author["family_name"]))
            for aff in author.get("affiliations") or []:
                lines.append(format_field("Author-Workplace-Name", aff))

        if data.get("title"):
            lines.append(format_field("Title", data["title"]))
        if data.get("abstract"):
            lines.append(format_field("Abstract", data["abstract"]))
        if data.get("programming_language"):
            lines.append(
                format_field("Programming-Language", data["programming_language"])
            )
        if data.get("creation_date"):
            lines.append(format_field("Creation-Date", data["creation_date"]))
        if data.get("revision_date"):
            lines.append(format_field("Revision-Date", data["revision_date"]))
        if data.get("language"):
            lines.append(format_field("Language", data["language"]))
        if data.get("publication_status"):
            lines.append(format_field("Publication-Status", data["publication_status"]))

        for file_cluster in data.get("files") or []:
            lines.append(format_field("File-URL", file_cluster["url"]))
            if file_cluster.get("format"):
                lines.append(format_field("File-Format", file_cluster["format"]))
            if file_cluster.get("function"):
                lines.append(format_field("File-Function", file_cluster["function"]))
            if file_cluster.get("restriction"):
                lines.append(
                    format_field("File-Restriction", file_cluster["restriction"])
                )

        if data.get("keywords"):
            lines.append(format_field("Keywords", data["keywords"]))
        if data.get("jel"):
            lines.append(format_field("Classification-JEL", data["jel"]))
        if data.get("doi"):
            lines.append(format_field("DOI", data["doi"]))
        if data.get("note"):
            lines.append(format_field("Note", data["note"]))
        if data.get("number"):
            lines.append(format_field("Number", data["number"]))
        if data.get("handle"):
            lines.append(format_field("Handle", data["handle"]))

        return "\n".join(line for line in lines if line) + "\n"


def _is_pdf(key, info):
    """Return True if a file entry represents a PDF."""
    if isinstance(info, dict):
        if (info.get("mimetype") or "").lower() == "application/pdf":
            return True
        if (info.get("ext") or "").lower().lstrip(".") == "pdf":
            return True
    return key.lower().endswith(".pdf")


class ZenodoReDIFSerializer(MarshmallowSerializer):
    """Zenodo ReDIF serializer for single records and record lists."""

    def __init__(self, **options):
        """Initialize serializer."""
        super().__init__(
            format_serializer_cls=SimpleSerializer,
            object_schema_cls=ZenodoReDIFSchema,
            list_schema_cls=BaseListSchema,
            encoder=self.redif_tostring,
            **options,
        )

    @classmethod
    def redif_tostring(cls, record):
        """Stringify a ReDIF record or list of records."""
        if isinstance(record, dict) and "hits" in record:
            hits = record["hits"].get("hits") or []
            return "\n".join(hits)
        return record
