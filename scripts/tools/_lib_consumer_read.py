"""A file outside conf.d, read the way its consumer reads it (ADR-203 §12, #3206).

The Python tools do not read these files with PyYAML: PyYAML's reading is
YAML 1.1 as PyYAML implements it, which is neither kubectl's nor
Alertmanager's. They ask the Go binary that runs the consumer's own reading:

* ``kubernetes_documents(path)`` — a Kubernetes manifest as kubectl reads
  it: ``da-crdecode`` (sigs.k8s.io/yaml, documents split as ``kubectl apply
  -f`` splits them). One entry per document kubectl would apply, in file
  order; an empty file has none. ``instance: 010`` is the number 8 here, as
  it is to kubectl. ⛔ Every entry is a Kubernetes object — a ``dict`` with
  a non-empty ``str`` ``kind``, never a list: a ``kind: List`` is replaced by
  its items, as kubectl applies them (#3426). A file with any other document,
  or an item kubectl would not apply, is refused, naming it, so a caller
  never skips one with an ``isinstance`` of its own.
* ``kubernetes_text_documents(text)`` — the same reading of text held in
  memory (a manifest ``kubectl ... -o yaml`` or ``helm template`` printed, a
  ConfigMap a tool assembled), handed over on standard input.
* ``kubernetes_documents_of(paths)`` / ``kubernetes_text_documents_each(texts)``
  — the same for several files / texts. da-crdecode reads one input per run,
  so these run one per input, a few at a time (``PARALLEL_RUNS``), and return
  them in the order given.
* ``any_yaml_documents(path)`` / ``any_yaml_text_documents(text)`` /
  ``any_yaml_documents_of(paths)`` / ``any_yaml_text_documents_each(texts)``
  — YAML that is NOT a manifest (a Helm values file, ``Chart.yaml``, a plain
  rule file, a ConfigMap data value) with the same conversion
  (``da-crdecode --any-shape``). Nothing about a document's shape is
  promised. The two groups are separate names, never one name with a flag:
  which reading a call is, is in its name.
* ``alertmanager_config(text)`` — an Alertmanager config as Alertmanager
  loads it: ``da-read alertmanager`` (Alertmanager's own ``config.Load``, at
  the amtool version the da-tools image ships), keeping only the keys the
  text writes. ``match: {tenant: 010}`` is the string ``"010"`` here, as it is
  to Alertmanager. Secrets are their values.
* ``prometheus_config(source)`` — a ``prometheus.yml`` as Prometheus loads it:
  ``da-read prometheus`` (Prometheus' own ``config.Load``, every service
  discovery registered, at the version the platform deploys), keeping only
  the keys the text writes. *source* is the text (``str`` / ``bytes``) or a
  path (``os.PathLike``).
* ``prometheus_rule_files(paths)`` — Prometheus rule files as Prometheus'
  rule manager loads them (``da-read prometheus-rules``: ``rulefmt.Parse``),
  one :class:`RuleFile` per path, in order, all from one run of the binary.
  When any file is refused it raises :class:`RuleFilesRefused` (which carries
  every file's result) — a caller cannot read the readable ones and miss the
  refused one by accident. A lint that reports each refused file by name asks
  ``prometheus_rule_file_results(paths)`` instead: it returns every result,
  and reading ``RuleFile.documents`` / ``.groups`` of a refused one raises
  :class:`RuleFileRefused`. ``require_read(results)`` turns a result list
  into ``prometheus_rule_files``' answer.
* ``prometheus_rule_text_results(texts)`` — rule files held as text
  (``(name, text)`` pairs; a ConfigMap's inner strings), all in one run:
  ``-`` can be given once, so the texts go to files in a private temporary
  directory (0700, removed before it returns) and come back under their
  names. ``manifest_rule_file_results(paths)`` is the two-layer reading built
  on it: each manifest the way kubectl reads it, then every ConfigMap
  ``data`` / ``binaryData`` value and every PrometheusRule ``spec`` by the
  rule loader (``RuleFile.manifest`` / ``.kind`` / ``.key`` say where it came
  from), for files known to be manifests.
* ``rule_files_in(paths)`` — ⛔ the one answer to "which rule files does each
  file hand to Prometheus" for a file that may be a manifest or a plain rule
  file (#3426): the manifest reading first, then the any-YAML reading, then
  the rule loader; a file none of them reads as either is refused, named —
  which files are read is the caller's declaration by path
  (``files_to_read`` with ``--exclude``, ``rule_pack_files``), never a
  judgement of a file's content. No tool classifies files from a reading
  of its own (``tests/shared/test_rule_file_classifier_is_one.py``).

Each raises :class:`ConsumerReadError` when the binary is missing, cannot
be run, does not finish, refuses the input (its reason is in
``stderr_lines``) or prints something that is not its JSON contract; a
refusal is the subclass :class:`InputRefused` (a lint names the file, a
missing binary it does not). Nothing here returns "empty" for "could not be
read".

Binaries: an explicit path (a tool's ``--da-crdecode-binary`` /
``--da-read-binary``), else ``$DA_CRDECODE_BINARY`` / ``$DA_READ_BINARY``,
else ``da-crdecode`` / ``da-read`` on ``$PATH`` (the da-tools image ships
both in /usr/local/bin). In this repo ``make da-crdecode-build`` /
``make da-read-build`` build them into ``.build/``.

Stdlib only.
"""
from __future__ import annotations

import base64
import binascii
import fnmatch
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Iterable, NamedTuple

import sys

# Loaded by file path too (scripts/ops tools, the vendored-tree harness): its
# one sibling import resolves from its own directory, as the other _lib
# modules' do.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from _lib_input import _list  # noqa: E402  ⛔ the one directory listing (#3446)
from _lib_paths import NotRegularFile, open_regular  # noqa: E402  (#4015)
import _lib_tool_fault  # noqa: E402  (#3862: where "this reader did not run" is recorded)
from _lib_label import child_lines, printable_lines  # noqa: E402  (#4774)

CRDECODE_BINARY_NAME = "da-crdecode"
DA_READ_BINARY_NAME = "da-read"
#: da-read's subcommand for rule files, as run and as a tool fault names it.
_RULES_SUBCOMMAND = "prometheus-rules"
TIMEOUT_SECONDS = 60
#: The ``GOGC`` da-read runs with. Its service-discovery packages allocate
#: about 13 MB before ``main``, and under Go's default (100) collecting that
#: three times is half the CPU of a small run (55 ms, 27 ms with 400). Peak
#: memory is unchanged for a small input (74 MB), 75 -> 110 MB for every rule
#: pack at once. Only da-read: the other two start with next to nothing.
DA_READ_GOGC = "400"

# The one register of the environment variables that name a reader binary
# (#3424): every tool reads these names from here, not from a literal of its
# own. da-guard's is here too, though da-guard is not run by this module:
# `absolute_reader_binaries` has to cover all three, and a second register
# would be the one that falls behind.
DA_GUARD_ENV = "DA_GUARD_BINARY"
DA_READ_ENV = "DA_READ_BINARY"
CRDECODE_ENV = "DA_CRDECODE_BINARY"
#: Every reader binary's environment variable, in no particular order.
READER_BINARY_ENVS: "tuple[str, ...]" = (DA_GUARD_ENV, DA_READ_ENV, CRDECODE_ENV)
#: Where each reader is built from in this repository, keyed by its variable:
#: (Go module directory relative to the repo root, package, binary name).
#: Every harness that runs the real generator without a release image builds
#: exactly these — tenant-api's Go tests (`generatorTools`, pinned to this
#: table by tests/shared/test_lib_consumer_read_reader_envs.py) and the
#: contract runner (tests/contract/run_contract_tests.py, which reads it). A
#: reader added here without them is red, not a run_failed nobody can read
#: (#3343: one was added to a single workflow, and the nightly broke).
READER_BUILD_SOURCES: "dict[str, tuple[str, str, str]]" = {
    DA_GUARD_ENV: ("components/threshold-exporter/app", "./cmd/da-guard", "da-guard"),
    CRDECODE_ENV: ("components/threshold-exporter/app", "./cmd/da-crdecode", "da-crdecode"),
    DA_READ_ENV: ("components/da-read", ".", "da-read"),
}


#: Each reader binary's self-check (#3943), keyed by its variable: the
#: arguments that run it. Each runs every subcommand (da-crdecode: every
#: reading) of its own dispatch table on a fixture built into it and compares
#: the answers with those built in. da-crdecode's is a flag, as its
#: ``--any-shape`` is: a bare word there is a file.
READER_SELF_CHECK_ARGS: "dict[str, tuple[str, ...]]" = {
    DA_GUARD_ENV: ("self-check",),
    DA_READ_ENV: ("self-check",),
    CRDECODE_ENV: ("--self-check",),
}
#: A self-check's whole stdout: exactly the first on exit 0 (passed), the
#: second on exit 1 (a fixture's answer was not the one built in). The Go
#: copies are ``selfCheckKey`` / ``selfCheckPassed`` / ``selfCheckFailed``
#: in each binary's selfcheck.go; tests/shared/test_reader_self_check.py
#: runs the real binaries against these bytes.
SELF_CHECK_PASSED = b'{"self_check":"passed"}\n'
SELF_CHECK_FAILED = b'{"self_check":"failed"}\n'


def absolute_reader_binaries(environ: "dict[str, str] | None" = None, *,
                            pin_path_hits: bool = False) -> None:
    """Make each variable of ``READER_BINARY_ENVS`` in *environ* (default:
    this process's environment) an absolute path, against the current
    working directory.

    A relative path in one of them means "relative to the directory of the
    shell that set it" — which is this process's working directory only
    until the process changes directory, or starts a process with another
    ``cwd``. Call this before either, so the binary the user named is the
    one that runs wherever it is resolved. A value that is unset, blank or
    already absolute is left as it is (blank still means "not set": the
    resolvers then look on ``$PATH``).

    ⛔ Unset stays unset, whatever ``$PATH`` holds: "variable not set" is how
    the repo's wrappers (``scripts/ops/with_da_binaries.sh``, the Makefile) know to
    build the reader from this checkout, and a reader that happens to be on
    ``$PATH`` must not take that place.

    *pin_path_hits* — the generator service only — also writes a reader
    found on ``$PATH`` (the variable unset or blank) to its variable,
    absolute: its judgement process resolves the readers from another
    directory, where a relative ``$PATH`` entry names another place. Either
    way the reader is the one ``resolve_binary`` finds."""
    env = os.environ if environ is None else environ
    for var in READER_BINARY_ENVS:
        if not pin_path_hits and not env.get(var, "").strip():
            continue
        found = resolve_binary(None, var, READER_BUILD_SOURCES[var][2], env)
        if found and not os.path.isabs(found):
            found = os.path.abspath(found)
        if found and env.get(var) != found:
            env[var] = found

class ConsumerReadError(Exception):
    """The consumer's reading could not be had.

    ``str()`` is one line; ``stderr_lines`` is the binary's stderr, every
    non-empty line as written (the reason a refusal gives).
    """

    def __init__(self, message: str, stderr_lines: list[str] | None = None) -> None:
        super().__init__(message)
        self.stderr_lines = list(stderr_lines or [])

    def reason(self) -> str:
        """The binary's reason in one line (its lines joined with ``; ``),
        each through :func:`printable_lines` (bounded at ``CHILD_TEXT_MAX``,
        not the 200 of one peer line: a reader's line is a path, why, and
        kubectl's words, and any 200 drops one of them); ``""`` when it said
        nothing (#4774)."""
        return "; ".join(printable_lines(self.stderr_lines))

    def detail(self) -> str:
        """The one line, then the binary's reason (lines joined with `` | ``,
        bounded as :meth:`reason` is) — for a finding that has one line to
        say it in."""
        said = " | ".join(printable_lines(self.stderr_lines))
        return f"{self} | {said}" if said else str(self)


class InputRefused(ConsumerReadError):
    """The binary ran and refused its input: the consumer does not read this
    text (its reason is in ``stderr_lines``). Every other
    :class:`ConsumerReadError` means the reading could not be had at all —
    a caller that reports a refused input as a finding must not report a
    missing binary that way.

    ⛔ Only :func:`_refusal` decides this, so there is one judgement of it:
    exit 2 **and** the refusal document on stdout (#3943). da-crdecode and
    da-read exit 2 for much that is no answer about the input too — a usage
    error (a binary older than our arguments), a Go panic or fatal error, a
    file it cannot open, stdin or stdout it cannot read or write — and print
    no refusal document then; nor does a binary older than this contract.
    Each of those is a plain ConsumerReadError, as are not found, could not
    run, did not finish, any other exit code, and exit 0 without the JSON
    contract.
    """


#: The refusal document (#3943): what da-crdecode and da-read print on
#: stdout, with exit 2, exactly when they refuse the input — a JSON object
#: whose ``answer`` is ``"refused"``. ``da-read prometheus-rules`` prints it
#: beside its ``files``; every other reading prints it alone, exactly (see
#: ``_refusal``). ``answer`` is a constant, never text of the input
#: (ADR-203, #3703); ``files[].problem.message`` beside it is the loader's
#: own text, as it always was. The Go side's
#: copies (``answerRefused`` in components/da-read/main.go and
#: cmd/da-crdecode/main.go) are held to these by
#: tests/shared/test_reader_refusal_document.py, which runs both binaries.
REFUSAL_KEY = "answer"
REFUSED = "refused"


def _refusal(proc: subprocess.CompletedProcess, *, beside: "str | None" = None) -> "dict | None":
    """The refusal document *proc* printed, else None (see
    :class:`InputRefused`): it exited 2 and its stdout is exactly a JSON
    object whose ``answer`` is ``"refused"`` — that key alone, or for a
    reading that prints the document beside its output (``beside``:
    ``"files"`` for ``da-read prometheus-rules``) that key and *beside*.
    Anything more is not the document (``_no_answer`` names it
    ``bad_output``)."""
    if proc.returncode != 2:
        return None
    try:
        out = json.loads(proc.stdout)
    except ValueError:  # JSONDecodeError, or stdout that is not UTF-8
        return None
    keys = {REFUSAL_KEY} if beside is None else {REFUSAL_KEY, beside}
    if isinstance(out, dict) and set(out) == keys and out[REFUSAL_KEY] == REFUSED:
        return out
    return None


def _no_answer(name: str, args: "list[str]", proc: subprocess.CompletedProcess,
               lines: "list[str]") -> ConsumerReadError:
    """The error for a run of *name* that gave no answer: an exit other than
    0 without the refusal document. Exit 2 with nothing on stdout is a usage
    error, a Go crash, an I/O failure or a binary older than the refusal
    document — the stderr lines say which; exit 2 with something else on
    stdout is output that is not the document (``bad_output``)."""
    printed = proc.returncode == 2 and bool(proc.stdout and proc.stdout.strip())
    if proc.returncode > 0:  # a signal was recorded by _invoke
        _fault(name, args, "bad_output" if printed else "unexpected_exit")
    if printed:
        return ConsumerReadError(
            f"{name} exited 2 and printed something that is not the refusal document "
            f"{{\"{REFUSAL_KEY}\": \"{REFUSED}\"}}", lines)
    if proc.returncode == 2:
        return ConsumerReadError(
            f"{name} exited 2 without a refusal document: no answer about the input "
            f"(bad arguments, a crash, an I/O error, or an older {name}? rebuild it)", lines)
    return ConsumerReadError(f"{name} exited {proc.returncode}", lines)


def error_text(e: ConsumerReadError) -> str:
    """*e* as a tool prints it: its one line, then the binary's reason, each
    line indented (``printable_lines``: printable, its end kept)."""
    return "\n".join([str(e), *(f"  {ln}" for ln in printable_lines(e.stderr_lines))])


def resolve_binary(explicit: str | None, env: str, name: str,
                   environ: "dict[str, str] | None" = None) -> str | None:
    """*explicit* when given, else ``$env`` when set (non-blank), else *name*
    on ``$PATH``; None when there is none. The variable and ``$PATH`` are
    read from *environ* (default: this process's environment)."""
    if explicit:
        return explicit
    if environ is None:
        environ = os.environ
    from_env = environ.get(env, "")
    if from_env.strip():
        return from_env
    # This process's own $PATH is shutil.which's default (os.defpath when
    # unset); another mapping's is searched as given, and none means none.
    return shutil.which(name, path=None if environ is os.environ
                        else environ.get("PATH", ""))


def da_read_binary(explicit: str | None = None) -> str | None:
    """The da-read every reading here runs: *explicit*, else
    ``$DA_READ_BINARY``, else ``da-read`` on ``$PATH``; None when there is
    none. ⛔ The one lookup: a caller that only asks whether a da-read is
    there (the generator service's readiness) asks here, so the binary it
    reports on is the one the gate runs."""
    return resolve_binary(explicit, DA_READ_ENV, DA_READ_BINARY_NAME)


def _subcommand(name: str, args: "list[str]") -> str:
    """What a run of *name* with *args* is, for a `_lib_tool_fault` record:
    da-read's subcommand, da-crdecode's reading — never a path."""
    if name == CRDECODE_BINARY_NAME:
        return _READING_ANY_SHAPE if _ANY_SHAPE_FLAG in args else _READING_MANIFEST
    return args[0] if args else ""


def _fault(name: str, args: "list[str]", reason: str) -> None:
    """#3862: this run of *name* did not run (see `_lib_tool_fault`)."""
    _lib_tool_fault.record(name, _subcommand(name, args), reason)


def _program_env(name: str) -> "dict[str, str] | None":
    """The environment *name* runs with: ``go_program_env``'s, and for da-read
    ``DA_READ_GOGC`` on top — unless the caller set ``GOGC``, or this process
    declared a memory limit (``memory_limited``; a container's own limit is
    not seen here), where less garbage kept matters more than speed."""
    env = _lib_tool_fault.go_program_env()
    if name != DA_READ_BINARY_NAME or _lib_tool_fault.memory_limited() or "GOGC" in os.environ:
        return env
    return {**(os.environ if env is None else env), "GOGC": DA_READ_GOGC}


