"""scripts/tools/dx/toolchain_fixup.py — what a Renovate toolchain PR cannot write (#5052).

Offline: the download is a stand-in, the repo a tmp tree holding one pin file
and the mirror's file.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "toolchain_fixup", _REPO / "scripts" / "tools" / "dx" / "toolchain_fixup.py")
fixup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixup)

_OLD, _NEW = "a" * 64, "b" * 64
_PIN = ("# renovate: datasource=docker depName=rhysd/actionlint\n"
        "ACTIONLINT_VERSION=1.8.0\n"
        f"ACTIONLINT_SHA256={_OLD}\n"
        "ACTIONLINT_URL=https://example.invalid/v${ACTIONLINT_VERSION}/a.tgz\n")
_HOOK = "repos:\n  - repo: https://github.com/rhysd/actionlint\n    rev: v1.7.12\n    hooks: []\n"


def _tree(tmp_path: Path, pin: str = _PIN, hook: str = _HOOK) -> Path:
    (tmp_path / "toolchain").mkdir()
    (tmp_path / "toolchain" / "actionlint.env").write_text(pin, encoding="utf-8")
    (tmp_path / ".pre-commit-config.yaml").write_text(hook, encoding="utf-8")
    return tmp_path


def test_a_bump_gets_the_served_checksum_and_its_mirror(tmp_path):
    repo = _tree(tmp_path)
    urls = []

    writes = dict(fixup.plan(repo, ["actionlint"], dry_run=False,
                             fetch=lambda url: urls.append(url) or _NEW))

    assert urls == ["https://example.invalid/v1.8.0/a.tgz"]
    assert f"ACTIONLINT_SHA256={_NEW}\n" in writes[repo / "toolchain" / "actionlint.env"]
    assert "    rev: v1.8.0\n" in writes[repo / ".pre-commit-config.yaml"]


def test_nothing_moves_when_the_pin_is_already_right(tmp_path):
    repo = _tree(tmp_path, hook=_HOOK.replace("v1.7.12", "v1.8.0"))
    assert fixup.plan(repo, ["actionlint"], dry_run=False, fetch=lambda url: _OLD) == []


def test_a_dry_run_downloads_and_writes_nothing(tmp_path):
    repo = _tree(tmp_path)

    def no_network(url):
        raise AssertionError("a dry run fetched " + url)

    assert fixup.plan(repo, ["actionlint"], dry_run=True, fetch=no_network) == []


@pytest.mark.parametrize("hook", ["repos: []\n", _HOOK + _HOOK.removeprefix("repos:\n")])
def test_a_mirror_not_found_exactly_once_is_an_error(tmp_path, hook):
    repo = _tree(tmp_path, hook=hook)
    with pytest.raises(fixup.FixupError):
        fixup.plan(repo, ["actionlint"], dry_run=False, fetch=lambda url: _OLD)


def test_a_pin_file_out_of_format_is_an_error(tmp_path):
    repo = _tree(tmp_path, pin='ACTIONLINT_VERSION="1.8.0"\n')
    with pytest.raises(fixup.FixupError):
        fixup.plan(repo, ["actionlint"], dry_run=True)


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_second_checksum_it_cannot_recompute_is_refused(tmp_path, dry_run):
    # promtool's pin carries the arm64 tarball's sha too: rewriting only the
    # amd64 one would leave arm64 on the old version.
    repo = _tree(tmp_path, pin=_PIN + f"ACTIONLINT_ARM64_SHA256={_OLD}\n")

    def no_network(url):
        raise AssertionError("fetched " + url + " before refusing")

    with pytest.raises(fixup.FixupError, match="ACTIONLINT_ARM64_SHA256"):
        fixup.plan(repo, ["actionlint"], dry_run=dry_run, fetch=no_network)


def test_a_non_https_url_is_refused():
    with pytest.raises(fixup.FixupError):
        fixup.fetch_sha256("http://example.invalid/a.tgz")


def test_a_refused_target_is_rc2_one_line(tmp_path, monkeypatch, capsys):
    """A write the artifact entry refuses ends at `main` as rc 2 and one line
    naming the file, never a traceback; nothing is written."""
    import sys
    from _lib_output import OutputWriteError
    repo = _tree(tmp_path)
    before = (repo / ".pre-commit-config.yaml").read_bytes()

    def refuse(items, **kw):
        path = next(iter(items))[0]
        raise OutputWriteError(path, OSError(13, "Permission denied"))
    monkeypatch.setattr(fixup, "write_repo_artifacts", refuse)
    monkeypatch.setattr(fixup, "require_project_root", lambda _d: repo)
    monkeypatch.setattr(fixup, "fetch_sha256", lambda url: _NEW)
    monkeypatch.setattr(sys, "argv", ["toolchain_fixup.py", "--tool", "actionlint"])
    with pytest.raises(SystemExit) as exc:
        fixup.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert len(err.strip().splitlines()) == 1 and err.startswith("ERROR: cannot write "), err
    assert (repo / ".pre-commit-config.yaml").read_bytes() == before
