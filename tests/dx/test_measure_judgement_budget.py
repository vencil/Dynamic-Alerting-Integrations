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
  5. (#3981) The tree is read where it is, never copied; a write of this
     process that fails is exit 2, named — not a crash.
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from _platform_fs import symlink_or_skip  # noqa: E402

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



# ── a dynamically linked (cgo) binary is not measured (#4535) ────────────

def _elf(path: Path, *, interp: bool, bits: int = 64, order: str = "<") -> str:
    """A minimal ELF file: a header and two program headers, PT_LOAD then
    PT_INTERP (or PT_LOAD twice)."""
    import struct
    types = (1, 3 if interp else 1)
    if bits == 64:
        phoff, phentsize = 64, 56
        head = struct.pack(order + "4sBBBB8xHHIQQQIHHHHHH", b"\x7fELF", 2, 1 if order == "<" else 2,
                           1, 0, 2, 62, 1, 0, phoff, 0, 0, 64, phentsize, len(types), 0, 0, 0)
    else:
        phoff, phentsize = 52, 32
        head = struct.pack(order + "4sBBBB8xHHIIIIIHHHHHH", b"\x7fELF", 1, 1 if order == "<" else 2,
                           1, 0, 2, 3, 1, 0, phoff, 0, 0, 52, phentsize, len(types), 0, 0, 0)
    table = b"".join(struct.pack(order + "I", t) + bytes(phentsize - 4) for t in types)
    path.write_bytes(head + table)
    path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize("bits,order", [(64, "<"), (64, ">"), (32, "<"), (32, ">")])
def test_an_elf_file_naming_a_loader_is_dynamic(tmp_path, bits, order):
    assert mjb.elf_is_dynamic(_elf(tmp_path / "dyn", interp=True, bits=bits, order=order)) is True
    assert mjb.elf_is_dynamic(_elf(tmp_path / "sta", interp=False, bits=bits, order=order)) is False


def test_what_is_not_a_whole_elf_file_is_not_judged(tmp_path):
    script = tmp_path / "script"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cut = tmp_path / "cut"
    cut.write_bytes(Path(_elf(tmp_path / "whole", interp=True)).read_bytes()[:80])
    for path in (script, cut, tmp_path / "missing"):
        assert mjb.elf_is_dynamic(str(path)) is None


@pytest.mark.parametrize("which", ["da-guard", "da-read", "da-crdecode"])
def test_a_dynamically_linked_binary_is_exit_2_and_creates_nothing(monkeypatch, tmp_path, capsys,
                                                                   which):
    """A cgo build's thread stacks count against RLIMIT_DATA: what it reads
    is not the shipped binary's memory, so it is not a measurement."""
    static = _elf(tmp_path / "static", interp=False)
    dynamic = _elf(tmp_path / "dynamic", interp=True)
    monkeypatch.setenv("DA_READ_BINARY", dynamic if which == "da-read" else static)
    monkeypatch.setenv("DA_CRDECODE_BINARY", dynamic if which == "da-crdecode" else static)
    work = tmp_path / "work"
    rc = mjb.main(["--da-guard-binary", dynamic if which == "da-guard" else static,
                   "--work-dir", str(work)])
    assert rc == mjb.EXIT_NOT_MEASURED
    err = capsys.readouterr().err
    assert f"dynamically linked (cgo): {which} (" in err
    assert err.count("(cgo)") == 1 and "go_build.sh" in err
    assert not work.exists()


def test_static_binaries_pass_the_linkage_check(monkeypatch, tmp_path):
    static = _elf(tmp_path / "static", interp=False)
    monkeypatch.setenv("DA_READ_BINARY", static)
    monkeypatch.setenv("DA_CRDECODE_BINARY", static)
    mjb._refuse_dynamic_readers(static)


# ── where it writes (#3981) ──────────────────────────────────────────────

def test_a_work_dir_that_cannot_be_made_is_exit_2_naming_the_flag(staged, tmp_path, capsys):
    """It was a NotADirectoryError traceback (an internal error)."""
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert mjb.main(["--work-dir", str(blocker / "w")]) == mjb.EXIT_NOT_MEASURED
    err = capsys.readouterr().err
    assert "--work-dir" in err and "Traceback" not in err, err


def test_the_work_dir_keeps_the_result(staged, tmp_path):
    """The weekly workflow uploads `result.json` from --work-dir (#4520)."""
    import json
    work = tmp_path / "kept"
    assert mjb.main(["--work-dir", str(work)]) == mjb.EXIT_HOLD
    assert json.loads((work / "result.json").read_text(encoding="utf-8"))["holds"] is True


def test_a_result_that_cannot_be_written_is_exit_2_naming_the_flag(
        staged, monkeypatch, tmp_path, capsys):
    """A directory where result.json goes: one line naming --work-dir."""
    work = tmp_path / "kept"
    real = mjb.ensure_dir

    def then_block(path, **kw):
        real(path, **kw)
        if path == str(work):
            (work / "result.json").mkdir()
    monkeypatch.setattr(mjb, "ensure_dir", then_block)
    assert mjb.main(["--work-dir", str(work)]) == mjb.EXIT_NOT_MEASURED
    err = capsys.readouterr().err
    assert "--work-dir" in err and "result.json" in err and "Traceback" not in err, err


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


def test_a_fifo_in_the_tree_is_not_a_crash(tmp_path):
    """`copytree` ended on a FIFO with shutil.Error (an internal error);
    git records it as nothing and never opens it."""
    from _platform_fs import require_os_attrs
    require_os_attrs("mkfifo")
    tree = tmp_path / "conf.d"
    tree.mkdir()
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 1\n")
    os.mkfifo(tree / "pipe")
    work = tmp_path / "work"
    work.mkdir()
    _source, repo = mjb.prepare_repo(str(tree), str(work), 0, 0, "/unused")
    assert mjb._git(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines() == ["t.yaml"]


def test_a_relative_work_directory_is_used_where_it_is(tmp_path, monkeypatch):
    """git runs with -C: a relative work directory was read from inside
    itself (`w/w/repo`), then `cannot change to 'w/repo'`."""
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 1\n")
    (tmp_path / "w").mkdir()
    monkeypatch.chdir(tmp_path)
    source, repo = mjb.prepare_repo("tree", "w", 0, 0, "/unused")
    assert (repo, source) == (str(tmp_path / "w" / "repo"), str(tmp_path / "w" / "snapshot"))
    assert sorted(os.listdir(tmp_path / "w")) == ["repo", "snapshot"]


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


def _judge_main_with_report_at(monkeypatch, tmp_path, job, report):
    import json
    spec = {"job_dir": str(job), "report": report}
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(mjb, "judge", lambda spec: {"ok": True})
    monkeypatch.chdir(tmp_path)  # _judge_main changes into the job directory
    saved = [os.dup(0), os.dup(1), os.dup(2)]
    # As in the real judgement process: sys.stderr is fd 2 (pytest's is not).
    fd2 = open(2, "w", encoding="utf-8", closefd=False)
    monkeypatch.setattr(sys, "stderr", fd2)
    try:
        rc = mjb._judge_main(str(tmp_path / "spec.json"))
    finally:
        # Flushed here, while fd 2 is still the job's stderr; a line a full
        # disk refused is dropped with the wrapper, never flushed later into
        # whatever fd 2 is then.
        try:
            fd2.close()
        except OSError:
            pass
        for fd, old in enumerate(saved):
            os.dup2(old, fd)
            os.close(old)
    return rc


def test_a_report_the_judgement_process_cannot_write_is_exit_2_not_a_traceback(
        monkeypatch, tmp_path):
    """In the judgement process: the report write fails (disk full) — exit 2
    and one line on the job's stderr, never an internal error."""
    job = tmp_path / "job"
    job.mkdir()
    rc = _judge_main_with_report_at(monkeypatch, tmp_path, job,
                                    str(tmp_path / "missing" / "report.json"))
    assert rc == mjb.EXIT_NOT_MEASURED
    err = (job / "stderr").read_text(encoding="utf-8")
    assert "judgement process: cannot write" in err and "Traceback" not in err, err


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_report_failure_is_exit_2_even_when_stderr_cannot_be_written(monkeypatch, tmp_path):
    """The disk is full for the job's stderr too: the line is lost, the
    exit status is not."""
    job = tmp_path / "job"
    job.mkdir()
    symlink_or_skip("/dev/full", job / "stderr")  # every write: ENOSPC
    rc = _judge_main_with_report_at(monkeypatch, tmp_path, job,
                                    str(tmp_path / "missing" / "report.json"))
    assert rc == mjb.EXIT_NOT_MEASURED


def test_writes_are_chosen_from_the_commit_not_a_later_tree(tmp_path, da_guard_binary):
    """The file, its tenants and the bumped bytes all come from the commit:
    a tenant renamed in the tree after it was committed is neither measured
    nor written."""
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
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 1\n")
    work = tmp_path / "work"
    work.mkdir()
    _source, repo = mjb.prepare_repo(str(tree), str(work), 0, 0, "/unused")
    (tree / "t.yaml").write_bytes(b"tenants:\n  t1:\n    x: 20\n")
    assert mjb._bump_value(repo, "t.yaml") == b"tenants:\n  t1:\n    x: 2\n"


def test_a_job_directory_that_cannot_be_made_is_exit_2_named(monkeypatch, tmp_path, capsys):
    """The run's temporary directory is unusable (here: a file in its place):
    the job directory's mkdir is `ensure_dir`'s refusal, exit 2 naming the
    path — it was an `os.makedirs` traceback (an internal error)."""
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