def _invoke(binary: str | None, name: str, env: str, build_hint: str,
            args: list[str], stdin: bytes | None) -> "tuple[subprocess.CompletedProcess, list[str]]":
    if not binary:
        _fault(name, args, "not_found")
        raise ConsumerReadError(
            f"{name} was not found: set ${env} to its path or put it on $PATH "
            f"(the da-tools image ships it; in this repo `{build_hint}` builds "
            f".build/{name})")
    # Under the judgement's memory limit (`_lib_tool_fault.memory_limited`)
    # the program runs with GOTRACEBACK=crash, as da-guard does: the Go
    # runtime's own out of memory ends it by a signal, not exit 2. Read from
    # `_lib_tool_fault`, never `_lib_parse_tree`: every gate that reads
    # through this module would then depend on da-guard's dispatcher too.
    limited = _lib_tool_fault.memory_limited()
    try:
        proc = subprocess.run([binary, *args], input=stdin, capture_output=True,
                              check=False, timeout=TIMEOUT_SECONDS,
                              env=_program_env(name))
    except subprocess.TimeoutExpired as e:
        _fault(name, args, "timed_out")
        raise ConsumerReadError(f"{name} did not finish within {TIMEOUT_SECONDS}s",
                                child_lines(e.stderr)) from e
    except OSError as e:
        _fault(name, args, _lib_tool_fault.os_error_reason(e, binary))
        raise ConsumerReadError(f"cannot run {name} ({binary}): {e}") from e
    # #3862: as da-guard's (`_lib_tool_fault.end_reason`): a Go runtime that
    # ended itself under the judgement's memory limit is that write's memory,
    # any other signal a fault.
    end = _lib_tool_fault.end_reason(proc.returncode, proc.stderr, limited)
    if end is not None:
        _fault(name, args, end)
    lines = child_lines(proc.stderr)
    if end is not None and proc.returncode >= 0:
        # Exit 2 with the runtime's own out-of-memory line, under that limit
        # (it failed before it read GOTRACEBACK): no answer about the input,
        # and not a program that does not run — nothing below reads it.
        raise ConsumerReadError(f"{name} ran out of memory (exit {proc.returncode}) under "
                                "this process's memory limit (RLIMIT_DATA)", lines)
    return proc, lines


def _json(proc: subprocess.CompletedProcess, name: str, lines: list[str],
          args: "list[str]") -> Any:
    try:
        return json.loads(proc.stdout)
    except ValueError as e:  # JSONDecodeError, or stdout that is not UTF-8
        _fault(name, args, "bad_output")
        raise ConsumerReadError(f"{name} printed output that is not JSON: {e}", lines) from e


def _run(binary: str | None, name: str, env: str, build_hint: str,
         args: list[str], stdin: bytes | None, *, defer_no_document: bool = False) -> dict:
    """*defer_no_document* (a run handed a path): exit 2 without the
    refusal document raises ``_NoDocument`` for the caller to judge
    (``_recheck``) instead of the tool fault."""
    proc, lines = _invoke(binary, name, env, build_hint, args, stdin)
    if _refusal(proc) is not None:
        raise InputRefused(f"{name} refused the input", lines)
    if proc.returncode == 2 and defer_no_document:
        raise _NoDocument(name, args, proc, lines)
    if proc.returncode != 0:
        raise _no_answer(name, args, proc, lines)
    out = _json(proc, name, lines, args)
    docs = out.get("documents") if isinstance(out, dict) else None
    if not isinstance(docs, list):
        _fault(name, args, "stale")
        raise ConsumerReadError(
            f"{name} printed JSON without a \"documents\" list (an older {name}? rebuild it)",
            lines)
    return out


#: da-crdecode's flag for YAML that is not a manifest, and the ``reading``
#: each of its two readings reports (#3426).
_ANY_SHAPE_FLAG = "--any-shape"
_READING_MANIFEST = "manifest"
_READING_ANY_SHAPE = "any-shape"


#: The fixed reason a file is refused with when Python cannot open or read
#: it (#3943), followed by ``os.strerror``: every reading here that hands
#: da-crdecode / da-read a path reads the file's bytes first and never hands
#: over one it cannot read — those programs answer a file they cannot open
#: with no answer at all (a tool fault), which would take a whole batch down
#: for one unreadable file.
#:
#: ⛔ Python's open is the authority on whether a file can be read; the Go
#: program's "cannot open" (exit 2 without the refusal document) is only a
#: signal to ask Python again (``_NoDocument`` / ``_recheck``). A file gone
#: between Python's read and the program's (a race) is then refused like
#: one gone before, with the same reason; a program that says "cannot open"
#: of a file Python still reads stays a tool fault.
CANNOT_OPEN = "the file cannot be opened"

#: The reason a path that is not a regular file is refused with
#: (``_unopenable``): ``CANNOT_OPEN`` and a fixed cause, never opened.
NOT_REGULAR = f"{CANNOT_OPEN}: not a regular file"


def _unopenable(path: str) -> "str | None":
    """None when *path* is a regular file (a symlink to one included) that
    opens and its bytes read to the end; else ``CANNOT_OPEN`` and the
    system's reason (``os.strerror``), or ``NOT_REGULAR`` — no other text
    (ADR-203: no text of the input).

    ⛔ Judged and opened by ``_lib_paths.open_regular``: anything but a
    regular file is refused unopened — a FIFO would block the open until a
    writer comes, and a device such as ``/dev/zero`` never reads to EOF,
    neither under the Go program's timeout, since this read happens before
    the program runs. The fd read is the fd judged. A path replaced by a
    socket or a device between the stat and the open is reported by the
    open's errno (``CANNOT_OPEN``), never blocked on."""
    try:
        fd = open_regular(path)
    except NotRegularFile:
        return NOT_REGULAR
    except OSError as e:
        return _cannot_open(e)
    try:
        while os.read(fd, 1 << 20):
            pass
    except OSError as e:
        return _cannot_open(e)
    finally:
        os.close(fd)
    return None


def _cannot_open(e: OSError) -> str:
    return f"{CANNOT_OPEN}: {os.strerror(e.errno) if e.errno else type(e).__name__}"


class _Unopenable(InputRefused):
    """The file *path* (absolute) cannot be read (``_unopenable``): refused
    by this module, named as *name* names a file it refuses (``<name>:
    <path>: <reason>``). ``why`` is the reason alone."""

    def __init__(self, name: str, path: str, why: str) -> None:
        super().__init__(f"{name} refused the input", [f"{name}: {path}: {why}"])
        self.why = why


def _refuse_unopenable(name: str, path: str) -> None:
    """Raise :class:`InputRefused` for the file *path* (absolute) when it
    cannot be read (``_unopenable``); it is then never handed to *name*."""
    why = _unopenable(path)
    if why is not None:
        raise _Unopenable(name, path, why)


class _NoDocument(Exception):
    """A run handed paths exited 2 without the refusal document, and no
    judgement of it is made yet: the caller first asks Python again whether
    the paths read (``_recheck``). Deliberately no ConsumerReadError — one
    that escaped would be read as a fault nobody recorded. ``fault()`` is
    the tool fault, recorded only when it is the judgement."""

    def __init__(self, name: str, args: "list[str]", proc: subprocess.CompletedProcess,
                 lines: "list[str]") -> None:
        super().__init__(name)
        self.name, self.args, self.proc, self.lines = name, args, proc, lines

    def fault(self) -> ConsumerReadError:
        return _no_answer(self.name, self.args, self.proc, self.lines)


def _recheck(nd: _NoDocument, path: str) -> ConsumerReadError:
    """The judgement of *nd*, a run on the one file *path* (absolute): the
    file refused (``_Unopenable``) when Python cannot read it now, else the
    tool fault. ⛔ Python's open is the authority; the program's "cannot
    open" only sent us to ask it again (see ``CANNOT_OPEN``)."""
    why = _unopenable(path)
    if why is not None:
        return _Unopenable(nd.name, path, why)
    return nd.fault()


def _crdecode(source: "str | None", data: "bytes | None", binary: str | None,
              any_shape: bool, *, judge: bool = True) -> list[Any]:
    """One da-crdecode run on the file *source* (or *data* on stdin), with
    the manifest reading or ``--any-shape``. The public functions below each
    fix *any_shape*; none takes it as an argument, so a name says which
    reading it is.

    *judge* False (``_files_of``'s worker threads only): the caller has
    already read *source* (in its own thread, in input order) and judges an
    exit 2 without the refusal document itself — this raises
    ``_NoDocument`` for it, so no file is opened from a worker thread and no
    fault is recorded before the judgement."""
    resolved = resolve_binary(binary, CRDECODE_ENV, CRDECODE_BINARY_NAME)
    # An absolute path never starts with `-`, so it is not read as stdin.
    target = ["-"] if source is None else [os.path.abspath(source)]
    if source is not None and resolved and judge:   # no binary: its "not found" first
        _refuse_unopenable(CRDECODE_BINARY_NAME, target[0])
    args = ([_ANY_SHAPE_FLAG] if any_shape else []) + target
    try:
        out = _run(resolved, CRDECODE_BINARY_NAME, CRDECODE_ENV, "make da-crdecode-build",
                   args, data, defer_no_document=source is not None)
    except _NoDocument as nd:
        if not judge:
            raise
        raise _recheck(nd, target[0]) from None
    want = _READING_ANY_SHAPE if any_shape else _READING_MANIFEST
    if out.get("reading") != want:
        # An older da-crdecode prints no `reading`: its manifest reading does
        # not refuse a document that is no Kubernetes object, so the
        # guarantee below would be silently missing.
        _fault(CRDECODE_BINARY_NAME, args, "stale")
        raise ConsumerReadError(
            f"{CRDECODE_BINARY_NAME} printed \"reading\": {out.get('reading')!r}, not "
            f"{want!r} (an older {CRDECODE_BINARY_NAME}? rebuild it)")
    return out["documents"]


def _as_bytes(text: "str | bytes") -> bytes:
    return text.encode("utf-8") if isinstance(text, str) else text


# --- The manifest reading: what kubectl applies -----------------------------


def kubernetes_documents(path: str, binary: str | None = None) -> list[Any]:
    """The documents of the Kubernetes manifest at *path*, as kubectl reads
    them (``da-crdecode``): one per document kubectl would apply, in order.

    ⛔ The guarantee (#3426): every document is a Kubernetes object — a
    ``dict`` whose ``kind`` is a non-empty ``str`` — and none is a list: a
    document with a top-level ``items`` (``kind: List``, the output of
    ``kubectl get … -o yaml``) is replaced by its items, in order, as kubectl
    applies them. A file with a document that is no object (an array, a
    scalar, a mapping with no ``kind``), or a list with an item kubectl would
    not apply (no ``apiVersion`` or ``kind``, a list inside it), is refused
    (:class:`InputRefused`, the line and the reason in ``stderr_lines``), as
    kubectl refuses it; nothing is passed over. A
    caller therefore needs no ``isinstance(doc, dict)`` of its own, and
    must not skip a document with one. YAML that is not a manifest (Helm
    values, a rule file, a ConfigMap data value) is read with
    :func:`any_yaml_documents` instead."""
    return _crdecode(path, None, binary, any_shape=False)


def kubernetes_text_documents(text: str | bytes, binary: str | None = None) -> list[Any]:
    """The documents of the Kubernetes manifest *text*, as kubectl reads them
    (``da-crdecode -``): for text a tool holds rather than a file. The
    guarantee of :func:`kubernetes_documents` holds."""
    return _crdecode(None, _as_bytes(text), binary, any_shape=False)


#: How many da-crdecode runs ``kubernetes_documents_of`` keeps going at once.
PARALLEL_RUNS = 8


def kubernetes_documents_of(paths: Iterable[Any], binary: str | None = None, *,
                            keep_refusals: bool = False
                            ) -> "dict[str, list[Any] | ConsumerReadError]":
    """``kubernetes_documents`` for every path in *paths*, keyed by
    ``str(path)`` in the order given. The first path (in that order) whose
    reading cannot be had raises its :class:`ConsumerReadError`; the message
    names the path. With *keep_refusals*, a file da-crdecode refuses (its
    reason on stderr) is not raised: its value is the error, for a caller
    that reports per file. A run that gave no reason (no binary, it could not
    run, it printed no JSON contract) is raised either way — that is not an
    answer about the file."""
    return _files_of(paths, binary, keep_refusals, any_shape=False)


def kubernetes_text_documents_each(texts: Iterable[str | bytes], binary: str | None = None, *,
                                   keep_refusals: bool = False
                                   ) -> "list[list[Any] | ConsumerReadError]":
    """``kubernetes_text_documents`` for every text in *texts*, in order, a
    few runs at a time. Errors as :func:`kubernetes_documents_of` (by
    position instead of path)."""
    return _texts_each(texts, binary, keep_refusals, kubernetes_text_documents)


# --- The any-YAML reading: the same conversion, no manifest shape -----------


def any_yaml_documents(path: str, binary: str | None = None) -> list[Any]:
    """The documents of the YAML file at *path* that is NOT a Kubernetes
    manifest — a Helm values file, ``Chart.yaml``, a plain rule file —
    with the conversion kubectl and Helm use (``da-crdecode --any-shape``:
    sigs.k8s.io/yaml, split as ``kubectl apply -f`` splits a file). A
    document may be anything (a mapping, a list, a scalar); nothing about
    its shape is promised, so the caller checks the shape it needs."""
    return _crdecode(path, None, binary, any_shape=True)


def any_yaml_text_documents(text: str | bytes, binary: str | None = None) -> list[Any]:
    """:func:`any_yaml_documents` of *text* held in memory — a ConfigMap
    data value, a spliced values file (``da-crdecode --any-shape -``)."""
    return _crdecode(None, _as_bytes(text), binary, any_shape=True)


def any_yaml_documents_of(paths: Iterable[Any], binary: str | None = None, *,
                          keep_refusals: bool = False
                          ) -> "dict[str, list[Any] | ConsumerReadError]":
    """:func:`any_yaml_documents` for every path, as
    :func:`kubernetes_documents_of` runs and reports them."""
    return _files_of(paths, binary, keep_refusals, any_shape=True)


def any_yaml_text_documents_each(texts: Iterable[str | bytes], binary: str | None = None, *,
                                 keep_refusals: bool = False
                                 ) -> "list[list[Any] | ConsumerReadError]":
    """:func:`any_yaml_text_documents` for every text, as
    :func:`kubernetes_text_documents_each` runs and reports them."""
    return _texts_each(texts, binary, keep_refusals, any_yaml_text_documents)


def _files_of(paths: Iterable[Any], binary: str | None, keep_refusals: bool, *,
              any_shape: bool) -> "dict[str, list[Any] | ConsumerReadError]":
    keys = [str(p) for p in paths]
    resolved = resolve_binary(binary, CRDECODE_ENV, CRDECODE_BINARY_NAME)

    def one(path: str) -> "list[Any] | ConsumerReadError | _NoDocument":
        try:
            return _crdecode(path, None, resolved, any_shape, judge=False)
        except (ConsumerReadError, _NoDocument) as e:
            return e

    if not keys:
        return {}
    if not resolved:
        # the "not found" message of a single read, once, before any run
        _run(None, CRDECODE_BINARY_NAME, CRDECODE_ENV, "make da-crdecode-build", [], None)
    # #3943: every file is read by Python here, in this thread and in the
    # order given, before any run is handed to the pool — a file opened from
    # a worker thread is opened in an order no two runs share. Only the
    # files that read are handed to da-crdecode.
    results: "dict[str, Any]" = {}
    for path in keys:
        absolute = os.path.abspath(path)
        why = _unopenable(absolute)
        if why is not None:
            results[path] = _Unopenable(CRDECODE_BINARY_NAME, absolute, why)
    todo = [p for p in keys if p not in results]
    with ThreadPoolExecutor(max_workers=PARALLEL_RUNS) as pool:
        ran = list(pool.map(one, todo))
    for path, res in zip(todo, ran):   # judged here, in the order given
        if isinstance(res, _NoDocument):
            res = _recheck(res, os.path.abspath(path))
        results[path] = res
    out: "dict[str, list[Any]]" = {}
    for path in keys:
        res = results[path]
        if isinstance(res, ConsumerReadError):
            if keep_refusals and _is_refusal(res):
                out[path] = res
                continue
            raise _same_kind(res)(f"{path}: {res}", res.stderr_lines) from res
        out[path] = res
    return out


def _texts_each(texts: Iterable[str | bytes], binary: str | None, keep_refusals: bool,
                read_one) -> "list[list[Any] | ConsumerReadError]":
    items = list(texts)
    if not items:
        return []
    resolved = resolve_binary(binary, CRDECODE_ENV, CRDECODE_BINARY_NAME)
    if not resolved:
        _run(None, CRDECODE_BINARY_NAME, CRDECODE_ENV, "make da-crdecode-build", [], None)

    def one(text: str | bytes) -> "list[Any] | ConsumerReadError":
        try:
            return read_one(text, binary=resolved)
        except ConsumerReadError as e:
            return e

    with ThreadPoolExecutor(max_workers=PARALLEL_RUNS) as pool:
        results = list(pool.map(one, items))
    for i, res in enumerate(results):
        if isinstance(res, ConsumerReadError) and not (
                keep_refusals and _is_refusal(res)):
            raise _same_kind(res)(f"text #{i + 1}: {res}", res.stderr_lines) from res
    return results


def _same_kind(e: ConsumerReadError) -> type:
    """The class to re-raise *e* as with a prefixed message: a refusal stays
    :class:`InputRefused`, everything else is a plain ConsumerReadError."""
    return InputRefused if isinstance(e, InputRefused) else ConsumerReadError


