"""Nothing under ``scripts/`` writes fd 1 or 2 past the output filter
unlisted (#4626).

WHAT THIS GATE IS FOR
---------------------
``_lib_compat`` filters what a tool writes through ``sys.stdout`` and
``sys.stderr`` (tests/shared/test_output_filter.py): no control character
reaches the terminal, no workflow command reaches a runner unless the tool
sent it. That holds for the text layer only. A child process that inherits
fd 1 or 2, a write to a raw fd and a duplicate of one write past it (the
streams' ``.buffer`` too: that is test_output_filter.test_no_write_past_the_filter's): da-guard printed a file name and a tenant key
with ESC in them through ``da-tools guard``, as they were, until it was put
behind ``_lib_compat.relay_child``.

Population: every ``.py`` file of the repository under ``scripts/``
(``test_raw_write_sinks_are_listed.population``) — derived, nothing
excluded (``_lib_compat`` too: none of its writes is one of the shapes).

THE SHAPES
----------
* ``subprocess.<run|call|check_call|check_output|Popen> inherits <stream>``:
  a call that leaves ``stdout`` or ``stderr`` to the parent — not given,
  ``None``, ``sys.stdout`` / ``sys.stderr`` (and their ``__…__``), their
  ``.fileno()``, or the number 1 / 2. ``capture_output=True`` gives both; ``check_output`` gives
  stdout; ``stderr=subprocess.STDOUT`` follows stdout.
* ``subprocess.<fn> via **``: a stream not given by name while a ``**``
  argument is there: what it holds is not read here.
* ``os.<system|popen|posix_spawn*|exec*|spawn*>``, ``pty.spawn``: a child
  that inherits fd 1 and 2 by construction.
* ``os.<write|writev|pwrite|pwritev|sendfile|dup|dup2>``: a write to, or a
  copy of, a raw fd — which fd is not read here.
* ``open(1|2, …)`` / ``os.fdopen(1|2, …)`` / ``io.open(1|2, …)``: a new
  stream over fd 1 or 2; ``open("/dev/tty" | "/dev/stdout" | "/dev/stderr"
  | "/proc/self/fd/1" | "/proc/self/fd/2", …)``: the same by name.

THE LIST (owner 2026-12-07: "existing sites listed, with a count and a
reason, shrink-only")
------------------------------------------------------------------------
``LISTED`` holds each site as ``"<enclosing function chain> <shape>":
(count, reason)`` under its file — no line numbers. EXACT both ways: an
unlisted site is red, and so is an entry the scan no longer finds or finds a
different number of times.

SHRINK-ONLY against the merge base with the target branch: per file and
shape (the function chain left out, so a rename inside a file is not
growth), no count may be higher than the base's list has it. A new site
goes behind the filter (``relay_child``, ``write_output_bytes``), not onto
the list.

WHAT IT DOES NOT SEE
--------------------
* **The reason is a person's judgement.** Nothing checks that a ``dup2``
  listed as "points fd 2 at a file" does; it was read when it was listed.
* **A value it does not read**: a stream given through a variable
  (``stdout=out`` passes whatever ``out`` holds), ``os.fdopen(fd)`` /
  ``open(path)`` with a variable, an fd or path that is computed.
* **A call through an alias** (``from subprocess import run``,
  ``import os as o``, ``w = os.write``) or ``getattr``; ``asyncio``'s
  subprocesses; ``multiprocessing``; a C extension.
* **Code that is not Python**: shell scripts, workflow steps (a ``cat`` of a
  file a tool wrote unfiltered — ``guard-targets.tsv`` was one), Go.
* **A swap** of one listed site for another of the same shape in the same
  file.
* **A base without this file** (the change that adds it, or a base ref older
  than it): nothing to compare against, and the comparison says so and
  passes. A stale base ref looks the same.
"""
from __future__ import annotations

import ast
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_raw_write_sinks_are_listed as _sinks  # noqa: E402  (population, base commit)

