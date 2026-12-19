"""`tests/_workflow_steps.py::load_workflow` / `load_precommit` (#4966).

The shared loaders parse each checkout file once per process with libyaml.
What a caller may rely on, pinned here on the functions themselves:

  * the result equals what `yaml.safe_load` returns, with the trigger block
    under `"on"` instead of the YAML 1.1 boolean True;
  * every call hands out its own copy, so a test that edits what it got
    cannot change what the next test reads;
  * a file outside the checkout (a test's `tmp_path`) is read every time.
"""
from __future__ import annotations

import os

import yaml

from _workflow_steps import (
    PRECOMMIT_CONFIG,
    WORKFLOW_DIR,
    load_precommit,
    load_workflow,
)


def test_a_workflow_reads_as_safe_load_with_on_as_a_string_key() -> None:
    raw = yaml.safe_load((WORKFLOW_DIR / "ci.yml").read_text(encoding="utf-8"))
    assert True in raw, "premise: PyYAML reads the bare key `on` as True"
    got = load_workflow("ci.yml")
    assert True not in got and got["on"] == raw[True]
    assert {k: v for k, v in got.items() if k != "on"} == {
        k: v for k, v in raw.items() if k is not True}
    assert load_workflow(WORKFLOW_DIR / "ci.yml") == got


def test_each_call_gets_its_own_copy() -> None:
    """Counterfactual: returning the cached object makes the second read see
    the job the first caller deleted."""
    first = load_workflow("ci.yml")
    victim = next(iter(first["jobs"]))
    del first["jobs"][victim]
    assert victim in load_workflow("ci.yml")["jobs"]
    cfg = load_precommit()
    cfg["repos"].clear()
    assert load_precommit()["repos"]
    assert load_precommit() == yaml.safe_load(PRECOMMIT_CONFIG.read_text(encoding="utf-8"))


def test_a_file_outside_the_checkout_is_read_every_time(tmp_path) -> None:
    """A rewrite under `tmp_path` can keep the size and the timestamp tick, so
    such a file is never answered from a cache."""
    wf = tmp_path / "w.yml"
    wf.write_text("on: push\njobs: {a: {}}\n", encoding="utf-8")
    assert load_workflow(wf)["jobs"] == {"a": {}}
    stamp = os.stat(wf).st_mtime_ns
    wf.write_text("on: push\njobs: {b: {}}\n", encoding="utf-8")
    os.utime(wf, ns=(stamp, stamp))   # same size, same tick: the hard case
    assert load_workflow(wf)["jobs"] == {"b": {}}
