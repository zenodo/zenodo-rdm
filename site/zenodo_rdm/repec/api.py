# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate and store RePEc ReDIF archives in object storage."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4

from flask import current_app
from invenio_cache import current_cache
from invenio_db import db
from invenio_files_rest.models import Bucket, Location, ObjectVersion
from sqlalchemy import null, text
from sqlalchemy.exc import IntegrityError

from zenodo_rdm.repec.custom_fields import community_repec_to_archive_config
from zenodo_rdm.repec.readers import (
    community_has_live_records,
    get_repec_community,
    iter_repec_communities,
    read_community_records,
)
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
PUBLISHED_FILENAME = ".published.json"


def community_key_prefix(community_slug, archive_code):
    """Return the storage bucket key prefix for a community RePEc archive."""
    return f"communities/{community_slug}/{archive_code}"


def _pg_advisory_lock_key(storage_prefix):
    """Derive a deterministic signed 64-bit PostgreSQL advisory lock key."""
    digest = hashlib.blake2b(
        f"repec-commit:{storage_prefix}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


@contextmanager
def _archive_export_lock(storage_prefix):
    """Acquire a non-blocking cross-process advisory lock for one archive prefix.

    Avoids redundant concurrent scans across CLI and Celery workers. Final
    snapshot publication is additionally serialized and fenced at commit time
    via PostgreSQL ``pg_advisory_xact_lock`` and monotonic ``revision`` checks.
    """
    timeout = current_app.config["REPEC_EXPORT_LOCK_TIMEOUT"]
    raw_key = f"repec:export:lock:{storage_prefix}"
    backend = getattr(current_cache, "cache", None)
    write_client = getattr(backend, "_write_client", None)

    if write_client is not None and hasattr(write_client, "lock"):
        prefix = backend._get_prefix() if hasattr(backend, "_get_prefix") else ""
        lock = write_client.lock(f"{prefix}{raw_key}", timeout=timeout, blocking=False)
        if not lock.acquire(blocking=False):
            raise RuntimeError(
                f"Another RePEc export is already running for '{storage_prefix}'."
            )

        def _assert_redis_lock():
            if not lock.owned():
                raise RuntimeError(
                    f"Lost RePEc export lock ownership for '{storage_prefix}'."
                )
            try:
                lock.extend(timeout, replace_ttl=True)
            except Exception as exc:
                raise RuntimeError(
                    f"Lost RePEc export lock ownership for '{storage_prefix}'."
                ) from exc

        try:
            yield _assert_redis_lock
        finally:
            try:
                lock.release()
            except Exception:
                current_app.logger.warning(
                    "Could not release RePEc export lock for '%s'", storage_prefix
                )
        return

    token = uuid4().hex
    if not current_cache.add(raw_key, token, timeout=timeout):
        raise RuntimeError(
            f"Another RePEc export is already running for '{storage_prefix}'."
        )

    def _assert_cache_lock():
        if current_cache.get(raw_key) != token:
            raise RuntimeError(
                f"Lost RePEc export lock ownership for '{storage_prefix}'."
            )

    try:
        yield _assert_cache_lock
    finally:
        if current_cache.get(raw_key) == token:
            current_cache.delete(raw_key)


def validate_archive_config(
    archive_code, archive_cfg, dataset_series_type_override=None
):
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
        rtypes = _series_resource_types(
            series_cfg, dataset_series_type_override=dataset_series_type_override
        )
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


def _series_resource_types(series_cfg, dataset_series_type_override=None):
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

    if dataset_series_type_override is False:
        dataset_target = None
    elif dataset_series_type_override is not None:
        dataset_target = dataset_series_type_override
    else:
        dataset_target = current_app.config.get("REPEC_DATASET_SERIES_TYPE")

    if dataset_target and series_type == dataset_target:
        rtypes.add("dataset")
    return rtypes


def _get_or_create_bucket():
    """Return the configured RePEc bucket, creating it idempotently on first export."""
    bucket_id = current_app.config["REPEC_BUCKET_UUID"]
    bucket = Bucket.get(bucket_id)
    if bucket:
        return bucket

    current_app.logger.info("Creating RePEc bucket: %s", bucket_id)
    # Pass SQL NULL explicitly so SQLAlchemy does not substitute the instance
    # default quota/max-file-size column defaults on INSERT.
    bucket = Bucket(
        id=bucket_id,
        default_location=Location.get_default().id,
        default_storage_class=current_app.config["FILES_REST_DEFAULT_STORAGE_CLASS"],
        quota_size=null(),
        max_file_size=null(),
    )
    try:
        db.session.add(bucket)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        bucket = Bucket.get(bucket_id)
        if bucket is None:
            raise
    return bucket


def _load_manifest(bucket, key_prefix):
    """Load the persisted manifest under ``key_prefix``, or return empty state."""
    empty = {"version": 1, "revision": 0, "series": {}, "series_meta": {}}
    if bucket is None:
        return empty
    key = f"{key_prefix}/{MANIFEST_FILENAME}"
    ov = ObjectVersion.get(bucket, key)
    if ov is None:
        return empty
    with ov.file.storage().open() as stream:
        data = json.loads(stream.read().decode("utf-8"))
    if not isinstance(data, dict):
        return empty
    data.setdefault("version", 1)
    data.setdefault("revision", 0)
    data.setdefault("series", {})
    data.setdefault("series_meta", {})
    return data


def load_published_metadata(bucket, key_prefix):
    """Load completed-export metadata under ``key_prefix``, or return None."""
    if bucket is None or not key_prefix:
        return None
    ov = ObjectVersion.get(bucket, f"{key_prefix}/{PUBLISHED_FILENAME}")
    if ov is None:
        return None
    with ov.file.storage().open() as stream:
        data = json.loads(stream.read().decode("utf-8"))
    return data if isinstance(data, dict) else None


def get_community_export_status(community_slug, archive_code, opt_in_generation=None):
    """Return completed export summary counts for a community archive, or None."""
    if not community_slug or not archive_code:
        return None
    bucket = Bucket.get(current_app.config["REPEC_BUCKET_UUID"])
    if bucket is None:
        return None
    prefix = community_key_prefix(community_slug, archive_code)
    published = load_published_metadata(bucket, prefix)
    if published is None:
        return None
    if opt_in_generation is not None:
        if not opt_in_generation or (
            published.get("opt_in_generation") != opt_in_generation
        ):
            return None
    files_map = published.get("files") or {}
    arch_blob = files_map.get(f"{archive_code}arch.redif")
    if not arch_blob or ObjectVersion.get(bucket, arch_blob) is None:
        return None
    return {
        "active": int(published.get("active", 0)),
        "withdrawn": int(published.get("withdrawn", 0)),
    }


def _prune_old_versions(bucket, key, commit=True):
    """Remove older ObjectVersions beyond ``REPEC_NUMBER_VERSIONS_TO_KEEP``."""
    keep = current_app.config["REPEC_NUMBER_VERSIONS_TO_KEEP"]
    versions = ObjectVersion.get_versions(bucket=bucket, key=key, desc=True).all()
    stale = versions[keep:]
    if not stale:
        return
    try:
        for old in stale:
            old.remove()
        if commit:
            db.session.commit()
    except Exception:
        if commit:
            db.session.rollback()
        raise


def _write_object_in_tx(bucket, key, payload_bytes, mimetype):
    """Create a new ObjectVersion and prune excess versions inside the open tx.

    Returns ``(changed, created_storage)`` so callers can clean up any
    uncommitted physical file if the surrounding transaction rolls back.
    """
    expected_checksum = f"md5:{hashlib.md5(payload_bytes).hexdigest()}"
    existing = ObjectVersion.get(bucket, key)
    if existing is not None and existing.file.checksum == expected_checksum:
        _prune_old_versions(bucket, key, commit=False)
        return False, None

    version = ObjectVersion.create(
        bucket=bucket,
        key=key,
        mimetype=mimetype,
    )
    version.set_contents(BytesIO(payload_bytes), size=len(payload_bytes))
    created_storage = version.file.storage()
    db.session.add(version)
    db.session.flush()
    _prune_old_versions(bucket, key, commit=False)
    return True, created_storage


def _cleanup_uncommitted_storages(storages):
    """Delete physical files written inside a rolled-back transaction."""
    for storage in storages:
        if storage is None:
            continue
        try:
            storage.delete()
        except Exception:
            current_app.logger.warning(
                "Could not clean up rolled-back RePEc storage file", exc_info=True
            )


def _write_object_if_changed(bucket, key, payload_bytes, mimetype):
    """Store ``payload_bytes`` at ``key`` only if content changed.

    Also enforces version retention on checksum match so any interrupted
    cleanup is repaired idempotently on retry. Returns True if a new
    ObjectVersion was created, False if unchanged.
    """
    created_storage = None
    try:
        changed, created_storage = _write_object_in_tx(
            bucket, key, payload_bytes, mimetype
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        _cleanup_uncommitted_storages([created_storage])
        raise
    return changed


def _stage_blob(bucket, storage_prefix, payload_bytes):
    """Store an immutable content-addressed ReDIF blob and return its key."""
    digest = hashlib.md5(payload_bytes).hexdigest()
    blob_key = f"{storage_prefix}/blobs/{digest}.redif"
    _write_object_if_changed(bucket, blob_key, payload_bytes, REDIF_MIMETYPE)
    return blob_key


def _extract_consistent_revision(manifest, published, storage_prefix):
    """Return the shared revision of ``manifest`` and ``published`` or raise."""
    man_rev = int(manifest.get("revision", 0)) if manifest else 0
    if published is None:
        if man_rev != 0:
            raise RuntimeError(
                f"Inconsistent RePEc state for '{storage_prefix}': "
                f"manifest revision {man_rev} has no matching published snapshot."
            )
        return 0
    pub_rev = int(published.get("revision", 0))
    if man_rev != pub_rev:
        raise RuntimeError(
            f"Inconsistent RePEc state for '{storage_prefix}': "
            f"manifest revision {man_rev} != published revision {pub_rev}."
        )
    return pub_rev


def _read_consistent_state(bucket, storage_prefix):
    """Read ``(manifest, published, revision)`` consistently under a brief xact lock."""
    if bucket is None:
        return _load_manifest(None, storage_prefix), None, 0

    try:
        if db.engine.dialect.name == "postgresql":
            db.session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": _pg_advisory_lock_key(storage_prefix)},
            )
        db.session.expire_all()
        locked_bucket = Bucket.get(bucket.id)
        manifest = _load_manifest(locked_bucket, storage_prefix)
        published = load_published_metadata(locked_bucket, storage_prefix)
        revision = _extract_consistent_revision(manifest, published, storage_prefix)
        db.session.commit()
        return manifest, published, revision
    except Exception:
        db.session.rollback()
        raise


def _sweep_abandoned_blobs_in_tx(bucket, storage_prefix, keep_blobs):
    """Reclaim unreferenced blobs under ``storage_prefix/blobs/`` older than cutoff."""
    blobs_prefix = f"{storage_prefix}/blobs/"
    cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=current_app.config["REPEC_EXPORT_LOCK_TIMEOUT"]
    )
    all_prefix_heads = (
        ObjectVersion.get_by_bucket(bucket)
        .filter(ObjectVersion.key.startswith(blobs_prefix, autoescape=True))
        .all()
    )
    for ov in all_prefix_heads:
        if ov.key not in keep_blobs and ov.updated is not None:
            updated = (
                ov.updated
                if ov.updated.tzinfo is not None
                else ov.updated.replace(tzinfo=timezone.utc)
            )
            if updated < cutoff:
                for version in ObjectVersion.get_versions(
                    bucket=bucket, key=ov.key
                ).all():
                    version.remove()


