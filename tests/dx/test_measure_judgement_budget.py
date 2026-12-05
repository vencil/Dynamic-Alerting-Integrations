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
import _gsvc_child  # noqa: E402 — on sys.path once the tool is loaded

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
         memory_error=None, report=True, exit_=0, wall=5.0, self_kib=60 * 1024,
         warm: "dict | None | bool" = False, cold_s=4.0) -> dict:
    """One run's record; *warm* False: no warm judgement expected
    (``--criteria budget``), else the warm judgement's report (None: it did
    not run)."""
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
               "children": children, "cold_s": cold_s,
               "cold_need_s": cold_s + _gsvc_child.VERDICT_RESERVE_SECONDS,
               "warm": warm or None}
    run = {"limit": limit, "exit": exit_, "hung": False, "wall_s": wall, "report": rep,
           "stderr_tail": "", "warm_expected": warm is not False}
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
                da_guard_binary=None, work_dir=str(tmp_path / "work"), _judge=None,
                criteria="budget")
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
    assert report["warm"] is None  # --criteria budget: the cold judgement only
    assert isinstance(cache, _lib_parse_cache.ParseCache) and not cache.entries
    assert base == {"a/t.yaml": b"x"} and files == ["a/t.yaml"]
    assert cjob.deadline_at - started >= mjb._HANG_GUARD_S
    assert report["generator_rc"] == 0 and report["outcome"] == "ran"
    assert report["findings"] == {"k/warning": 1}
    assert report["stages"]["key verdict"] == 1.25
    # The key verdict's reserve is part of what the judgement needs of the
    # deadline: the container ends the verdict that much before it (#3354).
    assert report["cold_need_s"] == pytest.approx(
        report["cold_s"] + _gsvc_child.VERDICT_RESERVE_SECONDS)


def test_a_short_verdict_still_needs_the_minimum_and_the_reserve(monkeypatch, tmp_path):
    """A key verdict shorter than VERDICT_MIN_SECONDS still needs the
    minimum: the container starts none with less left (#3354, CodeRabbit on
    #4520 — 19 s before a 0.2 s verdict fits 20 s but no container verdict).
    A write the generator refuses runs no verdict and needs no reserve."""
    import _gsvc_child
    import _lib_parse_tree
    verdicts = iter([dict(VERDICT, seconds=0.0), None])

    def fake_judgement(job, tree_dir, irregular, base, files, cache):
        v = next(verdicts)
        if v is None:
            return {"outcome": "ran", "rc": 1, "findings": {"findings": []}}
        return {"outcome": "ran", "rc": 0, "findings": {"findings": []}, "key_verdict": v}
    monkeypatch.setattr(_lib_parse_tree, "run_under_memory_limit", lambda: None)
    monkeypatch.setattr(_gsvc_child, "read_tree", lambda job: [("100644", "o", "a/t.yaml", b"x")])
    monkeypatch.setattr(_gsvc_child, "materialise", lambda *a: {})
    monkeypatch.setattr(_gsvc_child, "apply_writes", lambda *a: ["a/t.yaml"])
    monkeypatch.setattr(_gsvc_child, "run_judgement", fake_judgement)
    spec = {"write": dict(WRITE), "base_commit": "0" * 40, "deadline_seconds": 20.0,
            "repo": str(tmp_path), "memory_limit": 0}
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    ran = mjb._judge_once(spec, str(tmp_path / "a"), dict(WRITE), {})
    assert ran["deadline_need_s"] == pytest.approx(
        ran["seconds"] + _gsvc_child.VERDICT_MIN_SECONDS + _gsvc_child.VERDICT_RESERVE_SECONDS)
    refused = mjb._judge_once(spec, str(tmp_path / "b"), dict(WRITE), {})
    assert refused["deadline_need_s"] == refused["seconds"]


def _warm(seconds=6.0, **kw) -> dict:
    return {"seconds": seconds, "outcome": "ran", "generator_rc": 0, "memory_error": None,
            "deadline_need_s": seconds + _gsvc_child.VERDICT_RESERVE_SECONDS,
            "key_verdict": VERDICT, "findings": {}, "stages": {}, **kw}


# ── #3354: the supported-size criteria (--criteria support) ──────────────

def test_a_support_run_is_complete_only_with_its_warm_judgement():
    assert _run(warm=_warm())["outcome"] == "complete"
    assert _run(warm=None)["outcome"] == "incomplete"  # expected, never ran
    out, why = mjb.outcome(_run(warm=_warm(outcome="memory", memory_error="x")))
    assert out == "incomplete" and "warm" in why  # memory_error is the report's, below
    run = _run(warm=_warm(key_verdict=dict(VERDICT, status="not_completed", reason="memory")))
    assert run["outcome"] == "memory" and "warm" in run["why"]
    run = _run(warm=_warm(key_verdict=dict(VERDICT, status="not_completed", reason="deadline")))
    assert run["outcome"] == "incomplete"
    assert _run(warm=_warm(generator_rc=2))["outcome"] == "incomplete"


def test_support_exit_0_when_all_three_hold(staged, tmp_path, capsys):
    staged["run"] = lambda lim: _run(lim, warm=_warm(7.9), cold_s=17.9, wall=25.0)
    assert mjb.measure(_args(tmp_path, criteria="support")) == mjb.EXIT_HOLD
    out = capsys.readouterr().out
    assert "memory holds; warm holds; cold holds" in out
    # Neither the fraction run nor the unlimited run is part of these criteria.
    assert not (tmp_path / "work" / "w1-fraction").exists()


