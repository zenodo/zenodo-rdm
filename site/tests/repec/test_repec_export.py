# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests for ZenodoRDM RePEc archive export and HTTP views."""

import re
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from invenio_access.permissions import system_identity
from invenio_db import db
from invenio_files_rest.models import Bucket, ObjectVersion
from invenio_rdm_records.proxies import current_rdm_records_service as records_service

from zenodo_rdm.repec.api import (
    _archive_export_lock,
    _commit_snapshot_atomically,
    _extract_consistent_revision,
    _stage_blob,
    _write_object_if_changed,
    export_repec,
    load_published_metadata,
    validate_archive_config,
)
from zenodo_rdm.repec.cli import repec as repec_cli
from zenodo_rdm.repec.jobs import ExportRePEc
from zenodo_rdm.repec.readers import community_has_live_records
from zenodo_rdm.repec.views import _serve_published_file

_HREF_RE = re.compile(r'<a\s+href="([^"]+)"')
_ATTR_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:\s+\S")


def parse_redif_templates(text):
    """Parse ReDIF text into lists of ``(key, value)`` pairs with syntax validation."""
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


def _archive_config(community_slug, **overrides):
    """Build a valid multi-series REPEC_ARCHIVES entry for testing."""
    cfg = {
        "name": "Zenodo Economics",
        "description": "Economics papers, software, and data on Zenodo.",
        "maintainer_name": "Economics Maintainer",
        "maintainer_email": "econ-repec@example.org",
        "provider_name": "Zenodo",
        "provider_homepage": f"https://zenodo.org/communities/{community_slug}",
        "series": {
            "wpaper": {
                "community": community_slug,
                "name": "Zenodo Economics Working Papers",
                "description": "Working papers and preprints in economics.",
                "type": "ReDIF-Paper",
            },
            "esoftw": {
                "community": community_slug,
                "name": "Zenodo Economics Software and Replication Materials",
                "description": "Code and datasets in economics.",
                "type": "ReDIF-Software",
            },
        },
    }
    cfg.update(overrides)
    return {"znd": cfg}


def _publish_with_file(
    minimal_record,
    community,
    title,
    rtype,
    pub_date,
    filename,
    content,
    extra_metadata=None,
):
    """Create, upload a file to, publish, and attach a record to a community."""
    md = dict(
        minimal_record["metadata"],
        title=title,
        resource_type={"id": rtype},
        publication_date=pub_date,
        description="<p>Empirical analysis of monetary policy transmission.</p>",
    )
    if extra_metadata:
        md.update(extra_metadata)
    data = dict(
        minimal_record,
        access={"record": "public", "files": "public"},
        files={"enabled": True},
        metadata=md,
    )
    draft = records_service.create(system_identity, data)
    records_service.draft_files.init_files(
        system_identity, draft.id, data=[{"key": filename}]
    )
    records_service.draft_files.set_file_content(
        system_identity, draft.id, filename, BytesIO(content)
    )
    records_service.draft_files.commit_file(system_identity, draft.id, filename)
    item = records_service.publish(system_identity, draft.id)

    if community is not None:
        record = item._record
        record.parent.communities.add(community._record, default=True)
        record.parent.commit()
        record.commit()
        db.session.commit()
    records_service.indexer.index(item._record, arguments={"refresh": True})
    return item


def test_validate_archive_config_rejects_invalid_entries(running_app):
    """Archive and series config validation enforces RePEc syntax and uniqueness."""
    valid = _archive_config("blr")["znd"]
    validate_archive_config("znd", valid)

    with pytest.raises(ValueError, match="archive code"):
        validate_archive_config("too_long", valid)

    bad_series = dict(valid, series={"short": valid["series"]["wpaper"]})
    with pytest.raises(ValueError, match="series code"):
        validate_archive_config("znd", bad_series)

    bad_type = dict(
        valid,
        series={
            "wpaper": dict(valid["series"]["wpaper"], type="ReDIF-Article"),
        },
    )
    with pytest.raises(ValueError, match="unsupported type"):
        validate_archive_config("znd", bad_type)

    overlapping = dict(
        valid,
        series={
            "paper1": dict(valid["series"]["wpaper"], resource_types=["publication"]),
            "paper2": dict(valid["series"]["wpaper"], resource_types=["publication"]),
        },
    )
    with pytest.raises(ValueError, match="claimed by both series"):
        validate_archive_config("znd", overlapping)


