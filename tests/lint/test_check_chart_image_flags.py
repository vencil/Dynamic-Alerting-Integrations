"""Tests for scripts/tools/lint/check_chart_image_flags.py (#4477).

The gate stops a release whose threshold-exporter chart, rendered with its
default values, passes the exporter a flag the image it pins does not
register (`thresholdConfig.pathEncoded` adds `-config-decode-dir`, which no
exporter before #4266 knows). Each case builds a throwaway git repo with an
`origin`, so the tag lookups and `git show` run for real; the render is
handed in, so these cases need no helm. The last case renders this checkout's
chart, the one input the cases above stand in for.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
# ⛔ One literal path string, so scripts/tools/dx/verify_diff.py maps a change
# to the gate onto this module.
_GATE = _REPO_ROOT / "scripts/tools/lint/check_chart_image_flags.py"

sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools"))

import check_chart_image_flags as gate  # noqa: E402

_IMAGE = "ghcr.io/vencil/threshold-exporter"
_OLD_MAIN = ('package main\nfunc main() {\n'
             '\tflag.StringVar(&configDir, "config-dir", "", "x")\n'
             '\tflag.DurationVar(&reloadInterval, "reload-interval", 0, "x")\n}\n')
_NEW_MAIN = _OLD_MAIN.replace(
    '}\n', '\tflag.StringVar(&configDecodeDir, "config-decode-dir", "", "x")\n}\n')
_ARGS = ["-config-dir", "/etc/conf.d", "-config-decode-dir", "/var/run/conf.d",
         "-reload-interval", "30s"]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8",
        timeout=60).stdout


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(root: Path, main_go: str, chart_version: str, msg: str) -> None:
    _write(root, f"{gate.APP_DIR}/main.go", main_go)
    _write(root, f"{gate.CHART_DIR}/Chart.yaml",
           f'name: threshold-exporter\nversion: {chart_version}\nappVersion: "{chart_version}"\n')
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", msg)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """exporter/v1.0.0 is released without -config-decode-dir; HEAD adds it
    and the chart version is still 1.0.0."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-q", str(root))
    _git(root, "remote", "add", "origin", str(origin))
    _commit(root, _OLD_MAIN, "1.0.0", "c1")
    _git(root, "tag", "exporter/v1.0.0")
    _write(root, f"{gate.APP_DIR}/decode_test.go",
           'package main\nfunc init() { flag.String("test-only", "", "") }\n')
    _commit(root, _NEW_MAIN, "1.0.0", "c2: decode flag")
    _git(root, "push", "-q", "origin", "HEAD:refs/heads/main", "--tags")
    return root


def test_released_image_without_the_flag_is_a_finding(repo: Path) -> None:
    rc, lines = gate.check(repo, f"{_IMAGE}:v1.0.0", _ARGS)
    assert rc == gate.EXIT_VIOLATION
    assert "exporter/v1.0.0" in lines[0]
    assert lines[1:] == ["  unknown flag: -config-decode-dir"]


def test_the_version_this_release_cuts_is_judged_by_head(repo: Path) -> None:
    _commit(repo, _NEW_MAIN, "1.1.0", "bump chart")
    rc, lines = gate.check(repo, f"{_IMAGE}:v1.1.0", _ARGS)
    assert rc == gate.EXIT_OK, lines
    assert "HEAD" in lines[0]


def test_head_without_the_flag_is_still_a_finding(repo: Path) -> None:
    _commit(repo, _OLD_MAIN, "1.1.0", "bump chart, flag gone")
    rc, lines = gate.check(repo, f"{_IMAGE}:v1.1.0", _ARGS)
    assert rc == gate.EXIT_VIOLATION
    assert lines[1:] == ["  unknown flag: -config-decode-dir"]


def test_a_flag_registered_only_in_a_test_file_does_not_count(repo: Path) -> None:
    _commit(repo, _NEW_MAIN, "1.1.0", "bump chart")
    rc, lines = gate.check(repo, f"{_IMAGE}:v1.1.0", ["-test-only", "x"])
    assert rc == gate.EXIT_VIOLATION
    assert lines[1:] == ["  unknown flag: -test-only"]


def test_released_image_with_every_flag_is_clean(repo: Path) -> None:
    rc, lines = gate.check(repo, f"{_IMAGE}:v1.0.0", ["-config-dir", "/x", "-reload-interval=30s"])
    assert rc == gate.EXIT_OK, lines


def test_an_untagged_pin_other_than_the_chart_version_is_a_finding(repo: Path) -> None:
    rc, lines = gate.check(repo, f"{_IMAGE}:v0.9.0", _ARGS)
    assert rc == gate.EXIT_VIOLATION
    assert "no release builds" in lines[0]


@pytest.mark.parametrize("image", [
    "ghcr.io/vencil/threshold-exporter:dev",
    "ghcr.io/vencil/threshold-exporter@sha256:" + "0" * 64,
    "example.com/other:v1.0.0",
])
def test_a_pin_no_tag_can_answer_for_is_a_finding(repo: Path, image: str) -> None:
    rc, _ = gate.check(repo, image, _ARGS)
    assert rc == gate.EXIT_VIOLATION


def test_a_tag_on_origin_missing_here_is_a_caller_error(repo: Path) -> None:
    _commit(repo, _NEW_MAIN, "1.1.0", "bump chart")
    _git(repo, "tag", "exporter/v1.1.0")
    _git(repo, "push", "-q", "origin", "--tags")
    _git(repo, "tag", "-d", "exporter/v1.1.0")
    with pytest.raises(gate.CallerError, match="fetch tags"):
        gate.check(repo, f"{_IMAGE}:v1.1.0", _ARGS)


def test_passed_flags_reads_both_spellings() -> None:
    assert gate.passed_flags(["-a", "1", "--b=2", ":8080", "-a", "-", 3]) == ["a", "b"]


def test_registered_flags_reads_every_registration_form() -> None:
    text = ('flag.StringVar(&a, "a", "", "")\nflag.Bool("b", false, "")\n'
            'flag.Func("c", "", f)\nflag.Var(&v, "d", "")\n'
            'fs := flag.NewFlagSet("not-a-flag", flag.ExitOnError)\n')
    assert gate.registered_flags([text]) == {"a", "b", "c", "d"}


def test_the_regex_finds_every_flag_the_exporter_registers_today() -> None:
    """Every `flag.` registration call at HEAD's main package is read: the
    count of call sites a loose grep sees equals the names the gate keeps."""
    app = _REPO_ROOT / gate.APP_DIR
    texts = [p.read_text(encoding="utf-8") for p in sorted(app.glob("*.go"))
             if not p.name.endswith("_test.go")]
    import re
    loose = sum(len(re.findall(r'\bflag\.[A-Z]\w*(?<!NewFlagSet)\(\s*[^)]*?"', t))
                for t in texts)
    names = gate.registered_flags(texts)
    assert "config-decode-dir" in names
    assert len(names) == loose


@pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")
def test_the_default_render_of_this_chart_passes_the_decode_flag() -> None:
    """The input the cases above stand in for: this chart's default render
    runs the exporter container with -config-decode-dir."""
    image, args = gate.rendered_container(_REPO_ROOT)
    assert image.startswith(_IMAGE + ":")
    assert "config-decode-dir" in gate.passed_flags(args)