_SELF = Path(__file__).resolve().relative_to(REPO_ROOT).as_posix()

_SUBPROCESS = frozenset({"run", "call", "check_call", "check_output", "Popen"})
_STD = frozenset({"stdout", "stderr", "__stdout__", "__stderr__"})
_OS_CHILD = frozenset({"system", "popen", "posix_spawn", "posix_spawnp"})
_OS_CHILD_PREFIXES = ("exec", "spawn")
_OS_FD = frozenset({"write", "writev", "pwrite", "pwritev", "sendfile", "dup", "dup2"})
_STD_PATHS = frozenset({"/dev/tty", "/dev/stdout", "/dev/stderr",
                        "/proc/self/fd/1", "/proc/self/fd/2"})


def _is_std(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr in _STD
            and isinstance(node.value, ast.Name) and node.value.id == "sys")


def _is_std_fd(value: ast.AST) -> bool:
    """1, 2, or ``sys.std*.fileno()``."""
    if isinstance(value, ast.Constant):
        return value.value in (1, 2) and not isinstance(value.value, bool)
    return (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and value.func.attr == "fileno" and _is_std(value.func.value))


def _inherits(value: ast.AST) -> bool:
    return ((isinstance(value, ast.Constant) and value.value is None)
            or _is_std(value) or _is_std_fd(value))


def _open_shape(call: ast.Call, name: str) -> str | None:
    if not call.args:
        return None
    first = call.args[0]
    if _is_std_fd(first):
        return f"{name}(1|2)"
    if isinstance(first, ast.Constant) and first.value in _STD_PATHS:
        return f"{name}({first.value})"
    return None


def _subprocess_shape(call: ast.Call, fn: str) -> str | None:
    given = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    spread = any(kw.arg is None for kw in call.keywords)
    capture = given.get("capture_output")
    if isinstance(capture, ast.Constant) and capture.value is True:
        return None
    inherited, unread = [], False
    for stream in ("stdout", "stderr"):
        if stream == "stdout" and fn == "check_output":
            continue
        if stream in given:
            value = given[stream]
            if (stream == "stderr" and isinstance(value, ast.Attribute)
                    and value.attr == "STDOUT"):
                continue  # follows stdout, judged there
            if _inherits(value):
                inherited.append(stream)
        elif spread:
            unread = True
        else:
            inherited.append(stream)
    if inherited:
        return f"subprocess.{fn} inherits {'+'.join(inherited)}"
    if unread:
        return f"subprocess.{fn} via **"
    return None


def _shape(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Name) and node.func.id == "open":
        return _open_shape(node, "open")
    if not isinstance(node.func, ast.Attribute):
        return None
    owner, name = node.func.value, node.func.attr
    if not isinstance(owner, ast.Name):
        return None
    if owner.id == "subprocess" and name in _SUBPROCESS:
        return _subprocess_shape(node, name)
    if (owner.id, name) in (("os", "fdopen"), ("io", "open")):
        return _open_shape(node, f"{owner.id}.{name}")
    if owner.id == "os" and (name in _OS_CHILD or name.startswith(_OS_CHILD_PREFIXES)
                             or name in _OS_FD):
        return f"os.{name}"
    if owner.id == "pty" and name == "spawn":
        return "pty.spawn"
    return None


def raw_fd_sites(source: str, label: str = "<snippet>") -> Counter[str]:
    """``"<enclosing function chain> <shape>"`` → how many, for *source*."""
    tree = ast.parse(source, label)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    found: Counter[str] = Counter()
    for node in ast.walk(tree):
        shape = _shape(node)
        if shape is None:
            continue
        chain, up = [], parents.get(node)
        while up is not None:
            if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef)):
                chain.append(up.name)
            elif isinstance(up, ast.Lambda):
                chain.append("<lambda>")
            up = parents.get(up)
        found[f"{'.'.join(reversed(chain)) or '<module>'} {shape}"] += 1
    return found


