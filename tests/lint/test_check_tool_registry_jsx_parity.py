"""check_tool_registry_jsx_parity.py: a registry `file:` is a real tool file (#4783 W3.1).

The portal build bundles each tool from its registry `file:` (relative to the
repo root), so a `file:` that does not exist, or lies outside tools/portal/src/,
breaks every consumer's build. Before W3.1 the paths were relative to
tools/portal/src/ and none of them existed as written.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import check_tool_registry_jsx_parity as parity

TOOL = "tools/portal/src/interactive/tools/a.jsx"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "tools/portal/src/interactive/tools").mkdir(parents=True)
    (tmp_path / TOOL).write_text("export default function A() {}\n", encoding="utf-8")
    (tmp_path / "docs/assets").mkdir(parents=True)
    monkeypatch.setattr(parity, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(parity, "JSX_ROOT", tmp_path / "tools/portal/src")
    monkeypatch.setattr(parity, "REGISTRY", tmp_path / "docs/assets/tool-registry.yaml")
    monkeypatch.setattr("sys.argv", ["check_tool_registry_jsx_parity.py"])
    return tmp_path


def _run(repo: Path, file: str, capsys) -> tuple[int, str]:
    (repo / "docs/assets/tool-registry.yaml").write_text(
        f"tools:\n- key: a\n  file: {file}\n", encoding="utf-8")
    rc = parity.main()
    return rc, capsys.readouterr().out


def test_an_existing_repo_relative_file_passes(repo, capsys):
    rc, out = _run(repo, TOOL, capsys)
    assert rc == 0, out


@pytest.mark.parametrize("file, why", [
    ("tools/portal/src/interactive/tools/missing.jsx", "does not exist"),
    # The pre-W3.1 form: relative to tools/portal/src/, not to the repo root.
    ("interactive/tools/a.jsx", "not under tools/portal/src/"),
    ("docs/assets/tool-registry.yaml", "not under tools/portal/src/"),
])
def test_a_file_the_build_cannot_bundle_fails(repo, capsys, file, why):
    rc, out = _run(repo, file, capsys)
    assert rc == 1
    assert why in out, out


def test_the_real_registry_passes(capsys, monkeypatch):
    monkeypatch.setattr("sys.argv", ["check_tool_registry_jsx_parity.py"])
    assert parity.main() == 0, capsys.readouterr().out
