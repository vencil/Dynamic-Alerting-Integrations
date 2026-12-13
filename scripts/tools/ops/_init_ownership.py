"""The `.da-init.yaml` marker and its file ledger (issue 1465): which files
init wrote, which of them were edited since, and which an earlier run wrote
that this one no longer generates (issue 1462).
"""
from __future__ import annotations

import hashlib
import os
import sys
import textwrap
from datetime import datetime, timezone
from typing import NamedTuple, Optional

from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_yaml_strict import DuplicateKeyError, strict_safe_load  # noqa: E402
from _lib_exitcodes import EXIT_VIOLATION  # noqa: E402
import _init_lang  # noqa: E402
from _init_layout import _GITATTRIBUTES_REL, _GL_ROOT_SHELL_REL, _MARKER_REL  # noqa: E402
from _init_dupkey import _duplicate_key_where  # noqa: E402
from _init_confd_tree import _ConfdPlan  # noqa: E402
from _init_plan import _preview_files  # noqa: E402


# ============================================================
# Ownership ledger (issue 1465)
# ============================================================
# `.da-init.yaml` records `files:` — every path this run wrote (output-relative,
# POSIX) and the sha256 of its bytes on disk. It is the ONLY answer to "which
# files are init's": a file at an init path that the ledger does not list is
# the customer's, however much it looks like init output. Before the ledger
# the marker held settings only, so an absent marker meant "no gate at all"
# and a hand-written `_defaults.yaml` was replaced with rc 0 (issue 1465), and
# a `--force` re-run could not tell a hand-tuned threshold from its own output.


def _gen_da_init_marker(
    ci_platform: str,
    deploy_method: str,
    rule_packs: list[str],
    tenants: list[str],
    declared_elsewhere: Optional[dict[str, list[str]]] = None,
    files: Optional[dict[str, str]] = None,
) -> str:
    """Generate .da-init.yaml marker file.

    `tenants` is the full `--tenants` list: after the run every one of them
    is declared in conf.d/, whoever wrote the carrier. The ones init did NOT
    write (#1942) are recorded under `tenants_declared_by_existing_files`,
    with the customer's files, so nothing later reads `conf.d/<t>.yaml` as
    init's for them. The key is absent when there are none, so a marker from
    a fresh tree is unchanged.

    `files` is the ownership ledger (issue 1465): output-relative POSIX path
    → sha256 of the bytes this run left on disk. `run_init` always passes it;
    it is optional only so the settings half can be rendered on its own.
    """
    marker = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'ci_platform': ci_platform,
        'deploy_method': deploy_method,
        'config_source': 'configmap',
        'rule_packs': rule_packs,
        'tenants': tenants,
    }
    if declared_elsewhere:
        marker['tenants_declared_by_existing_files'] = {
            t: list(carriers) for t, carriers in declared_elsewhere.items()}
    if files is not None:
        marker[_LEDGER_KEY] = dict(sorted(files.items()))
    header = textwrap.dedent("""\
    # .da-init.yaml — Dynamic Alerting project marker
    # Do not edit manually. While this file exists, `da-tools init` refuses to
    # run here again unless given --force (which overwrites every file).
    # `files:` lists the files init wrote and their sha256; a file it does
    # not list is yours, and a listed file whose bytes changed is named as
    # edited before --force replaces it.
    """)
    return header + yaml.dump(marker, default_flow_style=False, sort_keys=False)


def _existing_files(output_dir: str) -> set[str]:
    """Absolute paths of files present before generation starts.

    #1447: `init` writes unconditionally, and the only warning it had lived
    behind `.da-init.yaml` — so the person it warns is the one who already
    knows they ran `init` here. Someone with a hand-written `conf.d/` and no
    marker got a screen of green ticks and "Initialization complete!" while
    their thresholds were replaced.

    ⚠️ Naming the overwrite costs nothing and covers both paths, but be
    honest about when it arrives: `_print_summary` runs after every write, so
    that notice is a receipt, not a chance to stop. `--dry-run` is where it
    is still actionable, which is why the preview carries it too.
    """
    root = Path(output_dir)
    if not root.is_dir():
        return set()
    return {str(p.resolve()) for p in root.rglob("*") if p.is_file()}
_LEDGER_KEY = 'files'

