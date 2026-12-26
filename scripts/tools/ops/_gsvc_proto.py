"""Request checks, result frames and the parse-cache store of generator_service.

``generator_service`` (#2901, ADR-203 §3): the validate request's checks, the
frames the judgement process sends back, and the store of parse results.

Standard library only. Nothing here parses conf.d content: the request
checks read the JSON envelope (paths, commit id, deadline) and check that
each ``content_b64`` is base64, and the store keeps the judgement processes'
pickled parse results as opaque bytes.
"""
from __future__ import annotations

import base64
import json
import re
import struct
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Iterable, Optional

#: The reasons a judgement can be refused for — "reject this one write", never
#: "the container is unusable" (ADR-203 §3).
REJECT_REASONS = ("deadline", "memory", "incomplete", "git_read", "busy",
                  # #4570: a pass asked to render (``render: true``) whose
                  # render config the split refuses, or whose tree cannot ship
                  # as shards (da-guard confd-split exit 1). Neither is
                  # retryable: the same base and writes fail the same way.
                  "render_config", "unshippable",
                  # The result (a split, findings) is over --max-result-bytes:
                  # the same request is as large again. Not retryable.
                  "too_large")

#: #4570: the render config of ``--deploy kustomize`` (``da-tools init``),
#: beside conf.d: in the parent of --config-subdir. ⛔ The one place this
#: service names the file; ``_init_layout._RENDER_CONFIG_REL`` is held equal
#: to it by tests/ops/test_gsvc_render.py. Where the split goes is never
#: named here: ``da-guard confd-split --render-config <file> --print out_dir``
#: answers it (da-guard's ``renderOutDirRel``).
RENDER_CONFIG_FILE = "da-render.yaml"

#: GET /v1/status ``capabilities``: the optional request fields this
#: service takes. A service older than one rejects a request carrying it as
#: a malformed request (400: ``parse_validate_request`` refuses an unknown
#: field), so a caller sends such a field only to a service that lists it.
CAPABILITIES = ("render", "explain")

#: #4570: the largest --max-result-bytes the service starts with (the
#: default too), and the most an answer to POST /v1/validate adds to the
#: result it is made of. A pass's answer is the result's own findings,
#: validated, rendered, key_verdict and cache, encoded as the judgement
#: process encoded them (``json.dumps``, ASCII), plus ``result`` and
#: ``cache.received`` and a newline: under MAX_RESULT_BYTES_CEILING +
#: ANSWER_ENVELOPE_BYTES. ⛔ tenant-api reads at most ``maxResponseBytes``
#: of an answer (components/tenant-api/internal/generator/client.go): it
#: must hold that sum, or a result the service passes is an answer the
#: client refuses as bad_response — pinned by
#: tests/ops/test_generator_service_unit.py, which reads the Go constant. Raise the
#: ceiling only with it.
MAX_RESULT_BYTES_CEILING = 16 * 1024 * 1024
ANSWER_ENVELOPE_BYTES = 4 * 1024
#: The smallest --max-result-bytes the service starts with: a result over
#: the limit is answered by the outcome alone (``too_large`` with its size
#: and the limit, or ``memory``), which is far under this, so an over-limit
#: result is always ``too_large`` and never a frame the service drops
#: unread (``incomplete``). Pinned by tests/ops/test_gsvc_render.py.
MIN_RESULT_BYTES = 1024

#: Why the container answers 503 VALIDATOR_UNAVAILABLE.
UNAVAILABLE_REASONS = ("tool_fault", "generator_too_old", "internal_error")

#: #3961: an answer to POST /v1/validate carries no free text — these keys
#: only (a 200 verdict, any other status), each `error` / `reason` from its
#: closed set. tenant-api renders every message from the reason; what the
#: service knows beyond it goes to the service's own log.
VERDICT_KEYS = frozenset({"result", "reason", "rc", "findings", "validated", "cache",
                          "key_verdict", "queue_wait_ms", "rendered", "explained"})
#: An ``explained`` that is not null (``_grar_merge.explained_routing``).
EXPLAINED_KEYS = frozenset({"final", "inherited", "profiles"})
ERROR_KEYS = frozenset({"error", "reason", "tool_fault"})
ERRORS = frozenset({"BAD_REQUEST", "NOT_FOUND", "METHOD_NOT_ALLOWED", "LENGTH_REQUIRED",
                    "PAYLOAD_TOO_LARGE", "VALIDATOR_UNAVAILABLE", "POLICY_UNAVAILABLE"})