def _is_refusal(e: ConsumerReadError) -> bool:
    """da-crdecode ran and refused the input (:class:`InputRefused`)."""
    return isinstance(e, InputRefused)


#: ``da-read alertmanager``'s opt-in to the loader's own reason for a refusal.
SHOW_LOADER_REASON_FLAG = "--show-loader-reason"


def alertmanager_config(text: str | bytes, binary: str | None = None, *,
                        show_loader_reason: bool = False) -> dict:
    """The Alertmanager config *text* as Alertmanager loads it (``da-read
    alertmanager``), only the keys the text writes.

    A refusal (:class:`InputRefused`) carries da-read's fixed sentence, not
    the loader's reason: that is Alertmanager's prose and quotes the text's
    values (#3703). *show_loader_reason* asks for the reason too — only for
    a person reading their own text, never for a message relayed further."""
    resolved = da_read_binary(binary)
    data = text.encode("utf-8") if isinstance(text, str) else text
    flags = [SHOW_LOADER_REASON_FLAG] if show_loader_reason else []
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["alertmanager", *flags, "-"], data)
    return _one_document(out, "config", "alertmanager")


def _one_document(out: dict, what: str, subcommand: str) -> dict:
    docs = out["documents"]
    if len(docs) != 1 or not isinstance(docs[0], dict):
        _fault(DA_READ_BINARY_NAME, [subcommand], "bad_output")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without exactly one {what} object "
            "under \"documents\"")
    return docs[0]


def prometheus_config(source: "str | bytes | os.PathLike[str]", binary: str | None = None) -> dict:
    """The ``prometheus.yml`` *source* as Prometheus loads it (``da-read
    prometheus``), only the keys the text writes. *source* is the text
    (``str`` or ``bytes``) or the path of the file (``os.PathLike``, e.g. a
    ``pathlib.Path``)."""
    resolved = da_read_binary(binary)
    if isinstance(source, os.PathLike):
        # An absolute path never starts with `-`, so it is not read as stdin.
        args, data = ["prometheus", os.path.abspath(os.fspath(source))], None
        if resolved:   # no binary: its "not found" first
            _refuse_unopenable(DA_READ_BINARY_NAME, args[1])
    elif isinstance(source, (str, bytes)):
        args = ["prometheus", "-"]
        data = source.encode("utf-8") if isinstance(source, str) else source
    else:
        raise TypeError(f"prometheus_config takes text or a path, not {type(source).__name__}")
    try:
        out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build", args,
                   data, defer_no_document=data is None)
    except _NoDocument as nd:
        # Python's open is the authority (see CANNOT_OPEN): the file gone
        # since it was read is refused; one Python still reads is a fault.
        raise _recheck(nd, args[1]) from None
    return _one_document(out, "config", "prometheus")


