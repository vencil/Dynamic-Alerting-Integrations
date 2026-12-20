"""scripts/ops/go_clock_shift.py — the shifted-clock toolchain of the weekly run (#4458).

The weekly clock-shift workflow is only worth anything if the clock it tests
with really moved. Two things can quietly undo that, and each has a test here:

* Go rewrites `func Now()` so the anchor line is gone or doubled. `patch`
  must then refuse (exit 1) instead of copying an unshifted toolchain.
* The edit lands but has no effect (wrong place, another GOROOT picked up).
  `probe` must then fail (exit 1): it compares what the built program says
  with the real clock plus the shift.

No real Go toolchain is copied: a fake GOROOT holds a time.go and, for
`probe`, a `bin/go` script standing in for `go run`.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ops" / "go_clock_shift.py"
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import go_clock_shift as gcs  # noqa: E402
from _platform_fs import symlink_or_skip  # noqa: E402
from _workflow_steps import load_workflow  # noqa: E402

# The shape of Go 1.26's Now(), trimmed to what the edit looks at.
NOW_GO = textwrap.dedent("""\
    package time

    func Now() Time {
    \tsec, nsec, mono := runtimeNow()
    \tif mono == 0 {
    \t\treturn Time{uint64(nsec), sec + unixToInternal, Local}
    \t}
    \treturn Time{hasMonotonic | uint64(sec)<<nsecShift | uint64(nsec), mono, Local}
    }

    func unixTime(sec int64, nsec int32) Time {
    \treturn Time{uint64(nsec), sec + unixToInternal, Local}
    }
    """)


def _run(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                          text=True, encoding="utf-8", timeout=120, check=False,
                          env=dict(os.environ, **(env or {})))


def _goroot(tmp_path: Path, time_go: str = NOW_GO, go_script: str = "exit 0\n") -> Path:
    root = tmp_path / "goroot"
    (root / "src" / "time").mkdir(parents=True)
    (root / "src" / "time" / "time.go").write_text(time_go, encoding="utf-8")
    (root / "bin").mkdir()
    go = root / "bin" / "go"
    go.write_text("#!/bin/sh\n" + go_script, encoding="utf-8")
    go.chmod(0o755)
    return root


# ── patch: the edit ─────────────────────────────────────────────────────────

def test_patch_inserts_the_shift_right_after_the_anchor():
    out = gcs.patch_source(NOW_GO, 3600)
    lines = out.splitlines()
    i = lines.index("\t" + gcs.ANCHOR)
    assert lines[i + 1] == "\t" + gcs.INSERTED
    assert out.count(gcs.INSERTED) == 1
    assert out.rstrip().endswith(f"const {gcs.SHIFT_CONST} = 3600")
    # Nothing else moved: removing the two additions gives the original back.
    restored = out.replace("\t" + gcs.INSERTED + "\n", "")
    assert restored.startswith(NOW_GO)


@pytest.mark.parametrize("time_go, why", [
    (NOW_GO.replace("sec, nsec, mono := runtimeNow()", "sec, nsec, mono := runtimeNow2()"),
     "anchor rewritten"),
    (NOW_GO.replace("\tsec, nsec, mono := runtimeNow()\n",
                    "\tsec, nsec := walltime()\n\tmono := nanotime()\n"), "anchor split"),
    (NOW_GO.replace("\tsec, nsec, mono := runtimeNow()\n",
                    "\tsec, nsec, mono := runtimeNow()\n\tsec, nsec, mono := runtimeNow()\n"),
     "anchor doubled"),
    (NOW_GO.replace("func Now() Time {", "func Now() (t Time) {"), "signature changed"),
    (NOW_GO.replace("func Now() Time {\n\tsec, nsec, mono := runtimeNow()",
                    "func Now() Time {\n\treturn now()\n}\n\nfunc now() Time {\n"
                    "\tsec, nsec, mono := runtimeNow()"), "anchor moved out of Now"),
    (NOW_GO + "\nfunc Now() Time {\n}\n", "Now defined twice"),
    (gcs.patch_source(NOW_GO, 60), "already patched"),
], ids=["anchor-rewritten", "anchor-split", "anchor-doubled", "signature-changed",
        "anchor-outside-now", "now-twice", "already-patched"])
def test_patch_refuses_an_unexpected_shape(time_go, why):
    with pytest.raises(gcs.ShapeError):
        gcs.patch_source(time_go, 3600)


def _patch(tmp_path: Path, root: Path, *args: str) -> subprocess.CompletedProcess:
    """`patch` with TMPDIR pointed at a fresh directory, so what it made is visible."""
    tmp = tmp_path / "tmpdir"
    tmp.mkdir(exist_ok=True)
    return _run("patch", "--goroot", str(root), *args, env={"TMPDIR": str(tmp)})


def _printed_goroot(proc: subprocess.CompletedProcess) -> Path:
    (line,) = [ln for ln in proc.stdout.splitlines() if ln.startswith("goroot=")]
    return Path(line.removeprefix("goroot="))


def test_patch_cli_refuses_and_writes_nothing_when_the_anchor_is_gone(tmp_path):
    root = _goroot(tmp_path, NOW_GO.replace(gcs.ANCHOR, "sec, nsec, mono := clock()"))
    proc = _patch(tmp_path, root, "--target", "+1d")
    assert proc.returncode == 1, proc.stderr
    assert "runtimeNow()" in proc.stderr and "update this tool" in proc.stderr
    assert list((tmp_path / "tmpdir").iterdir()) == []


def test_patch_cli_copies_and_patches(tmp_path):
    root = _goroot(tmp_path)
    (root / "src" / "time" / "time.go").chmod(0o444)  # as in the module cache
    proc = _patch(tmp_path, root, "--target", "+398d")
    assert proc.returncode == 0, proc.stderr
    assert "shift_seconds=34387200" in proc.stdout
    out = _printed_goroot(proc)
    # The copy lives in a directory patch made itself, under $TMPDIR.
    assert out.parent.parent == tmp_path / "tmpdir"
    assert out.parent.name.startswith("goroot-shifted-")
    assert gcs.read_shift(out) == 398 * 86400
    # The source tree is untouched.
    assert (root / "src" / "time" / "time.go").read_text(encoding="utf-8") == NOW_GO
    assert (out / "bin" / "go").is_file()


@pytest.mark.parametrize("args, needle", [
    (["--target", "+0d"], "not far enough in the future"),
    (["--target", "1999-01-01"], "not far enough in the future"),
    (["--target", "2084-01-01"], "httptest"),
    (["--target", "+36500d"], "httptest"),
    (["--target", "2080-13-01"], "2080-13-01"),
    (["--target", "398d"], "expected `+<N>d`"),
])
def test_patch_cli_caller_errors(tmp_path, args, needle):
    root = _goroot(tmp_path)
    proc = _patch(tmp_path, root, *args)
    assert proc.returncode == 2
    assert needle in proc.stderr


def test_patch_cli_refuses_a_non_goroot(tmp_path):
    (tmp_path / "empty").mkdir()
    proc = _patch(tmp_path, tmp_path / "empty", "--target", "+1d")
    assert proc.returncode == 2 and "not a GOROOT" in proc.stderr


def test_patch_takes_no_output_path():
    """#4558: the copy is scratch the tool makes; a caller-named path would be an
    operator write (tests/shared/test_raw_write_sinks_are_listed.py)."""
    proc = _run("patch", "--help")
    assert "--out" not in proc.stdout


def test_shift_for_a_date_is_counted_from_now():
    now = 1_800_000_000.0
    shift = gcs.shift_seconds("2080-06-01", now)
    assert now + shift == 3_484_425_600  # 2080-06-01T00:00:00Z
    assert gcs.shift_seconds("+398d", now) == 398 * 86400


def test_a_date_target_just_ahead_is_refused():
    """#4558 review N2: a date reached in 90 s cannot be told from the real clock."""
    midnight = gcs.dt.datetime(2027, 1, 15, tzinfo=gcs.dt.timezone.utc).timestamp()
    with pytest.raises(gcs._lib_exitcodes.CallerError):
        gcs.shift_seconds("2027-01-15", midnight - 90)
    assert gcs.shift_seconds("2027-01-15", midnight - gcs.MIN_SHIFT_S - 1) == gcs.MIN_SHIFT_S + 1
    assert gcs.MIN_SHIFT_S == 2 * gcs.MAX_TOLERANCE_S