# What `_read_ownership` found. `ledger` is the only state whose `files` says
# anything; the other three are three different ways of knowing nothing, kept
# apart so no reader mistakes "cannot tell" for "nothing is edited".
_OWN_ABSENT = 'absent'          # no marker: init owns no file here
_OWN_NO_LEDGER = 'no-ledger'    # marker from before issue 1465
_OWN_UNREADABLE = 'unreadable'  # marker present, `files:` not a str→str map
# #4111: the marker repeats a key in one mapping (`files:` twice, say). It
# supports no claim, like `unreadable`, but is told apart so the run names
# the key instead of saying "no readable ledger" about a file that reads.
_OWN_DUPLICATE_KEY = 'duplicate-key'
_OWN_LEDGER = 'ledger'

# Classification of a file that already sits at a path this run writes.
_EXIST_UNCHANGED = 'unchanged'  # in the ledger, bytes match: init's own output
_EXIST_EDITED = 'edited'        # in the ledger, bytes differ: edited since
_EXIST_UNOWNED = 'unowned'      # ledger does not list it (or there is none)
_EXIST_UNKNOWN = 'unknown'      # a marker exists but its ledger cannot answer
_EXIST_LEDGER_DUPLICATE = 'ledger-duplicate'  # #4111: the marker repeats a key
_EXIST_UNREADABLE = 'unreadable'  # listed, but its bytes cannot be read
_EXIST_NOT_FILE = 'not-a-file'  # a directory or a dangling symlink sits there
_EXIST_OUTSIDE = 'outside'      # its directory resolves outside --output-dir
_EXIST_UNREMOVABLE = 'unremovable'  # stale and unchanged, but unlink failed


class _Ownership(NamedTuple):
    state: str
    files: dict
    #: the repeated key, for `_OWN_DUPLICATE_KEY`
    dup: Optional[DuplicateKeyError] = None


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_ownership(output_dir: str) -> _Ownership:
    """What `.da-init.yaml` says this directory's init owns.

    Never raises: a marker that does not parse is `unreadable`, not a crash
    and not an empty ledger — an empty ledger would read as "init owns
    nothing", which is a claim, while an unparsable one supports no claim.
    """
    marker = Path(output_dir) / _MARKER_REL
    if not marker.is_file():
        return _Ownership(_OWN_ABSENT, {})
    try:
        doc = strict_safe_load(marker.read_text(encoding='utf-8'))
    except DuplicateKeyError as exc:
        # #4111: before the generic branch. PyYAML's default reading kept the
        # LAST copy, so a second `files:` silently replaced the first ledger;
        # which copy is right is not init's to guess.
        return _Ownership(_OWN_DUPLICATE_KEY, {}, exc)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return _Ownership(_OWN_UNREADABLE, {})
    if not isinstance(doc, dict):
        return _Ownership(_OWN_UNREADABLE, {})
    if _LEDGER_KEY not in doc:
        return _Ownership(_OWN_NO_LEDGER, {})
    files = doc[_LEDGER_KEY]
    if not isinstance(files, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and _is_safe_ledger_key(k)
            for k, v in files.items()):
        return _Ownership(_OWN_UNREADABLE, {})
    return _Ownership(_OWN_LEDGER, dict(files))


def _is_safe_ledger_key(rel: str) -> bool:
    """A ledger path init could have written: relative, POSIX, no `..`.

    `.da-init.yaml` is committed to the customer repo, so its keys are input:
    `../x` or `/x` would have issue 1462's removal delete outside --output-dir.
    One such key makes the whole ledger unreadable ("cannot tell"), not a
    smaller ledger — a marker that names it was not written by init.
    """
    if not rel or '\\' in rel or rel.startswith('/') or ':' in rel:
        return False
    return all(part not in ('', '.', '..') for part in rel.split('/'))


def _inside(out: Path, path: Path) -> bool:
    """Whether `path`, symlinks in its directories resolved, is under `out`."""
    try:
        Path(os.path.realpath(path.parent)).relative_to(Path(os.path.realpath(out)))
        return True
    except ValueError:
        return False


