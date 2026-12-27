#!/usr/bin/env python3
"""release_notes.py — what changed since the previous release (ADR-505).

A fragment under changelog.d/ belongs to the release whose commit first holds
it, so nothing has to be deleted or moved after a release: the changes of this
one are the fragments the previous release's commit does not have. Two files
come out, both put together from the fragments alone:

  notes.md    the top of the GitHub Release text: the breaking changes, and
              how many others there are
  CHANGES.md  every change in full; a file of the release, covered by its
              signature

A fragment that was already released and was edited since is left out and
listed: what changed after a release needs a fragment of its own.

    release_notes.py --version 2027.1.0 --out DIR     # preview on any checkout

Reads the commit checked out (HEAD), and `origin` for the previous release.

Exit: 0 written; 1 a fragment is broken, or the notes are too long; 2 the previous release could not be
read or a file not written.
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_compat import try_utf8_stdout, workflow_command  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_output import (  # noqa: E402
    ensure_dir, exit_on_output_write_error, write_operator_output)
from _github_repo import GITHUB_REPO  # noqa: E402
import generate_changelog as gc  # noqa: E402
import release_publish as rp  # noqa: E402

REPO_ROOT = Path(_THIS_DIR).resolve().parents[2]
NOTES = "notes.md"
CHANGES = rp.CHANGES
#: GitHub refuses a Release text over 125,000 characters, and the digests and
#: the verification steps follow. Past this, a breaking change is its headline.
FULL_TEXT_MAX = 60_000
#: What is left of the 125,000 for this part. Checked here: at `publish` the
#: images are already out when GitHub refuses the text.
NOTES_MAX = 110_000


class Fragment(NamedTuple):
    name: str
    meta: dict
    entry: str


def _tree(root: Path, commit: str) -> Dict[str, str]:
    """name → blob of every fragment in *commit*."""
    out = rp._run(["git", "-C", str(root), "ls-tree", "-z", commit, f"{gc.FRAGMENT_DIR}/"], timeout=60)
    found = {}
    for row in filter(None, out.split("\0")):
        head, _, path = row.partition("\t")
        name = path.rpartition("/")[2]
        if name.endswith(".md") and name != gc.FRAGMENT_README:
            found[name] = head.split()[2]
    return found


def previous_release(root: Path, version: str) -> Tuple[Optional[str], Dict[str, str]]:
    """The newest release before *version* and its fragments; (None, {}) when
    this is the first one with a date version."""
    before = [v for v in rp.released_versions() if rp.order(v) < rp.order(version)]
    if not before:
        return None, {}
    last = max(before, key=rp.order)
    rp._run(["git", "-C", str(root), "fetch", "--quiet", "--depth=1", "origin",
             f"refs/tags/v{last}"], timeout=300)
    return last, _tree(root, "FETCH_HEAD")


def split(now: Dict[str, str], before: Dict[str, str]) -> Tuple[List[str], List[str]]:
    """(the fragments of this release, the released ones edited since)."""
    return (sorted(set(now) - set(before)),
            sorted(n for n in now if n in before and now[n] != before[n]))


def read(root: Path, names: List[str]) -> List[Fragment]:
    found, problems = [], []
    for name in names:
        path = root / gc.FRAGMENT_DIR / name
        broken = gc.lint_fragment(path)
        if broken:
            problems += [f"{gc.FRAGMENT_DIR}/{name}: {p}" for p in broken]
            continue
        meta, body, _ = gc.parse_fragment(path.read_text(encoding="utf-8"))
        found.append(Fragment(name, meta, gc.entry_of(body)))
    if problems:
        raise rp.Violation("; ".join(problems))
    return found


def notes(fragments: List[Fragment], revision: str) -> str:
    breaking = gc.breaking_of(fragments)
    others = Counter(f.meta["section"] for f in fragments if not gc.is_breaking(f.meta))
    out = [f"## 不相容的變更（{len(breaking)}）", ""]
    if not breaking:
        out += ["沒有。", ""]
    full = [gc.absolute_links(f.entry, revision).rstrip("\n") for f in breaking]
    if sum(map(len, full)) <= FULL_TEXT_MAX:
        for entry in full:
            out += [entry, ""]
    else:
        out += [f"這一版項目很多，這裡只列標題；影響與改法看附檔 `{CHANGES}`。", ""]
        topic = None
        for f in breaking:
            if f.meta["topic"] != topic:
                topic = f.meta["topic"]
                out += [*([""] if out[-1] else []), f"**{topic}**", ""]
            out.append(f"- {gc.absolute_links(gc.headline(f.entry), revision)}")
        out.append("")
    if others:
        count = "、".join(f"{s} {others[s]}" for s in gc.FRAGMENT_SECTIONS if others[s])
        out += ["## 其他變更", "", f"{count}。全文在附檔 `{CHANGES}`。", ""]
    return "\n".join(out)


def changes(fragments: List[Fragment], version: str, last: Optional[str], revision: str) -> str:
    since = f"自 v{last} 以來" if last else "自 v2.9.0 以來"
    return (f"# v{version} 的變更\n\n{since}的全部變更，由 "
            f"[changelog.d](https://github.com/{GITHUB_REPO}/tree/{revision}/{gc.FRAGMENT_DIR}) 組成。\n\n"
            + gc.absolute_links(gc.assemble(fragments), revision))


@exit_on_output_write_error
def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "從 changelog.d 的片段組出這一版的發布說明與完整變更清單。",
        "Put this release's notes and full change list together from the changelog.d fragments."))
    parser.add_argument("--version", required=True,
                        help=i18n_text("這一版的版號（YYYY.M.N）", "this release's version (YYYY.M.N)"))
    parser.add_argument("--out", required=True, type=Path,
                        help=i18n_text("寫出兩個檔的目錄", "directory the two files are written to"))
    args = parser.parse_args(argv)
    if not rp.VERSION_RE.fullmatch(args.version):
        workflow_command("error", f"--version {args.version!r} is not YYYY.M.N", file=sys.stderr)
        return EXIT_CALLER_ERROR
    try:
        revision = rp._run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], timeout=60).strip()
        last, before = previous_release(REPO_ROOT, args.version)
        names, edited = split(_tree(REPO_ROOT, "HEAD"), before)
        fragments = read(REPO_ROOT, names)
    except rp.Violation as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_VIOLATION
    except (rp.CallerError, OSError) as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_CALLER_ERROR
    if edited:
        workflow_command("warning", f"already in v{last} and edited since, so left out of these notes: "
                         f"{', '.join(edited)}. A change made after a release needs its own fragment")
    text = notes(fragments, revision)
    if len(text) > NOTES_MAX:
        workflow_command("error", f"the notes are {len(text)} characters, over {NOTES_MAX}: GitHub "
                         "would refuse the Release. Merge breaking fragments about one change", file=sys.stderr)
        return EXIT_VIOLATION
    ensure_dir(args.out)
    write_operator_output(str(args.out / NOTES), text, flag=None)
    write_operator_output(str(args.out / CHANGES), changes(fragments, args.version, last, revision), flag=None)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        write_operator_output(summary, text, flag=None, append=True)
    print(f"{len(fragments)} change(s) since {f'v{last}' if last else 'v2.9.0'}, "
          f"{sum(gc.is_breaking(f.meta) for f in fragments)} breaking")
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