def promql_selectors(series: str, exprs: "list[str]", binary: str | None = None) -> "list[list[dict]]":
    """Per expression of *exprs*, the vector selectors that could select the
    series *series* (equality matchers only, e.g.
    ``user_state_filter{filter="maintenance"}``), as Prometheus' parser and
    label matchers read them (``da-read promql-selectors``, #1200): a regex,
    negative or escaped matcher, a ``{__name__=~...}`` selector or one with
    no metric name is judged the way Prometheus evaluates it. Each hit is
    ``{"selector": <Prometheus' spelling>, "start": int, "end": int}`` (byte
    offsets into the expression's UTF-8 encoding)."""
    resolved = da_read_binary(binary)
    data = json.dumps(list(exprs)).encode("utf-8")
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-selectors", series, "-"], data)
    docs = out["documents"]
    if (len(docs) != 1 or not isinstance(docs[0], list) or len(docs[0]) != len(exprs)
            or not all(isinstance(h, list) for h in docs[0])):
        _fault(DA_READ_BINARY_NAME, ["promql-selectors"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one selector list per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


#: ⛔ THE labels whose whole value IS another label's on the series a scrape
#: writes (#4098) — what a selector may pin in the label's place (with the
#: label matched to ""); every reader of label flow reads them through
#: ``LABEL_FLOW_ALIASES`` below, which adds to them. Prometheus writes `tenant` from the
#: namespace (k8s/03-monitoring/configmap-prometheus.yaml, `target_label:
#: tenant` from `__meta_kubernetes_namespace`), so a `label_replace` copying
#: `namespace` into `tenant` whole keeps the tenant. A copy from any other
#: label proves nothing.
LABEL_ALIASES: "dict[str, tuple[str, ...]]" = {"tenant": ("namespace",)}

#: The labels a ``label_replace`` may copy into the label whole and still keep
#: it (``promql_label_flow``): ``LABEL_ALIASES`` plus `partition_tenant`
#: (ADR-110), the tenant an owner's `_partition_owners` hands a partition to.
#: The exporter serves it only as a tenant id some conf.d file declares
#: (pkg/config partition_owners.go). What da-read trusts of it is decided in
#: da-read alone (promql_label_flow.go ``partitionTenantLabel``): only a
#: `group_left(partition_tenant)` copy matched `on(… tenant …)` from rows that
#: keep `tenant` and read da_partition_owner alone (sameRootMatch). Another
#: metric's own `partition_tenant`, absent() and a label_replace / label_join
#: into it stay ``unknown``; this list only names the alias. ⛔ It is NOT a
#: selector-pin alias: no series carries `partition_tenant` with `tenant=""`,
#: so a pin through it selects nothing and no remedy may suggest it.
LABEL_FLOW_ALIASES: "dict[str, tuple[str, ...]]" = {"tenant": ("namespace", "partition_tenant")}


def _is_label_flow(entry) -> bool:
    """*entry* has the shape of one ``promql-label-flow`` answer."""
    verdicts = ("kept", "dropped", "unknown")
    return (isinstance(entry, dict) and entry.get("result") in verdicts
            and entry.get("presence") in ("never", "maybe")
            and isinstance(entry.get("set_matches"), list)
            and all(isinstance(h, dict) and h.get("lhs") in verdicts
                    and h.get("op") in ("and", "unless")
                    and all(isinstance(h.get(k), int) for k in ("start", "end"))
                    for h in entry["set_matches"]))


def promql_label_flow(label: str, exprs: "list[str]", records: "dict[str, list[dict]] | None" = None,
                      binary: str | None = None, *, metrics: "dict[str, str]",
                      jobs: "Iterable[str]") -> "list[dict]":
    """Per expression of *exprs*, whether the series it yields keep *label*,
    and every ``and`` / ``unless`` that matches ``on(… label …)`` with whether
    its left side keeps it — read on Prometheus' parse tree (``da-read
    promql-label-flow``, #3678, #4098). *records* ({name: [{"expr": str,
    "labels": {…}}, …]}, the recording rules of the same files) are followed
    where a selector names one (a rule's own ``labels:`` set or, with "",
    remove the label); a recording rule named but not given is ``unknown``.
    The labels a ``label_replace`` may copy into *label* whole are
    ``LABEL_FLOW_ALIASES``'. Each entry is ``{"result": V, "set_matches": [{"op":
    "and"|"unless", "start": int, "end": int, "lhs": V}, …]}``, V one of
    ``"kept"`` / ``"dropped"`` / ``"unknown"`` (byte offsets into the UTF-8
    encoding), and ``"presence"``: ``"never"`` when no series it yields can
    carry *label* (a proof), ``"maybe"`` otherwise (#4447; ``"dropped"`` is
    not ``"never"``: ``<kept> or vector(0)`` is dropped and maybe). *metrics* ({raw metric name: "without"|"by-job"|"unknown"})
    and *jobs* (the scrape jobs every target of which carries *label*) are
    what the scrape says about it (#4137); a raw metric not in *metrics* is
    TAKEN to carry *label*. Both are required: ⛔ a caller that leaves them
    out takes every raw metric to carry it — the fail-open #4137 closed —
    so the one place that knows them, ``_lib_metric_sources.label_flow``,
    is the caller for a label the scrape writes."""
    resolved = da_read_binary(binary)
    data = json.dumps({"expressions": list(exprs), "records": dict(records or {}),
                       "aliases": list(LABEL_FLOW_ALIASES.get(label, ())),
                       "metrics": dict(metrics), "jobs": list(jobs)}).encode("utf-8")
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-label-flow", label, "-"], data)
    docs = out["documents"]
    if (len(docs) != 1 or not isinstance(docs[0], list) or len(docs[0]) != len(exprs)
            or not all(_is_label_flow(e) for e in docs[0])):
        _fault(DA_READ_BINARY_NAME, ["promql-label-flow"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one verdict per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


def promql_names(names: "list[str]", binary: str | None = None) -> "list[bool]":
    """⛔ THE one answer to "can a rule's expression call this name" (#4099):
    per name of *names*, whether it is a function or an aggregation operator
    the parser Prometheus loads rule files with accepts (``da-read
    promql-names``: the parser's own feature registry). A name it does not
    know (``holt_winters``, a typo) or has not enabled (an experimental
    function) is never called, so denying it denies nothing. Names are spelt
    as ``promql_reads`` reports a call."""
    resolved = da_read_binary(binary)
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-names", "-"], json.dumps(list(names)).encode("utf-8"))
    docs = out["documents"]
    if (len(docs) != 1 or not isinstance(docs[0], list) or len(docs[0]) != len(names)
            or not all(isinstance(v, bool) for v in docs[0])):
        _fault(DA_READ_BINARY_NAME, ["promql-names"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one verdict per name "
            "(an older da-read? rebuild it)")
    return docs[0]


def _is_reads(entry) -> bool:
    """*entry* has the shape of one ``promql-reads`` answer."""
    return (isinstance(entry, dict)
            and isinstance(entry.get("selectors"), list)
            and isinstance(entry.get("calls"), list)
            and "problem" in entry
            and (entry["problem"] is None or isinstance(entry["problem"], str))
            and all(isinstance(s, dict)
                    and all(isinstance(s.get(k), int) for k in ("start", "end", "range_ms", "window_ms"))
                    and all(isinstance(s.get(k), str) for k in ("selector", "range", "window"))
                    and isinstance(s.get("subqueries_ms"), list)
                    and isinstance(s.get("subqueries"), list)
                    for s in entry["selectors"])
            and all(isinstance(c, dict) and isinstance(c.get("name"), str)
                    for c in entry["calls"]))


def promql_reads(exprs: "list[str]", binary: str | None = None) -> "list[dict]":
    """⛔ THE one reading of what a PromQL expression reads (#4080): per
    expression of *exprs*, as Prometheus evaluates it in a rule
    (``da-read promql-reads``) —

    * ``selectors``: every vector selector, ``"selector"`` (as Prometheus
      prints it, with its range and modifiers: one line, label values
      quoted — the spelling to name it by), ``{"start", "end"}`` (byte
      offsets into the expression's UTF-8 encoding), ``"window_ms"`` / ``"window"`` (the width of the window it
      reads: its range plus the subqueries around it — a duration expression
      such as ``[(30d)]`` at its value, ``offset`` and the lookback delta
      not counted), ``"range_ms"`` and ``"subqueries_ms"`` (its parts);
      ``"window"``, ``"range"`` and ``"subqueries"`` are the same as
      Prometheus spells a duration;
    * ``calls``: every function and aggregation, ``{"name", "kind":
      "function"|"aggregation", "start", "end"}`` — read off the parse, so a
      name in a label value is none and ``topk by (a) (…)`` is ``topk``;
    * ``problem``: None, or why Prometheus cannot evaluate it (a duration
      expression that is not positive), when it has no selectors.

    An expression Prometheus' parser refuses raises ``InputRefused``.
    No tool reads ranges or function names off the text of an expression."""
    resolved = da_read_binary(binary)
    data = json.dumps(list(exprs)).encode("utf-8")
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-reads", "-"], data)
    docs = out["documents"]
    if (len(docs) != 1 or not isinstance(docs[0], list) or len(docs[0]) != len(exprs)
            or not all(_is_reads(e) for e in docs[0])):
        _fault(DA_READ_BINARY_NAME, ["promql-reads"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one reading per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


#: The node kinds of a ``promql-shape`` tree and the keys each must carry.
_SHAPE_KEYS = {
    "aggregate": ("op", "without", "labels", "expr", "param"),
    "binary": ("op", "bool", "matching", "lhs", "rhs"),
    "call": ("name", "args"),
    "selector": ("name", "matchers", "range"),
    "subquery": ("expr",),
    "paren": ("expr",),
    "unary": ("op", "expr"),
    "number": (),
    "string": ("value",),
}


def _is_shape(node) -> bool:
    """*node* has the shape of one ``promql-shape`` tree, all the way down."""
    if (not isinstance(node, dict) or not isinstance(node.get("kind"), str)
            or node["kind"] not in _SHAPE_KEYS):
        return False
    if not all(isinstance(node.get(k), int) for k in ("start", "end")):
        return False
    if not all(k in node for k in _SHAPE_KEYS[node["kind"]]):
        return False
    kind = node["kind"]
    strs = lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)  # noqa: E731
    if kind == "aggregate":
        return (isinstance(node["op"], str) and isinstance(node["without"], bool)
                and strs(node["labels"]) and _is_shape(node["expr"])
                and (node["param"] is None or _is_shape(node["param"])))
    if kind == "binary":
        m = node["matching"]
        return (isinstance(node["op"], str) and isinstance(node["bool"], bool)
                and (m is None or (isinstance(m, dict) and isinstance(m.get("on"), bool)
                                   and strs(m.get("labels")) and strs(m.get("include"))
                                   and isinstance(m.get("card"), str)))
                and _is_shape(node["lhs"]) and _is_shape(node["rhs"]))
    if kind == "call":
        return (isinstance(node["name"], str) and isinstance(node["args"], list)
                and all(_is_shape(a) for a in node["args"]))
    if kind == "selector":
        return (isinstance(node["name"], str) and isinstance(node["range"], bool)
                and isinstance(node["matchers"], list)
                and all(isinstance(m, dict)
                        and all(isinstance(m.get(k), str) for k in ("name", "type", "value"))
                        for m in node["matchers"]))
    if kind in ("subquery", "paren", "unary"):
        return (kind != "unary" or isinstance(node["op"], str)) and _is_shape(node["expr"])
    if kind == "string":
        return isinstance(node["value"], str)
    return True


def promql_shape(exprs: "list[str]", binary: str | None = None) -> "list[dict]":
    """⛔ THE one reading of how a PromQL expression is put together (#4097):
    per expression of *exprs*, its tree as Prometheus' parser builds it
    (``da-read promql-shape``). A node is

    * ``{"kind": "aggregate", "op", "without": bool, "labels", "expr", "param"}``
    * ``{"kind": "binary", "op", "bool", "matching": None | {"card", "on": bool,
      "labels", "include"}, "lhs", "rhs"}`` — ``matching`` is None when one
      side is a scalar; ``card`` is ``many-to-one`` for ``group_left``,
      ``one-to-many`` for ``group_right``
    * ``{"kind": "call", "name", "args"}``
    * ``{"kind": "selector", "name", "matchers": [{"name", "type", "value"}],
      "range": bool}`` — ``name`` is "" for ``{__name__=~"…"}``
    * ``{"kind": "subquery" | "paren" | "unary", "expr"}``, ``{"kind": "number"}``
    * ``{"kind": "string", "value"}`` — the literal as the parser reads it
      (the label ``label_replace`` writes, #4136)

    each with ``start`` / ``end`` (byte offsets into the expression's UTF-8
    encoding). The root node also carries ``canonical``: the expression as
    the parser prints it back — ⛔ THE one answer to "are these the same
    PromQL" (#4264; ``promql_canonical``). The tree alone cannot say: a
    number, a range's duration, an offset, an ``@`` and a subquery's range
    and step are not in it. An expression Prometheus' parser refuses raises
    ``InputRefused``. No tool reads ``by (…)`` / ``on (…)`` off the text of
    an expression."""
    resolved = da_read_binary(binary)
    data = json.dumps(list(exprs)).encode("utf-8")
    try:
        out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
                   ["promql-shape", "-"], data)
        docs = out.get("documents")
        shaped = (isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], list)
                  and len(docs[0]) == len(exprs)
                  and all(_is_shape(e) and isinstance(e.get("canonical"), str) for e in docs[0]))
    except RecursionError:
        # A tree nested deeper than Python's recursion limit (#4298 review):
        # no tool here can walk it, so it is refused like any expression we
        # cannot read — `promql_shape_each` re-reads one at a time and names it.
        raise InputRefused("the expression is nested too deeply to read",
                           ["parse tree deeper than the Python recursion limit"]) from None
    if not shaped:
        _fault(DA_READ_BINARY_NAME, ["promql-shape"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one tree per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


def shape_nodes(node: dict):
    """Every node of a ``promql_shape`` tree, *node* first, then its operands
    depth first, in the order they appear."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        children = [current[key] for key in ("expr", "param", "lhs", "rhs")
                    if isinstance(current.get(key), dict)]
        children += list(current.get("args") or [])
        stack.extend(reversed(children))


def _pin_answer_ok(a) -> bool:
    """One ``promql-pin`` answer as documented: a conflict alone, or an expr
    with its ``selectors`` (each a legacy/pinned pair of strings)."""
    if not isinstance(a, dict):
        return False
    if set(a) == {"conflict"}:
        return isinstance(a["conflict"], str)
    if set(a) not in ({"expr"}, {"expr", "selectors"}) or not isinstance(a["expr"], str):
        return False
    sels = a.get("selectors", [])
    return isinstance(sels, list) and all(
        isinstance(x, dict) and set(x) == {"legacy", "pinned"}
        and all(isinstance(v, str) for v in x.values()) for x in sels)


def promql_pin(tenant: str, exprs: "list[str]", namespace_form: "list[str]" = (),
               binary: str | None = None, *, rename: "dict[str, str] | None" = None,
               namespaces: "list[str]" = ()) -> "list[dict]":
    """⛔ THE one rewrite that pins a PromQL expression to a tenant (#4226,
    migrate-rule's migrated rules): per expression of *exprs*, ``{"expr":
    <it, every selector pinned>, "selectors": [{"legacy", "pinned"}, …]}``
    (its distinct selectors as instant selectors, before and after) or
    ``{"conflict": "<selector>: <why>"}``
    (``da-read promql-pin``, on Prometheus' parse tree and printed by
    Prometheus). A selector of a metric in *namespace_form* — one whose
    series carry no ``tenant`` (``_lib_metric_sources.tenant_presence``
    "without") — gets ``namespace="<ns>", tenant=""`` (*namespaces*, a regex
    for several; the one named like the tenant when none are given, ADR-402),
    every other one ``tenant="<t>"``; a matcher on that label that is not that equality is a
    conflict, never overwritten. *rename* moves a metric's selectors to
    another name (the caller's own recording rules; the pin is judged by the
    name as written). An expression the parser refuses raises
    ``InputRefused``."""
    resolved = da_read_binary(binary)
    data = json.dumps({"tenant": tenant, "namespaces": list(namespaces),
                       "namespace_form": sorted(set(namespace_form)),
                       "rename": dict(rename or {}),
                       "expressions": list(exprs)}).encode("utf-8")
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-pin", "-"], data)
    docs = out.get("documents")
    ok = (isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], list)
          and len(docs[0]) == len(exprs)
          and all(_pin_answer_ok(a) for a in docs[0]))
    if not ok:
        _fault(DA_READ_BINARY_NAME, ["promql-pin"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one answer per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


def _share_answer_ok(a) -> bool:
    """One ``promql-share`` answer as documented: a conflict alone, or an
    expr, with the three parts of its threshold together or not at all."""
    if not isinstance(a, dict):
        return False
    if set(a) == {"conflict"}:
        return isinstance(a["conflict"], str)
    parts = {"left", "op", "number"}
    texts = [v for k, v in a.items() if k != "unlimited"]
    names = a.get("unlimited", [])
    return (set(a) - {"unlimited"} in ({"expr"}, {"expr"} | parts)
            and all(isinstance(v, str) for v in texts)
            and isinstance(names, list) and all(isinstance(n, str) for n in names))


def promql_share(label: str, enrolled: str, exprs: "list[tuple[str, str, str]]",
                 install: str, binary: str | None = None) -> "list[dict]":
    """⛔ THE one rewrite of an expression about one tenant into the one that
    answers for every tenant (ADR-112, ``onboard --share-rules``): per
    ``(expr, value, name)`` of *exprs*, *value* being the tenant's *label* and
    *name* what its chart was installed as ("": left in the expression),
    ``{"expr", "unlimited"?, "left"?, "op"?, "number"?}`` or ``{"conflict":
    <why>}`` (``da-read promql-share``, on Prometheus' parse tree and printed
    by Prometheus; its Go test holds the two against each other on
    Prometheus' engine). *enrolled* is the metric with one series per tenant
    that ``or vector(N)`` takes its default from, and whose label *install* a
    condition on the name is compared with. "unlimited" are the metrics
    the expression read without a condition on *label*; "left", "op" and
    "number" its threshold comparison. An expression the parser refuses
    raises ``InputRefused``."""
    resolved = da_read_binary(binary)
    data = json.dumps({"label": label, "enrolled": enrolled, "install": install,
                       "expressions": [{"expr": e, "value": v, "name": n}
                                       for e, v, n in exprs]}).encode("utf-8")
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-share", "-"], data)
    docs = out.get("documents")
    ok = (isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], list)
          and len(docs[0]) == len(exprs) and all(_share_answer_ok(a) for a in docs[0]))
    if not ok:
        _fault(DA_READ_BINARY_NAME, ["promql-share"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one answer per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


def _cases_answer_ok(a: Any) -> bool:
    """One expression's answer of ``promql-cases``, of the shape read here."""
    texts = ("synth", "no_data", "why", "partly")
    def dicts(of: Any) -> bool:
        return isinstance(of, list) and all(isinstance(x, dict) for x in of)

    def number(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    return (isinstance(a, dict) and set(a) == {"cases", "branches", "window", "beside", *texts}
            and all(isinstance(a[k], list) and all(isinstance(x, str) for x in a[k]) for k in texts)
            and number(a["window"]) and dicts(a["beside"])
            and dicts(a["branches"]) and all(set(b) == {"id", "expr"} for b in a["branches"])
            and dicts(a["cases"])
            and all(set(c) == {"want", "absent", "branch", "extra", "series"}
                    and isinstance(c["extra"], list) and all(isinstance(x, str) for x in c["extra"])
                    and dicts(c["series"])
                    and all({"labels", "kind", "v"} <= set(s) and isinstance(s["labels"], dict)
                            and number(s["v"]) for s in c["series"])
                    for c in a["cases"]))


def promql_cases(label: str, series: "list[dict[str, str]]", exprs: "list[tuple[str, str, str]]",
                 *, synth: bool, binary: str | None = None) -> "list[dict]":
    """Data to try an alert's expression on (ADR-112 §5, ``da-read
    promql-cases``): per ``(expr, value, beside)`` of *exprs*, *value* being
    the tenant's *label*, ``{"cases", "synth", "no_data", "window", "why",
    "branches", "beside", "partly"}``. A case is ``{"want": "fire" | "quiet",
    "absent", "branch", "extra", "series": [{"labels", "kind", "v", "w"?}]}``
    on the *series* listed; with *synth*, one that is not there is made up and
    named in "synth" ("extra": for this case alone). The answer's "beside":
    the listed series that the expression *beside* reads and *expr* does not. ⛔ A case
    says what it is meant to do, not that it does: only Prometheus says that.
    An expression the parser refuses raises ``InputRefused``."""
    resolved = da_read_binary(binary)
    data = json.dumps({"label": label, "series": series, "synth": synth, "expressions": [
        {"expr": e, "value": v, "beside": b} for e, v, b in exprs]}).encode("utf-8")
    out = _run(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
               ["promql-cases", "-"], data)
    docs = out.get("documents")
    ok = (isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], list)
          and len(docs[0]) == len(exprs) and all(_cases_answer_ok(a) for a in docs[0]))
    if not ok:
        _fault(DA_READ_BINARY_NAME, ["promql-cases"], "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without one answer per expression "
            "(an older da-read? rebuild it)")
    return docs[0]


def promql_shape_each(exprs: "list[str]", binary: str | None = None, *,
                      raise_refused: bool = False) -> "list[dict | InputRefused]":
    """``promql_shape`` that does not lose the batch to one refusal: per
    expression of *exprs*, its tree, or the ``InputRefused`` of an expression
    Prometheus' parser refuses. A batch with one refused expression is re-read
    one expression at a time, so a refusal is known to be its expression's
    and no other is lost (the batch refusal does not say which).

    *raise_refused*: raise the first refusal instead, its one line naming the
    expression — for a caller whose every expression must be read (#4219: a
    rule that cannot be read is not taken as reading nothing)."""
    exprs = list(exprs)
    if not exprs:
        return []
    try:
        return list(promql_shape(exprs, binary))
    except InputRefused:
        trees: "list[dict | InputRefused]" = []
        for e in exprs:
            try:
                trees.append(promql_shape([e], binary)[0])
            except InputRefused as exc:
                if raise_refused:
                    raise InputRefused(
                        f"Prometheus' parser refuses the expression {e!r}",
                        exc.stderr_lines) from exc
                trees.append(exc)
        return trees


def promql_canonical(exprs: "list[str]", binary: str | None = None) -> "list[str]":
    """⛔ THE one answer to "are these two expressions the same PromQL"
    (#4264): per expression of *exprs*, the root ``canonical`` of its
    ``promql_shape`` tree — Prometheus' parser printing it back, so layout,
    comments, a modifier's place (``sum(x) by (a)``), a duration's or a
    number's spelling (``300s``, ``8e1``) and the quote style fall away,
    and every value stays. Two expressions are the same PromQL when their
    printings are equal; the printing is this binary's parser's, so only
    printings made by one run compare. An expression the parser refuses
    raises its ``InputRefused``, naming it."""
    return [t["canonical"] for t in promql_shape_each(exprs, binary, raise_refused=True)]


def shape_metric_names(tree: dict) -> "list[str]":
    """The metrics one ``promql_shape`` tree reads: the value of every
    selector's ``__name__`` equality matcher (``x``, ``x{…}``,
    ``{__name__="x"}``), in tree order (left before right), each once."""
    names: "list[str]" = []
    for node in shape_nodes(tree):
        for m in node.get("matchers") or []:
            if m["name"] == "__name__" and m["type"] == "=" and m["value"] not in names:
                names.append(m["value"])
    return names


def promql_metric_names(exprs: "list[str]", binary: str | None = None, *,
                        raise_refused: bool = False) -> "list[list[str] | InputRefused]":
    """⛔ THE one answer to "which metrics does this PromQL read" (#4150): per
    expression of *exprs*, ``shape_metric_names`` of its tree — or the
    ``InputRefused`` of an expression the parser refuses
    (``promql_shape_each``, which *raise_refused* is passed to). ⛔ Read
    metric names here, never off the text of an expression: a list of the
    function and keyword names to skip goes stale with every Prometheus
    release (``holt_winters``), and a name scan misses ``ALERTS`` and a
    metric before a comma (#4219)."""
    return [t if isinstance(t, InputRefused) else shape_metric_names(t)
            for t in promql_shape_each(exprs, binary, raise_refused=raise_refused)]


class RuleFileRefused(InputRefused):
    """Prometheus' rule loader refused this rule file; ``path`` names it and
    ``problem`` is the loader's reason."""

    def __init__(self, path: str, problem: str) -> None:
        super().__init__(f"{path}: {problem}", problem.splitlines())
        self.path = path
        self.problem = problem


class RuleFile:
    """One rule file as ``da-read prometheus-rules`` read it.

    ``problem`` is None when Prometheus loads the file, else the loader's
    reason. ``documents`` (and ``groups``) raise :class:`RuleFileRefused` for
    a refused file, so its contents cannot be taken as empty by accident.
    """

    __slots__ = ("path", "problem", "_documents", "manifest", "kind", "key", "object_name",
                 "document", "unread")

    def __init__(self, path: str, documents: "list[Any] | None", problem: "str | None") -> None:
        self.path = path
        self.problem = problem
        self._documents = documents
        #: for a rule file a Kubernetes manifest delivers
        #: (``manifest_rule_file_results``): the manifest's path, the kind of
        #: the document (``ConfigMap`` / ``PrometheusRule``) and the data key
        #: (``spec`` for a PrometheusRule); ``path`` is ``<manifest>#<key>``.
        #: None for a plain rule file.
        self.manifest: "str | None" = None
        self.kind: "str | None" = None
        self.key: "str | None" = None
        #: the delivering document's ``metadata.name`` (a manifest's rule file)
        self.object_name: "str | None" = None
        #: which object of kubectl's reading of the manifest delivers it,
        #: from 1 (a ``kind: List``'s items are objects of their own); None
        #: for a plain rule file
        self.document: "int | None" = None
        #: True for a file ``rule_files_in`` could not read as a manifest or a
        #: rule file (``keep_refusals``): ``problem`` is its readers' reason
        self.unread = False

    @property
    def documents(self) -> list:
        """The file's one document, in a list (``da-read``'s ``documents``)."""
        if self.problem is not None:
            raise RuleFileRefused(self.path, self.problem)
        return self._documents  # type: ignore[return-value]

    @property
    def groups(self) -> list:
        """The rule groups Prometheus loads from the file (``[]`` for an
        empty file)."""
        groups = self.documents[0].get("groups")
        return groups if isinstance(groups, list) else []

    def __repr__(self) -> str:
        state = f"problem={self.problem!r}" if self.problem is not None else "read"
        return f"RuleFile({self.path!r}, {state})"


class RuleFilesRefused(InputRefused):
    """At least one rule file is refused; ``results`` holds every file's
    :class:`RuleFile` (in the order given) and ``refused`` the refused ones."""

    def __init__(self, results: "list[RuleFile]") -> None:
        self.results = results
        self.refused = [r for r in results if r.problem is not None]
        lines = [f"{r.path}: {r.problem}" for r in self.refused]
        super().__init__(
            f"Prometheus' rule loader refuses {len(self.refused)} of {len(results)} "
            "rule file(s)", lines)


def prometheus_rule_file_results(paths: "Iterable[str | os.PathLike[str]]",
                                 binary: str | None = None) -> "list[RuleFile]":
    """Every rule file of *paths* as Prometheus loads it (``da-read
    prometheus-rules``, one run for all), one :class:`RuleFile` per path in
    the order given — refused ones included, each with its ``problem``.
    ``RuleFile.path`` is the path as given. A file that cannot be read is
    refused here, never handed to da-read: its ``problem`` is
    ``CANNOT_OPEN`` and the system's reason (#3943). For callers that
    report each refused file themselves; everyone else calls
    ``prometheus_rule_files``."""
    given = [os.fspath(p) for p in paths]
    if not given:
        return []
    resolved = da_read_binary(binary)
    if resolved:
        # #3943: a file that cannot be opened is refused here, with its
        # reason, and never handed to da-read (which answers it with no
        # answer at all); the others are read in one run.
        # Read in this thread, in the order given.
        return _rule_results_split(given, resolved, retry=True)
    return _rule_results_of(given, resolved, retry=False)


def _rule_results_split(given: "list[str]", resolved: str, *, retry: bool,
                        why: "list[str | None] | None" = None) -> "list[RuleFile]":
    """Every file of *given* Python cannot read (``_unopenable``, asked in
    the order given; *why* when already asked) as a refused
    :class:`RuleFile`, the others read in one ``_rule_results_of`` run
    (*retry* as there)."""
    if why is None:
        why = [_unopenable(os.path.abspath(p)) for p in given]
    opened = [p for p, w in zip(given, why) if w is None]
    read = iter(_rule_results_of(opened, resolved, retry=retry) if opened else [])
    return [RuleFile(p, None, w) if w is not None else next(read) for p, w in zip(given, why)]


def _rule_results_of(given: "list[str]", resolved: "str | None", *,
                     retry: bool) -> "list[RuleFile]":
    """One ``da-read prometheus-rules`` run on *given* (see
    :func:`prometheus_rule_file_results`).

    An exit 2 without the refusal document, with *retry*: Python reads every
    file of *given* again. ⛔ Python's open is the authority (see
    ``CANNOT_OPEN``); da-read's "cannot open" is only the signal to ask it.
    A file it cannot read now (gone since it was read: a race) is refused
    with ``CANNOT_OPEN``, and the others are handed to da-read once more —
    once: a second exit 2 without the document is the tool fault. When
    every file still reads, it is the tool fault at once."""
    # Absolute paths never start with `-`, so none is read as stdin.
    absolute = [os.path.abspath(p) for p in given]
    args = [_RULES_SUBCOMMAND, *absolute]
    proc, lines = _invoke(resolved, DA_READ_BINARY_NAME, DA_READ_ENV, "make da-read-build",
                          args, None)
    # rc 0 is "every file read"; rc 2 with the refusal document (`_refusal`:
    # its `answer` beside `files`) is "a file is refused". Anything else — rc
    # 2 without it (a usage error, a crash, a file it cannot open, an I/O
    # error, an older da-read), any other rc — is not an answer about the
    # files.
    out = _refusal(proc, beside="files")
    if out is None and proc.returncode == 2 and retry:
        why = [_unopenable(p) for p in absolute]
        if any(w is not None for w in why):
            # No fault is recorded for this run: the files are judged anew.
            return _rule_results_split(given, resolved, retry=False,  # type: ignore[arg-type]
                                       why=why)
    if out is None:
        if proc.returncode != 0:
            raise _no_answer(DA_READ_BINARY_NAME, args, proc, lines)
        out = _json(proc, DA_READ_BINARY_NAME, lines, args)
        if isinstance(out, dict) and REFUSAL_KEY in out:
            # the refusal's `answer` under exit 0: no one reading of the files
            _fault(DA_READ_BINARY_NAME, args, "bad_output")
            raise ConsumerReadError(
                f"{DA_READ_BINARY_NAME} exited 0 but printed the refusal's "
                f"\"{REFUSAL_KEY}\"", lines)
    files = out.get("files") if isinstance(out, dict) else None
    if not isinstance(files, list) or len(files) != len(given):
        _fault(DA_READ_BINARY_NAME, args, "stale")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} printed JSON without a \"files\" list of one entry per "
            "file (an older da-read? rebuild it)", lines)
    results = []
    for want, original, entry in zip(absolute, given, files):
        if not isinstance(entry, dict) or entry.get("path") != want:
            _fault(DA_READ_BINARY_NAME, args, "bad_output")
            raise ConsumerReadError(
                f"{DA_READ_BINARY_NAME} printed an entry that is not {want}'s", lines)
        problem, docs = entry.get("problem"), entry.get("documents")
        if problem is not None:
            if (not isinstance(problem, dict) or not isinstance(problem.get("message"), str)
                    or docs is not None):
                _fault(DA_READ_BINARY_NAME, args, "bad_output")
                raise ConsumerReadError(
                    f"{DA_READ_BINARY_NAME} printed a malformed problem for {want}", lines)
            results.append(RuleFile(original, None, problem["message"]))
        elif isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], dict):
            results.append(RuleFile(original, docs, None))
        else:
            _fault(DA_READ_BINARY_NAME, args, "bad_output")
            raise ConsumerReadError(
                f"{DA_READ_BINARY_NAME} printed neither documents nor a problem for {want}", lines)
    refused = any(r.problem is not None for r in results)
    if refused != (proc.returncode == 2):
        _fault(DA_READ_BINARY_NAME, args, "bad_output")
        raise ConsumerReadError(
            f"{DA_READ_BINARY_NAME} exited {proc.returncode} but its JSON "
            f"{'refuses' if refused else 'refuses no'} file", lines)
    return results


def require_read(results: "list[RuleFile]") -> "list[RuleFile]":
    """*results* when every file is read; :class:`RuleFilesRefused` (carrying
    them all) when any is refused. For a tool that must not go on past a
    rule file Prometheus would not load — a generator, say."""
    if any(r.problem is not None for r in results):
        raise RuleFilesRefused(results)
    return results


def prometheus_rule_files(paths: "Iterable[str | os.PathLike[str]]",
                          binary: str | None = None) -> "list[RuleFile]":
    """Every rule file of *paths* as Prometheus loads it, in the order given.
    Raises :class:`RuleFilesRefused` when Prometheus' loader refuses any of
    them (its ``results`` still holds every file's)."""
    return require_read(prometheus_rule_file_results(paths, binary))


def prometheus_rule_text_results(texts: "Iterable[tuple[str, str | bytes]]",
                                 binary: str | None = None) -> "list[RuleFile]":
    """Rule files held as text — the inner strings of a rules ConfigMap, say —
    as Prometheus loads them, all in one run of ``da-read prometheus-rules``.

    *texts* is ``(name, text)`` pairs; the result is one :class:`RuleFile`
    per pair, in order, whose ``path`` is that *name* (refused ones included,
    as ``prometheus_rule_file_results``). ``da-read`` takes standard input
    once, so the texts are written to files in a private temporary directory
    (mode 0700, removed before this returns) and handed over by path; nothing
    of the temporary paths is left in the result.

    A temporary directory or file that cannot be had (a full disk, a file-size
    limit, an unwritable TMPDIR) is :class:`ConsumerReadError` — the reading
    could not be had, as for a binary that is not there (#4296) — not an
    ``OSError`` for the crash handler. It names no temporary path: the
    directory is gone by the time the caller prints it. da-read did not run,
    so it is recorded as a tool fault (``exec_failed``): the generator
    service answers 503, not findings against the write it was judging.
    """
    pairs = [(name, text.encode("utf-8") if isinstance(text, str) else text)
             for name, text in texts]
    if not pairs:
        return []
    try:
        tmp_dir = tempfile.TemporaryDirectory(prefix="da-read-rules-")
    except OSError as e:
        _fault(DA_READ_BINARY_NAME, [_RULES_SUBCOMMAND], "exec_failed")
        raise ConsumerReadError(
            f"cannot create a temporary directory for da-read's rule files: "
            f"{e.strerror or e}") from e
    with tmp_dir as tmp:
        paths = []
        try:
            os.chmod(tmp, 0o700)   # mkdtemp's mode already; said here, not assumed
            for i, (_name, data) in enumerate(pairs):
                p = os.path.join(tmp, f"{i}.yml")
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                paths.append(p)
        except OSError as e:
            _fault(DA_READ_BINARY_NAME, [_RULES_SUBCOMMAND], "exec_failed")
            raise ConsumerReadError(
                f"cannot write da-read's rule files to a temporary directory: "
                f"{e.strerror or e}") from e
        results = prometheus_rule_file_results(paths, binary)
    out = []
    for (name, _data), r in zip(pairs, results):
        problem = None if r.problem is None else r.problem.replace(r.path, name)
        out.append(RuleFile(name, None if problem is not None else r.documents, problem))
    return out


#: ``_rule_file_declaration``'s answers.
RULE_FILE = "rule-file"
NOT_A_RULE_FILE = "not-a-rule-file"
UNDECIDED = "undecided"


def _documents_declare_rule_groups(docs: "list[Any]") -> bool:
    """Whether a reading *docs* sets out to be a rule file: one of the
    documents is a mapping with a ``groups`` key. ⛔ Only this module asks
    it: which files hold rule files is ``rule_files_in``'s answer, never a
    tool's own (``tests/shared/test_rule_file_classifier_is_one.py``)."""
    return any(isinstance(d, dict) and "groups" in d for d in docs)


def _rule_file_declaration(text: "str | bytes", binary: str | None = None) -> str:
    """Whether *text* — a ConfigMap data value — sets out to be a rule file,
    by its any-YAML reading (``da-crdecode --any-shape``: a rule file is no
    Kubernetes object, so the manifest reading would refuse every one).
    Three answers:

    * ``RULE_FILE`` — a document is a mapping with a ``groups`` key;
    * ``NOT_A_RULE_FILE`` — it reads, and no document has one (a recipe,
      an ``alertmanager.yml``);
    * ``UNDECIDED`` — that reading refuses the text, so it cannot say. This
      is not "no": sigs.k8s.io/yaml's conversion refuses some text
      Prometheus' rule loader reads (an annotation value ``.inf`` is +Inf to
      sigs.k8s.io/yaml and has no JSON; rulefmt reads the string ``".inf"``),
      and a broken rule file (a tab in its indentation) is refused by both."""
    try:
        docs = any_yaml_text_documents(text, binary)
    except InputRefused:
        return UNDECIDED
    return RULE_FILE if _documents_declare_rule_groups(docs) else NOT_A_RULE_FILE


def _configmap_value_is_rule_file(text: "str | bytes", crdecode_binary: str | None = None,
                                  read_binary: str | None = None) -> bool:
    """Whether a ConfigMap data value goes to the rule loader. ``RULE_FILE``
    does, ``NOT_A_RULE_FILE`` does not. An ``UNDECIDED`` value goes only when
    the rule loader loads a ``groups`` key from it.

    ⚠️ A limit, not a verdict: whether a data value IS a rule file is decided
    by its consumer — where the ConfigMap is mounted and which keys the
    Prometheus ``rule_files`` glob takes — and none of that is in the value.
    A ConfigMap also carries files that are no YAML at all (the Alertmanager
    templates of k8s/03-monitoring/configmap-alertmanager.yaml, which both
    readings refuse), so a value both readings refuse is taken for such a
    file. That is a silent skip: a rule file broken so badly that neither
    da-crdecode nor the rule loader reads it (a tab in its indentation, say)
    is not read and not reported when it sits in a ConfigMap — as on main,
    where PyYAML's parse error on a data value was passed over. A whole file
    is not judged this way (``rule_files_in``)."""
    decl = _rule_file_declaration(text, crdecode_binary)
    if decl != UNDECIDED:
        return decl == RULE_FILE
    (rf,) = prometheus_rule_text_results([("text", text)], read_binary)
    return rf.problem is None and _documents_declare_rule_groups(rf.documents)


#: The kinds whose documents deliver rule files to Prometheus.
RULE_FILE_KINDS = ("ConfigMap", "PrometheusRule")

#: The PrometheusRule CRD schema (its openAPIV3Schema), the one the
#: docs' CRD lint validates against (`make crd-schemas` vendors it from the
#: pinned upstream CRD; docs/schemas/crd/SOURCES.yaml). The da-tools image
#: ships it beside this module (SHIPS_WITH below).
PROMETHEUSRULE_SCHEMA = "PrometheusRule_v1.json"
#: What the da-tools image ships beside this module (scripts/tools/lint/
#: _shipped_set.py reads it): the PrometheusRule CRD schema
#: (#3426): a manifest is judged against it, and without it that fails closed.
SHIPS_WITH = ("docs/schemas/crd/monitoring.coreos.com/PrometheusRule_v1.json",)
_PROMETHEUSRULE_SCHEMA_IN_REPO = ("docs", "schemas", "crd", "monitoring.coreos.com",
                                  PROMETHEUSRULE_SCHEMA)
_SCHEMA_CACHE: "dict[str, dict]" = {}


def _prometheusrule_schema() -> dict:
    """The vendored PrometheusRule schema: beside this module (the image),
    else under the repo root above it. Raises ConsumerReadError when it is in
    neither place — no shape is then judged, and that is no answer."""
    if PROMETHEUSRULE_SCHEMA in _SCHEMA_CACHE:
        return _SCHEMA_CACHE[PROMETHEUSRULE_SCHEMA]
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(here, PROMETHEUSRULE_SCHEMA)]
    d = here
    while True:
        candidates.append(os.path.join(d, *_PROMETHEUSRULE_SCHEMA_IN_REPO))
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    for c in candidates:
        if os.path.isfile(c):
            with open(c, encoding="utf-8") as fh:
                _SCHEMA_CACHE[PROMETHEUSRULE_SCHEMA] = json.load(fh)
            return _SCHEMA_CACHE[PROMETHEUSRULE_SCHEMA]
    raise ConsumerReadError(f"the PrometheusRule CRD schema ({PROMETHEUSRULE_SCHEMA}) was "
                            "not found beside _lib_consumer_read.py or under "
                            + "/".join(_PROMETHEUSRULE_SCHEMA_IN_REPO))