KEY_VERDICT_KEYS = frozenset({"status", "reason", "tenants", "seconds", "findings", "truncated"})
#: #4570: a ``rendered`` that is not null — the split of the tree judged, its
#: paths relative to --repo (the frame --config-subdir is in).
RENDERED_KEYS = frozenset({"render_config", "out_dir", "files"})
RENDERED_FILE_KEYS = frozenset({"path", "content_b64", "sha256"})
ANSWER_REASONS = frozenset({*REJECT_REASONS, *UNAVAILABLE_REASONS, "policy_unusable"})


def validate_answer_problem(status: int, doc: object) -> Optional[str]:
    """Why *doc*, answered with *status* to POST /v1/validate, is not of the
    closed shape above; None when it is."""
    if not isinstance(doc, dict):
        return f"not an object: {type(doc).__name__}"
    keys = VERDICT_KEYS if status == 200 else ERROR_KEYS
    if set(doc) - keys:
        return f"keys outside the closed set: {sorted(set(doc) - keys)}"
    if status != 200 and doc.get("error") not in ERRORS:
        return "an error outside the closed set"
    if "reason" in doc and doc["reason"] not in ANSWER_REASONS:
        return "a reason outside the closed set"
    kv = doc.get("key_verdict")
    if kv is not None and (not isinstance(kv, dict) or set(kv) - KEY_VERDICT_KEYS):
        return "a key_verdict outside the closed set"
    explained = doc.get("explained")
    if explained is not None and (not isinstance(explained, dict)
                                  or set(explained) != EXPLAINED_KEYS):
        return "an explained outside the closed set"
    return rendered_problem(doc.get("rendered"))


def rendered_problem(rendered: object) -> Optional[str]:
    """Why *rendered* (a verdict's ``rendered``) is not null or of the
    closed shape: ``render_config``, ``out_dir`` and ``files``, each file
    ``{path, content_b64, sha256}``, sorted by path, none twice."""
    if rendered is None:
        return None
    if not isinstance(rendered, dict) or set(rendered) != RENDERED_KEYS:
        return "a rendered outside the closed set"
    files = rendered["files"]
    if not (isinstance(rendered["render_config"], str) and isinstance(rendered["out_dir"], str)
            and isinstance(files, list)):
        return "a rendered of the wrong types"
    paths = []
    for f in files:
        if not isinstance(f, dict) or set(f) != RENDERED_FILE_KEYS \
                or not all(isinstance(f[k], str) for k in RENDERED_FILE_KEYS):
            return "a rendered file outside the closed set"
        paths.append(f["path"])
    if paths != sorted(set(paths)):
        return "rendered files not sorted by path, or one twice"
    return None

#: The constant part of a ``tool_fault`` message (#3862); what follows is
#: each record — program, subcommand, reason — never a path or its stderr.
TOOL_FAULT_MESSAGE = ("an external program the judgement runs did not run, so no "
                      "verdict was reached: ")
_SUBCOMMAND = re.compile(r"[a-z][a-z0-9-]{0,63}")


def tool_faults_of(result: dict) -> list:
    """The ``faults`` of a judgement process's ``tool_fault`` result, each
    checked against ``_lib_tool_fault``'s closed sets (a subcommand that is
    no plain name is dropped to ""); never empty."""
    import _lib_tool_fault
    out = []
    for f in result.get("faults") or ():
        if not isinstance(f, dict) or f.get("binary") not in _lib_tool_fault.BINARIES \
                or f.get("reason") not in _lib_tool_fault.FAULT_REASONS:
            continue
        sub = f.get("subcommand")
        out.append({"binary": f["binary"], "reason": f["reason"],
                    "subcommand": sub if isinstance(sub, str) and _SUBCOMMAND.fullmatch(sub) else ""})
    # The judgement process said tool_fault without a record it could name:
    # still no verdict.
    return out or [{"binary": "unknown", "subcommand": "", "reason": "unknown"}]


