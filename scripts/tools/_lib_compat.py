"""Cross-platform compatibility helpers for Dynamic Alerting CLI tools.

Stdlib-only by design: this module is imported by tools that otherwise have
zero third-party dependencies (e.g. state_reconcile, rule_pack_diff), so we
must NOT pull in yaml / requests / etc. transitively. If a helper would
need a third-party dep, it belongs in _lib_io / _lib_validation / etc.,
not here.

Module history:
  - Introduced 2026-05-12 alongside #432 to consolidate the
    `_try_utf8_stdout()` helper that had been duplicated across four tools
    (state_reconcile, rule_pack_diff, silencer_drift_check,
    analyze_bench_history) after each was found to crash on legacy Windows
    console codecs (cp950 / cp936 / cp1252) when rendering Unicode
    characters (✓ ⚠️ ➕ ≤ → etc.) to stdout. PR comment trail on #422
    (round-2 self-review) → #424 (round-2) → #431 (round-2) → #67 hands-on
    discovered the bug class one-at-a-time; once #67 surfaced the 4th
    instance the duplication-cost crossed into refactor territory.
"""
from __future__ import annotations

import io
import os
import re
import sys


def try_utf8_stdout() -> None:
    """Best-effort: reconfigure stdout to UTF-8 with replacement errors.

    Why this exists:
        CLI tools in this repo emit Unicode characters (emoji ✓ ⚠️ ➕,
        math symbols ≤, arrows →) in their stdout. Modern terminals
        (UTF-8 Linux, macOS, Windows Terminal, Docker Alpine bundle)
        handle these natively; legacy Windows consoles default to
        cp950 (zh-TW) / cp936 (zh-CN) / cp1252 (Western) which CAN'T
        encode most emoji — Python raises UnicodeEncodeError mid-print,
        killing the tool.

    What this does:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        - encoding="utf-8": stdout bytes are now valid UTF-8 regardless
          of terminal locale
        - errors="replace": any character the codec still can't represent
          gets substituted with "?" rather than crashing
        Legacy terminal then interprets UTF-8 bytes as its local codec,
        producing garbled-but-non-fatal output. Modern terminal renders
        emoji correctly. Output piped to a file is clean UTF-8 either way.

    Why best-effort (the try/except):
        - Python <3.7 lacks sys.stdout.reconfigure (AttributeError)
        - pytest's capsys / custom stdout wrappers don't support reconfigure
          (AttributeError or OSError depending on wrapper)
        - In all those cases, fall through silently — output may degrade
          but the tool keeps running. The original encoding crash is the
          worst possible UX; anything else is an improvement.

    Why stdout only (not stderr):
        Python's default stderr already uses errors="backslashreplace" so
        stderr writes never crash — they just show "\\u2713" instead of "✓".
        That's cosmetic, not fatal, so we don't reconfigure it.

    Call site:
        Add `try_utf8_stdout()` as the first line of `main()`. Idempotent —
        safe to call multiple times.

    Scope note (post-PR #432 audit):
        Currently called from four tools (state_reconcile, rule_pack_diff,
        silencer_drift_check, analyze_bench_history) that ship in v2.8.0.
        A grep for `print.*[✓⚠➕→]` reveals 20+ additional ops/ and dx/
        tools that ALSO emit emoji to stdout and would crash on the same
        legacy Windows codecs. They were NOT migrated in PR #432 because
        the existing user base hasn't filed bug reports — those tools are
        most often invoked inside the Docker image (Alpine UTF-8) or
        modern Windows Terminal (UTF-8), where the crash doesn't trigger.
        Apply this helper proactively when next touching one of those
        tools; don't sweep all 20+ in a single PR (high diff cost,
        low immediate user impact).

    sys.path side-effect note:
        Tools importing this helper use the standard sys.path insert
        pattern (see lint_custom_rules.py et al.). This pollutes the
        importer's sys.path globally and is technically a side-effect
        at module import time. Verified via the 137-test suite (state-
        reconcile + rule-pack-diff + silencer-drift-check) that this
        doesn't break pytest, since conftest.py manages test sys.path
        independently. Live with it; cleaner alternatives (e.g.
        package-relative imports) would require restructuring scripts/
        tools/ into proper Python packages — out of scope.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        # Older Python, non-stream stdout, or pytest capture wrapper.
        # Output may degrade but won't crash. Defensive fallthrough.
        pass


def harden_stdout_errors() -> None:
    """Best-effort: make stdout degrade (not crash) on unencodable chars.

    Why this exists (Wave 7, da-tools ROI round 4):
        `try_utf8_stdout()` above is called as the first line of `main()`,
        but argparse's `--help` prints (and exits) inside
        `parser.parse_args()` — i.e. BEFORE any main()-body call runs.
        On a zh-TW Windows console (cp950) a help text containing e.g.
        '≥' (U+2265) therefore crashed with UnicodeEncodeError and a
        non-zero exit, breaking the "--help always exits 0" contract on
        the exact consoles our customer base uses. The only spot that
        is guaranteed to run before parse_args() is module import — so
        this helper is invoked at import time of the shared root libs
        (_lib_compat itself, plus _lib_exitcodes / _lib_python /
        _lib_godispatch chain-import it). Every ops tool imports at
        least one of those four at module level (gate:
        tests/shared/test_console_encoding_resilience.py).

    What this does (and deliberately does NOT do):
        sys.stdout.reconfigure(errors="backslashreplace")
        - errors only, encoding UNTOUCHED: the console's native codec
          (cp950 / cp936 / cp1252 / utf-8) keeps rendering everything it
          CAN encode — Traditional Chinese help stays readable on cp950
          — and only the rare unencodable char degrades to '\\uXXXX'.
          (Contrast try_utf8_stdout(), which forces UTF-8 bytes: right
          for tools that opted in, but as an import-time default it
          would mojibake ALL Chinese text on legacy consoles.)
        - "backslashreplace" over "replace": info-preserving ('\\u2265'
          instead of '?') and matches Python's own stderr default.
          JSON-safety note: for BMP chars U+0100–U+FFFF the artifact is
          '\\uXXXX', which is itself a valid JSON escape — so the common
          case (this repo's status symbols ✓ ⚠ ➕ → ≥ ≤ are all BMP)
          keeps non-ensure_ascii --json output parseable on a legacy
          console. Latin-1 (U+0080–U+00FF → '\\xXX') and astral
          (→ '\\UXXXXXXXX') artifacts are NOT valid JSON; those --json
          outputs would need `| jq` to fail rather than parse a garbled
          char — still a strict improvement over the previous hard crash,
          just not silently-correct. (This window is invisible to the
          #1112 --json gate, which runs under utf-8 where this hook is a
          no-op.)
        - On UTF-8 stdout this is a byte-for-byte no-op (UTF-8 encodes
          everything), so CI / modern terminals / piped-to-file output
          are unchanged.

    Interaction with try_utf8_stdout():
        Independent and compatible. Tools that call try_utf8_stdout()
        in main() still get their historical UTF-8-forced stdout; this
        hook only covers the import→parse_args window and tools that
        never adopted the main() call.

    Why best-effort (the try/except):
        Guards genuinely non-reconfigurable stdout: Python <3.7 (no
        .reconfigure), plain StringIO stand-ins, or detached streams.
        NOTE — modern pytest capture (CaptureIO / fd-capture TextIOWrapper)
        DOES support .reconfigure(); under pytest this call succeeds and
        flips the capture stream's error mode. Verified harmless: capsys is
        function-scoped (no cross-test bleed) and encoding-sensitive tests
        use their own monkeypatched fake streams — the full suite passes
        with this side effect live. Idempotent: _lib_compat's module body
        runs once per process (sys.modules cache) however many carriers
        chain-import it, and reconfigure() is itself idempotent.
    """
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
    except (AttributeError, OSError):
        # Non-reconfigurable stdout (pytest capture, StringIO, old
        # Python). Defensive fallthrough — worst case is the historical
        # behavior, never worse.
        pass


# Import-time side effect (intentional; see harden_stdout_errors docstring):
# hardening must land before argparse.parse_args() can print --help, and
# module import of a shared root lib is the only guaranteed pre-parse hook.
harden_stdout_errors()


# ── GitHub Actions workflow commands (#4626) ──
#
# The one place a tool prints a `::error::`-style line. The runner parses a
# line on stdout AND stderr as a command when, after leading white space, it
# starts with `::`; its message runs to the end of the line, and a property
# ends at `,` or at the `::` before the message. So a message or a property
# value built from data (a file's line, a peer's answer) has to be escaped as
# the runner unescapes it (actions/runner ActionCommand.cs,
# `_escapeDataMappings` / `_escapePropertyMappings`), or a newline in it
# starts a second, forged command. Gate: tests/shared/test_workflow_command.py
# refuses a command literal anywhere else.

#: The commands a tool may send. Deliberately not the runner's whole list:
#: none of the tools sets outputs, env, paths or masks, or stops commands.
WORKFLOW_COMMANDS = frozenset({"error", "warning", "notice"})

_PROPERTY_NAME_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _escape_command_data(value: str) -> str:
    # `%` first, so an escape is not escaped again.
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_command_property(value: str) -> str:
    return _escape_command_data(value).replace(":", "%3A").replace(",", "%2C")


def format_workflow_command(command: str, message: object = "", **properties: object) -> str:
    """One workflow-command line, without its newline: ``::command
    name=value,...::message``, every property value and the message escaped
    as the runner unescapes them. A property given None is left out.
    ValueError on a command outside :data:`WORKFLOW_COMMANDS` or a property
    name that is not letters only (the runner reads a name up to `=`)."""
    if command not in WORKFLOW_COMMANDS:
        raise ValueError(f"not a workflow command a tool may send: {command!r}")
    parts = []
    for name, value in properties.items():
        if not name or not set(name) <= _PROPERTY_NAME_CHARS:
            raise ValueError(f"not a workflow-command property name: {name!r}")
        if value is not None:
            parts.append(f"{name}={_escape_command_property(str(value))}")
    head = f"::{command} {','.join(parts)}" if parts else f"::{command}"
    return f"{head}::{_escape_command_data(str(message))}"


def workflow_command(command: str, message: object = "", *, file=None,
                     **properties: object) -> None:
    """Print :func:`format_workflow_command`'s line to ``file`` (default
    ``sys.stdout``, looked up at call time). It is a command in a GitHub
    Actions log and a plain line anywhere else, as a literal one was."""
    line = format_workflow_command(command, message, **properties)
    stream = sys.stdout if file is None else file
    write_command = getattr(stream, "_da_write_command", None)
    if write_command is not None:
        write_command(line)  # the one write the output filter lets through
    else:
        print(line, file=stream)


# ── The output filter (#4626) ──
#
# What a tool prints may carry a peer's bytes: a Prometheus error, a registry
# answer, kubectl's stderr, a label value. This is the ONE place they are made
# printable, for every write to stdout and stderr, instead of at each of the
# ~150 places that print them:
#
#   * C0 controls but TAB and LF, DEL and C1 (U+0080–U+009F) print as `?`:
#     no escape sequence reaches the terminal (title, clear screen, cursor),
#     and no CR rewrites a line. The tools print no colour and no CR progress
#     line of their own.
#   * Under GitHub Actions (GITHUB_ACTIONS=true), a line that would be read
#     as a workflow command is not one: U+200B goes before a `:` that opens a
#     line (after the white space the runner's TrimStart drops, which is
#     Unicode's, as str.isspace), and between `##` and `[` (the legacy form,
#     read anywhere in a line). U+200B is not white space to either.
#     workflow_command() is the one way past it.
#
# It works on text, not bytes: a UTF-8 continuation byte may be 0x80–0x9F, a
# buffered write cuts anywhere, and a legacy console encodes U+009B as one
# byte. Its state (at line start, the last two characters) runs across
# writes, so `:` and `:` written apart are still seen. Installed at import
# (below), by the same carrier libs as harden_stdout_errors; a write that goes
# past the text layer takes it through write_output_bytes().
#
# A document a program reads is never rewritten: the --json document escapes
# what this would act on as JSON escapes it (_lib_exitcodes.encode_json), so
# the filter finds nothing in it; a TSV a script reads goes out unfiltered by
# write_document_bytes(), its writer refusing what it cannot carry.
# Gate: tests/shared/test_output_filter.py.

_ZWSP = "\u200b"
_UNPRINTABLE = {c: "?" for c in (*range(0x20), *range(0x7f, 0xa0)) if c not in (0x09, 0x0a)}


class _OutputState:
    __slots__ = ("line_start", "tail", "github_actions")

    def __init__(self) -> None:
        self.line_start = True  # nothing but white space since the last LF
        self.tail = ""          # the last two characters written
        self.github_actions = os.environ.get("GITHUB_ACTIONS") == "true"


#: A `:` that may open a line (after white space); a write of JSON has many
#: `:`, none of them there.
_LINE_START_COLON = re.compile(r"(?:^|\n)[^\S\n]*:")


def _filter_output(text: str, state: _OutputState) -> str:
    text = text.translate(_UNPRINTABLE)
    if not state.github_actions:
        return text
    if ("##[" not in state.tail + text  # nothing to neutralize: no scan
            and not _LINE_START_COLON.search(text)):
        lf = text.rfind("\n")
        rest = text[lf + 1:]
        state.line_start = (lf >= 0 or state.line_start) and (not rest or rest.isspace())
        state.tail = (state.tail + text)[-2:]
        return text
    out = []
    line_start, tail = state.line_start, state.tail
    for ch in text:
        if (ch == ":" and line_start) or (ch == "[" and tail == "##"):
            out.append(_ZWSP)
        out.append(ch)
        if ch == "\n":
            line_start = True
        elif not ch.isspace():
            line_start = False
        tail = (tail + ch)[-2:]
    state.line_start, state.tail = line_start, tail
    return "".join(out)


class FilteredTextIO(io.TextIOWrapper):
    """``sys.stdout`` / ``sys.stderr`` once the filter is installed: the
    interpreter's own text stream, re-made over the same buffer with the same
    settings, whose writes go through :func:`_filter_output`."""

    #: Recognised by this marker, not by class: a second copy of this module
    #: (loaded by path) must see the first one's stream and leave it.
    _da_filtered = True

    def __init__(self, buffer, *args, state: "_OutputState | None" = None, **kwargs) -> None:
        super().__init__(buffer, *args, **kwargs)
        self._da_state = state if state is not None else _OutputState()

    def write(self, s):  # noqa: D102  (TextIOWrapper.write, filtered)
        if not isinstance(s, str):
            return super().write(s)  # its own TypeError
        super().write(_filter_output(s, self._da_state))
        return len(s)

    def _da_filter(self, text: str) -> str:
        """``text`` as a write would put it, for a caller that encodes past
        the text layer itself (_lib_exitcodes._write_document)."""
        return _filter_output(text, self._da_state)

    def _da_refilter(self, buffer) -> "FilteredTextIO":
        """This stream re-made over ``buffer`` (see :func:`refilter`)."""
        return refilter(self, buffer)

    def _da_write_command(self, line: str) -> None:
        """A workflow_command() line: unprintables still `?`, not neutralized,
        on a line of its own (a command mid-line is no command)."""
        state = self._da_state
        text = line.translate(_UNPRINTABLE) + "\n"
        if not state.line_start:
            text = "\n" + text
        super().write(text)
        state.line_start, state.tail = True, text[-2:]


def refilter(stream, buffer, *, newline: "str | None" = "\n"):
    """A :class:`FilteredTextIO` over ``buffer`` set as ``stream`` is, carrying
    its filter state (``stream`` filtered or a plain TextIOWrapper). For
    _lib_exitcodes' lossy stderr, which re-makes the text layer over a new
    raw stream (LF, as sanitize_std_fds' own streams), and for
    :func:`install_output_filter` (``newline`` as the interpreter's own)."""
    new = FilteredTextIO(
        buffer, encoding=stream.encoding, errors=stream.errors, newline=newline,
        line_buffering=stream.line_buffering, write_through=stream.write_through,
        state=getattr(stream, "_da_state", None))
    new.mode = "w"  # as the interpreter's own (create_stdio)
    return new


#: The interpreter's own streams, replaced: kept alive so their finalizers do
#: not close the buffers the filtered ones write through.
_REPLACED_STREAMS: list = []

#: The interpreter's own stdout/stderr translate LF to CRLF on Windows, and
#: nothing elsewhere (CPython create_stdio); a TextIOWrapper does not say.
_INTERPRETER_NEWLINE = None if sys.platform == "win32" else "\n"


def install_output_filter() -> None:
    """Re-make the interpreter's own ``sys.stdout`` and ``sys.stderr`` (and
    their ``sys.__stdout__`` / ``sys.__stderr__``) as :class:`FilteredTextIO`.
    A stream a harness or a caller rebound (pytest's capture, a StringIO), one
    already filtered, or one that cannot be flushed is left as it is.
    Idempotent."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if (stream is None or type(stream) is not io.TextIOWrapper
                or stream is not getattr(sys, f"__{name}__")):
            continue
        try:
            stream.flush()
            buffer = stream.buffer
        except (OSError, ValueError, AttributeError):
            continue
        new = refilter(stream, buffer, newline=_INTERPRETER_NEWLINE)
        _REPLACED_STREAMS.append(stream)
        setattr(sys, name, new)
        setattr(sys, f"__{name}__", new)


def write_output_bytes(data: bytes, *, stream=None, encoding: str = "utf-8") -> None:
    """Write ``data`` to ``stream``'s buffer (default ``sys.stdout``), as a
    tool that must not re-encode does (bytes it read with surrogateescape,
    another process's output), through the same filter: decoded as
    ``encoding`` with surrogateescape, filtered, encoded back the same way.
    UTF-8 by default, whatever the stream's: the bytes are someone else's,
    and UTF-8 with surrogateescape gives back every byte it took (a legacy
    code page does not: cp950 maps two byte pairs to one character). On a
    stream that is not filtered, written as it is."""
    stream = sys.stdout if stream is None else stream
    state = getattr(stream, "_da_state", None)
    if state is not None:
        stream.flush()
        codec = encoding
        data = _filter_output(data.decode(codec, "surrogateescape"), state).encode(
            codec, "surrogateescape")
    stream.buffer.write(data)
    stream.buffer.flush()


def write_document_bytes(data: bytes, *, stream=None) -> None:
    """Write ``data`` to ``stream``'s buffer (default ``sys.stdout``)
    unfiltered: a document a program reads, which the filter must not
    rewrite (a scope path with `##[` in it would name another directory).
    Its writer refuses what the document cannot carry. The callers are
    listed in tests/shared/test_output_filter.py."""
    stream = sys.stdout if stream is None else stream
    stream.flush()
    stream.buffer.write(data)
    stream.buffer.flush()


#: How much of a child's output one read takes.
_RELAY_CHUNK = 65536


class RelayOutputError(OSError):
    """Writing a child's output (:func:`relay_child`) failed: this
    process's stdout or stderr, not the child. Same errno as the failure,
    so _lib_exitcodes' stdout contract reads it as any other write's."""


def _relay(pipe, stream, failed: list) -> None:
    """Copy *pipe* to *stream* through the filter until EOF. Decoded
    incrementally: a character cut between two reads is held for the next,
    so its bytes are judged together (two halves of U+009B would each pass
    as an undecodable byte and meet again on the terminal). A write that
    fails is kept in *failed* and the pipe closed: the child's next write
    there fails as it would have on the stream it once inherited (``| head``
    gone: EPIPE), instead of the child running on into a pipe nobody reads.
    The caller raises it once the child is gone."""
    import codecs
    decoder = codecs.getincrementaldecoder("utf-8")("surrogateescape")
    state = getattr(stream, "_da_state", None) or _OutputState()
    with pipe:
        while True:
            data = os.read(pipe.fileno(), _RELAY_CHUNK)
            text = decoder.decode(data, final=not data)
            if text and stream is not None:
                try:
                    stream.flush()
                    stream.buffer.write(
                        _filter_output(text, state).encode("utf-8", "surrogateescape"))
                    stream.buffer.flush()
                except (OSError, ValueError) as exc:
                    failed.append(exc)
                    return
            if not data:
                return


def relay_child(cmd) -> int:
    """Run *cmd* the way a tool hands the terminal to a child (its output
    shown as it comes), with that output through the same filter as the
    tool's own: the child's stdout and stderr are read through pipes and
    written to ``sys.stdout`` / ``sys.stderr``. A child that inherits fd 1
    and 2 instead writes past the filter: a file name or a tenant key the
    child prints reaches the terminal raw (#4626). Gate:
    tests/shared/test_std_fds_stay_filtered.py.

    Returns the child's exit status (``subprocess.run``'s: negative for a
    signal). The child does not see a terminal on fd 1 and 2, and its two
    streams are no longer ordered against each other. Ctrl-C reaches it from
    the terminal as before; here, as ``subprocess.run`` does, it is given a
    moment, then killed, and the KeyboardInterrupt raised. Raises what
    starting it raises, and :class:`RelayOutputError` for the first failed
    write of its output, once it has ended.

    Returns once both pipes reach EOF: a process the child leaves behind
    holding them (``cmd &``) keeps the call waiting until it exits too. The
    binaries it runs (da-guard, da-parser) start no process."""
    import subprocess
    import threading
    # Bytes, decoded by _relay (incrementally, UTF-8 with surrogateescape).
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # subprocess-timeout: ignore
    failed: list = []
    relays = [threading.Thread(target=_relay, args=(pipe, stream, failed), daemon=True)
              for pipe, stream in ((proc.stdout, sys.stdout), (proc.stderr, sys.stderr))]
    for relay in relays:
        relay.start()
    try:
        returncode = proc.wait()
    except KeyboardInterrupt:
        try:
            proc.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        raise
    finally:
        for relay in relays:
            relay.join()
    if failed:
        exc = failed[0]
        raise RelayOutputError(getattr(exc, "errno", None) or 0,
                               getattr(exc, "strerror", None) or str(exc)) from exc
    return returncode


install_output_filter()


# ── Locating this tree's root from a shipped tool ──
#
# ⛔ Shipped tools must not locate repo content by counting directory levels:
# the image flattens every tool into one directory (`/opt/da-tools/`, three
# ancestors) while a checkout has eight or nine, so a level count is right in
# exactly one of the two layouts (#1494).
#
# ⛔ Nor by "the nearest ancestor holding a project marker" (#2845, after
# #1533 §2). A tree whose own root carries no marker — a vendored or rsync'd
# copy, a `scripts/` dropped into another repo — then took the ENCLOSING
# project's files as its own. Measured: with an outer repo holding a plausible
# but different `tenant-config.schema.json`, `validate-config` and
# `generate-routes --validate` passed an invalid webhook URL with rc 0. The
# root is found by structure instead; see `find_project_root`.
#
# These markers remain only as a test-isolation guard (a staging dir must not
# sit inside any project tree). A dev tool reads its own tree through
# `require_project_root`, or `require_git_project_root` when it also runs git
# there (#2852); taking "the nearest `.git` above me" as the root is held off
# by tests/shared/test_no_nearest_git_root.py.
PROJECT_ROOT_MARKERS = (".git", "Makefile", "pyproject.toml")


def find_project_root(start) -> "Path | None":
    """The root of the tree whose ``scripts/tools/`` contains *start*.

    *start* is a shipped module's directory. Its tree's root is the directory
    holding the ``scripts/tools`` it sits in — the innermost one, so a copy
    nested inside another checkout resolves to the copy. That holds in a
    clone, a git worktree, a ``git archive`` tarball and a vendored copy
    alike, marker or not, and it never reaches an enclosing project.

    Returns None when *start* is not under a ``scripts/tools`` — the da-tools
    image (``/opt/da-tools/``), which carries no repo tree. Callers must treat
    None as "there is no repo here", never as a path to join onto.
    """
    from pathlib import Path

    here = Path(start).resolve()
    for base in (here, *here.parents):
        if base.name == "tools" and base.parent.name == "scripts":
            return base.parent.parent
    return None


# The shape of a release version: `X.Y.Z` with an optional pre-release suffix
# (`2.10.0-rc.1`). ⛔ THE one copy. `bump_docs.py` imports it as `_SEMVER` for
# every rule it rewrites at release, and `read_shipped_da_tools_version` below
# validates VERSION with it, so the version a release writes and the version a
# shipped tool accepts cannot be two different grammars (#2900). It lives here
# rather than in bump_docs because this module ships in the da-tools image and
# bump_docs does not.
SEMVER_PATTERN = r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9._-]+)?"


def read_shipped_da_tools_version(start, problems=None) -> "str | None":
    """The da-tools release the module in *start* ships in, or None.

    *start* is a shipped module's directory. The image's flat layout puts
    ``VERSION`` beside every tool (``/opt/da-tools``); a repo tree keeps it at
    ``components/da-tools/app/VERSION`` under ``find_project_root(start)``.
    Only a value matching ``SEMVER_PATTERN`` counts — the shape `bump_docs.py
    --tools` writes and `release.yaml` holds equal to the ``tools/v*`` tag — so
    a blank, garbled or decoy file reads as None, never as a version.

    *problems*, when a list, receives one ``(path, text)`` per VERSION file
    that EXISTS but does not hold a valid version, so a caller can tell "there
    is no VERSION" from "VERSION says something that is not a version" — two
    different fixes. Callers decide what None means; a generator that writes
    the value into a file must refuse rather than guess (#2900).
    """
    import os
    import re

    cands = [os.path.join(str(start), "VERSION")]
    root = find_project_root(start)  # None inside the image
    if root is not None:
        cands.append(os.path.join(str(root), "components", "da-tools", "app",
                                  "VERSION"))
    for cand in cands:
        try:
            with open(cand, encoding="utf-8") as fh:
                text = fh.read().strip()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            if problems is not None:
                problems.append((cand, "<unreadable>"))
            continue
        if re.fullmatch(SEMVER_PATTERN, text):
            return text
        if problems is not None:
            problems.append((cand, text))
    return None


def require_project_root(start) -> "Path":
    """``find_project_root`` for a dev tool that only runs from a repo tree.

    Such a tool always sits under ``scripts/tools``, so None means it was
    copied out of any tree: print why and exit 2 (``_lib_exitcodes``'
    EXIT_CALLER_ERROR, as a literal because this module imports no other
    ``_lib_*``) instead of reading an enclosing project's files (#2852).
    """
    root = find_project_root(start)
    if root is None:
        print(f"ERROR: {start} is not inside a scripts/tools tree, so there "
              f"is no repo to read", file=sys.stderr)
        raise SystemExit(2)
    return root


def require_git_project_root(start) -> "Path":
    """``require_project_root`` for a dev tool that also runs git on its tree.

    The structural root (``require_project_root``) says which tree the tool
    sits in; it says nothing about which repository a ``git ls-files`` /
    ``git log`` run there reads. Two things can make git answer for another
    repository, and both are refused here (#2852):

    1. The tree is not the root of a work tree of its own — a copy vendored
       into another repository has no ``.git``, so git walks up and answers
       for the ENCLOSING one. So git is asked where the work tree containing
       the root begins (``rev-parse --show-toplevel``), and that must BE the
       root. git's repo-local environment variables (the names come from
       ``git rev-parse --local-env-vars``, as in ``ops/_gsvc_child.py``) are
       dropped for that question: with ``GIT_DIR`` set, ``--show-toplevel``
       reports the ``-C`` directory itself, whatever it is.
    2. The caller's environment points git elsewhere. The tool's own git
       runs inherit that environment — deliberately: inside this repo's own
       ``git commit -a`` hook, ``GIT_INDEX_FILE`` names ``index.lock``, and
       only it holds what is being committed. So an inherited ``GIT_DIR``
       must be this tree's git dir (``rev-parse --absolute-git-dir``), an
       inherited ``GIT_INDEX_FILE`` must sit in that git dir, and an
       inherited ``GIT_WORK_TREE`` must be the root. A hook of an OUTER
       repository exports its own, and would have every later git read it.

    Kept from the dropped list: the ``GIT_CONFIG*`` carriers (``GIT_CONFIG``,
    ``GIT_CONFIG_PARAMETERS``, ``GIT_CONFIG_COUNT`` / ``_KEY_n`` /
    ``_VALUE_n``). They carry configuration, not where the repository is, and
    they are how ``safe.directory`` reaches git for a clone owned by another
    user; without them that clone is "dubious ownership".

    Paths are compared with ``os.path.samefile`` (the same file on disk), not
    as realpath strings, which differ on case-folding filesystems and 8.3
    names while naming one directory. A relative inherited path is read
    against the root, where the tools' own git resolves it (``-C <root>`` /
    ``cwd=<root>``); a path is never normalized first, so ``..`` after a
    symlink resolves on disk as git opens it; a gitfile ``GIT_DIR`` (a
    linked worktree's ``.git``) is compared by the directory it points at.

    Any refusal — another root, a foreign inherited variable, git missing or
    failing or not listing its variables — prints one line naming the
    structural root and what git or the variable said, and exits 2
    (``_lib_exitcodes``' EXIT_CALLER_ERROR, a literal for the same reason as
    above).
    """
    import os
    import subprocess

    root = require_project_root(start)

    def _refuse(why: str):  # never returns: SystemExit(2)
        print(f"ERROR: {root} cannot be read as a git work tree of its own "
              f"({why}); this tool reads git ls-files / git log and would "
              f"otherwise read another repository (#2852)", file=sys.stderr)
        raise SystemExit(2)

    def _git(*args: str, env=None):
        try:
            return subprocess.run(["git", *args], cwd=str(root), env=env,
                                  capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            _refuse(f"`git {' '.join(args)}` timed out")
        except OSError as exc:  # FileNotFoundError: no git; and the rest
            _refuse(f"cannot run git: {exc}")

    def _answer(proc, what: str) -> str:
        if proc.returncode != 0:
            detail = os.fsdecode(proc.stderr).strip().splitlines()
            _refuse(f"`git {what}`: "
                    f"{detail[0] if detail else f'exit {proc.returncode}'}")
        return os.fsdecode(proc.stdout).rstrip("\n")

    def _same(a: str, b, what: str) -> bool:
        try:
            return os.path.samefile(a, b)
        except OSError as exc:
            _refuse(f"{what} {a!r} cannot be compared: {exc}")

    names = _answer(_git("rev-parse", "--local-env-vars"),
                    "rev-parse --local-env-vars").split()
    if "GIT_DIR" not in names:
        # An empty or garbled list would keep every variable it failed to
        # name; fail closed rather than check with GIT_DIR still set.
        _refuse("`git rev-parse --local-env-vars` did not list GIT_DIR")
    env = {k: v for k, v in os.environ.items()
           if k not in names or k.startswith("GIT_CONFIG")}

    top = _answer(_git("-C", str(root), "rev-parse", "--show-toplevel", env=env),
                  "rev-parse --show-toplevel")
    if not _same(top, root, "git's work tree root"):
        _refuse(f"git reports the work tree root {top}")

    git_dir = _answer(_git("-C", str(root), "rev-parse", "--absolute-git-dir",
                           env=env), "rev-parse --absolute-git-dir")
    inherited = (
        ("GIT_DIR", lambda p: p, git_dir, "is not this tree's git dir"),
        ("GIT_INDEX_FILE", os.path.dirname, git_dir,
         "is not inside this tree's git dir"),
        ("GIT_WORK_TREE", lambda p: p, str(root), "is not this tree's root"),
    )
    for var, where, expected, label in inherited:
        value = os.environ.get(var)
        if not value:
            continue
        # A relative value is taken against the root: the tools run their
        # git with `-C <root>` / `cwd=<root>`, where git resolves it. Never
        # normalized: `..` after a symlink must resolve on disk, as git
        # opens it, so samefile sees what git will see.
        path = value if os.path.isabs(value) else os.path.join(str(root), value)
        if var == "GIT_DIR" and os.path.isfile(path):
            # A gitfile (a linked worktree's `.git`) is a GIT_DIR git
            # accepts: compare the directory it points at.
            path = _answer(_git("rev-parse", "--resolve-git-dir", path, env=env),
                           f"rev-parse --resolve-git-dir {path}")
        if not _same(where(path) or ".", expected, f"inherited {var}"):
            _refuse(f"inherited {var}={value} {label} {expected}")
    return root
