"""scripts/ops/ci_lint_hooks.py — the Lint job's hook list is derived (#5021 PR-4).

What the selection IS is held by tests/lint/test_precommit_ci_ledger.py (it
reads the workflow through expand_lint_runner, so every gated hook is either
run by this script or in the ledger). Here: the selection rule on synthetic
input, that a red hook does not stop the rest and fails the run, that bad
inputs are exit 2 rather than "nothing to run", and that the Lint job runs the
script as a bare line.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests"))
from _ci_lint_wiring import (  # noqa: E402
    CI_WORKFLOW, LINT_JOB, LINT_RUNNER, _load_workflow, _logical_shell_lines,
    expand_lint_runner)


def _load():
    spec = importlib.util.spec_from_file_location(
        "ci_lint_hooks", REPO / "scripts" / "ops" / "ci_lint_hooks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONFIG = {"repos": [{"hooks": [
    {"id": "auto"},
    {"id": "manual-only", "stages": ["manual"]},
    {"id": "both", "stages": ["pre-commit", "manual"]},
    {"id": "push-only", "stages": ["pre-push"]},
    {"id": "in-ledger"},
]}]}
LEDGER = {"hooks": [{"id": "in-ledger", "category": "exempt"}]}


def test_selection_is_gated_hooks_minus_ledger_in_config_order():
    mod = _load()
    assert mod.select(CONFIG, LEDGER) == [("auto", False), ("manual-only", True), ("both", False)]
    assert mod.command("manual-only", True) == [
        "pre-commit", "run", "manual-only", "--hook-stage", "manual", "--all-files"]


def test_a_hook_a_workflow_calls_by_id_is_left_to_that_step():
    """ci-lock-check runs in its own step, only when the lock's inputs change
    (it needs PyPI). Running it again here, on every PR, would undo that."""
    mod = _load()
    assert mod.select(CONFIG, LEDGER, {"auto"}) == [("manual-only", True), ("both", False)]


@pytest.mark.parametrize("script, want", [
    pytest.param("pre-commit run a --all-files", {"a"}, id="bare"),
    pytest.param("pre-commit run --all-files", set(), id="flag-names-nothing"),
    pytest.param("# pre-commit run a", set(), id="comment-line"),
    pytest.param("true  # pre-commit run a", set(), id="trailing-comment"),
    pytest.param("pre-commit run \\\n  a --all-files", {"a"}, id="continuation"),
    pytest.param("# note \\\npre-commit run a", {"a"}, id="comment-does-not-continue"),
    pytest.param("x; pre-commit run a && pre-commit run b", {"a", "b"}, id="separators"),
])
def test_called_by_id_reads_run_scripts(script, want):
    mod = _load()
    wf = {"w.yml": {"jobs": {"j": {"steps": [{"run": script}]}}}}
    assert mod.called_by_id(wf) == want


# #5021 PR-5b: a call takes a hook out of Lint only when it ENFORCES the hook.
_ENFORCING_CASES = [
    pytest.param({}, {}, "pre-commit run a --all-files", {"a"}, id="plain-removed"),
    pytest.param({}, {}, "pre-commit run a; echo done", {"a"}, id="id-stops-at-separator"),
    pytest.param({}, {}, "pre-commit run a&& echo done", {"a"}, id="id-stops-at-and"),
    pytest.param({}, {"if": "github.event_name == 'push'"}, "pre-commit run a --all-files",
                 set(), id="step-if-stays"),
    pytest.param({"if": "always()"}, {}, "pre-commit run a --all-files", set(),
                 id="job-if-stays"),
    pytest.param({}, {"continue-on-error": True}, "pre-commit run a --all-files", set(),
                 id="step-continue-on-error-stays"),
    pytest.param({"continue-on-error": "${{ matrix.experimental }}"}, {},
                 "pre-commit run a --all-files", set(), id="job-continue-on-error-expr-stays"),
    pytest.param({}, {"continue-on-error": False}, "pre-commit run a --all-files", {"a"},
                 id="continue-on-error-false-removed"),
    pytest.param({}, {}, "pre-commit run a --all-files || true", set(), id="or-true-stays"),
    pytest.param({}, {}, "pre-commit run a --all-files || :", set(), id="or-colon-stays"),
    pytest.param({}, {}, "pre-commit run a --all-files || echo failed", set(),
                 id="or-echo-stays"),
    pytest.param({}, {}, "pre-commit run a \\\n  --all-files || true", set(),
                 id="or-true-after-continuation-stays"),
    pytest.param({}, {}, "pre-commit run a --all-files && b || true", set(),
                 id="or-true-on-the-list-stays"),
    pytest.param({}, {}, "pre-commit run a --all-files || exit 1", {"a"},
                 id="or-exit-1-removed"),
    pytest.param({}, {}, "pre-commit run a --all-files || false", {"a"}, id="or-false-removed"),
    pytest.param({}, {}, "pre-commit run a --all-files; b || true", {"a"},
                 id="or-true-of-the-next-command-removed"),
    pytest.param({}, {}, "if [ -z \"$B\" ]; then\n  pre-commit run a --all-files\nelse\n"
                 "  pre-commit run a --from-ref \"$B\" --to-ref HEAD\nfi", {"a"},
                 id="shell-if-inside-run-removed"),
]


@pytest.mark.parametrize("job_keys, step_keys, script, want", _ENFORCING_CASES)
def test_only_an_enforcing_call_takes_a_hook_out_of_lint(job_keys, step_keys, script, want):
    """A step with `if:` may be skipped, `|| true` swallows the rc: either way
    no ci.yml step enforces the hook, so Lint must keep running it."""
    mod = _load()
    wf = {"w.yml": {"jobs": {"j": {**job_keys, "steps": [{**step_keys, "run": script}]}}}}
    assert mod.called_by_id(wf) == want
    assert mod.select(CONFIG | {"repos": [{"hooks": [{"id": "a"}, {"id": "z"}]}]},
                      {"hooks": []}, mod.called_by_id(wf)) == (
        [("z", False)] if want else [("a", False), ("z", False)])


@pytest.mark.parametrize("job_keys, step_keys, script, want", _ENFORCING_CASES)
def test_the_ledger_reads_enforcement_the_same_way(job_keys, step_keys, script, want):
    sys.path.insert(0, str(REPO / "tests" / "lint"))
    from test_precommit_ci_ledger import hooks_called_by_id  # noqa: PLC0415

    wf = {"w.yml": {"jobs": {"j": {**job_keys, "steps": [{**step_keys, "run": script}]}}}}
    assert set(hooks_called_by_id(wf)) == want


def test_called_by_id_matches_the_ledger_reading():
    """The script reads by-id calls the way the ledger test does, so a hook it
    skips is one that test credits to a ci.yml step."""
    sys.path.insert(0, str(REPO / "tests" / "lint"))
    from test_precommit_ci_ledger import hooks_called_by_id  # noqa: PLC0415

    mod = _load()
    workflows = mod._workflows()
    assert mod.called_by_id(workflows) == set(hooks_called_by_id(workflows))
    assert "ci-lock-check" in mod.called_by_id(workflows)


def test_only_ci_yml_calls_take_a_hook_out_of_lint():
    """A by-id call in a scheduled or conditional workflow would otherwise drop
    the hook from every PR's Lint run (#5036 review)."""
    mod = _load()
    assert set(mod._workflows()) == {"ci.yml"}