#: GET /v1/status ``self_check`` (#3943): the three judgement programs'
#: self-checks and the --repo probe (#4035) — ``{"state", "failures",
#: "running"}``, each failure ``{"binary", "reason"}``. Closed sets, no free
#: text (#3961): what a failing self-check or git printed goes to the
#: service's own log.
SELF_CHECK_KEYS = frozenset({"state", "failures", "running"})
SELF_CHECK_FAILURE_KEYS = frozenset({"binary", "reason"})
#: ``pending``: none has finished yet; ``passed``: the latest passed for all
#: of it; ``failed``: the latest failed for at least one.
SELF_CHECK_STATES = ("pending", "passed", "failed")
#: Why one program's self-check did not pass (``binary`` one of
#: ``_lib_tool_fault.BINARIES``): the program-did-not-run reasons of
#: ``_lib_tool_fault``, ``failed`` (it ran and printed its failed document:
#: an answer differs from the one built in), and ``internal_error`` (this
#: service could not run it).
SELF_CHECK_PROGRAM_REASONS = ("not_found", "not_executable", "exec_failed", "timed_out",
                              "signalled", "unexpected_exit", "bad_output", "failed",
                              "internal_error")
#: #4035: why the --repo probe did not pass (``binary`` ``git``):
#: ``repo_unreadable`` — git, the reader of --repo, no longer reads it as the
#: service judged it at start (``generator_service._repo_judgement``), did
#: not answer within the time limit, or could not be run; ``internal_error``
#: — this service could not run the probe.
SELF_CHECK_GIT_BINARY = "git"
SELF_CHECK_GIT_REASONS = ("repo_unreadable", "internal_error")
#: Every reason a ``self_check`` failure can carry: the two sets above, each
#: reason once. The docs list exactly these (tests/ops/test_gsvc_self_check.py).
SELF_CHECK_REASONS = tuple(dict.fromkeys((*SELF_CHECK_PROGRAM_REASONS,
                                          *SELF_CHECK_GIT_REASONS)))


def _self_check_reasons_of(binary: object) -> tuple:
    """The reasons a ``self_check`` failure of *binary* may carry; () for
    one that has no self-check."""
    import _lib_tool_fault
    if binary == SELF_CHECK_GIT_BINARY:
        return SELF_CHECK_GIT_REASONS
    if binary in _lib_tool_fault.BINARIES:
        return SELF_CHECK_PROGRAM_REASONS
    return ()


def self_check_problem(doc: object) -> Optional[str]:
    """Why *doc*, a ``self_check`` of GET /v1/status, is not of the closed
    shape above; None when it is. A failure's reason must be one its binary
    carries: ``repo_unreadable`` for git only, a program's reasons for a
    program only."""
    if not isinstance(doc, dict) or set(doc) != SELF_CHECK_KEYS:
        return "not an object with exactly the self_check keys"
    if doc["state"] not in SELF_CHECK_STATES or not isinstance(doc["running"], bool):
        return "a state or running outside the closed set"
    failures = doc["failures"]
    if not isinstance(failures, list):
        return "failures is not a list"
    for f in failures:
        if not isinstance(f, dict) or set(f) != SELF_CHECK_FAILURE_KEYS \
                or f["reason"] not in _self_check_reasons_of(f["binary"]):
            return "a failure outside the closed set"
    if (doc["state"] == "failed") != bool(failures):
        return "failures do not match the state"
    return None


def tool_fault_message(faults: list) -> str:
    """The 503 message for *faults* (`tool_faults_of`)."""
    return TOOL_FAULT_MESSAGE + "; ".join(
        " ".join(p for p in (f["binary"], f["subcommand"]) if p) + f" ({f['reason']})"
        for f in faults)

_COMMIT_LEN = {"sha1": 40, "sha256": 64}
_HEX = re.compile(r"[0-9a-f]+")
# Standard base64, padded: checked without decoding, so this process never
# holds a second (decoded) copy of what a request carries. ⛔ A flat class
# plus a length check, not a grouped `(?:X{4})*`: the grouped form keeps a
# repeat record per group and measured +113 MiB on a 4 MB string.
_B64 = re.compile(r"[A-Za-z0-9+/]*={0,2}")

