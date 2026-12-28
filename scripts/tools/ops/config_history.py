#!/usr/bin/env python3
"""config_history.py — Config Snapshot & History tracker.

Records and displays the history of conf.d/ configuration changes.
Each snapshot captures the SHA-256 hash + diff of every tenant YAML file.

Usage:
    da-tools config-history --config-dir conf.d/ snapshot          # Take a snapshot
    da-tools config-history --config-dir conf.d/ log               # Show history
    da-tools config-history --config-dir conf.d/ log --limit 5     # Last 5 entries
    da-tools config-history --config-dir conf.d/ diff 2 3          # Diff between snapshots
    da-tools config-history --config-dir conf.d/ show 3            # Show snapshot details

Snapshots are stored in .da-history/ (gitignored by default).
"""
import errno
import hashlib
import os
import stat
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, CallerError, encode_json  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import detect_cli_lang  # noqa: E402
import _lib_parse_cache  # noqa: E402  (#3206: da-guard's listing)
from _lib_io import (  # noqa: E402  (#1789, #3107, #3982, #4250)
    OutputWriteError, ensure_dir, exit_on_output_write_error, write_repo_artifacts)
from _lib_label import safe_label  # noqa: E402
from _lib_paths import classify_path  # noqa: E402  (#3276)
import _lib_input  # noqa: E402  (#3751)

# The canonical lang detection: `detect_cli_lang` early-returns on BOTH zh
# and en prefixes, so an explicit DA_LANG=en wins over LC_ALL=zh.
_LANG = detect_cli_lang()


def _t(zh, en):
    """Bilingual text helper."""
    return zh if _LANG == 'zh' else en


def _sha256(content):
    """Compute SHA-256 of string content."""
    return hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]


def _scan_config_dir(config_dir):
    """Scan the whole config tree (ADR-200 mixed mode), return a sorted list
    of {name, hash, content, size}: *name* is the POSIX path relative to the
    directory (`eu/t.yaml`), so files of the same name in two
    sub-directories are two files.

    ⛔ #3751: *config_dir* is the one `main` judged
    (`_lib_parse_cache.declared_trees`), read through the run's reader of
    it — never judged again here; a directory gone since fails closed
    (ParseTreeError)."""
    files = []
    config_path = Path(config_dir)
    # #3206: which files there are is da-guard's listing, the run's one
    # index of the tree — a tree Go names paths on ends the run there,
    # every such path named, exit 2.
    reader = _lib_parse_cache.reader_for(config_path)
    listing = reader.listing()
    for e in listing.config_files():
        f = config_path / e.path
        # #3751: a file gone since the listing is refused, named — never a
        # traceback (`_lib_input.read_bytes`, the one read of a selected file).
        raw = _lib_input.read_bytes(f, flag="--config-dir", lang=_LANG)
        content = raw.decode('utf-8')
        h = _sha256(content)
        files.append({
            'name': e.path,
            'hash': h,
            'content': content,
            'size': len(raw),  # bytes on disk: `log`/`show` print it as "(N bytes)"
        })
    return files


def _history_path(config_dir):
    """Where the history of *config_dir* is (``<parent>/.da-history``),
    created or not."""
    return Path(config_dir).parent / '.da-history'


def _history_dir(config_dir):
    """Get or create history directory — for a write (``snapshot``) only:
    a read never creates it (#3751).

    #1789: this tool has no output flag — every path it writes is DERIVED
    from ``--config-dir`` (``<parent>/.da-history``), so that is the flag the
    operator has to fix and the one the message names.
    """
    hdir = _history_path(config_dir)
    # #3982: the directory entry. Not `parents=True` in effect: the parent is
    # --config-dir's, which `snapshot` has already checked exists.
    ensure_dir(hdir, flag="--config-dir")
    return hdir


