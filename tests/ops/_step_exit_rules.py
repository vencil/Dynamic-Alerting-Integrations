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
  * swallow no exit status at all (`swallow_problems`). ⛔ There used to be
    one exception — a swallow whose next command is `exit 1..255` — and it
    is gone (#4952): under errexit it buys nothing (`cat log >&2` failing
    fails the step anyway, and `exit 1` follows otherwise), while deciding
    "next command, top level, not piped, not backgrounded" took a bash
    parser that review kept finding holes in;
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
changed. Bash grammar is modelled only for the gate's accept-set scanners,
which still need comments gone (`lex`), and there it backs off to keeping
text whenever it meets a construct it does not model.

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


# ⛔ The shell spellings of `continue-on-error`. One pattern, two uses:
#   * on an aggregate GATE SCRIPT, banned outright
#     (`_gate_script_problems` in the aggregate module) — a verdict has no
#     best-effort work by construction;
#   * on every other step in a gate's decision path, and on every step of a
#     `kind: job` required check, banned too (`swallow_problems`). The leg
#     half used to be a documented gap, held open by a
#     best-effort `|| true` on `python-tests-run`'s "Install amtool" step;
#     that went with #4917. Narrowing the rule to "steps that run tests"
#     instead was tried twice and failed both times (`pytest tests/` names
#     no tracked file), which is why the scope is every step, not a guess at
#     which steps matter.
# `set` is matched as a word ANYWHERE, with the `+…e` cluster or
# `+o errexit` anywhere in its arguments: `cd x && set +e`, `then set +e`,
# `if set +e; then`, `set -u +e`, `set +Ee` and `set +o pipefail +o errexit`
# all switch errexit off. ⛔ Not "at a command boundary": that was a list of
# the words that may precede a command (`then`, `do`, `else`…), and each
# review found one it lacked (`if`/`elif`/`while`/`until`, #4952). Matching
# the word wherever it stands also refuses `echo set +e` — the same stance
# as a swallow spelled in a comment or a string: reword the literal.
SET_WORD = r"\bset\b[^\n;&|)]*?[ \t]"
# `true`/`:` end at any bash metacharacter, not only blank/;/&/): `|| true>/dev/null`
# and `|| true|cat` swallow too, and were missed (#4952 review).
EXIT_SWALLOW = re.compile(r"\|\|\s*(?:true|:)(?=[\s;&|()<>]|$)"
    rf"|(?m:{SET_WORD}\+[A-Za-z]*e)"
    rf"|(?m:{SET_WORD}\+o[ \t]+errexit)")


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

    ⛔ A script with an ANSI-C quote (`$'…'`, where `\\'` does NOT close the
    string; also `$` + continuation + `'`) is not lexed at all: the scanners
    get every view of `views` joined, comments kept. That state is not
    modelled, and a partial model was wrong twice (#4952 review: `true
    $'\\' #'; printenv CI`, then `true $'x' # note \\` + newline +
    `printenv CI`, where keeping the comment but still joining its trailing
    backslash made `printenv` an argument). Keeping text can only make a
    check stricter.
    """
    if "$'" in script or "$'" in script.replace("\\\n", ""):
        return "\n".join(text for text, _ in views(script))
    return lex(script)


# Unquoted, unescaped characters after which a new word starts: blanks and
# bash's metacharacters.
_WORD_BREAKS = frozenset(" \t\n;&|()<>")


def lex(script: str) -> str:
    """`script` as bash reads it before splitting commands — comments dropped,
    backslash-newline continuations removed.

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
    check stricter, never blind. ANSI-C quotes are not modelled: see
    `strip_comments`, which does not call this for them.
    """
    kept: list[str] = []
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
            kept.append(script[index:index + 2])
            index += 2
            word_start = False
            continue
        elif char == '"':
            quote = "" if quote else '"'
        elif char == "'" and not quote:
            quote = "'"
        elif char == "#" and word_start:   # never in quotes
            newline = script.find("\n", index)
            if newline < 0:
                break
            index = newline        # the comment goes; its newline stays
            continue
        word_start = not quote and char in _WORD_BREAKS
        kept.append(char)
        index += 1
    return "".join(kept)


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
    """Every swallow spelling in any of `views`."""
    return [m.group(0) for text, _ in views(script)
            for m in EXIT_SWALLOW.finditer(text)]


def swallow_problems(script: str, label: str) -> list[str]:
    """PURE. Every exit-status swallow in a step, one problem per line.

    No exception: a diagnostic on the way to failing does not need one.
    Under errexit `cat log >&2` + newline + `exit 1` fails the step whether
    `cat` fails (errexit) or not (`exit 1`) — the `|| true` the old
    exception allowed changed only which non-zero code was reported.
    """
    problems, lines_seen = [], set()
    for text, where in views(script):
        for match in EXIT_SWALLOW.finditer(text):
            start = where[match.start()] if match.start() < len(where) else len(script)
            line_no = script.count("\n", 0, start) + 1
            if line_no in lines_seen:
                continue
            lines_seen.add(line_no)
            line = script.splitlines()[line_no - 1].strip()
            problems.append(
                f"{label}, line {line_no}: `{line}` swallows an exit status. "
                "`|| true`, `|| :`, `set +e` and `set +o errexit` are the shell "
                "spellings of `continue-on-error`, banned on this step for the "
                "same reason: the step reports success, the job reports "
                "success, and the required check goes green over a failure. A "
                "diagnostic before failing needs no swallow: under errexit "
                "`cat log >&2` then `exit 1` fails either way. The script is "
                "read as written, so a swallow spelled in a comment or a string "
                "counts too.")
    return problems


def step_label(step: dict, index: int) -> str:
    """How a problem names a step: its `name`, else its `uses`, else its
    position (`#0`, `#1`…). A bare `run:` step has neither, and was printed
    as `step None` — useless in a job with several (#4952 review)."""
    return step.get("name") or step.get("uses") or f"#{index}"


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
    for index, step in enumerate(steps or []):
        name = step_label(step, index)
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
    return [f"{where} step {step_label(step, index)!r} sets "
            f"`continue-on-error: {step['continue-on-error']!r}`"
            for index, step in enumerate(steps or []) if "continue-on-error" in step]
