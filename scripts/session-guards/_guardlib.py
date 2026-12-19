"""Shared helpers for the session guards in this directory.

Two layers live here, both vendor-neutral:

* **Infrastructure** every guard needs: read the payload from stdin, resolve
  a per-user log path and append to it under a size cap, find a per-session
  state directory, write a small file atomically, put ``scripts/tools`` on
  ``sys.path`` and switch stdout to UTF-8.
* **The guard contract**: a guard is a ``handle(call: Call) -> Outcome``
  function. ``Call`` says what the agent is about to do (run a command, write
  or edit a file, load a skill, stop) without any vendor's field names, and
  ``Outcome`` says what the guard wants (extra context for the model, or a
  block). Only ``_claude_code.py`` knows Claude Code's payload and output
  shapes; another agent's hooks reuse the guards through an adapter of their
  own.

⛔ This module is the one reader of stdin in this directory (#3598): the
payload is UTF-8 JSON, and `sys.stdin.read()` decodes with the locale's
encoding — cp950 on a zh-TW Windows host, where a command or path in Chinese
failed to decode and the guard silently did nothing. Gate:
tests/dx/test_guard_stdin.py.

Every helper is exception-free by contract: a guard that raises on a helper
would block a tool call on a hook bug, and "never block on a hook bug" is the
documented failure policy of this directory.
"""
# No `from __future__ import annotations`: with it, @dataclass looks its module
# up in sys.modules, and a test or gate loading this file by path (not
# registered there) crashes on import.

import dataclasses
import datetime as _dt
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Callable

_TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))  # _lib_exitcodes / _lib_compat for every guard


def try_utf8_stdout() -> None:
    """UTF-8 stdout/stderr (#824: a ✅ on a cp950 console crashed a guard).

    Falls back to a no-op when `_lib_compat` cannot be imported: a guard must
    never die on its own output setup.
    """
    try:
        from _lib_compat import try_utf8_stdout as _impl
        _impl()
    except Exception:  # noqa: BLE001 — never block on a hook bug
        return None


# ---------------------------------------------------------------------------
# The guard contract (vendor-neutral)
# ---------------------------------------------------------------------------

#: What the agent is about to do. A vendor adapter maps its tool names onto
#: these; a guard declares which of them it handles.
ACTION_COMMAND = "command"  # run a shell command
ACTION_WRITE = "write"      # create or overwrite a file
ACTION_EDIT = "edit"        # change part of an existing file
ACTION_SKILL = "skill"      # load a skill
ACTION_STOP = "stop"        # the agent is about to end its turn


@dataclasses.dataclass(frozen=True)
class Call:
    """One agent action. Fields that do not apply to the action are empty."""
    action: str
    command: str = ""
    path: str = ""
    skill: str = ""
    cwd: str | None = None
    session_id: str = ""
    prompt_id: str = ""
    message: str = ""          # stop: the agent's last message
    transcript: str = ""       # stop: where the turn's record is
    stop_retry: bool = False   # stop: this stop follows one a guard blocked
    scratch_dir: str = ""      # a per-session directory the harness cleans up
    project_dir: str = ""      # the checkout the session opened

    def state_dir(self) -> Path:
        return state_dir(self.scratch_dir)


@dataclasses.dataclass
class Outcome:
    """What a guard wants: text for the model, or a block with its reason."""
    context: str = ""
    block: str = ""


ALLOW = Outcome()


# ---------------------------------------------------------------------------
# stdin
# ---------------------------------------------------------------------------

def read_stdin_text() -> str | None:
    """All of stdin, decoded as UTF-8 whatever the locale (#3598; a leading
    BOM is dropped); None for no stdin or a TTY (a manual run must not block
    on `read()`). Raises UnicodeDecodeError for bytes that are not UTF-8. A text stream with no
    bytes beneath it (a test's StringIO) is already decoded: read as it is."""
    stdin = sys.stdin
    if stdin is None or stdin.isatty():
        return None
    buffer = getattr(stdin, "buffer", None)
    if buffer is None:
        return stdin.read()
    return buffer.read().decode("utf-8-sig")


