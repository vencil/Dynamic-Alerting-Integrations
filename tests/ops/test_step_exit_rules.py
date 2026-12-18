"""The step rules in `_step_exit_rules.py`, checked against inputs that make
them say NO as well as YES.

The rules are applied to the real workflows by two modules —
`test_ci_aggregate_gate_contract.py` (a gate's decision path) and
`test_required_checks_ssot.py` (a `kind: job` required check). This module
owns the controls, so each rule has one place that shows it can fail.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _step_exit_rules as rules  # noqa: E402  (tests/ops, inserted above)
from _step_exit_rules import (  # noqa: E402
    run_steps, shell_problems, step_coe_problems, swallow_problems)


# (script, must_reject, why). Rejections first, then what stays legal.
_SWALLOW_SAMPLES = (
    ("pytest tests/ || true\n", True, "the shape the rule exists for"),
    ("pytest tests/ || :\n", True, "`:` is `true`"),
    ("false || true>/dev/null\n", True, "a redirection right after `true` (#4952 review)"),
    ("false || :>/dev/null\n", True, "same after `:`"),
    ("false || true|cat\n", True, "a pipe right after `true`: `cat` sets the status"),
    ("false || true<in\n", True, "an input redirection right after `true`"),
    ("false || true_helper\n", False, "a different command whose name starts with `true`"),
    ("set +e\npytest tests/\n", True, "errexit off"),
    ("set +o errexit\npytest\n", True, "long spelling"),
    ("set +eu\npytest\n", True, "combined flags"),
    ("set +Ee\npytest\n", True, "upper-case flag in the cluster"),
    ("set -u +e\npytest\n", True, "`+e` not the first argument"),
    ("cd x && set +e\npytest\n", True, "`set` after `&&`"),
    ("if y; then set +e; fi\npytest\n", True, "`set` after `then`"),
    ("set +o pipefail +o errexit\npytest\n", True, "second `+o`"),
    ("(pytest || true)\n", True, "subshell: `)` after `true`"),
    ("x=$(pytest || true)\n", True, "command substitution"),
    # The exception that once let these through is gone (#4952): under
    # errexit the swallow before `exit 1` changed only the exit code.
    ("cat log >&2 || true\nexit 1\n", True, "no exception for a diagnostic"),
    ("cat log || true; exit 2\n", True, "same line, `;`"),
    ("false || true # note; exit 1\ntrue\n", True,
     "an `exit` in a comment never satisfied anything (#4952 review)"),
    ("true $( # )\nfalse || true\nexit 1\n)\n", True,
     "a `)` in a comment does not close the substitution (#4952 review)"),
    ("{ false || true; exit 1; } &\nwait\ntrue\n", True,
     "a backgrounded group's exit ends the child only (#4952 review)"),
    # Read as written: no comment or quote reading decides it.
    ('echo "a # || true here"\n', True, "a swallow-looking string"),
    ("pytest  # || true\n", True, "a swallow in a comment"),
    ('echo "escape \\\\" # ; set +e\nfalse\n', True, "a `set +e` in a comment"),
    ("set \\\n  +e\nfalse\n", True, "`set` continued onto the next line"),
    ("pytest || \\\n  true\n", True, "`|| true` split by a continuation"),
    ('msg="a\n#x" ; set +e\nfalse\n', True, "a quoted string spans lines"),
    ("echo x\\\n#note; set \\\n+e\nfalse\n", True, "`x#note` is one word"),
    ("pytest # why \\\nset +e\n", True, "a backslash ending a comment continues nothing"),
    ("echo x\\ #note; set \\\n+o errexit\nfalse\n", True, "an escaped space"),
    ("true $'\\' #'; set +e\nfalse\ntrue\n", True,
     "`\\'` does not close an ANSI-C quote: `set +e` runs"),
    ("true $'\\' #'; pytest || true\n", True, "same, `|| true`"),
    ("# note \\\nset +o errexit\nfalse\n", True, "comment ending in a backslash"),
    # Legal.
    ("pytest tests/\n", False, "plain"),
    ("cat log >&2\nexit 1\n", False, "the diagnostic, written without a swallow"),
    ("set +E\npytest\n", False, "errtrace, not errexit"),
    ("set -euo pipefail\n", False, "turns errexit ON"),
    ("set +o pipefail\n", False, "not errexit"),
    ("echo set +e\n", True, "refused like a swallow in a string: reword the literal"),
    ("if set +e; then pytest; fi\n", True, "`set` in a condition (#4952 review)"),
    ("while set +o errexit; do break; done\n", True, "long form in a loop condition"),
    ("! set +e\npytest\n", True, "negated"),
    ("offset +e\n", False, "`set` inside another word is not `set`"),
    ("a || b\n", False, "`||` to something other than `true`/`:`"),
)


def test_the_swallow_rule_can_actually_fail() -> None:
    """Both directions over `_SWALLOW_SAMPLES`, through the real function."""
    wrong = [f"{'accepted' if must else 'rejected'} {script!r} ({why})"
             for script, must, why in _SWALLOW_SAMPLES
             if bool(swallow_problems(script, "zq")) != must]
    assert not wrong, "\n  ".join([""] + wrong)
    shells = {shell: bool(shell_problems(shell, "zq"))
              for shell in (None, "bash", "sh", "bash {0}", "python", "pwsh")}
    assert shells == {None: False, "bash": False, "sh": False,
                      "bash {0}": True, "python": True, "pwsh": True}, shells


def test_no_comment_reading_hides_a_swallow_or_a_command() -> None:
    """The gate script's outright ban reads `swallow_tokens` (raw text), and
    the accept-set scanners' stripper keeps the comments of a script it
    cannot model. #4952 review, fifth round: `keep_comments=True` still
    joined a comment's trailing backslash onto `set +e`, and `$'\\''` read
    as a closed quote let `#` eat `printenv`."""
    assert rules.swallow_tokens("# note \\\nset +e\nfalse\n")
    assert rules.swallow_tokens("# note \\\nset +o errexit\nfalse\n")
    assert rules.swallow_tokens("set \\\n+e\n")
    assert "printenv" in rules.strip_comments("true $'\\' #'; printenv CI\n")
    assert "printenv" in rules.strip_comments("true $\\\n'\\' #'; printenv CI\n"), \
        "`$` + continuation + `'` is the same ANSI-C quote"
    assert "printenv" not in rules.strip_comments("true # printenv CI\n")
    assert any(line.startswith("printenv") for line in rules.strip_comments(
        "true $'x' # note \\\nprintenv CI\n").splitlines()), \
        "a comment's trailing backslash must not make the next command an argument"


