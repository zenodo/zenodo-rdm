# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for self-service Community Settings RePEc opt-in UI and endpoints."""

import re
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from invenio_access.permissions import system_identity
from invenio_communities.proxies import current_communities
from invenio_db import db
from invenio_files_rest.models import ObjectVersion
from invenio_rdm_records.proxies import current_rdm_records_service as records_service
from jinja2 import ChoiceLoader, FileSystemLoader
from marshmallow import ValidationError

from zenodo_rdm.repec.api import export_repec
from zenodo_rdm.repec.cli import repec as repec_cli
from zenodo_rdm.repec.custom_fields import RePEcSettingsSchema

BASE_URL = "https://127.0.0.1:5000"
_HREF_RE = re.compile(r'<a\s+href="([^"]+)"')
_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')
_ATTR_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:\s+\S")


def _parse_redif(text):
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
            assert current
            key, val = current[-1]
            current[-1] = (key, f"{val} {raw_line.strip()}")
        else:
            assert _ATTR_LINE_RE.match(raw_line), f"Invalid ReDIF line: {raw_line!r}"
            key, _, val = raw_line.partition(":")
            current.append((key, val.strip()))
    if current:
        templates.append(current)
    return templates


def _publish_with_file(
    minimal_record, community, title, rtype, pub_date, filename, content
):
    """Publish a record with one file attached to ``community``."""
    data = dict(
        minimal_record,
        access={"record": "public", "files": "public"},
        files={"enabled": True},
        metadata=dict(
            minimal_record["metadata"],
            title=title,
            resource_type={"id": rtype},
            publication_date=pub_date,
            description="<p>Empirical economics research output.</p>",
        ),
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
    record = item._record
    record.parent.communities.add(community._record, default=True)
    record.parent.commit()
    record.commit()
    db.session.commit()
    records_service.indexer.index(item._record, arguments={"refresh": True})
    return item


def _verify_owner(owner_fixture):
    """Mark a community owner user as verified so their communities are verified."""
    owner_fixture.user.verified_at = datetime.now(timezone.utc)
    db.session.add(owner_fixture.user)
    db.session.commit()


def test_repec_settings_schema_validation():
    """RePEcSettingsSchema validates opt-in fields and normalizes codes."""
    schema = RePEcSettingsSchema()

    # Disabled with blank fields is valid; omitted dataset mapping stays None (site default).
    disabled = schema.load({"enabled": False})
    assert disabled["enabled"] is False
    assert disabled["dataset_series_type"] is None

    # Explicit empty string preserves dataset exclusion separately from None.
    excluded = schema.load(
        {
            "enabled": True,
            "archive_code": "znd",
            "maintainer_email": "econ@example.org",
            "paper_series_code": "wpaper",
            "dataset_series_type": "",
        }
    )
    assert excluded["dataset_series_type"] == ""

    # Dataset mapping requiring an unconfigured series type is rejected.
    with pytest.raises(ValidationError) as exc:
        schema.load(
            {
                "enabled": True,
                "archive_code": "znd",
                "maintainer_email": "econ@example.org",
                "paper_series_code": "wpaper",
                "software_series_code": "",
                "dataset_series_type": "ReDIF-Software",
            }
        )
    assert "dataset_series_type" in exc.value.messages

    # Valid enabled configuration normalizes codes to lowercase.
    valid = schema.load(
        {
            "enabled": True,
            "archive_code": "ZND",
            "maintainer_email": "econ@example.org",
            "paper_series_code": "WPAPER",
            "software_series_code": "ESOFTW",
            "provider_institution": "RePEc:edi:ideaaea",
            "dataset_series_type": "ReDIF-Software",
        }
    )
    assert valid["archive_code"] == "znd"
    assert valid["paper_series_code"] == "wpaper"
    assert valid["software_series_code"] == "esoftw"

    # Enabled without required fields fails cleanly.
    with pytest.raises(ValidationError) as exc:
        schema.load({"enabled": True})
    assert "archive_code" in exc.value.messages
    assert "maintainer_email" in exc.value.messages
    assert "paper_series_code" in exc.value.messages

    # Identical paper and software series codes are rejected.
    with pytest.raises(ValidationError) as exc:
        schema.load(
            {
                "enabled": True,
                "archive_code": "znd",
                "maintainer_email": "econ@example.org",
                "paper_series_code": "wpaper",
                "software_series_code": "wpaper",
            }
        )
    assert "software_series_code" in exc.value.messages

    # Invalid EDIRC handle and homepage scheme are rejected.
    with pytest.raises(ValidationError) as exc:
        schema.load(
            {
                "enabled": True,
                "archive_code": "znd",
                "maintainer_email": "not-an-email",
                "paper_series_code": "wpaper",
                "provider_homepage": "ftp://example.org",
                "provider_institution": "invalid",
            }
        )
    assert "maintainer_email" in exc.value.messages
    assert "provider_homepage" in exc.value.messages
    assert "provider_institution" in exc.value.messages

    # Bare scheme without hostname and invalid ports are rejected for provider_homepage.
    for bad_homepage in (
        "https://",
        "https://example.org:notaport",
        "https://example.org:99999",
    ):
        with pytest.raises(ValidationError) as exc_host:
            RePEcSettingsSchema().load(
                {
                    "enabled": True,
                    "archive_code": "znd",
                    "maintainer_email": "econ@example.org",
                    "paper_series_code": "wpaper",
                    "provider_homepage": bad_homepage,
                }
            )
        assert "provider_homepage" in exc_host.value.messages


def test_community_repec_settings_ui_permissions_and_validation(
    running_app,
    app,
    community,
    community_owner,
    uploader,
    monkeypatch,
):
    """Settings UI enforces community update permissions, CSRF, and validation."""
    slug = community.data["slug"]
    url = f"{BASE_URL}/communities/{slug}/settings/repec"
    monkeypatch.setitem(app.config, "REPEC_COMMUNITY_OPT_IN_ENABLED", True)
    monkeypatch.setitem(app.config, "REPEC_REQUIRE_VERIFIED_COMMUNITY", True)

    # Anonymous user is redirected to login.
    anon_client = app.test_client()
    res_anon = anon_client.get(url)
    assert res_anon.status_code in (302, 401, 403)

    # Non-manager authenticated user gets 403.
    uploader_client = app.test_client()
    uploader.login(uploader_client)
    assert uploader_client.get(url).status_code == 403
    assert uploader_client.post(url, data={"enabled": "1"}).status_code == 403

    # Community owner can access the RePEc settings tab and sees verification warning.
    owner_client = app.test_client()
    community_owner.login(owner_client)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", True)
    res_get = owner_client.get(url)
    assert res_get.status_code == 200
    body = res_get.get_data(as_text=True)
    assert "RePEc integration" in body
    assert "Community verification required" in body

    # Missing CSRF token is rejected with 400 even for a fully valid payload.
    valid_payload = {
        "enabled": "1",
        "archive_code": "znd",
        "maintainer_email": "econ@example.org",
        "paper_series_code": "wpaper",
        "software_series_code": "",
        "dataset_series_type": "",
    }
    res_no_csrf = owner_client.post(url, data=valid_payload)
    assert res_no_csrf.status_code == 400

    # Invalid archive code returns 400 with inline error and NO fake archive URL.
    csrf_token = _CSRF_RE.search(body).group(1)
    res_bad = owner_client.post(
        url,
        data={
            "csrf_token": csrf_token,
            "enabled": "1",
            "archive_code": "badcode",
            "maintainer_email": "econ@example.org",
            "paper_series_code": "wpaper",
            "dataset_series_type": "__default__",
        },
    )
    assert res_bad.status_code == 400
    bad_html = res_bad.get_data(as_text=True)
    assert "Archive code must be exactly 3 lowercase letters or digits" in bad_html
    assert "<strong>RePEc archive code</strong>" in bad_html
    assert "<strong>archive_code</strong>" not in bad_html
    assert "RePEc archive URL" not in bad_html

    # Submitting the same valid payload WITH CSRF token succeeds.
    csrf_ok = _CSRF_RE.search(bad_html).group(1)
    res_ok = owner_client.post(url, data={**valid_payload, "csrf_token": csrf_ok})
    assert res_ok.status_code == 200
    assert "RePEc settings saved" in res_ok.get_data(as_text=True)

    # Feature flag off hides the tab with 404.
    monkeypatch.setitem(app.config, "REPEC_COMMUNITY_OPT_IN_ENABLED", False)
    assert owner_client.get(url).status_code == 404


def test_community_settings_sidebar_menu_override(
    running_app,
    app,
    community,
    community_owner,
    monkeypatch,
):
    """Overridden settings base template exposes RePEc tab only when enabled."""
    override_dir = Path(__file__).resolve().parents[3] / "templates" / "semantic-ui"
    assert (
        override_dir / "invenio_communities" / "details" / "settings" / "base.html"
    ).is_file()

    # Mount the repo-level instance template overrides (copied into
    # ${INVENIO_INSTANCE_PATH}/templates/ in production Docker builds).
    orig_loader = app.jinja_env.loader
    app.jinja_env.loader = ChoiceLoader(
        [FileSystemLoader(str(override_dir)), orig_loader]
    )
    if app.jinja_env.cache is not None:
        app.jinja_env.cache.clear()

    try:
        slug = community.data["slug"]
        owner_client = app.test_client()
        community_owner.login(owner_client)

        monkeypatch.setitem(app.config, "REPEC_COMMUNITY_OPT_IN_ENABLED", True)
        res_profile = owner_client.get(f"{BASE_URL}/communities/{slug}/settings")
        assert res_profile.status_code == 200
        profile_html = res_profile.get_data(as_text=True)
        assert f'href="/communities/{slug}/settings/repec"' in profile_html
        assert 'id="repec"' in profile_html

        res_repec = owner_client.get(f"{BASE_URL}/communities/{slug}/settings/repec")
        assert res_repec.status_code == 200
        repec_html = res_repec.get_data(as_text=True)
        assert 'id="repec"' in repec_html
        assert 'aria-selected="True"' in repec_html

        # Disabling the feature flag removes the RePEc sidebar tab cleanly.
        monkeypatch.setitem(app.config, "REPEC_COMMUNITY_OPT_IN_ENABLED", False)
        res_hidden = owner_client.get(f"{BASE_URL}/communities/{slug}/settings")
        assert res_hidden.status_code == 200
        assert f"/communities/{slug}/settings/repec" not in res_hidden.get_data(
            as_text=True
        )
    finally:
        app.jinja_env.loader = orig_loader
        if app.jinja_env.cache is not None:
            app.jinja_env.cache.clear()


def test_community_repec_self_service_end_to_end_and_isolation(
    running_app,
    app,
    community,
    community2,
    community_owner,
    minimal_record,
    monkeypatch,
    cli_runner,
    mocker,
):
    """Self-service opt-in UI, verification gate, per-community crawl, and isolation."""
    slug1 = community.data["slug"]
    slug2 = community2.data["slug"]
    bucket_id = uuid4()
    monkeypatch.setitem(app.config, "REPEC_BUCKET_UUID", bucket_id)
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", {})
    monkeypatch.setitem(app.config, "REPEC_COMMUNITY_OPT_IN_ENABLED", True)
    monkeypatch.setitem(app.config, "REPEC_REQUIRE_VERIFIED_COMMUNITY", True)
    monkeypatch.setitem(app.config, "SITE_UI_URL", "https://zenodo.org")

    paper1 = _publish_with_file(
        minimal_record,
        community,
        title="Community One Working Paper",
        rtype="publication",
        pub_date="2025-07-01",
        filename="c1_paper.pdf",
        content=b"%PDF-1.4 c1",
    )
    ds1 = _publish_with_file(
        minimal_record,
        community,
        title="Community One Replication Data",
        rtype="dataset",
        pub_date="2026-01-15",
        filename="c1_data.csv",
        content=b"x,y\n1,2\n",
    )
    paper2 = _publish_with_file(
        minimal_record,
        community2,
        title="Community Two Working Paper",
        rtype="publication",
        pub_date="2025-08-01",
        filename="c2_paper.pdf",
        content=b"%PDF-1.4 c2",
    )

    # Owner opts community 1 in via the Community Settings UI form.
    owner_client = app.test_client()
    crawler_client = app.test_client()
    community_owner.login(owner_client)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", True)
    url1 = f"{BASE_URL}/communities/{slug1}/settings/repec"
    res_get1 = owner_client.get(url1)
    assert res_get1.status_code == 200
    csrf1 = _CSRF_RE.search(res_get1.get_data(as_text=True)).group(1)
    res_save = owner_client.post(
        url1,
        data={
            "csrf_token": csrf1,
            "enabled": "1",
            "archive_code": "znd",
            "maintainer_name": "Econ Maintainer",
            "maintainer_email": "econ-maint@example.org",
            "provider_name": "Zenodo Economics",
            "provider_homepage": f"https://zenodo.org/communities/{slug1}",
            "provider_institution": "RePEc:edi:ideaaea",
            "paper_series_code": "wpaper",
            "paper_series_name": "Economics Working Papers",
            "software_series_code": "esoftw",
            "software_series_name": "Economics Software and Data",
            "dataset_series_type": "ReDIF-Software",
        },
    )
    assert res_save.status_code == 200, res_save.get_data(as_text=True)
    save_html = res_save.get_data(as_text=True)
    assert "RePEc settings saved" in save_html
    # Unverified community hides live archive URL until verification passes.
    assert "Community verification required" in save_html
    assert "RePEc archive URL" not in save_html

    # Existing community metadata stayed intact.
    refreshed = current_communities.service.read(
        system_identity, community.id
    ).to_dict()
    assert refreshed["metadata"]["title"] == community.data["metadata"]["title"]
    assert refreshed["metadata"]["type"]["id"] == "topic"

    # While unverified, export skips the community and public endpoint 404s.
    assert export_repec() == {}
    assert crawler_client.get(f"/communities/{slug1}/RePEc/").status_code == 404

    # Verify the community owner (which verifies both communities); opt community 2
    # in using the SAME code 'znd' (excluding datasets) to prove namespace isolation.
    _verify_owner(community_owner)

    url2 = f"{BASE_URL}/communities/{slug2}/settings/repec"
    res_get2 = owner_client.get(url2)
    assert res_get2.status_code == 200, res_get2.get_data(as_text=True)
    csrf2 = _CSRF_RE.search(res_get2.get_data(as_text=True)).group(1)
    res_save2 = owner_client.post(
        url2,
        data={
            "csrf_token": csrf2,
            "enabled": "1",
            "archive_code": "znd",
            "maintainer_email": "other-econ@example.org",
            "paper_series_code": "wpaper",
            "software_series_code": "",
            "dataset_series_type": "",
        },
    )
    assert res_save2.status_code == 200, res_save2.get_data(as_text=True)

    # Full scheduled export discovers and exports BOTH verified opted-in communities.
    summary = export_repec()
    assert summary[f"community:{slug1}"]["records"] == 2
    assert summary[f"community:{slug2}"]["records"] == 1

    # Walk community 1's RePEc tree anonymously (as RePEc crawler).
    res_root1 = crawler_client.get(f"/communities/{slug1}/RePEc/")
    assert res_root1.status_code == 200
    assert "no-cache" in res_root1.headers.get("Cache-Control", "")
    assert _HREF_RE.findall(res_root1.get_data(as_text=True)) == ["znd/"]

    res_dir1 = crawler_client.get(f"/communities/{slug1}/RePEc/znd/")
    assert res_dir1.status_code == 200
    assert _HREF_RE.findall(res_dir1.get_data(as_text=True)) == [
        "zndarch.redif",
        "zndseri.redif",
        "esoftw/",
        "wpaper/",
    ]
    assert (
        crawler_client.get(f"/communities/{slug1}/RePEc/znd/.manifest.json").status_code
        == 404
    )
    assert (
        crawler_client.get(
            f"/communities/{slug1}/RePEc/znd/.published.json"
        ).status_code
        == 404
    )

    arch1 = dict(
        _parse_redif(
            crawler_client.get(
                f"/communities/{slug1}/RePEc/znd/zndarch.redif"
            ).get_data(as_text=True)
        )[0]
    )
    assert arch1["Handle"] == "RePEc:znd"
    assert arch1["URL"] == f"https://zenodo.org/communities/{slug1}/RePEc/znd/"

    wp1 = dict(
        _parse_redif(
            crawler_client.get(
                f"/communities/{slug1}/RePEc/znd/wpaper/wpaper_2025.redif"
            ).get_data(as_text=True)
        )[0]
    )
    p1_cid = paper1._record.parent.pid.pid_value
    assert wp1["Handle"] == f"RePEc:znd:wpaper:{p1_cid}"
    assert wp1["Title"] == "Community One Working Paper"

    sw1 = dict(
        _parse_redif(
            crawler_client.get(
                f"/communities/{slug1}/RePEc/znd/esoftw/esoftw_2026.redif"
            ).get_data(as_text=True)
        )[0]
    )
    ds1_cid = ds1._record.parent.pid.pid_value
    assert sw1["Handle"] == f"RePEc:znd:esoftw:{ds1_cid}"

    # Community 2 serves its own independent RePEc tree under the same archive code.
    wp2 = dict(
        _parse_redif(
            crawler_client.get(
                f"/communities/{slug2}/RePEc/znd/wpaper/wpaper_2025.redif"
            ).get_data(as_text=True)
        )[0]
    )
    p2_cid = paper2._record.parent.pid.pid_value
    assert wp2["Handle"] == f"RePEc:znd:wpaper:{p2_cid}"
    assert wp2["Title"] == "Community Two Working Paper"
    assert (
        crawler_client.get(f"/communities/{slug2}/RePEc/znd/esoftw/").status_code == 404
    )

    # CLI --community option exports just the targeted community.
    cli_res = cli_runner(repec_cli, None, "export", "--community", slug1)
    assert cli_res.exit_code == 0, cli_res.output
    assert f"Exported RePEc:community:{slug1}: 2 active, 0 withdrawn" in cli_res.output

    # Settings UI now displays live archive URL and export status for verified public community.
    res_status = owner_client.get(url1)
    assert res_status.status_code == 200
    status_html = res_status.get_data(as_text=True)
    assert f"https://zenodo.org/communities/{slug1}/RePEc/znd/" in status_html
    assert "Last export: 2 active, 0 withdrawn item(s)." in status_html

    # Export-status storage failure keeps settings GET and POST usable (no HTTP 500).
    mocker.patch(
        "zenodo_rdm.repec.views.get_community_export_status",
        side_effect=FileNotFoundError("simulated status read outage"),
    )
    res_status_err = owner_client.get(url1)
    assert res_status_err.status_code == 200
    err_get_html = res_status_err.get_data(as_text=True)
    assert "Export status is currently unavailable" in err_get_html
    csrf_err_post = _CSRF_RE.search(err_get_html).group(1)
    res_post_err = owner_client.post(
        url1,
        data={
            "csrf_token": csrf_err_post,
            "enabled": "1",
            "archive_code": "znd",
            "maintainer_email": "econ-maint@example.org",
            "paper_series_code": "wpaper",
            "software_series_code": "esoftw",
            "dataset_series_type": "ReDIF-Software",
        },
    )
    assert res_post_err.status_code == 200
    err_post_html = res_post_err.get_data(as_text=True)
    assert "RePEc settings saved" in err_post_html
    assert "Export status is currently unavailable" in err_post_html
    mocker.stopall()

    # Restricted community keeps settings editable but hides live archive URL/status.
    comm_data = current_communities.service.read(
        system_identity, community.id
    ).to_dict()
    comm_data["access"]["visibility"] = "restricted"
    current_communities.service.update(system_identity, community.id, comm_data)
    res_priv = owner_client.get(url1)
    assert res_priv.status_code == 200
    priv_html = res_priv.get_data(as_text=True)
    assert "Community visibility must be public" in priv_html
    assert "RePEc archive URL" not in priv_html
    assert "Last export:" not in priv_html
    comm_data["access"]["visibility"] = "public"
    current_communities.service.update(system_identity, community.id, comm_data)

    # Refresh page with public visibility restored before testing series rename.
    res_status = owner_client.get(url1)
    assert res_status.status_code == 200

    # Moving a previously published series code ('wpaper', ReDIF-Paper) into the
    # software field is rejected BEFORE saving on both HTML UI and service/REST writes.
    csrf_conflict = _CSRF_RE.search(res_status.get_data(as_text=True)).group(1)
    res_conflict = owner_client.post(
        url1,
        data={
            "csrf_token": csrf_conflict,
            "enabled": "1",
            "archive_code": "znd",
            "maintainer_email": "econ-maint@example.org",
            "paper_series_code": "",
            "software_series_code": "wpaper",
            "dataset_series_type": "ReDIF-Software",
        },
    )
    assert res_conflict.status_code == 400
    conflict_html = res_conflict.get_data(as_text=True)
    assert "RePEc settings saved" not in conflict_html
    assert "previously published as ReDIF-Paper" in conflict_html
    assert "<strong>Software series code (ReDIF-Software)</strong>" in conflict_html

    api_conflict_payload = current_communities.service.read(
        system_identity, community.id
    ).to_dict()
    api_conflict_payload["custom_fields"]["repec:settings"] = {
        **api_conflict_payload["custom_fields"]["repec:settings"],
        "paper_series_code": "",
        "software_series_code": "wpaper",
    }
    with pytest.raises(ValidationError) as exc_api_conflict:
        current_communities.service.update(
            system_identity, community.id, api_conflict_payload
        )
    assert (
        "software_series_code"
        in exc_api_conflict.value.messages["custom_fields"]["repec:settings"]
    )
    # Reload fresh CSRF token before valid rename below.
    res_status = owner_client.get(url1)
    assert res_status.status_code == 200

    # Renaming a series before the next export keeps serving the published series list
    # so crawlers stay consistent with zndseri.redif until re-exported.
    csrf_rename = _CSRF_RE.search(res_status.get_data(as_text=True)).group(1)
    res_rename = owner_client.post(
        url1,
        data={
            "csrf_token": csrf_rename,
            "enabled": "1",
            "archive_code": "znd",
            "maintainer_email": "econ-maint@example.org",
            "paper_series_code": "",
            "software_series_code": "esoftw",
            "dataset_series_type": "ReDIF-Software",
        },
    )
    assert res_rename.status_code == 200
    assert (
        crawler_client.get(
            f"/communities/{slug1}/RePEc/znd/wpaper/wpaper_2025.redif"
        ).status_code
        == 200
    )

    # Re-exporting retires wpaper cleanly (preserving withdrawn stubs & zndseri.redif).
    retire_summary = export_repec(community_slug=slug1)
    assert retire_summary[f"community:{slug1}"]["records"] == 1
    assert retire_summary[f"community:{slug1}"]["withdrawn"] == 1
    retired_wp = dict(
        _parse_redif(
            crawler_client.get(
                f"/communities/{slug1}/RePEc/znd/wpaper/wpaper_2025.redif"
            ).get_data(as_text=True)
        )[0]
    )
    assert retired_wp["Note"] == "This item has been withdrawn."
    assert "File-URL" not in retired_wp

    # Removing the very last live paper from community 2 succeeds (DB confirms 0 live)
    # and publishes a withdrawn stub instead of tripping the safety guard.
    p2_rec = records_service.record_cls.pid.resolve(paper2.id)
    p2_rec.parent.communities.remove(community2._record)
    p2_rec.parent.commit()
    p2_rec.commit()
    db.session.commit()
    records_service.indexer.index(p2_rec, arguments={"refresh": True})
    empty_summary = export_repec(community_slug=slug2)
    assert empty_summary[f"community:{slug2}"]["records"] == 0
    assert empty_summary[f"community:{slug2}"]["withdrawn"] == 1

    # Disabling RePEc immediately stops serving the public tree while keeping fields.
    csrf_off = _CSRF_RE.search(res_rename.get_data(as_text=True)).group(1)
    res_off = owner_client.post(
        url1,
        data={
            "csrf_token": csrf_off,
            "archive_code": "znd",
            "maintainer_email": "econ-maint@example.org",
            "paper_series_code": "wpaper",
            "software_series_code": "esoftw",
            "dataset_series_type": "ReDIF-Software",
        },
    )
    assert res_off.status_code == 200
    assert crawler_client.get(f"/communities/{slug1}/RePEc/").status_code == 404
    assert (
        crawler_client.get(f"/communities/{slug1}/RePEc/znd/zndarch.redif").status_code
        == 404
    )

    # Re-enabling RePEc does NOT reactivate the stale pre-disable export until a fresh
    # export completes (new opt_in_generation).
    csrf_on = _CSRF_RE.search(res_off.get_data(as_text=True)).group(1)
    res_on = owner_client.post(
        url1,
        data={
            "csrf_token": csrf_on,
            "enabled": "1",
            "archive_code": "znd",
            "maintainer_email": "econ-maint@example.org",
            "paper_series_code": "wpaper",
            "software_series_code": "esoftw",
            "dataset_series_type": "ReDIF-Software",
        },
    )
    assert res_on.status_code == 200
    assert crawler_client.get(f"/communities/{slug1}/RePEc/").status_code == 404
    assert "next scheduled export run" in res_on.get_data(as_text=True)

    export_repec(community_slug=slug1)
    assert crawler_client.get(f"/communities/{slug1}/RePEc/").status_code == 200

    # Disabling and re-enabling via the community service layer (REST API path)
    # rotates opt_in_generation server-side even when omitted or forged.
    before_rest = current_communities.service.read(
        system_identity, community.id
    ).to_dict()
    old_gen = before_rest["custom_fields"]["repec:settings"]["opt_in_generation"]
    assert old_gen

    disable_payload = dict(before_rest)
    disable_payload["custom_fields"] = {
        "repec:settings": {
            **before_rest["custom_fields"]["repec:settings"],
            "enabled": False,
        }
    }
    current_communities.service.update(
        community_owner.identity, community.id, disable_payload
    )

    reenable_payload = dict(disable_payload)
    reenable_payload["custom_fields"] = {
        "repec:settings": {
            "enabled": True,
            "archive_code": "znd",
            "maintainer_email": "econ-maint@example.org",
            "paper_series_code": "wpaper",
            "software_series_code": "esoftw",
            "dataset_series_type": "ReDIF-Software",
            "opt_in_generation": old_gen,  # Forged old generation must be ignored
        }
    }
    after_rest = current_communities.service.update(
        community_owner.identity, community.id, reenable_payload
    ).to_dict()
    new_gen = after_rest["custom_fields"]["repec:settings"]["opt_in_generation"]
    assert new_gen and new_gen != old_gen
    assert crawler_client.get(f"/communities/{slug1}/RePEc/").status_code == 404

    export_repec(community_slug=slug1)
    assert crawler_client.get(f"/communities/{slug1}/RePEc/").status_code == 200


def test_community_sql_prefix_escaping_with_underscore_slugs(
    running_app,
    app,
    community_type_record,
    community_owner,
    minimal_record,
    monkeypatch,
):
    """Underscores in community slugs are matched literally, never as SQL wildcards."""
    _verify_owner(community_owner)
    bucket_id = uuid4()
    monkeypatch.setitem(app.config, "REPEC_BUCKET_UUID", bucket_id)
    monkeypatch.setitem(app.config, "REPEC_ARCHIVES", {})
    monkeypatch.setitem(app.config, "REPEC_COMMUNITY_OPT_IN_ENABLED", True)
    monkeypatch.setitem(app.config, "REPEC_REQUIRE_VERIFIED_COMMUNITY", True)
    monkeypatch.setitem(app.config, "SITE_UI_URL", "https://zenodo.org")

    c_under = current_communities.service.create(
        community_owner.identity,
        {
            "slug": "econ_a",
            "access": {"visibility": "public", "review_policy": "open"},
            "metadata": {"title": "Econ Underscore", "type": {"id": "topic"}},
            "custom_fields": {
                "repec:settings": {
                    "enabled": True,
                    "archive_code": "znd",
                    "maintainer_email": "u@example.org",
                    "paper_series_code": "wpaper",
                }
            },
        },
    )
    c_plain = current_communities.service.create(
        community_owner.identity,
        {
            "slug": "econxa",
            "access": {"visibility": "public", "review_policy": "open"},
            "metadata": {"title": "Econ Plain", "type": {"id": "topic"}},
            "custom_fields": {
                "repec:settings": {
                    "enabled": True,
                    "archive_code": "znd",
                    "maintainer_email": "p@example.org",
                    "paper_series_code": "wpaper",
                }
            },
        },
    )

    _publish_with_file(
        minimal_record,
        c_under,
        title="Underscore Paper",
        rtype="publication",
        pub_date="2025-05-01",
        filename="u.pdf",
        content=b"%PDF-1.4 u",
    )
    _publish_with_file(
        minimal_record,
        c_plain,
        title="Plain Paper",
        rtype="publication",
        pub_date="2025-06-01",
        filename="p.pdf",
        content=b"%PDF-1.4 p",
    )

    export_repec()

    # Age econxa's blobs past the cleanup cutoff and mutate econ_a's snapshot so
    # econ_a's re-export actively runs the prefix sweep; without autoescape=True,
    # SQL LIKE 'communities/econ_a/%' would match and delete econxa's aged blobs.
    aged_ts = datetime.now(timezone.utc) - timedelta(
        seconds=app.config["REPEC_EXPORT_LOCK_TIMEOUT"] + 300
    )
    updated_count = (
        db.session.query(ObjectVersion)
        .filter(
            ObjectVersion.bucket_id == bucket_id,
            ObjectVersion.key.startswith(
                "communities/econxa/znd/blobs/", autoescape=True
            ),
        )
        .update({"updated": aged_ts}, synchronize_session=False)
    )
    assert updated_count >= 1
    db.session.commit()
    db.session.expire_all()

    _publish_with_file(
        minimal_record,
        c_under,
        title="Underscore Paper Two",
        rtype="publication",
        pub_date="2025-07-01",
        filename="u2.pdf",
        content=b"%PDF-1.4 u2",
    )

    export_repec(community_slug="econ_a")
    crawler = app.test_client()
    res_under = crawler.get("/communities/econ_a/RePEc/znd/wpaper/wpaper_2025.redif")
    assert res_under.status_code == 200
    assert "Underscore Paper Two" in res_under.get_data(as_text=True)
    res_plain = crawler.get("/communities/econxa/RePEc/znd/wpaper/wpaper_2025.redif")
    assert res_plain.status_code == 200
    assert "Plain Paper" in res_plain.get_data(as_text=True)
