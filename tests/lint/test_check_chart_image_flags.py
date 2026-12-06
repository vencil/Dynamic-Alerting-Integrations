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
from _go_build import go_build_argv  # #3425: build flags in one place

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


def test_a_released_pin_missing_only_locally_is_a_caller_error(repo: Path) -> None:
    """A clone without tags must not read a released pin as "no release
    builds that image": exporter/v1.0.0 is on origin, so fetch the tags."""
    _commit(repo, _NEW_MAIN, "1.1.0", "bump chart only")
    _git(repo, "tag", "-d", "exporter/v1.0.0")
    with pytest.raises(gate.CallerError, match="fetch tags"):
        gate.check(repo, f"{_IMAGE}:v1.0.0", _ARGS)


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


@pytest.mark.parametrize("line", [
    'flag.Lookup("decoy")',                          # names a flag, registers none
    'flag.Set("decoy", "1")',
    '// flag.StringVar(&v, "decoy", "", "")',        # a comment
    '/* flag.Bool("decoy", false, "") */',
    'x := "flag.String(\\"decoy\\", \\"\\", \\"\\")"',  # inside a string
    'x := `flag.String("decoy", "", "")`',          # inside a raw string
    'fs.StringVar(&v, "decoy", "", "")',             # another FlagSet
])
def test_what_is_not_a_command_line_registration_does_not_count(line: str) -> None:
    """Each of these names `decoy` without registering it on the command line
    the exporter parses; counting it would pass an image that exits."""
    text = 'package main\nfunc main() {\n\t' + line + '\n\tflag.String("real", "", "")\n}\n'
    assert gate.registered_flags([text]) == {"real"}


def test_the_gate_reads_the_flags_the_exporter_actually_has(tmp_path: Path) -> None:
    """Independent of the gate's reading: build the exporter and take its
    flags from its own `-h`. Every flag it prints is one the gate reads, and
    the gate reads no other."""
    if shutil.which("go") is None:
        pytest.fail("needs go: the exporter is built to ask it for its flags")
    exe = tmp_path / "exporter"
    subprocess.run(go_build_argv(str(_REPO_ROOT / gate.APP_DIR), ".", str(exe)),
                   check=True, capture_output=True, timeout=600)
    usage = subprocess.run([str(exe), "-h"], capture_output=True, text=True,
                           encoding="utf-8", timeout=60).stderr
    import re
    actual = set(re.findall(r"^  -(\S+)", usage, re.MULTILINE))
    app = _REPO_ROOT / gate.APP_DIR
    texts = [p.read_text(encoding="utf-8") for p in sorted(app.glob("*.go"))
             if not p.name.endswith("_test.go")]
    assert "config-decode-dir" in actual
    assert gate.registered_flags(texts) == actual


@pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")
def test_the_default_render_of_this_chart_passes_the_decode_flag(da_crdecode_env) -> None:
    """The input the cases above stand in for: this chart's default render
    runs the exporter container with -config-decode-dir."""
    image, args = gate.rendered_container(_REPO_ROOT)
    assert image.startswith(_IMAGE + ":")
    assert "config-decode-dir" in gate.passed_flags(args)


def test_the_exporter_release_job_runs_the_gate_before_it_packages_the_chart():
    """#4570: `make pre-tag` is a local step a tag can be pushed without; the
    `release-exporter` job asks the same question before the chart is
    packaged, with the helm, Go (da-crdecode) and tags it needs in place."""
    import yaml  # noqa: PLC0415
    wf = yaml.safe_load((_REPO_ROOT / ".github/workflows/release.yaml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["release-exporter"]["steps"]

    def at(pred) -> int:
        hits = [i for i, s in enumerate(steps) if pred(s)]
        assert len(hits) == 1, hits
        return hits[0]

    gate_at = at(lambda s: "make chart-image-flags" in str(s.get("run", "")))
    assert "git fetch --quiet --tags origin" in steps[gate_at]["run"]
    assert at(lambda s: str(s.get("uses", "")).startswith("azure/setup-helm@")) < gate_at
    assert at(lambda s: str(s.get("uses", "")).startswith("actions/setup-go@")) < gate_at
    assert gate_at < at(lambda s: "helm package helm/threshold-exporter" in str(s.get("run", "")))