def scan_tree() -> dict[str, Counter[str]]:
    return {rel: sites for rel in _sinks.population()
            if (sites := raw_fd_sites((REPO_ROOT / rel).read_text(encoding="utf-8"), rel))}


# Reasons: what the site writes to, and why not through the filter.
_DEV_CHILD = ("a dev / CI tool not in the da-tools image; the child is this "
              "repo's own tooling (git, its hooks, make, a script here)")
_REDIRECT = "points fd 1 / 2 at a file or the null device: away from the terminal"
_FILE_FD = "a file descriptor this code opened on a file, not fd 1 / 2"

LISTED: dict[str, dict[str, tuple[int, str]]] = {
    "scripts/ops/commit_helper.py": {
        "check_commit_msg subprocess.run inherits stdout+stderr": (
            1, _DEV_CHILD + ": the commit-msg check, run as the commit hook runs it"),
        "commit_file subprocess.run inherits stdout+stderr": (
            1, _DEV_CHILD + ": `git commit` and its hooks, at the developer's terminal"),
    },
    "scripts/ops/dx_run.py": {
        "cmd_run subprocess.run inherits stdout+stderr": (
            2, _DEV_CHILD + (": `docker exec`, whose command writes to a file; "
                             "that file is printed through write_output_bytes")),
    },
    "scripts/ops/fuse_plumbing_commit.py": {
        "_run subprocess.run via **": (
            1, _DEV_CHILD + ": git; the streams are _CAPTURED or _streamed() (fd 2)"),
        "_run_group subprocess.Popen via **": (
            1, _DEV_CHILD + ": `git commit` and its hooks; streams as in _run"),
        "_streamed os.write": (1, "an empty write, a probe of whether fd 2 takes writes"),
    },
    "scripts/tools/_lib_atomic_write.py": {
        "_create_new os.dup": (2, _FILE_FD + ": the output file, kept open for its truncate"),
        "_put_back os.write": (1, _FILE_FD + ": the old bytes put back into the output file"),
        "_rewrite_existing os.dup": (2, _FILE_FD + ": the output file, as in _create_new"),
    },
    "scripts/tools/_lib_exitcodes.py": {
        "_to_null os.dup2": (1, _REDIRECT + (": a stream that failed is pointed at the null "
                                             "device so the exit's own flush cannot fail again")),
        "sanitize_std_fds os.dup2": (1, ("fills a CLOSED fd 0–2 with the null device, read-only "
                                         "(no write reaches anything)")),
        "sanitize_std_fds open(1|2)": (1, ("a sys.stdout the interpreter left None, over the fd 1 "
                                           "it just filled with the read-only null device")),
    },
    "scripts/tools/dx/measure_judgement_budget.py": {
        "_judge_main os.dup2": (2, _REDIRECT + ": the judged child's own stdout / stderr files"),
        "_write_private os.write": (1, _FILE_FD + ": a 0600 file it created"),
        "run_judgement subprocess.Popen inherits stdout+stderr": (
            1, _DEV_CHILD + (": this script itself, whose _judge_main points fd 1 / 2 at files "
                             "before it runs anything")),
    },
    "scripts/tools/dx/renovate_fixup.py": {
        "_run subprocess.run inherits stdout+stderr": (
            1, ("a CI-only tool (not in the image): npm / go / make in Renovate's PR job, "
                "printing what they print when a workflow step runs them")),
    },
    "scripts/tools/dx/verify_diff.py": {
        "run_pytest subprocess.run inherits stderr": (
            1, _DEV_CHILD + ": pytest over this repo's tests"),
    },
    "scripts/tools/lint/check_cli_contract.py": {
        "_capture_child os.dup": (1, ("the answer channel to the parent lint (JSON it reads), "
                                      "kept before fd 1 is pointed away")),
        "_capture_child os.dup2": (2, _REDIRECT + (": fd 0 to the null device, fd 1 to fd 2, so "
                                                   "the script under test cannot write the answer")),
    },
    "scripts/tools/ops/_gsvc_child.py": {
        "_send os.write": (1, "the status pipe to the parent service (its protocol), not fd 1 / 2"),
        "run_child os.dup2": (2, _REDIRECT + ": the job's stdout / stderr files"),
    },
}


