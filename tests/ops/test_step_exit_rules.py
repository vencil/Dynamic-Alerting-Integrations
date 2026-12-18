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
    ("set +e\npytest tests/\n", True, "errexit off, no exit after"),
    ("set +o errexit\npytest\n", True, "long spelling"),
    ("set +eu\npytest\n", True, "combined flags"),
    ("cat log || true\nexit 0\n", True, "exit 0 is success"),
    ("cat log || true\nexit 256\n", True, "256 wraps to 0"),
    ('cat log || true\nexit "$rc"\n', True, "not a literal failure"),
    ("cat log || true && exit 1\n", True, "&& is not the next command"),
    ("cat log || true\necho done\nexit 1\n", True, "exit is not NEXT"),
    ("if x; then\n  cat log || true\nfi\nexit 1\n", True, "`fi` comes first"),
    ("cat log >&2 || true\nexit 1\n", False, "diagnostic then fail — ci.yml"),
    ("cat log || true   # why\n\n  # more\n  exit 1\n", False,
     "comments and blank lines between"),
    ("cat log || true; exit 2\n", False, "same line, `;`"),
    ("set +e\nexit 1\n", False, "degenerate but still fails"),
    ('echo "a # || true here"\n', True, "fail-closed on a swallow-looking string"),
    ("pytest  # || true\n", True,
     "read as written: a swallow in a comment is refused (the cost of `views`)"),
    ("pytest tests/\n", False, "plain"),
    # Spellings that got past the first version of the pattern.
    ("(pytest || true)\n", True, "subshell: `)` after `true`"),
    ("x=$(pytest || true)\n", True, "command substitution"),
    ("set +Ee\npytest\n", True, "upper-case flag in the cluster"),
    ("set -u +e\npytest\n", True, "`+e` not the first argument"),
    ("cd x && set +e\npytest\n", True, "`set` after `&&`"),
    ("if y; then set +e; fi\npytest\n", True, "`set` after `then`"),
    ("set +o pipefail +o errexit\npytest\n", True, "second `+o`"),
    ("set +E\npytest\n", False, "errtrace, not errexit"),
    ("set -euo pipefail\n", False, "turns errexit ON"),
    ("set +o pipefail\n", False, "not errexit"),
    ("echo set +e\n", False, "an argument, not a `set` command"),
    # A comment must not join two lines into one command.
    ("echo setup # why\nset +e\nfalse\n", True, "`set` after a commented line"),
    ("false || true # why\nexit 1\n", False, "comment right before the exit"),
    # An `exit` that only leaves a child process is no verdict.
    ('echo "$(false || true\nexit 1\n)"\necho done\n', True,
     "exit inside command substitution"),
    ("(false || true\nexit 1)\necho done\n", True, "exit inside a subshell"),
    ("x=`false || true\nexit 1`\n", True, "exit inside backquotes"),
    ("case $a in\n  b) false || true\n  exit 1;;\nesac\n", True,
     "unsure nesting refuses (case pattern)"),
    ("case x in\n  x) echo $(false || true\nexit 1\n);;\nesac\necho done\n",
     True, "a `$(` after a case `)` must not read as back to top level"),
    ("if x; then\n  cat log || true\n  exit 1\nfi\n", False,
     "an `if` branch is the same shell"),
    ("echo '(' ; cat log || true\nexit 1\n", False, "quoted paren ignored"),
    ('echo "a \\\\"\ncat log || true\nexit 1\n', False,
     "an escaped backslash does not escape the closing quote"),
    ('echo \\( ; cat log || true\nexit 1\n', False, "escaped paren ignored"),
    # #4952 review: each reproduced with `bash -e` reaching the end (rc 0).
    ("set \\\n  +e\nfalse\n", True, "`set` continued onto the next line"),
    ("pytest || \\\n  true\n", True, "`|| true` split by a continuation"),
    ("echo 'a \\\n'\npytest\n", False, "no continuation inside single quotes"),
    ("{ cat log || true\n  exit 1\n} | tee out\necho done\n", True,
     "exit inside a piped brace group ends the child only"),
    ("for f in a; do\n  cat $f || true\n  exit 1\ndone | tee out\n", True,
     "exit inside a piped loop ends the child only"),
    ("{ cat log || true\n  exit 1\n} >&2\n", False, "a redirected group is not piped"),
    ('msg="a\n#x" ; set +e\nfalse\n', True,
     "a quoted string spans lines: the `#` is not a comment"),
    ("echo x\\\n#note; set \\\n+e\nfalse\n", True,
     "continuation first: `x#note` is one word, not a comment"),
    ("echo x\\\n#note; set \\\n+o errexit\nfalse\n", True,
     "same, long spelling"),
    ("pytest # why \\\nset +e\n", True,
     "a backslash ending a comment continues nothing: `set` is a command"),
    ("echo \\# ; cat log || true\nexit 1\n", False, "an escaped `#` is no comment"),
    ('echo "escape \\\\" # ; set +e\nfalse\n', True,
     "a `set +e` in a comment is refused too: no stripper decides it"),
    ("{\n  false || true\n  exit 1\n} 2>/dev/null | cat\necho done\n", True,
     "a redirection between the group and its pipe"),
    ("echo x\\ #note; set \\\n+e\nfalse\n", True,
     "an escaped space is part of the word: the `#` is no comment"),
    ("echo x\\ #note; set \\\n+o errexit\nfalse\n", True, "same, long spelling"),
    ("echo a;# c\nset +e\nfalse\n", True, "`#` after `;` opens a comment; `set` is next"),
    ("echo \\ #note; set \\\n+e\nfalse\n", True,
     "an escaped space starts a word that the `#` continues"),
    # #4952 review, fifth round — fixed by reading raw text, not by modelling
    # the construct; each reproduced with `bash -e` reaching the end.
    ("true $'\\' #'; set +e\nfalse\ntrue\n", True,
     "`\\'` does not close an ANSI-C quote: `set +e` runs"),
    ("true $'\\' #'; set +o errexit\nfalse\ntrue\n", True, "same, long spelling"),
    ("true $'\\' #'; pytest || true\n", True, "same, `|| true`"),
    ("# note \\\nset +e\nfalse\n", True,
     "a backslash ending a comment continues nothing"),
    ("# note \\\nset +o errexit\nfalse\n", True, "same, long spelling"),
    ("echo $'a'\ncat log || true\nexit 1\n", True,
     "after an ANSI-C quote the exemption is refused (unmodelled, fail closed)"),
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
    assert "printenv" not in rules.strip_comments("true # printenv CI\n")


def test_the_exit_lookahead_does_not_backtrack() -> None:
    """CodeQL (#4952): overlapping repeated alternatives in `THEN_EXIT` were
    exponential on `;` + many `\\t#\\n`. Linear now: a long run must still
    answer, and say no (no `exit` at the end)."""
    assert rules.THEN_EXIT.match(";" + "\t#\n" * 20000 + "echo") is None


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
