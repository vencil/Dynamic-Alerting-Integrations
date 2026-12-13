"""The judgement process of ``generator_service`` (#2901, ADR-036 §3).

``run_child`` is called in the process the long-running service has just
forked, and never returns. In order:

1. ``os.setsid()`` — its own process group, so the service can end it and
   everything it started (git, da-guard, da-read) with one ``killpg``; then
   ``RLIMIT_DATA``.
2. Take the conf.d files of the base commit from git objects — ``git ls-tree
   -r -z`` and one ``git cat-file --batch`` — never from a working tree and
   never with ``git archive`` (it applies ``.gitattributes`` export rules).
   A failed read is retried once.
3. Write them under the job directory, at ``repo/<--config-subdir>`` — the
   regular files (mode 100644 / 100755) only. Every other entry (a symlink, a gitlink, any other mode)
   is not written: it is handed to the generator as not_regular_file
   (#2981, ADR-036 §3), unless it is hidden (no reader reads those) or the
   request writes or deletes that path; its parent directories are made,
   so it still occupies its path. Then apply the request's writes, in
   order.
4. Run the generator in this process — ``generate_alertmanager_routes.main``
   with ``--validate --strict --findings-json`` — with the service's parse
   cache installed (``_lib_parse_cache``), so an unchanged file is not read
   through ``da-guard parse-tree`` again (ADR-036 step 4: the generator reads
   conf.d from parse-tree; da-guard is on the image's $PATH). On a pass
   whose key verdict completed, a request that asks to render (#4570) also
   gets the tree's ``da-guard confd-split`` with the base commit's render
   config (`render`).
5. When any external program of the run did not run (``_lib_tool_fault``:
   not there, could not be executed, timed out, ended by a signal, an exit
   code or output it never gives, older than this tool), the result is
   ``tool_fault`` with those records — whatever the generator concluded
   without it, rc 0 included (#3862). One the Go runtime ended for want of
   memory under the memory limit (``_lib_tool_fault.end_reason``: one of its
   crash signals, or exit 2 with its own out-of-memory line) while the
   judgement ran is that write's ``memory`` instead — never ``ran``, whatever the
   generator concluded without it; a fault in the same judgement wins. In
   the key verdict that end is the verdict's own ``memory`` (ADR-038
   decision 5: a verdict not completed, with its reason).
6. Report over one pipe (``_gsvc_proto`` frames): the content hashes of the
   base tree's files as soon as the tree is read, each new parse-cache entry the moment its
   parse finishes, and the result last — so a process the deadline kills
   still hands back every parse it completed. Then ``os._exit``.

A warming run (``generator_service``'s pre-warm) is the same, with no writes
and its result ignored: it exists only to fill the cache.

Its exit status is how the service tells "no complete result" apart: it
exits 0 only after the end frame is written.
"""
from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import resource
import signal
import stat
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout

# ⛔ Imported here, at the service's start: the judgement process is a fork,
# so it finds every generator module already loaded (ADR-036 §3).
import generate_alertmanager_routes as gar  # noqa: E402
import _grar_parse  # noqa: E402
import _lib_confd  # noqa: E402
import _lib_key_verdict  # noqa: E402
import _lib_tenant_values  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _lib_parse_tree  # noqa: E402
import _lib_tool_fault  # noqa: E402
from _lib_label import printable_stderr  # noqa: E402  (#4626)
from _lib_validation import shown_file  # noqa: E402  (#3961: the author's paths into a message)
# #3981: every write under the job directory is a runtime class write.
from _lib_output import (  # noqa: E402
    OutputWriteError, make_runtime_dir, open_runtime_file, write_runtime_file,
)
from _gsvc_proto import (  # noqa: E402
    RENDER_CONFIG_FILE, ValidateRequest, entry_frame, frame, path_problem,
)

#: Tests only: called with a stage name (``"before_result"``,
#: ``"after_result"``, ``"after_end"``) in the judgement process. None in
#: service use.
TEST_HOOK: Optional[Callable[[str], None]] = None


_GIT_TIMEOUT_SECONDS = 600


class GitReadError(Exception):
    """Reading the base tree from git failed. *returncode*: git's exit
    code, None when it was not git's exit that failed."""

    def __init__(self, message: str, returncode: Optional[int] = None) -> None:
        super().__init__(message)
        self.returncode = returncode


class BadWrite(Exception):
    """A write cannot be applied to the base tree (HTTP 400)."""


@dataclass
class ChildJob:
    request: ValidateRequest
    job_dir: str
    repo: str
    config_subdir: str
    git: str
    object_format: str
    memory_limit: int
    policy_copy: Optional[str]
    policy_sha256: Optional[str]
    store_entries: Mapping
    max_transfer: int
    #: #2901 E2: a warming run — the generator's conf.d read only
    #: (``load_tenant_tree``, where every parse of the judgement happens),
    #: no writes, no verdict, no Alertmanager reading: it exists to fill the
    #: cache.
    warm: bool = False
    #: The judgement deadline (``time.monotonic()``, which the service's
    #: event loop clock is; the fork shares it): where the service ends this
    #: process. 0: none known — the key verdict is not started.
    deadline_at: float = 0.0
    #: The service's --max-result-bytes: the largest result frame it reads
    #: (a larger one it drops unread). 0: no limit known.
    max_result: int = 0


# ── git ──────────────────────────────────────────────────────────────────

_LOCAL_ENV_VARS: dict = {}


def git_env(git: str) -> dict:
    """The environment every git this service runs gets: the inherited one,
    less what would point git at another repository than --repo.

    ⛔ Which variables those are is git's own answer, `git rev-parse
    --local-env-vars` (GIT_DIR, GIT_WORK_TREE, GIT_COMMON_DIR,
    GIT_OBJECT_DIRECTORY, GIT_INDEX_FILE, …), asked of the configured git
    once — never a list kept here (#3739). An inherited GIT_DIR (a git hook
    sets one) made `git -C <--repo>` read that repository instead: a --repo
    that is no repository at all served the other one's tree.

    Kept from that list: the ``GIT_CONFIG*`` carriers (``GIT_CONFIG``,
    ``GIT_CONFIG_PARAMETERS``, ``GIT_CONFIG_COUNT`` and its
    ``GIT_CONFIG_KEY_n`` / ``VALUE_n``). They carry configuration, not where
    the repository is, and they are how ``safe.directory`` reaches a git
    that runs non-root with no writable HOME (the da-tools image: a
    read-only mount owned by another uid is "dubious ownership" without it).

    A git that cannot answer is refused (`GitReadError`; a git that cannot
    run, its OSError — the caller names --git) — never an empty list kept,
    which would pass every variable on, and never cached.

    --config-subdir is a path, not a pathspec: ':(glob)…' and friends are
    read as the literal name they spell (#3392)."""
    if git not in _LOCAL_ENV_VARS:
        # A git that cannot run raises its OSError (the caller names --git).
        # No cwd of its own: a relative --git is resolved where the service
        # started, as every other run of it is.
        proc = subprocess.run([git, "rev-parse", "--local-env-vars"], capture_output=True,
                              check=False, timeout=60)
        names = proc.stdout.decode("ascii", "replace").split()
        if proc.returncode != 0 or "GIT_DIR" not in names:
            raise GitReadError(f"`rev-parse --local-env-vars` did not list the repository "
                               f"variables (exit {proc.returncode})")
        _LOCAL_ENV_VARS[git] = frozenset(n for n in names if not n.startswith("GIT_CONFIG"))
    env = {k: v for k, v in os.environ.items() if k not in _LOCAL_ENV_VARS[git]}
    # #4570: no system-wide attributes (/etc/gitattributes): what a render
    # judges are the base commit's attributes (`CHECK_ATTR_ARGV`).
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1",
               GIT_ATTR_NOSYSTEM="1")
    return env