_JSON_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}

#: A ConfigMap's top-level fields (k8s.io/api core/v1 ConfigMap: TypeMeta,
#: ObjectMeta, Immutable, Data, BinaryData). Any other top-level key is an
#: unknown field, which ``kubectl apply`` (``--validate=strict``, the
#: default) refuses: ``strict decoding error: unknown field "<name>"``.
CONFIGMAP_FIELDS = ("apiVersion", "kind", "metadata", "data", "binaryData", "immutable")


def binary_data_bytes(value: Any) -> bytes:
    """A ConfigMap ``binaryData`` value's bytes, decoded as the API server
    decodes a ``[]byte`` field: Go's ``encoding/json`` uses
    ``base64.StdEncoding``, whose decoder skips ``\\r`` and ``\\n`` (a value
    folded over lines is read) and refuses every other character outside the
    standard alphabet and its ``=`` padding. Raises ``binascii.Error`` /
    ``ValueError`` for a value it refuses (and for a value that is not a
    string)."""
    if not isinstance(value, str):
        raise ValueError(f"a binaryData value is {type(value).__name__}, not a string")
    return base64.b64decode(value.replace("\r", "").replace("\n", ""), validate=True)


def rule_object_problem(doc: "dict[str, Any]") -> "str | None":
    """Why the API server would refuse the ConfigMap or PrometheusRule *doc*
    (one Kubernetes object of kubectl's reading) as a whole, or None — the
    one judgement of these two kinds' shape (#3426); None for another kind.

    * Both: ``metadata.name`` must be a non-empty string (kubectl: "resource
      name may not be empty").
    * ConfigMap (its Go type, k8s.io/api core/v1): a top-level key that is
      not one of its fields (``CONFIGMAP_FIELDS``) is an unknown field, which
      the API server's strict field validation refuses with ``strict
      decoding error: unknown field "<name>"`` — a data key written one
      indent short (``rules.yml: |`` beside ``data:``) is one. ``data`` is
      a ``map[string]string`` and ``binaryData`` a ``map[string][]byte``, so
      either, when present and not null, must be a mapping, and no key may be
      in both (k8s.io/kubernetes pkg/apis/core/validation,
      ``ValidateConfigMap``, which checks it in its ``data`` loop:
      ``data[<key>]: Invalid value: "<key>": duplicate of key present in
      binaryData`` — kubelet would serve the ``data`` one, but the API
      server never takes the object). (A value of the wrong type is a
      per-key problem of its rule file.)
    * PrometheusRule (the vendored CRD schema, ``PROMETHEUSRULE_SCHEMA``):
      every key the schema ``required`` must be there; a top-level key the
      schema's ``properties`` does not name is an unknown field, which
      ``kubectl apply`` (``--validate=strict``, the default) refuses — the
      API server's strict field validation prunes it and answers
      ``strict decoding error: unknown field "groups"`` (measured with
      apiextensions-apiserver v0.37.0's pruning on this schema); a
      top-level property of the wrong JSON type (``spec`` not a mapping) is
      refused by the schema's ``type``. Below the top level the rule loader
      judges ``spec``."""
    kind = doc.get("kind")
    if kind not in RULE_FILE_KINDS:
        return None
    # *doc* is one of kubectl's reading (every caller passes
    # kubernetes_documents' output): `metadata` is a mapping or null, its
    # `name` a string or null (#3490).
    meta = doc.get("metadata")
    name = meta.get("name") if isinstance(meta, dict) else None
    if not name:
        return f"a {kind} with no string metadata.name (kubectl: resource name may not be empty)"
    if kind == "ConfigMap":
        unknown = sorted(k for k in doc if k not in CONFIGMAP_FIELDS)
        if unknown:
            fields = ", ".join(f'unknown field "{k}"' for k in unknown)
            return (f"ConfigMap {name}: the API server refuses it (strict decoding error: "
                    f"{fields}; a ConfigMap has no such top-level field — a data key goes "
                    "under data, indented)")
        for field in ("data", "binaryData"):
            value = doc.get(field)
            if value is not None and not isinstance(value, dict):
                return (f"ConfigMap {name}: its {field} is {type(value).__name__}, not a "
                        f"mapping (a ConfigMap's {field} is a map of key to "
                        f"{'string' if field == 'data' else 'base64'})")
        both = sorted(set(doc.get("data") or {}) & set(doc.get("binaryData") or {}))
        if both:
            return (f"ConfigMap {name}: the API server refuses it (data[{both[0]}]: Invalid "
                    f"value: \"{both[0]}\": duplicate of key present in binaryData — a key "
                    "is in data or in binaryData, not both)")
        return None
    schema = _prometheusrule_schema()
    props = schema.get("properties") or {}
    unknown = sorted(k for k in doc if k not in props)
    if unknown:
        fields = ", ".join(f'unknown field "{k}"' for k in unknown)
        return (f"PrometheusRule {name}: the API server refuses it (strict decoding error: "
                f"{fields}; the CRD schema has no such top-level field — rule groups go "
                "under spec)")
    missing = [k for k in schema.get("required") or [] if doc.get(k) is None]
    if missing:
        return f"PrometheusRule {name}: {', '.join(missing)}: Required value (the CRD schema)"
    for key, sub in props.items():
        want = _JSON_TYPES.get(sub.get("type") if isinstance(sub, dict) else None)
        if want is not None and key in doc and doc[key] is not None \
                and not isinstance(doc[key], want):
            return (f"PrometheusRule {name}: {key} in body must be of type {sub['type']} "
                    f"(the CRD schema), not {type(doc[key]).__name__}")
    return None


class _ObjectRefused(Exception):
    """A rule-file-delivering object the API server would refuse
    (``rule_object_problem``)."""


def _manifest_keyed(path: str, docs: "list[Any]", only_declared: bool,
                    crdecode_binary: str | None, binary: str | None) -> "list[Any]":
    """The rule files the documents *docs* of the manifest *path* (kubectl's
    reading, every one an object) deliver, before the rule loader reads them
    (see ``manifest_rule_file_results``)."""
    keyed: "list[Any]" = []
    for i, doc in enumerate(docs, start=1):   # each a Kubernetes object
        kind = doc["kind"]
        # An object the API server would refuse makes the file unreadable,
        # not one without rule files.
        problem = rule_object_problem(doc)
        if problem is not None:
            raise _ObjectRefused(f"object {i} of kubectl's reading: {problem}")
        if kind not in RULE_FILE_KINDS:
            continue
        name = doc["metadata"]["name"]
        if kind == "PrometheusRule":
            keyed.append((path, kind, "spec", json.dumps(doc["spec"]), None, name, i))
        elif kind == "ConfigMap":
            data = doc.get("data") or {}
            for key, value in data.items():
                if isinstance(value, str):
                    if only_declared and not _configmap_value_is_rule_file(
                            value, crdecode_binary, binary):
                        continue
                    keyed.append((path, kind, key, value, None, name, i))
                else:
                    keyed.append((path, kind, key, None,
                                  "a ConfigMap data value must be a string", name, i))
            bdata = doc.get("binaryData") or {}
            for key, value in bdata.items():
                try:
                    text = binary_data_bytes(value).decode("utf-8")
                except (ValueError, UnicodeDecodeError, binascii.Error):
                    keyed.append((path, kind, key, None,
                                  "binaryData value is not base64 of UTF-8 text", name, i))
                else:
                    if only_declared and not _configmap_value_is_rule_file(
                            text, crdecode_binary, binary):
                        continue
                    keyed.append((path, kind, key, text, None, name, i))
    return keyed


def _read_keyed(keyed: "list[Any]", binary: str | None) -> "list[RuleFile]":
    """The rule loader's reading of every keyed rule file, all in one run."""
    readable = [(f"{p}#{k}", t) for p, _kind, k, t, _, _n, _i in keyed if t is not None]
    read = iter(prometheus_rule_text_results(readable, binary))
    out = []
    for path, kind, key, text, problem, name, number in keyed:
        r = next(read) if text is not None else RuleFile(f"{path}#{key}", None, problem)
        r.manifest, r.kind, r.key, r.object_name = path, kind, key, name
        r.document = number
        out.append(r)
    return out


