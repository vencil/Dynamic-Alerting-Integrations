"""The mkdocs bridge leaves no copy behind, whether the build succeeds or not (#4251).

``scripts/mkdocs/rule_packs_bridge.py`` copies the repo root's rule-pack pages
into ``docs/rule-packs/`` for the length of a build. A copy left after a failed
build is gitignored, so ``git status`` does not show it, and readers of
``docs/`` took its stale front matter for the repo's.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

import _lib_site_pages  # noqa: E402
from _platform_fs import require_posix_modes, symlink_or_skip  # noqa: E402


def _bridge():
    spec = importlib.util.spec_from_file_location("bridge_under_test", _lib_site_pages.BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree(tmp_path):
    (tmp_path / "rule-packs").mkdir()
    for name in _bridge().RULE_PACK_DOCS:
        (tmp_path / "rule-packs" / name).write_text(f"---\nversion: v9.9.9\n---\n# {name}\n",
                                                    encoding="utf-8")
    return {"config_file_path": str(tmp_path / "mkdocs.yml")}


def test_a_failed_build_leaves_no_copy(tmp_path):
    bridge = _bridge()
    config = _tree(tmp_path)
    bridge.on_pre_build(config)
    assert sorted(p.name for p in (tmp_path / "docs" / "rule-packs").iterdir()) == sorted(bridge.RULE_PACK_DOCS)
    bridge.on_build_error(error=RuntimeError("snippet missing"))
    assert not (tmp_path / "docs" / "rule-packs").exists()


def test_a_successful_build_leaves_no_copy(tmp_path):
    bridge = _bridge()
    config = _tree(tmp_path)
    bridge.on_pre_build(config)
    bridge.on_post_build(config)
    assert not (tmp_path / "docs" / "rule-packs").exists()


def test_a_copy_a_killed_build_left_is_not_served(tmp_path):
    """A build killed before either event leaves its copy; the next build
    starts from the source, not from what is on disk."""
    bridge = _bridge()
    config = _tree(tmp_path)
    stale = tmp_path / "docs" / "rule-packs"
    stale.mkdir(parents=True)
    (stale / "README.md").write_text("---\nversion: v1.12.0\n---\n", encoding="utf-8")
    (stale / "left-behind.md").write_text("stale\n", encoding="utf-8")
    bridge.on_pre_build(config)
    assert not (stale / "left-behind.md").exists()
    assert "v9.9.9" in (stale / "README.md").read_text(encoding="utf-8")


def test_the_site_page_list_is_the_bridges():
    assert [p.name for p in _lib_site_pages.bridged_pages()] == list(_bridge().RULE_PACK_DOCS)
    assert all(p.is_file() for p in _lib_site_pages.bridged_pages())


# ── #3981: the copy goes through the artifact entry ─────────────────────

def _sources(tmp_path):
    return {p.name: p.read_bytes() for p in (tmp_path / "rule-packs").iterdir()}


def test_the_retired_symlink_is_replaced_and_its_target_left_alone(tmp_path):
    """`docs/rule-packs -> ../rule-packs` (the layout before the bridge): the
    copy onto itself through the link was `SameFileError`, ending the build."""
    bridge = _bridge()
    config = _tree(tmp_path)
    before = _sources(tmp_path)
    (tmp_path / "docs").mkdir()
    symlink_or_skip("../rule-packs", tmp_path / "docs" / "rule-packs")
    bridge.on_pre_build(config)
    dest = tmp_path / "docs" / "rule-packs"
    assert dest.is_dir() and not dest.is_symlink()
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == before
    assert _sources(tmp_path) == before


def test_a_file_in_place_of_the_copy_is_replaced(tmp_path):
    """A Windows checkout made the retired symlink a 13-byte file: that was
    `FileExistsError`."""
    bridge = _bridge()
    config = _tree(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "rule-packs").write_text("../rule-packs", encoding="utf-8")
    bridge.on_pre_build(config)
    assert sorted(p.name for p in (tmp_path / "docs" / "rule-packs").iterdir()) == sorted(
        bridge.RULE_PACK_DOCS)


def test_the_copy_is_0644_whatever_the_source_mode(tmp_path):
    import os
    import stat
    require_posix_modes()
    bridge = _bridge()
    config = _tree(tmp_path)
    os.chmod(tmp_path / "rule-packs" / "README.md", 0o755)
    bridge.on_pre_build(config)
    got = stat.S_IMODE((tmp_path / "docs" / "rule-packs" / "README.md").stat().st_mode)
    assert got == 0o644


def test_a_copy_that_cannot_be_made_is_an_output_write_error(tmp_path):
    """`docs` is a file: the directory entry refuses, named — the build
    fails with the shared message, not a bare OSError — and no page is
    written anywhere."""
    import pytest
    import _lib_output
    bridge = _bridge()
    config = _tree(tmp_path)
    (tmp_path / "docs").write_text("not a directory", encoding="utf-8")
    with pytest.raises(_lib_output.OutputWriteError, match=r"docs[\\/]rule-packs"):
        bridge.on_pre_build(config)
    assert (tmp_path / "docs").read_text(encoding="utf-8") == "not a directory"


def test_the_hook_loaded_the_way_mkdocs_loads_it_writes_its_pages(tmp_path):
    """mkdocs puts the hook's directory on sys.path only while it loads the
    module, then restores sys.path; `_lib_output` imports its implementation
    modules when a page is written. Loaded the way mkdocs loads it, in a
    process that has not imported them yet, the hook still writes every page
    — not ModuleNotFoundError at the first write."""
    import os
    import subprocess
    import pytest
    pytest.importorskip("mkdocs.config.config_options")
    config = _tree(tmp_path)
    code = (
        "import sys\n"
        "from mkdocs.config.config_options import Hooks\n"
        f"tools = {str(ROOT / 'scripts' / 'tools')!r}\n"
        "sys.path[:] = [p for p in sys.path if p != tools]\n"
        f"hook = Hooks('hooks')._load_hook('bridge', {str(_lib_site_pages.BRIDGE)!r})\n"
        "assert tools not in sys.path\n"
        "assert '_lib_atomic_write' not in sys.modules\n"
        f"hook.on_pre_build({config!r})\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          encoding="utf-8", env=env, timeout=60, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert sorted(p.name for p in (tmp_path / "docs" / "rule-packs").iterdir()) == sorted(
        _bridge().RULE_PACK_DOCS)


def test_a_page_is_written_through_the_artifact_entry(tmp_path):
    """With umask 0 a plain write leaves 0666; the artifact entry's 0644 is
    what says the page went through it."""
    import os
    import stat
    require_posix_modes()
    bridge = _bridge()
    config = _tree(tmp_path)
    old = os.umask(0)
    try:
        bridge.on_pre_build(config)
    finally:
        os.umask(old)
    for name in bridge.RULE_PACK_DOCS:
        got = stat.S_IMODE((tmp_path / "docs" / "rule-packs" / name).stat().st_mode)
        assert got == 0o644, name


def test_the_copy_keeps_the_source_mtime(tmp_path):
    """`mkdocs build --dirty` rebuilds a page only when its source is newer
    than its copy: the copy keeps the source's mtime, as copy2 did."""
    import os
    bridge = _bridge()
    config = _tree(tmp_path)
    src = tmp_path / "rule-packs" / "README.md"
    os.utime(src, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
    bridge.on_pre_build(config)
    assert (tmp_path / "docs" / "rule-packs" / "README.md").stat().st_mtime_ns == \
        src.stat().st_mtime_ns


def test_repo_links_into_docs_become_site_links(tmp_path):
    """The source's links work on GitHub (`../docs/X.md`); served from
    docs/rule-packs/ the same page needs `../X.md`. Sibling links and prose
    that merely names the path stay as they are."""
    bridge = _bridge()
    config = _tree(tmp_path)
    src = tmp_path / "rule-packs" / "README.md"
    src.write_text("[h](../docs/index.md#a) [s](./ALERT-REFERENCE.md) `../docs/x`\n",
                   encoding="utf-8")
    bridge.on_pre_build(config)
    got = (tmp_path / "docs" / "rule-packs" / "README.md").read_text(encoding="utf-8")
    assert got == "[h](../index.md#a) [s](./ALERT-REFERENCE.md) `../docs/x`\n"