@pytest.mark.parametrize("run,broken", [
    (lambda lim: _run(lim, warm=_warm(8.5)), "warm DOES NOT HOLD"),
    (lambda lim: _run(lim, warm=_warm(), cold_s=18.5), "cold DOES NOT HOLD"),
    (lambda lim: _run(lim, warm=_warm(), memory_error="MemoryError"), "memory DOES NOT HOLD"),
    (lambda lim: _run(lim, warm=_warm(key_verdict=dict(
        VERDICT, status="not_completed", reason="memory"))), "memory DOES NOT HOLD"),
])
def test_support_exit_1_on_each_criterion(staged, tmp_path, capsys, run, broken):
    staged["run"] = run
    assert mjb.measure(_args(tmp_path, criteria="support")) == mjb.EXIT_NOT_HOLD
    assert broken in capsys.readouterr().out


def test_a_cut_run_holds_no_time_criterion():
    """A run the memory limit cut has no time: neither time condition can
    hold on the runs that remain."""
    runs = [_run(LIMIT, warm=_warm()), _run(LIMIT, memory_error="MemoryError")]
    res = mjb.summarise_support(dict(WRITE), dict(LIMITS), runs)
    assert res["runs_cut_by_limit"] == 1
    assert not res["memory_holds"] and not res["warm_holds"] and not res["cold_holds"]


def test_the_default_size_is_the_declared_supported_size(monkeypatch):
    """--count defaults to generator_service.SUPPORTED_TENANTS: the size the
    weekly workflow measures is the one the service declares (and exports as
    da_generator_supported_tenants), not a second number."""
    import generator_service
    seen = {}
    monkeypatch.setattr(mjb, "measure", lambda a: seen.setdefault("count", a.count) and 0)
    mjb.main([])
    assert seen["count"] == generator_service.SUPPORTED_TENANTS


def test_the_warm_judgement_reads_the_cold_ones_cache(monkeypatch, tmp_path):
    """The warm judgement is the service's warm path: the cache the cold
    judgement filled, and a write that differs from the cold one's (the same
    file raised once more), so the written file is a miss."""
    import base64
    import _gsvc_child
    import _lib_parse_tree
    calls = []

    def fake_judgement(job, tree_dir, irregular, base, files, cache):
        calls.append((job.request.writes[0].content_b64, dict(cache.entries)))
        if len(calls) == 1:
            cache.new[("k", "m")] = b"v"
        return {"outcome": "ran", "rc": 0, "findings": {"findings": []},
                "key_verdict": dict(VERDICT, seconds=0.25)}
    monkeypatch.setattr(_lib_parse_tree, "run_under_memory_limit", lambda: None)
    monkeypatch.setenv("GOTRACEBACK", "single")
    monkeypatch.setattr(mjb, "_LAUNCH_DIR", None)
    monkeypatch.setattr(_gsvc_child, "read_tree", lambda job: [("100644", "o", "a/t.yaml", b"x")])
    monkeypatch.setattr(_gsvc_child, "materialise", lambda *a: {})
    monkeypatch.setattr(_gsvc_child, "apply_writes", lambda *a: ["a/t.yaml"])
    monkeypatch.setattr(_gsvc_child, "run_judgement", fake_judgement)
    job = tmp_path / "job"
    job.mkdir()
    write = dict(WRITE, content_b64=base64.b64encode(b"t:\n  v: 41\n").decode(),
                 warm_content_b64=base64.b64encode(b"t:\n  v: 42\n").decode())
    report = mjb.judge({"job_dir": str(job), "write": write, "base_commit": "0" * 40,
                        "deadline_seconds": 20.0, "repo": str(tmp_path), "memory_limit": 0,
                        "da_guard": "/bin/true", "warm": True})
    (cold_b64, cold_entries), (warm_b64, warm_entries) = calls
    assert cold_entries == {} and warm_entries == {("k", "m"): b"v"}
    assert base64.b64decode(warm_b64) == b"t:\n  v: 42\n"
    assert report["warm"]["outcome"] == "ran" and report["warm"]["seconds"] > 0
    assert "_new" not in report["warm"]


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


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="the tool pins CPUs and reads /proc: Linux only")
@pytest.mark.skipif(shutil.which("helm") is None,
                    reason="the limits are read from the rendered chart; helm's absence in CI "
                           "is failed closed by test_helm_present_when_required")
@pytest.mark.usefixtures("da_read_env")
def test_a_small_tree_is_measured_against_the_supported_size_criteria(tmp_path, da_guard_binary):
    """`--criteria support` end to end, the weekly workflow's command on a
    small tree: both writes judged cold and warm, a measurement (not exit 2)."""
    r = subprocess.run(
        [sys.executable, str(_PATH), "--count", "20", "--runs", "1", "--criteria", "support",
         "--da-guard-binary", da_guard_binary, "--work-dir", str(tmp_path / "work")],
        capture_output=True, text=True, encoding="utf-8", timeout=600,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out = r.stdout + r.stderr
    assert r.returncode == mjb.EXIT_HOLD, out[-4000:]
    assert out.count("run1: complete") == 2, out[-4000:]
    assert "memory holds; warm holds; cold holds" in out, out[-4000:]
