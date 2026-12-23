"""_lib_parse_tree.py — read `da-guard parse-tree`'s document (ADR-203 §2).

`da-guard parse-tree --config-dir <dir>` writes, as one JSON document
(schema `da-guard.parse-tree/v2`), the files of a conf.d tree as yaml.v3
parses them: one entry per path the exporter's walk records — what the path
is (`role`, Go's verdict), who reads it, what stops a read (`problem`) — and
each readable file's content as a tree of tagged nodes. ADR-203 makes Go the
only YAML parser of conf.d; a Python tool that needs the content of a file
reads it from this document instead of parsing the YAML itself, and one that
needs "which files are there, and what is each" reads the entries instead of
judging paths on its own.

This module runs the subcommand and hands back the document, or raises. A
document it cannot read in full is unusable whole (ADR-203 §2): there is no
partial result.

Node shapes in ``files[<rel>]``: a mapping is a JSON object, a sequence is a
JSON array, and a scalar is ``{"text": <source text>, "tag": <resolved tag>,
"value": <str | bool | null>}`` — `is_scalar` tells a scalar from a mapping.

Used by `ops/config_diff`'s platform-settings
comparison (ADR-204 §3) and, through `_lib_parse_cache.ConfdReader`,
by the route generator and every tool that reads conf.d through it (ADR-203
step 4, #2906).

Loader API (ADR-203 step 4, #2906)
----------------------------------
`load` wraps `run`'s document in a read-only `Tree`; `Tree.value(rel)` is a
file's content as Python values (`to_python`), `Tree.node(rel)` the tagged
nodes for a reader that needs the source text (`scalar_text`). A file that
cannot be read raises `FileUnreadable` — never an empty mapping (ADR-203 §2:
unreadable is not empty) — and a file no reader selects raises `KeyError`.

`to_python` reads each scalar by its tag and nothing else: `!!str` is the
string (`yes` stays "yes"), `!!int` an exact `int`, `!!float` a `float`,
`!!bool` / `!!null` `True` / `False` / `None`, `!!timestamp` a `Timestamp`
(its text; not a `str`, not a `datetime`). It has no lenient conversion of
the kind yaml.v3 makes when it decodes into a typed Go field (ADR-203 §2).

Entries (ADR-203 §7 step 9, #3206)
----------------------------------
Every mode's document carries `entries`, read here into `Entry` objects:
`Tree.entries` for tree and file mode, `Listing.entries` for list mode
(`list_tree`, `parse-tree --list-only`, no content read) and
`classify_names` for names that are not on a disk. ⛔ An entry's `role` is
the verdict — `config` (a config file; its readers fail loudly on a
`problem`), `dir` (a directory the walk enters: every one has an entry, so
no reader lists directories itself; read by no reader, `readers` []),
`not_a_file`, `unlistable_dir` — and nothing here composes one of its own
from the other fields. `not_a_file` and `unlistable_dir` always carry a
`problem` (a document without one is refused); a `dir` carries one only
when its name is a config file's (`x.yaml/`). `Entry.flagged` is exactly
those three cases.

⛔ An entry's `verdict` is Go's answer to "what does this path make
`da-guard` validation do" — `unservable` (named under exit 3: parse_failed
or unreadable, the exporter cannot serve it), `tree_refused` (named under
exit 4 as unreadable_outside_run: the route generator refuses the whole
tree on it), or None. Go computes it from validation's own lists; a reader
that must fail closed on every path validation names reads this field and
composes nothing from role and problem (a file the exporter's decode
refuses can have no `problem` at all). ⚠️ Per mode: tree mode answers for
every entry of the tree on disk; file mode gives the full verdict for the
target path alone, once the text is written there (None for a path no walk
records) — read tree mode for the rest; list mode reads no byte, so it
knows only the walk's half of exit 3 — a file whose content the exporter
refuses is None there and `unservable` in tree mode: a reader that must
name every path validation names reads tree mode, not a listing. Names
mode: always None. A broken unselected `_defaults` carrier below the root is
both `not_read` unselected_defaults_carrier and `unservable`. ⛔ Per path
only: None on every entry is NOT "validation passes" — a tenant declared
twice (exit 2) or routing content (exit 4) falls on no path; a reader that
needs the whole verdict runs validation (`da-tools guard defaults-impact`).

"Which files can declare a tenant" is ONE answer with two halves
(`tenant_scope`): the tenant files, and the entries that leave the set
unknown (a directory Go could not list, a link it does not follow, …). A
reader of the tenant set takes both or neither. `Tree.selected` / `unreadable` / `not_read`
are computed from the entries, for the readers written against them.

A document of another schema (v1 included: a da-guard older than this tool),
or of this one with a field missing or of the wrong shape, is unusable whole.

A reader that holds a tree-mode document takes its listing from it
(`listing_of`): one snapshot for "which files" and "what is in them", never
a second walk that may see another tree. `list_tree` lists afresh on every
call (no memo); a reader that needs one snapshot for several questions keeps
the `Listing` and passes it down.

Threshold values (#3267)
------------------------
`threshold_values` runs `da-guard threshold-values`: how the exporter reads
each of a list of threshold value texts (Go's config.ReadThresholdText), in
one run. It reads no tree; it lives here for the one da-guard resolution
below. Python has no reader of a threshold value of its own.

Which da-guard (#3206)
----------------------
Every run here — tree, file, list and names mode — resolves its binary and
timeout in one place, `_run`: an explicit *binary* / *timeout* argument,
else the one a tool selected for its run (`use_da_guard`, set once from its
`--da-guard-binary` / `--timeout` flags), else `$DA_GUARD_BINARY`, then
`$PATH`, and `DEFAULT_TIMEOUT`. So a tool's flags reach a listing a library
takes on its behalf as they reach its tree read.

⛔ KEY ORDER IS NOT THE FILE'S. parse-tree writes each mapping from a Go map,
and encoding/json writes a map's keys sorted (byte order). Measured on a file
written `zeta, alpha{mike, bravo, "10", "9"}, Mid, _b`: the document holds
`Mid, _b, alpha{10, 9, bravo, mike}, zeta`. The order of a `Tree.value`
mapping is that sorted order; a reader that needs the order the author wrote
cannot get it from this document.
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field as _field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from _lib_godispatch import DA_GUARD  # noqa: E402  (da-guard's resolution)
from _lib_consumer_read import DA_GUARD_ENV  # noqa: E402  (the env-name register, #3424)
import _lib_tool_fault  # noqa: E402  (#3862: where "da-guard did not run" is recorded)
from _lib_label import child_text, printable_stderr  # noqa: E402  (#4774)
from _lib_validation import ShapeError, error_text, shown_file, shown_key, shown_value  # noqa: E402  (#3961)

SUBCOMMAND = "parse-tree"
#: da-guard's exit code for a caller error — of parse-tree, also its answer
#: that it cannot walk the tree it was given.
_EXIT_CALLER_ERR = 2
SCHEMA = "da-guard.parse-tree/v2"
#: Schema values of documents a da-guard older than this tool writes: named
#: as such when refused, so the message says what to do (upgrade it).
_OLDER_SCHEMAS = frozenset({"da-guard.parse-tree/v1", "da-guard.parse-tree-list/v1",
                            "da-guard.write/v1", "da-guard.write/v2"})
_OLDER = "this da-guard is older than this tool; upgrade or rebuild it"

#: The timeout of a da-guard run nobody named one for (seconds).
DEFAULT_TIMEOUT = 600

#: (binary, timeout) a tool selected for its run (`use_da_guard`); None for
#: either means "not selected". A ContextVar, so a selection ends with the
#: block that made it and no test or nested caller inherits a stale one.
_SELECTED: "contextvars.ContextVar[tuple[Optional[str], Optional[float]]]" = (
    contextvars.ContextVar("_lib_parse_tree._SELECTED", default=(None, None)))


@contextlib.contextmanager
def use_da_guard(binary: Optional[str] = None,
                 timeout: Optional[float] = None) -> Iterator[None]:
    """For the length of the block, every da-guard run that names no binary
    or timeout of its own uses *binary* / *timeout* — what a tool's
    `--da-guard-binary` / `--timeout` flags said. Set once, where the tool
    parses its arguments.

    A None INHERITS: the selection of an enclosing block if there is one,
    else the default resolution ($DA_GUARD_BINARY, then $PATH;
    `DEFAULT_TIMEOUT`) — a library entry point that passes its own None
    through never undoes its caller's choice.

    ⚠️ A ContextVar: a thread started inside the block does NOT inherit the
    selection (a new thread begins with an empty context unless it is run
    with `contextvars.copy_context().run`); such a thread resolves as if no
    block were open."""
    outer_binary, outer_timeout = _SELECTED.get()
    token = _SELECTED.set((binary if binary is not None else outer_binary,
                           timeout if timeout is not None else outer_timeout))
    try:
        yield
    finally:
        _SELECTED.reset(token)


def _resolve(binary: Optional[str], timeout: Optional[float]
             ) -> "tuple[Optional[str], float]":
    """(*binary*, *timeout*), each None replaced by the selection
    (`use_da_guard`), the timeout's last by `DEFAULT_TIMEOUT`."""
    sel_binary, sel_timeout = _SELECTED.get()
    binary = binary if binary is not None else sel_binary
    if timeout is None:
        timeout = sel_timeout if sel_timeout is not None else DEFAULT_TIMEOUT
    return binary, timeout

def run_under_memory_limit() -> None:
    """Declare that this process runs under a memory limit (RLIMIT_DATA) that
    every Go program it starts inherits. From then on each da-guard (and
    da-read and da-crdecode, `_lib_consumer_read`) runs with
    ``GOTRACEBACK=crash``, so a Go runtime that fails — out of memory, an
    allocation failure that faults inside the runtime (SIGSEGV), a thread it
    cannot create — ends by a signal (SIGABRT) instead of exiting 2; and a
    da-guard ended by a signal is this process's memory limit, raised as
    ``MemoryError`` naming the signal. A runtime that runs out of memory
    while it starts, before it has read ``GOTRACEBACK``, still exits 2: that
    exit with the runtime's own out-of-memory line is this process's memory
    limit too (`_lib_tool_fault.end_reason`). Without this call a da-guard
    ended by a signal stays a ``ParseTreeError``, and exit 2 is read as
    always. The caller sets RLIMIT_CORE to 0: no core file.

    The flag itself lives in `_lib_tool_fault` (`memory_limited`,
    `go_program_env`), which all three run functions import: one flag."""
    _lib_tool_fault.set_memory_limited()


