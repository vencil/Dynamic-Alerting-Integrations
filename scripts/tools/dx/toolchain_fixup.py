#!/usr/bin/env python3
"""Finish a Renovate toolchain PR: recompute each bumped pin's sha256 and its mirrors (#5052).

Renovate's `Toolchain binaries` PR moves ``<TOOL>_VERSION`` (and, for a tool
with a Docker fallback, ``<TOOL>_DIGEST``) in toolchain/<tool>.env. It cannot
write ``<TOOL>_SHA256``, the checksum of the release asset at ``<TOOL>_URL``,
nor the copies a file that cannot read a pin file keeps
(``_lib_toolchain.MIRRORS``, e.g. the actionlint hook's ``rev:``) — so the PR
opens red until this runs on its branch.

For each selected tool: download ``<TOOL>_URL`` (https only), write its sha256
into ``<TOOL>_SHA256`` and set every mirror to the pin. The checksum is what
the release serves today; review it against upstream's published checksums
before committing, as for a hand bump (docs/internal/toolchain-versions.md).

    python toolchain_fixup.py                  # the pin files changed since origin/main
    python toolchain_fixup.py --tool hadolint  # just these (repeatable)
    python toolchain_fixup.py --dry-run        # print the plan; no download, no write

Exit codes: 0 done (or nothing to change) · 2 a download failed, a pin file is
not in the toolchain format, sets a checksum besides ``<TOOL>_SHA256`` (another
asset's, which this cannot recompute), or a mirror is not where MIRRORS says.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
import _lib_compat  # noqa: E402,F401  (import-time side effect; see _lib_compat)
import _lib_toolchain  # noqa: E402
from _lib_compat import require_project_root  # noqa: E402
from _lib_prometheus import TRANSPORT_ERRORS, transport_error_text  # noqa: E402
from _lib_output import exit_on_output_write_error, write_repo_artifacts  # noqa: E402

_DOWNLOAD_TIMEOUT_S = 300
_GIT_TIMEOUT_S = 60


class FixupError(Exception):
    """A pin or a mirror is not what this program reads, or a download failed: exit 2."""


def _prefix(tool: str) -> str:
    return tool.upper().replace("-", "_")


def fetch_sha256(url: str) -> str:
    import urllib.request  # noqa: PLC0415 — only a write run fetches
    if not url.startswith("https://"):
        raise FixupError(f"refusing a non-https asset URL: {url}")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_S) as resp:  # nosec B310  # https-only, enforced above
            for chunk in iter(lambda: resp.read(1 << 20), b""):
                digest.update(chunk)
    except TRANSPORT_ERRORS as exc:
        raise FixupError(f"cannot download {url}: {transport_error_text(exc, with_type=True)}") from exc
    return digest.hexdigest()


def set_key(text: str, key: str, value: str, rel: str) -> str:
    """*text* with its one ``KEY=`` line set to *value*."""
    out, n = re.subn(rf"(?m)^{re.escape(key)}=\S*$", f"{key}={value}", text)
    if n != 1:
        raise FixupError(f"{rel}: expected one {key}= line, found {n}")
    return out


def set_mirror(text: str, pattern: str, value: str, rel: str) -> str:
    """*text* with the one match of *pattern*'s group 1 set to *value*."""
    found = list(re.finditer(pattern, text))
    if len(found) != 1:
        raise FixupError(f"{rel}: expected one mirror matching {pattern!r}, found {len(found)}")
    m = found[0]
    return text[:m.start(1)] + value + text[m.end(1):]


def plan(repo: Path, tools: "list[str]", dry_run: bool,
         fetch=None) -> "list[tuple[Path, str]]":
    """The rewrites as ``(path, text)``: none on a dry run or when nothing moves."""
    fetch = fetch or fetch_sha256
    writes: "dict[Path, str]" = {}
    for tool in tools:
        rel = f"toolchain/{tool}.env"
        try:
            pins = _lib_toolchain.load(tool, repo / "toolchain")
        except _lib_toolchain.ToolchainError as exc:
            raise FixupError(str(exc)) from exc
        p = _prefix(tool)
        # A second checksum (promtool's PROMTOOL_ARM64_SHA256) is another asset's:
        # writing only <TOOL>_SHA256 would leave it on the old version, red only
        # when an arm64 build runs. Refuse rather than half-update the pin.
        others = sorted(k for k in pins if k.endswith("_SHA256") and k != f"{p}_SHA256")
        if others:
            raise FixupError(f"{rel} also sets {', '.join(others)}, which this cannot "
                             "recompute: update the pin with the program its comment names "
                             "(promtool: make renovate-fixup) or by hand")
        url, sha = pins.get(f"{p}_URL"), pins.get(f"{p}_SHA256")
        if url and sha:
            if dry_run:
                print(f"PLAN: {rel}: {p}_SHA256 from {url} (not read on a dry run)")
            else:
                got = fetch(url)
                if got == sha:
                    print(f"OK:   {rel}: {p}_SHA256 is what {url} serves")
                else:
                    print(f"FIX:  {rel}: {p}_SHA256 {sha[:12]}… -> {got[:12]}…")
                    path = repo / rel
                    writes[path] = set_key(writes.get(path) or path.read_text(encoding="utf-8"),
                                           f"{p}_SHA256", got, rel)
        for mrel, pattern, key, mprefix in _lib_toolchain.MIRRORS.get(tool, ()):
            path = repo / mrel
            text = writes.get(path) or path.read_text(encoding="utf-8")
            new = set_mirror(text, pattern, pins[key], mrel)
            if new != text:
                print(f"FIX:  {mrel}: {tool} mirror -> {mprefix}{pins[key]}")
                if not dry_run:
                    writes[path] = new
    return list(writes.items())


def changed_tools(repo: Path) -> "list[str]":
    """Tools whose pin file differs from the merge base with origin/main; all on no base."""
    try:
        base = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=repo,
                              capture_output=True, text=True, encoding="utf-8", check=True,
                              timeout=_GIT_TIMEOUT_S).stdout.strip()
        names = subprocess.run(["git", "diff", "--name-only", base, "--", "toolchain/"], cwd=repo,
                               capture_output=True, text=True, encoding="utf-8", check=True,
                               timeout=_GIT_TIMEOUT_S).stdout.split()
    except (OSError, subprocess.SubprocessError):
        print("NOTE: no merge base with origin/main; checking every pin file")
        return _lib_toolchain.tools(repo / "toolchain")
    return sorted(Path(n).stem for n in names if n.endswith(".env") and (repo / n).is_file())


@exit_on_output_write_error
def main() -> int:
    from _lib_exitcodes import ToolArgumentParser  # noqa: PLC0415  (#4056)
    parser = ToolArgumentParser(
        description="Recompute the sha256 and mirrors of bumped toolchain/<tool>.env pins (#5052)")
    parser.add_argument("--tool", action="append", default=[],
                        help="a tool to fix (toolchain/<tool>.env); default: those changed "
                             "since origin/main")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan; download and write nothing")
    args = parser.parse_args()
    repo = Path(require_project_root(_THIS_DIR))
    tools = args.tool or changed_tools(repo)
    if not tools:
        print("OK:   no toolchain/ pin changed since origin/main")
        return 0
    try:
        writes = plan(repo, tools, args.dry_run)
    except FixupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    write_repo_artifacts(writes)
    print("DONE: review `git diff` against upstream's checksums, then commit." if not args.dry_run
          else "DONE (dry run): nothing was written.")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