def manifest_rule_file_results(paths: "Iterable[str | os.PathLike[str]]", *,
                               only_declared: bool = False,
                               crdecode_binary: str | None = None,
                               binary: str | None = None) -> "list[RuleFile]":
    """The rule files the Kubernetes manifests at *paths* deliver to
    Prometheus, as Prometheus loads them — for files a caller KNOWS are
    manifests (a file that may be a plain rule file goes to
    ``rule_files_in``). Each manifest is read the way kubectl reads it
    (``da-crdecode``; a ``kind: List`` as its items); then, all in one
    ``da-read prometheus-rules`` run:

    * every ``data`` value and every ``binaryData`` value (base64, UTF-8) of a
      ``kind: ConfigMap`` document — the files a mounted ConfigMap holds;
    * the ``spec`` of a ``kind: PrometheusRule`` document (as JSON, which is
      YAML) — the rule file the Prometheus Operator writes from it.

    One :class:`RuleFile` per (manifest, key), in file order, with
    ``manifest`` / ``kind`` / ``key`` / ``object_name`` (the document's
    ``metadata.name``) set (``key`` is the data key, or ``spec`` for a
    PrometheusRule) and ``path`` ``<manifest>#<key>``. A value that cannot be
    a file (a data value that is not a string; ``binaryData`` that is not
    base64 of UTF-8) is a :class:`RuleFile` with that problem. Documents of
    other kinds are not read. With *only_declared*, a ConfigMap value is read
    only when it sets out to be a rule file (a ``groups`` key in its YAML
    reading, or — when no YAML reading reads it — in the rule loader's) — for
    a ConfigMap that may also carry other files (an Alertmanager template);
    without it every value is a rule file and one that is not is refused.
    Raises :class:`InputRefused` naming the manifest when kubectl's reading
    refuses it — a document in it that is no Kubernetes object (a top-level
    list, a mapping with no ``kind``), or a ``kind: List`` item kubectl would
    not apply, included (#3426): no document of a manifest is passed over
    because of its shape — and when a ConfigMap or PrometheusRule in it is
    one the API server would refuse (``rule_object_problem``: a ``data`` that
    is no mapping, a PrometheusRule with a top-level ``groups`` or no
    ``spec``), never taken for one with no rule files.
    """
    keyed: "list[Any]" = []
    for path in paths:
        path = os.fspath(path)
        try:
            docs = kubernetes_documents(path, binary=crdecode_binary)
        except InputRefused as e:
            raise InputRefused(f"{path}: {e}", e.stderr_lines) from e
        try:
            keyed += _manifest_keyed(path, docs, only_declared, crdecode_binary, binary)
        except _ObjectRefused as e:
            raise InputRefused(f"{path}: the API server would refuse it", [str(e)]) from e
    return _read_keyed(keyed, binary)


class RuleFileSourcesRefused(InputRefused):
    """Files ``rule_files_in`` cannot tell the rule files of: no reader reads
    them as a manifest or as a rule file. ``files`` is ``[(path, reason)]``,
    every such file, in the order given; ``stderr_lines`` names each."""

    def __init__(self, files: "list[tuple[str, str]]") -> None:
        super().__init__(f"{len(files)} file(s) no reader reads as a Kubernetes manifest "
                         "or a rule file", [f"{p}: {why}" for p, why in files])
        self.files = list(files)


#: What a tool whose files are chosen by its caller (a CLI taking files and
#: directories) adds to the reason a file is refused: the file was chosen by
#: path, so leaving it out is the caller's call, by path (#3426).
EXCLUDE_HINT = "if it is no rule file, leave it out with --exclude"


def rule_files_in(paths: "Iterable[str | os.PathLike[str]]", *,
                  only_declared: bool = True,
                  keep_refusals: bool = False,
                  crdecode_binary: str | None = None,
                  binary: str | None = None) -> "dict[str, list[RuleFile]]":
    """⛔ THE one answer to "which rule files does each file hand to
    Prometheus" (#3426). No tool decides it from a reading of its own.

    ⛔ Which files are read is the CALLER's declaration, by path
    (``files_to_read``'s ``--exclude``, a lint's glob list): every path given
    here is taken to be a rule file source, and one that turns out to be
    neither a manifest nor a rule file is refused, named — never taken for a
    file "with no rule files". Nothing here judges from a file's content that
    it is not meant to be read (#3426: no content test told a manifest with
    no ``kind`` or a rule pack with ``grups:`` from a Chart.yaml).

    Each path (keyed ``os.fspath(path)``, in the order given) is read:

    1. as the Kubernetes manifest kubectl reads (``da-crdecode``; a
       ``kind: List`` is its items): its rule files are its ConfigMaps'
       ``data`` / ``binaryData`` values and its PrometheusRules' ``spec``
       (``manifest_rule_file_results``, *only_declared* as there). A manifest
       kubectl reads whose objects are of other kinds (a Deployment) hands
       Prometheus no rule file (``[]``): it is read, as kubectl reads it,
       and holds none. A file with no object at all (empty, comments only,
       ``---`` only, a List with no items) is refused, as kubectl refuses
       it ("no objects passed to apply"). A ConfigMap or PrometheusRule the API server would
       refuse (``rule_object_problem``) makes the file refused.
    2. When that reading refuses it: with the any-YAML reading
       (``da-crdecode --any-shape``). A file with a document that is a
       mapping with a ``groups`` key is a plain rule file (one
       :class:`RuleFile`, ``kind`` / ``key`` None, ``manifest`` the path);
       the rule loader gives the verdict on its content (a second document,
       say). Any other file is refused, with kubectl's reason.
    3. When that reading refuses it too (sigs.k8s.io/yaml has no JSON for an
       annotation value ``.inf``, say): Prometheus' rule loader decides. A
       file it reads ``groups`` from is a rule file; any other is refused.

    A file that cannot be read is refused before any of these, its reason
    ``CANNOT_OPEN`` and the system's (#3943).

    Refused files — every one, each with its readers' reason — raise
    :class:`RuleFileSourcesRefused`; with *keep_refusals* each is instead a
    :class:`RuleFile` with that ``problem`` and ``unread`` True, for a caller
    that reports per file. A rule file the rule loader refuses is a
    :class:`RuleFile` with its ``problem`` either way (``require_read``
    raises on it). Raises :class:`ConsumerReadError` when a binary cannot
    be had."""
    keys = [os.fspath(p) for p in paths]
    out: "dict[str, list[RuleFile]]" = {p: [] for p in keys}
    if not keys:
        return out
    refused: "dict[str, str]" = {}
    if resolve_binary(crdecode_binary, CRDECODE_ENV, CRDECODE_BINARY_NAME):
        # #3943: a file that cannot be read is refused once, with its own
        # reason, and no reader is asked about it (no binary: its "not
        # found" comes first, from the reading below).
        for p in keys:
            why = _unopenable(os.path.abspath(p))
            if why is not None:
                refused[p] = why
    readable = [p for p in keys if p not in refused]
    manifests = kubernetes_documents_of(readable, crdecode_binary, keep_refusals=True)
    not_manifests = []
    for p in readable:
        if isinstance(manifests[p], _Unopenable):   # gone since it was read
            refused[p] = manifests[p].why
        elif isinstance(manifests[p], ConsumerReadError):
            not_manifests.append(p)
    as_yaml = any_yaml_documents_of(not_manifests, crdecode_binary, keep_refusals=True)
    plain, undecided = [], []
    for p in not_manifests:
        docs = as_yaml[p]
        if isinstance(docs, _Unopenable):
            refused[p] = docs.why
        elif isinstance(docs, ConsumerReadError):
            undecided.append(p)
        elif _documents_declare_rule_groups(docs):
            plain.append(p)
        else:
            refused[p] = (f"kubectl's reading refuses it ({_reason(manifests[p])}), and it is "
                          "no rule file (no document is a mapping with a `groups` key)")
    keyed: "list[Any]" = []
    for p in keys:
        if p not in manifests or isinstance(manifests[p], ConsumerReadError):
            continue
        if not manifests[p]:
            # Empty, comments only, `---` only, a List with no items: no
            # object and no rule group. kubectl refuses to apply it.
            refused[p] = ("kubectl's reading finds no object in it (kubectl: no objects "
                          "passed to apply), and it is no rule file (no `groups`)")
            continue
        try:
            keyed += _manifest_keyed(p, manifests[p], only_declared, crdecode_binary, binary)
        except _ObjectRefused as e:
            refused[p] = f"the API server would refuse it: {e}"
    for rf in _read_keyed(keyed, binary):
        out[rf.manifest].append(rf)
    for p, rf in zip(plain, prometheus_rule_file_results(plain, binary)):
        rf.manifest = p
        out[p].append(rf)
    for p, rf in zip(undecided, prometheus_rule_file_results(undecided, binary)):
        if rf.problem is None and _documents_declare_rule_groups(rf.documents):
            rf.manifest = p
            out[p].append(rf)
            continue
        loader = (f"Prometheus' rule loader refuses it: {rf.problem}" if rf.problem is not None
                  else "Prometheus' rule loader finds no `groups` in it")
        refused[p] = (f"neither kubectl's reading ({_reason(manifests[p])}) nor the "
                      f"any-YAML reading ({_reason(as_yaml[p])}) reads it; {loader}")
    if refused and not keep_refusals:
        raise RuleFileSourcesRefused([(p, refused[p]) for p in keys if p in refused])
    for p, why in refused.items():
        rf = RuleFile(p, None, why)
        rf.manifest, rf.unread = p, True
        out[p] = [rf]
    return out


#: The suffixes a directory given to ``files_to_read`` is walked for,
#: compared without regard to case (``.YAML`` and ``.Yml`` are YAML too).
YAML_SUFFIXES = (".yaml", ".yml")

#: What ``files_to_read`` looks for, as the refusal of a selection that
#: chose nothing names it (the *wanted* of ``_lib_input.refuse_empty``):
#: ``lint --ci`` and ``onboard --rule-files`` say it in one wording (#3463).
FILES_TO_READ_WANTED = (" / ".join("*" + x for x in YAML_SUFFIXES)
                        + " files (any case) under the directories given, less --exclude")


def _is_yaml_name(name: str) -> bool:
    """Whether *name* ends in a YAML suffix, any case — a name that IS the
    suffix (``.yaml``) included, as Go's ``pkg/confdname.SplitCarrier``
    has it (``os.path.splitext`` would call ``.yaml`` a name with no
    suffix). Pinned to the name table's ``yaml_extension`` column by
    ``test_is_hidden_agrees_with_the_go_name_table``."""
    return name.lower().endswith(YAML_SUFFIXES)


class SourcesUnlisted(RuleFileSourcesRefused):
    """Entries ``files_to_read`` / ``rule_pack_files`` would have chosen but
    cannot read — a dangling symlink, a FIFO or other non-regular file with
    a YAML suffix, a directory that cannot be listed — or (in rule-packs/)
    a YAML file the declaration does not cover. Each is named, never
    skipped (#3426)."""

    def __init__(self, files: "list[tuple[str, str]]") -> None:
        InputRefused.__init__(self, f"{len(files)} rule-file source entry/entries cannot "
                              "be chosen to read", [f"{p}: {why}" for p, why in files])
        self.files = list(files)

class EverythingExcluded(InputRefused):
    """``--exclude`` left no file to read: the files found were all
    excluded. A run that reads nothing because of its own exclusions is no
    clean run (#3426)."""

    def __init__(self, found: int, patterns: "list[str]") -> None:
        super().__init__(
            f"--exclude left no file to read: {found} file(s) found, every one excluded "
            f"by {', '.join(repr(p) for p in patterns)}")
        self.found = found


def excluded(pattern: str, name: str, relative: str) -> bool:
    """Whether the ``--exclude`` *pattern* leaves out a file whose file name
    is *name* and whose path relative to the directory it was found under
    (or, for a file given as such, its path as given) is *relative*, POSIX
    separators. A pattern with no ``/`` is matched against the file name
    (``Chart.yaml``, ``*-values.yaml``: at any depth); a pattern with a ``/``
    against the relative path (``recipes/*``). ``fnmatch.fnmatchcase``:
    case-sensitive, and ``*`` also matches ``/`` (``recipes/*`` takes
    ``recipes/a/b.yaml`` too)."""
    if "/" in pattern:
        return fnmatch.fnmatchcase(relative, pattern)
    return fnmatch.fnmatchcase(name, pattern)


#: Why a symlinked directory under a walked target is named, not walked.
_DIR_SYMLINK = "a symlink to a directory is not followed; give its target instead"

#: Why a YAML file under a hidden path of a walked target is named.
_UNDER_HIDDEN = ("under a hidden path (a name starting with `.`), not read; to read it "
                 "give it as a target, else leave it out with --exclude")


def _is_hidden(name: str) -> bool:
    """Whether the walk passes the base name *name* over: it starts with
    ``.``. Go's ``pkg/confdname.IsHidden``, the exporter's conf.d walk —
    rule-file sources are no conf.d, but a directory is walked by the same
    rule, so a ConfigMap mount reads the same files in both.

    ⛔ The one name rule Python keeps (a second copy of Go's). What keeps it
    equal to Go is ``tests/shared/test_lib_consumer_read_rule_texts.py``'s
    ``test_is_hidden_agrees_with_the_go_name_table``: every row of the name
    table Go's matrix test owns (``tests/_confd_name_table.py``) is asked
    here and must answer the row's ``hidden``."""
    return name.startswith(".")


def _has_hidden_segment(relative: str) -> bool:
    """Whether any segment of the POSIX path *relative* (relative to a
    walked target) is hidden (``_is_hidden``). A ``.`` segment is the
    target itself, not a hidden name; ``..`` is (a path leaving the target
    is read by no walk). Go's ``pkg/confdname.HasHiddenSegment``."""
    return any(seg != "." and _is_hidden(seg) for seg in relative.split("/"))


def _dir_symlink_problem(link: str, root_real: str, on_hidden_path: bool) -> "str | None":
    """Why the symlink to a directory *link*, under a walked tree whose
    real path is *root_real*, must be named — or None when nothing behind
    it can be lost. It is never followed (a loop, a walk out of the tree).
    *on_hidden_path*: the link's own name is hidden, or a directory above
    it (below the tree) is.

    A link on no hidden path: the rule of Go's
    ``dirLinkTargetIsWalked`` (``pkg/config/tree_scan.go``). A target that
    resolves to a directory the walk reaches by itself — inside the tree,
    no hidden segment on its path relative to the tree (``current ->
    team-b`` next to a real ``team-b/``; ``loop -> .``) — is passed over:
    its content is read by its real path. A target outside the tree, one
    that does not resolve (a loop of links), or one whose path passes a
    hidden segment (kubelet's ``items[].path`` projection ``team-a ->
    ..data/team-a``, which resolves into ``..2024_01_01/``) is named.

    A link on a hidden path (kubelet's ``..data -> ..2024_01_01/``): a
    target inside the tree is passed over — the YAML under it is held to
    the hidden-path rule of ``_walk_yaml`` by its real path. ⛔ A target
    outside the tree or one that does not resolve is named. That is
    stricter than Go on purpose: the exporter passes every hidden name over
    in silence, but this walk skips no file without a word."""
    try:
        target = os.path.realpath(link, strict=True)
    except (OSError, RuntimeError):
        return f"{_DIR_SYMLINK} (it does not resolve)"
    relative = pathlib.Path(os.path.relpath(target, root_real)).as_posix()
    if relative == ".":
        return None
    if relative == ".." or relative.startswith("../"):
        return _DIR_SYMLINK
    if on_hidden_path or not _has_hidden_segment(relative):
        return None
    return f"{_DIR_SYMLINK} (its target is under a hidden path, which is not read)"


def _not_regular(path: str) -> str:
    """Why *path* — an entry that exists as a link or a node but is no
    regular file or directory — cannot be read."""
    return ("a dangling symlink" if os.path.islink(path) and not os.path.exists(path)
            else "not a regular file")


class _Walk(NamedTuple):
    """What ``_walk_yaml`` finds under one directory target. ``files`` and
    ``hidden`` are ``(path, path relative to the target)``; ``problems`` is
    ``(path, why)``."""
    files: "list[tuple[str, str]]"
    problems: "list[tuple[str, str]]"
    hidden: "list[tuple[str, str]]"


def _walk_yaml(root: str) -> _Walk:
    """Every entry under the directory *root*, sorted into what is read,
    what cannot be read, and what is hidden.

    ⛔ Every entry goes through ONE classification — a YAML name
    (``_is_yaml_name``), then a regular file or not — and whether its path
    is hidden only decides where the answer goes:

    * ``files``: a regular YAML file (or a link to one) with no hidden
      segment on its path relative to *root* — ``_has_hidden_segment``, Go's
      conf.d walk rule. *root* itself is never judged by its name.
    * ``hidden``: a regular YAML file on a hidden path — a hidden file, or
      any file under a hidden directory. ``files_to_read`` names each one
      no chosen file reads by its real path (kubelet's
      ``..2024_01_01/r.yaml`` is read as ``r.yaml``; a ``.hidden/x.yaml`` is
      read by nothing).
    * ``problems``: a YAML entry that is not a regular file (a dangling
      symlink, a FIFO) — hidden or not, it cannot be read either way; a
      directory that cannot be listed; a symlink to a directory
      ``_dir_symlink_problem`` names. A symlinked directory is never
      followed (a loop, or a walk out of the tree), on a hidden path too."""
    files: "list[tuple[str, str]]" = []
    problems: "list[tuple[str, str]]" = []
    hidden: "list[tuple[str, str]]" = []
    root_real = os.path.realpath(root)

    def unlisted(err: OSError) -> None:
        problems.append((err.filename or root, f"cannot list this directory: {err.strerror}"))

    def rel(path: str) -> str:
        return pathlib.Path(os.path.relpath(path, root)).as_posix()

    # Top-down, as `os.walk` walked it (#3446: every listing is `_list`): a
    # directory that cannot be listed is named and not walked; a symlink to
    # a directory is never entered.
    pending = [root]
    while pending:
        d = pending.pop()
        try:
            entries = _list(d)
        except OSError as err:
            unlisted(err)
            continue
        in_hidden = d != root and _has_hidden_segment(rel(d))
        below = []
        for n in entries:
            f = os.path.join(d, n)
            if os.path.isdir(f):
                if not os.path.islink(f):
                    below.append(f)
                    continue
                why = _dir_symlink_problem(f, root_real, in_hidden or _has_hidden_segment(n))
                if why is not None:
                    problems.append((f, why))
                continue
            if not _is_yaml_name(n):
                continue
            if not os.path.isfile(f):
                problems.append((f, _not_regular(f)))
            elif in_hidden or _is_hidden(n):
                hidden.append((f, rel(f)))
            else:
                files.append((f, rel(f)))
        pending.extend(reversed(below))
    return _Walk(files, problems, hidden)


