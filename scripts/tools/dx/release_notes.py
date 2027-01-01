#!/usr/bin/env python3
"""release_notes.py — what changed since the previous release (ADR-505).

A fragment under changelog.d/ belongs to the release whose commit first holds
it: the changes of this one are the fragments the previous release's commit
does not have. Two files come out, both put together from the fragments:

  notes.md    the top of the GitHub Release text: the breaking changes, and
              how many others there are
  CHANGES.md  every change in full; a file of the release, covered by its
              signature

A release worth telling about has its own `## vYYYY.M.N` section in
CHANGELOG.md, reviewed in its own PR. That text then opens notes.md, only
counts follow it, and the headlines of the breaking changes open CHANGES.md.
A section for a newer version than the one released here stops it: the number
moved on (a new month) and the text would be left behind.

After a release, `--tidy` deletes the fragments it took, fixes the links of its
section to its commit, and records it in CHANGELOG.md's `latest-release` line.

A fragment that was already released and was edited since is left out and
listed: what changed after a release needs a fragment of its own.

    release_notes.py --version 2027.1.0 --out DIR     # preview on any checkout
    release_notes.py --lint [CHANGELOG.md]            # the file's structure
    release_notes.py --tidy                           # after a release

The first and the last read `origin` for the releases; the first reads the
commit checked out (HEAD), the others the working tree.

Exit: 0 done; 1 a fragment or CHANGELOG.md is broken, the notes are too long, or --tidy kept a released
fragment that was edited; 2 the previous release could not be read or a file not written.
"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_compat import try_utf8_stdout, workflow_command  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_output import (  # noqa: E402
    ensure_dir, exit_on_output_write_error, write_operator_output, write_repo_artifact)
from _lib_io import strict_safe_load  # noqa: E402
from _lib_paths import classify_path  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from agent_output_metrics import fence_step  # noqa: E402
import generate_changelog as gc  # noqa: E402
import release_publish as rp  # noqa: E402

REPO_ROOT = Path(_THIS_DIR).resolve().parents[2]
NOTES = "notes.md"
CHANGES = rp.CHANGES
CHANGELOG = "CHANGELOG.md"
REGISTRY = "rule-packs/threshold-registry.yaml"
_SECTION_RE = re.compile(r"## v(\d{4}\.\d{1,2}\.\d+)")
#: Kept by --tidy. check_flaky_registry.py reads the version (not every
#: release has a section), check_threshold_registry.py the digest (the
#: fragment that announced it is deleted).
_LATEST_RE = re.compile(r"(?m)^<!-- latest-release: v(?P<version>\S+); builtin-thresholds: (?P<digest>[0-9a-f]{12}) -->$")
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


def _have(root: Path, version: str, commit: str) -> str:
    """*commit*, the one v*version* points at, fetched if *root* lacks it.

    `--depth=1` only into a clone that is already shallow, and never for a
    commit it has: git then cuts the history off there, and a full clone
    becomes a shallow one.
    """
    git = ["git", "-C", str(root)]
    try:
        rp._run([*git, "cat-file", "-e", f"{commit}^{{commit}}"], timeout=60)
    except rp.CallerError:
        shallow = rp._run([*git, "rev-parse", "--is-shallow-repository"], timeout=60).strip() == "true"
        rp._run([*git, "fetch", "--quiet", *(["--depth=1"] if shallow else []), "origin",
                 f"refs/tags/v{version}"], timeout=300)
    return commit


def previous_release(root: Path, version: str) -> Tuple[Optional[str], Dict[str, str]]:
    """The newest release before *version* and its fragments; (None, {}) when
    this is the first one with a date version."""
    before = {v: c for v, c in rp.released_versions().items() if rp.order(v) < rp.order(version)}
    if not before:
        return None, {}
    last = max(before, key=rp.order)
    return last, _tree(root, _have(root, last, before[last]))


def sections(text: str) -> Dict[str, str]:
    """version → body of each release section of CHANGELOG.md, newest first.
    Raises Violation naming every line that breaks the structure."""
    found: Dict[str, List[str]] = {}
    problems: List[str] = []
    body: Optional[List[str]] = None
    fence: Optional[str] = None
    for no, line in enumerate(text.splitlines(), 1):
        mark = re.match(r"(`{3,}|~{3,})(.*)", line)
        if mark:
            fence, _ = fence_step(fence, mark.group(1), mark.group(2))
        elif fence is None and line.startswith("## "):
            m = _SECTION_RE.fullmatch(line)
            version = m.group(1) if m else ""
            body = []
            if not rp.VERSION_RE.fullmatch(version):
                problems.append(f"line {no}: {line[:60]!r} is not `## vYYYY.M.N`")
            elif version in found:
                problems.append(f"line {no}: a second section for v{version}")
            else:
                if found and rp.order(version) > rp.order(list(found)[-1]):
                    problems.append(f"line {no}: v{version} is below an older version (newest first)")
                found[version] = body
            continue
        if body is not None:
            body.append(line)
    out = {v: "\n".join(b).strip() for v, b in found.items()}
    problems += [f"v{v}: the section is empty" for v, b in out.items() if not b]
    if len(_LATEST_RE.findall(text)) != 1:
        problems.append("needs exactly one `<!-- latest-release: vYYYY.M.N; builtin-thresholds: <12 hex> -->` "
                        "line (--tidy keeps it)")
    if problems:
        raise rp.Violation(f"{CHANGELOG}: " + "; ".join(problems))
    return out


def summary_of(root: Path, version: str, last: Optional[str]) -> Optional[str]:
    """HEAD's section for *version*, its headings one level up; None when
    there is none."""
    found = sections(rp._run(["git", "-C", str(root), "show", f"HEAD:{CHANGELOG}"], timeout=60))
    missed = [v for v in found if v != version and rp.order(v) > rp.order(last or version)]
    if missed:
        raise rp.Violation(f"{CHANGELOG} has a section for v{', v'.join(missed)}, not released and not this "
                           f"release (v{version}): rename its heading to v{version}")
    text = found.get(version)
    return re.sub(r"(?m)^#(?=##+ )", "", text) if text else None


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


def by_topic(breaking: List[Fragment], revision: str) -> List[str]:
    """The headlines of *breaking*, under their topics."""
    out: List[str] = []
    topic = None
    for f in breaking:
        if f.meta["topic"] != topic:
            topic = f.meta["topic"]
            out += [*([""] if out else []), f"**{topic}**", ""]
        out.append(f"- {gc.absolute_links(gc.headline(f.entry), revision)}")
    return [*out, ""]


def counts(sections: Counter) -> str:
    return "、".join(f"{s} {sections[s]}" for s in gc.FRAGMENT_SECTIONS if sections[s])


def summarised(fragments: List[Fragment], revision: str, summary: str) -> str:
    breaking = gc.breaking_of(fragments)
    out = [gc.absolute_links(summary, revision), "", "## 全部變更", "",
           f"共 {len(fragments)} 項：{counts(Counter(f.meta['section'] for f in fragments))}。"
           f"全文在附檔 `{CHANGES}`。", ""]
    if breaking:
        topics = Counter(f.meta["topic"] for f in breaking).most_common()
        out += [f"其中 {len(breaking)} 項不相容，標題列在附檔開頭，依主題分組："
                + "、".join(f"{t} {n}" for t, n in topics) + "。", ""]
    return "\n".join(out)


def notes(fragments: List[Fragment], revision: str, summary: Optional[str] = None) -> str:
    if summary:
        return summarised(fragments, revision, summary)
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
        out += by_topic(breaking, revision)
    if others:
        out += ["## 其他變更", "", f"{counts(others)}。全文在附檔 `{CHANGES}`。", ""]
    return "\n".join(out)


def changes(fragments: List[Fragment], version: str, last: Optional[str], revision: str,
            headlines: bool = False) -> str:
    breaking = gc.breaking_of(fragments)
    since = f"自 v{last} 以來" if last else "自 v2.9.0 以來"
    return (f"# v{version} 的變更\n\n{since}的全部變更，由 "
            f"[changelog.d](https://github.com/{GITHUB_REPO}/tree/{revision}/{gc.FRAGMENT_DIR}) 組成。\n\n"
            + ("\n".join([f"## 不相容的變更：標題（{len(breaking)}）", "", *by_topic(breaking, revision), ""])
               if headlines and breaking else "")
            + gc.absolute_links(gc.assemble(fragments), revision))


def lint(paths: List[str]) -> int:
    for path in paths or [str(REPO_ROOT / CHANGELOG)]:
        problem = classify_path(path, "file", lang="en", flag="--lint")
        if problem is not None:
            raise rp.CallerError(problem.message)
        found = sections(Path(path).read_text(encoding="utf-8"))
        print(f"{path}: {len(found)} release section(s)")
    return EXIT_OK


def released_digest(root: Path, revision: str) -> str:
    """The digest of the built-in thresholds in the registry at `revision`."""
    sys.path.insert(0, str(Path(_THIS_DIR).parent / "ops"))
    import _registry_lib  # noqa: E402,PLC0415
    text = rp._run(["git", "-C", str(root), "show", f"{revision}:{REGISTRY}"], timeout=60)
    return _registry_lib.builtin_layer_digest(
        _registry_lib.derive_critical_of(strict_safe_load(text) or {}))


def tidy() -> int:
    """Drop what the newest release took from the working tree."""
    versions = rp.released_versions()
    if not versions:
        raise rp.CallerError("no release with a date version")
    last = max(versions, key=rp.order)
    revision = _have(REPO_ROOT, last, versions[last])
    gone, edited = [], []
    for name, blob in sorted(_tree(REPO_ROOT, revision).items()):
        path = REPO_ROOT / gc.FRAGMENT_DIR / name
        if path.is_file():
            same = rp._run(["git", "-C", str(REPO_ROOT), "hash-object", "--", str(path)], timeout=60).strip() == blob
            (gone if same else edited).append(path)
    page = REPO_ROOT / CHANGELOG
    text = page.read_text(encoding="utf-8")
    section = sections(text).get(last)
    if section:
        text = text.replace(section, gc.absolute_links(section, revision))
    text = _LATEST_RE.sub(f"<!-- latest-release: v{last}; builtin-thresholds: {released_digest(REPO_ROOT, revision)} -->", text)
    write_repo_artifact(str(page), text)
    for path in gone:
        path.unlink()
    print(f"v{last}: {len(gone)} released fragment(s) deleted")
    if edited:
        raise rp.Violation(f"in v{last} and edited since, so kept: {', '.join(p.name for p in edited)}. Move what "
                           "changed after the release to a fragment of its own, then run this again")
    return EXIT_OK


def _guarded(job: Callable[[], int]) -> int:
    try:
        return job()
    except rp.Violation as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_VIOLATION
    except (rp.CallerError, OSError, UnicodeDecodeError) as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_CALLER_ERROR


@exit_on_output_write_error
def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "從 changelog.d 的片段組出這一版的發布說明與完整變更清單。",
        "Put this release's notes and full change list together from the changelog.d fragments."))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--version",
                      help=i18n_text("這一版的版號（YYYY.M.N）", "this release's version (YYYY.M.N)"))
    mode.add_argument("--lint", nargs="*", metavar="PATH",
                      help=i18n_text(f"檢查 {CHANGELOG} 的結構", f"check the structure of {CHANGELOG}"))
    mode.add_argument("--tidy", action="store_true",
                      help=i18n_text("發版後：刪掉上一版已收錄的片段，並更新 CHANGELOG.md",
                                     "after a release: delete the fragments it took and update CHANGELOG.md"))
    parser.add_argument("--out", type=Path,
                        help=i18n_text("寫出兩個檔的目錄", "directory the two files are written to"))
    args = parser.parse_args(argv)
    if args.version is None:
        return _guarded(tidy if args.tidy else lambda: lint(args.lint))
    if args.out is None:
        parser.error("--version needs --out")
    if not rp.VERSION_RE.fullmatch(args.version):
        workflow_command("error", f"--version {args.version!r} is not YYYY.M.N", file=sys.stderr)
        return EXIT_CALLER_ERROR
    try:
        revision = rp._run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], timeout=60).strip()
        last, before = previous_release(REPO_ROOT, args.version)
        names, edited = split(_tree(REPO_ROOT, "HEAD"), before)
        fragments = read(REPO_ROOT, names)
        summary = summary_of(REPO_ROOT, args.version, last)
    except rp.Violation as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_VIOLATION
    except (rp.CallerError, OSError) as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_CALLER_ERROR
    if edited:
        workflow_command("warning", f"already in v{last} and edited since, so left out of these notes: "
                         f"{', '.join(edited)}. A change made after a release needs its own fragment")
    text = notes(fragments, revision, summary)
    if len(text) > NOTES_MAX:
        workflow_command("error", f"the notes are {len(text)} characters, over {NOTES_MAX}: GitHub "
                         f"would refuse the Release. Write a shorter section in {CHANGELOG}", file=sys.stderr)
        return EXIT_VIOLATION
    ensure_dir(args.out)
    write_operator_output(str(args.out / NOTES), text, flag=None)
    write_operator_output(str(args.out / CHANGES), changes(fragments, args.version, last, revision, bool(summary)), flag=None)
    page = os.environ.get("GITHUB_STEP_SUMMARY")
    if page:
        write_operator_output(page, text, flag=None, append=True)
    print(f"{len(fragments)} change(s) since {f'v{last}' if last else 'v2.9.0'}, "
          f"{sum(gc.is_breaking(f.meta) for f in fragments)} breaking")
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