def test_repec_export_and_crawler_walk(
    running_app,
    client,
    community,
    minimal_record,
    set_app_config_fn_scoped,
):
    """End-to-end export populates ReDIF tree and serves RePEc-crawlable HTTP views."""
    bucket_id = uuid4()
    set_app_config_fn_scoped(
        {
            "REPEC_BUCKET_UUID": bucket_id,
            "REPEC_ARCHIVES": _archive_config(community.data["slug"]),
            "SITE_UI_URL": "https://zenodo.org",
        }
    )

    # Unexported archive returns 404.
    assert client.get("/RePEc/").status_code == 404
    assert client.get("/RePEc/znd/").status_code == 404

    paper = _publish_with_file(
        minimal_record,
        community,
        title="Inflation Dynamics Under Sticky Prices",
        rtype="publication",
        pub_date="2025-04-10",
        filename="sticky_prices.pdf",
        content=b"%PDF-1.4 fake paper",
        extra_metadata={
            "subjects": [
                {"subject": "Inflation"},
                {"subject": "JEL: E31, E52"},
            ],
            "languages": [{"id": "eng"}],
        },
    )
    software = _publish_with_file(
        minimal_record,
        community,
        title="macro-toolbox",
        rtype="software",
        pub_date="2026-01-15",
        filename="solve_dsge.py",
        content=b"print('dsge')\n",
    )
    dataset = _publish_with_file(
        minimal_record,
        community,
        title="Quarterly Macro Panel",
        rtype="dataset",
        pub_date="2026-02-01",
        filename="panel.csv",
        content=b"year,gdp\n2025,100\n",
    )
    # Out-of-scope resource type in the same community: should not be exported.
    presentation = _publish_with_file(
        minimal_record,
        community,
        title="Conference Slides",
        rtype="presentation",
        pub_date="2026-03-01",
        filename="slides.pdf",
        content=b"%PDF-1.4 slides",
    )
    # Record outside the community: must never leak.
    outside = _publish_with_file(
        minimal_record,
        None,
        title="Unrelated Working Paper",
        rtype="publication",
        pub_date="2025-05-01",
        filename="outside.pdf",
        content=b"%PDF-1.4 outside",
    )

    summary = export_repec()
    assert summary["znd"]["records"] == 3
    assert summary["znd"]["withdrawn"] == 0
    assert summary["znd"]["files_written"] == 4  # arch, seri, wpaper_2025, esoftw_2026

    # Newly created RePEc bucket stays unlimited (SQL NULL, not instance defaults).
    created_bucket = Bucket.get(bucket_id)
    db.session.refresh(created_bucket)
    assert created_bucket.quota_size is None
    assert created_bucket.max_file_size is None

    # Second run with no changes must be a no-op (preserving ETag / Last-Modified).
    summary2 = export_repec()
    assert summary2["znd"]["files_written"] == 0

    # Walk the live HTTP directory tree exactly like a RePEc crawler.
    res_root = client.get("/RePEc/")
    assert res_root.status_code == 200
    assert "text/html" in res_root.content_type
    assert _HREF_RE.findall(res_root.get_data(as_text=True)) == ["znd/"]

    res_arch_dir = client.get("/RePEc/znd/")
    assert res_arch_dir.status_code == 200
    arch_links = _HREF_RE.findall(res_arch_dir.get_data(as_text=True))
    assert arch_links == ["zndarch.redif", "zndseri.redif", "esoftw/", "wpaper/"]
    assert ".manifest.json" not in arch_links

    # Verify archive and series templates.
    res_arch_file = client.get("/RePEc/znd/zndarch.redif")
    assert res_arch_file.status_code == 200
    assert res_arch_file.content_type.startswith("text/plain")
    arch_kv = dict(parse_redif_templates(res_arch_file.get_data(as_text=True))[0])
    assert arch_kv["Handle"] == "RePEc:znd"
    assert arch_kv["URL"] == "https://zenodo.org/RePEc/znd/"

    res_seri_file = client.get("/RePEc/znd/zndseri.redif")
    assert res_seri_file.status_code == 200
    seri_templates = parse_redif_templates(res_seri_file.get_data(as_text=True))
    seri_handles = {dict(t)["Handle"]: dict(t)["Type"] for t in seri_templates}
    assert seri_handles == {
        "RePEc:znd:wpaper": "ReDIF-Paper",
        "RePEc:znd:esoftw": "ReDIF-Software",
    }

    # Verify paper series listing and contents.
    res_wp_dir = client.get("/RePEc/znd/wpaper/")
    assert res_wp_dir.status_code == 200
    wp_files = _HREF_RE.findall(res_wp_dir.get_data(as_text=True))
    assert wp_files == ["wpaper_2025.redif"]

    res_wp = client.get("/RePEc/znd/wpaper/wpaper_2025.redif")
    assert res_wp.status_code == 200
    assert res_wp.headers.get("ETag")
    assert res_wp.headers.get("Last-Modified")
    wp_templates = parse_redif_templates(res_wp.get_data(as_text=True))
    assert len(wp_templates) == 1
    wp_kv = dict(wp_templates[0])
    paper_cid = paper._record.parent.pid.pid_value
    assert wp_kv["Handle"] == f"RePEc:znd:wpaper:{paper_cid}"
    assert wp_kv["DOI"] == f"10.5281/zenodo.{paper_cid}"
    assert wp_kv["Classification-JEL"] == "E31, E52"
    assert wp_kv["File-URL"] == (
        f"https://zenodo.org/records/{paper.id}/files/sticky_prices.pdf?download=1"
    )
    assert presentation._record.parent.pid.pid_value not in res_wp.get_data(
        as_text=True
    )
    assert outside._record.parent.pid.pid_value not in res_wp.get_data(as_text=True)

    # Verify software + dataset series listing and contents.
    res_sw_dir = client.get("/RePEc/znd/esoftw/")
    assert res_sw_dir.status_code == 200
    assert _HREF_RE.findall(res_sw_dir.get_data(as_text=True)) == ["esoftw_2026.redif"]
    res_sw = client.get("/RePEc/znd/esoftw/esoftw_2026.redif")
    sw_templates = parse_redif_templates(res_sw.get_data(as_text=True))
    sw_by_handle = {dict(t)["Handle"]: dict(t) for t in sw_templates}
    sw_cid = software._record.parent.pid.pid_value
    ds_cid = dataset._record.parent.pid.pid_value
    assert f"RePEc:znd:esoftw:{sw_cid}" in sw_by_handle
    assert f"RePEc:znd:esoftw:{ds_cid}" in sw_by_handle
    assert (
        sw_by_handle[f"RePEc:znd:esoftw:{sw_cid}"]["Programming-Language"] == "python"
    )

    # HEAD and conditional GET (ETag -> 304 Not Modified).
    etag = res_wp.headers["ETag"]
    res_head = client.head("/RePEc/znd/wpaper/wpaper_2025.redif")
    assert res_head.status_code == 200
    assert res_head.data == b""
    assert res_head.headers["ETag"] == etag
    assert int(res_head.headers["Content-Length"]) == len(res_wp.data)

    res_304 = client.get(
        "/RePEc/znd/wpaper/wpaper_2025.redif", headers={"If-None-Match": etag}
    )
    assert res_304.status_code == 304

    # Security checks: internal metadata, unknown archives/series, and bad names 404.
    assert client.get("/RePEc/znd/.manifest.json").status_code == 404
    assert client.get("/RePEc/znd/.published.json").status_code == 404
    assert client.get("/RePEc/znd/other.redif").status_code == 404
    assert client.get("/RePEc/zzz/").status_code == 404
    assert client.get("/RePEc/znd/nosuch/").status_code == 404
    assert client.get("/RePEc/znd/wpaper/not_redif.txt").status_code == 404

    # Single-record REST API content negotiation via Accept: application/x-redif.
    res_api = client.get(
        f"/api/records/{paper.id}", headers={"Accept": "application/x-redif"}
    )
    assert res_api.status_code == 200
    api_kv = dict(parse_redif_templates(res_api.get_data(as_text=True))[0])
    assert api_kv["Title"] == "Inflation Dynamics Under Sticky Prices"
    assert api_kv["DOI"] == f"10.5281/zenodo.{paper_cid}"