#: The largest ``deadline_ms`` accepted (one hour). Outside 0..this is a
#: malformed request (400): the budget is capped far below it anyway, and an
#: unbounded integer — either sign — would overflow the float arithmetic of
#: the deadline.
MAX_DEADLINE_MS = 3_600_000


class RequestError(ValueError):
    """The request body is not a well-formed validate request (HTTP 400)."""


@dataclass(frozen=True)
class Write:
    path: str
    content_b64: Optional[str]  # None: delete

    @property
    def delete(self) -> bool:
        return self.content_b64 is None

    @property
    def content(self) -> Optional[bytes]:
        """The decoded bytes — decoded where they are used (the judgement
        process), never kept twice by the long-running process."""
        if self.content_b64 is None:
            return None
        return base64.b64decode(self.content_b64, validate=True)


@dataclass(frozen=True)
class ValidateRequest:
    base_commit: str
    writes: tuple[Write, ...]
    deadline_ms: int
    #: #4570: on a pass, also split the judged tree with the base commit's
    #: render config (``RENDER_CONFIG_FILE``) and answer the files.
    render: bool = False
    #: The tenant whose routing to explain instead of judging anything:
    #: ``result`` is then ``explained``. Never with writes or ``render``.
    explain: Optional[str] = None


def path_problem(path: object) -> Optional[str]:
    """Why *path* is not a conf.d-relative POSIX file path, or None."""
    if not isinstance(path, str):
        return "path must be a string"
    if path == "":
        return "path is empty"
    if "\x00" in path:
        return "path contains NUL"
    if "\\" in path:
        return "path contains a backslash"
    if path.startswith("/"):
        return "path is absolute"
    for seg in path.split("/"):
        if seg == "":
            return "path has an empty segment"
        if seg in (".", ".."):
            return f"path has a '{seg}' segment"
    return None


def parse_validate_request(body: bytes, object_format: str,
                           max_writes: int) -> ValidateRequest:
    """The validate request in *body*, or RequestError naming what is wrong.
    Every malformed input is a RequestError — never another exception."""
    try:
        doc = json.loads(body.decode("utf-8"))
    except RecursionError:
        raise RequestError("body is not JSON: nested too deeply") from None
    except (UnicodeDecodeError, ValueError) as exc:
        raise RequestError(f"body is not JSON: {exc}") from None
    if not isinstance(doc, dict):
        raise RequestError("body must be a JSON object")
    unknown = sorted(set(doc) - {"base_commit", "writes", "deadline_ms", "render", "explain"})
    if unknown:
        raise RequestError(f"unknown field(s): {', '.join(unknown)}")
    for key in ("base_commit", "writes", "deadline_ms"):
        if key not in doc:
            raise RequestError(f"missing field: {key}")

    commit = doc["base_commit"]
    want = _COMMIT_LEN[object_format]
    if not (isinstance(commit, str) and len(commit) == want
            and _HEX.fullmatch(commit)):
        raise RequestError(
            f"base_commit must be a full {want}-character lowercase hex "
            f"commit id (this repository uses {object_format}); ref names "
            f"and abbreviations are not accepted")

    deadline = doc["deadline_ms"]
    if isinstance(deadline, bool) or not isinstance(deadline, int):
        raise RequestError("deadline_ms must be an integer (milliseconds)")
    if not 0 <= deadline <= MAX_DEADLINE_MS:
        raise RequestError(f"deadline_ms must be between 0 and {MAX_DEADLINE_MS}")

    render = doc.get("render", False)
    if not isinstance(render, bool):
        raise RequestError("render must be a boolean")

    explain = doc.get("explain")
    if explain is not None and not isinstance(explain, str):
        raise RequestError("explain must be a string (a tenant id)")
    if explain is not None and (doc["writes"] != [] or render):
        raise RequestError("explain takes no writes and no render")

    raw_writes = doc["writes"]
    if not isinstance(raw_writes, list):
        raise RequestError("writes must be an array")
    if len(raw_writes) > max_writes:
        raise RequestError(f"writes has {len(raw_writes)} entries; at most "
                           f"{max_writes} per request")
    writes: list[Write] = []
    seen: dict[str, int] = {}
    for i, w in enumerate(raw_writes):
        where = f"writes[{i}]"
        if not isinstance(w, dict):
            raise RequestError(f"{where} must be an object")
        problem = path_problem(w.get("path"))
        if problem is not None:
            raise RequestError(f"{where}: {problem}")
        path = w["path"]
        # #3961: a path is the author's file name — a message names a place
        # (the write's index), never the path. JSON carries a lone surrogate
        # (`"\udcff"`), which no file name is and no response could encode.
        try:
            path.encode("utf-8")
        except UnicodeEncodeError:
            raise RequestError(f"{where}: path is not valid UTF-8") from None
        if path in seen:
            raise RequestError(f"{where}: path is the one writes[{seen[path]}] already writes")
        seen[path] = i
        keys = set(w)
        if keys == {"path", "content_b64"}:
            text = w["content_b64"]
            if not isinstance(text, str):
                raise RequestError(f"{where}: content_b64 must be a string")
            if len(text) % 4 or not _B64.fullmatch(text):
                raise RequestError(f"{where}: content_b64 is not base64")
            writes.append(Write(path, text))
        elif keys == {"path", "delete"}:
            if w["delete"] is not True:
                raise RequestError(f"{where}: delete must be true")
            writes.append(Write(path, None))
        else:
            raise RequestError(
                f"{where} must be {{path, content_b64}} or {{path, delete: true}}")
    return ValidateRequest(commit, tuple(writes), deadline, render, explain)