def _commit_snapshot_atomically(
    bucket_id,
    storage_prefix,
    expected_revision,
    new_manifest,
    published_meta,
):
    """Atomically publish manifest + snapshot pointer with DB-level revision fencing.

    Acquires a transaction-scoped PostgreSQL advisory lock
    (``pg_advisory_xact_lock``, PgBouncer transaction-pool safe), verifies the
    committed manifest and published revisions both equal ``expected_revision``,
    updates both ``.manifest.json`` and ``.published.json`` in one transaction,
    cleans up any newly written physical metadata files if rollback occurs, and
    sweeps aged unreferenced blobs (on both changed and unchanged exports).
    """
    created_storages = []
    try:
        if db.engine.dialect.name == "postgresql":
            db.session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": _pg_advisory_lock_key(storage_prefix)},
            )

        db.session.expire_all()
        bucket = Bucket.get(bucket_id)
        if bucket is None:
            raise RuntimeError(f"RePEc bucket '{bucket_id}' disappeared before commit.")

        current_published = load_published_metadata(bucket, storage_prefix)
        current_manifest = _load_manifest(bucket, storage_prefix)
        current_revision = _extract_consistent_revision(
            current_manifest, current_published, storage_prefix
        )
        if current_revision != expected_revision:
            raise RuntimeError(
                f"Concurrent RePEc export already published revision "
                f"{current_revision} for '{storage_prefix}' "
                f"(expected {expected_revision}); aborting stale commit."
            )

        # Always advance the fencing revision on every completed export
        # (including unchanged scans where files_written == 0) so a newer
        # unchanged export still fences any older paused/expired exporter
        # while sweeping aged unreferenced blobs.
        new_revision = expected_revision + 1
        manifest_payload = {**new_manifest, "revision": new_revision}
        published_payload = {**published_meta, "revision": new_revision}

        _, man_storage = _write_object_in_tx(
            bucket,
            f"{storage_prefix}/{MANIFEST_FILENAME}",
            json.dumps(manifest_payload, sort_keys=True).encode("utf-8"),
            MANIFEST_MIMETYPE,
        )
        if man_storage is not None:
            created_storages.append(man_storage)

        _, pub_storage = _write_object_in_tx(
            bucket,
            f"{storage_prefix}/{PUBLISHED_FILENAME}",
            json.dumps(published_payload, sort_keys=True).encode("utf-8"),
            MANIFEST_MIMETYPE,
        )
        if pub_storage is not None:
            created_storages.append(pub_storage)

        # Keep recently superseded blobs available for in-flight readers until
        # they age past the cutoff; aged unreferenced blobs are swept here.
        new_blobs = set((published_payload.get("files") or {}).values())
        _sweep_abandoned_blobs_in_tx(bucket, storage_prefix, new_blobs)

        db.session.commit()
        return new_revision
    except Exception:
        db.session.rollback()
        _cleanup_uncommitted_storages(created_storages)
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
        hits = read_community_records(slug)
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