# ── probe: is the clock really moved ────────────────────────────────────────

def _patched(tmp_path: Path, shift: int, go_prints_offset: int) -> Path:
    """A patched fake GOROOT whose `go run` prints real time + *go_prints_offset*."""
    script = ('t=$(( $(date +%s) + ' + str(go_prints_offset) + ' ))\n'
              'echo "$t 2099-01-01T00:00:00Z"\n')
    root = _goroot(tmp_path, gcs.patch_source(NOW_GO, shift), script)
    return root


def test_probe_passes_when_the_clock_is_shifted(tmp_path):
    root = _patched(tmp_path, 86400, 86400)
    proc = _run("probe", "--goroot", str(root))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_probe_fails_when_the_clock_did_not_move(tmp_path):
    """The patch is in the source but the binary reads the real clock."""
    root = _patched(tmp_path, 86400, 0)
    proc = _run("probe", "--goroot", str(root))
    assert proc.returncode == 1
    assert "the shift is not in effect" in proc.stderr


def test_probe_fails_on_an_unpatched_goroot(tmp_path):
    proc = _run("probe", "--goroot", str(_goroot(tmp_path)))
    assert proc.returncode == 1
    assert "does not carry one shift" in proc.stderr


def test_probe_fails_when_go_run_fails(tmp_path):
    root = _goroot(tmp_path, gcs.patch_source(NOW_GO, 86400), "echo boom >&2\nexit 1\n")
    proc = _run("probe", "--goroot", str(root))
    assert proc.returncode == 1
    assert "boom" in proc.stderr