def _counts(listing: dict[str, dict[str, tuple[int, str]]]) -> dict[str, Counter[str]]:
    return {rel: Counter({key: count for key, (count, _why) in sites.items()})
            for rel, sites in listing.items()}


def verdict(scanned: dict[str, Counter[str]], want: dict[str, Counter[str]]) -> list[str]:
    faults = []
    for rel in sorted(set(scanned) | set(want)):
        have, listed = scanned.get(rel, Counter()), want.get(rel, Counter())
        for key in sorted(set(have) | set(listed)):
            if have[key] != listed[key]:
                faults.append(f"{rel}: {key!r} found {have[key]}, listed {listed[key]}")
    return faults


def test_every_raw_fd_site_is_listed():
    faults = verdict(scan_tree(), _counts(LISTED))
    assert not faults, (
        "a write to fd 1 / 2 past the output filter (#4626). Put it behind "
        "_lib_compat.relay_child / write_output_bytes; a listed site that is "
        "gone or moved comes off LISTED:\n  " + "\n  ".join(faults))


def test_every_entry_has_a_reason():
    empty = [f"{rel}: {key}" for rel, sites in LISTED.items()
             for key, (count, why) in sites.items() if count < 1 or not why.strip()]
    assert not empty, empty


def by_shape(listing: dict[str, dict[str, tuple[int, str]]]) -> Counter[tuple[str, str]]:
    """(file, shape) → how many: the function chain left out."""
    out: Counter[tuple[str, str]] = Counter()
    for rel, sites in listing.items():
        for key, (count, _why) in sites.items():
            out[rel, key.split(" ", 1)[1]] += count
    return out


def growth(base: dict, head: dict) -> list[str]:
    was, now = by_shape(base), by_shape(head)
    return [f"{rel}: {shape!r} {was[rel, shape]} → {count}"
            for (rel, shape), count in sorted(now.items()) if count > was[rel, shape]]


def listed_in(source: str) -> dict:
    """``LISTED`` as *source* — a revision of this file — writes it: read as
    a literal (the reasons are names of this module, read as their text's
    stand-in), never executed."""
    for node in ast.parse(source).body:
        if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                and node.target.id == "LISTED"):
            return {
                ast.literal_eval(rel): {
                    ast.literal_eval(key): (ast.literal_eval(entry.elts[0]), "-")
                    for key, entry in zip(sites.keys, sites.values)}
                for rel, sites in zip(node.value.keys, node.value.values)}
    pytest.fail("LISTED was not found as an annotated dict literal at module level")


def test_the_list_does_not_grow_since_the_base_commit():
    base = _sinks.base_commit()
    shown = subprocess.run(["git", "show", f"{base}:{_SELF}"], cwd=REPO_ROOT,
                           capture_output=True, text=True, encoding="utf-8", timeout=60,
                           check=False)
    if shown.returncode != 0:
        added = subprocess.run(["git", "cat-file", "-e", f"{base}:{_SELF}"], cwd=REPO_ROOT,
                               capture_output=True, timeout=60, check=False)
        assert added.returncode != 0, shown.stderr
        return  # the base has no list: nothing to grow from (see the docstring)
    faults = growth(listed_in(shown.stdout), listed_in(Path(__file__).read_text(encoding="utf-8")))
    assert not faults, f"against the base commit {base[:9]}:\n  " + "\n  ".join(faults)