def _load_history(config_dir):
    """The history beside *config_dir* ([] when there is none), judged as a
    caller's input is (#4694, #3445): read and decoded through
    `_lib_input` (strict UTF-8, a name given twice in one object refused),
    then every entry checked against what `snapshot` writes. Anything else
    is refused, rc 2, naming --config-dir and the file: the history is
    derived from it, and an index read past what it says (an id another
    entry holds, a file name with a path in it) would answer for the wrong
    snapshot or read outside the history. Creates nothing (#3751)."""
    history_file = _history_path(config_dir) / 'history.json'
    if not os.path.lexists(history_file):
        return []
    label = f"--config-dir {safe_label(str(history_file))}"
    raw = _lib_input.read_bytes(history_file, flag='--config-dir', lang=_LANG)
    try:
        history = _lib_input.decode_bytes(raw, fmt='json', name=str(history_file))
    except _lib_input.DocumentError as exc:
        raise CallerError(f"{label}: {safe_label(exc.detail(_LANG))}", "file_unreadable") from None
    if not isinstance(history, list):
        raise _lib_input.refuse_top(label, _lib_input.kind_of(history), list, lang=_LANG)
    for i, entry in enumerate(history):
        problem = _entry_problem(entry, i + 1)
        if problem:
            raise CallerError(_t(f"{label}：第 {i + 1} 筆{problem}",
                                 f"{label}: entry {i + 1} {problem}"), "file_unreadable")
    return history


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


#: What `snapshot` writes in a history entry: key -> (check, what it is).
_ENTRY_FIELDS = {
    'id': (_is_int, ('整數', 'an integer')),
    'timestamp': (lambda v: isinstance(v, str), ('字串', 'a string')),
    'composite_hash': (lambda v: isinstance(v, str), ('字串', 'a string')),
    'file_count': (_is_int, ('整數', 'an integer')),
    'files': (lambda v: isinstance(v, list), ('list', 'a list')),
}
_FILE_FIELDS = {
    'name': (lambda v: isinstance(v, str), ('字串', 'a string')),
    'hash': (lambda v: isinstance(v, str), ('字串', 'a string')),
    'size': (_is_int, ('整數', 'an integer')),
}
_CHANGE_TYPES = ('added', 'modified', 'removed')


#: What splits a path here: `/`, the platform's separators (`\` on
#: Windows), NUL. Not `\` on POSIX, where it is a name's character and
#: `snapshot` records it (#4694 review: refusing it there refused a history
#: `snapshot` had just written).
_NOT_IN_A_NAME = {c for c in ('/', os.sep, os.altsep, '\0') if c}
if os.name == 'nt':
    # A drive (`C:x.yaml`) moves the joined path off `snap-N/`; Windows
    # names never hold `:` (#4694 review).
    _NOT_IN_A_NAME.add(':')


def _flat_name(name):
    """Whether *name* is one name in a directory: never a path out of
    `snap-N/`."""
    return name not in ('', '.', '..') and not any(c in name for c in _NOT_IN_A_NAME)


def _tree_path(name):
    """Whether *name* is what `_scan_config_dir` records: a POSIX path
    relative to the config directory, each part one name (`eu/t.yaml`;
    a file at the top is one part, as every snapshot before hierarchical
    conf.d recorded)."""
    return all(_flat_name(part) for part in name.split('/'))


def _copy_path(snap_dir, name):
    """Where `snap-N/` keeps *name*'s copy: the same relative path under
    *snap_dir* (`snap-N/eu/t.yaml`), so a top-level file keeps the place it
    always had and the snapshots taken before hierarchical conf.d read as
    they are. No encoding: two files of the tree are two paths here too, and
    no name gets longer than the tree's own (#4726 review)."""
    return Path(snap_dir).joinpath(*name.split('/'))


def _copy_entries(names):
    """What `snap-N/` holds once *names*' copies are written, as `_left_in`
    names them (native separators): each copy and every directory above it."""
    held = set()
    for n in names:
        parts = n.split('/')
        for i in range(1, len(parts) + 1):
            held.add(os.path.join(*parts[:i]))
    return held