def _fault(subcommand: str, reason: str) -> None:
    """#3862: this da-guard run did not run (see `_lib_tool_fault`)."""
    _lib_tool_fault.record("da-guard", subcommand, reason)


class ParseTreeError(Exception):
    """parse-tree gave no document this module can read; the message says why."""


class BinaryMissing(ParseTreeError):
    """No da-guard binary at the explicit path, `$DA_GUARD_BINARY` or `$PATH`."""


class TreeRefused(ParseTreeError):
    """da-guard answered exit 2 about the input — the tree it was asked to
    walk is not one it walks (a name that is not valid UTF-8, a root it
    cannot list, …) — not a binary that did not run (#3965)."""


class InputRefused(ParseTreeError):
    """da-guard answered exit 1 with no document: its verdict that the input
    fails (for `confd-split`, a tree that cannot ship as shards). `reasons`
    is its stderr, one reason per line, as da-guard worded them."""

    def __init__(self, msg: str, reasons: str) -> None:
        super().__init__(msg)
        self.reasons = reasons


class NotThisDocument(ParseTreeError):
    """da-guard answered, but not with the document this reader reads: a
    document of another schema (an older or newer da-guard), or exit 2
    because it does not know the command. It did what that answer says,
    not what was asked. `older` is True when that da-guard is known to be
    older than this tool (a schema in `_OLDER_SCHEMAS`, or the command
    unknown to it) — it cannot have done what a newer command does — and
    False for any other schema (a newer da-guard, or an unknown one)."""

    def __init__(self, message: str, *, older: bool) -> None:
        super().__init__(message)
        self.older = older


class FileUnreadable(ParseTreeError):
    """A selected file parse-tree could not read: `kind` is its closed-list code
    (pkg/parsetree Kinds), `message` the reason for a person."""

    def __init__(self, file: str, kind: str, message: str) -> None:
        super().__init__(f"{file}: {kind}: {message}")
        self.file = file
        self.kind = kind
        self.message = message


@contextlib.contextmanager
def scratch_root(prefix: str, command: str = SUBCOMMAND) -> Iterator[str]:
    """A private temporary directory of this process for `da-guard <command>`
    to run in (parse-tree's file mode, `run_files_raw`, a `write` dry run),
    removed when the block ends: the one way such a directory is had
    (`test_da_guard_scratch_dirs.py`).

    A directory that cannot be had (a full disk, a file-size limit, an
    unwritable TMPDIR) is ParseTreeError, as a da-guard that is not there
    is: its answer could not be had (#4492), so the caller names it on one
    line and exits 2, not a traceback for the crash handler. da-guard did
    not run, so it is recorded as its tool fault (``exec_failed``, as
    da-read's rule files are in #4296); :func:`scratch_failed` is the same
    for a file the caller cannot put there."""
    with scratch_dir(prefix, command) as root:
        yield root


def scratch_dir(prefix: str, command: str = SUBCOMMAND) -> "tempfile.TemporaryDirectory[str]":
    """`scratch_root`'s directory as the `TemporaryDirectory` itself, for a
    holder that keeps it past one block (removed when it is cleaned up or
    collected). Raises as `scratch_root`."""
    try:
        return tempfile.TemporaryDirectory(prefix=prefix)
    except OSError as e:
        raise scratch_failed(command, "create a temporary directory", e) from e


def scratch_failed(command: str, what: str, e: OSError) -> ParseTreeError:
    """The ParseTreeError of a `scratch_root` step that failed (*what*: "write
    its input there", say), its tool fault recorded."""
    _fault(command, "exec_failed")
    return ParseTreeError(f"cannot {what} for `da-guard {command}`: {e.strerror or e}")


def run(root: Path | str, binary: Optional[str] = None,
        timeout: Optional[float] = None) -> dict:
    """`da-guard parse-tree --config-dir <root>`'s document. Raises
    `BinaryMissing` when there is no binary, `ParseTreeError` when it fails or
    its output is not a parse-tree document this reader reads."""
    return _run([SUBCOMMAND, "--config-dir", str(root)], binary, timeout)


def run_file(root: Path | str, rel: str, text: bytes,
             binary: Optional[str] = None, timeout: Optional[float] = None) -> dict:
    """File mode: `da-guard parse-tree --config-dir <root> --path <rel>
    --input -` with *text* on stdin — *text* read as the file at *rel*
    (root-relative, '/'), in the tree as it is once that file is written.
    Raises as `run` does."""
    return _run([SUBCOMMAND, "--config-dir", str(root), "--path", rel,
                 "--input", "-"], binary, timeout, stdin=text)


def run_files_raw(root: Path | str, items: "list[tuple[str, bytes]]",
                  binary: Optional[str] = None, timeout: Optional[float] = None
                  ) -> "list[bytes]":
    """Batch file mode (#3206): `da-guard parse-tree --config-dir <root>
    --inputs -` for *items* ``[(rel, text), ...]`` — one walk of the tree for
    all of them — as one raw line per item, in order: each line is what
    `run_file(root, rel, text)` reads its document from (Go holds the two
    byte-identical, `TestParseTreeBatch_IsFileModeLineForLine`), and is not
    checked here — `file_document` reads it as `run_file` would. Raises as
    `run` does, and ParseTreeError when the line count is not the item
    count. ⛔ A *rel* that is not valid UTF-8 (a surrogate-escaped name)
    raises ParseTreeError before anything runs: JSON would carry it as
    another name (U+FFFD), where `run_file` passes its bytes."""
    for rel, _text in items:
        try:
            rel.encode("utf-8")
        except UnicodeEncodeError:
            # Not named: a name that is not valid UTF-8 is named only by
            # da-guard, escaped (ADR-203 step 9; #3961).
            raise ParseTreeError("a path that is not valid UTF-8: batch file mode cannot "
                                 "carry it") from None
    payload = json.dumps([{"path": rel, "input": base64.b64encode(text).decode("ascii")}
                          for rel, text in items]).encode("ascii")
    what = f"{SUBCOMMAND} --inputs"
    out = _run_stdout([SUBCOMMAND, "--config-dir", str(root), "--inputs", "-"],
                      binary, timeout, stdin=payload, what=what)
    lines = out.split(b"\n")
    del out
    if lines and lines[-1] == b"":
        lines.pop()
    if len(lines) != len(items):
        _fault(SUBCOMMAND, "bad_output")
        raise ParseTreeError(f"da-guard {what} wrote {len(lines)} documents for "
                             f"{len(items)} files; nothing of it is used")
    return lines


def file_document(raw: bytes) -> dict:
    """One `run_files_raw` line as the document `run_file` returns for that
    item: the same reading of the same bytes (the line, without its
    newline, is file mode's stdout)."""
    return read_document(raw)


def _run(args: list[str], binary: Optional[str], timeout: Optional[float],
         stdin: Optional[bytes] = None, *,
         check: "Callable[[dict], None] | None" = None,
         what: str = SUBCOMMAND, schema: str = SCHEMA,
         accept: "frozenset[int]" = frozenset({0})) -> dict:
    """Run `da-guard <args>` and return its document, checked whole by
    *check* (default `check_shape`). *what* names the command in every
    message — a flag a da-guard older than this tool lacks included (a
    binary that knows `parse-tree` but not `--list-only` is named as lacking
    `parse-tree --list-only`). *schema* is the document's `schema` value
    (default parse-tree's); *accept* the exit codes whose stdout is the
    document (`edit --json` writes one on 1 and 2 too, `_lib_confedit`) —
    an accepted non-zero exit with nothing on stdout is a failure as any
    other exit is."""
    raw = _run_stdout(args, binary, timeout, stdin, what=what, accept=accept)
    return read_document(raw, check=check, what=what, schema=schema)


def _run_stdout(args: list[str], binary: Optional[str], timeout: Optional[float],
                stdin: Optional[bytes] = None, *, what: str = SUBCOMMAND,
                accept: "frozenset[int]" = frozenset({0}),
                said: "list[str] | None" = None) -> bytes:
    """`_run` up to the document: da-guard's stdout, or raises as `_run`.
    *said* receives the stderr lines of a run that answered."""
    binary, timeout = _resolve(binary, timeout)  # ⛔ the one place (#3206)
    dispatcher = DA_GUARD
    exe = dispatcher.resolve_binary(binary)
    if exe is not None:
        # Resolved now, against the current directory (a relative
        # `$DA_GUARD_BINARY`, an explicit path, a relative `$PATH` entry).
        exe = os.path.abspath(exe)
    sub = args[0]
    if exe is None:
        _fault(sub, "not_found")
        msg = dispatcher.binary_missing_message(binary).strip()
        for prefix in ("Error: ", "錯誤: "):
            msg = msg.removeprefix(prefix)
        raise BinaryMissing(msg)
    cmd = [exe, *args]
    env = _lib_tool_fault.go_program_env()
    limited = _lib_tool_fault.memory_limited()
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=timeout,
                              input=stdin if stdin is not None else b"", env=env)
    except subprocess.TimeoutExpired as e:
        _fault(sub, "timed_out")
        raise ParseTreeError(f"da-guard {what} did not finish within {timeout}s") from e
    except OSError as e:
        _fault(sub, _lib_tool_fault.os_error_reason(e, exe))
        raise ParseTreeError(f"da-guard could not be run ({exe}): {e}") from e
    stderr = child_text(proc.stderr).strip()
    # #3862: the Go runtime's own memory end is recorded as such (the
    # judgement rejects that write as memory); any other signal is a fault.
    end = _lib_tool_fault.end_reason(proc.returncode, proc.stderr, limited)
    if end is not None:
        _fault(sub, end)
    if limited and proc.returncode < 0:
        # Ended by a signal under the memory limit it inherited (the
        # generator container's RLIMIT_DATA of a judgement, ADR-203 §3):
        # the caller's memory limit, not a da-guard defect.
        raise MemoryError(f"da-guard {what} was ended by "
                          f"{_signal_name(-proc.returncode)} under this process's "
                          f"memory limit (RLIMIT_DATA)")
    if end == _lib_tool_fault.MEMORY_END and proc.returncode >= 0:
        # Exit 2 with the runtime's own out-of-memory line, under that limit
        # (it failed before it read GOTRACEBACK): the same memory limit —
        # never asked of the binary as a da-guard older than this tool.
        raise MemoryError(f"da-guard {what} ran out of memory (exit {proc.returncode}) "
                          f"under this process's memory limit (RLIMIT_DATA)")
    if proc.returncode != 0 and not (proc.returncode in accept and proc.stdout.strip()):
        older = ""
        if proc.returncode == 2 and not _accepts(cmd, timeout):
            older = (f" — this da-guard does not know `{what}`: it is older "
                     "than this tool; upgrade or rebuild it")
        # One line: only the line breaks fold (and each line's indent goes);
        # spaces inside a line, a file name's own, are kept as they are.
        said = " ".join(ln.strip(" \t") for ln in printable_stderr(stderr).splitlines()
                        if ln.strip(" \t"))  # splitlines: U+2028/U+2029 break a line too
        msg = (f"da-guard {what} exited {proc.returncode}{older}"
               + (f": {said}" if said else ""))
        if older:
            _fault(sub, "stale")
            raise NotThisDocument(msg, older=True)
        if proc.returncode > 0 and proc.returncode not in accept | {_EXIT_CALLER_ERR}:
            # Exit 2 is its answer about the input (a tree it cannot walk);
            # an exit code it never uses is not an answer at all.
            _fault(sub, "unexpected_exit")
        if proc.returncode == _EXIT_CALLER_ERR:
            raise TreeRefused(msg)
        if proc.returncode == 1:
            raise InputRefused(msg, stderr)
        raise ParseTreeError(msg)
    if said is not None:
        said.extend(ln for ln in printable_stderr(stderr).splitlines() if ln.strip())
    return proc.stdout