def judgement_seconds(deadline_ms: int, max_seconds: float,
                      reserve_seconds: float) -> float:
    """min(*max_seconds*, *deadline_ms* − *reserve_seconds*), in seconds:
    the time the container may spend on one request, queueing included
    (ADR-203 §3). ≤ 0 means refuse at once."""
    return min(max_seconds, deadline_ms / 1000.0 - reserve_seconds)


# ── result frames (judgement process → long-running process, one pipe) ────
#
# frame := type (1 byte) | length (4 bytes, big-endian) | payload
#   b"B"  the base tree's content keys (SHA-256), JSON list — sent as soon as
#         the tree is read
#   b"E"  one parse-cache entry: key length (2 bytes) | key JSON | value bytes;
#         sent the moment the parse finishes, so a judgement killed later
#         still leaves its finished parses behind (#2901 E1)
#   b"R"  the result, JSON — last but one
#   b"Z"  end (length 0)

_HEAD = struct.Struct(">cI")


def frame(kind: bytes, payload: bytes) -> bytes:
    return _HEAD.pack(kind, len(payload)) + payload


def entry_frame(key: tuple[str, str], value: bytes) -> bytes:
    k = json.dumps(list(key)).encode("utf-8")
    return frame(b"E", struct.pack(">H", len(k)) + k + value)


