"""One rule for the shell spellings of `continue-on-error`, two places that use it.

A required check is green when its job's steps succeed. `continue-on-error`
on a step, and its shell spellings — `|| true`, `|| :`, `set +e`,
`set +o errexit` — make a step succeed over a failure, so on a job that
decides a required check they turn a failure into a green check. Two modules
apply the rule, to different jobs:

  * `test_ci_aggregate_gate_contract.py` — every job in an aggregate gate's
    decision path (the `kind: gate` entries of `.github/required-checks.yaml`);
  * `test_required_checks_ssot.py` — the job behind each `kind: job` entry,
    which reports its check directly (#4939).

The rule lives here so the two cannot drift: until #4939 the patterns sat in
the aggregate module and the `kind: job` checks had no step rule at all.

What a step may do:
  * swallow an exit status only when the next command is `exit 1..255` at the
    top level of the script (`swallow_problems`) — a diagnostic on the way to
    failing is the one use that keeps the step's verdict;
  * run only under a shell that keeps errexit (`shell_problems`: unset,
    `bash` or `sh`);
  * for a local composite action (`uses: ./…`), the same, step by step
    (`run_steps` follows it).

⛔ The swallow scans read the script as written (`views`), never through a
comment stripper. A stripper that guesses one bash construct wrong deletes
the `set +e` after it, and the #4952 review found a new such construct in
each of five rounds (quotes across lines, continuation order, escaped
blanks, `$'…'`, a backslash ending a comment). Reading raw text cannot hide
a command; its cost is that a swallow spelled inside a comment or a string
is refused too — none of the repo's `run:` scripts had one when this
changed. Bash grammar is modelled only where a mistake can at worst REFUSE
the exemption (`at_top_level`), or for the gate's accept-set scanners,
which still need comments gone (`lex`).

⚠️ NOT covered — the pattern is four spellings, not a proof that a step's
status survives:
  * synonyms of `true`: `|| /bin/true`, `|| command true`, `|| 'true'`,
    `|| exit 0`, `|| echo failed`;
  * other shapes that end in success: `cmd; true`, `if cmd; then :; fi`, a
    trailing `exit 0`;
  * a REMOTE action's steps (`uses: org/repo@sha`) — only `./` actions are
    read.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


@functools.lru_cache(maxsize=None)
def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def resolved_shell(workflow: dict, job: dict, step: dict) -> str | None:
    """step > job `defaults.run` > workflow `defaults.run` > unspecified."""
    for holder in (step,
                   (job.get("defaults") or {}).get("run") or {},
                   (workflow.get("defaults") or {}).get("run") or {}):
        if "shell" in holder:
            return str(holder["shell"])
    return None


# ⛔ The shell spellings of `continue-on-error`. One pattern, three uses:
#   * on an aggregate GATE SCRIPT, banned outright
#     (`_gate_script_problems` in the aggregate module) — a verdict has no
#     best-effort work by construction;
#   * on every other step in a gate's decision path, and on every step of a
#     `kind: job` required check, banned unless the very next command is
#     `exit 1..255` (`swallow_problems`): printing a diagnostic on the way to
#     failing is the one use that keeps the step's verdict. The leg half
#     used to be a documented gap, held open by a
#     best-effort `|| true` on `python-tests-run`'s "Install amtool" step;
#     that went with #4917. Narrowing the rule to "steps that run tests"
#     instead was tried twice and failed both times (`pytest tests/` names
#     no tracked file), which is why the scope is every step, not a guess at
#     which steps matter.
# `set` is matched at any command boundary, with the `+…e` cluster or
# `+o errexit` anywhere in its arguments: `cd x && set +e`, `then set +e`,
# `set -u +e`, `set +Ee` and `set +o pipefail +o errexit` all switch errexit
# off and were all missed when the pattern wanted `set +e` at line start.
SET_AT_BOUNDARY = r"(?:^|[;&|({]|\b(?:then|do|else)\b)[ \t]*set\b[^\n;&|)]*?[ \t]"
EXIT_SWALLOW = re.compile(r"\|\|\s*(?:true|:)(?=\s|$|;|&|\))"
    rf"|(?m:{SET_AT_BOUNDARY}\+[A-Za-z]*e)"
    rf"|(?m:{SET_AT_BOUNDARY}\+o[ \t]+errexit)")


def strip_comments(script: str) -> str:
    """Drop bash comments — and ONLY bash comments.

    ⛔ This was `re.sub(r"(?m)#.*$", "", script)`, which also eats a `#` inside
    a quoted string. bash does not. One extra character in an existing echo —
    `echo "… #"; if printenv CI; then :; fi` — blinded BOTH scanners that run
    on the stripped text (`_TEST_OPERATORS` and `_command_words`) and put
    every rejected spelling back on the table: `[ -v CI ]`, `printenv`, the
    file tests. The command accept-set was introduced as the answer to "the
    ways to reach runner state have no last member"; it was bypassable with
    one character. Quote state is tracked here rather than pattern-matched,
    because that is the thing the previous version guessed at.
    """
    return lex(script)[0]


# Unquoted, unescaped characters after which a new word starts: blanks and
# bash's metacharacters.
_WORD_BREAKS = frozenset(" \t\n;&|()<>")


def lex(script: str) -> tuple[str, list[int]]:
    """`script` as bash reads it before splitting commands — comments dropped,
    backslash-newline continuations removed — and, for each character kept,
    its index in `script` (so a problem can name the original line).

    ONE pass, in bash's own order. ⛔ Two passes in either order are wrong:
    stripping comments first ate `set` in `echo x\\` + newline +
    `#note; set \\` + newline + `+e` (bash joins the lines, so `#note` is
    part of the word `x#note`, not a comment); joining first would let a
    backslash at the end of a real comment pull the next line into it.
    Both found in the #4952 review.

    State: the open quote (it spans lines — resetting it at a newline read
    `msg="a` + `#x" ; set +e` as a comment and dropped the `set +e`), and
    whether the previous character was an escaping backslash. Single quotes
    hide everything, continuations included. A `#` starts a comment only
    outside quotes, unescaped, at the start of a word; the newline that ends
    the comment is kept, so the next line stays a separate command. An
    unclosed quote only keeps text from being stripped, which can make a
    check stricter, never blind. ⛔ A script with an ANSI-C quote (`$'…'`,
    where `\\'` does NOT close the string) keeps its comments: that state
    is not modelled, and keeping text is the direction that cannot blind a
    check (#4952 review: `true $'\\' #'; set +e`).
    """
    keep_comments = "$'" in script
    kept: list[str] = []
    where: list[int] = []
    quote, index = "", 0
    # A `#` opens a comment only at the start of a word. ⛔ Not "after a
    # space": an escaped space (`x\\ #note`) belongs to the word, so that
    # `#` is not a comment and the `set` after it runs (#4952 review).
    word_start = True
    while index < len(script):
        char = script[index]
        if quote == "'":
            if char == "'":
                quote = ""
        elif char == "\\":
            if script.startswith("\\\n", index):     # continuation
                index += 2
                continue
            kept += [char] + ([script[index + 1]] if index + 1 < len(script) else [])
            where += [index] + ([index + 1] if index + 1 < len(script) else [])
            index += 2
            word_start = False
            continue
        elif char == '"':
            quote = "" if quote else '"'
        elif char == "'" and not quote:
            quote = "'"
        elif char == "#" and not keep_comments and word_start:   # never in quotes
            newline = script.find("\n", index)
            if newline < 0:
                break
            index = newline        # the comment goes; its newline stays
            continue
        word_start = not quote and char in _WORD_BREAKS
        kept.append(char)
        where.append(index)
        index += 1
    return "".join(kept), where


# What may follow a swallow: the rest of the swallowing word (`set +eu`),
# a comment, one separator, blank or comment lines, then `exit N`. It reads
# raw text (`views`), so comments are skipped here; skipping one wrongly can
# only grant the exemption to a swallow that `views` saw in the first place.
# ⛔ The two repeated alternatives must not overlap: `\s*#…\n | \s` both took
# blanks, which CodeQL flagged as exponential backtracking on `;` followed by
# many `\t#\n` (#4952). `#` cannot start a `\s` match, so each character has
# one way through.
THEN_EXIT = re.compile(r"[^\s;&|]*[ \t]*(?:#[^\n]*)?(?:;|\n)"
                       r"(?:#[^\n]*\n|\s)*exit[ \t]+(\d+)[ \t]*(?:;|\n|$|#)")


def at_top_level(script: str, position: int) -> bool:
    """Is `position` outside every subshell, command substitution and
    backquote? An `exit` inside `$( … )` or `( … )` ends only that child
    process, so the step goes on and can still succeed.

    Counts unquoted and double-quoted `(`/`)` (a `$(` opens inside double
    quotes too); single quotes hide everything. ⚠️ A `case` pattern's bare
    `)` drives the count below zero, and once it has been below zero the
    count is unsure for good — a later `$(` would bring it back to zero
    inside a command substitution. Unsure is read as NOT top level: the
    exemption is refused, never granted — and so is any position after an
    ANSI-C quote (`$'…'`), whose escapes this count does not model.
    """
    if "$'" in script[:position]:
        return False
    depth, quote, backquote, unsure, escaped = 0, "", False, False, False
    for char in script[:position]:
        if quote == "'":
            if char == "'":
                quote = ""
            continue
        # A state, not a look-back: in `"a \\"` the second backslash is
        # escaped by the first and the quote after it closes the string.
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == "'" and not quote:
            quote = "'"
        elif char == '"':
            quote = "" if quote else '"'
        elif char == "`":
            backquote = not backquote
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            unsure = unsure or depth < 0
    return depth == 0 and not backquote and not quote and not unsure


# A compound command whose output is piped runs in a subshell, so an `exit`
# inside it ends only that child: `{ cat log || true; exit 1; } | tee x` goes
# on, and under the unset shell (`bash -e`, no pipefail) the step succeeds
# (#4952 review). ⛔ Fail-closed on ANY pipe after the `exit`, not on the
# shapes `} |`, `fi |`, … — that list was beaten by `} 2>/dev/null | cat`
# in the next review round. A pipe after the exemption's `exit`, enclosing it
# or not, refuses the exemption; `||` is not a pipe.
PIPE_AFTER = re.compile(r"(?<!\|)\|(?!\|)")


def views(script: str) -> list[tuple[str, list[int]]]:
    """The script as written, and with every backslash-newline removed —
    blindly, in comments and quotes too — each with its map back to
    `script`. A swallow in EITHER is a swallow: the first sees `set +e` on a
    line a stripper might have joined into a comment, the second sees
    `set \\` + newline + `+e` as bash does. Neither drops a character
    another reading would keep, so neither can hide a command."""
    joined, where, index = [], [], 0
    while index < len(script):
        if script.startswith("\\\n", index):
            index += 2
            continue
        joined.append(script[index])
        where.append(index)
        index += 1
    return [(script, list(range(len(script)))), ("".join(joined), where)]


def swallow_tokens(script: str) -> list[str]:
    """Every swallow spelling in any of `views`, exemption or not."""
    return [m.group(0) for text, _ in views(script)
            for m in EXIT_SWALLOW.finditer(text)]


def swallow_problems(script: str, label: str) -> list[str]:
    """PURE. Every exit-status swallow in a step that is not a diagnostic on
    the way to failing.

    The one shape allowed: the next command after the swallow is `exit N`
    with N in 1..255 (`exit 256` is `exit 0`). Anything else — no `exit`,
    `exit 0`, `exit "$rc"`, an `&&` chain, the `exit` inside a different
    branch — is refused, because the step's status is then whatever the
    commands after the swallow say rather than what the swallowed one did.
    Both must also sit outside any subshell or command substitution
    (`at_top_level`): `"$(false || true` + `exit 1` + `)"` exits the child;
    and no pipe may follow the `exit` (`PIPE_AFTER`). Read on every one of
    `views`; a swallow the exemption fails to cover in any of them is a
    problem, reported once per line.
    """
    problems, lines_seen = [], set()
    for text, where in views(script):
        for match in EXIT_SWALLOW.finditer(text):
            follow = THEN_EXIT.match(text, match.end())
            if (follow and 1 <= int(follow.group(1)) <= 255
                    and at_top_level(text, match.start())
                    and not PIPE_AFTER.search(text, follow.end())):
                continue
            start = where[match.start()] if match.start() < len(where) else len(script)
            line_no = script.count("\n", 0, start) + 1
            if line_no in lines_seen:
                continue
            lines_seen.add(line_no)
            problems.append(_swallow_message(script, label, line_no))
    return problems


def _swallow_message(script: str, label: str, line_no: int) -> str:
    line = script.splitlines()[line_no - 1].strip()
    return (
        f"{label}, line {line_no}: `{line}` swallows an exit status and "
        "the next command is not `exit 1..255`. `|| true`, `|| :` and "
        "`set +e` are the shell spellings of `continue-on-error`, banned "
        "on this step for the same reason: the step reports success, "
        "the job reports success, and the required check goes green over "
        "a failure. The one accepted use is printing a diagnostic on the "
        "way out — `cat log >&2 || true` followed by `exit 1`. A swallow "
        "spelled in a comment or a string counts too: the script is read as "
        "written, so no misread comment can hide a real one.")


def run_steps(steps: list, where: str, seen: set[str],
              fallback_shell: str | None = None,
               ) -> tuple[list[tuple[str, str, str | None]], list[str]]:
    """Every `run:` script under `steps` with the shell it runs under, local
    composite actions followed.

    A local composite action's steps run inside the job as surely as its own,
    so skipping them would let a swallow live one file away. An action path
    that resolves to nothing is a problem, not a skip, and so is a
    `continue-on-error` on one of the action's steps (`step_coe_problems`;
    the job's own steps are the caller's to check). `fallback_shell` is the
    job/workflow `defaults.run.shell`; a composite step has no defaults.
    """
    scripts: list[tuple[str, str, str | None]] = []
    problems: list[str] = []
    for step in steps or []:
        name = step.get("name", step.get("uses"))
        if isinstance(step.get("run"), str):
            shell = step["shell"] if "shell" in step else fallback_shell
            scripts.append((f"{where} step {name!r}", step["run"],
                            None if shell is None else str(shell)))
        uses = str(step.get("uses", ""))
        if not uses.startswith("./") or uses in seen:
            continue
        seen.add(uses)
        found = [p for p in (ROOT / uses / "action.yml", ROOT / uses / "action.yaml")
                 if p.is_file()]
        if not found:
            problems.append(f"{where} step {name!r}: local action {uses} has no "
                            "action.yml, so its steps were not read")
            continue
        runs = (_load(found[0]).get("runs") or {})
        problems += step_coe_problems(runs.get("steps") or [], f"{where} → {uses}")
        more, missing = run_steps(runs.get("steps") or [], f"{where} → {uses}", seen)
        scripts += more
        problems += missing
    return scripts, problems


# Shells whose GitHub-supplied template keeps errexit on: unset and `bash`
# run `bash -e {0}` / `bash --noprofile --norc -eo pipefail {0}`, `sh` runs
# `sh -e {0}`. ⛔ A custom template such as `bash {0}` drops `-e` and switches
# errexit off without writing any of the spellings `EXIT_SWALLOW` looks for.
ERREXIT_SHELLS = frozenset({"bash", "sh"})


def shell_problems(shell: str | None, label: str) -> list[str]:
    """PURE. A step that decides a required check must run under a shell
    that keeps errexit."""
    if shell is None or shell in ERREXIT_SHELLS:
        return []
    return [f"{label}: `shell: {shell}` — only an unset shell, `bash` or `sh` "
            "is accepted on a step that decides a required check. A custom "
            "template like `bash {0}` runs without `-e`, which is `set +e` "
            "with nothing to see; any other interpreter has its own rules "
            "for what a failure is, none of which this module reads."]


def step_coe_problems(steps: list, where: str) -> list[str]:
    """PURE. Every step under `steps` that carries a `continue-on-error` key.

    Documented: "When a `continue-on-error` step fails, the `outcome` is
    `failure`, but the final `conclusion` is `success`" (contexts reference,
    `steps.<step_id>`), so the job — and the required check it reports —
    concludes success over the failure.

    ⛔ The key's presence, not its truthiness. PyYAML resolves the YAML 1.1
    bool family (`off`/`no`) to `False` while GitHub Actions does not treat
    those as booleans, so a truthiness test reads `continue-on-error: off` as
    disabled here and possibly enabled there. `continue-on-error: false` is
    refused too: it does nothing, and an expression in its place is one edit
    away.
    """
    return [f"{where} step {step.get('name', step.get('uses'))!r} sets "
            f"`continue-on-error: {step['continue-on-error']!r}`"
            for step in steps or [] if "continue-on-error" in step]