def read_document(raw: bytes, *, check: "Callable[[dict], None] | None" = None,
                  what: str = SUBCOMMAND, schema: str = SCHEMA) -> dict:
    """*raw* (parse-tree's stdout) as a document *check* accepts (default
    `check_shape`: tree or file mode) whose `schema` is *schema*. Raises
    ParseTreeError — naming a da-guard older than this tool as such — for
    anything else: a document wrong anywhere is unusable whole (ADR-203 §2)."""
    check = check_shape if check is None else check
    wrong_schema, older = False, False
    try:
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict) or doc.get("schema") != schema:
            got = doc.get("schema") if isinstance(doc, dict) else None
            wrong_schema, older = isinstance(got, str), got in _OLDER_SCHEMAS
            hint = f" — {_OLDER}" if older else ""
            raise ShapeError(f"schema {got!r}, this reader reads {schema!r}{hint}")
        check(doc)
    except (ValueError, TypeError, KeyError, RecursionError) as e:  # UnicodeDecodeError is a ValueError
        # ADR-203 §2: a document a reader cannot decode is unusable whole.
        msg = f"da-guard {what} wrote no document this tool can read ({error_text(e)}); nothing of it is used"
        _fault(what.split()[0], "stale" if older else "bad_output")
        if wrong_schema:
            raise NotThisDocument(msg, older=older) from e
        raise ParseTreeError(msg) from e
    return doc


def _signal_name(signum: int) -> str:
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f"signal {signum}"


# ── entries (ADR-203 §7 step 9, #3206) ──────────────────────────────

#: `role` values, a closed set (pkg/config Role): Go's verdict on a path.
ROLES = frozenset({"config", "dir", "not_a_file", "unlistable_dir"})
#: `class` values: of a walked path, and the more a name alone can be.
WALK_CLASSES = frozenset({"tenant", "defaults", "platform", "directory"})
NAME_CLASSES = frozenset({"tenant", "defaults", "platform", "hidden", "not_config_name"})
#: The problem kinds decided without reading a byte (list mode's only ones).
LIST_PROBLEM_KINDS = frozenset({"read_failure", "not_regular_file"})
#: Classes whose name is `_`-prefixed: a platform file, read for no tenant.
RESERVED_CLASSES = frozenset({"defaults", "platform"})
#: `verdict` values, a closed set (cmd/da-guard verdict.go); None = nothing.
VERDICTS = frozenset({"unservable", "tree_refused"})
#: Every field an entry carries, in every mode (null where it has no value).
ENTRY_FIELDS = ("path", "depth", "class", "tenant_named", "defaults_document",
                "config_extension", "readers", "not_read", "role", "problem", "verdict")
#: The one `not_read` names mode writes: a carrier among the given names that
#: the directory they make up does not select (the walk's selection).
UNSELECTED_CARRIER = "unselected_defaults_carrier"
MODES = frozenset({"tree", "file", "list", "names"})


@dataclass(frozen=True)
class Entry:
    """One entry of a parse-tree document. *path* is root-relative with '/'
    ("." for the root itself; in names mode the name as given); *cls* the
    closed-set class; *tenant_named* the id the name carries (class tenant
    only); *defaults_document* whether it is a platform-defaults document;
    *config_extension* whether the base name carries a config file's
    extension (`.yaml` / `.yml`, any case), hidden or not, a directory or
    not — Go's `confdname.SplitCarrier`; *readers* who reads it (None in
    names mode); *not_read* why nobody does (names mode: only
    `unselected_defaults_carrier`, on a carrier the given names' directory
    does not select);
    *role* Go's verdict on what the path is (None in names mode); *problem*
    ``(kind, message)`` when a read of it fails; *verdict* what the path makes
    da-guard validation do — `unservable` (exit 3), `tree_refused` (exit 4),
    None — as Go computes it from validation's own lists (see the module
    docstring for what list, file and names mode can know).

    ⚠️ In file mode *role* says only whether the path on disk holds a
    regular file the walk can reach (or nothing yet) — not that its name is
    a config file name: a `--path` of `x.txt` or `.git/x.yaml` is `config`
    with *not_read* saying no reader reads it."""
    path: str
    depth: int
    cls: str
    tenant_named: Optional[str]
    defaults_document: bool
    config_extension: bool
    readers: Optional[tuple[str, ...]]
    not_read: Optional[str]
    role: Optional[str]
    problem: Optional[tuple[str, str]]
    verdict: Optional[str]

    @property
    def name(self) -> str:
        """The entry's base name."""
        return self.path.rsplit("/", 1)[-1]

    @property
    def config_file(self) -> bool:
        """A config file (role `config`) — readable or not: a `problem` on one
        is a read that fails, loudly, never a reason to skip it."""
        return self.role == "config"

    @property
    def is_dir(self) -> bool:
        """A directory the walk enters and lists (role `dir`). One whose name
        is a config file name (`x.yaml/`) carries a `problem` saying so; its
        files are read like any directory's."""
        return self.role == "dir"

    @property
    def flagged(self) -> bool:
        """What every reader names instead of passing over: role
        `not_a_file` (a symlink to a directory the walk does not follow, a
        special file, a dangling link), role `unlistable_dir` (a directory it
        could not list) — each always carries a `problem` (`_entry_of`
        refuses one without) — and role `dir` WITH a problem (a directory
        with a file's name; a `dir` without one is a plain directory). The
        fact is Go's role and problem; this composes nothing beyond them."""
        return (self.role in ("not_a_file", "unlistable_dir")
                or (self.role == "dir" and self.problem is not None))

    @property
    def dir_link(self) -> bool:
        """A link to a directory the walk does not follow: role `not_a_file`
        of class `directory` (Go's two fields; no stat here). What is under
        it is not loaded."""
        return self.role == "not_a_file" and self.cls == "directory"

    @property
    def not_a_file(self) -> bool:
        """No regular file the exporter's walk can reach (role `not_a_file`)."""
        return self.role == "not_a_file"

    @property
    def unlistable_dir(self) -> bool:
        """A directory the walk could not list (role `unlistable_dir`): the
        document is incomplete below it."""
        return self.role == "unlistable_dir"

    @property
    def reserved(self) -> bool:
        """A `_`-prefixed config name (class defaults or platform)."""
        return self.cls in RESERVED_CLASSES

    @property
    def root_platform_file(self) -> bool:
        """A root platform file (#2743): a `_`-prefixed config file at the
        conf.d root that the exporter reads — Go's `isRootPlatformKey`
        (flat_build.go), whose `tenants:` block is the platform's per-tenant
        default (platform_overlay.go). Go's three fields, composed: class
        (reserved), depth 0, `exporter` among the readers (an unselected
        carrier has none; parse_tree.go `readersFor`). False in names mode."""
        return (self.reserved and self.depth == 0
                and self.readers is not None and "exporter" in self.readers)