def test_probe_runs_go_with_the_patched_goroot_and_local_toolchain(tmp_path):
    """The probe must not let `go` pick another GOROOT or switch toolchains."""
    script = ('[ "$GOTOOLCHAIN" = local ] && [ "$GOROOT" = "' + str(tmp_path / "goroot")
              + '" ] || { echo "env: $GOTOOLCHAIN $GOROOT" >&2; exit 3; }\n'
              'echo "$(( $(date +%s) + 86400 )) x"\n')
    root = _goroot(tmp_path, gcs.patch_source(NOW_GO, 86400), script)
    proc = _run("probe", "--goroot", str(root), env={"GOTOOLCHAIN": "auto", "GOROOT": "/nope"})
    assert proc.returncode == 0, proc.stderr



def test_probe_refuses_a_shift_within_twice_the_tolerance(tmp_path):
    """#4558 review N2: a 100 s shift on an unmoved clock passed the probe."""
    root = _patched(tmp_path, 100, 0)
    proc = _run("probe", "--goroot", str(root))
    assert proc.returncode == 1
    assert "cannot be told from the real one" in proc.stderr


@pytest.mark.parametrize("tolerance", ["0", "3601", "99999999"])
def test_probe_caps_the_tolerance(tmp_path, tolerance):
    root = _patched(tmp_path, 86400, 0)
    proc = _run("probe", "--goroot", str(root), "--tolerance", tolerance)
    assert proc.returncode == 2
    assert "--tolerance" in proc.stderr


# ── verify-env: the environment the tests run in ────────────────────────────

FAKE_GO_ENV = """if [ "$1" = env ] && [ "$2" = GOROOT ]; then echo "${GOROOT:-%(own)s}"; exit 0; fi
if [ "$1" = env ] && [ "$2" = GOTOOLCHAIN ]; then echo "%(toolchain)s"; exit 0; fi
exit 9
"""


def _fake_go_root(path: Path, own: str | None = None, toolchain: str = "${GOTOOLCHAIN:-auto}") -> Path:
    path.mkdir(parents=True)
    go = path / "bin"
    go.mkdir()
    script = go / "go"
    script.write_text("#!/bin/sh\n" + FAKE_GO_ENV % {"own": own or str(path), "toolchain": toolchain},
                      encoding="utf-8")
    script.chmod(0o755)
    return path


