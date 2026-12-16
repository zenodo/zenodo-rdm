# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate and store RePEc ReDIF archives in object storage."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from io import BytesIO

from flask import current_app
from invenio_db import db
from invenio_files_rest.models import Bucket, Location, ObjectVersion

from zenodo_rdm.repec.readers import read_community_records
from zenodo_rdm.serializers.redif import (
    ZenodoReDIFSchema,
    format_archive_template,
    format_series_template,
    format_withdrawn_template,
)

ARCHIVE_CODE_RE = re.compile(r"^[a-z0-9]{3}$")
SERIES_CODE_RE = re.compile(r"^[a-z0-9]{6}$")
REDIF_MIMETYPE = "text/plain; charset=utf-8"
MANIFEST_MIMETYPE = "application/json"
MANIFEST_FILENAME = ".manifest.json"


def validate_archive_config(archive_code, archive_cfg):
    """Validate a RePEc archive configuration entry."""
    if not isinstance(archive_code, str) or not ARCHIVE_CODE_RE.match(archive_code):
        raise ValueError(
            f"Invalid RePEc archive code '{archive_code}': "
            "expected exactly 3 lowercase alphanumeric characters."
        )
    if not isinstance(archive_cfg, dict):
        raise ValueError(f"Archive '{archive_code}' configuration must be a mapping.")

    for required in ("name", "maintainer_email", "provider_name", "provider_homepage"):
        if not archive_cfg.get(required):
            raise ValueError(
                f"Archive '{archive_code}' is missing required key '{required}'."
            )

    series_map = archive_cfg.get("series")
    if not isinstance(series_map, dict) or not series_map:
        raise ValueError(f"Archive '{archive_code}' must define at least one series.")

    claimed = {}
    for series_code, series_cfg in series_map.items():
        if not isinstance(series_code, str) or not SERIES_CODE_RE.match(series_code):
            raise ValueError(
                f"Invalid RePEc series code '{series_code}' in archive "
                f"'{archive_code}': expected 6 lowercase alphanumeric characters."
            )
        if not isinstance(series_cfg, dict):
            raise ValueError(
                f"Series '{series_code}' in archive '{archive_code}' must be a mapping."
            )
        for required in ("community", "name", "type"):
            if not series_cfg.get(required):
                raise ValueError(
                    f"Series '{series_code}' in archive '{archive_code}' "
                    f"is missing required key '{required}'."
                )
        series_type = series_cfg["type"]
        supported_types = set(current_app.config["REPEC_SUPPORTED_SERIES_TYPES"])
        if series_type not in supported_types:
            raise ValueError(
                f"Series '{series_code}' has unsupported type '{series_type}'; "
                f"expected one of {sorted(supported_types)}."
            )
        rtypes = _series_resource_types(series_cfg)
        community = series_cfg["community"]
        for rtype in rtypes:
            pair = (community, rtype)
            if pair in claimed:
                raise ValueError(
                    f"Resource type '{rtype}' in community '{community}' is "
                    f"claimed by both series '{claimed[pair]}' and '{series_code}' "
                    f"in archive '{archive_code}'."
                )
            claimed[pair] = series_code


def _series_resource_types(series_cfg):
    """Return the set of Zenodo resource_type IDs routed to a series."""
    configured = series_cfg.get("resource_types")
    if configured is not None:
        return set(configured)
    series_type = series_cfg["type"]
    if series_type == "ReDIF-Paper":
        rtypes = set(current_app.config["REPEC_DEFAULT_PAPER_RESOURCE_TYPES"])
    elif series_type == "ReDIF-Software":
        rtypes = set(current_app.config["REPEC_DEFAULT_SOFTWARE_RESOURCE_TYPES"])
    else:
        rtypes = set()

    dataset_target = current_app.config.get("REPEC_DATASET_SERIES_TYPE")
    if dataset_target and series_type == dataset_target:
        rtypes.add("dataset")
    return rtypes


def _get_or_create_bucket():
    """Return the configured RePEc bucket, creating it on first export."""
    bucket_id = current_app.config["REPEC_BUCKET_UUID"]
    bucket = Bucket.get(bucket_id)
    if bucket:
        return bucket

    current_app.logger.info("Creating RePEc bucket: %s", bucket_id)
    bucket = Bucket(
        id=bucket_id,
        default_location=Location.get_default().id,
        default_storage_class=current_app.config["FILES_REST_DEFAULT_STORAGE_CLASS"],
    )
    db.session.add(bucket)
    db.session.commit()
    bucket.quota_size = None
    bucket.max_file_size = None
    db.session.commit()
    return bucket