def _entry_of(e: Any, i: int, mode: str) -> Entry:
    """One raw entry, checked whole. A field absent from it is a da-guard
    older than this tool (every field is always written), named as such."""
    if not isinstance(e, dict):
        raise ShapeError(f"entries[{i}] is not an object")
    path = e.get("path")
    where = f"entries[{i}] ('{shown_file(path)}')"
    missing = [f for f in ENTRY_FIELDS if f not in e]
    if missing:
        raise ShapeError(f"{where}: no {', '.join(missing)} — {_OLDER}")
    if set(e) - set(ENTRY_FIELDS):
        # A count, never the names: the message is constants and counts (#3961).
        raise ShapeError(f"{where}: fields this reader does not know: {len(set(e) - set(ENTRY_FIELDS))}")
    depth, cls, tenant = e["depth"], e["class"], e["tenant_named"]
    names = mode == "names"
    if not isinstance(path, str) or not path:
        raise ShapeError(f"entries[{i}] has no path")
    if not isinstance(depth, int) or isinstance(depth, bool) or depth < 0:
        raise ShapeError(f"{where}: depth is not a count")
    classes = {"tree": WALK_CLASSES, "list": WALK_CLASSES, "names": NAME_CLASSES,
               "file": WALK_CLASSES | NAME_CLASSES}[mode]
    if cls not in classes:
        raise ShapeError(f"{where}: class {shown_value(cls)} is not one this reader knows in {mode} mode")
    if tenant is not None and not (cls == "tenant" and isinstance(tenant, str) and tenant):
        raise ShapeError(f"{where}: tenant_named does not match class {shown_value(cls)}")
    if not isinstance(e["defaults_document"], bool):
        raise ShapeError(f"{where}: defaults_document is not a boolean")
    if not isinstance(e["config_extension"], bool):
        raise ShapeError(f"{where}: config_extension is not a boolean")
    readers, role, not_read, bad = e["readers"], e["role"], e["not_read"], e["problem"]
    verdict = e["verdict"]
    if verdict is not None and verdict not in VERDICTS:
        raise ShapeError(f"{where}: verdict {shown_value(verdict)} is not one this reader knows")
    if verdict == "tree_refused" and bad is None:
        # Go names a path tree_refused only for its problem.
        raise ShapeError(f"{where}: verdict tree_refused with no problem")
    if names:
        if readers is not None or role is not None or bad is not None or verdict is not None:
            raise ShapeError(f"{where}: readers, role, problem or verdict in names mode")
        if not_read is not None and not (not_read == UNSELECTED_CARRIER and cls == "defaults"):
            raise ShapeError(f"{where}: not_read {shown_value(not_read)} in names mode (only "
                             f"{UNSELECTED_CARRIER} on a defaults carrier)")
    else:
        if not (isinstance(readers, list) and all(isinstance(r, str) for r in readers)):
            raise ShapeError(f"{where}: readers is not a list of reader names")
        if role not in ROLES:
            raise ShapeError(f"{where}: role {shown_value(role)} is not one this reader knows")
        if not_read is not None and not (isinstance(not_read, str) and not_read):
            raise ShapeError(f"{where}: not_read is not a reason")
        if role in ("dir", "unlistable_dir"):
            # A directory, listed or not, is no file a reader reads, and
            # nothing is passed over.
            if readers or not_read is not None:
                raise ShapeError(f"{where}: a {role} with readers {shown_value(readers)} / "
                                 f"not_read {shown_value(not_read)}")
        elif (not_read is None) == (not readers):
            raise ShapeError(f"{where}: readers {shown_value(readers)} with not_read {shown_value(not_read)}")
    if role in ("not_a_file", "unlistable_dir") and bad is None:
        # Go always says why a path is no file it reads: one without the why
        # is a document this reader does not understand.
        raise ShapeError(f"{where}: role {role} with no problem")
    problem = None
    if bad is not None:
        kind = bad.get("kind") if isinstance(bad, dict) else None
        kinds_ok = kind in LIST_PROBLEM_KINDS if mode == "list" else isinstance(kind, str) and bool(kind)
        if not (kinds_ok and set(bad) == {"kind", "message"} and isinstance(bad.get("message"), str)):
            raise ShapeError(f"{where}: problem is not {{kind, message}} of a kind {mode} mode gives")
        problem = (bad["kind"], bad["message"])
    return Entry(path=path, depth=depth, cls=cls, tenant_named=tenant,
                 defaults_document=e["defaults_document"],
                 config_extension=e["config_extension"],
                 readers=None if readers is None else tuple(readers),
                 not_read=not_read, role=role, problem=problem, verdict=verdict)


# ── the fail-closed exit (ADR-203 §7 step 9, #3206) ─────────────────

#: Each `verdict`, in the words the refusal prints.
VERDICT_WORDS = {
    "unservable": ("the exporter cannot read or decode it, so the tree cannot be served "
                   "(da-guard validation exits 3)"),
    "tree_refused": ("the route generator refuses the whole tree on it "
                     "(da-guard validation exits 4)"),
}
#: The refusal's name (the `reason` a tool's own report gives it — backtest's).
REFUSAL_REASON = "conf_d_not_servable"


def refused_entries(entries: "Iterable[Entry]") -> "tuple[Entry, ...]":
    """Every entry Go gives a verdict (`verdict` not None), in order."""
    return tuple(e for e in entries if e.verdict is not None)


def refusal_lines(entries: "Iterable[Entry]", root: "Path | str") -> "list[str]":
    """The refusal's stderr lines for *entries* (each with a verdict): one
    `ERROR:` line per entry — every one, none elided: a reader must name
    every path validation names — then one naming the tree. Every name is
    escaped for the terminal (`safe_label`)."""
    from _lib_io import safe_label  # lazy: _lib_io imports this module lazily too
    bad = list(entries)
    lines = []
    for e in bad:
        why = f" ({e.problem[0]}: {' '.join(e.problem[1].split())})" if e.problem else ""
        lines.append(f"ERROR: {safe_label(e.path)}: {VERDICT_WORDS[e.verdict]}{safe_label(why)}")
    lines.append(f"ERROR: the conf.d at {safe_label(str(root))} holds {len(bad)} path(s) "
                 "da-guard validation names; this tool cannot read its whole input and "
                 "stops before it reads or writes anything (fix or remove them, then "
                 "run it again)")
    return lines


#: A tool's own ending for the refusal (`on_refusal`), or None.
_ON_REFUSAL: "contextvars.ContextVar[Optional[Callable[[tuple[Entry, ...], list[str]], Any]]]" = \
    contextvars.ContextVar("_lib_parse_tree._ON_REFUSAL", default=None)


@contextlib.contextmanager
def on_refusal(handler: "Callable[[tuple[Entry, ...], list[str]], Any]") -> Iterator[None]:
    """For the length of the block, the refusal (`refuse_unservable`) ends
    the run through *handler* — called with the refused entries and the
    `ERROR:` lines already printed, and expected not to return — for a tool
    whose contract owes every exit path its own report (backtest's `-o` /
    `--markdown-output`, #3089). The decision and the lines stay this
    module's; only the ending is the tool's. Should *handler* return, the
    shared exit follows."""
    token = _ON_REFUSAL.set(handler)
    try:
        yield
    finally:
        _ON_REFUSAL.reset(token)


def refuse_unservable(entries: "Iterable[Entry]", root: "Path | str") -> None:
    """THE fail-closed exit of a conf.d tool run (#3206): when any of a
    tree-mode document's *entries* has a `verdict`, print `refusal_lines`
    to stderr and end the process with the caller-error code (2, the tool
    could not read its whole input; `_lib_exitcodes.exit_caller_error`:
    nothing on stdout, #3558). Returns only when no entry has one.

    ⛔ Tree mode only: list mode knows only the walk's half of the verdict
    and file mode judges only its `--path` (see the module docstring). The
    tools reach this through `_lib_parse_cache.ConfdReader.tree`, which every
    accessor of a run's index goes through; nothing calls it by hand."""
    bad = refused_entries(entries)
    if not bad:
        return
    lines = refusal_lines(bad, root)
    for line in lines:
        print(line, file=sys.stderr)
    handler = _ON_REFUSAL.get()
    if handler is not None:
        handler(bad, lines)
    from _lib_exitcodes import exit_caller_error  # lazy: no import cycle at load
    exit_caller_error(lines[-1], REFUSAL_REASON)


def refused_paths(entries: "Iterable[Entry]") -> "list[dict[str, str]]":
    """The refusal's paths for a tool's own report (backtest's): every
    refused entry as {path, verdict}, in order — all of them, as on stderr
    (#3206)."""
    return [{"path": e.path, "verdict": e.verdict} for e in entries]


def entries_of(doc: dict) -> "tuple[Entry, ...]":
    """The `entries` of a document `check_shape` (or a list check) accepted,
    as `Entry` objects. Raises ValueError for one it would not accept."""
    mode = doc.get("mode")
    if mode not in MODES:
        raise ShapeError(f"mode {shown_value(mode)} is not one this reader knows")
    raw = doc.get("entries")
    if not isinstance(raw, list):
        raise ShapeError(f"field 'entries' missing or not a list — {_OLDER}")
    out = tuple(_entry_of(e, i, mode) for i, e in enumerate(raw))
    if mode != "names" and len({e.path for e in out}) != len(out):
        raise ShapeError("a path is listed twice")
    return out


def _check_index(doc: dict, modes: "frozenset[str]") -> "tuple[Entry, ...]":
    for field in ("mode", "da_guard_version"):
        if field not in doc:
            raise ShapeError(f"no {shown_value(field)} — {_OLDER}")
    if not isinstance(doc["da_guard_version"], str):
        raise ShapeError("da_guard_version is not a string")
    if doc.get("mode") not in modes:
        raise ShapeError(f"mode {shown_value(doc.get('mode'))}, this reader asked for {' or '.join(sorted(modes))}")
    dc = doc.get("defaults_carriers")
    if not (isinstance(dc, dict) and all(isinstance(v, str) for v in dc.values())):
        raise ShapeError("defaults_carriers is not {dir: path}")
    return entries_of(doc)


