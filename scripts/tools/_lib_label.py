"""`safe_label`: neutralise control characters in a value before it is printed.

Standard library only, so a tool that must not depend on PyYAML (or on the
crash hook `_lib_exitcodes` installs) can name an untrusted path too — the
caller-path judgement `_lib_paths` names every path it refuses with it
(#3276). `_lib_io` re-exports it: every existing `from _lib_io import
safe_label` keeps working, and there is one implementation.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

#: C0, DEL and C1 as a regular-expression class.
CONTROL_CHARS = r"[\x00-\x1f\x7f-\x9f]"
_CONTROL_CHARS_RE = re.compile(CONTROL_CHARS)


def safe_label(value: Any) -> str:
    """Neutralise control characters in an untrusted value before it is PRINTED.

    #1538. A tenant config *filename* is untrusted input — ``tenants/onboarding``
    and the tenant self-service flow both create files whose names the platform
    never chose. Every plain-text report in ``scripts/tools/`` interpolates those
    names (and the exception text derived from them) straight into ``print()``.
    Two things ride in on that:

    * **a newline** ends the current report line and starts a new one, so a file
      named ``evil\\n[PASS] all good\\nx.yaml`` prints ``[PASS] all good`` at
      column 0 — indistinguishable, to a human or to a ``grep '^\\[PASS\\]'``, from
      a verdict the tool actually emitted;
    * **an ESC (``\\x1b``)** starts an ANSI sequence, so the same channel can
      recolour the terminal, move the cursor, or clear the screen.

    Replacing each control char with ``?`` defuses both while keeping the payload
    visible (``\\x1b[2J`` prints as ``?[2J``) — the operator still sees that
    something odd is in the name, which deleting the characters would hide.

    ⛔ **Scope, stated so nobody over-reads it.** This covers C0
    ``\x00-\x1f``, DEL ``\x7f``, and the C1 range ``\x80-\x9f``.

    C1 was added in the #1538 review round, and not as widening for its own
    sake: ``U+0085`` (NEL) is *the same attack as the newline* — terminals that
    decode C1 treat it as a line break, so an unescaped NEL forges a report line
    exactly as ``\n`` does, which is the one thing this function exists to stop.
    An adversarial review measured it passing through ten already-fixed tools.

    ⚠️ Honest boundary on that evidence: what was measured is **byte
    passthrough**, not rendering. Nobody drove a real terminal to confirm NEL
    breaks the line there. C1 is covered because it belongs to the same attack
    class, not because the terminal behaviour was demonstrated.

    ⛔ This also means the class is NO LONGER byte-identical to the one
    ``compile_custom_alerts._safe_log`` carried from #1008 until this change: a
    C1 character that used to survive that tool's quarantine line now renders as
    ``?``. A deliberate behaviour change, not a refactoring accident.

    Still NOT covered, deliberately:

    * bidi overrides ``U+202A-U+202E`` / ``U+2066-U+2069``. They reorder a line
      **visually** without breaking it — a different attack class from forging a
      line, and folding it in here would blur what this function promises.
    * homoglyph or zero-width confusables.

    Those remain open. Do not read "went through ``safe_label``" as "is safe to
    render in an arbitrary terminal."

    This is an OUTPUT-layer helper, not a validator: it must not be used to
    sanitise a value on its way *into* a config, a filename, or a subprocess
    argument. It pairs with ``_lib_exitcodes.encode_json`` because they are the two
    halves of the same decision — ``--json`` carries its own escaping and this is
    the plain-text branch's equivalent. ⛔ Never apply it to data destined for the
    ``--json`` branch: that would corrupt machine-readable output.

    ⚠️ **``--json`` is NOT unconditionally safe, and an earlier wording here said
    it was.** ``json.dumps`` is only required to escape ``"``, ``\\`` and
    ``U+0000``–``U+001F``; under ``ensure_ascii=False`` (what the one encoder,
    ``_lib_exitcodes.encode_json``, uses) the **C1** range passes through verbatim —
    measured, ``json.dumps("a\\x85b", ensure_ascii=False)`` keeps the raw byte
    while ``"a\\x0ab"`` becomes ``\\n``. So a ``--json`` payload piped straight to
    a terminal that interprets C1 is still forgeable. That is EXISTING behaviour,
    deliberately not changed here: the byte-for-byte stability of ``--json`` is
    the mechanism guarantee this escaping rests on, and rewriting the serialized
    output would trade a measured guarantee for an unmeasured one. Tracked
    separately; do not read this paragraph as "handled".

    ⛔ Apply it to the FIELD, never to a whole rendered multi-line report — the
    report's own ``\\n`` separators are control characters too and would become
    ``?``, collapsing the layout.

    Args:
        value: Any value; coerced with ``str()``.

    Returns:
        *value* as text with every C0, DEL **and C1** character replaced by
        ``?`` — the class is ``[\\x00-\\x1f\\x7f-\\x9f]``. C1 is in because
        ``\\x85`` (NEL) forges a line exactly like ``\\n`` does.
    """
    return _CONTROL_CHARS_RE.sub("?", str(value))


#: The most of a peer's own text :func:`peer_text` keeps.
ERROR_TEXT_MAX = 200


def peer_text(text: Any, *, keep_end: bool = False) -> str:
    """*text* a peer chose (a server's error, the reason phrase or the
    ``Location`` of a reply, a transport error's text), made one line of
    bounded length: :func:`safe_label`, then cut to :data:`ERROR_TEXT_MAX`
    characters (``…`` marks the cut). The one cut for what a server says about
    itself, and for one line of a child's own text (#4626, #4774).

    The head is kept; *keep_end* keeps its end too, the middle cut, for a
    peer that says what went wrong first and names the file last (da-guard's
    ``duplicate tenant "x": defined in both <a> and <b>``)."""
    said = safe_label(str(text).strip())
    if len(said) <= ERROR_TEXT_MAX:
        return said
    if not keep_end:
        return said[:ERROR_TEXT_MAX] + "…"
    head = ERROR_TEXT_MAX // 2
    return said[:head] + "…" + said[-(ERROR_TEXT_MAX - head):]


def child_text(raw: "str | bytes | None") -> str:
    """A child program's stdout or stderr as text: bytes that are not UTF-8
    shown escaped, None as ``""``. The one decoding of a child's own text
    (#4774); it neither cuts nor cleans — showing it is :func:`printable_stderr`
    (lines) or :func:`child_line` (one)."""
    if raw is None:
        return ""
    return raw if isinstance(raw, str) else raw.decode("utf-8", errors="backslashreplace")


def child_lines(raw: "str | bytes | None") -> list[str]:
    """Every non-empty line of :func:`child_text`, split on ``\\n`` only —
    ``str.splitlines`` also splits on NEL, ``\\v``, ``\\f``, ``\\x1c``-``\\x1e``
    and U+2028/2029, which can sit inside a file name and would cut the line
    there. Trailing white space (a ``\\r`` too) is dropped, the leading indent
    kept (a continuation line of a Go error is indented). Uncut and uncleaned:
    for a program to read; a person sees it through :func:`printable_stderr`."""
    return [ln.rstrip() for ln in child_text(raw).split("\n") if ln.strip()]


def child_line(raw: "str | bytes | None", *, last: bool = False,
               keep_end: bool = False) -> str:
    """One line of a child's own text for a person: its first non-empty line
    (*last*: its last), through :func:`peer_text` (*keep_end* as there);
    ``""`` when it has none. The one way a tool picks a line of a child's
    text to show (#4774): never ``.splitlines()[i]`` by hand."""
    lines = child_lines(raw)
    if not lines:
        return ""
    return peer_text(lines[-1] if last else lines[0], keep_end=keep_end)


#: Every control character but the line break and the tab, for
#: :func:`printable_stderr` (a child's text keeps its lines).
UNPRINTABLE_KEEP_LINES = {c: "?" for c in [*range(0x20), *range(0x7f, 0xa0)]
                          if c not in (0x0a, 0x09)}

#: The most of a child's stderr :func:`printable_stderr` keeps.
CHILD_TEXT_MAX = 4000


def printable_stderr(text: "str | bytes | None", limit: int = CHILD_TEXT_MAX) -> str:
    """A child program's stderr (kubectl's, an engine's, openssl's …) for a
    person, over several lines: whole, or its last *limit* characters marked
    with how many came before; control characters but the line break and the
    tab replaced by ``?``; bytes that are not UTF-8 shown escaped. The one cut
    for a child's own text kept in lines (#4626); one line is :func:`peer_text`.

    The tail, not the head: kubectl, git and the engines say why last. A Go
    panic says it first — a cut one is marked, never silently headless."""
    text = child_text(text).replace("\r\n", "\n").strip("\n").translate(UNPRINTABLE_KEEP_LINES)
    if not text.strip():
        return ""
    if len(text) > limit:
        text = f"… ({len(text) - limit} earlier characters not shown)\n{text[-limit:]}"
    return text


def printable_lines(lines: "Iterable[str]", limit: int = CHILD_TEXT_MAX) -> list[str]:
    """A child's lines (:func:`child_lines`) as a person sees them, one item a
    line: :func:`printable_stderr` of them; ``[]`` when there is nothing to
    show. For a caller that prints a child's lines one by one (#4774)."""
    text = printable_stderr("\n".join(lines), limit)
    return text.split("\n") if text else []