def files_to_read(targets: "Iterable[str | os.PathLike[str]]",
                  exclude: "Iterable[str]" = ()) -> "list[str]":
    """⛔ The one answer to "which files does a rule-file CLI read" (#3426):
    ``lint``, ``silencer-drift-check --rule-source`` and ``onboard
    --rule-files`` all take their files from here, so their ``--exclude``
    means one thing.

    A target that is a file is read as given, whatever its suffix or name
    (``.github/x.yaml`` too). A directory is walked (``_walk_yaml``),
    recursively, for files whose suffix is ``.yaml`` or ``.yml`` in any
    case (``YAML_SUFFIXES``) — ⛔ by the exporter's conf.d walk rule
    (Go's ``pkg/confdname.IsHidden``): no file or directory with a hidden
    name (starting with ``.``) below the target is read, judged on the
    path relative to the target, so the target itself is never judged by
    its name (a ConfigMap mount's ``..data`` given as such is walked). A
    kubelet ConfigMap mount (``..2024_01_01/r.yaml``, ``..data ->
    ..2024_01_01``, ``r.yaml -> ..data/r.yaml``) is therefore read once, as
    ``r.yaml``: the path reported is the one the user sees. A YAML file on
    a hidden path that no chosen file reaches by its real path (a
    ``.hidden/x.yaml``) is named, never skipped in silence: give it as a
    target to read it, or leave it out with *exclude*. Two non-hidden
    names for one file (two symlinks) are each read, as the exporter reads
    them.

    ⚠️ Two cases name a file on purpose (the safe direction): while kubelet
    swaps a ConfigMap mount, two ``..<timestamp>/`` payloads exist for a
    moment and the old one's files, which no visible name reads any more,
    are named (transient; a re-run passes); and an *exclude* that leaves out
    the visible path reading a hidden file (``r.yaml``) leaves that file
    (``..2024_01_01/r.yaml``) read by nothing, so it is named — exclude it
    too (a pattern with no ``/``, ``r.yaml``, takes both).

    A file any *exclude* pattern matches (``excluded``: relative to the
    directory target it was found under) is left out and not read. Returns
    the paths, sorted, each once. A target that is not there at all
    (``os.path.lexists`` false) adds nothing: callers check their targets
    first; a target that is there but neither a directory nor a regular
    file (a dangling symlink a glob returned, a FIFO) is named like an
    entry of a walked directory.

    Raises :class:`SourcesUnlisted` naming every entry that would be
    chosen but cannot be read (a dangling symlink, a non-regular file, a
    symlink to a directory ``_dir_symlink_problem`` names — not followed —
    a directory that cannot be listed, a YAML file on a hidden path no
    chosen file reaches), unless an *exclude* pattern leaves it out;
    :class:`EverythingExcluded` when entries were found — readable or not
    — and *exclude* left none of them."""
    patterns = list(exclude)
    chosen: "set[str]" = set()
    problems: "list[tuple[str, str]]" = []
    hidden: "list[tuple[str, str]]" = []
    found = 0

    def kept(f: str, relative: str) -> bool:
        return not any(excluded(pat, os.path.basename(f), relative) for pat in patterns)

    for target in targets:
        t = os.fspath(target)
        if os.path.isdir(t):
            walk = _walk_yaml(t)
            candidates, unread = walk.files, walk.problems
            hidden.extend(walk.hidden)
        elif os.path.isfile(t):
            candidates, unread = [(t, pathlib.Path(t).as_posix())], []
        elif os.path.lexists(t):
            candidates, unread = [], [(t, _not_regular(t))]
        else:
            continue
        for f, relative in candidates:
            found += 1
            if kept(f, relative):
                chosen.add(f)
        for f, why in unread:
            found += 1
            relative = (pathlib.Path(t).as_posix() if f == t
                        else pathlib.Path(os.path.relpath(f, t)).as_posix())
            if kept(f, relative):
                problems.append((f, why))
    # In a fixed order (#3797): each realpath is a look at the files, and
    # the fault-injection gate replays a run by the order of its looks.
    read_real = {os.path.realpath(f) for f in sorted(chosen)}
    for f, relative in dict.fromkeys(hidden):  # overlapping targets find one twice
        if os.path.realpath(f) in read_real:
            continue
        found += 1
        if kept(f, relative):
            problems.append((f, _UNDER_HIDDEN))
    if problems:
        raise SourcesUnlisted(sorted(set(problems)))
    if found and not chosen and patterns:
        raise EverythingExcluded(found, patterns)
    return sorted(chosen)


class _FilesToRead:
    """``select`` of a declared input whose every value is a rule file or a
    directory of them (`_lib_input.add_input`, a gatherer, #3901):
    :func:`files_to_read` of the values — ``lint``'s paths, ``onboard
    --rule-files``, ``silencer-drift-check --rule-source``."""

    wanted = FILES_TO_READ_WANTED

    @staticmethod
    def gather(targets: "Iterable[str]", exclude: "Iterable[str]" = ()) -> "list[str]":
        return files_to_read(targets, exclude)

    @staticmethod
    def problems(exc: BaseException) -> "list[tuple[str | None, str]] | None":
        """`files_to_read`'s refusal as ``[(path, why)]`` — each entry it
        could not choose — or one ``(None, text)`` for a refusal naming no
        entry (``--exclude`` left nothing); None when *exc* is not one."""
        if isinstance(exc, SourcesUnlisted):
            return [(p, f"cannot be chosen to read: {why}") for p, why in exc.files]
        if isinstance(exc, EverythingExcluded):
            return [(None, str(exc))]
        return None


#: The one such selector (#3901).
FILES_TO_READ = _FilesToRead()


# --- Where this repo ships rule files: the one declaration (#3438) ----------


class RuleSource(NamedTuple):
    """One directory this repo ships rule files from, declared by path.

    ``directory`` is POSIX, relative to the repo root. Its rule files are
    the top-level files whose name matches one of ``rule_files``
    (``fnmatchcase``, the whole name); ``not_rule_files`` names every other
    top-level YAML file there — declared not to be rule files, not judged
    by content. A top-level entry with a YAML suffix in any case
    (``YAML_SUFFIXES``) that is neither is refused (:class:`SourcesUnlisted`),
    so a rule file named another way — ``.YAML`` included — cannot slip past.
    Subdirectories are not listed: what sits there is no declared rule file
    (the repo's coverage tripwire, ``scripts/tools/lint/_rule_tripwire.py``,
    names one that looks like rules)."""

    directory: str
    rule_files: "tuple[str, ...]"
    not_rule_files: "tuple[str, ...]"

    # ⛔ #3471: every tool that picks, names or writes a file of this family
    # goes through these — no tool spells `rule-pack-*.yaml`,
    # `configmap-rules-` or `da-rule-pack-` itself
    # (tests/shared/test_rule_source_globs_declared_once.py). Each
    # ``rule_files`` glob has exactly one ``*``, and they share what comes
    # before it (tests pin both).

    @property
    def prefix(self) -> str:
        """What a rule file name of this source starts with, before the
        ``*`` of its globs (``rule-pack-``)."""
        return self.rule_files[0].split("*", 1)[0]

    def member(self, name: "str | os.PathLike[str]") -> "str | None":
        """What the ``*`` stands for in the file name *name* (a path: its
        last component) — the pack a rule file carries:
        ``rule-pack-redis.yml`` → ``redis`` — or None when *name* matches
        none of ``rule_files`` (``fnmatchcase``, as listing does)."""
        base = os.path.basename(os.fspath(name))
        for glob in self.rule_files:
            head, tail = glob.split("*")
            if fnmatch.fnmatchcase(base, glob):
                return base[len(head):len(base) - len(tail)]
        return None

    def file_name(self, member: str) -> str:
        """The file name this source declares for *member*, by its first
        ``rule_files`` glob (``redis`` → ``configmap-rules-redis.yaml``):
        the name a generator gives the copy it writes, derived from the
        declaration so that it is a declared rule file. Raises
        :class:`ValueError` for a *member* that would make no file name of
        this source, or another member's (a path separator in it)."""
        name = self.rule_files[0].replace("*", member, 1)
        if "/" in member or os.sep in member or self.member(name) != member:
            raise ValueError(f"{member!r} makes no {self.directory} rule file name "
                             f"({self.rule_files[0]})")
        return name

    def file_stem(self, member: str) -> str:
        """``file_name(member)`` without its suffix: the object name a
        generator gives that copy (``da-rule-pack-redis``)."""
        name = self.file_name(member)
        return name[:len(name) - len(self.rule_files[0].split("*")[1])]

    @property
    def wanted(self) -> str:
        """What a selection of this source looks for (``rule-pack-*.yaml /
        rule-pack-*.yml``), as a refusal of an empty one names it."""
        return " / ".join(self.rule_files)

    def choose(self, directory: "str | os.PathLike[str]",
               names: "list[str]") -> "list[pathlib.Path]":
        """``files_in`` on the listing *names* of *directory* made elsewhere:
        the selector ``_lib_input.add_input(select=...)`` takes (#3462) —
        ``selected`` lists once and hands the names here. Raises
        :class:`SourcesUnlisted` as ``files_in`` does, the listing aside."""
        root = pathlib.Path(directory)
        return _chosen(root, [root / n for n in names], self)

    def files_in(self, directory: "str | os.PathLike[str]") -> "list[pathlib.Path]":
        """This declaration applied to *directory* — any directory: the
        repo's, a fixture, the da-tools image's flat layout — its rule
        files, sorted. Raises :class:`SourcesUnlisted` naming every
        top-level YAML file (any case) that is neither a rule file nor
        declared beside them, every such entry that is not a regular file,
        and a directory that cannot be listed (a missing one included). An
        empty list is returned as such; ``repo_rule_files`` is the reading
        that refuses an empty source."""
        return _declared_in(directory, self)

    def files_under(self, repo_root: "str | os.PathLike[str]") -> "list[pathlib.Path]":
        """``files_in`` of this source's ``directory`` under *repo_root*."""
        return _declared_in(pathlib.Path(repo_root, self.directory), self)

    def names_in(self, directory: "str | os.PathLike[str]") -> "list[str]":
        """The names of the top-level entries of *directory* that are a rule
        file name of this source, sorted — the NAME only: what the entry is
        (a file, a directory, a dangling link) is not judged. For a caller
        that asks what a glob of this naming would match (an output
        directory about to be written to); ``named_in`` is the one for
        files to read. A directory that is not there holds none (``[]``);
        one that cannot be listed raises :class:`SourcesUnlisted`."""
        root = pathlib.Path(directory)
        try:
            names = _list(root)
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as e:
            raise SourcesUnlisted([(str(root), f"cannot list this directory: {e.strerror}")]) from e
        return sorted(n for n in names if self.member(n) is not None)

    def named_in(self, directory: "str | os.PathLike[str]") -> "list[pathlib.Path]":
        """The top-level entries of *directory* whose name is a rule file
        name of this source, sorted — nothing else there is judged. For a
        directory that is NOT this source's own and holds other files by
        design (the da-tools image's flat layout: every tool and its data
        side by side); where the directory is the source's, ``files_in``
        names an undeclared YAML instead of passing over it. A directory
        that is not there holds none (``[]``); one that cannot be listed,
        and a matching entry that is no regular file (a dangling symlink),
        raise :class:`SourcesUnlisted`."""
        root = pathlib.Path(directory)
        named = [root / n for n in self.names_in(root)]
        problems = [(str(f), _not_regular(str(f))) for f in named if not f.is_file()]
        problems += _same_member(named, self)
        if problems:
            raise SourcesUnlisted(problems)
        return named


#: rule-packs/: the source rule packs. ⛔ ``rule_pack_files`` is this entry
#: applied to any directory: `lint --rule-pack-dir`, `silencer-drift-check
#: --rule-pack-dir`, `validate-config --rule-packs`, the CI workflows and the
#: repo lints all choose rule packs through it — no caller lists `--exclude`
#: patterns for it, and no second glob exists.
RULE_PACKS = RuleSource(
    "rule-packs", ("rule-pack-*.yaml", "rule-pack-*.yml"),
    ("pack-catalog.yaml", "threshold-registry.yaml"))
#: ⛔ The PLATFORM packs (#1595 D1a): the rule packs whose alerts watch the
#: platform itself — every alert but the heartbeat carries the RESERVED
#: ``alert_source: platform`` (every tenant pack alert ``alert_source: tenant``,
#: #1273) and none is a tenant's threshold. The one
#: declaration: the rule-tree contracts (``scripts/tools/lint/_rule_tree.py``
#: — alert_source per side, heartbeat uniqueness, runbook presence), the
#: platform-data catalogue, the tenant-pack lints (threshold registry,
#: maintenance clause, vmalert coverage) and ``operator-generate`` all read
#: it; none of them names a pack itself. Members are ``RULE_PACKS.member``
#: names. "Required" (always deployed) is a different property: the
#: operational and liveness packs are required but are tenant packs.
#: ⛔ Here, not as a key in the pack file: Prometheus' rule loader refuses any
#: top-level key but ``groups`` (``field kind not found in type
#: rulefmt.RuleGroups``), and every reader of a pack reads it that way.
#: Operator mode (#1595 D1b): ``operator-generate`` emits each as the rules a
#: kube-prometheus-stack install can run — the pack minus every rule reading a
#: metric whose source such an install lacks, which
#: ``_lib_metric_sources.operator_split`` derives from the scrape gate's
#: family table (e.g. a ``job="prometheus"`` selector: kube-prometheus-stack
#: names its own Prometheus job after its Service).
PLATFORM_PACKS: "frozenset[str]" = frozenset({"platform"})


def is_platform_pack(name: "str | None") -> bool:
    """Whether the pack *name* (a ``RULE_PACKS.member``) is declared a
    platform pack (``PLATFORM_PACKS``)."""
    return name in PLATFORM_PACKS


def tenant_rule_pack_files(rule_packs: "str | os.PathLike[str]") -> "list[pathlib.Path]":
    """``rule_pack_files`` less the declared platform packs (``PLATFORM_PACKS``):
    the packs a TENANT-pack contract judges — the custom-rule policy, the
    threshold contract, the maintenance clause, vmalert coverage. Same refusals as
    ``rule_pack_files``."""
    return [p for p in rule_pack_files(rule_packs)
            if not is_platform_pack(RULE_PACKS.member(p))]


#: The COMPILED packs: rule packs a compiler writes from the tenants' own
#: config (``custom-alerts``: ``da-guard compile-custom-alerts``), not
#: platform coverage. The pack counts (``rule_pack_stats``) and the alert
#: reference leave them out; none of their callers names a pack itself.
COMPILED_PACKS: "frozenset[str]" = frozenset({"custom-alerts"})


def rule_counts(groups: "list[dict]") -> "tuple[int, int]":
    """(recording, alert) rules in *groups*, rule groups as Prometheus' rule
    loader read them."""
    rec = alert = 0
    for g in groups:
        for r in g.get("rules") or []:
            if "alert" in r:
                alert += 1
            elif "record" in r:
                rec += 1
    return rec, alert


def rule_pack_stats(rule_packs: "str | os.PathLike[str]") -> "dict[str, object]":
    """The rule-pack counts the surfaces print (the README badge, the
    rule-pack README's pack count, the stats include, the BYO table,
    platform-data): the
    rule packs of *rule_packs* (``rule_pack_files``) less ``COMPILED_PACKS``,
    each read by Prometheus' rule loader in one ``da-read`` run.

    Returns ``pack_count``, ``recording``, ``alert``, ``total`` and
    ``per_pack`` (``{pack: {"recording": n, "alert": n}}``). A directory that
    is not there counts nothing. A pack the loader refuses raises
    ``RuleFilesRefused``: the count is never taken around it.

    ⛔ The ConfigMap copies are not read. ``generate_rulepack_configmaps.py
    --check`` holds each equal to its pack and refuses one with no pack, so
    they hold the same rules; counting them as well only re-read every rule
    and hid an orphan copy by counting it as a pack."""
    packs = [f for f in (rule_pack_files(rule_packs)
                         if pathlib.Path(rule_packs).is_dir() else [])
             if RULE_PACKS.member(f) not in COMPILED_PACKS]
    per_pack: "dict[str, dict[str, int]]" = {}
    for f, rf in zip(packs, prometheus_rule_files(packs)):
        rec, alert = rule_counts(rf.groups)
        per_pack[RULE_PACKS.member(f)] = {"recording": rec, "alert": alert}
    recording = sum(p["recording"] for p in per_pack.values())
    alert = sum(p["alert"] for p in per_pack.values())
    return {"pack_count": len(per_pack), "recording": recording, "alert": alert,
            "total": recording + alert, "per_pack": per_pack}


#: The PrometheusRule copies of the rule packs: how ``operator-generate``
#: names each one it writes (``da-rule-pack-<pack>.yaml``, object name the
#: stem) — into whatever ``--output-dir`` its caller gives. ⛔ NOT a place
#: this repo ships rule files from (#3427): the repo no longer commits a copy
#: (the committed ``operator-manifests/`` drifted from the generator while
#: the drift gate compared rule content only), so this entry has no
#: ``directory`` and is not in ``RULE_SOURCES``. It is a RuleSource for its
#: naming helpers (``prefix`` / ``member`` / ``file_name`` / ``file_stem``);
#: ``files_under`` means nothing for it. What the generator writes is pinned
#: by ``tests/ops/test_operator_generate_rule_copies.py``.
OPERATOR_RULES = RuleSource(
    "", ("da-rule-pack-*.yaml", "da-rule-pack-*.yml"), ())