def check_shape(doc: dict) -> None:
    """Raise ValueError unless `doc` is a tree- or file-mode document of the
    shape this module reads, every element of it: a document that is wrong
    anywhere is unusable whole."""
    entries = _check_index(doc, frozenset({"tree", "file"}))
    for field in ("files", "rendered_by"):
        if not isinstance(doc.get(field), dict):
            raise ShapeError(f"field {shown_value(field)} missing or not an object — {_OLDER}"
                             if field not in doc else f"field {shown_value(field)} is not an object")
    for f, content in doc["files"].items():
        if not isinstance(content, dict) or is_scalar(content):
            raise ShapeError(f"files['{shown_file(f)}'] is not a mapping")
        stack: list[Any] = [content]
        while stack:
            v = stack.pop()
            if isinstance(v, list):
                stack.extend(v)
            elif is_scalar(v):
                if not (isinstance(v["tag"], str) and isinstance(v.get("value"), (str, bool, type(None)))):
                    raise ShapeError(f"files['{shown_file(f)}'] holds a scalar of the wrong shape: {shown_value(v)}")
            elif isinstance(v, dict) and not isinstance(v.get("text"), str):  # a mapping
                stack.extend(v.values())
            else:
                raise ShapeError(f"files['{shown_file(f)}'] holds a value of the wrong shape: {shown_value(v)}")
    # #4042: tree mode carries the walk's identity (what the exporter reports
    # as config_hash for this tree); file mode, the tree as it would be, none.
    if "config_hash" not in doc:
        raise ShapeError(f"no 'config_hash' — {_OLDER}")
    want_hash = doc["mode"] == "tree"
    if (isinstance(doc["config_hash"], str) and len(doc["config_hash"]) == 64) != want_hash \
            or (not want_hash and doc["config_hash"] is not None):
        raise ShapeError(f"config_hash {shown_value(doc['config_hash'])} in {doc['mode']} mode")
    for f, keys in doc["rendered_by"].items():
        if not (isinstance(keys, dict) and all(
                isinstance(rs, list) and all(isinstance(r, str) for r in rs) for rs in keys.values())):
            raise ShapeError(f"rendered_by['{shown_file(f)}'] is not {{key: [reader]}}")
    # parse-tree's own invariants: content belongs to an entry, never beside
    # a problem; tree mode reads every config file a reader reads.
    by_path = {e.path: e for e in entries}
    for f in doc["files"]:
        if f not in by_path:
            raise ShapeError(f"files['{shown_file(f)}'] is no entry's")
        if by_path[f].problem is not None:
            raise ShapeError(f"'{shown_file(f)}' has content and a problem")
        if doc["mode"] == "tree" and not by_path[f].config_file:
            raise ShapeError(f"'{shown_file(f)}' has content but role {shown_value(by_path[f].role)}")
    if doc["mode"] == "file" and len(entries) != 1:
        raise ShapeError("a file-mode document holds one entry")
    for e in entries:
        if doc["mode"] == "tree" and e.config_file and e.readers and e.problem is None \
                and e.path not in doc["files"]:
            raise ShapeError(f"'{shown_file(e.path)}': a config file a reader reads, with neither content nor a problem")
        # A directory --path (role dir / unlistable_dir: the walk's own entry)
        # is no file: file mode reads no text for it, and that is no gap.
        if doc["mode"] == "file" and e.problem is None and e.path not in doc["files"] \
                and e.role not in ("dir", "unlistable_dir"):
            raise ShapeError(f"'{shown_file(e.path)}': file mode gave neither content nor a problem")
        if doc["mode"] == "file" and e.role in ("dir", "unlistable_dir") and e.path in doc["files"]:
            raise ShapeError(f"'{shown_file(e.path)}': file mode read text for a directory")


def is_scalar(v: Any) -> bool:
    """Whether a node is a scalar: the only object whose "text" is a JSON string."""
    return isinstance(v, dict) and isinstance(v.get("text"), str) and "tag" in v


