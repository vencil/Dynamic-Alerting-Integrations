"""The Python mutation pilot runs one pytest session per mutant; none of them may build Go.

tests/conftest.py builds da-guard, da-crdecode and da-read at the start of a
session that declares `VIBE_TEST_GO_BINARIES=build` (#2906, #3206). The
pilot (tests/shared/_mutation_pilot.py) starts a fresh pytest session per
mutant under a 120 s timeout; on the nightly runner's cold Go cache the
first one spent 338 s in those builds, the timeout was raised uncaught and
the whole run died before recording a single verdict (#3871).

So the pilot builds the binaries once, before the first mutant, and hands
each session the paths conftest's reuse branch looks for
(`VIBE_TEST_<VAR>` naming an existing file). And a session that does run
out of time is one mutant's SETUP-FAIL, not the end of the run.

The build cases use a fake `go` first on PATH that records every call and
writes the requested output file, so "was go called" is a fact, not an
inference from timing.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS = REPO_ROOT / "tests"

_BUILD_ENV = ("DA_GUARD_BINARY", "DA_CRDECODE_BINARY", "DA_READ_BINARY",
              "VIBE_TEST_DA_GUARD_BINARY", "VIBE_TEST_DA_CRDECODE_BINARY",
              "VIBE_TEST_DA_READ_BINARY", "VIBE_TEST_GO_BINARIES", "GITHUB_ACTIONS")


def _load_pilot(script: str = "_mutation_pilot.py"):
    path = TESTS / "shared" / script
    spec = importlib.util.spec_from_file_location(f"{path.stem}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # @dataclass resolves its module by name
    spec.loader.exec_module(module)
    return module


pilot = _load_pilot()


def _fake_go(tmp_path: Path) -> "tuple[Path, Path]":
    """A `go` that logs its argv and creates the `-o` file, as a build would."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "go-calls.log"
    go = bindir / "go"
    go.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {log}\n'
        'while [ "$#" -gt 0 ]; do\n'
        '  if [ "$1" = "-o" ]; then printf "#!/bin/sh\\n" > "$2"; chmod 755 "$2"; fi\n'
        "  shift\n"
        "done\n",
        encoding="utf-8")
    go.chmod(0o755)
    return bindir, log


def _calls(log: Path) -> "list[str]":
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake go is a POSIX shell script")


def test_the_pilot_builds_every_binary_once_and_names_each_for_reuse(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bindir, log = _fake_go(tmp_path)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    for k in _BUILD_ENV:
        monkeypatch.delenv(k, raising=False)
    out = tmp_path / "out"
    out.mkdir()

    env = pilot.prebuild_go_binaries(out)

    from _lib_consumer_read import READER_BUILD_SOURCES
    assert len(_calls(log)) == len(READER_BUILD_SOURCES), _calls(log)
    for var, (_module, pkg, name) in READER_BUILD_SOURCES.items():
        assert any(pkg in c for c in _calls(log)), f"{pkg} not built: {_calls(log)}"
        path = env[var]
        assert os.path.isfile(path) and Path(path).name == name
        # conftest's reuse branch reads `VIBE_TEST_<VAR>`.
        assert env["VIBE_TEST_" + var] == path
        # #3178: a suite that drops to `nobody` must be able to run it.
        assert os.stat(path).st_mode & 0o777 == 0o755
    assert os.stat(out).st_mode & 0o777 == 0o755


def test_a_session_given_the_prebuilt_paths_calls_go_zero_times(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bindir, log = _fake_go(tmp_path)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    for k in _BUILD_ENV:
        monkeypatch.delenv(k, raising=False)
    out = tmp_path / "out"
    out.mkdir()
    env = pilot.prebuild_go_binaries(out)
    before = len(_calls(log))

    probe = tmp_path / "test_probe.py"
    probe.write_text("def test_probe():\n    pass\n", encoding="utf-8")
    child = {k: v for k, v in os.environ.items() if k not in _BUILD_ENV}
    child.update(env)
    child["VIBE_TEST_GO_BINARIES"] = "build"
    child["PYTHONPATH"] = str(TESTS)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider",
         "-q", "--rootdir", str(tmp_path), str(probe)],
        cwd=tmp_path, env=child, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _calls(log)[before:] == [], f"the session rebuilt: {_calls(log)[before:]}"


def test_skip_builds_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bindir, log = _fake_go(tmp_path)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("VIBE_TEST_GO_BINARIES", "skip")
    assert pilot.prebuild_go_binaries(tmp_path) == {}
    assert _calls(log) == []


def test_a_failed_build_stops_the_pilot_with_go_s_message(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    go = bindir / "go"
    go.write_text('#!/bin/sh\necho "fake go: broken module" >&2\nexit 1\n', encoding="utf-8")
    go.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("VIBE_TEST_GO_BINARIES", raising=False)
    with pytest.raises(pilot.PrebuildError, match="broken module"):
        pilot.prebuild_go_binaries(tmp_path)


def test_every_session_gets_the_prebuilt_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: "list[dict[str, str] | None]" = []

    def fake_run(cmd, **kw):
        seen.append(kw.get("env"))
        return subprocess.CompletedProcess(cmd, 0, stdout="1 passed\n", stderr="")

    monkeypatch.setattr(pilot.subprocess, "run", fake_run)
    pilot.run_tests("tests/x.py", {"DA_GUARD_BINARY": "/b/da-guard"})
    assert seen and seen[0] is not None
    assert seen[0]["DA_GUARD_BINARY"] == "/b/da-guard"
    assert seen[0]["PATH"] == os.environ["PATH"], "the rest of the environment is inherited"


@pytest.mark.parametrize("output", [b"collected 3\npartial line\n", "collected 3\npartial line\n", None])
def test_a_session_that_times_out_is_one_timeout(monkeypatch: pytest.MonkeyPatch, output) -> None:
    # A real TimeoutExpired carries bytes even under text=True.
    def fake_run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 0), output=output)

    monkeypatch.setattr(pilot.subprocess, "run", fake_run)
    rc, tail = pilot.run_tests("tests/x.py", {})
    assert rc is None
    assert pilot.verdict(rc, tail).startswith("TIMEOUT")
    if output:
        assert "partial line" in tail