def test_default_stages_apply():
    mod = _load()
    cfg = {"default_stages": ["pre-push"], "repos": [{"hooks": [{"id": "a"}, {"id": "b", "stages": ["pre-commit"]}]}]}
    assert mod.select(cfg, {"hooks": []}) == [("b", False)]


@pytest.mark.parametrize("config,ledger", [
    ({}, LEDGER),
    (CONFIG, {}),
    (CONFIG, {"hooks": [{"category": "a"}]}),
    ({"repos": [{"hooks": [{"id": "in-ledger"}]}]}, LEDGER),  # selects nothing
])
def test_bad_inputs_are_input_errors(config, ledger):
    mod = _load()
    with pytest.raises(mod.InputError):
        mod.select(config, ledger)


def test_a_red_hook_does_not_stop_the_rest_and_fails_the_run(capsys, monkeypatch):
    mod = _load()
    ran = []

    def runner(cmd):
        ran.append(cmd[2])
        return 1 if cmd[2] == "auto" else 0

    import _lib_compat  # put on sys.path by the module
    monkeypatch.setattr(_lib_compat, "relay_child", runner)
    rc = mod.run([("auto", False), ("manual-only", True)])
    assert rc == 1 and ran == ["auto", "manual-only"]
    out = capsys.readouterr().out
    assert "1/2 hooks passed" in out and "red: auto (rc 1)" in out


def test_all_green_is_zero(monkeypatch):
    mod = _load()
    import _lib_compat  # put on sys.path by the module
    monkeypatch.setattr(_lib_compat, "relay_child", lambda cmd: 0)
    assert mod.run([("a", False)]) == 0


def test_the_real_selection_lists():
    mod = _load()
    assert mod.main(["--list"]) == 0


def test_the_lint_job_runs_the_runner_as_a_bare_line():
    job = _load_workflow(CI_WORKFLOW)["jobs"][LINT_JOB]
    hits = [s for s in job["steps"]
            if any(ln.split() == LINT_RUNNER for ln in _logical_shell_lines(str(s.get("run") or "")))]
    assert len(hits) == 1, "the Lint job must run scripts/ops/ci_lint_hooks.py exactly once"
    assert not {"if", "continue-on-error", "shell"} & set(hits[0]), hits[0]


def test_only_a_bare_runner_line_is_expanded():
    wf = {"jobs": {"lint": {"steps": [
        {"run": "python3 scripts/ops/ci_lint_hooks.py\n"},
        {"run": "python3 scripts/ops/ci_lint_hooks.py || true\n"},
    ]}}}
    out = expand_lint_runner({"ci.yml": wf}, lines=["pre-commit run x --all-files"])
    steps = out["ci.yml"]["jobs"]["lint"]["steps"]
    assert steps[0]["run"].split("\n")[0] == "pre-commit run x --all-files"
    assert "pre-commit run x" not in steps[1]["run"]
    assert wf["jobs"]["lint"]["steps"][0]["run"].startswith("python3"), "input mutated"