def _load_manifest(bucket, archive_code):
    """Load the persisted manifest for an archive, or return an empty structure."""
    if bucket is None:
        return {"version": 1, "series": {}}
    key = f"{archive_code}/{MANIFEST_FILENAME}"
    ov = ObjectVersion.get(bucket, key)
    if ov is None:
        return {"version": 1, "series": {}}
    with ov.file.storage().open() as stream:
        data = json.loads(stream.read().decode("utf-8"))
    if not isinstance(data, dict):
        return {"version": 1, "series": {}}
    data.setdefault("version", 1)
    data.setdefault("series", {})
    return data


def _write_object_if_changed(bucket, key, payload_bytes, mimetype):
    """Store ``payload_bytes`` at ``key`` only if content changed.

    Returns True if a new ObjectVersion was created, False if unchanged.
    """
    expected_checksum = f"md5:{hashlib.md5(payload_bytes).hexdigest()}"
    existing = ObjectVersion.get(bucket, key)
    if existing is not None and existing.file.checksum == expected_checksum:
        return False

    try:
        version = ObjectVersion.create(
            bucket=bucket,
            key=key,
            mimetype=mimetype,
        )
        version.set_contents(BytesIO(payload_bytes), size=len(payload_bytes))
        db.session.add(version)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    keep = current_app.config["REPEC_NUMBER_VERSIONS_TO_KEEP"]
    try:
        versions = ObjectVersion.get_versions(bucket=bucket, key=key, desc=True)
        for old in versions[keep:]:
            old.remove()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return True


def _remove_obsolete_keys(bucket, archive_code, valid_keys):
    """Remove stale ``.redif`` files under ``archive_code/`` no longer emitted."""
    prefix = f"{archive_code}/"
    head_versions = ObjectVersion.get_by_bucket(bucket).all()
    obsolete = [
        ov.key
        for ov in head_versions
        if ov.key.startswith(prefix)
        and ov.key.endswith(".redif")
        and ov.key not in valid_keys
    ]
    if not obsolete:
        return
    try:
        for key in obsolete:
            for version in ObjectVersion.get_versions(bucket=bucket, key=key):
                version.remove()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def _concept_id(record):
    """Return the version-stable concept record ID as a string."""
    parent_id = (record.get("parent") or {}).get("id")
    return str(parent_id or record.get("id") or "")


def _is_deleted(record):
    """Return True if a record has been deleted/tombstoned."""
    return bool((record.get("deletion_status") or {}).get("is_deleted", False))


def _is_spam_deleted(record):
    """Return True if a record was deleted as spam."""
    if not _is_deleted(record):
        return False
    reason = ((record.get("tombstone") or {}).get("removal_reason") or {}).get("id")
    return reason == "spam"


def _year_bucket(creation_date):
    """Derive the year filename bucket from a ReDIF creation date."""
    if creation_date and len(creation_date) >= 4 and creation_date[:4].isdigit():
        return creation_date[:4]
    return "undated"


def _sort_key_concept_id(concept_id):
    """Sort numeric Zenodo concept IDs numerically, falling back to lexical order."""
    return (
        (0, int(concept_id), concept_id) if concept_id.isdigit() else (1, 0, concept_id)
    )