def run_git(git: str, repo: str, *args: str, stdin=None, stdin_bytes: Optional[bytes] = None) -> bytes:
    """*git* ``-C`` *repo* *args*: its stdout, or `GitReadError`. Its stdin
    is the file *stdin*, or the bytes *stdin_bytes*."""
    env = git_env(git)
    # The judgement deadline ends this (killpg on the whole group) long
    # before the timeout; the timeout only bounds a git that outlives it.
    proc = subprocess.run([git, "-C", repo, *args], stdin=stdin, input=stdin_bytes,
                          capture_output=True, env=env, check=False,
                          timeout=_GIT_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        err = printable_stderr(proc.stderr) or "no message on stderr"
        sub = next((a for a in args if not a.startswith("-") and "=" not in a), args[0])
        raise GitReadError(f"git {sub} exited {proc.returncode}: {err}", proc.returncode)
    return proc.stdout


def _git(job: ChildJob, *args: str, stdin=None) -> bytes:
    return run_git(job.git, job.repo, *args, stdin=stdin)


def tree_entries(git: str, repo: str, commit: str, sub: str) -> list[tuple[str, str, str]]:
    """``(mode, object id, path below conf.d)`` for every entry of the config
    subdirectory *sub* (normalised: ``""`` is the root) in *commit* — the
    one reading of where conf.d is: the judgement's (`read_tree`) and the
    service's start (#3392, `generator_service._check_config_subdir`)."""
    out = run_git(git, repo, "ls-tree", "-r", "-z", commit, "--", sub or ".")
    entries: list[tuple[str, str, str]] = []
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, _tab, raw_path = rec.partition(b"\t")
        try:
            mode, _type, oid = meta.decode("ascii").split(" ")
        except ValueError as exc:
            # git's own fields, not the author's: a fixed sentence, never the
            # record — its path is the author's file name (#3961).
            raise GitReadError("unreadable ls-tree record: its mode / type / object id do not parse") from exc
        # A name that is not valid UTF-8 is not refused here: it goes into the
        # tree as its bytes (surrogateescape, which the filesystem calls
        # encode back to them),
        # and da-guard refuses the tree naming it escaped, as for the CLI —
        # the one exception of `_lib_validation.shown_file` (ADR-036 step 9,
        # #3703); no second place names it (#3961).
        path = raw_path.decode("utf-8", "surrogateescape")
        if sub:
            if not path.startswith(sub + "/"):
                continue
            path = path[len(sub) + 1:]
        entries.append((mode, oid, path))
    return entries


def path_mode(git: str, repo: str, commit: str, path: str) -> str | None:
    """The tree mode of *path* itself in *commit* (``040000`` for a
    directory), or None when the tree has no entry there."""
    out = run_git(git, repo, "ls-tree", "-z", commit, "--", path)
    rec = out.split(b"\0", 1)[0]
    return rec.split(b" ", 1)[0].decode("ascii") if rec else None


def read_tree(job: ChildJob) -> list[tuple[str, str, str, bytes]]:
    """``(mode, blob id, path below conf.d, content)`` for every entry of
    the config subdirectory in the base commit; content is empty for a
    gitlink. ``config_subdir`` arrives normalised by the service's start
    (generator_service._normalize_config_subdir): ``""`` is the root."""
    entries = tree_entries(job.git, job.repo, job.request.base_commit, job.config_subdir)
    blobs = [oid for mode, oid, _p in entries if mode != "160000"]
    contents: dict[str, bytes] = {}
    if blobs:
        ids_file = os.path.join(job.job_dir, "blob-ids")
        write_runtime_file(ids_file, b"".join(oid.encode("ascii") + b"\n" for oid in blobs))
        with open(ids_file, "rb") as fh:
            data = _git(job, "cat-file", "--batch", stdin=fh)
        pos = 0
        for oid in blobs:
            nl = data.find(b"\n", pos)
            if nl < 0:
                raise GitReadError("cat-file output ended early")
            head = data[pos:nl].decode("ascii", "replace").split(" ")
            if len(head) != 3 or head[0] != oid or head[1] != "blob":
                raise GitReadError(f"cat-file: unexpected header {head!r}")
            size = int(head[2])
            body = data[nl + 1:nl + 1 + size]
            if len(body) != size or data[nl + 1 + size:nl + 2 + size] != b"\n":
                raise GitReadError("cat-file output ended early")
            contents[oid] = body
            pos = nl + 2 + size
    return [(mode, oid, path, contents.get(oid, b""))
            for mode, oid, path in entries]


# ── the tree on disk ─────────────────────────────────────────────────────

def _parent_dir(root: str, rel: str, err: type) -> str:
    """The directory *rel* goes into, created below *root* without passing
    through a symlink or a file (a tree entry or a write must not land
    outside the job directory)."""
    parts = rel.split("/")
    cur = root
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            make_runtime_dir(cur, exist_ok=False)
            continue
        if not stat.S_ISDIR(st.st_mode):
            raise err(f"{shown_file(rel)}: '{shown_file(part)}' in its path is not a directory in the base tree")
    return cur


def _write_file(root: str, rel: str, content: bytes, err: type) -> None:
    """*content* at *rel* below *root*, through the runtime file entry
    (#3981: what is there is unlinked, the file made anew 0600, never
    through a symlink); a directory there is *err*, as it always was."""
    parent = _parent_dir(root, rel, err)
    target = os.path.join(parent, rel.split("/")[-1])
    try:
        write_runtime_file(target, content)
    except OutputWriteError as exc:
        if exc.errno == errno.EISDIR:
            raise err(f"{shown_file(rel)}: is a directory in the base tree") from exc
        raise


REGULAR_MODES = ("100644", "100755")


def materialise(root: str, tree: list[tuple[str, str, str, bytes]]) -> dict[str, str]:
    """Write the regular files of *tree* below *root* (created when the tree
    has entries); return the other entries as {path: mode}.

    #2981 (ADR-036 §3): read from git objects, a symlink is its link text
    and a gitlink is nothing — neither is the file a filesystem reader
    would follow to. Writing the link back as a symlink made the verdict
    depend on what the text happened to point at (or parse as), so every
    entry that is not a regular file is judged not_regular_file instead
    (_grar_parse.set_git_irregular_entries). Such an entry is still a tree
    entry at its path: its parent directories are made, so a write of one
    of them meets a directory there and is refused as for a regular file
    (apply_writes). A hidden one (a path component Go classes `hidden`) is
    left out without a word: every reader skips it, whatever its shape.
    Which component is hidden is Go's answer (`classify_names`, one names-mode
    run for every component of every such entry — #3206, no name rule here);
    raises `_lib_parse_tree.ParseTreeError` when da-guard cannot answer."""
    if tree:
        make_runtime_dir(root, parents=True)
    others: list[tuple[str, str]] = []
    for mode, _oid, rel, content in tree:
        if path_problem(rel) is not None:
            raise GitReadError(f"tree entry with an unusable path: '{shown_file(rel)}'")
        if mode in REGULAR_MODES:
            _write_file(root, rel, content, GitReadError)
        else:
            others.append((rel, mode))
    # #3961: an entry whose path is not valid UTF-8 is put on disk as what a
    # checkout makes of it at that name — here an empty directory, the
    # gitlink's checkout; a symlink's text is never written (#2981) — and
    # da-guard judges the tree as for the CLI: it refuses it naming the
    # path escaped (ADR-036 step 9), or skips it below a hidden directory.
    # Nothing in Python names it, and names mode (JSON) cannot carry it.
    not_text = [(rel, mode) for rel, mode in others if not _is_text(rel)]
    others = [(rel, mode) for rel, mode in others if _is_text(rel)]
    for rel, _mode in not_text:
        target = os.path.join(_parent_dir(root, rel, GitReadError), rel.split("/")[-1])
        if not os.path.lexists(target):
            make_runtime_dir(target, exist_ok=False)
    parts = sorted({part for rel, _m in others for part in rel.split("/")})
    classes = _lib_parse_tree.classify_names(parts) if parts else {}
    irregular: dict[str, str] = {}
    for rel, mode in others:
        if not any(classes[part].cls == "hidden" for part in rel.split("/")):
            _parent_dir(root, rel, GitReadError)
            irregular[rel] = mode
    return irregular


def _is_text(rel: str) -> bool:
    """Whether *rel* is valid UTF-8 (`tree_entries` surrogate-escapes a
    path that is not)."""
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def apply_writes(root: str, request: ValidateRequest,
                 irregular: "dict[str, str] | None" = None) -> list[dict]:
    """Apply the request's writes, in order; the ``validated.files`` records.

    *irregular* (materialise's answer, updated in place) holds the entries
    that occupy a path but are not on disk. Each write sees the tree the
    writes before it left: one below such an entry is refused, as one below
    a file is, and one that writes or deletes the entry's own path takes it
    out (tenant-api writes a regular file there, or leaves nothing). Only
    after a delete may a later write go below it: once written, the path is
    a regular file, and a write below it is refused as above. A write of a directory that holds one meets that directory
    (materialise made it) and is refused like any other."""
    if irregular is None:
        irregular = {}
    files: list[dict] = []
    if request.writes:
        make_runtime_dir(root, parents=True)
    for w in request.writes:
        parts = w.path.split("/")
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in irregular:
                raise BadWrite(f"{shown_file(w.path)}: '{shown_file(parts[i - 1])}' in its path is not a directory "
                               f"in the base tree")
        irregular.pop(w.path, None)
        if w.delete:
            parent = _parent_dir(root, w.path, BadWrite)
            target = os.path.join(parent, w.path.split("/")[-1])
            if os.path.isdir(target) and not os.path.islink(target):
                raise BadWrite(f"{shown_file(w.path)}: is a directory in the base tree")
            if os.path.lexists(target):
                os.unlink(target)
            files.append({"path": w.path, "deleted": True})
        else:
            content = w.content
            _write_file(root, w.path, content, BadWrite)
            files.append({"path": w.path,
                          "sha256": hashlib.sha256(content).hexdigest()})
    return files


# ── the judgement process ────────────────────────────────────────────────

def _exit_code_of(exc: SystemExit) -> int:
    if exc.code is None:
        return 0
    if isinstance(exc.code, int):
        return exc.code
    return 1


def _send(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


class _Stream:
    """The pipe to the long-running process: entries go out as they are
    made, within the per-judgement transfer cap (past it they are dropped —
    the verdict does not depend on them)."""

    def __init__(self, fd: int, cap: int) -> None:
        self.fd, self.cap, self.used = fd, cap, 0

    def send(self, data: bytes) -> None:
        _send(self.fd, data)

    def entry(self, key: tuple[str, str], value: bytes) -> None:
        piece = entry_frame(key, value)
        if self.used + len(piece) > self.cap:
            return
        self.used += len(piece)
        _send(self.fd, piece)


def _judge(job: ChildJob, stream: _Stream) -> dict:
    # #3961: the program-end records `_judge` answers from (a memory end,
    # the faults read after it) are this judgement's only: whatever this
    # process recorded before is cleared here, by the one reader of them.
    _lib_tool_fault.clear()
    # #4570: conf.d where --repo has it (below ``repo/``, apart from the job's
    # own files), so a render finds the render config beside it as in --repo.
    tree_dir = judged_tree_dir(job)
    tree = None
    for attempt in (1, 2):
        try:
            tree = read_tree(job)
            break
        except (GitReadError, OSError, subprocess.SubprocessError) as exc:
            print(f"generator-service: git read attempt {attempt} failed: {exc}",
                  file=sys.stderr)
    if tree is None:
        return {"outcome": "git_read"}
    try:
        irregular = materialise(tree_dir, tree)
    except (GitReadError, OSError) as exc:
        print(f"generator-service: base tree not written: {exc}", file=sys.stderr)
        return {"outcome": "git_read"}
    except _lib_parse_tree.ParseTreeError as exc:
        # Not a git read: da-guard could not say which path components are
        # hidden (names mode). Its own outcome, so the reply does not blame git.
        msg = " ".join(str(exc).split())
        print(f"generator-service: da-guard could not classify the base tree's "
              f"path names: {msg}", file=sys.stderr)
        return {"outcome": "da_guard"}
    except MemoryError:
        # Names mode ended by a signal, or out of memory, under RLIMIT_DATA
        # (this process's own allocation too): `_lib_parse_tree` recorded
        # which (#3862). Answered as the generator's run is: `run_child`
        # reports a recorded fault (a SIGKILL: `signalled`) as tool_fault
        # first; otherwise it is this write's memory.
        return {"outcome": "memory"}
    # #2901 E2: the base tree's files, as soon as they are known — the
    # long-running process pins them even if this process is killed. By the
    # cache's own key (SHA-256 of the path below conf.d and the content,
    # ADR-036 step 4), not the git blob id.
    stream.send(frame(b"B", json.dumps(sorted(
        {_lib_parse_cache.content_key(p, c) for mode, _o, p, c in tree
         if mode != "160000"})).encode("utf-8")))
    base = written_base(tree, job.request)
    try:
        files = apply_writes(tree_dir, job.request, irregular)
    except BadWrite as exc:
        print(f"generator-service: write refused: {exc}", file=sys.stderr)
        return {"outcome": "bad_request"}

    if job.warm:
        return _warm(job, tree_dir, stream)

    # #2901 E1: every new entry goes down the pipe the moment it is made.
    cache = _lib_parse_cache.ParseCache(job.store_entries,
                                        on_store=stream.entry)
    out = run_judgement(job, tree_dir, irregular, base, files, cache)
    if job.request.render and render_wanted(out):
        # #4570: within the same judgement deadline (the service ends this
        # process there, as for the generator and the key verdict).
        out = {**out, **render(job, tree_dir)}
    return out


# ── the key verdict (ADR-038 decision 5) ─────────────────────────────────
#
# After a write the generator passes, the shared verdict on the keys of the
# tenants the write touches (_lib_key_verdict.judge_tree, `--tenant`), in
# this process, under its RLIMIT_DATA, within the same judgement deadline as
# the generator: it has no deadline of its own and does not yield to a
# waiting write. A verdict that does not fit — out of time or memory,
# da-guard failing — is reported as not completed, with
# the reason. The counterfactual of `disable` (`--disable-effects`) is
# computed for the requested tenants only (da-guard's subset). Its cost grows
# with the tree (measured: about 1.2 s at 1000 tenants, 3 s at 2500, 6 s at
# 5000 on one CPU, #3206).

#: The verdict stops this long before the judgement deadline, so the result
#: is still sent in time — with room for a C call (a JSON decode of
#: da-guard's output, a wait for the killed da-guard) that holds off the
#: alarm until it returns.
VERDICT_RESERVE_SECONDS = 2.0
#: Less time than this left for the verdict: it is not started.
VERDICT_MIN_SECONDS = 0.5
#: Findings that do not block sent at most (the rest counted in
#: ``truncated``). Blocking findings are never dropped: the write is refused
#: on them (ADR-038 §5), so a refusal must list every one.
VERDICT_MAX_FINDINGS = 1000


class _VerdictDeadline(BaseException):
    """The judgement deadline, less the reserve, ran out (SIGALRM). A
    BaseException, so no ``except Exception`` on the way swallows it."""


def _on_alarm(_signum, _frame) -> None:
    raise _VerdictDeadline()


def written_scope(job: ChildJob, tree_dir: str, base: "dict[str, bytes]",
                  reader: "_lib_parse_cache.ConfdReader") -> "tuple[list[str], list[str]]":
    """``(platform paths, tenants)`` of the write (ADR-038 §5).

    *tenants*: those the written files declare, before and after the write
    (a tenant file's ``tenants:``, and a root platform file's — its
    per-tenant platform defaults), read through the installed cache, where
    the generator's run (after) and the long-running process (before) left
    them.

    *platform paths*: the written files whose keys reach tenants they do
    not name: a defaults file at any depth, or a root platform file with
    ``profiles:`` before or after (the verdict reads profiles from those
    files too: ``da-guard key-verdict``'s profile layer). What a path is, is Go's
    classification of the tree after the write (*reader*'s listing); a
    deleted path, gone from it, by its name alone. A file no reader selects
    (a hidden one, a ``_`` file below the root that is not a defaults file)
    declares nothing."""
    listing = _lib_confd.config_listing(tree_dir, reader=reader)
    after = {e.path: e for e in listing.config_files()} if listing is not None else {}
    deleted = sorted({w.path.split("/")[-1] for w in job.request.writes if w.delete})
    named = _lib_parse_tree.classify_names(deleted) if deleted else {}
    cache = _lib_parse_cache.active()
    platform: list[str] = []
    tenants: set[str] = set()
    for w in job.request.writes:
        if any(part.startswith(".") for part in w.path.split("/")):
            continue  # hidden: no reader walks into it
        if w.delete:
            e = named.get(w.path.split("/")[-1])
            cls, root_platform = (e.cls if e else None), (e is not None and e.reserved and "/" not in w.path)
        else:
            e = after.get(w.path)
            cls, root_platform = (e.cls if e else None), (e is not None and e.root_platform_file)
        if cls == "defaults":
            platform.append(w.path)
            continue
        if cls != "tenant" and not root_platform:
            continue  # declares nothing a reader serves
        docs = []
        try:
            before = base.get(w.path)
            if before is not None:
                key = (_lib_parse_cache.content_key(w.path, before), _lib_parse_cache.VALUES.name)
                doc = cache.cached(key) if cache is not None else _lib_parse_cache.MISS
                if doc is _lib_parse_cache.MISS:
                    doc = _lib_parse_cache.read_text_as(tree_dir, w.path, before)
                docs.append(doc)
            if not w.delete:
                docs.append(reader.read(os.path.join(tree_dir, w.path)))
        except (_lib_parse_cache.NotSelected, _lib_parse_cache.FileUnreadable):
            continue  # declares nothing the exporter serves
        if root_platform and any(isinstance(d, dict) and d.get("profiles") for d in docs):
            platform.append(w.path)
            continue
        for doc in docs:
            block = doc.get("tenants") if isinstance(doc, dict) else None
            if isinstance(block, dict):
                tenants.update(str(t) for t in block)
    return platform, sorted(tenants)


def written_base(tree: "list[tuple[str, str, str, bytes]]",
                 request: ValidateRequest) -> "dict[str, bytes]":
    """The content before the write of each path *request* writes that the
    base *tree* holds as a regular file — what the key verdict reads the
    write's "before" from (``written_scope``)."""
    written = {w.path for w in request.writes}
    return {p: c for mode, _o, p, c in tree if p in written and mode in ("100644", "100755")}


def run_judgement(job: ChildJob, tree_dir: str, irregular: "dict[str, str]",
                  base: "dict[str, bytes]", files: list,
                  cache: "_lib_parse_cache.ParseCache") -> dict:
    """The judgement proper, on *tree_dir* with the write applied: the route
    generator (`--validate --strict`), then — when it passes — the key
    verdict, each read through *cache*. `run_child` answers with it, and
    `measure_judgement_budget.py` times it, so the measurement is of this
    code and cannot drift from it (#3354: a copy of it there had kept
    `served-values` after the container moved to `key-verdict`, and judged
    every credential as blocking where the container scopes them).
    *base* is the written paths' content before the write, *files* what
    `apply_writes` returned."""
    findings_path = os.path.join(job.job_dir, "findings.json")
    argv = ["--config-dir", tree_dir, "--validate", "--strict",
            "--findings-json", findings_path]
    if job.policy_copy is not None:
        argv += ["--policy", job.policy_copy]
    _lib_parse_cache.install(cache)
    _grar_parse.set_git_irregular_entries(irregular)
    _grar_parse.forget_tree_tenants()
    rc, memory = 1, False
    try:
        # ADR-038 §5: not the CLI's key verdict — this process judges the
        # keys itself below (key_verdict()), after a pass and within this
        # judgement's deadline; the CLI's would judge every write a second time.
        # #1560 ⑤-b: a credential written out refuses the write only in a
        # file the write changes (ADR-038 decision 5: tenant-api refuses by
        # what the files it writes hold); elsewhere it is a NOTICE. A deleted
        # file holds nothing.
        gar.main(argv, key_verdict=False,
                 credential_scope=frozenset(w.path for w in job.request.writes
                                            if not w.delete))
        rc = 0
    except SystemExit as exc:
        rc = _exit_code_of(exc)
    except MemoryError:
        memory = True
    except Exception:  # noqa: BLE001 — the CLI would die with its crash code, too
        traceback.print_exc()
        from _lib_exitcodes import effective_crash_exit_code  # loaded with gar (#3090)
        rc = effective_crash_exit_code()
    except BaseException:  # noqa: BLE001 — e.g. KeyboardInterrupt: not a crash code
        traceback.print_exc()
        rc = 1
    finally:
        _lib_parse_cache.install(None)
        _grar_parse.set_git_irregular_entries(None)
    sys.stdout.flush()
    sys.stderr.flush()
    common = {
        "validated": {"base_commit": job.request.base_commit, "files": files,
                      "policy_sha256": job.policy_sha256},
        "cache": {"parses": cache.parses, "hits": len(cache.hits),
                  "stored": len(cache.new), "unreadable": cache.rejected_entries},
        "hit_keys": [list(k) for k in cache.hits],
        # #3354: the tree's size, for da_generator_tree_tenants (None: the
        # generator never got as far as reading the tree).
        "tree_tenants": _grar_parse.last_tree_tenants(),
    }
    # #3862: a program the Go runtime ended under the memory limit gave the
    # generator nothing: whatever it concluded without it is no verdict.
    if memory or cache.memory_error or _lib_tool_fault.memory_ends():
        return {"outcome": "memory", **common}
    try:
        with open(findings_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {"outcome": "incomplete", **common}
    if not isinstance(doc, dict) or doc.get("exit_code") != rc:
        return {"outcome": "incomplete", **common}
    out = {"outcome": "ran", "rc": rc, "findings": doc, **common}
    if rc == 0:
        # A write the generator refuses is refused whatever the verdict
        # says; one it passes gets the verdict (ADR-038 §5).
        out["key_verdict"] = key_verdict(job, tree_dir, base, cache)
        out["hit_keys"] = [list(k) for k in cache.hits]  # the verdict's hits keep their entries too
    return out


def key_verdict(job: ChildJob, tree_dir: str, base: "dict[str, bytes]",
                cache: "_lib_parse_cache.ParseCache") -> dict:
    """The verdict's report: ``status`` complete or not_completed (with
    ``reason`` no_time / deadline / memory / error / platform_file; #3961: no free text), ``tenants`` judged, ``seconds``, and
    when complete the findings."""
    started = time.monotonic()
    try:
        return _key_verdict(job, tree_dir, base, cache, started)
    except _VerdictDeadline:
        # The alarm came after the verdict's own handlers, on its way out.
        signal.setitimer(signal.ITIMER_REAL, 0)
        return {"status": "not_completed", "reason": "deadline", "tenants": 0,
                "seconds": round(time.monotonic() - started, 3)}


def kept_findings(findings: list) -> "tuple[list, int]":
    """``(sent, truncated)``: every finding that blocks (the verdict's own
    ``blocks``, #3016), then the others up to VERDICT_MAX_FINDINGS in all;
    ``truncated`` counts the others dropped."""
    errors = [f for f in findings if f.blocks]
    others = [f for f in findings if not f.blocks]
    room = max(0, VERDICT_MAX_FINDINGS - len(errors))
    return errors + others[:room], max(0, len(others) - room)


def _key_verdict(job: ChildJob, tree_dir: str, base: "dict[str, bytes]",
                 cache: "_lib_parse_cache.ParseCache", started: float) -> dict:
    budget = job.deadline_at - VERDICT_RESERVE_SECONDS - started if job.deadline_at else 0.0

    def report(status: str, **fields) -> dict:
        return {"status": status, "seconds": round(time.monotonic() - started, 3), **fields}
    if budget < VERDICT_MIN_SECONDS:
        return report("not_completed", reason="no_time", tenants=0)
    previous = signal.signal(signal.SIGALRM, _on_alarm)
    outer = signal.setitimer(signal.ITIMER_REAL, budget)  # a timer someone set before (a test runner's)
    # The verdict's parses are not streamed: a signal ending it in the middle
    # of writing an entry would leave half a frame on the pipe, and the
    # result after it unreadable. They stay in this process.
    on_store, cache.on_store = cache.on_store, None
    _lib_parse_cache.install(cache)
    tenants: list[str] = []
    try:
        # One reader for the whole verdict: its tree-mode document is read once.
        reader = _lib_parse_cache.ConfdReader(tree_dir)
        platform, tenants = written_scope(job, tree_dir, base, reader)
        if platform:
            # Its keys reach tenants it does not name: the whole tree's
            # verdict (the PR's CI) judges it, not this one.
            return report("not_completed", reason="platform_file", tenants=0)
        if not tenants:
            return report("complete", tenants=0, findings=[], truncated=0)
        verdict = _lib_key_verdict.judge_tree(
            tree_dir, tenants=tenants, timeout=budget, reader=reader)
        kept, truncated = kept_findings(verdict.findings)
        findings = [{"severity": f.severity, "kind": f.kind, "key": f.key, "file": f.file,
                     "tenants": list(f.tenants), "reason": f.reason, "hint": f.hint,
                     "blocks": f.blocks}
                    for f in kept]
        return report("complete", tenants=len(tenants), findings=findings, truncated=truncated)
    except _VerdictDeadline:
        return report("not_completed", reason="deadline", tenants=len(tenants))
    except MemoryError:
        return report("not_completed", reason="memory", tenants=len(tenants))
    except _lib_tenant_values.DaGuardError as exc:
        # The verdict's own reading of key-verdict's document (#3862): a
        # field of the wrong shape there is da-guard's output, not the tree's.
        if exc.binary_fault and not exc.fault_judged:
            _lib_tool_fault.record("da-guard", "key-verdict",
                                   "stale" if exc.stale else "bad_output")
        # A da-guard ended by a signal under RLIMIT_DATA (GOTRACEBACK=crash:
        # the Go runtime's own out-of-memory too) is its memory limit; so is
        # one that exited 2 out of memory before it read GOTRACEBACK
        # (`memory_end`, #3862).
        reason = "memory" if (exc.returncode or 0) < 0 or exc.memory_end else "error"
        return report("not_completed", reason=reason, tenants=len(tenants))
    except BaseException:  # noqa: BLE001 — reported as not completed, with its reason
        return report("not_completed", reason="error", tenants=len(tenants))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        if outer[0] > 0:
            signal.setitimer(signal.ITIMER_REAL,
                             max(outer[0] - (time.monotonic() - started), 0.001), outer[1])
        _lib_parse_cache.install(None)
        cache.on_store = on_store


# ── the render (#4570) ───────────────────────────────────────────────────
#
# A pass the request asked to render (``render: true``) also carries the
# split of the tree it judged: ``da-guard confd-split`` with the base
# commit's render config, as the repository's pre-commit hook and CI check
# run it (``da-tools init --deploy kustomize``), so tenant-api can commit
# the split in the same commit as the write and the CI's re-split finds no
# difference. Not cached: every render splits the tree of its own
# judgement, so no other base's or writes' split can come back.

#: How much of da-guard's stderr goes to the service's log with a render
#: refusal (#3961: never into the answer).
RENDER_DETAIL_CHARS = 2000


#: Below the job directory, where the judged tree goes as --repo has it:
#: ``<job_dir>/repo/<--config-subdir>``.
JUDGED_REPO_DIR = "repo"


def judged_tree_dir(job: ChildJob) -> str:
    """Where a judgement materialises conf.d: at --config-subdir below
    ``<job_dir>/repo``, so the parent directories are --repo's own and a
    render config written beside it is where da-guard looks (#4570)."""
    return os.path.join(job.job_dir, JUDGED_REPO_DIR,
                        *(job.config_subdir.split("/") if job.config_subdir else ()))


def render_config_rel(config_subdir: str) -> Optional[str]:
    """The render config's path in --repo: ``RENDER_CONFIG_FILE`` in the
    parent of *config_subdir* (normalised, ``""`` the root). None when conf.d
    is the repository root: no directory holds the render config beside it
    (the split would go inside the tree it splits)."""
    if not config_subdir:
        return None
    parent = config_subdir.rpartition("/")[0]
    return f"{parent}/{RENDER_CONFIG_FILE}" if parent else RENDER_CONFIG_FILE


def render_wanted(out: dict) -> bool:
    """Whether a judgement's result is one to render: the generator passed
    (rc 0) and the key verdict completed. Which of the verdict's findings
    refuse the write is tenant-api's call (the tenants it writes); a verdict
    that did not complete is refused whatever the split, and rendering
    would only spend the time its reason reports."""
    kv = out.get("key_verdict")
    return (out.get("outcome") == "ran" and out.get("rc") == 0
            and isinstance(kv, dict) and kv.get("status") == "complete")


def tree_entry(git: str, repo: str, commit: str, path: str) -> "tuple[str, str] | None":
    """``(mode, object id)`` of *path* itself in *commit*, or None when the
    tree has no entry there."""
    out = run_git(git, repo, "ls-tree", "-z", commit, "--", path)
    rec = out.split(b"\0", 1)[0]
    if not rec:
        return None
    try:
        mode, _type, oid = rec.partition(b"\t")[0].decode("ascii").split(" ")
    except ValueError as exc:
        raise GitReadError("unreadable ls-tree record: its mode / type / object id do not parse") from exc
    return mode, oid


def _detail(exc: BaseException) -> str:
    return " ".join(str(exc).split())[:RENDER_DETAIL_CHARS]


def render(job: ChildJob, tree_dir: str) -> dict:
    """``{"rendered": ...}`` for a pass, or ``{"outcome": ...}`` when it
    cannot be rendered: ``render_config`` (the base commit's render config is
    no regular file, or da-guard refuses it), ``unshippable`` (the tree
    cannot ship as shards: confd-split exit 1), ``git_read``, ``memory``.
    A da-guard that did not run is recorded (`_lib_tool_fault`) and
    `run_child` answers ``tool_fault``; a refusal's ``detail`` is for the
    service's log only.

    The render config is read from the base commit's git objects, never a
    working tree, and the tree split is *tree_dir*, the one judged — the
    base with the request's writes applied, at --config-subdir below
    ``<job_dir>/repo`` (`judged_tree_dir`). The render config is written in
    its parent, where --repo has it, so the split lands where da-guard puts
    it beside the file, and every path answered is relative to --repo."""
    rel = render_config_rel(job.config_subdir)
    if rel is None:
        return {"rendered": None}
    entry = None
    for attempt in (1, 2):
        try:
            entry = tree_entry(job.git, job.repo, job.request.base_commit, rel)
            break
        except (GitReadError, OSError, subprocess.SubprocessError) as exc:
            print(f"generator-service: render config read attempt {attempt} failed: {exc}",
                  file=sys.stderr)
    else:
        return {"outcome": "git_read"}
    if entry is None:
        return {"rendered": None}  # tenant-api decides whether that refuses the write
    mode, oid = entry
    if mode not in REGULAR_MODES:
        return {"outcome": "render_config",
                "detail": f"{rel} is no regular file in the base commit (mode {mode})"}
    try:
        content = _git(job, "cat-file", "blob", oid)
    except (GitReadError, OSError, subprocess.SubprocessError) as exc:
        print(f"generator-service: render config not read: {exc}", file=sys.stderr)
        return {"outcome": "git_read"}

    root = os.path.join(job.job_dir, JUDGED_REPO_DIR)
    confd = tree_dir  # the judged tree itself, at --config-subdir below root
    config = os.path.join(root, *rel.split("/"))
    if not os.path.isdir(confd):
        make_runtime_dir(confd, parents=True)  # an empty conf.d: git keeps no empty directory
    write_runtime_file(config, content)
    try:
        out_dir = os.path.realpath(_lib_parse_tree.render_out_dir(config))
    except _lib_parse_tree.TreeRefused as exc:
        # `--print` reads nothing but the file: its exit 2 is its refusal.
        return {"outcome": "render_config", "detail": _detail(exc)}
    except _lib_parse_tree.ParseTreeError as exc:
        return _render_fault(exc)  # recorded by _lib_parse_tree: tool_fault
    except MemoryError:
        return {"outcome": "memory"}
    out_rel = os.path.relpath(out_dir, os.path.realpath(root))
    if out_rel == os.curdir or out_rel.split(os.sep)[0] == os.pardir \
            or os.path.commonpath([out_dir, os.path.realpath(confd)]) == os.path.realpath(confd):
        return {"outcome": "render_config",
                "detail": f"{rel}: the split's directory is not beside conf.d"}
    try:
        _lib_parse_tree.confd_split_render(confd, config)
    except _lib_parse_tree.InputRefused as exc:
        return {"outcome": "unshippable", "detail": _detail(exc.reasons or exc)}
    except _lib_parse_tree.TreeRefused as exc:
        # Exit 2 of the split: a caller error, or a tree not read whole — of
        # a tree the generator has just read whole. No answer about the
        # write: a fault of the program (tool_fault, as every other).
        _lib_tool_fault.record("da-guard", _lib_parse_tree.CONFD_SPLIT, "unexpected_exit")
        return _render_fault(exc)
    except _lib_parse_tree.ParseTreeError as exc:
        return _render_fault(exc)
    except MemoryError:
        return {"outcome": "memory"}
    try:
        files = _split_files(out_dir, root)
    except MemoryError:
        return {"outcome": "memory"}  # reading or encoding the split, under RLIMIT_DATA
    except OSError as exc:
        # What da-guard said it wrote cannot be read back: its output is not
        # the one it gives (a fault of the program, as for any other).
        _lib_tool_fault.record("da-guard", _lib_parse_tree.CONFD_SPLIT, "bad_output")
        return _render_fault(exc)
    try:
        unpinned = unpinned_checkouts(job, confd, rel, [f["path"] for f in files])
    except MemoryError:
        return {"outcome": "memory"}
    except (GitReadError, subprocess.SubprocessError, OSError) as exc:
        # The base commit was read whole above: a check-attr that fails now
        # is the git program's fault (one older than 2.40 has no --source:
        # exit 129), never a retryable read of the request's base.
        _lib_tool_fault.record("git", CHECK_ATTR, _check_attr_fault(exc))
        return _render_fault(exc)
    if unpinned:
        return {"outcome": "render_config",
                "detail": "the base commit's .gitattributes must give each of these paths "
                          "`-text` (or `text eol=lf`), so that every checkout has the bytes split "
                          "here (`da-tools init --deploy kustomize` writes such a .gitattributes): "
                          + "; ".join(unpinned[:20])
                          + (f"; and {len(unpinned) - 20} more" if len(unpinned) > 20 else "")}
    return {"rendered": {"render_config": rel, "out_dir": "/".join(out_rel.split(os.sep)),
                         "files": files}}


#: The git attributes that can make a checkout's bytes differ from the git
#: object's (gitattributes(5): end-of-line conversion, filters, `$Id$`
#: expansion, re-encoding).
CHECKOUT_ATTRS = ("text", "eol", "crlf", "filter", "ident", "working-tree-encoding")

#: The subcommand a check-attr fault is recorded under (`_lib_tool_fault`).
CHECK_ATTR = "check-attr"

#: #4570: how every check-attr of this service runs (a render's and the
#: self-check's probe), after ``git -C <--repo>``: with no per-user
#: attributes file (``core.attributesFile``, ``~/.config/git/attributes``)
#: and, through `git_env`, no system one — sources a checkout of the
#: customer's repository elsewhere does not have. ⛔ ``$GIT_DIR/info/attributes``
#: cannot be turned off and outranks a commit's .gitattributes: the
#: self-check's probe refuses a --repo that has one answering
#: (``foreign_attributes``).
CHECK_ATTR_ARGV = ("-c", f"core.attributesFile={os.devnull}", CHECK_ATTR)

#: git's exit code for an option it does not know (`--source`: git < 2.40).
_GIT_USAGE_EXIT = 129


def _check_attr_fault(exc: BaseException) -> str:
    """The `_lib_tool_fault` reason of a check-attr that did not answer."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timed_out"
    if isinstance(exc, GitReadError):
        return "stale" if exc.returncode == _GIT_USAGE_EXIT else "unexpected_exit"
    if isinstance(exc, OSError):
        return _lib_tool_fault.os_error_reason(exc)
    return "unexpected_exit"


def _unpinned(attrs: "dict[str, str]") -> Optional[str]:
    """Why a path with *attrs* (check-attr's values) is not checked out as
    its object's bytes on every machine, or None.

    ⛔ Pinned means said by the attributes, not inferred from their absence:
    with ``text`` unspecified (no attribute at all) a checkout converts line
    endings by its own ``core.autocrlf`` / ``core.eol`` — a Windows clone
    with ``core.autocrlf=true`` writes CRLF — which no service can know.
    So: ``text`` set with ``eol=lf`` (normalized on commit, LF on every
    checkout), or ``text`` unset (``-text``, the ``binary`` macro: never
    converted). Any filter, ``ident``, ``working-tree-encoding`` or
    ``crlf`` rewrites the bytes on checkout whatever ``text`` says."""
    for name in ("filter", "ident", "working-tree-encoding", "crlf"):
        if attrs.get(name, "unspecified") not in ("unspecified", "unset"):
            return f"{name}={attrs[name]}"
    text, eol = attrs.get("text", "unspecified"), attrs.get("eol", "unspecified")
    if text == "unset" or (text == "set" and eol == "lf"):
        return None
    return f"text={text}, eol={eol}"


def unpinned_checkouts(job: ChildJob, confd: str, render_config: str,
                       out_paths: "list[str]") -> "list[str]":
    """#4570: the paths whose checkout is not pinned to their git object's
    bytes (`_unpinned`), each with the attributes that say so — the judged
    tree's files (below *confd*, at --config-subdir in --repo), the render
    config (*render_config*) and the split's files (*out_paths*), all
    relative to --repo. The service splits git objects; the repository's CI
    splits a checkout and compares it with the committed split, so the two
    agree only when no checkout converts any of them. The attributes are
    the base commit's (``git check-attr --source``, git 2.40+), never a
    working tree's; a write of a ``.gitattributes`` counts as unpinned (it
    changes them for the commit the write lands in). ``-z`` output is
    ``path NUL attribute NUL value NUL`` per attribute."""
    paths = []
    for dirpath, dirnames, names in os.walk(confd):
        dirnames.sort()
        for name in sorted(names):
            rel = os.path.relpath(os.path.join(dirpath, name), confd).split(os.sep)
            paths.append("/".join([job.config_subdir, *rel]) if job.config_subdir else "/".join(rel))
    paths += [render_config, *out_paths]
    found = [f"{shown_file(w.path)}: a .gitattributes written" for w in job.request.writes
             if w.path.rsplit("/", 1)[-1] == ".gitattributes"]
    out = run_git(job.git, job.repo, *CHECK_ATTR_ARGV, "-z", "--stdin", "--source", job.request.base_commit,
                  *CHECKOUT_ATTRS, stdin_bytes=b"".join(os.fsencode(p) + b"\0" for p in paths))
    fields = out.split(b"\0")
    attrs: "dict[str, dict[str, str]]" = {}
    for i in range(0, len(fields) - 2, 3):
        path, name, value = (f.decode("utf-8", "surrogateescape") for f in fields[i:i + 3])
        attrs.setdefault(path, {})[name] = value
    for path in paths:
        why = _unpinned(attrs.get(path, {}))
        if why is not None:
            found.append(f"{shown_file(path)}: {why}")
    return found


def _split_files(out_dir: str, root: str) -> list:
    """Every file below *out_dir*, its path relative to *root* (POSIX),
    sorted by path: ``{path, content_b64, sha256}``."""
    files = []
    for dirpath, dirnames, names in os.walk(out_dir):
        dirnames.sort()
        for name in names:
            path = os.path.join(dirpath, name)
            with open(path, "rb") as fh:
                data = fh.read()
            files.append({"path": "/".join(os.path.relpath(path, root).split(os.sep)),
                          "content_b64": base64.b64encode(data).decode("ascii"),
                          "sha256": hashlib.sha256(data).hexdigest()})
    files.sort(key=lambda f: f["path"])
    return files


def _render_fault(exc: BaseException) -> dict:
    """A da-guard of the render that did not run, its fault recorded in
    `_lib_tool_fault`: `run_child` answers ``tool_fault``."""
    print(f"generator-service: render: {_detail(exc)}", file=sys.stderr)
    return {"rendered": None}


def _close_inherited(keep: int) -> None:
    limit = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    top = limit if 0 < limit < (1 << 20) else 65536
    os.closerange(3, keep)
    os.closerange(keep + 1, top)


def _warm(job: ChildJob, tree_dir: str, stream: "_Stream") -> dict:
    cache = _lib_parse_cache.ParseCache(job.store_entries,
                                        on_store=stream.entry)
    _lib_parse_cache.install(cache)
    try:
        gar.load_tenant_tree(tree_dir, strict_policies=True)
    except SystemExit:
        pass  # an unusable tree: whatever was parsed has been sent
    finally:
        _lib_parse_cache.install(None)
    outcome = "memory" if cache.memory_error or _lib_tool_fault.memory_ends() else "warmed"
    return {"outcome": outcome,
            "cache": {"parses": cache.parses, "hits": len(cache.hits),
                      "stored": len(cache.new), "unreadable": cache.rejected_entries}}


#: The keys of a result the service reads beside its outcome, kept when the
#: result is replaced by a smaller one (`result_payload`).
_KEPT_KEYS = ("validated", "cache", "hit_keys", "tree_tenants")


def result_payload(result: dict, max_result: int) -> bytes:
    """*result* as the R frame's payload. #4570: one over *max_result* (the
    service's --max-result-bytes; 0: none) would be dropped unread by the
    service and answered ``incomplete`` with no word of why: it is replaced
    by ``too_large`` naming its size. One that cannot even be encoded under
    RLIMIT_DATA is ``memory``."""
    def encoded(doc: dict) -> bytes:
        # The frame the service decodes (`json.loads`), not output for a
        # person: compact, as the R frame has always been — one call for
        # every form it takes.
        return json.dumps(doc).encode("utf-8")

    try:
        payload = encoded(result)
    except MemoryError:
        payload = None
        small = {"outcome": "memory"}
    else:
        if not max_result or len(payload) <= max_result:
            return payload
        small = {"outcome": "too_large", "size": len(payload), "limit": max_result}
    del payload
    kept = encoded({**small, **{k: result[k] for k in _KEPT_KEYS if k in result}})
    # What it keeps may itself be over: the outcome alone, which is not.
    return kept if not max_result or len(kept) <= max_result else encoded(small)


def run_child(job: ChildJob, result_fd: int) -> None:
    """The forked judgement process: judge, report on *result_fd*, exit."""
    code = 70
    try:
        os.setsid()
        resource.setrlimit(resource.RLIMIT_DATA, (job.memory_limit, job.memory_limit))
        # Every da-guard this judgement starts inherits that limit; one ended
        # by a signal is this judgement's memory (#2906), and it leaves no
        # core file behind.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        _lib_parse_tree.run_under_memory_limit()
        # ⛔ Close every inherited descriptor but stdio and the result pipe:
        # a fork copies the service's open client connections and its
        # listening socket, and a judgement (or warming run) holding a
        # client's socket keeps that client waiting for EOF after the
        # service has answered and closed its side.
        _close_inherited(result_fd)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGCHLD):
            signal.signal(sig, signal.SIG_DFL)
        try:
            signal.set_wakeup_fd(-1)
        except ValueError:
            pass
        os.chdir(job.job_dir)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        for fd, name in ((1, "stdout"), (2, "stderr")):
            out = open_runtime_file(os.path.join(job.job_dir, name))
            os.dup2(out, fd)
            os.close(out)
        stream = _Stream(result_fd, job.max_transfer)
        result = _judge(job, stream)  # starts from no program-end records
        faults = _lib_tool_fault.faults()  # not a memory end: `_judge` answered that
        if faults:
            # #3862: a verdict reached without one of its programs is no
            # verdict — before `ran`, rc 0 included, and before `memory`.
            result = {"outcome": "tool_fault",
                      "faults": [f.as_dict() for f in faults],
                      # tree_tenants: the tree was read all the same, and
                      # da_generator_tree_tenants is the latest one read (#3354).
                      **{k: result[k] for k in ("validated", "cache", "hit_keys",
                                                "tree_tenants")
                         if k in result}}
        sys.stdout.flush()
        sys.stderr.flush()
        payload = result_payload(result, job.max_result)
        if TEST_HOOK is not None:
            TEST_HOOK("before_result")
        _send(result_fd, frame(b"R", payload))
        if TEST_HOOK is not None:
            TEST_HOOK("after_result")
        _send(result_fd, frame(b"Z", b""))
        if TEST_HOOK is not None:
            TEST_HOOK("after_end")
        code = 0
    except BaseException:  # noqa: BLE001 — no complete result: the exit says so
        try:
            traceback.print_exc()
            sys.stderr.flush()
        except BaseException:  # noqa: BLE001
            pass
    finally:
        os._exit(code)