def export_archive(
    archive_code,
    archive_cfg,
    bucket=None,
    key_prefix=None,
    archive_base_url=None,
    dataset_series_type_override=None,
    opt_in_generation=None,
):
    """Generate and store the complete ReDIF tree for one archive."""
    validate_archive_config(
        archive_code,
        archive_cfg,
        dataset_series_type_override=dataset_series_type_override,
    )

    site_ui_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org").rstrip(
        "/"
    )
    url_prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    resolved_base_url = (
        archive_base_url.rstrip("/") + "/"
        if archive_base_url
        else f"{site_ui_url}{url_prefix}/{archive_code}/"
    )
    storage_prefix = (key_prefix or archive_code).strip("/")
    max_per_file = current_app.config["REPEC_MAX_TEMPLATES_PER_FILE"]
    max_files = current_app.config["REPEC_MAX_FILES_PER_RECORD"]

    with _archive_export_lock(storage_prefix) as assert_lock:
        existing_bucket = bucket or Bucket.get(current_app.config["REPEC_BUCKET_UUID"])
        prev_manifest, prev_published, expected_revision = _read_consistent_state(
            existing_bucket, storage_prefix
        )
        prev_files_map = dict((prev_published or {}).get("files") or {})

        series_map = archive_cfg["series"]
        communities = {cfg["community"] for cfg in series_map.values()}
        scanned_communities = _scan_communities(communities)

        # Safety guard: refuse to silently mass-withdraw a previously populated series
        # if a community scan returned zero live records unexpectedly while PostgreSQL
        # still contains live public records for that community.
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
                    if community_has_live_records(series_cfg["community"]):
                        raise RuntimeError(
                            f"Community '{series_cfg['community']}' returned 0 live "
                            f"records for RePEc series '{archive_code}:{series_code}' "
                            f"which previously had {len(prev_live)} live item(s); "
                            "aborting export to prevent accidental mass withdrawal."
                        )
                    current_app.logger.info(
                        "Confirmed 0 live public records in DB for community '%s'; "
                        "emitting withdrawn stubs for RePEc:%s:%s.",
                        series_cfg["community"],
                        archive_code,
                        series_code,
                    )

        generated_files = {}
        generated_files[f"{archive_code}arch.redif"] = format_archive_template(
            archive_code, archive_cfg, resolved_base_url
        )

        series_templates = []
        published_series_codes = []
        prev_series_meta = prev_manifest.get("series_meta") or {}
        new_manifest = {"version": 1, "series": {}, "series_meta": {}}
        serialization_failures = []
        total_active = 0
        total_withdrawn = 0

        for series_code in sorted(series_map):
            series_cfg = series_map[series_code]
            published_series_codes.append(series_code)
            series_templates.append(
                format_series_template(
                    archive_code, series_code, archive_cfg, series_cfg
                )
            )
            new_manifest["series_meta"][series_code] = {
                "name": series_cfg["name"],
                "description": series_cfg.get("description") or "",
                "type": series_cfg["type"],
            }

            allowed_rtypes = _series_resource_types(
                series_cfg, dataset_series_type_override=dataset_series_type_override
            )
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
                    serialization_failures.append(f"{series_code}:{cid}")
                    continue

                seen_cids.add(cid)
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
                year = prev_snap.get("year") or _year_bucket(
                    prev_snap.get("creation_date")
                )
                handle = f"RePEc:{archive_code}:{series_code}:{cid}"
                stub_snap = {**prev_snap, "year": year, "withdrawn": True}
                tpl = format_withdrawn_template(
                    series_cfg["type"], handle, cid, stub_snap
                )
                items_by_year[year].append((cid, tpl))
                new_series_manifest[cid] = stub_snap
                total_withdrawn += 1

            series_files = _chunk_series_templates(
                series_code, items_by_year, max_per_file
            )
            for fname, content in series_files.items():
                generated_files[f"{series_code}/{fname}"] = content
            new_manifest["series"][series_code] = new_series_manifest

        # Retire any previously published series removed from configuration
        # without losing their RePEc handles or withdrawal history.
        for retired_code in sorted(prev_manifest.get("series") or {}):
            if retired_code in series_map:
                continue
            prev_series = prev_manifest["series"].get(retired_code) or {}
            if not prev_series:
                continue
            retired_meta = prev_series_meta.get(retired_code) or {
                "name": f"{archive_cfg['name']} ({retired_code})",
                "description": "",
                "type": "ReDIF-Paper",
            }
            published_series_codes.append(retired_code)
            series_templates.append(
                format_series_template(
                    archive_code, retired_code, archive_cfg, retired_meta
                )
            )
            new_manifest["series_meta"][retired_code] = retired_meta
            items_by_year = defaultdict(list)
            retired_manifest = {}
            for cid, prev_snap in prev_series.items():
                year = prev_snap.get("year") or _year_bucket(
                    prev_snap.get("creation_date")
                )
                handle = f"RePEc:{archive_code}:{retired_code}:{cid}"
                stub_snap = {**prev_snap, "year": year, "withdrawn": True}
                tpl = format_withdrawn_template(
                    retired_meta["type"], handle, cid, stub_snap
                )
                items_by_year[year].append((cid, tpl))
                retired_manifest[cid] = stub_snap
                total_withdrawn += 1
            retired_files = _chunk_series_templates(
                retired_code, items_by_year, max_per_file
            )
            for fname, content in retired_files.items():
                generated_files[f"{retired_code}/{fname}"] = content
            new_manifest["series"][retired_code] = retired_manifest

        if serialization_failures:
            raise RuntimeError(
                f"Could not serialize {len(serialization_failures)} record(s) for "
                f"RePEc:{archive_code} ({storage_prefix}); aborting export to preserve "
                "the previous archive state."
            )

        generated_files[f"{archive_code}seri.redif"] = "\n".join(series_templates)

        bucket = existing_bucket or _get_or_create_bucket()
        # Stage all immutable content-addressed blobs first; live crawlers keep
        # reading the previous .published.json snapshot until the single atomic
        # fenced commit flips both .manifest.json and .published.json together.
        staged_files_map = {}
        files_written = 0
        for rel_path, content in sorted(generated_files.items()):
            assert_lock()
            blob_key = _stage_blob(bucket, storage_prefix, content.encode("utf-8"))
            staged_files_map[rel_path] = blob_key
            if prev_files_map.get(rel_path) != blob_key:
                files_written += 1

        published_meta = {
            "version": 1,
            "archive_code": archive_code,
            "opt_in_generation": opt_in_generation or "",
            "series": sorted(published_series_codes),
            "files": staged_files_map,
            "active": total_active,
            "withdrawn": total_withdrawn,
        }
        assert_lock()
        _commit_snapshot_atomically(
            bucket_id=bucket.id,
            storage_prefix=storage_prefix,
            expected_revision=expected_revision,
            new_manifest=new_manifest,
            published_meta=published_meta,
        )

    current_app.logger.info(
        "RePEc:%s (%s) export complete: %d active, %d withdrawn, %d/%d files updated",
        archive_code,
        storage_prefix,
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


def export_community_repec(community_info, bucket=None):
    """Generate and store the ReDIF tree for one self-service opted-in community."""
    site_ui_url = current_app.config.get("SITE_UI_URL", "https://zenodo.org").rstrip(
        "/"
    )
    url_prefix = "/" + current_app.config["REPEC_URL_PREFIX"].strip("/")
    slug = community_info["slug"]
    settings = community_info["settings"]

    archive_code, archive_cfg, dataset_override = community_repec_to_archive_config(
        community_slug=slug,
        community_title=community_info["title"],
        community_description=community_info["description"],
        settings=settings,
        site_ui_url=site_ui_url,
    )
    archive_base_url = f"{site_ui_url}/communities/{slug}{url_prefix}/{archive_code}/"
    return export_archive(
        archive_code=archive_code,
        archive_cfg=archive_cfg,
        bucket=bucket,
        key_prefix=community_key_prefix(slug, archive_code),
        archive_base_url=archive_base_url,
        dataset_series_type_override=dataset_override,
        opt_in_generation=settings.get("opt_in_generation") or "",
    )


def export_repec(archive_code=None, community_slug=None):
    """Export admin-configured ``REPEC_ARCHIVES`` and/or opted-in communities."""
    if archive_code is not None and community_slug is not None:
        raise ValueError("Specify either archive_code or community_slug, not both.")

    archives = current_app.config.get("REPEC_ARCHIVES") or {}
    opt_in_enabled = current_app.config.get("REPEC_COMMUNITY_OPT_IN_ENABLED", True)

    if community_slug is not None:
        if not opt_in_enabled:
            raise ValueError("Community self-service RePEc opt-in is disabled.")
        info = get_repec_community(community_slug)
        if info is None:
            raise ValueError(
                f"Community '{community_slug}' is not opted in or eligible for "
                "RePEc export."
            )
        return {f"community:{community_slug}": export_community_repec(info)}

    if archive_code is not None:
        if archive_code not in archives:
            raise ValueError(
                f"RePEc archive '{archive_code}' is not configured in REPEC_ARCHIVES."
            )
        return {archive_code: export_archive(archive_code, archives[archive_code])}

    summary = {}
    failed = []
    for code in sorted(archives):
        try:
            summary[code] = export_archive(code, archives[code])
        except Exception:
            current_app.logger.exception("Failed to export RePEc archive '%s'", code)
            failed.append(f"archive:{code}")

    if opt_in_enabled:
        for info in iter_repec_communities():
            slug = info["slug"]
            try:
                summary[f"community:{slug}"] = export_community_repec(info)
            except Exception:
                current_app.logger.exception(
                    "Failed to export RePEc archive for community '%s'", slug
                )
                failed.append(f"community:{slug}")

    if failed:
        raise RuntimeError("RePEc export failed for: " + ", ".join(failed))

    if not summary:
        current_app.logger.info(
            "No REPEC_ARCHIVES or opted-in communities found; skipping export."
        )
    return summary