def _chunk_series_templates(series_code, items_by_year, max_per_file):
    """Group ``(concept_id, template)`` entries into deterministic ``.redif`` files.

    Returns a dict mapping filename (e.g. ``wpaper_2026.redif``) to UTF-8 text.
    """
    files = {}
    for year in sorted(items_by_year):
        ordered = sorted(
            items_by_year[year], key=lambda item: _sort_key_concept_id(item[0])
        )
        templates = [tpl for _, tpl in ordered]
        if len(templates) <= max_per_file:
            files[f"{series_code}_{year}.redif"] = "\n".join(templates)
        else:
            for idx in range(0, len(templates), max_per_file):
                part = (idx // max_per_file) + 1
                chunk = templates[idx : idx + max_per_file]
                files[f"{series_code}_{year}_{part:03d}.redif"] = "\n".join(chunk)
    return files


def _build_snapshot(schema, record, creation_date, year, withdrawn=False):
    """Build a compact manifest snapshot sufficient for withdrawn ReDIF stubs."""
    if _is_spam_deleted(record):
        return {
            "title": f"Withdrawn record {_concept_id(record)}",
            "authors": [{"name": "Unknown"}],
            "creation_date": creation_date,
            "year": year,
            "doi": None,
            "withdrawn": True,
        }
    authors = [
        {k: v for k, v in a.items() if k in ("name", "given_name", "family_name") and v}
        for a in schema.get_authors(record)
    ]
    title = schema.get_title(record)
    doi = schema.get_doi(record)
    return {
        "title": title if isinstance(title, str) else None,
        "authors": authors,
        "creation_date": creation_date,
        "year": year,
        "doi": doi if isinstance(doi, str) else None,
        "withdrawn": withdrawn,
    }


def _scan_communities(community_slugs):
    """Scan each referenced community once, deduplicating by concept ID."""
    scanned = {}
    for slug in sorted(community_slugs):
        _, hits = read_community_records(slug)
        by_concept = {}
        for record in hits:
            cid = _concept_id(record)
            if not cid:
                continue
            existing = by_concept.get(cid)
            if existing is None:
                by_concept[cid] = record
                continue
            # Prefer a live record over a deleted one, otherwise highest version index.
            existing_deleted = _is_deleted(existing)
            new_deleted = _is_deleted(record)
            if existing_deleted and not new_deleted:
                by_concept[cid] = record
            elif existing_deleted == new_deleted:
                old_idx = (existing.get("versions") or {}).get("index") or 0
                new_idx = (record.get("versions") or {}).get("index") or 0
                if new_idx >= old_idx:
                    by_concept[cid] = record
        scanned[slug] = by_concept
    return scanned


def export_archive(archive_code, archive_cfg, bucket=None):
    """Generate and store the complete ReDIF tree for one configured archive."""
    validate_archive_config(archive_code, archive_cfg)

    site_ui_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org").rstrip(
        "/"
    )
    url_prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    archive_base_url = f"{site_ui_url}{url_prefix}/{archive_code}/"
    max_per_file = current_app.config["REPEC_MAX_TEMPLATES_PER_FILE"]
    max_files = current_app.config["REPEC_MAX_FILES_PER_RECORD"]

    existing_bucket = bucket or Bucket.get(current_app.config["REPEC_BUCKET_UUID"])
    prev_manifest = _load_manifest(existing_bucket, archive_code)

    series_map = archive_cfg["series"]
    communities = {cfg["community"] for cfg in series_map.values()}
    scanned_communities = _scan_communities(communities)

    # Safety guard: refuse to silently mass-withdraw a previously populated series
    # if a community scan returned zero live records unexpectedly.
    allow_empty = bool(archive_cfg.get("allow_empty", False))
    for series_code, series_cfg in series_map.items():
        prev_series = prev_manifest.get("series", {}).get(series_code) or {}
        prev_live = [
            cid for cid, snap in prev_series.items() if not snap.get("withdrawn")
        ]
        if prev_live and not allow_empty and not series_cfg.get("allow_empty"):
            community_records = scanned_communities[series_cfg["community"]]
            live_count = sum(
                1 for rec in community_records.values() if not _is_deleted(rec)
            )
            if live_count == 0:
                raise RuntimeError(
                    f"Community '{series_cfg['community']}' returned 0 live records "
                    f"for RePEc series '{archive_code}:{series_code}' which previously "
                    f"had {len(prev_live)} live item(s); aborting export to prevent "
                    "accidental mass withdrawal."
                )

    generated_files = {}
    generated_files[f"{archive_code}/{archive_code}arch.redif"] = (
        format_archive_template(archive_code, archive_cfg, archive_base_url)
    )

    series_templates = []
    new_manifest = {"version": 1, "series": {}}
    total_active = 0
    total_withdrawn = 0

    for series_code in sorted(series_map):
        series_cfg = series_map[series_code]
        series_templates.append(
            format_series_template(archive_code, series_code, archive_cfg, series_cfg)
        )

        allowed_rtypes = _series_resource_types(series_cfg)
        prev_series = prev_manifest.get("series", {}).get(series_code) or {}
        community_records = scanned_communities[series_cfg["community"]]

        items_by_year = defaultdict(list)
        new_series_manifest = {}
        seen_cids = set()

        for cid, record in community_records.items():
            if _is_deleted(record):
                if cid not in prev_series:
                    continue
                seen_cids.add(cid)
                prev_snap = prev_series[cid]
                year = prev_snap.get("year") or _year_bucket(
                    prev_snap.get("creation_date")
                )
                handle = f"RePEc:{archive_code}:{series_code}:{cid}"
                if _is_spam_deleted(record):
                    stub_snap = {
                        "title": f"Withdrawn record {cid}",
                        "authors": [{"name": "Unknown"}],
                        "creation_date": prev_snap.get("creation_date"),
                        "year": year,
                        "doi": None,
                        "withdrawn": True,
                    }
                else:
                    stub_snap = {**prev_snap, "year": year, "withdrawn": True}
                tpl = format_withdrawn_template(
                    series_cfg["type"], handle, cid, stub_snap
                )
                items_by_year[year].append((cid, tpl))
                new_series_manifest[cid] = stub_snap
                total_withdrawn += 1
                continue

            rtype = ((record.get("metadata") or {}).get("resource_type") or {}).get(
                "id"
            )
            if rtype not in allowed_rtypes:
                continue

            seen_cids.add(cid)
            prev_snap = prev_series.get(cid)
            version_index = (record.get("versions") or {}).get("index") or 1
            creation_override = None
            if prev_snap and prev_snap.get("creation_date") and version_index > 1:
                creation_override = prev_snap["creation_date"]

            schema = ZenodoReDIFSchema(
                archive_code=archive_code,
                series_code=series_code,
                template_type=series_cfg["type"],
                site_url=site_ui_url,
                max_files=max_files,
                creation_date_override=creation_override,
            )
            try:
                tpl = schema.dump(record)
            except Exception:
                current_app.logger.exception(
                    "Could not serialize record %s for RePEc:%s:%s",
                    record.get("id"),
                    archive_code,
                    series_code,
                )
                continue

            creation_date = schema.get_creation_date(record)
            creation_date_str = (
                creation_date if isinstance(creation_date, str) else None
            )
            year = (
                prev_snap.get("year")
                if prev_snap and prev_snap.get("year")
                else _year_bucket(creation_date_str)
            )
            items_by_year[year].append((cid, tpl))
            new_series_manifest[cid] = _build_snapshot(
                schema, record, creation_date_str, year, withdrawn=False
            )
            total_active += 1

        # Records previously published in this series that disappeared from the
        # community (e.g. removed from community or changed type) become withdrawn stubs.
        for cid, prev_snap in prev_series.items():
            if cid in seen_cids:
                continue
            year = prev_snap.get("year") or _year_bucket(prev_snap.get("creation_date"))
            handle = f"RePEc:{archive_code}:{series_code}:{cid}"
            stub_snap = {**prev_snap, "year": year, "withdrawn": True}
            tpl = format_withdrawn_template(series_cfg["type"], handle, cid, stub_snap)
            items_by_year[year].append((cid, tpl))
            new_series_manifest[cid] = stub_snap
            total_withdrawn += 1

        series_files = _chunk_series_templates(series_code, items_by_year, max_per_file)
        for fname, content in series_files.items():
            generated_files[f"{archive_code}/{series_code}/{fname}"] = content
        new_manifest["series"][series_code] = new_series_manifest

    generated_files[f"{archive_code}/{archive_code}seri.redif"] = "\n".join(
        series_templates
    )

    bucket = existing_bucket or _get_or_create_bucket()
    files_written = 0
    for key, content in sorted(generated_files.items()):
        if _write_object_if_changed(
            bucket, key, content.encode("utf-8"), REDIF_MIMETYPE
        ):
            files_written += 1

    _remove_obsolete_keys(bucket, archive_code, set(generated_files))

    manifest_bytes = json.dumps(new_manifest, sort_keys=True).encode("utf-8")
    _write_object_if_changed(
        bucket, f"{archive_code}/{MANIFEST_FILENAME}", manifest_bytes, MANIFEST_MIMETYPE
    )

    current_app.logger.info(
        "RePEc:%s export complete: %d active, %d withdrawn, %d/%d files updated",
        archive_code,
        total_active,
        total_withdrawn,
        files_written,
        len(generated_files),
    )

    return {
        "records": total_active,
        "withdrawn": total_withdrawn,
        "files_total": len(generated_files),
        "files_written": files_written,
    }


def export_repec(archive_code=None):
    """Export one specific archive or all configured ``REPEC_ARCHIVES``."""
    archives = current_app.config.get("REPEC_ARCHIVES") or {}
    if not archives:
        current_app.logger.info("No REPEC_ARCHIVES configured; skipping export.")
        return {}

    if archive_code is not None:
        if archive_code not in archives:
            raise ValueError(
                f"RePEc archive '{archive_code}' is not configured in REPEC_ARCHIVES."
            )
        targets = {archive_code: archives[archive_code]}
    else:
        targets = archives

    summary = {}
    for code in sorted(targets):
        summary[code] = export_archive(code, targets[code])
    return summary