def test_repec_versioning_withdrawal_chunking_and_safety_guard(
    running_app,
    app,
    client,
    community,
    minimal_record,
    monkeypatch,
    cli_runner,
    mocker,
):
    """Multi-version stability, withdrawals, chunking, safety guard, and CLI/Job."""
    bucket_id = uuid4()
    monkeypatch.setitem(app.config, "REPEC_BUCKET_UUID", bucket_id)
    monkeypatch.setitem(
        app.config, "REPEC_ARCHIVES", _archive_config(community.data["slug"])
    )
    monkeypatch.setitem(app.config, "REPEC_MAX_TEMPLATES_PER_FILE", 2)
    monkeypatch.setitem(app.config, "SITE_UI_URL", "https://zenodo.org")

    p1 = _publish_with_file(
        minimal_record,
        community,
        title="Paper One",
        rtype="publication",
        pub_date="2025-01-10",
        filename="paper1.pdf",
        content=b"%PDF-1.4 v1",
    )
    p2 = _publish_with_file(
        minimal_record,
        community,
        title="Paper Two",
        rtype="publication",
        pub_date="2025-02-10",
        filename="paper2.pdf",
        content=b"%PDF-1.4 p2",
    )
    p3 = _publish_with_file(
        minimal_record,
        community,
        title="Paper Three",
        rtype="publication",
        pub_date="2025-03-10",
        filename="paper3.pdf",
        content=b"%PDF-1.4 p3",
    )

    # Export via CLI command; 3 papers in 2025 with max_per_file=2 -> 2 chunk files.
    cli_res = cli_runner(repec_cli, None, "export", "--archive", "znd")
    assert cli_res.exit_code == 0, cli_res.output
    assert "Exported RePEc:znd: 3 active, 0 withdrawn" in cli_res.output

    wp_dir_links = _HREF_RE.findall(
        client.get("/RePEc/znd/wpaper/").get_data(as_text=True)
    )
    assert wp_dir_links == ["wpaper_2025_001.redif", "wpaper_2025_002.redif"]

    # Create and publish v2 of Paper One: handle must remain identical, with Revision-Date.
    p1_cid = p1._record.parent.pid.pid_value
    v2_draft = records_service.new_version(system_identity, p1.id)
    v2_data = v2_draft.to_dict()
    v2_data["metadata"]["title"] = "Paper One (Revised)"
    v2_data["metadata"]["publication_date"] = "2026-06-01"
    records_service.update_draft(system_identity, v2_draft.id, v2_data)
    records_service.draft_files.init_files(
        system_identity, v2_draft.id, data=[{"key": "paper1_v2.pdf"}]
    )
    records_service.draft_files.set_file_content(
        system_identity, v2_draft.id, "paper1_v2.pdf", BytesIO(b"%PDF-1.4 v2")
    )
    records_service.draft_files.commit_file(
        system_identity, v2_draft.id, "paper1_v2.pdf"
    )
    p1_v2 = records_service.publish(system_identity, v2_draft.id)
    records_service.indexer.index(p1_v2._record, arguments={"refresh": True})
    records_service.indexer.refresh()

    # Withdraw Paper Two by removing it from the community.
    p2_cid = p2._record.parent.pid.pid_value
    p2_rec = records_service.record_cls.pid.resolve(p2.id)
    p2_rec.parent.communities.remove(community._record)
    p2_rec.parent.commit()
    p2_rec.commit()
    db.session.commit()
    records_service.indexer.index(p2_rec, arguments={"refresh": True})

    # Withdraw Paper Three via record deletion (tombstone).
    p3_cid = p3._record.parent.pid.pid_value
    records_service.delete_record(
        system_identity,
        p3.id,
        {"note": "Withdrawn by author", "is_visible": True},
    )
    p3_deleted = records_service.record_cls.pid.resolve(p3.id)
    records_service.indexer.index(p3_deleted, arguments={"refresh": True})

    summary = export_repec("znd")
    assert summary["znd"]["records"] == 1
    assert summary["znd"]["withdrawn"] == 2

    all_templates = []
    for fname in _HREF_RE.findall(
        client.get("/RePEc/znd/wpaper/").get_data(as_text=True)
    ):
        body = client.get(f"/RePEc/znd/wpaper/{fname}").get_data(as_text=True)
        all_templates.extend(parse_redif_templates(body))
    by_handle = {dict(t)["Handle"]: dict(t) for t in all_templates}

    # Paper One kept its original concept handle & Creation-Date, gained Revision-Date & v2 PDF.
    p1_kv = by_handle[f"RePEc:znd:wpaper:{p1_cid}"]
    assert p1_kv["Title"] == "Paper One (Revised)"
    assert p1_kv["Creation-Date"] == "2025-01-10"
    assert p1_kv["Revision-Date"] == "2026-06-01"
    assert p1_kv["DOI"] == f"10.5281/zenodo.{p1_cid}"
    assert f"/records/{p1_v2.id}/files/paper1_v2.pdf?download=1" in p1_kv["File-URL"]

    # Both removed-from-community and deleted records stay as withdrawn stubs without File-URL.
    for withdrawn_cid in (p2_cid, p3_cid):
        w_kv = by_handle[f"RePEc:znd:wpaper:{withdrawn_cid}"]
        assert w_kv["Note"] == "This item has been withdrawn."
        assert "File-URL" not in w_kv

    # Concurrent export lock prevents overlapping runs for the same archive.
    with _archive_export_lock("znd") as assert_lock:
        assert_lock()
        with pytest.raises(RuntimeError, match="already running"):
            export_repec("znd")

    # Simultaneous --archive and --community selectors are rejected.
    with pytest.raises(ValueError, match="not both"):
        export_repec(archive_code="znd", community_slug=community.data["slug"])

    # Version retention is repaired on checksum match without creating a new version.
    bucket = Bucket.get(bucket_id)
    key = "znd/retention_test.redif"
    for payload in (b"v1\n", b"v2\n", b"v3\n"):
        ov = ObjectVersion.create(bucket=bucket, key=key, mimetype="text/plain")
        ov.set_contents(BytesIO(payload), size=len(payload))
        db.session.add(ov)
    db.session.commit()
    assert len(ObjectVersion.get_versions(bucket=bucket, key=key).all()) == 3
    assert _write_object_if_changed(bucket, key, b"v3\n", "text/plain") is False
    assert len(ObjectVersion.get_versions(bucket=bucket, key=key).all()) == 2

    # Serialization failure aborts before ANY writes so prior archive stays intact.
    write_spy = mocker.spy(
        __import__("zenodo_rdm.repec.api", fromlist=["_write_object_if_changed"]),
        "_write_object_if_changed",
    )
    mocker.patch(
        "zenodo_rdm.repec.api.ZenodoReDIFSchema.dump",
        side_effect=ValueError("boom"),
    )
    with pytest.raises(RuntimeError, match="Could not serialize 1 record"):
        export_repec("znd")
    assert write_spy.call_count == 0
    mocker.stopall()

    # Safety guard: unexpected empty community scan aborts instead of mass-withdrawing
    # when PostgreSQL still contains live public records for that community.
    mocker.patch(
        "zenodo_rdm.repec.api.read_community_records",
        return_value=iter([]),
    )
    with pytest.raises(RuntimeError, match="accidental mass withdrawal"):
        export_repec("znd")
    mocker.stopall()

    # Batch export continues running independent archives after one fails, then raises.
    bad_and_good = {
        "aaa": dict(
            _archive_config("nonexistent-community-slug")["znd"],
        ),
        "znd": _archive_config(community.data["slug"])["znd"],
    }
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", bad_and_good)
    export_spy = mocker.spy(
        __import__("zenodo_rdm.repec.api", fromlist=["export_archive"]),
        "export_archive",
    )
    with pytest.raises(RuntimeError, match="archive:aaa"):
        export_repec()
    called_codes = [call.args[0] for call in export_spy.call_args_list]
    assert called_codes == ["aaa", "znd"]

    # Bucket still serves the previous valid export untouched.
    bucket = Bucket.get(bucket_id)
    published = load_published_metadata(bucket, "znd")
    assert published is not None
    assert "zndarch.redif" in published["files"]
    assert client.get("/RePEc/znd/zndarch.redif").status_code == 200

    # JobType argument builder returns expected signature.
    assert ExportRePEc.build_task_arguments(None, archive_code="znd") == {
        "archive_code": "znd",
        "community_slug": None,
    }


