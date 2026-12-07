# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the non-blocking orcha workflow polling helpers."""

import pytest
from invenio_checks.base import CheckPending

from zenodo_rdm.orcha.utils import (
    _poll_or_raise,
    _trigger_or_resume,
    run_compare_metadata_workflow,
    run_funding_relevance_workflow,
)


class FakeClient:
    """Fake orcha client that records calls instead of making HTTP requests."""

    def __init__(self, workflow_id, statuses):
        """`statuses` is a list of status dicts, returned in order by get_workflow."""
        self.workflow_id = workflow_id
        self.statuses = list(statuses)
        self.trigger_calls = 0

    def trigger_workflow(self, payload, token):
        """Pretend to trigger a workflow, returning a fixed id."""
        self.trigger_calls += 1
        return {"public_id": self.workflow_id}

    def get_workflow(self, workflow_id, token):
        """Pop and return the next queued status."""
        return self.statuses.pop(0)


@pytest.fixture(autouse=True)
def _orcha_dev_mode(app):
    """Use ORCHA dev mode."""
    app.config["RDM_ORCHA_DEV_MODE"] = True


def test_poll_or_raise_raises_check_pending_while_running():
    """Still-running workflows raise CheckPending, carrying state forward."""
    client = FakeClient("wf-1", [{"status": "running"}])
    with pytest.raises(CheckPending) as exc_info:
        _poll_or_raise(client, "wf-1", {"foo": "bar"})
    assert exc_info.value.state == {"foo": "bar", "orcha_workflow_id": "wf-1"}


def test_poll_or_raise_returns_terminal_result():
    """A finished workflow returns (status, result) instead of raising."""
    client = FakeClient("wf-1", [{"status": "error"}])
    assert _poll_or_raise(client, "wf-1", None) == ("error", {"workflow_id": "wf-1"})


def test_trigger_or_resume_triggers_only_once():
    """Resuming from state with an existing workflow id skips re-triggering."""
    client = FakeClient("wf-1", [])

    workflow_id = _trigger_or_resume(client, "token", {"a": 1}, None)
    assert workflow_id == "wf-1"
    assert client.trigger_calls == 1

    resumed_id = _trigger_or_resume(
        client, "token", {"a": 1}, {"orcha_workflow_id": "wf-1"}
    )
    assert resumed_id == "wf-1"
    assert client.trigger_calls == 1


def test_run_compare_metadata_workflow_resumes_from_state(mocker):
    """A pending compare_metadata run resumes without re-triggering the workflow."""
    client = FakeClient("wf-1", [{"status": "running"}])
    mocker.patch(
        "zenodo_rdm.orcha.utils._get_orcha_client_token",
        return_value=(client, "token"),
    )
    mocker.patch(
        "zenodo_rdm.orcha.utils._file_download_url",
        return_value="https://example.org/file",
    )

    with pytest.raises(CheckPending) as exc_info:
        run_compare_metadata_workflow("pid123", "file.pdf", {"title": "x"})
    assert client.trigger_calls == 1
    state = exc_info.value.state

    client.statuses.append({"status": "success", "result": {"describes_file": True}})
    status, result = run_compare_metadata_workflow(
        "pid123", "file.pdf", {"title": "x"}, state=state
    )
    assert status == "success"
    assert result["describes_file"] is True
    assert client.trigger_calls == 1  # not re-triggered


def test_run_funding_relevance_workflow_resumes_from_state(mocker):
    """A pending funding-relevance run resumes without re-triggering the workflow."""
    client = FakeClient("wf-1", [{"status": "running"}])
    mocker.patch(
        "zenodo_rdm.orcha.utils._get_orcha_client_token",
        return_value=(client, "token"),
    )

    with pytest.raises(CheckPending) as exc_info:
        run_funding_relevance_workflow({"title": "x"}, "award")
    assert client.trigger_calls == 1
    state = exc_info.value.state

    client.statuses.append({"status": "success", "result": {"match": True}})
    result = run_funding_relevance_workflow(
        {"title": "x"}, "award", state=state
    )
    assert result["match"] is True
    assert client.trigger_calls == 1  # not re-triggered