# ── the scan itself ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("code, shape", [
    ("subprocess.run(c)", "subprocess.run inherits stdout+stderr"),
    ("subprocess.Popen(c, stdout=subprocess.PIPE)", "subprocess.Popen inherits stderr"),
    ("subprocess.call(c, stdout=None, stderr=subprocess.PIPE)", "subprocess.call inherits stdout"),
    ("subprocess.run(c, stdout=sys.stderr, stderr=subprocess.PIPE)",
     "subprocess.run inherits stdout"),
    ("subprocess.run(c, stdout=sys.__stdout__, stderr=2)", "subprocess.run inherits stdout+stderr"),
    ("subprocess.check_output(c)", "subprocess.check_output inherits stderr"),
    ("subprocess.run(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)", None),
    ("subprocess.run(c, stdout=None, stderr=subprocess.STDOUT)", "subprocess.run inherits stdout"),
    ("subprocess.run(c, capture_output=True)", None),
    ("subprocess.run(c, stdout=fh, stderr=subprocess.DEVNULL)", None),
    ("subprocess.run(c, **streams)", "subprocess.run via **"),
    ("subprocess.run(c, stdout=subprocess.PIPE, **kw)", "subprocess.run via **"),
    ("os.system('x')", "os.system"),
    ("os.execvp('x', a)", "os.execvp"),
    ("os.spawnlp(0, 'x')", "os.spawnlp"),
    ("os.posix_spawn('x', a, e)", "os.posix_spawn"),
    ("pty.spawn(a)", "pty.spawn"),
    ("os.write(2, b'')", "os.write"),
    ("os.dup2(fd, 1)", "os.dup2"),
    ("sys.stdout.buffer.write(b)", None),  # test_output_filter's
    ("os.read(0, 1)", None),
    ("subprocess.run(c, stdout=sys.stdout.fileno(), stderr=sys.stderr.fileno())",
     "subprocess.run inherits stdout+stderr"),
    ("subprocess.run(c, stdout=fh.fileno(), stderr=subprocess.PIPE)", None),
    ("os.fdopen(1, 'w')", "os.fdopen(1|2)"),
    ("os.fdopen(sys.stderr.fileno(), 'wb')", "os.fdopen(1|2)"),
    ("os.fdopen(fd, 'w')", None),
    ("open(2, 'w')", "open(1|2)"),
    ("io.open(1, 'wb')", "io.open(1|2)"),
    ("open('/dev/tty', 'w')", "open(/dev/tty)"),
    ("open('/proc/self/fd/1', 'w')", "open(/proc/self/fd/1)"),
    ("open(path, 'w')", None),
    ("open(True)", None),
    ("os.sendfile(1, f, 0, n)", "os.sendfile"),
    ("os.pwrite(fd, b, 0)", "os.pwrite"),
    ("subprocess.PIPE", None),
])
def test_the_scan_sees(code, shape):
    found = raw_fd_sites(code)
    if shape is None:
        assert not found, found
    else:
        assert found == Counter({f"<module> {shape}": 1}), found


def test_the_scan_names_the_enclosing_functions():
    code = "def a():\n    def b():\n        os.dup2(n, 2)\n    f = lambda: os.write(1, b'')\n"
    assert raw_fd_sites(code) == Counter({"a.b os.dup2": 1, "a.<lambda> os.write": 1})


def test_growth_is_per_file_and_shape():
    base = {"scripts/x.py": {"main os.dup2": (2, "-")}}
    assert growth(base, base) == []
    assert growth(base, {"scripts/x.py": {"run os.dup2": (2, "-")}}) == []  # renamed
    assert growth(base, {}) == []                                          # paid
    assert len(growth(base, {"scripts/x.py": {"main os.dup2": (3, "-")}})) == 1
    assert len(growth(base, {"scripts/x.py": {"main os.dup2": (2, "-"),
                                              "main os.write": (1, "-")}})) == 1
    assert len(growth(base, {"scripts/y.py": {"main os.dup2": (1, "-")}})) == 1


def test_the_list_is_read_back_from_this_files_own_source():
    """What the base comparison reads is what this run holds."""
    mine = listed_in(Path(__file__).read_text(encoding="utf-8"))
    assert by_shape(mine) == by_shape(LISTED)
