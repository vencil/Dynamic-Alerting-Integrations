#!/usr/bin/env python3
"""state_reconcile.py — Migration State directory reconciliation.

Single declarative command — make `.da/state/` directory consistent. It
consolidates what would otherwise be two micro-commands (state-migrate +
manifest regenerate) into one (#405).

What it does:
  1. Scans .da/state/<cluster>.json files
  2. Validates each file's `schema_version` against current
  3. Auto-applies known schema migrations (1.0 → 1.1, etc.) when registered
     — the MIGRATIONS registry is the extension point; for v1.0 only there are
     no migrations to apply yet
  4. Rebuilds .da/manifest.json from the filesystem (manifest = derived view,
     state files = source of truth)

Why a single declarative command:
  Both schema_version drift and manifest drift are forms of "state directory
  out of sync". Two micro-commands force users to remember the right order
  (migrate-then-rebuild-manifest); one declarative command lets users just
  say "make it consistent".

Usage:
  da-tools state-reconcile                          # default --state-dir .da/state/
  da-tools state-reconcile --state-dir custom/      # custom location
  da-tools state-reconcile --dry-run                # report changes, do not write
  da-tools state-reconcile --dry-run --ci           # CI gate: dry-run AND exit 1
                                                    # if changes pending — typical
                                                    # pre-merge check
  da-tools state-reconcile --json                   # machine-readable JSON output

The --ci flag is paired with --dry-run for a check-only gate: it
treats "changes would be needed" as a CI failure. Without --dry-run,
--ci simply applies changes (still exit 1 if unresolvable drift remains).
Unresolvable drift always exits 1 regardless of --ci.

Exit codes:
  0  state directory consistent (or all changes applied successfully)
  1  unresolvable schema drift (e.g. missing schema_version field) — or, in
     --ci --dry-run mode, changes are pending and were not applied
  2  caller error: bad arguments; a --state-dir given that is not there or
     not a directory (#3392 — nothing is written); a --state-dir, given or
     the default, that cannot be listed (#3446 — it was read as empty and the
     manifest overwritten with no state; nothing is written); an existing
     --manifest-path that cannot be read as a manifest (#3392 — it is not
     overwritten); the default --state-dir with something there but no
     directory (a regular file, a dangling link, a file as its parent; #3548 — it was read as no state and the manifest
     overwritten). The default --state-dir with nothing there is still an
     empty state directory, reported as `state_dir_missing`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Two sys.path inserts: _THIS_DIR for Docker flat layout (all .py files
# in /app/), parent for repo subdir layout (scripts/tools/_lib_compat.py).
# See _lib_compat.py module docstring for rationale.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, CallerError, Report, encode_json  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402
import _lib_input  # noqa: E402  (#3446: which state files --state-dir selects)
from _lib_validation import artifact_file_type  # noqa: E402  (#3107 ④)
from _lib_paths import classify_path  # noqa: E402  (#3392)
from _lib_io import (  # noqa: E402  (#1789)
    ensure_dir,  # #3982
    OutputWriteError,
    check_repo_artifact,
    check_writable_artifact,
    exit_on_output_write_error,
    write_repo_artifact,
    write_repo_artifacts,
)

# Current schema version. No tool writes these files yet: this constant and the
# checks below are the only definition of their shape.
# Bump when introducing a breaking schema change AND adding a corresponding
# entry to MIGRATIONS below.
CURRENT_SCHEMA_VERSION = "1.0"

# Schema migration registry. Maps (from_version, to_version) tuple to a
# function that takes a state dict and returns a migrated state dict.
#
# Empty for v1.0 (no prior versions to migrate from). When v1.1 schema ships,
# add an entry like:
#     ("1.0", "1.1"): _migrate_1_0_to_1_1,
# where the migration function adds new fields with safe defaults, e.g.:
#     def _migrate_1_0_to_1_1(state):
#         state["schema_version"] = "1.1"
#         state.setdefault("gate_log", [])  # 1.1 added gate_log[]
#         return state
MIGRATIONS: dict = {}


#: What --state-dir selects (#3446): its top-level `*.json` entries.
STATE_FILES = _lib_input.TopLevel("*.json")


def read_state(filepath: Path) -> tuple[dict | None, str | None]:
    """Read a state file. Returns (data, error_message)."""
    try:
        raw = filepath.read_bytes()
    except OSError as exc:
        return None, f"cannot read: {exc}"
    return _decode_state(raw)


def _decode_state(raw: bytes) -> tuple[dict | None, str | None]:
    """A state file's bytes as every caller file is decoded
    (`_lib_input.decode_bytes`, #4064: strict UTF-8, a name given twice in
    one object refused): (data, error)."""
    try:
        return _lib_input.decode_bytes(raw, fmt="json", name="state file"), None
    except _lib_input.DocumentError as exc:
        return None, str(exc)


def normalize_schema_version(value) -> str | None:
    """Coerce a parsed schema_version to canonical string form.

    State files SHOULD declare `"schema_version": "1.0"` (a
    string), but a user editing the JSON by hand
    might write `"schema_version": 1.0` (numeric). Without coercion, the
    equality check `1.0 == "1.0"` is False and we falsely report drift
    with a confusing "no migration from 1.0 to 1.0" message.

    Coerce numeric values to a "<major>.<minor>" string. Return None for
    missing or non-coercible values; caller treats None as "missing field".
    """
    if value is None:
        return None
    if isinstance(value, bool):
        # bool is a subclass of int — exclude explicitly so True/False
        # don't get coerced to "1.0"/"0.0"
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        # 1.0 → "1.0"; 1 → "1.0" (treat bare int as major-only)
        if float(value).is_integer():
            return f"{int(value)}.0"
        return str(float(value))
    return None  # arrays / dicts / other — not a valid schema_version


def apply_migration_chain(
    state: dict, from_version: str, to_version: str
) -> tuple[dict | None, str | None]:
    """Apply a single registered migration step from from_version to to_version.

    Returns (migrated_state, error_message). When no direct migration is
    registered, returns (None, reason).

    NOTE: name says "chain" but MVP impl is single-hop — looks up
    (from_version, to_version) directly in MIGRATIONS. For multi-step paths
    (e.g. 1.0 → 1.2 via 1.1), register the direct hop or refactor to BFS
    when the second migration lands. For v1.0 only there is no prior
    version to migrate from, so this is dormant.
    """
    if from_version == to_version:
        return state, None
    key = (from_version, to_version)
    if key in MIGRATIONS:
        return MIGRATIONS[key](state), None
    return (
        None,
        f"no registered migration from {from_version} to {to_version}",
    )


def _state_dir_path_prefix(state_dir: Path) -> str:
    """Compute the manifest `path` prefix used when listing state files.

    Default-case behaviour (`state_dir = Path(".da/state")`) keeps the
    canonical ".da/state/<file>" shape. Custom
    locations (e.g. `--state-dir custom/states/`) preserve the caller-
    provided path so the manifest stays self-consistent.

    Uses POSIX-style separators so the manifest reads identically on
    Windows + Linux CI (state files are committed to a GitOps repo;
    cross-platform stability matters).
    """
    # Path.as_posix() normalises Windows backslashes to forward slashes
    # and strips trailing separators.
    posix = state_dir.as_posix().rstrip("/")
    return posix if posix else "."


def build_manifest(state_files: list[Path], state_dir: Path) -> dict:
    """Build manifest.json content from the filesystem state.

    `path` field is recorded relative to the caller-supplied `state_dir`,
    so manifest entries match wherever the caller pointed (default
    `.da/state` → ".da/state/<file>"; custom `custom/states` →
    "custom/states/<file>"). The manifest is portable across checkouts
    as long as caller invokes the tool from the same CWD.
    """
    prefix = _state_dir_path_prefix(state_dir)
    states = []
    for sf in state_files:
        states.append(
            {
                "cluster": sf.stem,
                "path": f"{prefix}/{sf.name}",
            }
        )
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "states": states,
    }


#: The bits a written state file / manifest ends up with (#3107 v2).
STATE_FILE_MODE = 0o600


def write_json(path: Path, data: dict, *, flag: str | None = None) -> None:
    """Write JSON atomically with stable formatting.

    Args:
        flag: The CLI flag *path* came from, named in the ``rc=2`` message
            when the write fails (#1789). Both production call sites pass it
            (``--state-dir`` for a migrated state file, ``--manifest-path``
            for the manifest); a caller that omits it gets the same class and
            the same exit code with the "internal output path" wording, which
            is the honest message for a path no flag chose.

    Atomicity: write to a sibling temp file, then `os.replace()` to the
    target. `os.replace` is atomic on POSIX + Windows (Python 3.3+);
    crash mid-write leaves the original target file untouched. Without
    this, a crash between `truncate` and `write` corrupts customer
    state files in their GitOps repo.

    Cleanup discipline: any failure path (write error, replace error,
    SystemExit, KeyboardInterrupt) removes the temp file. Without this,
    aborted runs leave `.manifest.json.XXXX.tmp` litter in the customer's
    `.da/` directory that they have to manually clean up.

    Line endings: explicit `newline="\\n"` to keep LF regardless of OS
    default. Windows hosts otherwise translate `\\n` → `\\r\\n` via
    universal newlines, producing CRLF files in customer GitOps repos
    that read on Linux CI — causes constant merge noise.
    """
    # #3107 v2: a committed state file / manifest — a repo artifact.
    write_repo_artifact(path, json_payload(data), flag=flag, mode=STATE_FILE_MODE,
                        atomic_only=True)  # never half a manifest


def json_payload(data: dict) -> str:
    """What :func:`write_json` writes for *data*: stable JSON, one LF."""
    return encode_json(data) + "\n"


def read_old_manifest(manifest_path: Path) -> dict | None:
    """The manifest already at *manifest_path*, or None when nothing is
    there (a first build) or it is empty. One that is there but cannot be read as a
    manifest — not JSON, not an object, unreadable — raises `CallerError`
    (rc 2, ``manifest_unreadable``): #3392, it was taken for "no manifest",
    reported as "no count change" and overwritten at rc 0.
    """
    problem = classify_path(manifest_path, "file", lang="en", flag="--manifest-path")
    if problem is not None and problem.missing:
        return None
    if problem is not None:
        raise CallerError(f"{problem.message}; not overwritten", "manifest_unreadable")
    # #3797: read ONCE; what follows judges these bytes. A second look (a
    # `stat()` for the size) at a manifest gone since the judgement above
    # was a traceback; gone (or unreadable) now is a refusal, nothing written.
    try:
        with manifest_path.open("rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise CallerError(f"--manifest-path {manifest_path}: cannot read: "
                          f"{exc.strerror or exc}; not overwritten",
                          "manifest_unreadable") from exc
    if not raw:
        # Never written that way here (the write is atomic): an empty one
        # holds nothing to lose and is rebuilt like a missing one (#3392,
        # owner ruling).
        print(f"WARNING: --manifest-path {manifest_path} is empty; taken for no manifest",
              file=sys.stderr)
        return None
    data, err = _decode_state(raw)
    if err is None and not isinstance(data, dict):
        err = f"not a JSON object ({type(data).__name__})"
    elif err is None and not isinstance(data.get("states", []), list):
        # The one field reconcile() reads back (its count).
        err = f"'states' is not a list ({type(data['states']).__name__})"
    if err is not None:
        raise CallerError(f"--manifest-path {manifest_path}: {err}; not overwritten",
                          "manifest_unreadable")
    return data


def reconcile(
    state_dir: Path,
    manifest_path: Path,
    state_files: list[Path],
    *,
    state_dir_missing: bool,
    dry_run: bool = False,
) -> dict:
    """Core reconciliation logic. Returns a report dict suitable for JSON output.

    *state_files* are the files --state-dir selects
    (`_lib_input.selected`, sorted). The old manifest is read first
    (`read_old_manifest`), before any state file is migrated: one that
    cannot be read stops the run with nothing written. *state_dir_missing*:
    `_lib_input.absent` of --state-dir (#3721), reported as it was judged."""
    old_manifest = read_old_manifest(manifest_path)
    report: dict = {
        "state_dir": str(state_dir),
        "manifest_path": str(manifest_path),
        "state_dir_missing": state_dir_missing,
        "schema_migrations": [],
        "schema_drift_unresolvable": [],
        "manifest_change": None,
        "state_file_count": 0,
    }

    # Exclude the manifest file itself from being treated as a state file.
    # Without this, a caller setting --state-dir to the same directory that
    # holds .da/manifest.json (e.g. --state-dir .da/) would have the manifest
    # picked up by the glob, then added to itself as a phantom cluster
    # "manifest" on every run.
    try:
        manifest_resolved = manifest_path.resolve()
    except (OSError, RuntimeError):
        manifest_resolved = None
    if manifest_resolved is not None:
        state_files = [
            sf for sf in state_files if sf.resolve() != manifest_resolved
        ]

    report["state_file_count"] = len(state_files)

    # 1. Schema validation + migration per file. #4250: the migrated files
    # are collected, not written here — each is read, judged and migrated on
    # its own bytes (no read below depends on a write above, and the manifest
    # is built from the names alone), so every write waits until every file
    # was read and every target judged writable: a later file gone, unreadable
    # or read-only no longer leaves the earlier ones migrated.
    migrated_files: list[tuple[Path, str, int]] = []
    # Two names that resolve to one file (a symlink): written per name, the
    # second read the first one's migrated bytes and had nothing to do. With
    # the writes held back, the second name is skipped instead — the same
    # file, written once. (Hard links are two files after the first atomic
    # replace, each migrated, as before.)
    migrating: set[str] = set()
    for sf in state_files:
        if not dry_run and os.path.realpath(sf) in migrating:
            continue
        # #3724: read through `_lib_input.read_bytes` — a selected file gone
        # (or unreadable) since --state-dir was judged is a refusal naming
        # it, rc 2, never a file set aside as "unresolvable" drift.
        data, err = _decode_state(_lib_input.read_bytes(sf, flag="--state-dir", lang="en"))
        if err is not None:
            report["schema_drift_unresolvable"].append(
                {"file": str(sf), "reason": err}
            )
            continue

        sv_raw = data.get("schema_version")
        sv = normalize_schema_version(sv_raw)
        if sv is None:
            # Distinguish "missing" from "non-coercible" (e.g. dict, bool)
            if sv_raw is None:
                reason = "missing schema_version field"
            else:
                reason = (
                    f"schema_version has unsupported type "
                    f"{type(sv_raw).__name__}: {sv_raw!r}"
                )
            report["schema_drift_unresolvable"].append(
                {"file": str(sf), "reason": reason}
            )
            continue

        if sv == CURRENT_SCHEMA_VERSION:
            continue

        migrated, migrate_err = apply_migration_chain(
            data, sv, CURRENT_SCHEMA_VERSION
        )
        if migrate_err is not None:
            report["schema_drift_unresolvable"].append(
                {
                    "file": str(sf),
                    "from": sv,
                    "to": CURRENT_SCHEMA_VERSION,
                    "reason": migrate_err,
                }
            )
            continue

        if not dry_run:
            migrated_files.append((sf, json_payload(migrated), STATE_FILE_MODE))
            migrating.add(os.path.realpath(sf))
        report["schema_migrations"].append(
            {"file": str(sf), "from": sv, "to": CURRENT_SCHEMA_VERSION}
        )

    # 2. Manifest rebuild
    new_manifest = build_manifest(state_files, state_dir)

    manifest_changed = old_manifest != new_manifest
    if not dry_run:
        # #4250: the manifest is judged with the state files, before the first
        # write — under its own flag, so a refusal names the flag that chose
        # it (a batch names one); it is written last, as before.
        if manifest_changed:
            check_writable_artifact(manifest_path, flag="--manifest-path",
                                    make_dirs=True, atomic_only=True)
        write_repo_artifacts(migrated_files, flag="--state-dir", atomic_only=True)
    if manifest_changed:
        if not dry_run:
            # #1789: the wrapper is given the PARENT — the directory this mkdir
            # actually creates. Handing it the output FILE makes the message a
            # sentence about a path nobody was creating (worked example in
            # `_lib_io.output_write`). The ancestor rule still converts the
            # failure, and the write below keeps naming the file.
            ensure_dir(manifest_path.parent, flag="--manifest-path")  # #3982: the directory entry
            write_json(manifest_path, new_manifest, flag="--manifest-path")
        report["manifest_change"] = {
            "old_state_count": (
                len(old_manifest.get("states", [])) if old_manifest else 0
            ),
            "new_state_count": len(new_manifest["states"]),
        }

    return report


def render_text(report: dict, *, dry_run: bool) -> None:
    """Print human-readable summary of the reconciliation report."""
    count = report["state_file_count"]
    if count == 0:
        if report.get("state_dir_missing"):
            # Distinguish typo'd path from legitimately empty directory.
            # Both result in 0 state files but the user experience should
            # differ — typo'd path is almost certainly a mistake.
            print(
                f"⚠️  state-dir does not exist: {report['state_dir']} "
                f"(check --state-dir; expected typical .da/state/)"
            )
        else:
            print(f"⚠️  No state files found in {report['state_dir']}")
    else:
        print(f"Scanned {count} state file(s) in {report['state_dir']}")

    for m in report["schema_migrations"]:
        action = "[DRY-RUN] Would migrate" if dry_run else "✓ Migrated"
        print(f"  {action} {m['file']}: schema {m['from']} → {m['to']}")

    for m in report["schema_drift_unresolvable"]:
        if "from" in m:
            print(
                f"  ❌ Unresolvable drift: {m['file']} ({m['from']} → "
                f"{m.get('to', '?')}): {m['reason']}"
            )
        else:
            print(f"  ❌ Read error: {m['file']}: {m['reason']}")

    mc = report["manifest_change"]
    if mc is not None:
        action = "[DRY-RUN] Would rebuild" if dry_run else "✓ Rebuilt"
        delta = mc["new_state_count"] - mc["old_state_count"]
        delta_str = f"{delta:+d}" if delta else "no count change"
        print(
            f"  {action} manifest: {report['manifest_path']} "
            f"({mc['new_state_count']} state(s), {delta_str})"
        )

    needs_action = (
        report["schema_migrations"]
        or report["schema_drift_unresolvable"]
        or mc is not None
    )
    if not needs_action:
        print("✓ State directory already consistent")


def compute_exit_code(report: dict, *, ci: bool, dry_run: bool) -> int:
    """Determine exit code from the reconciliation report."""
    if report["schema_drift_unresolvable"]:
        return EXIT_VIOLATION
    if ci:
        has_pending = (
            dry_run
            and (report["schema_migrations"] or report["manifest_change"])
        )
        if has_pending:
            return EXIT_VIOLATION
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """The state-reconcile parser (--state-dir declared with `_lib_input`)."""
    ap = ToolArgumentParser(
        description=i18n_text(
            "檢查 .da/state/ 的 state 檔，並依它們重建 .da/manifest.json",
            "Check the state files in .da/state/ and rebuild .da/manifest.json from them"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  da-tools state-reconcile\n"
            "  da-tools state-reconcile --state-dir custom/states/ --dry-run\n"
            "  da-tools state-reconcile --ci --json\n"
        ),
    )
    _lib_input.add_input(
        ap, "--state-dir", select=STATE_FILES, empty=_lib_input.EMPTY_ALLOWED,
        default=".da/state", absent_default=_lib_input.ABSENT_EMPTY,
        metavar="DIR",
        help=i18n_text("state 檔的目錄，每個叢集一個檔（預設：.da/state）",
                       "Directory of the state files, one per cluster (default: .da/state)"),
    )
    ap.add_argument(
        "--manifest-path",
        default=".da/manifest.json",
        # #3107 ④: an artifact (owner 2026-11-15) — `-` and "" are refused
        # here, not at the write.
        type=artifact_file_type(then=Path),
        metavar="FILE",
        help=i18n_text("要重建的 manifest 檔（預設：.da/manifest.json）",
                       "The manifest file to rebuild (default: .da/manifest.json)"),
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help=i18n_text("只列出會改什麼，不寫入", "List what would change, without writing"),
    )
    ap.add_argument(
        "--ci",
        action="store_true",
        help=i18n_text(
            "搭配 --dry-run：需要改動時以 1 結束。單獨使用仍會寫入",
            "With --dry-run: exit 1 when a change is needed. On its own it still writes",
        ),
    )
    add_json_arg(ap, i18n_text("以 JSON 輸出", "Print the result as JSON"))
    return ap


@exit_on_output_write_error
def main(argv: list[str] | None = None) -> "int | Report":
    try_utf8_stdout()
    args = build_parser().parse_args(argv)

    state_dir = Path(args.state_dir)
    manifest_path = Path(args.manifest_path)
    # #3392: a --state-dir the caller gave that is not there or not a
    # directory is a caller error, before anything is written — it was read
    # as an empty state directory and an empty manifest written, rc 0 (a file
    # given here was not even reported as missing). The default nobody gave
    # keeps that reading (`state_dir_missing`) — only when nothing is there
    # (#3548: a regular file at the default was read as no state and the
    # manifest overwritten, rc 0). #3446: one that cannot be listed, given or
    # default, is a caller error too — the glob read it as empty and the
    # manifest was overwritten with no state, rc 0.
    state_files = _lib_input.selected(args, "state_dir", lang="en")
    # #3107 v2: checked BEFORE the read — a FIFO or /dev/stdout would block it.
    check_repo_artifact(manifest_path, flag="--manifest-path")

    # #3721: whether it was there is what selected() judged, never a
    # second look (`state_dir.exists()` could disagree with the files read).
    report = reconcile(state_dir, manifest_path, state_files,
                       state_dir_missing=_lib_input.absent(args, "state_dir"),
                       dry_run=args.dry_run)
    report["dry_run"] = args.dry_run

    status = compute_exit_code(report, ci=args.ci, dry_run=args.dry_run)
    if args.json:
        return Report(report, status)  # #3216: run() encodes it
    render_text(report, dry_run=args.dry_run)
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