def test_repec_configurable_dataset_series_type(
    running_app,
    app,
    client,
    community,
    minimal_record,
    monkeypatch,
):
    """REPEC_DATASET_SERIES_TYPE controls dataset routing and future ReDIF types."""
    slug = community.data["slug"]
    dataset = _publish_with_file(
        minimal_record,
        community,
        title="Historical Inflation Panel",
        rtype="dataset",
        pub_date="2026-04-01",
        filename="inflation.csv",
        content=b"year,cpi\n2025,101.2\n",
    )
    ds_cid = dataset._record.parent.pid.pid_value

    # Excluding datasets by default (REPEC_DATASET_SERIES_TYPE = None).
    monkeypatch.setitem(app.config, "REPEC_BUCKET_UUID", uuid4())
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", _archive_config(slug))
    monkeypatch.setitem(app.config, "REPEC_DATASET_SERIES_TYPE", None)
    monkeypatch.setitem(app.config, "SITE_UI_URL", "https://zenodo.org")
    summary_excluded = export_repec("znd")
    assert summary_excluded["znd"]["records"] == 0

    # Routing datasets to a future dedicated ReDIF-Dataset series type.
    future_archives = _archive_config(slug)
    future_archives["znd"]["series"]["edatas"] = {
        "community": slug,
        "name": "Zenodo Economics Datasets",
        "description": "Economic research datasets archived on Zenodo.",
        "type": "ReDIF-Dataset",
    }
    monkeypatch.setitem(app.config, "REPEC_BUCKET_UUID", uuid4())
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", future_archives)
    monkeypatch.setitem(
        app.config,
        "REPEC_SUPPORTED_SERIES_TYPES",
        ("ReDIF-Paper", "ReDIF-Software", "ReDIF-Dataset"),
    )
    monkeypatch.setitem(app.config, "REPEC_DATASET_SERIES_TYPE", "ReDIF-Dataset")
    summary_future = export_repec("znd")
    assert summary_future["znd"]["records"] == 1

    res_ds = client.get("/RePEc/znd/edatas/edatas_2026.redif")
    assert res_ds.status_code == 200
    ds_kv = dict(parse_redif_templates(res_ds.get_data(as_text=True))[0])
    assert ds_kv["Template-Type"] == "ReDIF-Dataset 1.0"
    assert ds_kv["Handle"] == f"RePEc:znd:edatas:{ds_cid}"
    assert ds_kv["File-Function"] == "inflation.csv"
    # Software series did not receive the dataset.
    assert (
        _HREF_RE.findall(client.get("/RePEc/znd/esoftw/").get_data(as_text=True)) == []
    )


