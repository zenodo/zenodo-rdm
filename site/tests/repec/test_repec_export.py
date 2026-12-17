# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests for ZenodoRDM RePEc archive export and HTTP views."""

import json
import re
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from invenio_access.permissions import system_identity
from invenio_db import db
from invenio_files_rest.models import Bucket, FileInstance, ObjectVersion
from invenio_rdm_records.proxies import current_rdm_records_service as records_service
from werkzeug.exceptions import NotFound

import zenodo_rdm.repec.api as repec_api
from zenodo_rdm.repec.api import (
    _archive_export_lock,
    _commit_snapshot_atomically,
    _extract_consistent_revision,
    _load_manifest,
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


def test_validate_archive_config_rejects_invalid_entries(running_app, app, monkeypatch):
    """Archive and series config validation enforces RePEc syntax and uniqueness."""
    valid = _archive_config("blr")["znd"]
    validate_archive_config("znd", valid)

    with pytest.raises(ValueError, match="archive code"):
        validate_archive_config("too_long", valid)

    # Trailing newline must be rejected (fullmatch, not $ before trailing \n).
    with pytest.raises(ValueError, match="archive code"):
        validate_archive_config("znd\n", valid)

    bad_series = dict(valid, series={"short": valid["series"]["wpaper"]})
    with pytest.raises(ValueError, match="series code"):
        validate_archive_config("znd", bad_series)

    bad_series_nl = dict(valid, series={"wpaper\n": valid["series"]["wpaper"]})
    with pytest.raises(ValueError, match="series code"):
        validate_archive_config("znd", bad_series_nl)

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

    # Nonpositive retention or template chunk limits fail before writing/rendering.
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", _archive_config("blr"))
    for bad_keep in (0, -1, False):
        monkeypatch.setitem(app.config, "REPEC_NUMBER_VERSIONS_TO_KEEP", bad_keep)
        with pytest.raises(ValueError, match="REPEC_NUMBER_VERSIONS_TO_KEEP"):
            export_repec("znd")
    monkeypatch.setitem(app.config, "REPEC_NUMBER_VERSIONS_TO_KEEP", 2)
    for bad_max in (0, -1, False):
        monkeypatch.setitem(app.config, "REPEC_MAX_TEMPLATES_PER_FILE", bad_max)
        with pytest.raises(ValueError, match="REPEC_MAX_TEMPLATES_PER_FILE"):
            export_repec("znd")
    monkeypatch.setitem(app.config, "REPEC_MAX_TEMPLATES_PER_FILE", 500)


def test_repec_export_and_crawler_walk(
    running_app,
    app,
    client,
    community,
    minimal_record,
    set_app_config_fn_scoped,
    mocker,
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
    assert res_304.data == b""

    # RFC 9110 §13.2.2: matching If-Match + matching If-None-Match on GET returns 304
    # with an empty body (never a bodyless 200), while non-matching If-Match returns 412.
    res_both_match = client.get(
        "/RePEc/znd/wpaper/wpaper_2025.redif",
        headers={"If-Match": etag, "If-None-Match": etag},
    )
    assert res_both_match.status_code == 304
    assert res_both_match.data == b""

    res_412 = client.get(
        "/RePEc/znd/wpaper/wpaper_2025.redif",
        headers={"If-Match": '"does-not-match"', "If-None-Match": etag},
    )
    assert res_412.status_code == 412

    # RFC 9110 §13.2.2 full order: If-Unmodified-Since (Step 2) precedes If-None-Match
    # (Step 3), and matching If-Match + current If-Modified-Since (no If-None-Match) -> 304.
    wp_last_mod = res_wp.headers["Last-Modified"]
    stale_ius = "Mon, 01 Jan 2001 00:00:00 GMT"
    assert (
        client.get(
            "/RePEc/znd/wpaper/wpaper_2025.redif",
            headers={"If-Unmodified-Since": stale_ius, "If-None-Match": etag},
        ).status_code
        == 412
    )
    assert (
        client.get(
            "/RePEc/znd/wpaper/wpaper_2025.redif",
            headers={"If-Unmodified-Since": stale_ius},
        ).status_code
        == 412
    )
    res_im_ims = client.get(
        "/RePEc/znd/wpaper/wpaper_2025.redif",
        headers={"If-Match": etag, "If-Modified-Since": wp_last_mod},
    )
    assert res_im_ims.status_code == 304
    assert res_im_ims.data == b""
    res_inm_miss_ims = client.get(
        "/RePEc/znd/wpaper/wpaper_2025.redif",
        headers={"If-None-Match": '"other"', "If-Modified-Since": wp_last_mod},
    )
    assert res_inm_miss_ims.status_code == 200
    assert len(res_inm_miss_ims.data) == len(res_wp.data)

    # Logical Last-Modified advances monotonically when content reverts (Alice -> Bob -> Alice)
    # even when the earlier content-addressed blob is reused before cleanup.
    cfg_bob = _archive_config(community.data["slug"])
    cfg_bob["znd"]["maintainer_name"] = "Bob Maintainer"
    app.config["REPEC_ARCHIVES"] = cfg_bob
    export_repec("znd")
    res_bob = client.get("/RePEc/znd/zndarch.redif")
    assert res_bob.status_code == 200
    assert b"Bob Maintainer" in res_bob.data
    bob_last_mod = res_bob.headers["Last-Modified"]

    app.config["REPEC_ARCHIVES"] = _archive_config(community.data["slug"])
    export_repec("znd")
    res_reverted = client.get(
        "/RePEc/znd/zndarch.redif",
        headers={"If-Modified-Since": bob_last_mod},
    )
    assert res_reverted.status_code == 200
    assert b"Economics Maintainer" in res_reverted.data

    # Returned path retains Last-Modified history in manifest even after being absent
    # from an intermediate snapshot, advancing strictly past its prior cached header.
    prev_sw_lm = client.get("/RePEc/znd/esoftw/esoftw_2026.redif").headers[
        "Last-Modified"
    ]
    bkt_now = Bucket.get(bucket_id)
    pub_now = load_published_metadata(bkt_now, "znd")
    man_now = _load_manifest(bkt_now, "znd")
    pub_without_sw = {k: v for k, v in pub_now.items() if k != "revision"}
    pub_without_sw["files"] = {
        k: v for k, v in pub_now["files"].items() if k != "esoftw/esoftw_2026.redif"
    }
    pub_without_sw["file_modified"] = {
        k: v
        for k, v in (pub_now.get("file_modified") or {}).items()
        if k != "esoftw/esoftw_2026.redif"
    }
    _commit_snapshot_atomically(
        bucket_id=bucket_id,
        storage_prefix="znd",
        expected_revision=pub_now["revision"],
        new_manifest={
            "version": 1,
            "series": man_now["series"],
            "series_meta": man_now["series_meta"],
            "file_modified": man_now["file_modified"],
        },
        published_meta=pub_without_sw,
    )
    export_repec("znd")
    res_returned = client.get(
        "/RePEc/znd/esoftw/esoftw_2026.redif",
        headers={"If-Modified-Since": prev_sw_lm},
    )
    assert res_returned.status_code == 200
    assert b"RePEc:znd:esoftw:" in res_returned.data

    # Per-series zero-live guard catches a partial index loss (e.g., papers missing
    # while software records are still returned for the same community).
    sw_dict = software.to_dict()
    mocker.patch(
        "zenodo_rdm.repec.api.read_community_records",
        return_value=iter([sw_dict]),
    )
    with pytest.raises(RuntimeError, match="accidental mass withdrawal"):
        export_repec("znd")
    mocker.stopall()

    # Reject reusing an already-published series code with a different ReDIF type.
    reused_type_cfg = _archive_config(community.data["slug"])
    reused_type_cfg["znd"]["series"] = {
        "wpaper": {
            "community": community.data["slug"],
            "name": "Reused As Software",
            "description": "",
            "type": "ReDIF-Software",
        }
    }
    app.config["REPEC_ARCHIVES"] = reused_type_cfg
    with pytest.raises(ValueError, match="cannot be reused for 'ReDIF-Software'"):
        export_repec("znd")
    app.config["REPEC_ARCHIVES"] = _archive_config(community.data["slug"])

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

    # Fallback cache lock suppresses cleanup errors so completed exports aren't
    # misreported as failed and inner exceptions aren't masked.
    class _FailingReleaseCache:
        def __init__(self):
            self.store = {}

        def add(self, key, val, timeout=None):
            if key in self.store:
                return False
            self.store[key] = val
            return True

        def get(self, key):
            return self.store.get(key)

        def delete(self, key):
            raise RuntimeError("cache disconnect on delete")

    mocker.patch("zenodo_rdm.repec.api.current_cache", _FailingReleaseCache())
    with _archive_export_lock("fallback-cleanup") as assert_fb_lock:
        assert_fb_lock()
    with pytest.raises(ValueError, match="original body error"):
        with _archive_export_lock("fallback-cleanup-inner"):
            raise ValueError("original body error")
    mocker.stopall()

    # Batch export rolls back an aborted DB transaction from a failed archive,
    # continues to run the healthy archive to completion, and then raises.
    bucket = Bucket.get(bucket_id)
    prev_znd_rev = load_published_metadata(bucket, "znd")["revision"]
    bad_and_good = {
        "aaa": dict(
            _archive_config(community.data["slug"])["znd"],
        ),
        "znd": _archive_config(community.data["slug"])["znd"],
    }
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", bad_and_good)
    orig_export_archive = repec_api.export_archive
    called_codes = []

    def _fail_aaa_with_aborted_tx(code, cfg, *args, **kwargs):
        called_codes.append(code)
        if code == "aaa":
            # Force PostgreSQL into an aborted transaction state without rollback.
            db.session.execute(__import__("sqlalchemy").text("SELECT 1 / 0"))
        return orig_export_archive(code, cfg, *args, **kwargs)

    mocker.patch(
        "zenodo_rdm.repec.api.export_archive",
        side_effect=_fail_aaa_with_aborted_tx,
    )
    with pytest.raises(RuntimeError, match="archive:aaa"):
        export_repec()
    mocker.stopall()
    assert called_codes == ["aaa", "znd"]

    # Healthy archive 'znd' actually completed and advanced its snapshot revision.
    bucket = Bucket.get(bucket_id)
    published = load_published_metadata(bucket, "znd")
    assert published is not None
    assert published["revision"] == prev_znd_rev + 1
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
    abandoned_ov = ObjectVersion.get(Bucket.get(bucket_id), abandoned_key)
    abandoned_file_id = abandoned_ov.file_id
    abandoned_uri = abandoned_ov.file.storage().fileurl
    assert Path(abandoned_uri).exists()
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
    assert FileInstance.get(abandoned_file_id) is None
    assert not Path(abandoned_uri).exists()
    assert load_published_metadata(Bucket.get(bucket_id), "znd")["revision"] == 3
    with pytest.raises(RuntimeError, match="already published revision 3"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=2,
            new_manifest={"version": 1, "series": {}, "series_meta": {}},
            published_meta=curr_pub,
        )

    # Pre-commit rollback deletes physical files registered immediately after
    # set_contents(), including when _prune_old_versions fails after writing a
    # blob, after writing .manifest.json, or after writing .published.json.
    orig_prune = repec_api._prune_old_versions

    # 1. Blob write: _prune_old_versions raises after set_contents().
    blob_uris = []

    def _capture_and_fail_blob_prune(bkt, k, commit=True, removed_file_ids=None):
        ov = ObjectVersion.get(bkt, k)
        if ov is not None:
            blob_uris.append(ov.file.storage().fileurl)
        raise RuntimeError("simulated blob prune failure")

    mocker.patch(
        "zenodo_rdm.repec.api._prune_old_versions",
        side_effect=_capture_and_fail_blob_prune,
    )
    with pytest.raises(RuntimeError, match="simulated blob prune failure"):
        _write_object_if_changed(
            Bucket.get(bucket_id),
            "znd/blobs/prune_fail.redif",
            b"prune failure payload\n",
            "text/plain",
        )
    mocker.stopall()
    assert len(blob_uris) == 1
    assert not Path(blob_uris[0]).exists()
    assert (
        ObjectVersion.get(Bucket.get(bucket_id), "znd/blobs/prune_fail.redif") is None
    )

    # 2. Checksum-match branch does NOT register or delete the existing file on
    #    pruning failure.
    kept_key = _stage_blob(Bucket.get(bucket_id), "znd", b"kept checksum blob\n")
    kept_uri = ObjectVersion.get(Bucket.get(bucket_id), kept_key).file.storage().fileurl
    mocker.patch(
        "zenodo_rdm.repec.api._prune_old_versions",
        side_effect=RuntimeError("simulated checksum prune failure"),
    )
    with pytest.raises(RuntimeError, match="simulated checksum prune failure"):
        _write_object_if_changed(
            Bucket.get(bucket_id), kept_key, b"kept checksum blob\n", "text/plain"
        )
    mocker.stopall()
    assert Path(kept_uri).exists()
    # Clean up the temporary test blob directly.
    for ver in ObjectVersion.get_versions(
        bucket=Bucket.get(bucket_id), key=kept_key
    ).all():
        ver.remove()
    db.session.commit()

    # 3. Atomic commit: _prune_old_versions fails after .manifest.json write.
    man_fail_uris = []

    def _fail_prune_on_manifest(bkt, k, commit=True, removed_file_ids=None):
        if k.endswith(".manifest.json"):
            man_fail_uris.append(ObjectVersion.get(bkt, k).file.storage().fileurl)
            raise RuntimeError("simulated manifest prune failure")
        return orig_prune(bkt, k, commit=commit, removed_file_ids=removed_file_ids)

    mocker.patch(
        "zenodo_rdm.repec.api._prune_old_versions",
        side_effect=_fail_prune_on_manifest,
    )
    with pytest.raises(RuntimeError, match="simulated manifest prune failure"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=3,
            new_manifest={"version": 1, "series": {"changed": {}}, "series_meta": {}},
            published_meta={**curr_pub, "active": 99},
        )
    mocker.stopall()
    assert len(man_fail_uris) == 1
    assert not Path(man_fail_uris[0]).exists()
    assert load_published_metadata(Bucket.get(bucket_id), "znd")["revision"] == 3

    # 4. Atomic commit: _prune_old_versions fails after BOTH .manifest.json and
    #    .published.json writes — both newly written files are cleaned up.
    both_fail_uris = []

    def _capture_then_fail_published_prune(bkt, k, commit=True, removed_file_ids=None):
        if k.endswith(".manifest.json") or k.endswith(".published.json"):
            both_fail_uris.append(ObjectVersion.get(bkt, k).file.storage().fileurl)
        if k.endswith(".published.json"):
            raise RuntimeError("simulated published prune failure")
        return orig_prune(bkt, k, commit=commit, removed_file_ids=removed_file_ids)

    mocker.patch(
        "zenodo_rdm.repec.api._prune_old_versions",
        side_effect=_capture_then_fail_published_prune,
    )
    with pytest.raises(RuntimeError, match="simulated published prune failure"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=3,
            new_manifest={"version": 1, "series": {"changed": {}}, "series_meta": {}},
            published_meta={**curr_pub, "active": 99},
        )
    mocker.stopall()
    assert len(both_fail_uris) == 2
    assert all(not Path(uri).exists() for uri in both_fail_uris)
    assert load_published_metadata(Bucket.get(bucket_id), "znd")["revision"] == 3

    # 5. Ambiguous db.session.commit() error (DB committed before client error)
    #    must NOT delete physical files in either _write_object_if_changed or
    #    _commit_snapshot_atomically.
    orig_commit = db.session.commit

    def _commit_then_disconnect():
        orig_commit()
        raise RuntimeError("simulated post-commit disconnect")

    ambiguous_blob_key = "znd/blobs/ambiguous_commit.redif"
    mocker.patch.object(db.session, "commit", side_effect=_commit_then_disconnect)
    with pytest.raises(RuntimeError, match="simulated post-commit disconnect"):
        _write_object_if_changed(
            Bucket.get(bucket_id),
            ambiguous_blob_key,
            b"committed blob payload\n",
            "text/plain",
        )
    mocker.stopall()
    committed_ov = ObjectVersion.get(Bucket.get(bucket_id), ambiguous_blob_key)
    assert committed_ov is not None
    assert Path(committed_ov.file.storage().fileurl).exists()
    with committed_ov.file.storage().open() as stream:
        assert stream.read() == b"committed blob payload\n"
    for ver in ObjectVersion.get_versions(
        bucket=Bucket.get(bucket_id), key=ambiguous_blob_key
    ).all():
        ver.remove()
    db.session.commit()

    # Same ambiguous commit error on _commit_snapshot_atomically keeps committed
    # .manifest.json and .published.json files readable.
    curr_manifest = _load_manifest(Bucket.get(bucket_id), "znd")
    mocker.patch.object(db.session, "commit", side_effect=_commit_then_disconnect)
    with pytest.raises(RuntimeError, match="simulated post-commit disconnect"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=3,
            new_manifest={
                "version": 1,
                "series": curr_manifest["series"],
                "series_meta": curr_manifest["series_meta"],
            },
            published_meta={k: v for k, v in curr_pub.items() if k != "revision"},
        )
    mocker.stopall()
    curr_pub = load_published_metadata(Bucket.get(bucket_id), "znd")
    assert curr_pub["revision"] == 4
    assert _load_manifest(Bucket.get(bucket_id), "znd")["revision"] == 4

    # Superseded old blobs start their grace period ONLY after the replacing
    # commit becomes visible (retired_blobs[blob] is None on the replacing tx,
    # stamped on the next tx, and swept + FileInstance bytes deleted on a later
    # tx once the full grace period elapses).
    old_arch_blob = curr_pub["files"]["zndarch.redif"]
    old_arch_ov = ObjectVersion.get(Bucket.get(bucket_id), old_arch_blob)
    old_arch_file_id = old_arch_ov.file_id
    old_arch_uri = old_arch_ov.file.storage().fileurl
    db.session.query(ObjectVersion).filter(
        ObjectVersion.bucket_id == bucket_id,
        ObjectVersion.key == old_arch_blob,
    ).update({"updated": aged_ts}, synchronize_session=False)
    db.session.commit()
    db.session.expire_all()
    replacement_arch_blob = _stage_blob(
        Bucket.get(bucket_id), "znd", b"Handle: RePEc:znd\nName: Temp Replacement\n"
    )
    repl_ov = ObjectVersion.get(Bucket.get(bucket_id), replacement_arch_blob)
    repl_file_id = repl_ov.file_id
    repl_uri = repl_ov.file.storage().fileurl
    assert Path(repl_uri).exists()
    curr_manifest = _load_manifest(Bucket.get(bucket_id), "znd")
    _commit_snapshot_atomically(
        bucket_id=bucket_id,
        storage_prefix="znd",
        expected_revision=4,
        new_manifest={
            "version": 1,
            "series": curr_manifest["series"],
            "series_meta": curr_manifest["series_meta"],
        },
        published_meta={
            **{k: v for k, v in curr_pub.items() if k != "revision"},
            "files": {**curr_pub["files"], "zndarch.redif": replacement_arch_blob},
        },
    )
    # Rev 5: old blob stays addressable and its grace clock is pending (None)
    # until a later transaction observes retirement after Rev 5 is visible.
    assert ObjectVersion.get(Bucket.get(bucket_id), old_arch_blob) is not None
    man_after_retire = _load_manifest(Bucket.get(bucket_id), "znd")
    assert old_arch_blob in man_after_retire["retired_blobs"]
    assert man_after_retire["retired_blobs"][old_arch_blob] is None

    # Rev 6 restores the real arch blob (un-retiring old_arch_blob and retiring
    # replacement_arch_blob with pending clock None).
    _commit_snapshot_atomically(
        bucket_id=bucket_id,
        storage_prefix="znd",
        expected_revision=5,
        new_manifest={
            "version": 1,
            "series": curr_manifest["series"],
            "series_meta": curr_manifest["series_meta"],
        },
        published_meta={k: v for k, v in curr_pub.items() if k != "revision"},
    )
    assert ObjectVersion.get(Bucket.get(bucket_id), old_arch_blob) is not None
    assert ObjectVersion.get(Bucket.get(bucket_id), replacement_arch_blob) is not None
    man_rev6 = _load_manifest(Bucket.get(bucket_id), "znd")
    assert old_arch_blob not in man_rev6["retired_blobs"]
    assert replacement_arch_blob in man_rev6["retired_blobs"]
    assert man_rev6["retired_blobs"][replacement_arch_blob] is None

    # Rev 7 (unchanged export) is the first tx after Rev 6 became visible:
    # it stamps the retirement clock and keeps replacement_arch_blob alive.
    clock_summary = export_repec("znd")
    assert clock_summary["znd"]["files_written"] == 0
    assert ObjectVersion.get(Bucket.get(bucket_id), replacement_arch_blob) is not None
    assert Path(repl_uri).exists()
    man_rev7 = _load_manifest(Bucket.get(bucket_id), "znd")
    assert isinstance(man_rev7["retired_blobs"][replacement_arch_blob], str)

    # FK safeguard: _delete_removed_file_instances never deletes a FileInstance
    # (or its bytes) still referenced by an active ObjectVersion.
    repec_api._delete_removed_file_instances([old_arch_file_id])
    assert FileInstance.get(old_arch_file_id) is not None
    assert Path(old_arch_uri).exists()

    # Age replacement_arch_blob's stamped clock past the cutoff. A commit
    # failure must NOT delete its FileInstance bytes; once the sweep commits on
    # Rev 8, ObjectVersion, FileInstance, and physical bytes are all reclaimed.
    man_rev7["retired_blobs"][replacement_arch_blob] = aged_ts.isoformat()
    _write_object_if_changed(
        Bucket.get(bucket_id),
        "znd/.manifest.json",
        json.dumps(man_rev7, sort_keys=True).encode("utf-8"),
        "application/json",
    )
    mocker.patch.object(
        db.session, "commit", side_effect=RuntimeError("simulated sweep commit failure")
    )
    with pytest.raises(RuntimeError, match="simulated sweep commit failure"):
        _commit_snapshot_atomically(
            bucket_id=bucket_id,
            storage_prefix="znd",
            expected_revision=7,
            new_manifest={
                "version": 1,
                "series": curr_manifest["series"],
                "series_meta": curr_manifest["series_meta"],
            },
            published_meta={k: v for k, v in curr_pub.items() if k != "revision"},
        )
    mocker.stopall()
    assert ObjectVersion.get(Bucket.get(bucket_id), replacement_arch_blob) is not None
    assert FileInstance.get(repl_file_id) is not None
    assert Path(repl_uri).exists()

    sweep_summary = export_repec("znd")
    assert sweep_summary["znd"]["files_written"] == 0
    assert ObjectVersion.get(Bucket.get(bucket_id), old_arch_blob) is not None
    assert ObjectVersion.get(Bucket.get(bucket_id), replacement_arch_blob) is None
    assert FileInstance.get(repl_file_id) is None
    assert not Path(repl_uri).exists()
    assert (
        replacement_arch_blob
        not in _load_manifest(Bucket.get(bucket_id), "znd")["retired_blobs"]
    )
    curr_pub = load_published_metadata(Bucket.get(bucket_id), "znd")
    assert curr_pub["revision"] == 8

    # load_published_metadata uses a single lookup on the happy path and retries
    # once if a concurrently pruned .published.json version loses its
    # FileInstance or backing file before being read.
    meta_spy = mocker.spy(ObjectVersion, "get")
    assert load_published_metadata(Bucket.get(bucket_id), "znd")["revision"] == 8
    assert meta_spy.call_count == 1
    mocker.stopall()

    real_get = ObjectVersion.get

    class _PrunedNullFileOV:
        file = None

    null_calls = {"n": 0}

    def _stale_null_file_then_real(bkt, k, *args, **kwargs):
        null_calls["n"] += 1
        if null_calls["n"] == 1 and k == "znd/.published.json":
            return _PrunedNullFileOV()
        return real_get(bkt, k, *args, **kwargs)

    mocker.patch.object(ObjectVersion, "get", side_effect=_stale_null_file_then_real)
    reloaded = load_published_metadata(Bucket.get(bucket_id), "znd")
    mocker.stopall()
    assert reloaded["revision"] == 8
    assert null_calls["n"] == 2

    class _MissingStorage:
        def open(self):
            raise FileNotFoundError("pruned concurrently")

    class _MissingFileInstance:
        def storage(self):
            return _MissingStorage()

    class _PrunedMissingBytesOV:
        file = _MissingFileInstance()

    missing_calls = {"n": 0}

    def _stale_missing_bytes_then_real(bkt, k, *args, **kwargs):
        missing_calls["n"] += 1
        if missing_calls["n"] == 1 and k == "znd/.published.json":
            return _PrunedMissingBytesOV()
        return real_get(bkt, k, *args, **kwargs)

    mocker.patch.object(
        ObjectVersion, "get", side_effect=_stale_missing_bytes_then_real
    )
    reloaded_bytes = load_published_metadata(Bucket.get(bucket_id), "znd")
    mocker.stopall()
    assert reloaded_bytes["revision"] == 8
    assert missing_calls["n"] == 2

    # Persistent failure on both attempts still raises cleanly instead of hiding outage.
    mocker.patch.object(ObjectVersion, "get", return_value=_PrunedMissingBytesOV())
    with pytest.raises(FileNotFoundError, match="pruned concurrently"):
        load_published_metadata(Bucket.get(bucket_id), "znd")
    mocker.stopall()

    # _load_manifest(..., retry_on_missing=True) (used by get_published_series_types
    # inside RePEcCommunityComponent.update) retries once on missing FileInstance or
    # missing backing file WITHOUT calling db.session.expire_all() or commit().
    expire_all_spy = mocker.spy(db.session, "expire_all")
    commit_spy = mocker.spy(db.session, "commit")

    man_null_calls = {"n": 0}

    def _stale_man_null_then_real(bkt, k, *args, **kwargs):
        man_null_calls["n"] += 1
        if man_null_calls["n"] == 1 and k == "znd/.manifest.json":
            return _PrunedNullFileOV()
        return real_get(bkt, k, *args, **kwargs)

    mocker.patch.object(ObjectVersion, "get", side_effect=_stale_man_null_then_real)
    reloaded_man = _load_manifest(Bucket.get(bucket_id), "znd", retry_on_missing=True)
    assert reloaded_man["revision"] == 8
    assert man_null_calls["n"] == 2
    assert expire_all_spy.call_count == 0
    assert commit_spy.call_count == 0
    mocker.stopall()

    expire_all_spy = mocker.spy(db.session, "expire_all")
    commit_spy = mocker.spy(db.session, "commit")
    man_bytes_calls = {"n": 0}

    def _stale_man_bytes_then_real(bkt, k, *args, **kwargs):
        man_bytes_calls["n"] += 1
        if man_bytes_calls["n"] == 1 and k == "znd/.manifest.json":
            return _PrunedMissingBytesOV()
        return real_get(bkt, k, *args, **kwargs)

    mocker.patch.object(ObjectVersion, "get", side_effect=_stale_man_bytes_then_real)
    reloaded_man_bytes = _load_manifest(
        Bucket.get(bucket_id), "znd", retry_on_missing=True
    )
    assert reloaded_man_bytes["revision"] == 8
    assert man_bytes_calls["n"] == 2
    assert expire_all_spy.call_count == 0
    assert commit_spy.call_count == 0
    mocker.stopall()

    mocker.patch.object(ObjectVersion, "get", return_value=_PrunedMissingBytesOV())
    with pytest.raises(FileNotFoundError, match="pruned concurrently"):
        _load_manifest(Bucket.get(bucket_id), "znd", retry_on_missing=True)
    mocker.stopall()

    # Single ObjectVersion.get lookup per attempt (no second racy lookup inside
    # _serve_redif_object), retry once when that serving lookup misses, and 404
    # when the filename is no longer published.
    get_spy = mocker.spy(ObjectVersion, "get")
    with app.test_request_context("/RePEc/znd/zndarch.redif"):
        res_single = _serve_published_file(
            "zndarch.redif",
            curr_pub,
            reload_snapshot=lambda: load_published_metadata(
                Bucket.get(bucket_id), "znd"
            ),
        )
    assert res_single.status_code == 200
    assert get_spy.call_count == 1
    mocker.stopall()

    stale_snapshot = {
        **curr_pub,
        "files": {**curr_pub["files"], "zndarch.redif": "znd/blobs/missing.redif"},
    }
    get_spy = mocker.spy(ObjectVersion, "get")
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
    # Lookup 1: stale blob miss, lookup 2: .published.json reload, lookup 3: fresh blob hit.
    assert get_spy.call_count == 3
    mocker.stopall()

    removed_snapshot = {
        **curr_pub,
        "files": {**curr_pub["files"], "removed.redif": "znd/blobs/missing.redif"},
    }
    with app.test_request_context("/RePEc/znd/removed.redif"):
        with pytest.raises(NotFound):
            _serve_published_file(
                "removed.redif",
                removed_snapshot,
                reload_snapshot=lambda: load_published_metadata(
                    Bucket.get(bucket_id), "znd"
                ),
            )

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