def _accepts(cmd: list[str], timeout: float) -> bool:
    """Whether the binary knows the subcommand and its flags (`-h` exits 0)."""
    try:
        proc = subprocess.run([*cmd, "-h"], capture_output=True, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


# ── loader API (ADR-203 step 4, #2906) ──────────────────────────────

@dataclass(frozen=True, repr=False)
class Timestamp:
    """A `!!timestamp` scalar: only its source text. Not a `str` — yaml.v3 and
    the exporter do not read it as one — and not a `datetime`: what instant it
    names is no reader's question here. Its repr is the text as written, so a
    message reads ``got Timestamp 2001-12-15``."""
    text: str

    def __repr__(self) -> str:
        return self.text

    def __json__(self) -> str:
        """In a --json document: the text as written — what the generator
        and Alertmanager read (`_lib_exitcodes.encode_json`, #3216)."""
        return self.text


# yaml.v3's spellings of the !!float values parse-tree gives no "value" for
# (third_party/yaml.v3/resolve.go, resolveMapList): an explicit `!!float`
# goes through the same table, any other spelling of infinity is not a float.
_FLOAT_WORDS = {
    **dict.fromkeys((".inf", ".Inf", ".INF", "+.inf", "+.Inf", "+.INF"), math.inf),
    **dict.fromkeys(("-.inf", "-.Inf", "-.INF"), -math.inf),
    **dict.fromkeys((".nan", ".NaN", ".NAN"), math.nan),
}
_SCALAR_KEYS = frozenset({"text", "tag", "value"})
# The decimal text parse-tree writes (strconv FormatInt / FormatUint, and
# FormatFloat 'f' -1). Matched before converting: Python's int() and float()
# also take "+5", " 5", "1_000", Unicode digits and "nan" / "inf".
_INT_TEXT = re.compile(r"-?[0-9]+")
_FLOAT_TEXT = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def _scalar(node: dict) -> Any:
    if not _SCALAR_KEYS.issuperset(node):
        raise ShapeError(f"a scalar with fields beyond text, tag, value: {shown_value(node)}")
    tag, text = node["tag"], node["text"]
    has, value = "value" in node, node.get("value")
    if tag == "!!str" and has and isinstance(value, str):
        return value
    if tag == "!!bool" and has and isinstance(value, bool):
        return value
    if tag == "!!null" and has and value is None:
        return None
    if tag == "!!int" and has and isinstance(value, str) and _INT_TEXT.fullmatch(value):
        return int(value, 10)
    if tag == "!!float" and has and isinstance(value, str) and _FLOAT_TEXT.fullmatch(value):
        return float(value)
    if tag == "!!float" and not has and text in _FLOAT_WORDS:
        return _FLOAT_WORDS[text]
    if tag == "!!timestamp" and not has:
        return Timestamp(text)
    raise ShapeError(f"a scalar this reader does not read: {shown_value(node)}")


def _new(node: Any) -> tuple[Any, bool]:
    """(the Python value of `node`, whether it is a container to fill)."""
    if is_scalar(node):
        return _scalar(node), False
    if isinstance(node, dict):
        return {}, True
    if isinstance(node, list):
        return [], True
    raise ShapeError(f"not a parse-tree node: {shown_value(node)}")


def to_python(node: Any, *, text_sequences: "frozenset[str]" = frozenset()) -> Any:
    """A parse-tree node as Python values: a mapping is a `dict` keyed by the
    JSON keys as written (each key's source text), a sequence a `list`, a
    scalar by its tag (see the module docstring). Any other tag or shape
    raises ValueError — `check_shape` refuses those first; this is the second
    line. Iterative: a document deep enough to decode is deep enough to
    convert. *text_sequences*: see `to_python_text_sequences`."""
    out, fill = _new(node)
    stack = [(node, out, False)] if fill else []
    while stack:
        src, dst, as_text = stack.pop()
        items = src.items() if isinstance(src, dict) else enumerate(src)
        for k, child in items:
            if as_text and is_scalar(child):
                v, more = scalar_text(child), False
            else:
                v, more = _new(child)
            if isinstance(dst, dict):
                dst[k] = v
            else:
                dst.append(v)
            if more:
                stack.append((child, v, isinstance(dst, dict) and k in text_sequences
                              and isinstance(child, list)))
    return out


def scalar_text(node: Any) -> str:
    """A scalar node's source text — what the exporter reads a threshold from."""
    if not is_scalar(node):
        raise ShapeError(f"not a scalar node: {shown_value(node)}")
    return node["text"]


@dataclass(frozen=True)
class Tree:
    """One tree- or file-mode parse-tree document, read-only. `entries`: the
    document's entries (`Entry`), sorted by path. Computed from them, for the
    readers written against these: `selected`, every path a reader tries
    (content or a problem) → its readers; `unreadable`, path → (kind,
    message) of every entry with a problem; `not_read`, path → why no reader
    reads it. `rendered_by`: file → key → readers. `defaults_carriers`:
    directory ("." for the root) → the one defaults carrier its chain reads.
    `da_guard_version`: the version the document names."""
    selected: Mapping[str, tuple[str, ...]]
    unreadable: Mapping[str, tuple[str, str]]
    not_read: Mapping[str, str]
    rendered_by: Optional[Mapping[str, Mapping[str, tuple[str, ...]]]]
    _files: Mapping[str, Any]
    defaults_carriers: Optional[Mapping[str, str]] = None
    entries: "tuple[Entry, ...]" = ()
    da_guard_version: Optional[str] = None
    #: Tree mode: the walk's identity — what the exporter serves as
    #: da_config_info{config_hash} for this tree (#4042), for
    #: the same bytes: a pod mounting confd-split's shards serves conf.d with
    #: CRLF read as LF, so a checkout with CRLF files differs from it. None
    #: in file mode.
    config_hash: Optional[str] = None

    def node(self, rel: str) -> Any:
        """File `rel`'s content as parse-tree's tagged nodes (shared with this
        Tree: do not mutate it). Raises FileUnreadable when parse-tree could
        not read it, KeyError when no reader selects it."""
        if rel in self.unreadable:
            kind, message = self.unreadable[rel]
            raise FileUnreadable(rel, kind, message)
        if rel not in self.selected:
            why = f" (not read: {self.not_read[rel]})" if rel in self.not_read else ""
            raise KeyError(f"{rel}: no reader selects this file{why}")
        return self._files[rel]

    def value(self, rel: str) -> dict:
        """File `rel`'s content as Python values (`to_python`), a new object on
        every call. Raises as `node` does."""
        return to_python(self.node(rel))


def tree_of(doc: dict) -> Tree:
    """A `Tree` of a document. Raises ParseTreeError for one `check_shape`
    refuses: a document wrong anywhere is unusable whole."""
    try:
        check_shape(doc)
        entries = entries_of(doc)
    except (ValueError, TypeError, KeyError) as e:
        _fault(SUBCOMMAND, "bad_output")
        raise ParseTreeError(f"da-guard {SUBCOMMAND} wrote no document this tool can "
                             f"read ({error_text(e)}); nothing of it is used") from e
    files = doc["files"]
    selected = {e.path: e.readers for e in entries if e.path in files or e.problem is not None}
    return Tree(
        selected=MappingProxyType(selected),
        unreadable=MappingProxyType({e.path: e.problem for e in entries if e.problem is not None}),
        not_read=MappingProxyType({e.path: e.not_read for e in entries if e.not_read is not None}),
        rendered_by=MappingProxyType({f: MappingProxyType({k: tuple(rs) for k, rs in keys.items()})
                                      for f, keys in doc["rendered_by"].items()}),
        _files=MappingProxyType(dict(files)),
        defaults_carriers=MappingProxyType(dict(doc["defaults_carriers"])),
        entries=entries,
        da_guard_version=doc["da_guard_version"],
        config_hash=doc["config_hash"],
    )


def load(root: Path | str, binary: Optional[str] = None,
         timeout: Optional[float] = None) -> Tree:
    """`run`'s document as a `Tree`. Raises as `run` does, and as `tree_of`."""
    return tree_of(run(root, binary, timeout))


def load_file(root: Path | str, rel: str, text: bytes,
              binary: Optional[str] = None, timeout: Optional[float] = None) -> Tree:
    """`run_file`'s document as a `Tree` (it holds the one file *rel*).
    Raises as `run_file` does, and as `tree_of`."""
    return tree_of(run_file(root, rel, text, binary, timeout))


def to_python_text_sequences(node: Any, keys: "frozenset[str] | tuple[str, ...]") -> Any:
    """`to_python`, except that every scalar item of a sequence that is the
    value of a mapping key in *keys* is that item's source text
    (`scalar_text`): a domain policy's `tenants: [010]` is ["010"], the text
    the exporter keys tenant 010 by, never the integer 8. Any other item of
    such a sequence is converted as `to_python` converts it."""
    return to_python(node, text_sequences=frozenset(keys))


# ── the tenant set's scope (#3206) ──────────────────────────────────

@dataclass(frozen=True)
class TenantScope:
    """Where a tree's tenants can be declared, as ONE answer.

    *files*: every tenant file (role `config`, class `tenant`, read), sorted,
    root-relative — readable or not (a reader names one it cannot read).
    *unknown*: every entry that may be — or hide — a tenant file, as a
    `FileUnreadable` with Go's problem: a directory Go could not list and a
    link to a directory the walk does not follow, whatever their names (what
    is under them is unknown / not loaded); any other flagged entry (a
    dangling link, a special file, a directory with a config file's name)
    unless Go classes its name a platform (`_`) one, read for no tenant.

    ⛔ The halves are one answer: a tenant set computed from *files* alone
    over a tree with *unknown* entries is a set that was not measured. Every
    reader of "which tenants does this tree declare" takes this, never a
    file list of its own."""
    files: "tuple[str, ...]"
    unknown: "tuple[FileUnreadable, ...]"


def tenant_file_paths(entries: "Iterable[Entry]") -> "tuple[str, ...]":
    """`TenantScope.files` alone: role `config`, class `tenant`, read; sorted.
    ⛔ Half an answer — see `TenantScope`; only `tenant_scope` and the
    callers `_lib_parse_cache.tenant_files` names use it."""
    return tuple(sorted(e.path for e in entries
                        if e.config_file and e.cls == "tenant" and e.readers))


def tenant_scope(entries: "Iterable[Entry]", binary: Optional[str] = None,
                 timeout: Optional[float] = None, *,
                 exclude: "Optional[Callable[[str], bool]]" = None) -> TenantScope:
    """The `TenantScope` of a listing's or a tree's *entries* (one snapshot).
    *exclude*: a root-relative path to leave out of both halves. A flagged
    directory's name is classed by Go (`classify_names`, one names run for
    all of them; *binary* / *timeout* as there). Raises ParseTreeError."""
    entries = [e for e in entries if exclude is None or not exclude(e.path)]
    flagged = [e for e in entries if e.flagged]
    dirs = sorted({e.name for e in flagged if e.is_dir})
    named = classify_names(dirs, binary, timeout) if dirs else {}
    files = tenant_file_paths(entries)
    unknown = []
    for e in flagged:
        if e.unlistable_dir or e.dir_link:
            hides = True
        elif e.is_dir:
            hides = not named[e.name].reserved
        else:
            hides = not e.reserved
        if hides:
            unknown.append(FileUnreadable(e.path, *e.problem))
    return TenantScope(files, tuple(unknown))


# ── list API: `parse-tree --list-only` (ADR-203 §7 step 9, #3206) ───────

@dataclass(frozen=True)
class Listing:
    """One list-mode document. *root* is the directory as the caller named
    it; *entries* are sorted by path (the walk's order), one per path;
    *defaults_carriers* maps a directory ("." for the root) to the one
    defaults carrier its chain reads."""
    root: Path
    entries: "tuple[Entry, ...]"
    defaults_carriers: Mapping[str, str]
    _by_path: Mapping[str, Entry] = _field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_path", MappingProxyType({e.path: e for e in self.entries}))

    def entry(self, rel: str) -> Optional[Entry]:
        """The entry at root-relative *rel* ('/'), or None when not listed."""
        return self._by_path.get(rel)

    def config_files(self) -> "list[Entry]":
        """Every config-file entry (role `config`), in walk order.

        ⚠️ Includes the config files no reader reads (`readers == ()`, e.g.
        an unselected `_defaults.yml`) and those whose read fails (a
        `problem`): a consumer that wants "what is read" looks at `readers`
        itself."""
        return [e for e in self.entries if e.config_file]


def _check_list(mode: str) -> "Callable[[dict], None]":
    def check(doc: dict) -> None:
        for field in ("files", "rendered_by"):
            if field in doc:
                raise ShapeError(f"{mode} mode with {shown_value(field)}")
        _check_index(doc, frozenset({mode}))
    return check


def run_list(root: Path | str, binary: Optional[str] = None,
             timeout: Optional[float] = None) -> dict:
    """`da-guard parse-tree --list-only --config-dir <root>`'s document,
    checked whole. Raises `BinaryMissing` when there is no binary and
    `ParseTreeError` when it fails, is older than `--list-only`, or writes
    another document — a file name that is not valid UTF-8 anywhere in the
    tree included (JSON cannot carry it, so da-guard refuses the listing)."""
    return _run([SUBCOMMAND, "--list-only", "--config-dir", str(root)], binary, timeout,
                check=_check_list("list"), what=f"{SUBCOMMAND} --list-only")


def list_tree(root: Path | str, binary: Optional[str] = None,
              timeout: Optional[float] = None) -> Listing:
    """`run_list`'s document as a `Listing` — a fresh walk on every call; a
    reader that needs one snapshot for several questions keeps the
    `Listing` and passes it down. Raises as `run_list`."""
    doc = run_list(root, binary, timeout)
    return Listing(Path(root), entries_of(doc), MappingProxyType(dict(doc["defaults_carriers"])))


def subtree_of(tree: Tree, prefix: str) -> Tree:
    """The part of a tree-mode document under directory *prefix* (root-
    relative, '/'), its paths relative to *prefix* — Go's verdicts, roles and
    classes left as the whole tree's run gave them (#3206). A directory below
    the exporter's root is not a root: run on it, parse-tree judges it as one
    (a subtree carrier's string value reads as a root default the exporter
    drops); cut from the root's document, every path keeps the answer it has
    where it really is."""
    lead = prefix.rstrip("/") + "/"
    cut = len(prefix.rstrip("/").split("/"))

    def under(path: str) -> Optional[str]:
        return path[len(lead):] if path.startswith(lead) else None

    def remap(mapping: Optional[Mapping[str, Any]]) -> "dict[str, Any]":
        return {under(k): v for k, v in (mapping or {}).items() if under(k) is not None}

    carriers = {}
    for directory, carrier in (tree.defaults_carriers or {}).items():
        if directory == prefix.rstrip("/"):
            carriers["."] = under(carrier)
        elif under(directory) is not None:
            carriers[under(directory)] = under(carrier)
    return Tree(
        selected=MappingProxyType(remap(tree.selected)),
        unreadable=MappingProxyType(remap(tree.unreadable)),
        not_read=MappingProxyType(remap(tree.not_read)),
        rendered_by=(None if tree.rendered_by is None
                     else MappingProxyType(remap(tree.rendered_by))),
        _files=MappingProxyType(remap(tree._files)),
        defaults_carriers=MappingProxyType(carriers),
        entries=tuple(Entry(**{**e.__dict__, "path": under(e.path), "depth": e.depth - cut})
                      for e in tree.entries if under(e.path) is not None),
        da_guard_version=tree.da_guard_version,
    )


def listing_of(tree: Tree, root: Path | str) -> Listing:
    """The `Listing` a tree-mode document already holds (its `entries` and
    `defaults_carriers`), *root* being the directory it was run on. ⛔ For a
    reader that holds the document (#3206): its file list is the snapshot
    it reads the content from, never a second walk that may see another
    tree. The roles are the same in both modes (pkg/config's verdict); a
    tree-mode entry's `problem` may also be a content kind (a syntax error)."""
    return Listing(Path(root), tree.entries,
                   MappingProxyType(dict(tree.defaults_carriers or {})))


#: One names-mode answer per (name, da-guard): a name's class is a pure
#: function of the name and the binary that answers, so this memo cannot go
#: stale while a tree changes (listings are never memoised). The da-guard
#: part of the key is `_names_key`.
_NAMES: "dict[tuple[str, tuple[Optional[str], str]], Entry]" = {}


def _names_key(binary: Optional[str]) -> "tuple[Optional[str], str]":
    """The binary a names run would execute — resolved now, to an absolute
    path, exactly as `_run` resolves it (None: none found) — and the current
    `$DA_GUARD_BINARY`: a memo keyed on what the caller passed (often None)
    would answer from one binary after `$DA_GUARD_BINARY` or the selection
    moved to another."""
    binary = _resolve(binary, None)[0]
    exe = DA_GUARD.resolve_binary(binary)
    return (os.path.abspath(exe) if exe is not None else None,
            os.environ.get(DA_GUARD_ENV, ""))


def classify_names(names: "Iterable[str]", binary: Optional[str] = None,
                   timeout: Optional[float] = None) -> "dict[str, Entry]":
    """Each of *names* (base names, not on a disk: e.g. a ConfigMap's keys)
    → what the name alone makes it, memoised per name and da-guard for the
    process: one `parse-tree --list-only --names -` run for every name not
    yet asked. Raises as `run_list`; a name that is empty, holds a separator
    or is not valid UTF-8 refuses all.

    ⚠️ Each answer is the name's alone, so its `not_read` is None here: which
    of several carriers a directory selects depends on the set of names, and
    is `names_carrier`'s question."""
    names = list(dict.fromkeys(names))
    key = _names_key(binary)
    missing = [n for n in names if (n, key) not in _NAMES]
    if missing:
        entries, _carrier = _run_names(missing, binary, timeout)
        for n, e in entries.items():
            _NAMES[(n, key)] = replace(e, not_read=None)
    return {n: _NAMES[(n, key)] for n in names}


def names_carrier(names: "Iterable[str]", binary: Optional[str] = None,
                  timeout: Optional[float] = None) -> Optional[str]:
    """The defaults carrier a directory holding exactly *names* (base names,
    not on a disk: e.g. what a writer is about to leave there) would have
    its chain read, or None when none of them is one: names mode's
    `defaults_carriers["."]`, Go's selection (`SelectDefaultsCarriers`, the
    rule every plane reads; by name only). One run per call. Raises as
    `classify_names`."""
    names = list(dict.fromkeys(names))
    if not names:
        return None
    return _run_names(names, binary, timeout)[1]


def _run_names(names: "list[str]", binary: Optional[str],
               timeout: Optional[float]) -> "tuple[dict[str, Entry], Optional[str]]":
    """One names-mode run over *names* (distinct), checked whole: each name's
    entry, and the carrier the names' one directory selects."""
    for n in names:
        try:
            n.encode("utf-8")
        except UnicodeEncodeError:
            # `os.fsdecode`'s lone surrogates: JSON cannot carry the name,
            # and encoding it anyway hands da-guard a different one.
            # Not named: a name that is not valid UTF-8 is named only by
            # da-guard, escaped (ADR-203 step 9; #3961).
            raise ParseTreeError(f"da-guard {SUBCOMMAND} --list-only --names: a name "
                                 "is not valid UTF-8; JSON cannot carry it") from None
    raw = json.dumps(names, ensure_ascii=False).encode("utf-8")
    doc = _run([SUBCOMMAND, "--list-only", "--names", "-"], binary, timeout, stdin=raw,
               check=_check_list("names"), what=f"{SUBCOMMAND} --list-only --names")
    entries = entries_of(doc)
    if [e.path for e in entries] != names:
        _fault(SUBCOMMAND, "bad_output")
        raise ParseTreeError(f"da-guard {SUBCOMMAND} --list-only --names did not answer the "
                             "names it was given, in order; nothing of it is used")
    carriers = doc["defaults_carriers"]
    chosen = carriers.get(".")
    defaults = {e.path for e in entries if e.cls == "defaults"}
    losers = {e.path for e in entries if e.not_read is not None}
    # The chosen carrier is one of the defaults entries, and there is one
    # exactly when there are any; the losers are the others.
    if set(carriers) - {"."} or (chosen is None) != (not defaults) or \
            (chosen is not None and chosen not in defaults) or losers != defaults - {chosen}:
        _fault(SUBCOMMAND, "bad_output")
        raise ParseTreeError(f"da-guard {SUBCOMMAND} --list-only --names: defaults_carriers "
                             f"{shown_value(dict(carriers))} does not match the entries' not_read; nothing "
                             "of it is used")
    return {e.path: e for e in entries}, chosen


#: `da-guard key-spellings` (#3556): every #1231 spelling of a tenant-config
#: key, canonical first. Its stdout is a bare JSON array (no schema field).
KEY_SPELLINGS = "key-spellings"
_SPELLING_FIELDS = frozenset({"key", "canonical", "spellings"})


@dataclass(frozen=True)
class KeySpellings:
    """`da-guard key-spellings`' answers for the keys it was asked: the
    exporter's one rule for #1231 spellings (Go's config.SpellingsOf).
    Python keeps no copy of that rule (#3556); a key that was not asked is a
    caller error (KeyError), never "no alias"."""

    of: "Mapping[str, tuple[str, tuple[str, ...]]]"

    def canonical(self, key: str) -> str:
        """*key* in the exporter's canonical spelling."""
        return self.of[key][0]

    def spellings(self, key: str) -> "tuple[str, ...]":
        """Every spelling of *key*'s threshold, the canonical one first."""
        return self.of[key][1]


NO_SPELLINGS = KeySpellings(MappingProxyType({}))


def key_spellings(keys: "Iterable[str]", binary: Optional[str] = None,
                  timeout: Optional[float] = None) -> KeySpellings:
    """Every #1231 spelling of each of *keys*: one `da-guard key-spellings`
    run for all of them (none for no keys). Raises as `run` does —
    `BinaryMissing` with no binary, `NotThisDocument` for a da-guard older
    than this tool — and ParseTreeError for an answer that is not one
    well-formed entry per key: unusable whole."""
    keys = list(dict.fromkeys(keys))
    if not keys:
        return NO_SPELLINGS
    what = KEY_SPELLINGS
    try:
        raw = json.dumps(keys, ensure_ascii=False).encode("utf-8")
    except (TypeError, UnicodeEncodeError) as e:
        raise ParseTreeError(f"da-guard {what}: a key JSON cannot carry ({error_text(e)})") from None
    out = _run_stdout([KEY_SPELLINGS], binary, timeout, stdin=raw, what=what)
    try:
        doc = json.loads(out.decode("utf-8"))
        if not isinstance(doc, list) or len(doc) != len(keys):
            raise ShapeError(f"{len(doc) if isinstance(doc, list) else type(doc).__name__} "
                             f"answers for {len(keys)} keys")
        of: dict[str, tuple[str, tuple[str, ...]]] = {}
        for key, a in zip(keys, doc):
            if not isinstance(a, dict) or set(a) != _SPELLING_FIELDS or a["key"] != key:
                raise ShapeError(f"an answer is not {sorted(_SPELLING_FIELDS)} for '{shown_key(key)}': {shown_value(a)}")
            canon, spellings = a["canonical"], a["spellings"]
            if not isinstance(canon, str) or not isinstance(spellings, list) or not spellings \
                    or spellings[0] != canon or not all(isinstance(x, str) for x in spellings):
                raise ShapeError(f"an answer of the wrong shape: {shown_value(a)}")
            of[key] = (canon, tuple(spellings))
    except (ValueError, TypeError, KeyError, RecursionError) as e:  # UnicodeDecodeError is a ValueError
        _fault(what, "bad_output")
        raise ParseTreeError(f"da-guard {what} wrote no answer this tool can read ({error_text(e)}); "
                             "nothing of it is used") from e
    return KeySpellings(MappingProxyType(of))


#: `da-guard metric-labels` (#4387): the metric families a component's Go
#: source declares, each one's label names (None: not readable off the
#: source) and type ("" when the source does not say). Its stdout is a bare
#: JSON object (no schema field).
METRIC_LABELS = "metric-labels"
METRIC_READERS = frozenset({"client-golang", "exposition"})


def metric_labels(reader: str, root: str, skip: "Iterable[str]" = (),
                  binary: Optional[str] = None,
                  timeout: Optional[float] = None) -> "dict[str, tuple[Optional[tuple[str, ...]], str]]":
    """``{family: (label names or None, type)}`` for every family *root*'s Go
    source declares, read by *reader* (pkg/metricdecl; Go's answer, no
    Python copy of the rule). None is a label set the source does not spell
    out: a reader must take it as possibly carrying any label. Raises as
    `run` does, and ParseTreeError for an answer this tool cannot read."""
    if reader not in METRIC_READERS:
        raise ValueError(f"reader must be one of {sorted(METRIC_READERS)}, not {shown_value(reader)}")
    what = METRIC_LABELS
    args = [METRIC_LABELS, "--reader", reader, "--root", root]
    skip = list(skip)
    if skip:
        args += ["--skip", ",".join(skip)]
    out = _run_stdout(args, binary, timeout, what=what)
    try:
        doc = json.loads(out.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ShapeError(f"{type(doc).__name__}, not an object")
        families: dict[str, tuple[Optional[tuple[str, ...]], str]] = {}
        for name, a in doc.items():
            if not isinstance(a, dict) or set(a) != {"labels", "type"}:
                raise ShapeError(f"an answer is not {{labels, type}} for {shown_value(name)}: {shown_value(a)}")
            labels, typ = a["labels"], a["type"]
            if labels is not None and not (isinstance(labels, list) and all(isinstance(x, str) for x in labels)):
                raise ShapeError(f"labels of {shown_value(name)} are not null or strings: {shown_value(labels)}")
            if not isinstance(typ, str):
                raise ShapeError(f"type of {shown_value(name)} is not a string: {shown_value(typ)}")
            families[name] = (None if labels is None else tuple(labels), typ)
    except (ValueError, TypeError, KeyError, RecursionError) as e:
        _fault(what, "bad_output")
        raise ParseTreeError(f"da-guard {what} wrote no answer this tool can read ({error_text(e)}); "
                             "nothing of it is used") from e
    return families


#: `da-guard threshold-values` (#3267): how the exporter reads a threshold
#: value's text. Its stdout is a bare JSON array (no schema field).
THRESHOLD_VALUES = "threshold-values"
_THRESHOLD_FIELDS = frozenset({"key", "text", "number", "non_finite", "severity", "refused"})
_NON_FINITE = {"": None, "NaN": math.nan, "+Inf": math.inf, "-Inf": -math.inf}


@dataclass(frozen=True)
class ThresholdReading:
    """One answer of `da-guard threshold-values`: how the exporter reads
    *text*, written for threshold key *key* (Go's config.ReadThresholdText).

    `number` is the finite number the shared `value[:severity]` grammar
    reads, or None; `non_finite` NaN / ±inf when the number half reads as
    one (an overflow such as `1e999` included), else None; `severity` the
    suffix's ("" when refused); `refused` why the exporter refuses the value
    for *key* ("non_finite", "unparsed"; "" when read or a disable)."""

    key: str
    text: str
    number: Optional[float]
    non_finite: Optional[float]
    severity: str
    refused: str


def threshold_values(items: "Iterable[tuple[str, str]]", binary: Optional[str] = None,
                     timeout: Optional[float] = None) -> "list[ThresholdReading]":
    """*items* ``[(key, text), ...]`` as the exporter reads each text, in
    order: one `da-guard threshold-values` run for all of them (none for no
    items). Python reads no threshold value itself (#3267). Raises as `run`
    does — `BinaryMissing` with no binary, `NotThisDocument` for a da-guard
    older than this tool — and ParseTreeError for an answer that is not one
    well-formed reading per item: unusable whole."""
    items = list(items)
    if not items:
        return []
    what = THRESHOLD_VALUES
    try:
        raw = json.dumps([{"key": k, "text": t} for k, t in items],
                         ensure_ascii=False).encode("utf-8")
    except (TypeError, UnicodeEncodeError) as e:
        raise ParseTreeError(f"da-guard {what}: a key or text JSON cannot carry ({error_text(e)})") from None
    out = _run_stdout([THRESHOLD_VALUES], binary, timeout, stdin=raw, what=what)
    try:
        doc = json.loads(out.decode("utf-8"))
        if not isinstance(doc, list) or len(doc) != len(items):
            raise ShapeError(f"{len(doc) if isinstance(doc, list) else type(doc).__name__} "
                             f"answers for {len(items)} values")
        readings = []
        for (key, text), a in zip(items, doc):
            if not isinstance(a, dict) or set(a) != _THRESHOLD_FIELDS:
                raise ShapeError(f"an answer is not {sorted(_THRESHOLD_FIELDS)}: {shown_value(a)}")
            number = a["number"]
            if a["key"] != key or a["text"] != text:
                raise ShapeError(f"answer for {shown_value((a['key'], a['text']))}, asked {shown_value((key, text))}")
            if number is not None and (isinstance(number, bool)
                                       or not isinstance(number, (int, float))):
                raise ShapeError(f"number {shown_value(number)}")
            if a["non_finite"] not in _NON_FINITE or not all(
                    isinstance(a[f], str) for f in ("severity", "refused")):
                raise ShapeError(f"an answer of the wrong shape: {shown_value(a)}")
            readings.append(ThresholdReading(
                key=key, text=text,
                number=None if number is None else float(number),
                non_finite=_NON_FINITE[a["non_finite"]],
                severity=a["severity"], refused=a["refused"]))
    except (ValueError, TypeError, KeyError) as e:  # UnicodeDecodeError is a ValueError
        _fault(what, "bad_output")
        raise ParseTreeError(f"da-guard {what} wrote no answer this tool can read ({error_text(e)}); "
                             "nothing of it is used") from e
    return readings


# ── path-encoded ConfigMap (#4266, ADR-207) ──────────────────────────
#
# A ConfigMap is flat, so the deployment assemblies put each conf.d file
# under a key that encodes its path (`fin/us/_defaults.yaml` ->
# `fin..us.._defaults.yaml`) and add the marker key; the exporter decodes the
# mount back into a tree (-config-decode-dir). Both directions are Go's
# (pkg/confdmount) — this module keeps no copy of the rules.

#: `da-guard confd-encode`: a JSON array of conf.d-relative paths on stdin.
CONFD_ENCODE = "confd-encode"
#: `da-guard confd-decode`: a mounted ConfigMap into a real tree.
CONFD_DECODE = "confd-decode"

#: The marker key a path-encoded ConfigMap carries (pkg/confdmount.MarkerKey).
#: Only its PRESENCE is read here (`is_encoded_mount`); every rule about keys
#: is da-guard's.
CONFD_MARKER_KEY = ".da-confd-encoding"


@dataclass(frozen=True)
class ConfdKeys:
    """`da-guard confd-encode`'s answer for one ConfigMap's files: `keys`
    (path -> key) when the set encodes, else `problems` (each a sentence
    naming the path), never both. `marker` / `marker_value` are the key and
    content the ConfigMap must carry beside them."""

    keys: "Mapping[str, str]"
    problems: "tuple[str, ...]"
    marker: str
    marker_value: str


def confd_encode(paths: "Iterable[str]", binary: Optional[str] = None,
                 timeout: Optional[float] = None) -> ConfdKeys:
    """The ConfigMap keys of *paths* (conf.d-relative, `/`-separated): one
    `da-guard confd-encode` run. Raises as `run` does (`BinaryMissing`,
    `NotThisDocument` for a da-guard older than this tool) and ParseTreeError
    for an answer it cannot read."""
    paths = list(dict.fromkeys(paths))
    what = CONFD_ENCODE
    try:
        raw = json.dumps(paths, ensure_ascii=False).encode("utf-8")
    except (TypeError, UnicodeEncodeError) as e:
        raise ParseTreeError(f"da-guard {what}: a path JSON cannot carry ({error_text(e)})") from None
    out = _run_stdout([CONFD_ENCODE], binary, timeout, stdin=raw, what=what,
                      accept=frozenset({0, 1}))
    try:
        doc = json.loads(out.decode("utf-8"))
        keys, problems = doc["keys"], doc["problems"]
        if not isinstance(keys, dict) or not isinstance(problems, list) \
                or not isinstance(doc["marker"], str) or not isinstance(doc["marker_value"], str):
            raise ShapeError(f"not a confd-encode document: {shown_value(doc)}")
        lines = []
        for p in problems:
            if not isinstance(p, dict) or not isinstance(p.get("reason"), str):
                raise ShapeError(f"a problem of the wrong shape: {shown_value(p)}")
            lines.append((f"'{shown_file(p['path'])}': " if p.get("path") else
                          f"key '{shown_key(p.get('key', ''))}': ") + p["reason"])
        if (bool(lines) == bool(keys) and paths) or (not lines and set(keys) != set(paths)):
            raise ShapeError(f"keys for {sorted(keys)} and {len(lines)} problem(s), asked {len(paths)} path(s)")
    except (ValueError, TypeError, KeyError) as e:  # UnicodeDecodeError is a ValueError
        _fault(what, "bad_output")
        raise ParseTreeError(f"da-guard {what} wrote no answer this tool can read ({error_text(e)}); "
                             "nothing of it is used") from e
    return ConfdKeys(MappingProxyType(dict(keys)), tuple(lines), doc["marker"], doc["marker_value"])


CONFD_SPLIT = "confd-split"


def confd_split(config_dir: "Path | str", out_dir: "Path | str", namespace: str,
                binary: Optional[str] = None, timeout: Optional[float] = None,
                *, rules: str = "configmap") -> list[str]:
    """Write *config_dir* as ADR-207's ConfigMap shards into *out_dir*
    (`configmaps.yaml`, `values.yaml`) and the rules of its custom alerts
    (`custom-alert-rules.yaml`, #5097; *rules* `none`: not that file): one
    `da-guard confd-split` run. Returns the lines it said on the way, e.g. a
    custom alert the exporter rejects, which has no rule.
    Raises as `run` does (`BinaryMissing`, `NotThisDocument` for a da-guard
    older than this tool, `TreeRefused` for a tree it cannot read whole) and
    `InputRefused` when the tree cannot ship (exit 1, da-guard's reasons in
    its `reasons`)."""
    said: list[str] = []
    _run_stdout([CONFD_SPLIT, "--config-dir", str(config_dir), "--out-dir", str(out_dir),
                 "--namespace", namespace, "--custom-alert-rules", rules],
                binary, timeout, what=CONFD_SPLIT, accept=frozenset({0, 1}), said=said)
    return said


def render_out_dir(render_config: "Path | str", binary: Optional[str] = None,
                   timeout: Optional[float] = None) -> str:
    """#4570: where `confd-split --render-config` writes the split, as
    da-guard answers it (`--print out_dir`: its fixed `renderOutDirRel` beside
    the file, joined as a path the caller can open) — never a copy of that
    convention here. Raises as `run` does; a render config da-guard refuses
    (a key too many, a name that is no object name, …) is its exit 2,
    `TreeRefused`, with da-guard's reason in the message."""
    raw = _run_stdout([CONFD_SPLIT, "--render-config", str(render_config), "--print", "out_dir"],
                      binary, timeout, what=CONFD_SPLIT)
    try:
        out = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        _fault(CONFD_SPLIT, "bad_output")
        raise ParseTreeError(f"da-guard {CONFD_SPLIT} --print out_dir printed no path "
                             f"this tool can read ({error_text(e)})") from e
    path = out[:-1] if out.endswith("\n") else out
    if not path or "\n" in path:
        _fault(CONFD_SPLIT, "bad_output")
        raise ParseTreeError(f"da-guard {CONFD_SPLIT} --print out_dir printed no single path")
    return path


def confd_split_render(config_dir: "Path | str", render_config: "Path | str",
                       binary: Optional[str] = None, timeout: Optional[float] = None) -> list[str]:
    """#4570: `confd_split` with the namespace, the name prefix and the
    out-dir taken from *render_config* (`--render-config`), as the
    repository's pre-commit hook and CI check run it. Returns and raises as
    `confd_split` does (`InputRefused`: the tree cannot ship)."""
    said: list[str] = []
    _run_stdout([CONFD_SPLIT, "--config-dir", str(config_dir), "--render-config", str(render_config)],
                binary, timeout, what=CONFD_SPLIT, accept=frozenset({0, 1}), said=said)
    return said


def is_encoded_mount(config_dir: "Path | str") -> bool:
    """Does *config_dir* carry the path-encoding marker key — a mounted
    path-encoded ConfigMap rather than a conf.d tree? (A symlink counts: the
    kubelet projects every key as one.)"""
    return os.path.lexists(os.path.join(os.fspath(config_dir), CONFD_MARKER_KEY))


def confd_decode(mount: "Path | str", into: "Path | str", binary: Optional[str] = None,
                 timeout: Optional[float] = None) -> "list[str]":
    """Write the ConfigMap mounted at *mount* into the directory *into* as a
    real conf.d tree (`da-guard confd-decode`; *into* empty or made by it)
    and return the paths it holds. Raises `TreeRefused` when a key breaks the
    encoding or the mount cannot be read (da-guard's message names it), as
    `run` otherwise."""
    what = CONFD_DECODE
    out = _run_stdout([CONFD_DECODE, "--from", os.fspath(mount), "--into", os.fspath(into)],
                      binary, timeout, what=what)
    try:
        doc = json.loads(out.decode("utf-8"))
        files = doc["files"]
        if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
            raise ShapeError(f"files {shown_value(files)}")
    except (ValueError, TypeError, KeyError) as e:
        _fault(what, "bad_output")
        raise ParseTreeError(f"da-guard {what} wrote no answer this tool can read ({error_text(e)}); "
                             "nothing of it is used") from e
    return files
