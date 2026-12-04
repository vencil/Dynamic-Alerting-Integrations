"""scripts/ops/worktree_deps.sh (#3984): a `git worktree add` tree gets the
npm dependencies its hooks need without a second download.

Each case builds a real main checkout and a real worktree of it under
tmp_path, with a stub `npm` on PATH that records its calls and writes the
marker npm writes (`node_modules/.package-lock.json`), so what is measured is
the script's choice: up to date / hard link / `npm ci`.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "ops" / "worktree_deps.sh"
_BASH = shutil.which("bash")
_PKGS = ("tools/portal", "tests/e2e")

pytestmark = pytest.mark.skipif(_BASH is None or os.name == "nt",
                                reason="needs bash and POSIX hard links")

_NPM_STUB = """#!/bin/sh
echo "npm $* in $PWD" >> "$NPM_LOG"
[ -n "$NPM_FAIL" ] && exit 7
mkdir -p node_modules && echo installed > node_modules/.package-lock.json
"""


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   encoding="utf-8", timeout=60)


def _install(pkg: Path) -> None:
    """node_modules as an install leaves it: a module and the marker."""
    (pkg / "node_modules" / "mod").mkdir(parents=True)
    (pkg / "node_modules" / "mod" / "index.js").write_text("x\n", encoding="utf-8")
    (pkg / "node_modules" / ".package-lock.json").write_text("{}\n", encoding="utf-8")


@pytest.fixture
def trees(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q")
    _git(main, "config", "user.email", "t@example.invalid")
    _git(main, "config", "user.name", "t")
    (main / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    for rel in _PKGS:
        pkg = main / rel
        pkg.mkdir(parents=True)
        (pkg / "package-lock.json").write_text('{"lock": 1}\n', encoding="utf-8")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "init")
    for rel in _PKGS:
        _install(main / rel)
        # The main checkout was installed long ago; the worktree's files are
        # checked out now, so its package-lock.json is newer than the main
        # checkout's marker — what a linked marker would carry over.
        for f in (main / rel / "package-lock.json", main / rel / "node_modules" / ".package-lock.json"):
            os.utime(f, (1_000_000_000, 1_000_000_000))
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", str(wt))
    bindir = tmp_path / "bin"
    bindir.mkdir()
    npm = bindir / "npm"
    npm.write_text(_NPM_STUB, encoding="utf-8")
    npm.chmod(0o755)
    return main, wt, bindir, tmp_path / "npm.log"


def _run(cwd, bindir, log, **env):
    full = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "NPM_LOG": str(log), **env}
    return subprocess.run([_BASH, str(_SCRIPT)], cwd=cwd, capture_output=True,
                          encoding="utf-8", env=full, timeout=60)


def _npm_calls(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_same_lockfile_is_hard_linked_and_then_up_to_date(trees):
    main, wt, bindir, log = trees
    proc = _run(wt, bindir, log)
    assert proc.returncode == 0, proc.stderr
    assert _npm_calls(log) == []
    for rel in _PKGS:
        assert "hard-linked" in proc.stdout
        got = wt / rel / "node_modules" / "mod" / "index.js"
        assert got.stat().st_ino == (main / rel / "node_modules" / "mod" / "index.js").stat().st_ino
        # The marker is a copy, newer than the tree's package-lock.json, so
        # the next run (and `make portal-deps`) takes the install as current.
        marker = wt / rel / "node_modules" / ".package-lock.json"
        assert marker.stat().st_ino != (main / rel / "node_modules" / ".package-lock.json").stat().st_ino
        assert marker.stat().st_mtime >= (wt / rel / "package-lock.json").stat().st_mtime
    again = _run(wt, bindir, log)
    assert again.returncode == 0 and again.stdout.count("is up to date") == 2, again.stdout
    assert _npm_calls(log) == []


def test_a_different_lockfile_is_installed_not_linked(trees):
    main, wt, bindir, log = trees
    (wt / "tests/e2e/package-lock.json").write_text('{"lock": 2}\n', encoding="utf-8")
    proc = _run(wt, bindir, log)
    assert proc.returncode == 0, proc.stderr
    calls = _npm_calls(log)
    assert len(calls) == 1 and calls[0].startswith("npm ci ") and calls[0].endswith("/tests/e2e")
    assert not (wt / "tests/e2e/node_modules/mod").exists()
    assert (wt / "tools/portal/node_modules/mod/index.js").exists()  # still linked


def test_a_node_modules_symlink_to_the_main_checkout_is_not_installed_through(trees):
    """npm ci empties what a node_modules link points at: the link goes first."""
    from _platform_fs import symlink_or_skip
    main, wt, bindir, log = trees
    rel = "tests/e2e"
    symlink_or_skip(main / rel / "node_modules", wt / rel / "node_modules")
    (wt / rel / "package-lock.json").write_text('{"lock": 2}\n', encoding="utf-8")
    proc = _run(wt, bindir, log)
    assert proc.returncode == 0, proc.stderr
    assert (main / rel / "node_modules" / ".package-lock.json").read_text(encoding="utf-8") == "{}\n"
    assert not (wt / rel / "node_modules").is_symlink()
    assert (wt / rel / "node_modules" / ".package-lock.json").read_text(encoding="utf-8") == "installed\n"


def test_a_stale_main_checkout_is_not_linked_from(trees):
    main, wt, bindir, log = trees
    for rel in _PKGS:
        shutil.rmtree(main / rel / "node_modules")
    proc = _run(wt, bindir, log)
    assert proc.returncode == 0, proc.stderr
    assert len(_npm_calls(log)) == 2 and "hard-linked" not in proc.stdout


def test_a_main_checkout_whose_install_is_older_than_its_lockfile_is_not_linked_from(trees):
    """Its node_modules exists but is stale: linking it would carry the old
    modules over under a fresh marker that calls them current."""
    main, wt, bindir, log = trees
    for rel in _PKGS:
        os.utime(main / rel / "package-lock.json", (2_000_000_000, 2_000_000_000))
    proc = _run(wt, bindir, log)
    assert proc.returncode == 0, proc.stderr
    assert len(_npm_calls(log)) == 2 and "hard-linked" not in proc.stdout
    assert not (wt / "tools/portal/node_modules/mod").exists()


def test_in_the_main_checkout_it_installs_what_is_missing(trees):
    main, _wt, bindir, log = trees
    shutil.rmtree(main / "tests/e2e/node_modules")
    proc = _run(main, bindir, log)
    assert proc.returncode == 0, proc.stderr
    calls = _npm_calls(log)
    assert len(calls) == 1 and calls[0].endswith("/main/tests/e2e")


def test_a_failed_install_is_non_zero_and_named(trees):
    main, wt, bindir, log = trees
    (wt / "tools/portal/package-lock.json").write_text('{"lock": 3}\n', encoding="utf-8")
    proc = _run(wt, bindir, log, NPM_FAIL="1")
    assert proc.returncode != 0
    assert "npm ci failed in tools/portal" in proc.stderr