def _entry_problem(entry, n):
    """What is wrong with *entry*, the history's *n*-th (1-based), in the
    caller's language; None when it is what `snapshot` writes. Its id is
    *n*: `snapshot` numbers an entry len(history)+1 and keeps its copies in
    `snap-<id>/`, and `show`/`diff` take the first entry of an id."""
    if not isinstance(entry, dict):
        return _t("不是物件", "is not an object")
    for key, (ok, (zh, en)) in _ENTRY_FIELDS.items():
        if key not in entry:
            return _t(f"缺少 `{key}`", f"has no `{key}`")
        if not ok(entry[key]):
            return _t(f"的 `{key}` 不是{zh}", f"`{key}` is not {en}")
    if entry['id'] != n:
        return _t(f"的 `id` 是 {entry['id']}，應為 {n}（快照依序編號）",
                  f"`id` is {entry['id']}, not {n} (snapshots are numbered in order)")
    if not isinstance(entry.get('message', ''), str):
        return _t("的 `message` 不是字串", "`message` is not a string")
    names = set()
    for k, f in enumerate(entry['files']):
        where = _t(f"的 `files[{k}]`", f"`files[{k}]`")
        if not isinstance(f, dict):
            return _t(f"{where} 不是物件", f"{where} is not an object")
        for key, (ok, (zh, en)) in _FILE_FIELDS.items():
            if not ok(f.get(key)):
                return _t(f"{where}.{key} 不是{zh}", f"{where}.{key} is not {en}")
        if not _tree_path(f['name']):
            return _t(f"{where}.name {safe_label(repr(f['name']))} 不是相對於設定目錄的路徑",
                      f"{where}.name {safe_label(repr(f['name']))} is not a path relative to "
                      f"the config directory")
        if f['name'] in names:
            return _t(f"{where}.name {safe_label(repr(f['name']))} 重複",
                      f"{where}.name {safe_label(repr(f['name']))} is listed twice")
        names.add(f['name'])
    changes = entry.get('changes', [])
    if not isinstance(changes, list) or not all(
            isinstance(c, dict) and c.get('type') in _CHANGE_TYPES and isinstance(c.get('file'), str)
            for c in changes):
        return _t("的 `changes` 不是 {type: added|modified|removed, file} 的 list",
                  "`changes` is not a list of {type: added|modified|removed, file}")
    return None


def _snapshot_copy(config_dir, snap_id, f):
    """The text of *f* (an entry's `files[]` item) as snapshot *snap_id*
    kept it. `snapshot` writes the copies before the index (#4250), so an
    index naming a copy that is not there, or one whose hash is not the
    index's, is a history someone changed: refused, rc 2 (#4694, owner
    2026-12-11), naming the copy — never a diff with that part left out."""
    path = _copy_path(_history_path(config_dir) / f"snap-{snap_id}", f['name'])
    label = f"--config-dir {safe_label(str(path))}"
    if not os.path.lexists(path):
        raise CallerError(_t(
            f"{label}：快照 #{snap_id} 的副本不在（索引記有它）；快照歷史被改過。"
            f"從備份還原這份副本，或改比較副本都在的快照（`log` 列出全部）",
            f"{label}: snapshot #{snap_id}'s copy is not there (the index lists it); the "
            f"history was changed — restore the copy from a backup, or compare "
            f"snapshots whose copies are there (`log` lists them)"),
            "file_unreadable")
    raw = _lib_input.read_bytes(path, flag='--config-dir', lang=_LANG)
    try:
        text = _lib_input.decode_bytes(raw, fmt='text', name=str(path))
    except _lib_input.DocumentError as exc:
        raise CallerError(f"{label}: {safe_label(exc.detail(_LANG))}", "file_unreadable") from None
    if _sha256(text) != f['hash']:
        # Before #1363 `snapshot` hashed `read_text` (LF) and wrote the copy
        # with `write_text`, which on Windows puts CRLF on disk: that copy is
        # the index's once its CRLF is LF again — the text `diff` read then.
        lf = text.replace('\r\n', '\n')
        if lf != text and _sha256(lf) == f['hash']:
            return lf
        want = safe_label(f['hash'])
        raise CallerError(_t(
            f"{label}：內容與索引記的 hash {want} 不符；快照歷史被改過",
            f"{label}: its content does not match the index's hash {want}; the "
            f"history was changed"), "file_unreadable")
    return text


