"""test_tenant_log_query_allowlist_doc.py — the log-query endpoint list in the docs matches the chart

docs/integration/tenant-federation{,.en}.md tells tenants which VictoriaLogs
endpoints the federation gateway forwards. The list that decides it is
``victorialogs.allowedEndpoints`` in helm/federation-gateway/values.yaml; the
doc is a copy, so this test compares the two both ways, in each language:

  - the ``| 可用`` / ``| Available`` row: every backticked name after the prefix
    ``/select/logsql/`` is ``/select/logsql/<name>``, and the set equals
    allowedEndpoints;
  - the ``| **不支援**`` / ``| **Not supported**`` row: every backticked ``/select/...`` path in it is
    not in allowedEndpoints.

A render layer (helm CLI) checks what values.yaml's comment says about the
match: the rendered route regex accepts the endpoint with or without a
trailing slash, and rejects a sub-path and a sibling name.

NOT COVERED: the prose around the table.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
import _helm

_CHART = "helm/federation-gateway"
_VALUES = "helm/federation-gateway/values.yaml"
_PREFIX = "/select/logsql/"
#: doc -> (start of the allowed row, what precedes its names, start of the refused row)
_DOCS = {
    "docs/integration/tenant-federation.md":
        ("| 可用", f"`{_PREFIX}` 下的", "| **不支援**"),
    "docs/integration/tenant-federation.en.md":
        ("| Available", f"Under `{_PREFIX}`:", "| **Not supported**"),
}

_needs_helm = pytest.mark.needs_helm


@pytest.fixture(scope="module")
def repo_root() -> Path:
    return Path(__file__).parent.parent.parent


@pytest.fixture(scope="module")
def allowed(repo_root: Path) -> list[str]:
    values = yaml.safe_load((repo_root / _VALUES).read_text(encoding="utf-8"))
    eps = values["victorialogs"]["allowedEndpoints"]
    assert eps, "victorialogs.allowedEndpoints is empty"
    return eps


def _doc_row(repo_root: Path, doc: str, start: str) -> str:
    rows = [ln for ln in (repo_root / doc).read_text(encoding="utf-8").splitlines()
            if ln.startswith(start)]
    assert len(rows) == 1, f"{doc}: expected one row starting {start!r}, found {len(rows)}"
    return rows[0]


@pytest.mark.parametrize("doc", _DOCS)
def test_doc_lists_exactly_the_allowed_endpoints(repo_root: Path, allowed: list[str], doc: str):
    start, marker, _ = _DOCS[doc]
    row = _doc_row(repo_root, doc, start)
    assert marker in row, f"{doc}: the {start!r} row must name the endpoints after {marker!r}"
    names = re.findall(r"`([^`]+)`", row.split(marker, 1)[1])
    assert names, f"{doc}: no backticked endpoint names in the {start!r} row"
    bad = [n for n in names if not re.fullmatch(r"[a-z_]+", n)]
    assert not bad, f"{doc}: {start!r} row entries must be bare names under {_PREFIX}, got {bad}"
    listed = {_PREFIX + n for n in names}
    assert len(listed) == len(names), f"{doc}: the {start!r} row repeats a name"
    assert listed == set(allowed), (
        f"{doc} {start!r} row vs {_VALUES} allowedEndpoints — "
        f"only in doc: {sorted(listed - set(allowed))}, "
        f"only in values: {sorted(set(allowed) - listed)}"
    )


@pytest.mark.parametrize("doc", _DOCS)
def test_doc_unsupported_paths_are_not_allowed(repo_root: Path, allowed: list[str], doc: str):
    start = _DOCS[doc][2]
    paths = re.findall(r"`(/select/[^`]+)`", _doc_row(repo_root, doc, start))
    assert paths, f"{doc}: the {start!r} row names no /select/ path"
    assert not set(paths) & set(allowed), (
        f"{doc}: {start!r} lists allowed endpoints {sorted(set(paths) & set(allowed))}")


@_needs_helm
def test_rendered_routes_match_exact_path_only(repo_root: Path, allowed: list[str]):
    out = _helm.render(repo_root / _CHART, "--set", "mode=victorialogs",
                       "--set", "jwt.audience=tenant-federation-logs")
    assert out.returncode == 0, out.stderr
    regexes = re.findall(r'regex: "(\^/select/logsql/[^"]*)"', out.stdout)
    for ep in allowed:
        hits = [r for r in regexes if re.fullmatch(r, ep)]
        assert len(hits) == 1, f"{ep}: expected one rendered route regex matching it, got {hits}"
        rx = hits[0]
        assert re.fullmatch(rx, ep + "/"), f"{rx} rejects {ep}/"
        assert not re.fullmatch(rx, ep + "/foo"), f"{rx} accepts the sub-path {ep}/foo"
        assert not re.fullmatch(rx, ep + "_other"), f"{rx} accepts the sibling {ep}_other"