def _classify_existing(paths: list[str], output_dir: str,
                       own: _Ownership) -> dict[str, str]:
    """{output-relative POSIX path: _EXIST_*} for each of `paths` already on disk.

    `paths` are the ones this run would write (`_preview_files`); the marker
    itself is not classified — init rewrites it on every run by definition.
    """
    out = Path(output_dir)
    found: dict[str, str] = {}
    for p in paths:
        path = Path(p)
        rel = path.relative_to(out).as_posix()
        if rel == _MARKER_REL:
            continue
        if not path.is_file():
            # Something occupies the path that is not a regular file — a
            # directory, or a symlink to nowhere that a write would follow
            # out of --output-dir. It is not init's whatever the ledger says.
            if path.exists() or path.is_symlink():
                found[rel] = _EXIST_NOT_FILE
            continue
        if own.state == _OWN_LEDGER:
            recorded = own.files.get(rel)
            if recorded is None:
                found[rel] = _EXIST_UNOWNED
                continue
            try:
                digest = _sha256_file(path)
            except OSError:
                # Unreadable is "cannot tell", never "unchanged".
                found[rel] = _EXIST_UNREADABLE
                continue
            found[rel] = _EXIST_UNCHANGED if digest == recorded else _EXIST_EDITED
        elif own.state == _OWN_ABSENT:
            found[rel] = _EXIST_UNOWNED
        elif own.state == _OWN_DUPLICATE_KEY:
            found[rel] = _EXIST_LEDGER_DUPLICATE
        else:
            found[rel] = _EXIST_UNKNOWN
    return found


def _existing_tag(kind: str, is_zh: bool) -> str:
    """The parenthesised note printed after a path that is already on disk."""
    if is_zh:
        return {
            _EXIST_UNCHANGED: '（init 上次產生、未改過）',
            _EXIST_EDITED: '（init 上次產生後被改過）',
            _EXIST_UNOWNED: '（不是 init 產生的）',
            _EXIST_UNKNOWN: '（.da-init.yaml 沒有可讀的檔案清冊，無法判斷是否改過）',
            _EXIST_LEDGER_DUPLICATE: '（.da-init.yaml 有重複的鍵，清冊不能作答，無法判斷是否改過）',
            _EXIST_UNREADABLE: '（讀不到內容，無法判斷是否改過）',
            _EXIST_NOT_FILE: '（不是一般檔案：目錄或懸空的符號連結）',
            _EXIST_OUTSIDE: '（所在目錄經符號連結指到輸出目錄之外）',
            _EXIST_UNREMOVABLE: '（刪除失敗）',
        }[kind]
    return {
        _EXIST_UNCHANGED: ' (init wrote it last time, unchanged)',
        _EXIST_EDITED: ' (edited since init wrote it)',
        _EXIST_UNOWNED: ' (not written by init)',
        _EXIST_UNKNOWN: (' (.da-init.yaml has no readable file ledger: '
                         'cannot tell whether it was edited)'),
        _EXIST_LEDGER_DUPLICATE: (' (.da-init.yaml repeats a key, so its ledger '
                                  'cannot answer: cannot tell whether it was edited)'),
        _EXIST_UNREADABLE: (' (cannot be read: cannot tell whether it was '
                            'edited)'),
        _EXIST_NOT_FILE: ' (not a regular file: a directory or a dangling symlink)',
        _EXIST_OUTSIDE: ' (its directory resolves outside --output-dir through a symlink)',
        _EXIST_UNREMOVABLE: ' (could not be removed)',
    }[kind]


class _Stale(NamedTuple):
    """Files init wrote on an earlier run that this run does not write.

    `known` is False when the marker has no usable ledger: then nothing can
    be said about what init wrote before, and nothing is removed — which is
    not the same as "nothing is stale". `remove` (unchanged since init wrote
    them) are deleted by a run that has --force; `keep` maps the rest to why
    they stay (`_EXIST_EDITED`, `_EXIST_UNREADABLE`, `_EXIST_NOT_FILE`).
    """
    known: bool
    remove: list
    keep: dict
    #: #4111: why it is not known, when the marker repeats a key
    dup: Optional[DuplicateKeyError] = None


def _still_generated(config: dict, output_dir: str,
                     plan: '_ConfdPlan') -> set[str]:
    """Output-relative paths this configuration generates (marker excluded).

    The preview set, plus the root `.gitlab-ci.yml` whenever the GitLab leg
    is selected and `.gitattributes` whenever kustomize is: init writes each
    only when there is none yet, so a re-run with the same flags does not
    list it, yet still needs it.
    """
    out = Path(output_dir)
    paths = {Path(p).relative_to(out).as_posix()
             for p in _preview_files(config, output_dir, plan)}
    if config['ci'] in ('gitlab', 'both'):
        paths.add(_GL_ROOT_SHELL_REL.as_posix())
    if config['deploy'] == 'kustomize':  # #4570: written only when there is none, too
        paths.add(_GITATTRIBUTES_REL)
    paths.discard(_MARKER_REL)
    return paths


