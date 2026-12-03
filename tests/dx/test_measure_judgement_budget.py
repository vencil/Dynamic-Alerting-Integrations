"""Tests for measure_judgement_budget.py (#3206, ADR-036 §3 "快取的去留").

The measurement itself (helm, a 5000-tenant judgement) never runs
here. What is pinned is the part that turns runs into an answer, because a
wrong answer there is silent:

  1. A run the memory limit ended — MemoryError, or ANY program (a Go one
     ends by SIGABRT under GOTRACEBACK=crash) or the judgement process itself
     ended by a signal — is a measured "memory does not hold" (exit 1). It is
     never read as a pass, and never as "not measured".
  2. A run with no verdict (the generator's exit is not 0/1, e.g. a Go child's
     out-of-memory read as exit 2) or no usable served-values document is not
     a measurement (exit 2), never a pass.
  3. A run with no report (the judgement process died) does not crash the
     summary.
  4. Missing tools / tree are exit 2 before anything is created.
  5. (#3981) The tree is read where it is, never copied; every write is in
     the run's own temporary directory, and one that fails there is exit 2,
     named — not a crash.
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import os
import signal
import sys
from pathlib import Path

import pytest

from _platform_fs import symlink_or_skip  # noqa: E402

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "dx" / "measure_judgement_budget.py"
_spec = importlib.util.spec_from_file_location("measure_judgement_budget", _PATH)
mjb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mjb)

MiB = 1024 * 1024
LIMIT = 192 * MiB
LIMITS = {
    "memory_limit_bytes": LIMIT, "memory_limit_from": "test", "deadline_seconds": 20.0,
    "deadline_from": "test", "policy": None, "cpu_limit": "1", "cpus": 1, "cpu_from": "test",
}
WRITE = {"kind": "tenant file", "path": "a/t.yaml", "content_b64": "", "tenants": ["t1"],
         "tenant_count_in_tree": 1}


def _child(label: str, exit_: int = 0, kib: int = 50 * 1024) -> dict:
    return {"argv": [label], "label": label, "exit": exit_, "maxrss_kib": kib,
            "wall_s": 0.1, "launched": True}


def _run(limit=LIMIT, *, gen_rc=0, children=None, sv_ok=True, memory_error=None,
         report=True, exit_=0, wall=5.0, self_kib=60 * 1024) -> dict:
    if children is None:
        children = [_child("da-guard parse-tree (tree)"), _child("da-read alertmanager"),
                    _child("da-guard served-values")]
    rep = None
    if report:
        rep = {"affinity": [0], "rlimit_data": limit, "gotraceback": "crash", "judge_s": wall,
               "stages": {}, "generator_rc": gen_rc, "memory_error": memory_error,
               "findings": {}, "served_values_rc": 0 if sv_ok else 2,
               "served_values_ok": sv_ok, "tenants_absent": [],
               "self_hwm_kib": self_kib, "self_maxrss_kib": self_kib + 30 * 1024,
               "children": children}
    run = {"limit": limit, "exit": exit_, "hung": False, "wall_s": wall, "report": rep,
           "stderr_tail": ""}
    run["outcome"], run["why"] = mjb.outcome(run)
    return run


# ── classification ───────────────────────────────────────────────────────

def test_a_whole_judgement_is_complete():
    assert _run()["outcome"] == "complete"
    assert _run(gen_rc=1)["outcome"] == "complete"  # findings that block are a verdict


@pytest.mark.parametrize("label", ["da-guard parse-tree (tree)", "da-read alertmanager",
                                   "da-guard served-values", "git cat-file"])
def test_any_program_ended_by_a_signal_under_the_limit_is_memory(label):
    children = [_child("da-guard parse-tree (tree)"), _child("da-read alertmanager"),
                _child("da-guard served-values"), _child("git cat-file")]
    for c in children:
        if c["label"] == label:
            c["exit"] = -signal.SIGABRT
    r = _run(children=children)
    assert r["outcome"] == "memory", r
    assert label in r["why"]


def test_the_same_signal_with_no_limit_is_not_a_memory_result():
    children = [_child("da-guard parse-tree (tree)", -signal.SIGABRT)]
    assert _run(limit=None, children=children)["outcome"] == "failed"


def test_a_launcher_killed_without_figures_is_incomplete_not_memory():
    # No side file: the launcher itself was ended (e.g. its timeout), not the
    # program under the limit.
    reader = _child("da-read alertmanager", -signal.SIGKILL)
    reader["launched"] = False
    children = [_child("da-guard parse-tree (tree)"), reader, _child("da-guard served-values")]
    r = _run(children=children)
    assert r["outcome"] == "incomplete", r
    assert "da-read alertmanager" in r["why"]


def test_a_go_child_out_of_memory_read_as_exit_2_is_no_verdict_not_a_pass():
    # da-read (or any Go program) without GOTRACEBACK=crash exits 2 on OOM; the
    # generator then exits 2. That is no verdict: never complete.
    children = [_child("da-guard parse-tree (tree)"), _child("da-read alertmanager", 2),
                _child("da-guard served-values")]
    r = _run(gen_rc=2, children=children)
    assert r["outcome"] == "incomplete"
    assert "no verdict" in r["why"]


def test_a_judgement_without_alertmanagers_loader_is_not_complete():
    children = [_child("da-guard parse-tree (tree)"), _child("da-guard served-values")]
    r = _run(children=children)
    assert r["outcome"] == "incomplete", r
    assert "da-read alertmanager" in r["why"]


def test_served_values_without_a_document_is_not_complete():
    assert _run(sv_ok=False)["outcome"] == "incomplete"


def test_a_memory_error_is_memory():
    assert _run(memory_error="da-guard parse-tree was ended by SIGABRT")["outcome"] == "memory"


def test_a_dead_judgement_process_is_memory_under_the_limit():
    r = _run(report=False, exit_=-signal.SIGKILL)
    assert r["outcome"] == "memory"
    assert _run(report=False, exit_=1)["outcome"] == "incomplete"


def test_no_tree_mode_parse_tree_is_not_the_cache_less_path():
    children = [_child("da-guard parse-tree (file)"), _child("da-read alertmanager"),
                _child("da-guard served-values")]
    assert _run(children=children)["outcome"] == "incomplete"


# ── measure(): exit 0 / 1 / 2 ────────────────────────────────────────────

def _args(tmp_path: Path, **kw) -> argparse.Namespace:
    base = dict(tree=None, count=1, seed=1, runs=3, chart="c", values=None,
                da_guard_binary=None, _judge=None)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def staged(monkeypatch, tmp_path):
    """measure() with every outside step replaced; `plan` maps the job name's
    kind (run / fraction / unlimited) to a run factory."""
    monkeypatch.setattr(mjb, "_preflight", lambda a: "/bin/true")
    monkeypatch.setattr(mjb, "read_limits", lambda chart, values: dict(LIMITS))
    monkeypatch.setattr(mjb, "prepare_repo",
                        lambda *a: (str(tmp_path / "tree"), str(tmp_path / "repo")))
    monkeypatch.setattr(mjb, "choose_writes", lambda source, repo, g: [dict(WRITE)])
    monkeypatch.setattr(mjb, "_git", lambda repo, *a: "0" * 40)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0})
    plan = {"run": lambda lim: _run(lim), "fraction": lambda lim: _run(lim),
            "unlimited": lambda lim: _run(lim)}

    def fake_run(spec, cpus, limit):
        name = os.path.basename(spec["job_dir"]).split("-", 1)[1]
        return plan["run" if name.startswith("run") else name](limit)

    monkeypatch.setattr(mjb, "run_judgement", fake_run)
    return plan


def test_exit_0_when_both_conditions_hold(staged, tmp_path, capsys):
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_HOLD
    assert "OVERALL (worst write): memory holds; time holds" in capsys.readouterr().out


def test_exit_1_when_a_run_is_cut_by_the_limit(staged, tmp_path):
    staged["run"] = lambda lim: _run(lim, children=[
        _child("da-guard parse-tree (tree)", -signal.SIGABRT), _child("da-guard served-values")])
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD


def test_exit_1_when_the_fraction_run_is_cut(staged, tmp_path):
    staged["fraction"] = lambda lim: _run(lim, memory_error="MemoryError")
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD


def test_exit_1_on_peak_or_time_over_the_rule(staged, tmp_path):
    staged["run"] = lambda lim: _run(lim, self_kib=150 * 1024)
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD
    staged["run"] = lambda lim: _run(lim, wall=10.5)
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD


def test_every_run_without_a_report_is_exit_1_not_a_crash(staged, tmp_path, capsys):
    staged["run"] = lambda lim: _run(lim, report=False, exit_=-signal.SIGKILL)
    staged["fraction"] = staged["run"]
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD
    assert "DOES NOT HOLD" in capsys.readouterr().out


def test_exit_2_on_a_go_child_oom_read_as_no_verdict(staged, tmp_path, capsys):
    staged["run"] = lambda lim: _run(lim, gen_rc=2)
    assert mjb.main([]) == mjb.EXIT_NOT_MEASURED
    assert "no verdict" in capsys.readouterr().err


def test_missing_tree_is_exit_2_and_creates_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(mjb.shutil, "which", lambda name: "/usr/bin/" + name)
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(mjb.tempfile, "tempdir", str(temp))
    rc = mjb.main(["--da-guard-binary", sys.executable, "--tree", str(tmp_path / "nope")])
    assert rc == mjb.EXIT_NOT_MEASURED
    assert "--tree" in capsys.readouterr().err
    assert list(temp.iterdir()) == []


# ── where it writes (#3981) ──────────────────────────────────────────────

def test_the_work_dir_flag_is_gone(capsys):
    """#3981: nothing read the directory it kept; the result is stdout."""
    with pytest.raises(SystemExit) as exc:
        mjb.main(["--work-dir", "/nonexistent/x"])
    assert exc.value.code == 2
    assert "--work-dir" in capsys.readouterr().err


