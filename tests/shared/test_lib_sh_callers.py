"""Every function scripts/_lib.sh defines has a caller (#5021 PR-5b).

The library's own header says it holds only functions somebody calls: a
helper nobody calls still reads as "in use" to whoever opens the file, so it
stays. This turns that sentence into a check. A function is called when

  * a file that SOURCES the library (`source …/_lib.sh` or `. …/_lib.sh`,
    anywhere under scripts/, tests/, .github/ or in the Makefile) runs it as
    a command word — at the start of a command, after `;` `&&` `||` `|` `(`
    `{` `!` `$(`, or after `then` / `do` / `else` / `if` / `while`; or
  * another function of the library that is itself called runs it.

A file that does not source the library cannot run its functions, so the
many unrelated `log` / `err` words elsewhere in the tree rescue nothing; a
`#` comment and quoted text (`printf "%s" "if planted fails"`) rescue nothing
either, but a `$(…)` inside double quotes still runs (`"$(planted)"`).
"""
from __future__ import annotations

import re
from pathlib import Path

from _tree import REPO_ROOT, repo_files
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

LIB = REPO_ROOT / "scripts" / "_lib.sh"
_DEFINITION = re.compile(r"^\s*(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(\)\s*\{?", re.M)
# A line that sources the library; its path may hold `$(cd … && pwd)`.
_SOURCES_LIB = re.compile(r"^[ \t]*(?:source|\.)[ \t]+[^\n#]*_lib\.sh\b", re.M)
_CALLER_SUFFIXES = (".sh", ".bash", ".yml", ".yaml", ".py")


def definitions(lib_text: str) -> dict[str, str]:
    """{function name: its body text} in definition order. PURE."""
    found = list(_DEFINITION.finditer(lib_text))
    out = {}
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(lib_text)
        out[m.group(1)] = lib_text[m.end():end]
    return out


def code_text(text: str) -> str:
    """Shell text reduced to what runs: `#` comments dropped and quoted text
    blanked, except a `$(…)` inside double quotes, which is code and is
    cleaned the same way. PURE."""
    return _clean(text, 0, nested=False)[0]


def _clean(text: str, i: int, *, nested: bool) -> tuple[str, int]:
    """Clean ``text`` from ``i``; when ``nested`` (inside ``$(``), stop after
    the unquoted ``)`` that closes it → (cleaned text, index past it)."""
    out, quote, depth = [], "", 0
    while i < len(text):
        ch = text[i]
        if quote == "'":
            quote = "" if ch == "'" else quote
            out.append("\n" if ch == "\n" else " ")
        elif quote == '"':
            if ch == "\\":
                out.append("  ")
                i += 2
                continue
            if text.startswith("$(", i):
                inner, i = _clean(text, i + 2, nested=True)
                out.append("$(" + inner)
                continue
            quote = "" if ch == '"' else quote
            out.append("\n" if ch == "\n" else " ")
        elif ch in "'\"":
            quote = ch
            out.append(" ")
        elif ch == "#" and (i == 0 or text[i - 1].isspace()):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        else:
            if nested and ch == "(":
                depth += 1
            elif nested and ch == ")":
                if not depth:
                    out.append(")")
                    return "".join(out), i + 1
                depth -= 1
            out.append(ch)
        i += 1
    return "".join(out), i


def calls(name: str, text: str) -> bool:
    """True when `text` (already through `code_text`) runs `name` as a command. PURE."""
    return re.search(
        rf"(?:^|[;&|({{!]|\$\(|\b(?:then|do|else|if|while|until)\b)[ \t]*{re.escape(name)}"
        r"(?=[ \t;|&)}<>]|$)", text, re.M) is not None


def uncalled(lib_text: str, caller_texts: list[str]) -> list[str]:
    """Functions of the library no caller reaches, in definition order. PURE."""
    bodies = {name: code_text(body) for name, body in definitions(lib_text).items()}
    callers = [code_text(t) for t in caller_texts if _SOURCES_LIB.search(t)]
    live = {n for n in bodies if any(calls(n, t) for t in callers)}
    grew = True
    while grew:  # a function a live function runs is live too
        grew = False
        for name in bodies:
            if name not in live and any(calls(name, bodies[f]) for f in live):
                live.add(name)
                grew = True
    return [n for n in bodies if n not in live]


def _caller_texts() -> list[str]:
    files = [p for p in repo_files(*_CALLER_SUFFIXES) if p != LIB and
             p.relative_to(REPO_ROOT).parts[0] in ("scripts", "tests", ".github")]
    files += _lib_makefile.sources(REPO_ROOT)
    return [p.read_text(encoding="utf-8", errors="replace") for p in files]


def test_every_lib_function_has_a_caller() -> None:
    lib_text = LIB.read_text(encoding="utf-8")
    defs = definitions(lib_text)
    # Anti-vacuity: the reader still parses the library's functions.
    assert {"log", "err", "ensure_kubeconfig", "preflight_check"} <= set(defs), sorted(defs)
    dead = uncalled(lib_text, _caller_texts())
    assert not dead, (
        f"scripts/_lib.sh defines {dead}, which no file that sources it runs: "
        f"delete them (the library holds only functions somebody calls)")


_LIB = 'log() { echo "$*"; }\nhelper() {\n  log "x"\n}\nplanted() {\n  true\n}\n'


def test_planted_uncalled_function_is_red() -> None:
    caller = 'source "$(dirname "$0")/_lib.sh"\nhelper\n'
    assert uncalled(_LIB, [caller]) == ["planted"]


def test_a_live_function_rescues_what_it_runs() -> None:
    assert uncalled(_LIB, ['. ./_lib.sh\nif helper; then planted; fi\n']) == []


def test_a_file_that_does_not_source_the_library_rescues_nothing() -> None:
    assert uncalled(_LIB, ["helper\nplanted\n"]) == ["log", "helper", "planted"]


def test_comments_and_lookalikes_rescue_nothing() -> None:
    caller = ('source scripts/_lib.sh\n# planted\necho planted_x\nhelper  # planted\n'
              'x=planted\n')
    assert uncalled(_LIB, [caller]) == ["planted"]


def test_command_positions() -> None:
    for text in ("planted", "a && planted", "a || planted x", "x=$(planted)",
                 "{ planted; }", "while planted; do :; done", "! planted",
                 "planted>/dev/null", "planted</dev/null", 'x="$(planted)"',
                 'x="$(a "$(b)" && planted)"'):
        assert calls("planted", code_text(text)), text


def test_quoted_text_rescues_nothing() -> None:
    for text in ('printf "%s\\n" "if planted fails"', "echo 'then planted'",
                 'echo "a; planted"',
                 'echo "$(printf \'%s\\n\' \'if planted fails\')"'):
        assert not calls("planted", code_text(text)), text
    caller = 'source scripts/_lib.sh\nhelper\nprintf "%s\\n" "if planted fails"\n'
    assert uncalled(_LIB, [caller]) == ["planted"]
