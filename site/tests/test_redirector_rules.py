# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Static checks for the legacy URL redirector rules in the config.

The config module is parsed with ``ast`` (instead of imported) so that these
checks do not require the full Invenio application.
"""

import ast
from pathlib import Path

CONFIG_PATH = Path(__file__).parents[1] / "zenodo_rdm" / "config.py"


def _redirector_rule_sources():
    """Return a mapping of rule name to ``source`` of ``REDIRECTOR_RULES``."""
    tree = ast.parse(CONFIG_PATH.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "REDIRECTOR_RULES" for t in node.targets
        ):
            rules = {}
            for key, value in zip(node.value.keys, node.value.values):
                for k, v in zip(value.keys, value.values):
                    if isinstance(k, ast.Constant) and k.value == "source":
                        rules[key.value] = ast.literal_eval(v)
            return rules
    raise AssertionError("REDIRECTOR_RULES not found in config")


def _redirector_rule_target_names():
    """Return a mapping of rule name to ``target`` function name."""
    tree = ast.parse(CONFIG_PATH.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "REDIRECTOR_RULES" for t in node.targets
        ):
            targets = {}
            for key, value in zip(node.value.keys, node.value.values):
                for k, v in zip(value.keys, value.values):
                    if (
                        isinstance(k, ast.Constant)
                        and k.value == "target"
                        and isinstance(v, ast.Name)
                    ):
                        targets[key.value] = v.id
            return targets
    raise AssertionError("REDIRECTOR_RULES not found in config")


def test_github_latest_doi_rules_use_badge_prefix():
    """Latest-DOI badge links live under ``/badge/latestdoi/`` (not 404)."""
    sources = _redirector_rule_sources()
    assert sources["redirect_github_latest_doi"] == "/badge/latestdoi/<int:github_id>"
    assert sources["redirect_github_latest_doi_legacy"] == (
        "/badge/latestdoi/<int:user_id>/<path:repo_name>"
    )


def test_legacy_unprefixed_latest_doi_paths_still_registered():
    """Old ``/latestdoi/...`` links still resolve to the same view functions."""
    sources = _redirector_rule_sources()
    targets = _redirector_rule_target_names()
    assert sources["redirect_github_latest_doi_unprefixed"] == "/latestdoi/<int:github_id>"
    assert sources["redirect_github_latest_doi_legacy_unprefixed"] == (
        "/latestdoi/<int:user_id>/<path:repo_name>"
    )
    assert (
        targets["redirect_github_latest_doi_unprefixed"]
        == targets["redirect_github_latest_doi"]
        == "redirect_github_latest_doi"
    )
    assert (
        targets["redirect_github_latest_doi_legacy_unprefixed"]
        == targets["redirect_github_latest_doi_legacy"]
        == "redirect_github_latest_doi_legacy"
    )