def test_the_tree_is_committed_where_it_is_and_the_commit_checked_out(tmp_path):
    """The repository holds git's own files only; its commit is the tree; the
    files the writes are chosen from are that commit checked out, not the
    tree (which is never copied: `git add` reads it in place)."""
    tree = tmp_path / "conf.d"
    (tree / "a").mkdir(parents=True)
    (tree / "_defaults.yaml").write_bytes(b"defaults:\n  x: 1\n")
    (tree / "a" / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 2\n")
    work = tmp_path / "work"
    work.mkdir()
    source, repo = mjb.prepare_repo(str(tree), str(work), 0, 0, "/unused")
    assert source == str(work / "snapshot")
    assert sorted(os.listdir(repo)) == [".git"]
    assert sorted(os.listdir(work)) == ["repo", "snapshot"]
    assert (work / "snapshot" / "a" / "t.yaml").read_bytes() == b"tenants:\n  t1:\n    x: 2\n"
    listed = mjb._git(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    assert listed == ["_defaults.yaml", "a/t.yaml"]
    assert mjb._git(repo, "show", "HEAD:a/t.yaml") == "tenants:\n  t1:\n    x: 2"


def test_a_nested_repository_in_the_tree_is_refused_named(tmp_path):
    """A nested repository with a commit is a gitlink in the base commit: the
    judgement would read no file under it while choose_writes reads them."""
    tree = tmp_path / "conf.d"
    (tree / "a").mkdir(parents=True)
    (tree / "_defaults.yaml").write_bytes(b"defaults:\n  x: 1\n")
    (tree / "a" / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 2\n")
    mjb._git(str(tree / "a"), "init", "-q")
    mjb._git(str(tree / "a"), "add", "-A")
    mjb._git(str(tree / "a"), "commit", "-q", "-m", "nested")
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(mjb.NotMeasured, match=r"nested git repository at a\b"):
        mjb.prepare_repo(str(tree), str(work), 0, 0, "/unused")


def test_a_report_the_judgement_process_cannot_write_is_exit_2_not_a_traceback(
        monkeypatch, tmp_path):
    """In the judgement process: the report write fails (disk full) — exit 2
    and one line on the job's stderr, never an internal error."""
    import json
    job = tmp_path / "job"
    job.mkdir()
    spec = {"job_dir": str(job), "report": str(tmp_path / "missing" / "report.json")}
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(mjb, "judge", lambda spec: {"ok": True})
    monkeypatch.chdir(tmp_path)  # _judge_main changes into the job directory
    saved = [os.dup(0), os.dup(1), os.dup(2)]
    # As in the real judgement process: sys.stderr is fd 2 (pytest's is not).
    monkeypatch.setattr(sys, "stderr", open(2, "w", encoding="utf-8", closefd=False))
    try:
        rc = mjb._judge_main(str(tmp_path / "spec.json"))
        sys.stderr.flush()
    finally:
        for fd, old in enumerate(saved):
            os.dup2(old, fd)
            os.close(old)
    assert rc == mjb.EXIT_NOT_MEASURED
    err = (job / "stderr").read_text(encoding="utf-8")
    assert "judgement process: cannot write" in err and "Traceback" not in err, err


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_report_failure_is_exit_2_even_when_stderr_cannot_be_written(monkeypatch, tmp_path):
    """The disk is full for the job's stderr too: the line is lost, the
    exit status is not (CodeRabbit, #4496)."""
    import json
    job = tmp_path / "job"
    job.mkdir()
    symlink_or_skip("/dev/full", job / "stderr")  # every write: ENOSPC
    spec = {"job_dir": str(job), "report": str(tmp_path / "missing" / "report.json")}
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(mjb, "judge", lambda spec: {"ok": True})
    monkeypatch.chdir(tmp_path)
    saved = [os.dup(0), os.dup(1), os.dup(2)]
    monkeypatch.setattr(sys, "stderr", open(2, "w", encoding="utf-8", closefd=False))
    try:
        rc = mjb._judge_main(str(tmp_path / "spec.json"))
    finally:
        for fd, old in enumerate(saved):
            os.dup2(old, fd)
            os.close(old)
    assert rc == mjb.EXIT_NOT_MEASURED


def test_writes_are_chosen_from_the_commit_not_a_later_tree(tmp_path, da_guard_binary):
    """The file, its tenants and the bumped bytes all come from the commit:
    a tenant renamed in the tree after it was committed is neither measured
    (`served-values --tenant`) nor written (#4496 review)."""
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 1\n")
    work = tmp_path / "work"
    work.mkdir()
    snapshot, repo = mjb.prepare_repo(str(tree), str(work), 0, 0, da_guard_binary)
    (tree / "t.yaml").write_bytes(b"tenants:\n  t9:\n    x: 20\n")
    (tree / "u.yaml").write_bytes(b"tenants:\n  u1:\n    x: 1\n  u2:\n    x: 1\n")
    [write] = mjb.choose_writes(snapshot, repo, da_guard_binary)
    assert (write["path"], write["tenants"]) == ("t.yaml", ["t1"])
    assert base64.b64decode(write["content_b64"]) == b"tenants:\n  t1:\n    x: 2\n"


def test_an_empty_tree_is_checked_out_as_an_empty_snapshot(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    snapshot, _repo = mjb.prepare_repo(str(tree), str(work), 0, 0, "/unused")
    assert os.listdir(snapshot) == []


def test_the_value_bumped_is_the_committed_one_not_a_later_edit(tmp_path):
    """The tree is read in place: a file edited after prepare_repo committed
    it must not pair the base commit with a write from the newer version
    (CodeRabbit, #4496)."""
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 1\n")
    work = tmp_path / "work"
    work.mkdir()
    _source, repo = mjb.prepare_repo(str(tree), str(work), 0, 0, "/unused")
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 20\n")
    assert mjb._bump_value(repo, "t.yaml") == b"tenants:\n  t1:\n    x: 2\n"


def test_a_job_directory_that_cannot_be_made_is_exit_2_named(staged, monkeypatch, tmp_path,
                                                            capsys):
    """The run's temporary directory is unusable (here: a file in its place):
    the job directory's mkdir is `ensure_dir`'s refusal, exit 2 naming the
    path — it was an `os.makedirs` traceback (an internal error)."""
    monkeypatch.undo()  # the real run_judgement; the rest staged again below
    monkeypatch.setattr(mjb, "_preflight", lambda a: "/bin/true")
    monkeypatch.setattr(mjb, "read_limits", lambda chart, values: dict(LIMITS))
    monkeypatch.setattr(mjb, "prepare_repo",
                        lambda *a: (str(tmp_path / "tree"), str(tmp_path / "repo")))
    monkeypatch.setattr(mjb, "choose_writes", lambda source, repo, g: [dict(WRITE)])
    monkeypatch.setattr(mjb, "_git", lambda repo, *a: "0" * 40)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0})
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(mjb.tempfile, "mkdtemp", lambda prefix: str(blocker))
    monkeypatch.setattr(mjb.shutil, "rmtree", lambda *a, **k: None)
    assert mjb.main([]) == mjb.EXIT_NOT_MEASURED
    err = capsys.readouterr().err
    assert "not measured: " in err and str(blocker / "w1-run-1") in err, err
    assert "Traceback" not in err


def test_no_temporary_directory_is_exit_2(monkeypatch, staged, capsys):
    def refuse(prefix):
        raise PermissionError(13, "Permission denied", "/tmp")
    monkeypatch.setattr(mjb.tempfile, "mkdtemp", refuse)
    assert mjb.main([]) == mjb.EXIT_NOT_MEASURED
    assert "cannot create a temporary directory" in capsys.readouterr().err


def test_a_scratch_file_that_cannot_be_written_is_not_measured(tmp_path):
    with pytest.raises(mjb.NotMeasured, match="cannot write"):
        mjb._write_private(str(tmp_path / "missing" / "spec.json"), "{}")


def test_a_git_ended_by_a_signal_says_so(tmp_path):
    """`ulimit -f` kills git with SIGXFSZ, which prints nothing: the message
    names the subcommand (not `--work-tree=`) and how it ended."""
    import subprocess
    script = (
        "import sys, importlib.util\n"
        f"spec = importlib.util.spec_from_file_location('m', {str(_PATH)!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "try:\n"
        f"    m._git({str(tmp_path)!r}, 'init', '-q', {str(tmp_path / 'r')!r})\n"
        "except m.NotMeasured as e:\n"
        "    print(e)\n")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("COV_CORE_", "COVERAGE_"))}
    resource = pytest.importorskip("resource")

    def _one_block():  # `ulimit -f 1`, without a shell
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))

    proc = subprocess.run([sys.executable, "-c", script], capture_output=True,
                          encoding="utf-8", env=env, timeout=120, preexec_fn=_one_block)
    assert proc.stdout.startswith("git init (ended by signal "), (proc.stdout, proc.stderr)