def _stale_files(config: dict, output_dir: str, plan: '_ConfdPlan',
                 own: _Ownership) -> Optional[_Stale]:
    """Issue 1462: what the previous run's ledger lists and this run drops.

    None when there is no marker (init owns nothing, so nothing of it can be
    stale). A ledger path whose file is already gone is not stale.
    """
    if own.state == _OWN_ABSENT:
        return None
    if own.state != _OWN_LEDGER:
        return _Stale(False, [], {}, own.dup)
    out = Path(output_dir)
    keep_now = _still_generated(config, output_dir, plan)
    remove: list = []
    keep: dict = {}
    for rel in sorted(set(own.files) - keep_now):
        path = out / rel
        if not _inside(out, path):
            keep[rel] = _EXIST_OUTSIDE
            continue
        if not path.is_file():
            if path.exists() or path.is_symlink():
                keep[rel] = _EXIST_NOT_FILE
            continue
        try:
            digest = _sha256_file(path)
        except OSError:
            keep[rel] = _EXIST_UNREADABLE
            continue
        if digest == own.files[rel]:
            remove.append(rel)
        else:
            keep[rel] = _EXIST_EDITED
    return _Stale(True, remove, keep)


def _marker_duplicate_key_text(exc: DuplicateKeyError, is_zh: bool, *,
                               done: bool = False) -> str:
    """#4111: what a run says when `.da-init.yaml` repeats a key.

    Before any write (the refusal, the preview: `done=False`) it asks for the
    key to be merged and the run repeated. After a `--force` run (`done=True`)
    the marker has been rewritten — the repeated key is gone and the new
    ledger lists only this run's files — so "merge and re-run" would point at
    nothing; it says instead that what init generated before can no longer
    be traced, and what to check by hand.
    """
    where = _duplicate_key_where(exc, is_zh)
    if done:
        if is_zh:
            return (f"⚠️ {_MARKER_REL} 原本{where}，init 無法採信其中任何一段清冊："
                    f"先前產生、這次不再產生的檔量不到，一個都沒刪。{_MARKER_REL} "
                    f"已依這次的結果重寫，新清冊只記這次寫的檔，所以那些檔從此無法"
                    f"追溯，之後的執行也找不到——請自行檢查 conf.d/ 與 CI、"
                    f"kustomize 檔裡有沒有已不需要的。")
        return (f"⚠️ {_MARKER_REL} {where}, so init could trust neither copy of "
                f"its file ledger: files it generated before and no longer "
                f"generates cannot be found, and none was removed. "
                f"{_MARKER_REL} has been rewritten from this run, and the new "
                f"ledger lists only what this run wrote, so those files can no "
                f"longer be traced and later runs cannot find them either: check "
                f"conf.d/ and the CI and kustomize files for ones you no longer "
                f"need.")
    if is_zh:
        return (f"⚠️ {_MARKER_REL} {where}。YAML 不允許同一個 mapping 裡有重複"
                f"的鍵（寬鬆的讀法會靜默只取後者，前一段等於消失）；init 不猜"
                f"哪一段才對，把檔案清冊當成讀不到：不據它刪任何檔，也無法點名"
                f"改過的檔。請先把重複的鍵合併成一個，再重跑。")
    return (f"⚠️ {_MARKER_REL} {where}. YAML does not allow a key twice in one "
            f"mapping (a lax reader silently keeps the last one and the earlier "
            f"block vanishes). init will not guess which one is right and "
            f"treats the file ledger as unreadable: what init generated before "
            f"cannot be known, none is removed, and edited files cannot be "
            f"named. Merge the duplicate into one key, then re-run.")