def _verify(copy: Path, first_on_path: Path, **env) -> subprocess.CompletedProcess:
    base = {k: v for k, v in os.environ.items() if k not in ("GOROOT", "GOTOOLCHAIN")}
    base["PATH"] = f"{first_on_path / 'bin'}{os.pathsep}{os.environ['PATH']}"
    base.update(env)
    return subprocess.run([sys.executable, str(SCRIPT), "verify-env", "--goroot", str(copy)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120,
                          check=False, env=base)


def test_verify_env_passes_for_the_copy_with_a_local_toolchain(tmp_path):
    copy = _fake_go_root(tmp_path / "copy")
    proc = _verify(copy, copy, GOROOT=str(copy), GOTOOLCHAIN="local")
    assert proc.returncode == 0, proc.stderr


def test_verify_env_catches_another_go_told_to_use_the_copy(tmp_path):
    """#4558 review N1: with GOROOT=<copy>, `go env GOROOT` of ANY go echoes the copy."""
    copy = _fake_go_root(tmp_path / "copy")
    other = _fake_go_root(tmp_path / "other")
    proc = _verify(copy, other, GOROOT=str(copy), GOTOOLCHAIN="local")
    assert proc.returncode == 1
    assert "first on PATH" in proc.stderr


def test_verify_env_catches_a_copy_binary_that_belongs_elsewhere(tmp_path):
    copy = _fake_go_root(tmp_path / "copy", own="/usr/local/go")
    proc = _verify(copy, copy, GOROOT=str(copy), GOTOOLCHAIN="local")
    assert proc.returncode == 1
    assert "with GOROOT unset" in proc.stderr


def test_verify_env_catches_goroot_pointing_elsewhere(tmp_path):
    copy = _fake_go_root(tmp_path / "copy")
    proc = _verify(copy, copy, GOROOT="/usr/local/go", GOTOOLCHAIN="local")
    assert proc.returncode == 1
    assert "GOROOT is set to" in proc.stderr


@pytest.mark.parametrize("env, toolchain, needle", [
    ({}, "${GOTOOLCHAIN:-auto}", "GOTOOLCHAIN is None"),
    ({"GOTOOLCHAIN": "auto"}, "${GOTOOLCHAIN:-auto}", "'auto' in the environment"),
    ({"GOTOOLCHAIN": "local"}, "auto", "`go env GOTOOLCHAIN` is 'auto'"),
], ids=["unset", "auto", "go-env-says-auto"])
def test_verify_env_requires_a_local_toolchain(tmp_path, env, toolchain, needle):
    copy = _fake_go_root(tmp_path / "copy", toolchain=toolchain)
    proc = _verify(copy, copy, GOROOT=str(copy), **env)
    assert proc.returncode == 1
    assert needle in proc.stderr


# ── the workflow runs these checks where the tests run ──────────────────────

# ── cleanup ─────────────────────────────────────────────────────────────────

def _cleanup(tmp_path: Path, copy: Path) -> subprocess.CompletedProcess:
    return _run("cleanup", "--goroot", str(copy), env={"TMPDIR": str(tmp_path / "tmpdir")})


def test_cleanup_removes_what_patch_made_read_only_modes_and_all(tmp_path):
    root = _goroot(tmp_path)
    (root / "src" / "time").chmod(0o555)          # as in the module cache
    (root / "src").chmod(0o555)
    try:
        out = _printed_goroot(_patch(tmp_path, root, "--target", "+398d"))
    finally:
        (root / "src").chmod(0o755)
        (root / "src" / "time").chmod(0o755)
    proc = _cleanup(tmp_path, out)
    assert proc.returncode == 0, proc.stderr
    assert list((tmp_path / "tmpdir").iterdir()) == []
    assert (root / "src" / "time" / "time.go").read_text(encoding="utf-8") == NOW_GO


def _scratch(tmp_path: Path, name: str, time_go: str) -> Path:
    copy = tmp_path / "tmpdir" / name / "goroot"
    (copy / "src" / "time").mkdir(parents=True)
    (copy / "src" / "time" / "time.go").write_text(time_go, encoding="utf-8")
    return copy


@pytest.mark.parametrize("name,patched,why", [
    ("goroot-shifted-x", False, "not a patched copy"),      # an unpatched GOROOT
    ("my-goroot", True, "not a copy `patch` made"),          # not patch's directory
])
def test_cleanup_deletes_nothing_it_did_not_make(tmp_path, name, patched, why):
    time_go = gcs.patch_source(NOW_GO, 86400 * 10) if patched else NOW_GO
    copy = _scratch(tmp_path, name, time_go)
    proc = _cleanup(tmp_path, copy)
    assert proc.returncode == 2 and why in proc.stderr, proc.stderr
    assert (copy / "src" / "time" / "time.go").is_file()


def test_cleanup_deletes_nothing_outside_tmpdir(tmp_path):
    copy = _scratch(tmp_path, "elsewhere/goroot-shifted-x", gcs.patch_source(NOW_GO, 86400 * 10))
    proc = _cleanup(tmp_path, copy)
    assert proc.returncode == 2 and "not a copy `patch` made" in proc.stderr, proc.stderr
    assert copy.is_dir()


def test_cleanup_follows_no_symlink(tmp_path):
    real = _scratch(tmp_path, "real/goroot-shifted-x", gcs.patch_source(NOW_GO, 86400 * 10))
    link = tmp_path / "tmpdir" / "goroot-shifted-link"
    symlink_or_skip(real.parent, link)
    (real / "src").chmod(0o500)
    try:
        proc = _cleanup(tmp_path, link / "goroot")
        # Refused by the guard, not by rmtree's own symlink refusal (which
        # would crash, after chmod-ing the target's directories on the way).
        assert proc.returncode == 2, proc.stderr
        assert "not a copy `patch` made" in proc.stderr, proc.stderr
        assert (real / "src").stat().st_mode & 0o777 == 0o500
        assert real.is_dir()
    finally:
        (real / "src").chmod(0o700)


WORKFLOW = ROOT / ".github" / "workflows" / "weekly-clock-shift.yaml"


def _steps() -> list[dict]:
    doc = load_workflow(WORKFLOW)
    # The other job is report-failure (a scheduled red's tracking issue).
    assert set(doc["jobs"]) == {"clock-shift", "report-failure"}, list(doc["jobs"])
    return doc["jobs"]["clock-shift"]["steps"]


def test_the_test_step_verifies_its_own_environment_before_go_test():
    """#4558 review N1: the check must run in the step that runs the tests,
    before any `go test`, and the probe must have run in an earlier step."""
    steps = _steps()
    test_idx = [i for i, st in enumerate(steps) if "go test" in st.get("run", "")]
    assert len(test_idx) == 1, test_idx
    run = steps[test_idx[0]]["run"]
    assert "go_clock_shift.py verify-env" in run
    assert run.index("go_clock_shift.py verify-env") < run.index("go test")
    probe_idx = [i for i, st in enumerate(steps) if "go_clock_shift.py probe" in st.get("run", "")]
    patch_idx = [i for i, st in enumerate(steps) if "go_clock_shift.py patch" in st.get("run", "")]
    assert patch_idx and probe_idx and patch_idx[0] < probe_idx[0] < test_idx[0]


def test_the_workflow_hands_the_copy_and_a_local_toolchain_to_later_steps():
    (patch,) = [st for st in _steps() if "go_clock_shift.py patch" in st.get("run", "")]
    run = patch["run"]
    for needle in ('GOTOOLCHAIN=local', 'GITHUB_ENV', '/bin" >> "$GITHUB_PATH"'):
        assert needle in run, needle


def test_the_last_step_removes_the_copy_whatever_happened_before():
    """#4570: the copy is deleted by `cleanup`, in a step that runs even when
    a test failed, with the TMPDIR `patch` made it under (cleanup deletes only
    a directory directly under TMPDIR)."""
    steps = _steps()
    last = steps[-1]
    assert "go_clock_shift.py cleanup" in last.get("run", ""), last
    assert "always()" in str(last.get("if", "")), last
    assert '--goroot "$SHIFTED_GOROOT"' in last["run"]
    (patch,) = [st for st in steps if "go_clock_shift.py patch" in st.get("run", "")]
    assert 'TMPDIR="$RUNNER_TEMP"' in patch["run"] and 'TMPDIR="$RUNNER_TEMP"' in last["run"]


def test_every_module_is_tested_with_the_race_detector():
    """#4570: the clock-shift run tests with -race, every module alike."""
    (step,) = [st for st in _steps() if "go test" in st.get("run", "")]
    cmds = [ln for ln in step["run"].splitlines() if re.search(r"(?:^|--|&&)\s*go test ", ln)]
    assert cmds and all(" -race" in ln for ln in cmds), cmds