def test_a_timeout_is_reported_apart_from_catalog_rot_and_turns_the_run_red(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    m = pilot.MUTATIONS[0]
    monkeypatch.setattr(pilot, "prebuild_go_binaries", lambda dest: {})
    monkeypatch.setattr(pilot, "run_tests", lambda target, env: (None, "stalled"))
    monkeypatch.setattr(pilot.Mutation, "apply", lambda self: None)
    monkeypatch.setattr(pilot.Mutation, "revert", lambda self, original: None)
    assert pilot._run([m], "/nonexistent") == 1
    out = capsys.readouterr().out
    assert "0 setup-failures, 1 timeouts" in out
    assert "TIMEOUTS (" in out and "SETUP FAILURES" not in out


def test_a_build_past_its_timeout_is_a_prebuild_error(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("VIBE_TEST_GO_BINARIES", raising=False)
    monkeypatch.setattr(pilot.shutil, "which", lambda name: "/usr/bin/" + name)

    def fake_run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 0))

    monkeypatch.setattr(pilot.subprocess, "run", fake_run)
    with pytest.raises(pilot.PrebuildError, match="ran past"):
        pilot.prebuild_go_binaries(tmp_path)


@pytest.mark.parametrize("rc,prefix", [(0, "SURVIVED"), (1, "CAUGHT"),
                                       (2, "SETUP-FAIL"), (4, "SETUP-FAIL"),
                                       (5, "SETUP-FAIL")])
def test_verdicts_by_return_code(rc: int, prefix: str) -> None:
    assert pilot.verdict(rc, "tail").startswith(prefix)


# --- the rc the nightly report reads (nightly-mutation-pilot.yaml) ------------

_PILOTS = {"python-pilot": "_mutation_pilot.py", "go-pilot": "_go_mutation_pilot.py"}


@pytest.mark.parametrize("script", sorted(_PILOTS.values()))
def test_a_pilot_that_crashes_does_not_exit_with_the_rc_of_a_finding(
        script: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Run as `__main__`, the way the workflow does: a crash inside main() is 2."""
    def boom(*_a, **_kw):
        raise OSError("disk full")

    monkeypatch.setattr(argparse, "ArgumentParser", boom)
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(TESTS / "shared" / script), run_name="__main__")
    assert exited.value.code == 2
    assert "disk full" in capsys.readouterr().err


def test_a_go_kill_suite_that_hangs_is_a_finding_and_the_run_goes_on(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    go_pilot = _load_pilot("_go_mutation_pilot.py")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return subprocess.CompletedProcess(cmd, 1, stdout="FAIL\n", stderr="")

    monkeypatch.setattr(go_pilot, "MUTATIONS", go_pilot.MUTATIONS[:2])
    monkeypatch.setattr(go_pilot, "_go_executable", lambda: "go")
    monkeypatch.setattr(go_pilot.subprocess, "run", fake_run)
    monkeypatch.setattr(go_pilot.Mutation, "apply", lambda self: None)
    monkeypatch.setattr(go_pilot.Mutation, "revert", lambda self, original: None)
    monkeypatch.setattr(sys, "argv", ["pilot"])
    assert go_pilot.main() == 1
    out = capsys.readouterr().out
    assert len(calls) == 2 and "1 timeouts" in out
    assert "TIMEOUTS (" in out, "the summary must name the entries that hung"


@pytest.mark.parametrize("job", sorted(_PILOTS))
@pytest.mark.parametrize("rc", [0, 1, 2])
def test_the_nightly_step_keeps_and_outputs_the_pilot_s_rc(
        job: str, rc: int, tmp_path: Path) -> None:
    """The step's own shell text, run the way Actions runs it, with a fake `python`."""
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/nightly-mutation-pilot.yaml").read_text(encoding="utf-8"))
    body = workflow["jobs"][job]
    assert body["outputs"] == {"rc": "${{ steps.pilot.outputs.rc }}"}
    (step,) = [s for s in body["steps"] if s.get("id") == "pilot"]
    assert _PILOTS[job] in step["run"]
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/sh\necho ran\nexit {rc}\n", encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "output"
    bash = shutil.which("bash") or pytest.skip("bash is not on PATH")
    proc = subprocess.run(
        [bash, "-e", "-c", step["run"]], cwd=tmp_path, check=False, timeout=60,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
             "GITHUB_OUTPUT": str(out)})
    assert proc.returncode == rc
    assert out.read_text(encoding="utf-8") == f"rc={rc}\n"