def test_a_composite_action_step_is_followed(tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """`run_steps` must see a swallow one file away, and refuse a dangling path."""
    action = tmp_path / "acts" / "x"
    action.mkdir(parents=True)
    (action / "action.yml").write_text(
        "runs:\n  using: composite\n  steps:\n"
        "    - run: pytest || true\n      shell: bash\n")
    monkeypatch.setattr(rules, "ROOT", tmp_path)
    scripts, missing = run_steps([{"uses": "./acts/x"}, {"uses": "./acts/none"}],
                                  "w::j", set())
    assert [s for _label, s, _shell in scripts] == ["pytest || true"]
    assert [shell for *_rest, shell in scripts] == ["bash"]
    assert len(missing) == 1 and "./acts/none" in missing[0]
    assert swallow_problems(scripts[0][1], scripts[0][0])
    nested, _ = run_steps([{"run": "x"}], "w::j", set(), "bash {0}")
    assert nested[0][2] == "bash {0}", "job defaults must reach the step"




def test_the_step_coe_rule_reads_the_key_not_its_value() -> None:
    """`off` is False to PyYAML and not a boolean to GitHub; `false` is one
    edit from an expression. All three are refused, as is a real `true`."""
    steps = [{"run": "a"}, {"name": "b", "run": "b", "continue-on-error": True},
             {"name": "c", "run": "c", "continue-on-error": False},
             {"uses": "x/y@v1", "continue-on-error": "${{ always() }}"}]
    found = step_coe_problems(steps, "w::j")
    assert [p.split(" sets ")[0] for p in found] == [
        "w::j step 'b'", "w::j step 'c'", "w::j step 'x/y@v1'"], found
    assert step_coe_problems([], "w::j") == []


def test_a_step_with_no_name_or_uses_is_named_by_position() -> None:
    """A bare `run:` step was reported as `step None` (#4952 review)."""
    found = step_coe_problems([{"run": "a"}, {"run": "b", "continue-on-error": True}],
                              "w::j")
    assert [p.split(" sets ")[0] for p in found] == ["w::j step '#1'"], found
    scripts, _ = rules.run_steps([{"run": "a"}, {"name": "n", "run": "b"}], "w::j", set())
    assert [label for label, _, _ in scripts] == ["w::j step '#0'", "w::j step 'n'"], scripts


def test_a_composite_action_step_with_continue_on_error_is_refused(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The job's own steps are the caller's to check; an action's are not
    visible to the caller, so `run_steps` reports them."""
    action = tmp_path / "acts" / "y"
    action.mkdir(parents=True)
    (action / "action.yml").write_text(
        "runs:\n  using: composite\n  steps:\n"
        "    - run: pytest\n      shell: bash\n      continue-on-error: true\n")
    monkeypatch.setattr(rules, "ROOT", tmp_path)
    _scripts, problems = run_steps([{"uses": "./acts/y"}], "w::j", set())
    assert len(problems) == 1 and "continue-on-error" in problems[0], problems