def test_repec_atomic_snapshot_fencing_and_latest_version_guard(
    running_app,
    app,
    client,
    community,
    minimal_record,
    monkeypatch,
    mocker,
):
    """Atomic snapshot switching, DB-level revision fencing, and latest-version guard."""
    slug = community.data["slug"]
    bucket_id = uuid4()
    monkeypatch.setitem(app.config, "REPEC_BUCKET_UUID", bucket_id)
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", _archive_config(slug))
    monkeypatch.setitem(app.config, "REPEC_MAX_TEMPLATES_PER_FILE", 2)
    monkeypatch.setitem(app.config, "SITE_UI_URL", "https://zenodo.org")

    p1 = _publish_with_file(
        minimal_record,
        community,
        title="Snapshot Paper One",
        rtype="publication",
        pub_date="2025-01-10",
        filename="s1.pdf",
        content=b"%PDF-1.4 s1",
    )
    p2 = _publish_with_file(
        minimal_record,
        community,
        title="Snapshot Paper Two",
        rtype="publication",
        pub_date="2025-02-10",
        filename="s2.pdf",
        content=b"%PDF-1.4 s2",
    )

    # Initial export fits into a single wpaper_2025.redif file (revision 1).
    export_repec("znd")
    assert _HREF_RE.findall(
        client.get("/RePEc/znd/wpaper/").get_data(as_text=True)
    ) == ["wpaper_2025.redif"]
    prev_seri = client.get("/RePEc/znd/zndseri.redif").get_data(as_text=True)

    # Adding a 3rd paper forces chunking (wpaper_2025_001/002). Simulate failure
    # right after all blobs (including zndseri.redif & new chunks) are staged.
    p3 = _publish_with_file(
        minimal_record,
        community,
        title="Snapshot Paper Three",
        rtype="publication",
        pub_date="2025-03-10",
        filename="s3.pdf",
        content=b"%PDF-1.4 s3",
    )
    mocker.patch(
        "zenodo_rdm.repec.api._commit_snapshot_atomically",
        side_effect=RuntimeError("commit failure after blob staging"),
    )
    with pytest.raises(RuntimeError, match="commit failure"):
        export_repec("znd")
    mocker.stopall()

    # Crawlers still see ONLY the completed revision-1 snapshot (no duplicate chunks).
    assert _HREF_RE.findall(
        client.get("/RePEc/znd/wpaper/").get_data(as_text=True)
    ) == ["wpaper_2025.redif"]
    assert client.get("/RePEc/znd/wpaper/wpaper_2025_001.redif").status_code == 404
    assert client.get("/RePEc/znd/zndseri.redif").get_data(as_text=True) == prev_seri

    # Paused/expired exporter race: Export A stalls before commit while Export B
    # advances revision to 2; resuming A is fenced by PostgreSQL revision check.
    bucket = Bucket.get(bucket_id)
    prev_pub = load_published_metadata(bucket, "znd")
    assert prev_pub["revision"] == 1
    export_repec("znd")
    curr_pub = load_published_metadata(Bucket.get(bucket_id), "znd")
    assert curr_pub["revision"] == 2
    assert _HREF_RE.findall(
        client.get("/RePEc/znd/wpaper/").get_data(as_text=True)
    ) == [
        "wpaper_2025_001.redif",
        "wpaper_2025_002.redif",
    ]
    with pytest.raises(RuntimeError, match="already published revision 2"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=1,
            new_manifest={"version": 1, "series": {}, "series_meta": {}},
            published_meta=prev_pub,
        )
    # Newer revision 2 remained intact.
    assert load_published_metadata(Bucket.get(bucket_id), "znd")["revision"] == 2

    # Mismatched manifest vs published revision is rejected cleanly.
    with pytest.raises(RuntimeError, match="Inconsistent RePEc state"):
        _extract_consistent_revision({"revision": 1}, {"revision": 2}, "znd")

    # Unchanged export sweeps aged abandoned blobs AND advances the fencing
    # revision (while leaving .redif blobs untouched, files_written == 0), so
    # an older paused export from revision 2 cannot publish after it.
    abandoned_key = _stage_blob(Bucket.get(bucket_id), "znd", b"abandoned blob\n")
    aged_ts = datetime.now(timezone.utc) - timedelta(
        seconds=app.config["REPEC_EXPORT_LOCK_TIMEOUT"] + 300
    )
    db.session.query(ObjectVersion).filter(
        ObjectVersion.bucket_id == bucket_id,
        ObjectVersion.key == abandoned_key,
    ).update({"updated": aged_ts}, synchronize_session=False)
    db.session.commit()
    db.session.expire_all()
    unchanged_summary = export_repec("znd")
    assert unchanged_summary["znd"]["files_written"] == 0
    assert ObjectVersion.get(Bucket.get(bucket_id), abandoned_key) is None
    assert load_published_metadata(Bucket.get(bucket_id), "znd")["revision"] == 3
    with pytest.raises(RuntimeError, match="already published revision 3"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=2,
            new_manifest={"version": 1, "series": {}, "series_meta": {}},
            published_meta=curr_pub,
        )

    # Rollback during atomic metadata commit deletes uncommitted physical files.
    written_uris = []
    orig_write_in_tx = __import__(
        "zenodo_rdm.repec.api", fromlist=["_write_object_in_tx"]
    )._write_object_in_tx

    def _fail_on_published(bkt, k, payload, mime):
        if k.endswith(".published.json"):
            raise RuntimeError("simulated published write failure")
        changed, storage = orig_write_in_tx(bkt, k, payload, mime)
        if storage is not None:
            written_uris.append(storage.fileurl)
        return changed, storage

    mocker.patch(
        "zenodo_rdm.repec.api._write_object_in_tx", side_effect=_fail_on_published
    )
    with pytest.raises(RuntimeError, match="simulated published write failure"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=3,
            new_manifest={"version": 1, "series": {"changed": {}}, "series_meta": {}},
            published_meta={**curr_pub, "active": 99},
        )
    mocker.stopall()
    assert written_uris
    assert not Path(written_uris[0]).exists()

    # In-flight reader retries against the current snapshot if a superseded blob
    # disappeared right before ObjectVersion lookup.
    stale_snapshot = {
        **curr_pub,
        "files": {**curr_pub["files"], "zndarch.redif": "znd/blobs/missing.redif"},
    }
    with app.test_request_context("/RePEc/znd/zndarch.redif"):
        res_retry = _serve_published_file(
            "zndarch.redif",
            stale_snapshot,
            reload_snapshot=lambda: load_published_metadata(
                Bucket.get(bucket_id), "znd"
            ),
        )
    assert res_retry.status_code == 200
    assert b"Handle: RePEc:znd" in res_retry.data

    # Zero-live guard respects latest version: remove p2 & p3, and publish a
    # restricted v2 of p1 while older v1 stays public.
    for rec_item in (p2, p3):
        rec = records_service.record_cls.pid.resolve(rec_item.id)
        rec.parent.communities.remove(community._record)
        rec.parent.commit()
        rec.commit()
        db.session.commit()
        records_service.indexer.index(rec, arguments={"refresh": True})

    v2_draft = records_service.new_version(system_identity, p1.id)
    v2_data = v2_draft.to_dict()
    v2_data["access"] = {"record": "restricted", "files": "restricted"}
    records_service.update_draft(system_identity, v2_draft.id, v2_data)
    records_service.draft_files.init_files(
        system_identity, v2_draft.id, data=[{"key": "s1_v2.pdf"}]
    )
    records_service.draft_files.set_file_content(
        system_identity, v2_draft.id, "s1_v2.pdf", BytesIO(b"%PDF-1.4 v2")
    )
    records_service.draft_files.commit_file(system_identity, v2_draft.id, "s1_v2.pdf")
    p1_v2 = records_service.publish(system_identity, v2_draft.id)
    records_service.indexer.index(p1_v2._record, arguments={"refresh": True})
    records_service.indexer.refresh()

    assert community_has_live_records(slug) is False
    withdraw_summary = export_repec("znd")
    assert withdraw_summary["znd"]["records"] == 0
    assert withdraw_summary["znd"]["withdrawn"] == 3