def test_importing_the_module_patches_nothing():
    import subprocess
    assert os.waitpid is not mjb._waitpid_with_rusage
    assert subprocess.Popen.__init__ is not mjb._popen_init


def test_the_generator_runs_as_the_container_runs_it(monkeypatch, tmp_path):
    """Stage 2 is the container's generator call: `gar.main(argv,
    key_verdict=False)` (`_gsvc_child`). The default would also run the
    whole-tree key verdict inside it, which the container never does, and
    stage 3 already times the container's own (ADR-038 §5)."""
    import _gsvc_child
    import _lib_parse_tree
    import generate_alertmanager_routes as gar
    calls = []

    def fake_main(argv, **kw):
        calls.append((argv, kw))
        raise SystemExit(0)
    monkeypatch.setattr(_lib_parse_tree, "run_under_memory_limit", lambda: None)
    monkeypatch.setenv("GOTRACEBACK", "single")  # judge() sets it; restored after
    monkeypatch.setattr(mjb, "_LAUNCH_DIR", None)
    for name in ("read_tree", "materialise", "apply_writes"):
        monkeypatch.setattr(_gsvc_child, name, lambda *a: None)
    monkeypatch.setattr(gar, "main", fake_main)
    job = tmp_path / "job"
    job.mkdir()
    report = mjb.judge({"job_dir": str(job), "write": dict(WRITE), "base_commit": "0" * 40,
                        "deadline_seconds": 20.0, "repo": str(tmp_path), "memory_limit": 0,
                        "da_guard": "/bin/true"})
    assert report["generator_rc"] == 0
    assert [kw for _argv, kw in calls] == [{"key_verdict": False}]
    assert "--validate" in calls[0][0]


# ── #3579: judgement mode is told by argv: [this file, "--_judge", spec] ─

def _judging_after_loading(argv0: str) -> list[str]:
    """Load the module in a fresh interpreter with argv
    [*argv0*, "--_judge", spec] (not as __main__, so its run() guard stays
    out of it): its _JUDGING, and whether os.waitpid was replaced."""
    import subprocess
    # importlib, not runpy: runpy.run_path rewrites argv[0] to the path.
    code = ("import importlib.util, os, sys\n"
            f"sys.argv = [{argv0!r}, '--_judge', 'spec.json']\n"
            "before = os.waitpid\n"
            f"spec = importlib.util.spec_from_file_location('loaded', {str(_PATH)!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "print(m._JUDGING, os.waitpid is not before)\n")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.split()


def test_the_argv_run_judgement_launches_turns_the_recorder_on():
    # run_judgement starts [sys.executable, this file, "--_judge", spec]
    assert _judging_after_loading(str(_PATH)) == ["True", "True"]


def test_an_importer_whose_argv0_is_another_program_gets_no_recorder():
    # e.g. a test runner whose own argv happens to carry the flag
    assert _judging_after_loading(sys.executable) == ["False", "False"]
