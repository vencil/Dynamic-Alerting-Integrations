"""The one read of an interactive answer from stdin, and the questions on it.

`prompt_line` is that read (#3822); `prompt_choice`, `prompt_multi` and
`prompt_text` are the questions built on it.

A tool that asks a person a question reads the answer here, never with a
bare ``input()``. A stdin that cannot give a line — ``< /dev/null``, an
empty pipe, CI, cron, a closed fd 0 — ends the run as a caller error
(:class:`_lib_exitcodes.CallerError`, rc 2): one ``ERROR:`` line that says
the answer could not be read and names the tool's own way to run without
prompts. Before, ``input()``'s EOFError escaped as a crash (rc 2 plus
``unexpected internal error (EOFError)`` and a traceback), which told the
caller nothing about the flag that would have unblocked them.

"Cannot read a line" has more than one spelling, so all three are caught:
``EOFError`` (end of input), ``RuntimeError`` (``input(): lost sys.stdin``
— ``sys.stdin`` is None) and ``OSError`` (a bad descriptor). Ctrl-C
(``KeyboardInterrupt``) is not caught: it is the person's answer, not a
stdin that has none; a tool that owes it a message catches it itself.

⛔ Gate: ``tests/shared/test_prompt_line_boundary.py`` — an AST ratchet
that allows a call of the builtin ``input`` under ``scripts/`` only in this
module.
"""
from __future__ import annotations

from typing import Callable, Optional

from _lib_exitcodes import CallerError

#: The stderr line's lead-in, per language; the tool's *remedy* follows it.
_UNREADABLE = {
    "en": "an answer was needed on stdin, but none could be read ({detail}).",
    "zh": "需要從 stdin 讀取回答，但讀不到（{detail}）。",
}


class StdinUnreadable(CallerError):
    """An interactive answer was asked for and stdin could not give one."""

    reason = "stdin_unreadable"


def prompt_line(prompt: str = "", *, remedy: str, lang: str = "en") -> str:
    """``input(prompt)``, or :class:`StdinUnreadable` (rc 2) when stdin
    cannot give a line.

    *remedy* is the tool's own way to run without prompts (its
    non-interactive flags), printed after the lead-in; *lang* picks the
    lead-in's language (``en`` / ``zh``) to match the tool's other output.
    The answer is returned as ``input`` returns it — not stripped.
    """
    try:
        return input(prompt)
    except (EOFError, RuntimeError, OSError) as exc:
        detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        lead = _UNREADABLE.get(lang, _UNREADABLE["en"]).format(detail=detail)
        sep = "" if lang == "zh" else " "
        raise StdinUnreadable(f"{lead}{sep}{remedy}") from None


# ── Questions built on one read ─────────────────────────────────────────
# Each takes *ask*: the tool's own one-answer read (its `prompt_line` call
# with its remedy and language), so a test or a tool can stand in for stdin
# at that one seam. The wording below is the answer loop's; the question and
# its option list are the caller's.

def prompt_choice(ask: Callable[[str], str], question: str, choices: list[str],
                  default: str, *, lang: str = "en") -> str:
    """One of *choices*: by name, or by its 1-based number (as ``int`` reads
    it). An empty answer is *default*; anything else is said and the
    question, with its list, asked again. *lang* (``en`` / ``zh``) picks the
    wording of the default marker and of the re-ask line."""
    is_zh = lang == "zh"
    while True:
        print(f"\n{question}")
        for i, c in enumerate(choices, 1):
            marker = (' (預設)' if is_zh else ' (default)') if c == default else ''
            print(f"  {i}. {c}{marker}")
        raw = ask("\n> ").strip()
        if not raw:
            return default
        if raw in choices:
            return raw
        try:
            idx = int(raw)
            if 1 <= idx <= len(choices):
                return choices[idx - 1]
        except ValueError:
            pass
        print(f"  無效的選擇，請輸入 1-{len(choices)} 或清單中的值。" if is_zh
              else f"  Invalid choice. Please enter 1-{len(choices)} or a value from the list.")


def prompt_multi(ask: Callable[[str], str], prompt: str, choices: list[str],
                 defaults: Optional[list[str]] = None, *, lang: str = "en",
                 min_picks: int = 0, all_word: bool = False) -> list[str]:
    """Several of *choices*, comma-separated, each by name or by its 1-based
    number in ASCII digits. *prompt* is the whole question line asked; the
    option list is the caller's to print (the caller knows each one's label).

    An empty answer is *defaults* (a copy; none: ``[]``). An entry that is
    neither a choice nor its number is named and the question asked again —
    never dropped without a word. A choice given twice is kept once, where it
    first appears. An answer of separators only is asked again.

    *min_picks*: an answer that comes to fewer picks than this — an empty
    answer whose *defaults* are fewer, or separators only — is said and the
    question asked again (``0``, the default, never says it: an empty answer
    is *defaults* as it is, and separators only are asked again silently).

    *all_word*: the answer ``all`` (any case, alone) picks every choice, in
    list order. Off by default, so a tool that does not say it offers the
    word does not take it; with it on, the re-ask line names it."""
    is_zh = lang == "zh"
    all_hint = (("（或輸入 all 全選）" if is_zh else " (or 'all' for every one)")
                if all_word else "")

    def _too_few() -> None:
        print((f"  至少要選 {min_picks} 項{all_hint}，請重新輸入。" if is_zh
               else f"  Pick at least {min_picks}{all_hint}; try again."))

    while True:
        raw = ask(prompt).strip()
        if all_word and raw.lower() == "all":
            return list(choices)
        if not raw:
            picked = list(defaults or [])
            if len(picked) >= min_picks:
                return picked
            _too_few()
            continue
        selected: list[str] = []
        unknown: list[str] = []
        for token in (t.strip() for t in raw.split(',')):
            if not token:
                continue
            if token in choices:
                pick = token
            elif token.isascii() and token.isdigit() and 1 <= int(token) <= len(choices):
                pick = choices[int(token) - 1]
            else:
                unknown.append(token)
                continue
            if pick not in selected:
                selected.append(pick)
        if unknown:
            print(("  無法辨識: " if is_zh else "  Not a choice: ") + ", ".join(unknown)
                  + ("，請重新輸入。" if is_zh else "; try again."))
            continue
        if selected and len(selected) >= min_picks:
            return selected
        if min_picks:
            _too_few()


def prompt_text(ask: Callable[[str], str], prompt: str, default: str = '') -> str:
    """Free text, stripped; an empty answer is *default* (shown in brackets
    after *prompt* when there is one)."""
    hint = f" [{default}]" if default else ""
    raw = ask(f"\n{prompt}{hint}\n> ").strip()
    return raw or default
