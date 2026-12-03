"""Tests for measure_judgement_budget.py (#3206, ADR-036 §3 "快取的去留").

The measurement itself (helm, a 5000-tenant judgement) never runs
here. What is pinned is the part that turns runs into an answer, because a
wrong answer there is silent:

  1. A run the memory limit ended — MemoryError, or ANY program (a Go one
     ends by SIGABRT under GOTRACEBACK=crash) or the judgement process itself
     ended by a signal — is a measured "memory does not hold" (exit 1). It is
     never read as a pass, and never as "not measured".
  2. A run with no verdict (the generator's exit is not 0/1, e.g. a Go child's
     out-of-memory read as exit 2), or a passed write whose key verdict did
     not complete (a platform file's "left to CI" is the container's own
     complete answer), is not a measurement (exit 2), never a pass.
  3. A run with no report (the judgement process died) does not crash the
     summary.
  4. Missing tools / tree are exit 2 before anything is created.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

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


VERDICT = {"status": "complete", "tenants": 1, "seconds": 0.5, "findings": [], "truncated": 0}


def _run(limit=LIMIT, *, gen_rc=0, children=None, verdict=VERDICT, outcome="ran",
         memory_error=None, report=True, exit_=0, wall=5.0, self_kib=60 * 1024) -> dict:
    if children is None:
        children = [_child("da-guard parse-tree (tree)"), _child("da-read alertmanager"),
                    _child("da-guard key-verdict")]
    rep = None
    if report:
        rep = {"affinity": [0], "rlimit_data": limit, "gotraceback": "crash", "judge_s": wall,
               "stages": {}, "generator_rc": gen_rc, "memory_error": memory_error,
               "findings": {}, "outcome": outcome,
               "key_verdict": verdict if gen_rc == 0 else None,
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
                                   "da-guard key-verdict", "git cat-file"])
def test_any_program_ended_by_a_signal_under_the_limit_is_memory(label):
    children = [_child("da-guard parse-tree (tree)"), _child("da-read alertmanager"),
                _child("da-guard key-verdict"), _child("git cat-file")]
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
    children = [_child("da-guard parse-tree (tree)"), reader, _child("da-guard key-verdict")]
    r = _run(children=children)
    assert r["outcome"] == "incomplete", r
    assert "da-read alertmanager" in r["why"]


def test_a_go_child_out_of_memory_read_as_exit_2_is_no_verdict_not_a_pass():
    # da-read (or any Go program) without GOTRACEBACK=crash exits 2 on OOM; the
    # generator then exits 2. That is no verdict: never complete.
    children = [_child("da-guard parse-tree (tree)"), _child("da-read alertmanager", 2),
                _child("da-guard key-verdict")]
    r = _run(gen_rc=2, children=children)
    assert r["outcome"] == "incomplete"
    assert "no verdict" in r["why"]


def test_a_judgement_without_alertmanagers_loader_is_not_complete():
    children = [_child("da-guard parse-tree (tree)"), _child("da-guard key-verdict")]
    r = _run(children=children)
    assert r["outcome"] == "incomplete", r
    assert "da-read alertmanager" in r["why"]


def test_a_passed_write_without_a_complete_key_verdict_is_not_complete():
    assert _run(verdict=None)["outcome"] == "incomplete"
    late = {"status": "not_completed", "reason": "deadline", "tenants": 0, "seconds": 9.0}
    assert _run(verdict=late)["outcome"] == "incomplete"
    assert _run(outcome="incomplete")["outcome"] == "incomplete"


def test_a_platform_file_left_to_ci_is_the_containers_complete_answer():
    left = {"status": "not_completed", "reason": "platform_file", "tenants": 0, "seconds": 0.0}
    assert _run(verdict=left)["outcome"] == "complete"


def test_a_key_verdict_out_of_memory_is_memory():
    oom = {"status": "not_completed", "reason": "memory", "tenants": 1, "seconds": 3.0}
    assert _run(verdict=oom)["outcome"] == "memory"
    assert _run(limit=None, verdict=oom)["outcome"] == "failed"


def test_a_memory_error_is_memory():
    assert _run(memory_error="da-guard parse-tree was ended by SIGABRT")["outcome"] == "memory"


def test_a_dead_judgement_process_is_memory_under_the_limit():
    r = _run(report=False, exit_=-signal.SIGKILL)
    assert r["outcome"] == "memory"
    assert _run(report=False, exit_=1)["outcome"] == "incomplete"


def test_no_tree_mode_parse_tree_is_not_the_cache_less_path():
    children = [_child("da-guard parse-tree (file)"), _child("da-read alertmanager"),
                _child("da-guard key-verdict")]
    assert _run(children=children)["outcome"] == "incomplete"


# ── measure(): exit 0 / 1 / 2 ────────────────────────────────────────────

def _args(tmp_path: Path, **kw) -> argparse.Namespace:
    base = dict(tree=None, count=1, seed=1, runs=3, chart="c", values=None,
                da_guard_binary=None, work_dir=str(tmp_path / "work"), _judge=None)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def staged(monkeypatch, tmp_path):
    """measure() with every outside step replaced; `plan` maps the job name's
    kind (run / fraction / unlimited) to a run factory."""
    monkeypatch.setattr(mjb, "_preflight", lambda a: "/bin/true")
    monkeypatch.setattr(mjb, "read_limits", lambda chart, values: dict(LIMITS))
    monkeypatch.setattr(mjb, "prepare_repo", lambda *a: str(tmp_path / "repo"))
    monkeypatch.setattr(mjb, "choose_writes", lambda repo, g: [dict(WRITE)])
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
        _child("da-guard parse-tree (tree)", -signal.SIGABRT), _child("da-guard key-verdict")])
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD


def test_exit_1_when_the_fraction_run_is_cut(staged, tmp_path):
    staged["fraction"] = lambda lim: _run(lim, memory_error="MemoryError")
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD


def test_exit_1_on_peak_or_time_over_the_rule(staged, tmp_path):
    staged["run"] = lambda lim: _run(lim, self_kib=150 * 1024)
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD
    staged["run"] = lambda lim: _run(lim, wall=10.5)
    assert mjb.measure(_args(tmp_path, work_dir=str(tmp_path / "w2"))) == mjb.EXIT_NOT_HOLD


def test_every_run_without_a_report_is_exit_1_not_a_crash(staged, tmp_path, capsys):
    staged["run"] = lambda lim: _run(lim, report=False, exit_=-signal.SIGKILL)
    staged["fraction"] = staged["run"]
    assert mjb.measure(_args(tmp_path)) == mjb.EXIT_NOT_HOLD
    assert "DOES NOT HOLD" in capsys.readouterr().out


def test_exit_2_on_a_go_child_oom_read_as_no_verdict(staged, tmp_path, capsys):
    staged["run"] = lambda lim: _run(lim, gen_rc=2)
    assert mjb.main(["--work-dir", str(tmp_path / "work")]) == mjb.EXIT_NOT_MEASURED
    assert "no verdict" in capsys.readouterr().err


def test_missing_tree_is_exit_2_and_creates_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(mjb.shutil, "which", lambda name: "/usr/bin/" + name)
    work = tmp_path / "work"
    rc = mjb.main(["--da-guard-binary", sys.executable, "--tree", str(tmp_path / "nope"),
                   "--work-dir", str(work)])
    assert rc == mjb.EXIT_NOT_MEASURED
    assert "--tree" in capsys.readouterr().err
    assert not work.exists()


def test_importing_the_module_patches_nothing():
    import subprocess
    assert os.waitpid is not mjb._waitpid_with_rusage
    assert subprocess.Popen.__init__ is not mjb._popen_init


def test_the_judgement_is_the_containers_own_function(monkeypatch, tmp_path):
    """Stages 2 and 3 are `_gsvc_child.run_judgement` — the function the
    container answers with — never a copy of it (#3354: a copy here kept
    served-values after the container moved to key-verdict). Called with an
    empty parse cache (the cache-less path), what was written before the
    write as its base, and a deadline far enough that it is timed, not
    stopped."""
    import time
    import _gsvc_child
    import _lib_parse_cache
    import _lib_parse_tree
    calls = []

    def fake_judgement(job, tree_dir, irregular, base, files, cache):
        calls.append((job, base, files, cache))
        return {"outcome": "ran", "rc": 0, "findings": {"findings": [
                    {"kind": "k", "severity": "warning"}]},
                "key_verdict": dict(VERDICT, seconds=1.25)}
    monkeypatch.setattr(_lib_parse_tree, "run_under_memory_limit", lambda: None)
    monkeypatch.setenv("GOTRACEBACK", "single")  # judge() sets it; restored after
    monkeypatch.setattr(mjb, "_LAUNCH_DIR", None)
    monkeypatch.setattr(_gsvc_child, "read_tree", lambda job: [("100644", "o", "a/t.yaml", b"x")])
    monkeypatch.setattr(_gsvc_child, "materialise", lambda *a: {})
    monkeypatch.setattr(_gsvc_child, "apply_writes", lambda *a: ["a/t.yaml"])
    monkeypatch.setattr(_gsvc_child, "run_judgement", fake_judgement)
    job = tmp_path / "job"
    job.mkdir()
    started = time.monotonic()
    report = mjb.judge({"job_dir": str(job), "write": dict(WRITE), "base_commit": "0" * 40,
                        "deadline_seconds": 20.0, "repo": str(tmp_path), "memory_limit": 0,
                        "da_guard": "/bin/true"})
    (cjob, base, files, cache), = calls
    assert isinstance(cache, _lib_parse_cache.ParseCache) and not cache.entries
    assert base == {"a/t.yaml": b"x"} and files == ["a/t.yaml"]
    assert cjob.deadline_at - started >= mjb._HANG_GUARD_S
    assert report["generator_rc"] == 0 and report["outcome"] == "ran"
    assert report["findings"] == {"k/warning": 1}
    assert report["stages"]["key verdict"] == 1.25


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


# ── #3354: the tool still measures, end to end ─────────────────────────

@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="the tool pins CPUs and reads /proc: Linux only")
@pytest.mark.skipif(shutil.which("helm") is None,
                    reason="the limits are read from the rendered chart; helm's absence in CI "
                           "is failed closed by test_helm_present_when_required")
@pytest.mark.usefixtures("da_read_env")
def test_a_small_tree_is_measured_end_to_end(tmp_path, da_guard_binary):
    """The tool is run by hand, so nothing ran it while the container's
    judgement moved on and the synthetic fixture fell behind the generator's
    `--validate`: every 5000-tenant run came back "not measured" (exit 2)
    with nothing red (#3354). A small tree end to end keeps both honest.
    Whether the budget holds is the tool's answer on a real-sized tree, not
    this test's: here any exit but 2 is a measurement."""
    r = subprocess.run(
        [sys.executable, str(_PATH), "--count", "20", "--runs", "1",
         "--da-guard-binary", da_guard_binary, "--work-dir", str(tmp_path / "work")],
        capture_output=True, text=True, encoding="utf-8", timeout=600,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out = r.stdout + r.stderr
    assert r.returncode != mjb.EXIT_NOT_MEASURED, out[-4000:]
    assert out.count("run1: complete") == 2, out[-4000:]