def _entry(payload: bytes) -> Optional[tuple[tuple[str, str], bytes]]:
    if len(payload) < 2:
        return None
    (klen,) = struct.unpack_from(">H", payload, 0)
    try:
        key = json.loads(payload[2:2 + klen].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not (isinstance(key, list) and len(key) == 2
            and all(isinstance(k, str) for k in key)):
        return None
    return (key[0], key[1]), payload[2 + klen:]


class FrameReader:
    """Incremental decoder of one judgement process's pipe.

    :meth:`feed` takes whatever bytes arrived and returns the frames now
    complete, as ``("B", [content keys])``, ``("E", (key, value))``, ``("R",
    dict)``, ``("Z", None)``. Limits: a result over *max_result* bytes is
    skipped (never buffered); entries past *max_entries* bytes in total are
    dropped and counted in :attr:`dropped_entries`; a base list over
    *max_result* is skipped. Never an exception on bad input.
    """

    def __init__(self, *, max_result: int, max_entries: int) -> None:
        self.max_result = max_result
        self.max_entries = max_entries
        self.entry_bytes = 0
        self.dropped_entries = 0
        self.result: Optional[dict] = None
        self.ended = False
        self._buf = bytearray()
        self._skip = 0  # bytes of an over-limit frame still to discard

    def _limit(self, kind: bytes, length: int) -> bool:
        """True when a frame of *kind* and *length* is to be kept."""
        if kind == b"E":
            if self.entry_bytes + length > self.max_entries:
                self.dropped_entries += 1
                return False
            return True
        return length <= self.max_result

    def feed(self, data: bytes) -> list:
        out: list = []
        view = memoryview(data)
        if self._skip:
            n = min(self._skip, len(view))
            self._skip -= n
            view = view[n:]
        self._buf += view
        while len(self._buf) >= _HEAD.size:
            kind, length = _HEAD.unpack_from(self._buf, 0)
            if not self._limit(kind, length):
                have = len(self._buf) - _HEAD.size
                if have >= length:
                    del self._buf[:_HEAD.size + length]
                    continue
                self._skip = length - have
                self._buf.clear()
                break
            if len(self._buf) < _HEAD.size + length:
                break
            payload = bytes(self._buf[_HEAD.size:_HEAD.size + length])
            del self._buf[:_HEAD.size + length]
            if kind == b"E":
                entry = _entry(payload)
                if entry is None:
                    self.dropped_entries += 1
                    continue
                self.entry_bytes += length
                out.append(("E", entry))
            elif kind in (b"R", b"B"):
                try:
                    doc = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                if kind == b"R" and isinstance(doc, dict) and self.result is None:
                    self.result = doc
                    out.append(("R", doc))
                elif kind == b"B" and isinstance(doc, list) and all(
                        isinstance(b, str) for b in doc):
                    out.append(("B", doc))
            elif kind == b"Z":
                self.ended = True
                out.append(("Z", None))
        return out


@dataclass
class Decoded:
    result: Optional[dict] = None
    entries: list[tuple[tuple[str, str], bytes]] = field(default_factory=list)
    base_blobs: Optional[list[str]] = None
    ended: bool = False
    dropped_entries: int = 0


def decode_frames(buf: bytes, *, max_result: int, max_entries: int) -> Decoded:
    """All the frames in *buf* at once (:class:`FrameReader`'s rules)."""
    reader = FrameReader(max_result=max_result, max_entries=max_entries)
    out = Decoded()
    for kind, value in reader.feed(buf):
        if kind == "E":
            out.entries.append(value)
        elif kind == "B":
            out.base_blobs = value
    out.result, out.ended = reader.result, reader.ended
    out.dropped_entries = reader.dropped_entries
    return out


# ── the parse-cache store of the long-running process ─────────────────────

class CacheStore:
    """Pickled parse results by ``(content sha256, mode)``, most recently used
    last.

    Every entry whose content is in the latest base tree (:meth:`set_pinned`) is
    kept; the others together may use at most *unpinned_limit* bytes, the
    least recently used going first (ADR-203 §3 淘汰).
    """

    def __init__(self, unpinned_limit: int) -> None:
        self.unpinned_limit = unpinned_limit
        self.entries: "OrderedDict[tuple[str, str], bytes]" = OrderedDict()
        self.pinned: frozenset[str] = frozenset()

    def add(self, key: tuple[str, str], value: bytes) -> None:
        self.entries[key] = value
        self.entries.move_to_end(key)

    def touch(self, keys: Iterable[tuple[str, str]]) -> None:
        for key in keys:
            if key in self.entries:
                self.entries.move_to_end(key)

    def set_pinned(self, blob_ids: Iterable[str]) -> None:
        self.pinned = frozenset(blob_ids)

    def sizes(self) -> tuple[int, int]:
        """(pinned bytes, unpinned bytes)."""
        pinned = unpinned = 0
        for (blob, _mode), value in self.entries.items():
            if blob in self.pinned:
                pinned += len(value)
            else:
                unpinned += len(value)
        return pinned, unpinned

    def coverage(self) -> float:
        """Share of the pinned blobs with at least one entry (0.0 when
        nothing is pinned)."""
        if not self.pinned:
            return 0.0
        cached = {blob for blob, _mode in self.entries}
        return len(self.pinned & cached) / len(self.pinned)

    def evict(self) -> int:
        """Drop least recently used unpinned entries until the unpinned
        total fits the limit; returns how many were dropped."""
        _pinned, unpinned = self.sizes()
        dropped = 0
        if unpinned <= self.unpinned_limit:
            return 0
        for key in list(self.entries):
            if unpinned <= self.unpinned_limit:
                break
            if key[0] in self.pinned:
                continue
            unpinned -= len(self.entries.pop(key))
            dropped += 1
        return dropped
