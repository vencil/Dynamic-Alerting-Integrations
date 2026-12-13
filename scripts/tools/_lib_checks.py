"""The checklist report the ``*-check`` / ``*-verify`` tools print.

A checklist row is a mapping: ``check`` (its name; grafana-import's import
rows name it ``action``), ``status`` — one of :data:`PASS`, :data:`WARN`,
:data:`FAIL`, :data:`SKIP` — ``detail``, and ``caller_error`` (true when a
``fail`` is a read that got no answer, not a finding; #452/#737).

What is shared here and nowhere else:

* the exit rule (:func:`exit_code`): a row not answered is the caller-error
  code (2) — the tool could not do its job; any other ``fail`` is a finding
  (1); else 0. A tool whose findings gate only on request (operator-check's
  ``--ci``) passes ``findings_gate``.
* the ``--json`` answer's list of rows not answered (:func:`unanswered`),
  which ``_lib_exitcodes.partial_answer`` reads (#3617).
* the text rendering: one row (:func:`row_line`), a titled section with its
  ``passed/total`` count (:func:`print_section`) and the closing verdict
  (:func:`print_overall`).

Stdlib only.
"""
from __future__ import annotations

from typing import Callable, Iterable, Mapping

from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION

PASS = "pass"
WARN = "warn"
FAIL = "fail"
SKIP = "skip"

#: The row symbol per status; a status not listed prints ``?``.
SYMBOLS: Mapping[str, str] = {PASS: "✓", FAIL: "✗", WARN: "⚠", SKIP: "⊘"}

_RULE = "=" * 60

Row = Mapping[str, object]


def is_unanswered(row: Row) -> bool:
    """A ``fail`` that is a read with no answer, not a finding."""
    return row["status"] == FAIL and bool(row.get("caller_error"))


def has_failure(rows: Iterable[Row]) -> bool:
    """Any row is a ``fail`` (a finding or a read not answered)."""
    return any(r["status"] == FAIL for r in rows)


def exit_code(rows: Iterable[Row], *, findings_gate: bool = True) -> int:
    """The run's exit code: 2 when a row was not answered, else 1 when a
    row failed and *findings_gate*, else 0."""
    rows = list(rows)
    if any(is_unanswered(r) for r in rows):
        return EXIT_CALLER_ERROR
    if findings_gate and has_failure(rows):
        return EXIT_VIOLATION
    return EXIT_OK


def overall(rows: Iterable[Row]) -> str:
    """The ``--json`` document's top-level ``status``."""
    return FAIL if has_failure(rows) else PASS


def unanswered(rows: Iterable[Row], label: Callable[[Row], str]) -> list[str]:
    """``label(row)`` of every row not answered, for ``partial_answer``."""
    return [label(r) for r in rows if is_unanswered(r)]


def row_line(row: Row, width: int, *, name_key: str = "check",
             symbols: Mapping[str, str] = SYMBOLS) -> str:
    """One row as the checklist prints it: symbol, name padded to *width*,
    detail."""
    symbol = symbols.get(row["status"], "?")
    return f"  {symbol} {row[name_key]:{width}s} {row['detail']}"


def print_heading(heading: str) -> None:
    """*heading* between two rules, a blank line before."""
    print(f"\n{_RULE}")
    print(f"  {heading}")
    print(_RULE)


def print_section(title: str, rows: list[Row], width: int) -> None:
    """A section: its upper-cased *title* with how many rows passed, then
    the rows."""
    passed = sum(1 for r in rows if r["status"] == PASS)
    print_heading(f"{title.upper()} ({passed}/{len(rows)} passed)")
    for r in rows:
        print(row_line(r, width))


def print_overall(failed: bool) -> None:
    """The closing verdict between two rules."""
    print(f"\n{_RULE}")
    print(f"  Overall: {'FAIL' if failed else 'PASS'}")
    print(f"{_RULE}\n")