def _index_mode(path):
    """The mode the index keeps: the existing file's, or for a new one what
    a plain create gives (``0o666`` less the umask) — so a ``.da-history``
    shared through a group directory stays readable and writable by the
    group, as before #3982 (independent review: a forced ``0o600`` left the
    first user unable to read the index after a second one wrote it)."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        mask = os.umask(0)
        os.umask(mask)
        return 0o666 & ~mask


def _save_history(config_dir, history, copies=()):
    """Save history to disk — after *copies*, a snapshot's ``(path, text)``
    files, each judged writable with the index before the first is written
    (#4250): an index this run may not replace leaves no snap-N/ behind."""
    hdir = _history_dir(config_dir)
    history_file = hdir / 'history.json'
    # #3982 (owner 2026-11-18): the index this tool reads back on every run is
    # an artifact — replaced whole, so a failed write leaves the previous index
    # (an in-place write half way left a JSON every later run died on). Its
    # mode and owner are kept (`_index_mode`, read at its write; the shared
    # writer writes in place, with a WARN, where it cannot keep the owner or
    # the inode). `show` and `diff` read each copy back, so it is an artifact
    # too; a snapshot may hold sensitive config: 0o600. Its directory is made
    # at its first write (`make_dirs`).
    write_repo_artifacts(
        [(path, text, 0o600) for path, text in copies]
        + [(history_file, encode_json(history), _index_mode)],
        flag="--config-dir", make_dirs=True)


def _left_in(snap_dir, written):
    """Every path under *snap_dir* (relative, at any depth) that is not one of
    the names in *written* (#4072). *snap_dir* is a snapshot directory, not a
    conf.d: anything there that this snapshot does not write is a leftover,
    whatever its depth, so the whole directory is walked. A directory that
    cannot be listed raises its OSError: os.walk would skip it, and an
    unread directory is not one with nothing left in it."""
    if not os.path.isdir(snap_dir):
        return []
    left = []

    def _unread(err):
        raise err

    for top, dirs, names in os.walk(snap_dir, onerror=_unread):
        rel = os.path.relpath(top, snap_dir)
        for n in (*dirs, *names):
            p = n if rel == "." else os.path.join(rel, n)
            if p not in written:
                left.append(p)
    return sorted(left)


def cmd_snapshot(config_dir, message=None):
    """Take a configuration snapshot."""
    files = _scan_config_dir(config_dir)
    history = _load_history(config_dir)
    # Compute composite hash
    composite = _sha256('|'.join(f"{f['name']}:{f['hash']}" for f in files))

    # Detect changes from previous snapshot
    prev = history[-1] if history else None
    changes = []
    if prev:
        prev_files = {f['name']: f for f in prev['files']}
        curr_files = {f['name']: f for f in files}

        for name, curr in curr_files.items():
            if name not in prev_files:
                changes.append({'type': 'added', 'file': name})
            elif curr['hash'] != prev_files[name]['hash']:
                changes.append({'type': 'modified', 'file': name})
        for name in prev_files:
            if name not in curr_files:
                changes.append({'type': 'removed', 'file': name})

    # Skip if no changes
    if prev and prev['composite_hash'] == composite:
        print(_t('⊘ 配置未變更，跳過快照。', '⊘ No changes detected, snapshot skipped.'))
        return

    entry = {
        'id': len(history) + 1,
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'composite_hash': composite,
        'message': message or '',
        'file_count': len(files),
        'files': [{'name': f['name'], 'hash': f['hash'], 'size': f['size']} for f in files],
        'changes': changes,
    }

    # #3216: encoded before anything is written — a history.json holding a
    # value JSON cannot carry (NaN read back by json.loads) refuses the run
    # with no snap-N/ left behind and history.json as it was.
    encode_json([*history, entry])

    # Save snapshot content, then the index: one batch (`_save_history`).
    snap_dir = _history_path(config_dir) / f"snap-{entry['id']}"
    if os.path.lexists(snap_dir) and not os.path.isdir(snap_dir):
        # Named as the directory it is, as `ensure_dir` named it before the
        # batch made it (#4250); the batch would name the copy inside it.
        raise OutputWriteError(snap_dir, OSError(errno.EEXIST, os.strerror(errno.EEXIST)),
                               flag="--config-dir", action="create directory")
    try:
        stale = _left_in(snap_dir, _copy_entries(f['name'] for f in files))
    except OSError as err:
        # A snap-N/ that cannot be listed may hold leftovers; the write
        # needs only write and search permission, so it would go ahead.
        raise OutputWriteError(snap_dir, err, flag="--config-dir",
                               action="create directory", previous_kept=True) from err
    if stale:
        # #4072: the index has no entry with this id, so what is in snap-N/
        # was left by a snapshot that failed before its index was written.
        # A name this snapshot writes is replaced; one it does not would stay
        # beside this run's copies — a file the index says is not there.
        # Nothing is written.
        raise OutputWriteError(snap_dir, OSError(
            errno.EEXIST, f"holds {', '.join(safe_label(n) for n in stale)}, which "
                          f"this snapshot does not write (left by a snapshot that "
                          f"did not finish); move or remove the directory and "
                          f"take the snapshot again"),
            flag="--config-dir", action="create directory", previous_kept=True)
    history.append(entry)
    _save_history(config_dir, history,
                  [(_copy_path(snap_dir, f['name']), f['content']) for f in files])

    print(_t(f"✓ 快照 #{entry['id']} 已建立", f"✓ Snapshot #{entry['id']} created"))
    print(f"  {_t('時間', 'Time')}: {entry['timestamp']}")
    print(f"  {_t('檔案數', 'Files')}: {entry['file_count']}")
    print(f"  Hash: {composite}")
    if changes:
        print(f"  {_t('變更', 'Changes')}:")
        for c in changes:
            icon = {'added': '+', 'modified': '~', 'removed': '-'}.get(c['type'], '?')
            print(f"    [{icon}] {c['file']}")
    else:
        print(f"  {_t('初始快照', 'Initial snapshot')}")


def cmd_log(config_dir, limit=None):
    """Display snapshot history."""
    history = _load_history(config_dir)
    if not history:
        print(_t('尚無快照記錄。使用 snapshot 命令建立。',
                  'No snapshots yet. Use the snapshot command to create one.'))
        return

    entries = history[-limit:] if limit else history
    print(_t(f"配置歷史（共 {len(history)} 筆，顯示 {len(entries)} 筆）",
             f"Config history ({len(history)} total, showing {len(entries)})"))
    print()

    for entry in reversed(entries):
        ts = entry['timestamp'][:19].replace('T', ' ')
        changes_str = ''
        if entry.get('changes'):
            parts = []
            added = sum(1 for c in entry['changes'] if c['type'] == 'added')
            modified = sum(1 for c in entry['changes'] if c['type'] == 'modified')
            removed = sum(1 for c in entry['changes'] if c['type'] == 'removed')
            if added:
                parts.append(f"+{added}")
            if modified:
                parts.append(f"~{modified}")
            if removed:
                parts.append(f"-{removed}")
            changes_str = f" [{', '.join(parts)}]"
        else:
            changes_str = _t(' [初始]', ' [initial]')

        msg = f" — {entry['message']}" if entry.get('message') else ''
        print(f"  #{entry['id']:3d}  {ts}  {entry['composite_hash']}{changes_str}{msg}")
        print(f"        {entry['file_count']} {_t('個檔案', 'files')}")


def cmd_show(config_dir, snapshot_id):
    """Show details of a specific snapshot."""
    history = _load_history(config_dir)
    entry = next((e for e in history if e['id'] == snapshot_id), None)
    if not entry:
        print(_t(f"錯誤：快照 #{snapshot_id} 不存在", f"Error: snapshot #{snapshot_id} not found"),
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    ts = entry['timestamp'][:19].replace('T', ' ')
    print(f"{_t('快照', 'Snapshot')} #{entry['id']}")
    print(f"  {_t('時間', 'Time')}:        {ts}")
    print(f"  Hash:        {entry['composite_hash']}")
    if entry.get('message'):
        print(f"  {_t('訊息', 'Message')}:     {entry['message']}")
    print(f"  {_t('檔案數', 'Files')}:      {entry['file_count']}")
    print()

    print(f"  {_t('檔案清單', 'File list')}:")
    for f in entry['files']:
        print(f"    {f['name']:30s}  {f['hash']}  ({f['size']} bytes)")

    if entry.get('changes'):
        print()
        print(f"  {_t('變更', 'Changes')}:")
        for c in entry['changes']:
            icon = {'added': '+', 'modified': '~', 'removed': '-'}.get(c['type'], '?')
            print(f"    [{icon}] {c['file']}")


def cmd_diff(config_dir, id_a, id_b):
    """Show diff between two snapshots."""
    history = _load_history(config_dir)
    entry_a = next((e for e in history if e['id'] == id_a), None)
    entry_b = next((e for e in history if e['id'] == id_b), None)

    if not entry_a or not entry_b:
        missing = id_a if not entry_a else id_b
        print(_t(f"錯誤：快照 #{missing} 不存在", f"Error: snapshot #{missing} not found"),
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    files_a = {f['name']: f for f in entry_a['files']}
    files_b = {f['name']: f for f in entry_b['files']}
    all_names = sorted(set(files_a) | set(files_b))
    # #4694: every copy the diff shows is read and judged against the index
    # before anything is printed — a refused one never ends a half report.
    modified = {name: (_snapshot_copy(config_dir, id_a, files_a[name]).splitlines(),
                       _snapshot_copy(config_dir, id_b, files_b[name]).splitlines())
                for name in all_names
                if name in files_a and name in files_b
                and files_a[name]['hash'] != files_b[name]['hash']}

    print(_t(f"快照 #{id_a} vs #{id_b} 差異", f"Snapshot #{id_a} vs #{id_b} diff"))
    print()

    has_diff = False
    for name in all_names:
        if name not in files_b:
            print(f"  [-] {name} ({_t('已移除', 'removed')})")
            has_diff = True
        elif name not in files_a:
            print(f"  [+] {name} ({_t('新增', 'added')})")
            has_diff = True
        elif name in modified:
            print(f"  [~] {name} ({_t('已修改', 'modified')})")
            has_diff = True
            lines_a, lines_b = modified[name]
            # Simple line-by-line diff
            for i, (la, lb) in enumerate(zip(lines_a, lines_b)):
                if la != lb:
                    print(f"      L{i+1}: - {la}")
                    print(f"      L{i+1}: + {lb}")
            # Extra lines
            if len(lines_b) > len(lines_a):
                for i in range(len(lines_a), len(lines_b)):
                    print(f"      L{i+1}: + {lines_b[i]}")
            elif len(lines_a) > len(lines_b):
                for i in range(len(lines_b), len(lines_a)):
                    print(f"      L{i+1}: - {lines_a[i]}")

    if not has_diff:
        print(_t('  ⊘ 無差異', '  ⊘ No differences'))


def _judge_history(config_dir):
    """The one judgement of a read-only subcommand (``log`` / ``show`` /
    ``diff``, #3751): they read the snapshot history beside --config-dir
    (``<parent>/.da-history``), never --config-dir itself — so a conf.d
    deleted since its last snapshot still shows its history (a recovery
    path). Raises CallerError for:

    * ``''`` (#3406: never the current directory) and a --config-dir that
      is there but no usable directory;
    * a history that is there but no usable directory (a dangling link
      included — never read as "no history");
    * neither there: both named — it printed "no snapshots yet", rc 0, and
      created ``.da-history`` beside any path it was given.

    ⚠️ The history belongs to the parent, not to the name: a --config-dir
    that is not there (a typo of a sibling) reads the history beside it.
    That is said on stderr, both named, never in silence."""
    conf = classify_path(config_dir, "dir", lang=_LANG, flag="--config-dir")
    # A dangling link is "missing" to stat, yet something is there: never read
    # as a conf.d deleted since its snapshot (#3751 review).
    if conf is not None and (config_dir == "" or not conf.missing
                             or os.path.lexists(config_dir)):
        raise CallerError(conf.message, conf.reason if not conf.missing
                          else "dir_not_accessible")
    hdir = _history_path(config_dir)
    shown_conf, shown_hdir = safe_label(config_dir), safe_label(str(hdir))
    hist = classify_path(str(hdir), "dir", lang=_LANG)
    if hist is not None and (not hist.missing or os.path.lexists(hdir)):
        raise CallerError(_t(f"--config-dir {shown_conf}: 快照歷史 {hist.message}",
                             f"--config-dir {shown_conf}: snapshot history {hist.message}"),
                          hist.reason if not hist.missing else "dir_not_accessible")
    if conf is None:
        return
    if hist is not None:
        raise CallerError(_t(f"{conf.message}，且 {shown_hdir} 沒有快照歷史",
                             f"{conf.message}, and no snapshot history at {shown_hdir}"),
                          conf.reason)
    print(_t(f"警告：{conf.message}；讀取它旁邊的快照歷史 {shown_hdir}",
             f"WARN: {conf.message}; reading the snapshot history beside it, {shown_hdir}"),
          file=sys.stderr)


@exit_on_output_write_error
@_lib_parse_cache.exit_on_parse_tree_error  # #3206: the listing is da-guard's — rc 2, named
@_lib_parse_cache.session()  # #3751: the reader `declared_trees` judged is the one read
def main():
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=_t('Config Snapshot & History — 配置快照與歷史追蹤',
                       'Config Snapshot & History — track configuration changes over time'))
    # #3751: read by `snapshot` alone (declared: judged there, once); the
    # read-only subcommands read the history beside it (`_judge_history`).
    _lib_input.add_input(parser, '--config-dir', select=_lib_input.DA_GUARD_LISTS,
                         required=True, metavar='DIR',
                         help=_t('conf.d 根目錄，寫在子命令之前',
                                 'The conf.d root; goes before the subcommand'))
    sub = parser.add_subparsers(dest='action')

    # snapshot
    snap_parser = sub.add_parser('snapshot',
                                 help=_t('建立配置快照', 'Take a config snapshot'))
    snap_parser.add_argument('-m', '--message', default='', metavar='TEXT',
                             help=_t('這次快照的說明', 'A note for this snapshot'))

    # log
    log_parser = sub.add_parser('log',
                                help=_t('顯示快照歷史', 'Show snapshot history'))
    log_parser.add_argument('--limit', type=int, default=None, metavar='N',
                            help=_t('只列最近 N 筆（預設：全部）', 'List only the last N (default: all)'))

    # show
    show_parser = sub.add_parser('show',
                                 help=_t('顯示快照詳情', 'Show snapshot details'))
    show_parser.add_argument('id', type=int,
                             help=_t('快照編號，見 log', 'Snapshot number, see log'))

    # diff
    diff_parser = sub.add_parser('diff',
                                 help=_t('比較兩個快照', 'Diff between two snapshots'))
    diff_parser.add_argument('id_a', type=int, help=_t('較舊的快照編號', 'The older snapshot number'))
    diff_parser.add_argument('id_b', type=int, help=_t('較新的快照編號', 'The newer snapshot number'))

    args = parser.parse_args()

    if not args.action:
        parser.print_help()
        sys.exit(EXIT_CALLER_ERROR)

    try:
        if args.action == 'snapshot':
            [config_dir] = _lib_parse_cache.declared_trees(args, 'config_dir', lang=_LANG)
        else:
            config_dir = args.config_dir
            _judge_history(config_dir)
    except CallerError as e:
        print(_t(f"錯誤：目錄無法使用 {e}", f"Error: {e}"), file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    if args.action == 'snapshot':
        cmd_snapshot(config_dir, args.message)
    elif args.action == 'log':
        cmd_log(config_dir, args.limit)
    elif args.action == 'show':
        cmd_show(config_dir, args.id)
    elif args.action == 'diff':
        cmd_diff(config_dir, args.id_a, args.id_b)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