def read_payload(warn: "Callable[[str], None] | None" = None) -> dict | None:
    """The hook's JSON payload from stdin, or None when absent / unparsable.

    Manual invocation (a TTY, or an empty pipe) yields None so callers can
    take their `--stats` / `--help` path instead of the hook path. A payload
    that is there but cannot be read (not UTF-8, not JSON, not an object) is
    None too — never block on a hook bug — and *warn*, if given, is told why.
    """
    try:
        raw = read_stdin_text()
        if not raw or not raw.strip():
            return None
        payload = json.loads(raw)
        if isinstance(payload, dict):
            return payload
        why = f"payload is a JSON {type(payload).__name__}, not an object"
    except Exception as exc:  # noqa: BLE001 — never block on a hook bug
        why = f"unreadable payload ({type(exc).__name__}: {exc})"
    if warn is not None:
        try:
            warn(why)
        except Exception:  # noqa: BLE001 — the warning is best effort
            pass
    return None


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------

#: A log past this size is rotated to `<name>.1` (the previous `.1` is
#: dropped) before the next line is appended, so one log never holds more
#: than about twice this. Readers that need history read both files.
LOG_MAX_BYTES = 1024 * 1024


def resolve_log_path(os_name: str, env: dict, home: Path, env_var: str,
                     filename: str) -> Path:
    """Pure resolver.

    Priority: `env_var` override (``/dev/null`` / ``NUL`` disables) →
    Windows ``%LOCALAPPDATA%\\vibe\\<filename>`` → ``$XDG_CACHE_HOME/vibe/`` →
    ``~/.cache/vibe/<filename>``.
    """
    override = env.get(env_var)
    if override:
        return Path(override)
    if os_name == "nt":
        base = env.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
    else:
        base = env.get("XDG_CACHE_HOME") or str(home / ".cache")
    return Path(base) / "vibe" / filename


def log_path(env_var: str, filename: str) -> Path:
    return resolve_log_path(os.name, dict(os.environ), Path.home(), env_var, filename)


def is_disabled_path(path: Path) -> bool:
    return str(path).strip().lower() in ("", "/dev/null", "nul")


def rotated(path: Path) -> Path:
    return path.with_name(path.name + ".1")


def append_jsonl(path: Path, entry: dict, *, tag: str,
                 max_bytes: int = LOG_MAX_BYTES) -> bool:
    """Append one line, rotating first when the log is past *max_bytes*;
    False (and a stderr warning) instead of raising."""
    if is_disabled_path(path):
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.stat().st_size >= max_bytes:
                os.replace(path, rotated(path))
        except FileNotFoundError:
            pass
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError as exc:
        print(f"[{tag}] warning: could not write log {path}: {exc}", file=sys.stderr)
        return False


def read_jsonl(path: Path, *, with_rotated: bool = True) -> list[dict]:
    """Every JSON object line of the log (its rotated half first); malformed
    lines (a write cut off by a kill) are skipped, a missing file is empty."""
    rows: list[dict] = []
    for p in ((rotated(path), path) if with_rotated else (path,)):
        try:
            with p.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict):
                        rows.append(row)
        except OSError:
            continue
    return rows


# ---------------------------------------------------------------------------
# Per-session state
# ---------------------------------------------------------------------------

def utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def sid_digest(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def state_dir(scratch_dir: str | None) -> Path:
    """Where per-session markers live: the harness scratchpad, else the tempdir.

    The scratchpad is session-specific and cleaned by the harness, which is
    exactly the lifetime a "once per session" marker wants. The tempdir
    fallback keys markers by session digest instead (see callers).
    """
    if isinstance(scratch_dir, str) and scratch_dir:
        try:
            p = Path(scratch_dir)
            p.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            pass
    return Path(tempfile.gettempdir())


def replace_text(path: Path, text: str) -> None:
    """Write *text* to a temp file next to *path*, then rename it over *path*.

    A reader never sees a half-written file, and of two writers racing, one
    file wins whole (the rename is atomic on POSIX and on NTFS). Raises
    OSError; callers decide whether that is worth a warning.
    """
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def repo_root_from(script_file: str) -> Path:
    """The checkout this guard script lives in (scripts/session-guards/x.py → root)."""
    return Path(script_file).resolve().parents[2]