def _stale_lines(stale: Optional[_Stale], is_zh: bool, *,
                 done: bool) -> list[str]:
    """What the preview (`done=False`) or the summary (`done=True`) says."""
    if stale is None:
        return []
    if not stale.known and stale.dup is not None:
        return [_marker_duplicate_key_text(stale.dup, is_zh, done=done)]
    if not stale.known:
        return [("⚠️ .da-init.yaml 沒有可讀的檔案清冊：無法得知 init 先前產生過"
                 "哪些檔，這次不再產生的檔量不到，一個都不刪。之後的執行也"
                 "找不到它們（新清冊只記這次寫的檔）——請自行檢查 conf.d/ 與 "
                 "CI、kustomize 檔裡有沒有已不需要的。") if is_zh else
                ("⚠️ .da-init.yaml has no readable file ledger: what init "
                 "generated before cannot be known, so files it no longer "
                 "generates cannot be found, and none is removed. Later runs "
                 "cannot find them either (the new ledger lists only what "
                 "this run writes): check conf.d/ and the CI and kustomize "
                 "files for ones you no longer need.")]
    lines = []
    for rel in stale.remove:
        if is_zh:
            lines.append(f"{rel}（stale：不再產生；init 上次產生、未改過 → "
                         + ("已刪除）" if done else "會刪除）"))
        else:
            lines.append(f"{rel} (stale: no longer generated; unchanged since "
                         "init wrote it → " + ("removed)" if done
                                               else "would be removed)"))
    for rel, kind in sorted(stale.keep.items()):
        why = _existing_tag(kind, is_zh).strip()
        if is_zh:
            lines.append(f"{rel}（stale：不再產生）{why} → 保留，請自行處理")
        else:
            lines.append(f"{rel} (stale: no longer generated) {why} → kept; "
                         "remove it yourself if it is no longer needed")
    return lines


def _remove_stale_outside_confd(out: Path, rels: list,
                                failed: Optional[dict] = None) -> list[str]:
    """Unlink init-owned, unchanged files outside conf.d/ and the directories
    that empties, never at or above `out`. conf.d/ deletions go through the
    da-guard batch instead (ADR-036 §2). Returns the removed paths.

    Never raises: a file that cannot be removed goes into `failed` ({rel:
    reason}) and the run goes on to write the marker — stopping here would
    leave conf.d already changed and the ledger describing the old tree.
    """
    removed = []
    root = Path(os.path.realpath(out))
    for rel in rels:
        path = out / rel
        if not _inside(out, path):
            (failed if failed is not None else {})[rel] = 'outside --output-dir'
            continue
        try:
            path.unlink()
        except OSError as exc:
            (failed if failed is not None else {})[rel] = exc.strerror or str(exc)
            continue
        removed.append(str(path))
        parent = path.parent
        while True:
            if parent.is_symlink() or not parent.is_dir():
                break
            real = Path(os.path.realpath(parent))
            if real == root or root not in real.parents:
                break
            # rmdir removes only an EMPTY directory (ENOTEMPTY otherwise):
            # trying it is the emptiness test, with no listing to race and
            # no conf.d-style flat scan for the enumeration contract to flag.
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return removed


def _refuse_unowned(existing: dict[str, str]) -> None:
    """Issue 1465: with no marker, init owns no file, so it overwrites none.

    Called only when there is no `.da-init.yaml` and no `--force`: a marker
    without `--force` is refused earlier by `_check_existing_init`. Exits
    EXIT_VIOLATION before any write.
    """
    unowned = sorted(r for r, k in existing.items()
                     if k in (_EXIST_UNOWNED, _EXIST_NOT_FILE))
    if not unowned:
        return
    is_zh = _init_lang.CLI_LANG == 'zh'
    if is_zh:
        print("⚠️  這個目錄沒有 .da-init.yaml，但下列 init 會寫的路徑已經有檔案：",
              file=sys.stderr)
    else:
        print("⚠️  There is no .da-init.yaml here, but these paths init "
              "writes already hold files:", file=sys.stderr)
    for rel in unowned:
        print(f"     {rel}", file=sys.stderr)
    if is_zh:
        print("   沒有 .da-init.yaml 就表示這些檔不是 init 的，init 不覆寫它們。"
              "加上 --force 會把它們全部取代（手調的閾值會遺失，沒有備份）；"
              "先用 --dry-run 看清楚。未寫入任何檔案。", file=sys.stderr)
    else:
        print("   Without .da-init.yaml these files are not init's, and init "
              "does not overwrite them. --force replaces all of them "
              "(hand-tuned thresholds are lost, with no backup); preview with "
              "--dry-run first. Nothing was written.", file=sys.stderr)
    sys.exit(EXIT_VIOLATION)


__all__ = [
    '_EXIST_EDITED',
    '_EXIST_NOT_FILE',
    '_EXIST_UNOWNED',
    '_EXIST_UNREMOVABLE',
    '_OWN_ABSENT',
    '_OWN_DUPLICATE_KEY',
    '_OWN_LEDGER',
    '_Ownership',
    '_Stale',
    '_classify_existing',
    '_existing_files',
    '_existing_tag',
    '_gen_da_init_marker',
    '_marker_duplicate_key_text',
    '_read_ownership',
    '_refuse_unowned',
    '_remove_stale_outside_confd',
    '_sha256_file',
    '_stale_files',
    '_stale_lines',
]