#: The OBJECT name of a rule pack's generated rules ConfigMap
#: (``prometheus-rules-<pack>``; the FILE is ``CONFIGMAP_RULES``'). ⛔ Declared
#: here (#4041) for the two tools that must agree on it: the generator that
#: writes the ConfigMaps and ``migrate-to-operator``, which turns one back into
#: the PrometheusRule ``operator-generate`` would have written for the pack —
#: a ``str.replace`` of another prefix there gave ``da-rule-pack-prometheus-
#: rules-<pack>``, a second object beside operator-generate's.
CONFIGMAP_RULES_OBJECT_PREFIX = "prometheus-rules-"


def configmap_rules_object_name(pack: str) -> str:
    """The object name of the rules ConfigMap generated for *pack*."""
    return CONFIGMAP_RULES_OBJECT_PREFIX + pack


def configmap_rules_pack(object_name: "str | None") -> "str | None":
    """The pack a rules ConfigMap named *object_name* carries, or None when
    the name is not of that shape. Anchored at the start, and something must
    follow the prefix."""
    if (isinstance(object_name, str) and object_name.startswith(CONFIGMAP_RULES_OBJECT_PREFIX)
            and len(object_name) > len(CONFIGMAP_RULES_OBJECT_PREFIX)):
        return object_name[len(CONFIGMAP_RULES_OBJECT_PREFIX):]
    return None


#: The labels a Prometheus Operator's ``ruleSelector`` selects a
#: PrometheusRule by (#2075; installs differ on which one, so both:
#: docs/integration/prometheus-operator-integration.md § ruleSelector). ⛔ The
#: one definition (#3427): every tool that emits a PrometheusRule
#: (``operator-generate``, ``migrate-to-operator``, ``rule-pack-split``)
#: labels it from here — a copy that spelled only ``prometheus`` is how one
#: of them shipped CRDs a ``release``-selecting Prometheus never loads.
PROMETHEUS_RULE_SELECTOR_LABELS: "dict[str, str]" = {
    "prometheus": "kube-prometheus",
    "release": "kube-prometheus-stack",
}
#: k8s/03-monitoring/: the rules ConfigMaps Prometheus mounts — the generated
#: copies of the rule packs (the platform pack's included, #1595).
CONFIGMAP_RULES = RuleSource(
    "k8s/03-monitoring", ("configmap-rules-*.yaml", "configmap-rules-*.yml"), (
        "configmap-alertmanager.yaml",
        "configmap-grafana-da-overview.yaml",
        "configmap-grafana.yaml",
        "configmap-prometheus.yaml",
        "deployment-alertmanager.yaml",
        "deployment-grafana.yaml",
        "deployment-kube-state-metrics.yaml",
        "deployment-prometheus.yaml",
        "network-policies.yaml",
        "rbac-prometheus.yaml",
        "secret-grafana.yaml",
        "secret-watchdog-heartbeat.yaml",
        "service-alertmanager.yaml",
        "service-grafana.yaml",
        "service-prometheus.yaml",
    ))
#: The custom-alert compiler's output for the example conf.d beside it
#: (``make custom-alerts-compile``; #5097). Nothing deploys it: a deployment
#: compiles its own conf.d (``da-guard confd-split``). It is a declared source
#: so that the rule contracts judge what the compiler emits, which no shipped
#: pack holds.
COMPILED_EXAMPLES = RuleSource(
    "rule-packs/recipes/examples", ("rule-pack-*.yaml", "rule-pack-*.yml"), ())
#: helm/rule-packs/files/: byte copies of ``CONFIGMAP_RULES``' files, which
#: the rule-packs chart installs. ⛔ Not in ``RULE_SOURCES``: the contracts
#: judge each rule once, and ``generate_rule_packs_chart.py --check`` holds
#: every copy equal to the file they judge and names one with no source.
CHART_RULES = RuleSource("helm/rule-packs/files", CONFIGMAP_RULES.rule_files, ("chart-data.yaml",))
#: Places that hold copies of declared rule files, each held equal to its
#: source by a generator's ``--check``. The coverage tripwire does not ring on
#: them; anything else beside them it still judges.
RULE_COPIES: "tuple[RuleSource, ...]" = (CHART_RULES,)


def is_rule_copy(rel: str) -> bool:
    """Whether the repo-relative POSIX path *rel* is a declared copy."""
    directory, _, name = rel.rpartition("/")
    return any(directory == s.directory and s.member(name) is not None for s in RULE_COPIES)


#: ⛔ Every place this repo keeps rule files its contracts judge. A rule file
#: anywhere else is not read by them (``scripts/tools/lint/_rule_tree.py``);
#: add it here, or to ``CHART_VALUES_RULES``.
RULE_SOURCES: "tuple[RuleSource, ...]" = (RULE_PACKS, COMPILED_EXAMPLES, CONFIGMAP_RULES)


def source_and_example_packs(repo_root: "str | os.PathLike[str]") -> "list[pathlib.Path]":
    """The rule packs under *repo_root* and the compiled example
    (``COMPILED_EXAMPLES``) — what a lint that judges rule text reads. A tree
    without the example's directory (a fixture) has the packs alone; this
    repo's own is held by ``repo_rule_files``, which refuses an empty source."""
    packs = RULE_PACKS.files_under(repo_root)
    if pathlib.Path(repo_root, COMPILED_EXAMPLES.directory).is_dir():
        packs += COMPILED_EXAMPLES.files_under(repo_root)
    return packs


#: The ConfigMap ``da-guard confd-split --custom-alert-rules configmap`` writes
#: (name, data key): the one the reference Prometheus mounts beside the packs'.
#: tests/ops/test_configmap_assemble_make.py holds it to what da-guard writes.
CUSTOM_ALERT_RULES_CONFIGMAP = ("prometheus-rules-custom-alerts", "custom-alerts.yml")


#: ``ChartValuesRules.shape``: the value at the key path is a whole rule
#: file (a mapping with ``groups``) — the template writes it as the file.
RULE_FILE_VALUE = "rule-file"
#: ``ChartValuesRules.shape``: the value is a list of rules — the template
#: writes it under a group's ``rules:``.
RULE_LIST_VALUE = "rule-list"


class ChartValuesRules(NamedTuple):
    """Rules a Helm chart's values deliver (a template that writes
    ``{{ toYaml .Values.<path> }}`` into a rules ConfigMap or a
    PrometheusRule): the values file (POSIX, relative to the repo root), the
    key path in it, and what the template makes of the value there
    (``shape``): ``RULE_FILE_VALUE`` (the value is the rule file) or
    ``RULE_LIST_VALUE`` (the value is a group's rule list)."""

    values: str
    key_path: "tuple[str, ...]"
    shape: str


#: ⛔ BREAKING (#3438): rules a chart's values inject are read only when
#: registered here — the repo does not render charts, and nothing finds them
#: by content. None today; the coverage tripwire names any chart values file
#: that holds rule-shaped content and is not registered.
CHART_VALUES_RULES: "tuple[ChartValuesRules, ...]" = ()

#: YAML that looks like rules to the coverage tripwire
#: (``scripts/tools/lint/_rule_tripwire.py``) and is declared NOT to ship
#: rules, ``(path, why)`` (POSIX, relative to the repo root). Only these are
#: passed over by the tripwire — a ``RULE_SOURCES`` entry's
#: ``not_rule_files`` says which YAML beside the rule files is accounted
#: for, and the tripwire still judges every one of them.
NOT_RULE_FILES: "tuple[tuple[str, str], ...]" = (
    ("k8s/03-monitoring/configmap-alertmanager.yaml",
     "its Alertmanager markdown template documents `- alert:` as an example; "
     "Alertmanager config and templates, no rule file"),
)


def _declared_in(directory: "str | os.PathLike[str]", source: RuleSource) -> "list[pathlib.Path]":
    """*source*'s declaration applied to *directory*: its rule files, sorted
    (see :class:`RuleSource`)."""
    root = pathlib.Path(directory)
    try:
        entries = [root / n for n in _list(root)]
    except OSError as e:
        raise SourcesUnlisted([(str(root), f"cannot list this directory: {e.strerror}")]) from e
    return _chosen(root, entries, source)


def _chosen(root: pathlib.Path, entries: "list[pathlib.Path]",
            source: RuleSource) -> "list[pathlib.Path]":
    """*source*'s declaration applied to the top-level *entries* of *root*
    (sorted): its rule files; raises :class:`SourcesUnlisted`."""
    found, problems = [], []
    for f in entries:
        if not _is_yaml_name(f.name):
            continue
        is_rule_file = any(fnmatch.fnmatchcase(f.name, g) for g in source.rule_files)
        if not (is_rule_file or f.name in source.not_rule_files):
            others = ", ".join(source.not_rule_files) or "none"
            problems.append((str(f), (
                f"a YAML file in {source.directory}/ that is neither a rule file ("
                + " / ".join(source.rule_files) + f") nor declared beside them ({others}); "
                f"name it {source.rule_files[0]}, or declare it in the "
                f"{source.directory} entry of _lib_consumer_read.RULE_SOURCES")))
        elif not f.is_file():
            problems.append((str(f), "a dangling symlink" if f.is_symlink() and not f.exists()
                             else "not a regular file"))
        elif is_rule_file:
            found.append(f)
    problems += _same_member(found, source)
    if problems:
        raise SourcesUnlisted(problems)
    return found


def _same_member(files: "list[pathlib.Path]", source: RuleSource) -> "list[tuple[str, str]]":
    """Every file of *files* whose member (pack) another one shares —
    ``rule-pack-redis.yaml`` beside ``rule-pack-redis.yml`` — named with
    the other (#3471). Every caller keys the files by member, so one of the
    two would silently replace the other."""
    by_member: "dict[str, list[pathlib.Path]]" = {}
    for f in files:
        by_member.setdefault(source.member(f.name), []).append(f)
    return [(str(f), "another file of the same " + source.directory + " member "
             f"{m!r} is beside it ({', '.join(o.name for o in group if o != f)}); "
             "every reader keys rule files by member, so one would replace the "
             "other — keep one")
            for m, group in by_member.items() if len(group) > 1 for f in group]


def rule_pack_files(rule_packs: "str | os.PathLike[str]") -> "list[pathlib.Path]":
    """The rule packs of the directory *rule_packs* (``RULE_PACKS``, top
    level), sorted. Raises :class:`SourcesUnlisted` naming every top-level
    entry with a YAML suffix (any case) that is neither a rule pack nor
    declared beside them, every such entry that is not a regular file (a
    dangling symlink), and a directory that cannot be listed — a declaration
    that does not cover the directory is no answer."""
    return RULE_PACKS.files_in(rule_packs)


class NoDeclaredRuleFiles(Exception):
    """A ``RULE_SOURCES`` entry matched no file: the repo layout moved or the
    declaration went stale. An empty source is no answer — every contract
    that reads it would pass over nothing (Bazel's ``glob(allow_empty =
    False)``)."""


def repo_rule_files(repo_root: "str | os.PathLike[str]") -> "list[pathlib.Path]":
    """⛔ THE files this repo ships rule files in (#3438): every
    ``RULE_SOURCES`` entry applied to its directory under *repo_root*, in
    declaration order, each sorted. Hand them to ``rule_files_in``.

    Listed from the file system, not ``git ls-files``: ``rule_pack_files``
    is the same declaration applied to a directory that is no checkout (the
    da-tools image, a customer's ``--rule-pack-dir``), and one declaration
    has one way to list. In CI the checkout's files are the tracked ones; a
    local untracked file that matches is read too — it is read, not
    skipped. Raises :class:`SourcesUnlisted` as ``rule_pack_files`` does,
    and :class:`NoDeclaredRuleFiles` when an entry matches no file."""
    out: "list[pathlib.Path]" = []
    problems: "list[tuple[str, str]]" = []
    empty = []
    for source in RULE_SOURCES:
        try:
            files = source.files_under(repo_root)
        except SourcesUnlisted as e:
            problems += e.files
            continue
        if not files:
            empty.append(f"{source.directory}/ ({' / '.join(source.rule_files)})")
        out += files
    if problems:
        raise SourcesUnlisted(problems)
    if empty:
        raise NoDeclaredRuleFiles(
            f"{len(empty)} declared rule source(s) match no file under {repo_root}: "
            + "; ".join(empty) + " — the repo layout moved or RULE_SOURCES is stale; an "
            "empty source makes every contract that reads it pass over nothing")
    return out


def chart_values_rule_files(repo_root: "str | os.PathLike[str]",
                            binary: str | None = None,
                            crdecode_binary: str | None = None) -> "list[RuleFile]":
    """The rule files ``CHART_VALUES_RULES`` registers, as Prometheus' rule
    loader reads them, one :class:`RuleFile` per registration in order
    (``manifest`` the values file as registered, ``key`` the dotted key
    path, ``path`` ``<values>#<key>``). The values file is read with the
    any-YAML reading (Helm values are no manifest); the value at the key
    path goes to the rule loader as JSON. A values file that reading
    refuses, or a key path that is not there, is a :class:`RuleFile` with
    that ``problem`` (``unread`` True) — never taken for one with no rules.

    ⛔ The shape is part of the reading, here and nowhere else: a
    ``RULE_LIST_VALUE`` is read as the rule file the template makes of it,
    ``groups: [{name: "<values>#<key path>", rules: <the list>}]``; a
    ``RULE_FILE_VALUE`` is read as it is. Any other ``shape`` is a
    problem."""
    regs = list(CHART_VALUES_RULES)
    if not regs:
        return []
    files = sorted({r.values for r in regs})
    present = [f for f in files if os.path.isfile(os.path.join(repo_root, f))]
    read = any_yaml_documents_of([os.path.join(repo_root, f) for f in present],
                                 crdecode_binary, keep_refusals=True)
    by_file: "dict[str, Any]" = dict(zip(present, read.values()))
    keyed, out = [], []
    for reg in regs:
        key = ".".join(reg.key_path)
        docs = by_file.get(reg.values)
        problem = None
        node: Any = None
        if reg.shape not in (RULE_FILE_VALUE, RULE_LIST_VALUE):
            problem = (f"shape {reg.shape!r} is neither {RULE_FILE_VALUE!r} nor "
                       f"{RULE_LIST_VALUE!r}")
        elif docs is None:
            problem = "the registered values file is not there"
        elif isinstance(docs, ConsumerReadError):
            problem = f"the any-YAML reading refuses the values file: {_reason(docs)}"
        elif len(docs) != 1:
            problem = f"a values file is one YAML document; this one has {len(docs)}"
        else:
            node = docs[0]
            for part in reg.key_path:
                if not isinstance(node, dict) or part not in node:
                    problem = f"the registered key path {key} is not in the values file"
                    break
                node = node[part]
        if problem is None and reg.shape == RULE_LIST_VALUE:
            node = {"groups": [{"name": f"{reg.values}#{key}", "rules": node}]}
        keyed.append((reg, key, problem, None if problem else json.dumps(node)))
    loaded = iter(prometheus_rule_text_results(
        [(f"{r.values}#{k}", t) for r, k, p, t in keyed if p is None], binary))
    for reg, key, problem, _text in keyed:
        rf = next(loaded) if problem is None else RuleFile(f"{reg.values}#{key}", None, problem)
        rf.manifest, rf.key = reg.values, key
        rf.unread = problem is not None
        out.append(rf)
    return out


def stale_rule_source_entries(repo_root: "str | os.PathLike[str]", *,
                              rings: "Callable[[str, list[str]], tuple[str, ...]]"
                              ) -> "list[str]":
    """Declaration entries that name nothing, or no longer need to (#3438),
    one message each:

    * a ``RULE_SOURCES`` entry's ``not_rule_files`` name, a
      ``NOT_RULE_FILES`` path or a ``CHART_VALUES_RULES`` values file that
      is not there, and a registered key path the values file does not hold;
    * a ``NOT_RULE_FILES`` path that is also a declared rule file — it is
      read as rules and exempted as no rules at once;
    * a ``NOT_RULE_FILES`` path the coverage tripwire would not ring on
      without its exemption: the exemption is no longer needed and would
      hide whatever rules land there next.

    *rings* is the coverage tripwire run on ``(repo_root, [paths])`` without
    exemptions (the caller passes it: no module under scripts/tools imports
    the tripwire). A stale entry is not left in silence: it reads as an
    account of a file that no longer is one. Raises
    :class:`ConsumerReadError` when a binary cannot be had."""
    root = pathlib.Path(repo_root)
    out = []
    for src in RULE_SOURCES:
        for name in src.not_rule_files:
            if not (root / src.directory / name).is_file():
                out.append(f"{src.directory}/{name}: in the not_rule_files of the "
                           f"{src.directory} entry of RULE_SOURCES, and not there")
    try:
        rule_files = {p.relative_to(root).as_posix() for p in repo_rule_files(root)}
    except SourcesUnlisted as e:
        out.append(f"RULE_SOURCES: {e}: {_reason(e)}")
        rule_files = set()
    except NoDeclaredRuleFiles as e:
        out.append(f"RULE_SOURCES: {e}")
        rule_files = set()
    still = []
    for path, _why in NOT_RULE_FILES:
        if not (root / path).is_file():
            out.append(f"{path}: in NOT_RULE_FILES, and not there")
        elif path in rule_files:
            out.append(f"{path}: in NOT_RULE_FILES and a declared rule file (RULE_SOURCES) "
                       "at once — it cannot be both")
        else:
            still.append(path)
    for path in still:
        if not rings(str(root), [path]):
            out.append(f"{path}: in NOT_RULE_FILES, and the coverage tripwire would not ring "
                       "on it without the exemption — the exemption is no longer needed; "
                       "drop it")
    for rf in chart_values_rule_files(root):
        if rf.unread:
            out.append(f"{rf.manifest}#{rf.key}: a CHART_VALUES_RULES registration that "
                       f"reads nothing: {rf.problem}")
    return out


def _reason(e: ConsumerReadError) -> str:
    """A refusal's reason in one line: the binary's stderr, else the message."""
    return e.reason() or str(e)
