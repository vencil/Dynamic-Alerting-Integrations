"""#4250: a tool that rewrites several tracked files must judge every one of
them before it writes the first. `check_repo_artifact` only refuses what is
no file (a FIFO, a directory, a standard stream); the write also fails on a
file this process may not write, or a new file in a directory it may not
create one in — and by then the earlier targets were rewritten.

`check_writable_artifact` adds those two, with the same `os.access(W_OK)`
the atomic write refuses on; `write_repo_artifacts` judges a whole batch
with it before the first write, and names what it already wrote when a
write still fails (a full disk: only the write sees it).

The unprivileged cases run as uid 65534 in a child (root passes every
`os.access`); the rest fake `os.access` so they run as anyone.
"""
from __future__ import annotations

import importlib
import os
import stat
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "scripts" / "tools"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(REPO / "scripts" / "dx"))

import _lib_output  # noqa: E402
from _lib_output import (  # noqa: E402
    OutputBatchStopped, OutputWriteError, check_writable_artifact, write_repo_artifacts,
)


def _deny_write(monkeypatch, *denied: Path) -> None:
    """`os.access(p, W_OK)` false for *denied* (as a non-root run would see a
    0444 file or a root-owned 0755 directory)."""
    real = os.access
    names = {os.path.realpath(p) for p in denied}

    def access(path, mode, *a, **k):
        if mode & os.W_OK and os.path.realpath(path) in names:
            return False
        return real(path, mode, *a, **k)
    monkeypatch.setattr(_lib_output.os, "access", access)


# --- check_writable_artifact ------------------------------------------------

def test_a_writable_file_and_a_new_file_in_a_writable_directory_pass(tmp_path):
    (tmp_path / "there.txt").write_text("x", encoding="utf-8")
    assert check_writable_artifact(tmp_path / "there.txt") == str(tmp_path / "there.txt")
    assert check_writable_artifact(tmp_path / "new.txt") == str(tmp_path / "new.txt")


def test_a_read_only_file_is_refused_by_name(tmp_path, monkeypatch):
    target = tmp_path / "ro.txt"
    target.write_text("x", encoding="utf-8")
    _deny_write(monkeypatch, target)
    with pytest.raises(OutputWriteError) as info:
        check_writable_artifact(target, flag="--out")
    assert info.value.path == str(target)
    assert "not writable" in str(info.value) and "--out" in str(info.value)


def test_a_new_file_in_a_directory_that_takes_none_is_refused(tmp_path, monkeypatch):
    """Critic on #4250: `os.access(W_OK)` cannot be asked of a file not there
    yet — its directory is what the write will need."""
    (tmp_path / "ro").mkdir()
    _deny_write(monkeypatch, tmp_path / "ro")
    with pytest.raises(OutputWriteError) as info:
        check_writable_artifact(tmp_path / "ro" / "new.txt")
    assert "takes no new file" in str(info.value)


def test_a_directory_still_to_be_made_is_judged_by_the_one_it_is_made_in(tmp_path, monkeypatch):
    """A tool that `ensure_dir`s before writing (`make_dirs`): the missing
    directories are not refused for being missing — the nearest existing one
    decides. Without `make_dirs` nothing makes them, so the write would fail
    (blind review): refused."""
    target = tmp_path / "a" / "b" / "new.txt"
    assert check_writable_artifact(target, make_dirs=True)
    with pytest.raises(OutputWriteError) as info:
        check_writable_artifact(target)
    assert "does not exist" in str(info.value)
    _deny_write(monkeypatch, tmp_path)
    with pytest.raises(OutputWriteError):
        check_writable_artifact(target, make_dirs=True)


def test_a_dangling_link_into_a_missing_directory_is_refused_even_with_make_dirs(tmp_path):
    """Blind review: `ensure_dir` makes the link's own directory, not the
    one it points into; the write would end in ENOENT."""
    from _platform_fs import symlink_or_skip
    link = tmp_path / "link.txt"
    symlink_or_skip(tmp_path / "nowhere" / "real.txt", link)
    with pytest.raises(OutputWriteError) as info:
        check_writable_artifact(link, make_dirs=True)
    assert info.value.path == str(link)


def test_a_writable_file_in_a_directory_that_takes_no_new_file_passes(tmp_path, monkeypatch):
    """Such a file is written in place on purpose (`_lib_atomic_write`): the
    directory only matters for a file that is not there."""
    target = tmp_path / "there.txt"
    target.write_text("x", encoding="utf-8")
    _deny_write(monkeypatch, tmp_path)
    assert check_writable_artifact(target)


# --- write_repo_artifacts ----------------------------------------------------

def test_a_read_only_later_target_leaves_the_earlier_ones_untouched(tmp_path, monkeypatch):
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text("OLD\n", encoding="utf-8")
    second.write_text("OLD\n", encoding="utf-8")
    _deny_write(monkeypatch, second)
    with pytest.raises(OutputWriteError) as info:
        write_repo_artifacts([(first, "NEW\n"), (second, "NEW\n")])
    assert not isinstance(info.value, OutputBatchStopped)
    assert info.value.path == str(second)
    assert first.read_text(encoding="utf-8") == "OLD\n"


def test_a_write_that_fails_after_the_check_names_what_it_already_wrote(tmp_path, monkeypatch):
    """What only the write meets (here a faked full disk on the second file):
    the first stays written — not rolled back — and the line says so."""
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    real = _lib_output.write_repo_artifact

    def full_on_second(path, content, **k):
        if os.fspath(path) == str(second):
            raise OutputWriteError(path, OSError(28, "No space left on device"))
        return real(path, content, **k)
    monkeypatch.setattr(_lib_output, "write_repo_artifact", full_on_second)
    with pytest.raises(OutputBatchStopped) as info:
        write_repo_artifacts([(first, "NEW\n"), (second, "NEW\n")])
    assert info.value.path == str(second) and info.value.errno == 28
    assert info.value.written == [str(first)]
    assert f"already written, not rolled back: {first}" in str(info.value)
    assert first.read_text(encoding="utf-8") == "NEW\n"


def test_a_full_disk_keeps_its_own_line_when_the_batch_stops(tmp_path, monkeypatch):
    """Blind review: the atomic write's OutputNoSpaceError says "free space
    and re-run"; the batch error is that line plus what was written — not a
    rebuilt "this is a bug" line."""
    import _lib_atomic_write
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    real = _lib_output.write_repo_artifact

    def full_on_second(path, content, **k):
        if os.fspath(path) == str(second):
            raise _lib_atomic_write.OutputNoSpaceError(
                path, OSError(28, "No space left on device"), flag=None, previous_kept=True)
        return real(path, content, **k)
    monkeypatch.setattr(_lib_output, "write_repo_artifact", full_on_second)
    with pytest.raises(OutputBatchStopped) as info:
        write_repo_artifacts([(first, "NEW\n"), (second, "NEW\n")])
    line = str(info.value)
    assert "free space and re-run" in line and "this is a bug" not in line, line
    assert line.endswith(f"already written, not rolled back: {first}"), line
    assert info.value.previous_kept is True
    assert isinstance(info.value.failed, _lib_atomic_write.OutputNoSpaceError)


def test_the_batch_returns_what_it_wrote(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "sub" / "b.sh"
    assert write_repo_artifacts([(a, "A\n"), (b, "B\n", 0o755)], make_dirs=True) == [str(a), str(b)]
    assert a.read_text(encoding="utf-8") == "A\n" and b.read_text(encoding="utf-8") == "B\n"


def test_the_batch_keeps_each_items_mode(tmp_path):
    """POSIX mode bits only (CodeRabbit on #4326): Windows `chmod` sets just
    the read-only flag."""
    from _platform_fs import require_posix_modes
    require_posix_modes()
    b = tmp_path / "b.sh"
    write_repo_artifacts([(b, "B\n", 0o755)])
    assert b.stat().st_mode & 0o777 == 0o755


def test_an_empty_path_in_the_batch_stops_it_before_the_first_write(tmp_path, monkeypatch):
    """CodeRabbit on #4326: `realpath("")` is the working directory, so an
    empty name passed as a new file there; the write then failed on it with
    the earlier target already rewritten."""
    monkeypatch.chdir(tmp_path)
    first = tmp_path / "first.txt"
    first.write_text("OLD\n", encoding="utf-8")
    with pytest.raises(OutputWriteError) as info:
        write_repo_artifacts([(first, "NEW\n"), ("", "NEW\n")])
    assert not isinstance(info.value, OutputBatchStopped)
    assert first.read_text(encoding="utf-8") == "OLD\n"


# --- the generators moved to the batch ---------------------------------------

def test_adr_index_renders_every_doc_before_it_writes_one(tmp_path, monkeypatch):
    """`generate_adr_index` used to check, read and write each doc in turn: a
    later doc without its sentinels left the earlier ones rewritten."""
    mod = importlib.import_module("generate_adr_index")
    good, bad = tmp_path / "good.md", tmp_path / "bad.md"
    good.write_text(f"x\n{mod.SENTINEL_START}\nold\n{mod.SENTINEL_END}\n", encoding="utf-8")
    bad.write_text("no sentinels here\n", encoding="utf-8")
    monkeypatch.setattr(mod, "DEFAULT_TARGETS", ((good, "adr/", "zh"), (bad, "adr/", "zh")))
    monkeypatch.setattr(mod, "discover_adrs", lambda adr_dir: [tmp_path / "0001.md"])
    monkeypatch.setattr(mod, "parse_adr", lambda p: None)
    monkeypatch.setattr(mod, "status_mismatches", lambda entries: [])
    monkeypatch.setattr(mod, "render_table", lambda entries, prefix="adr/", lang="zh": "NEW")
    monkeypatch.setattr(sys, "argv", ["generate_adr_index.py", "--write"])
    assert mod.main() == 2
    assert "old" in good.read_text(encoding="utf-8")


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0,
                    reason="needs root to run the child as another uid")
def test_tenant_id_json_with_a_read_only_second_copy_rewrites_neither():
    """The reproduction of #4250, unprivileged and for real: two stale copies,
    the second 0444. Before: rc 2 with the first rewritten."""
    if shutil.which("setpriv") is None:
        pytest.skip("needs setpriv")
    mod = importlib.import_module("gen_tenant_id_json")
    work = Path(tempfile.mkdtemp(dir="/var/tmp"))
    try:
        os.chmod(work, 0o755)
        tree = work / "repo"
        for rel in ("scripts/tools", "docs/schemas"):
            shutil.copytree(REPO / rel, tree / rel, ignore=shutil.ignore_patterns("__pycache__"))
        copies = [tree / rel for rel in mod.OUT_RELS]
        for path in copies:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('"stale"\n', encoding="utf-8")
        os.chmod(copies[0], 0o666)  # writable by the child, in place
        os.chmod(copies[1], 0o444)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}
        proc = subprocess.run(
            ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
             sys.executable, "-B", str(tree / "scripts/tools/dx/gen_tenant_id_json.py")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, env=env, cwd=work)
        assert proc.returncode == 2, (proc.stdout, proc.stderr)
        assert "not writable" in proc.stderr, proc.stderr
        assert [p.read_text(encoding="utf-8") for p in copies] == ['"stale"\n', '"stale"\n']
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- second batch: the generators that write only the files that change ------
#
# Each read every target and computed every text before writing, but wrote
# the changed ones one by one: a later one this process may not write was
# refused by the atomic write with the earlier ones already rewritten. They
# hand the changed files to `write_repo_artifacts` now.
#
# One driver per tool, in a child: two stale targets, the second refused — by
# a faked `os.access` (runs as anyone), and for real as uid 65534 on a 0444
# file (root only). The control run without a refusal proves the driver
# reaches the writes at all.

_ADR = """# ADR-042: t

### 9. s

1. p:
   - **1a** a.

## w

<!-- BEGIN GENERATED: adr-checks section=9 -->
(stale)
<!-- END GENERATED: adr-checks -->
"""

#: tool → (the target written first, the one written second, their stale
#: text, other files the run reads and leaves unchanged).
_BATCH2 = {
    "generate_byo_rulepack_table": ("docs/t.zh.md", "docs/t.en.md", "OLD\n", {}),
    "generate_rule_pack_stats": ("docs/t.zh.md", "docs/t.en.md", "OLD\n", {
        "docs/fragment.zh.md": "TABLE\n", "docs/fragment.en.md": "TABLE\n",
        "docs/design.zh.md": "D\n", "docs/design.en.md": "D\n"}),
    "validate_docs_versions": ("docs/t.zh.md", "docs/t.en.md", "bilingual-1%20pairs\n", {}),
    # `[0-9][0-9][0-9]-*.md`, sorted: the EN file is read (and written) first.
    "gen_adr_checks": ("docs/adr/042-t.en.md", "docs/adr/042-t.md", _ADR, {}),
}

_BATCH2_DRIVER = r'''
import os, sys
from pathlib import Path
tools, work, deny, tool, first, second = sys.argv[1:7]
tools, work = Path(tools), Path(work)
sys.path[:0] = [str(tools), str(tools / "dx"), str(tools / "lint")]
if deny:
    real = os.access
    def access(path, mode, *a, **k):
        if mode & os.W_OK and os.path.realpath(path) == os.path.realpath(deny):
            return False
        return real(path, mode, *a, **k)
    os.access = access
import importlib
from _lib_output import exit_on_output_write_error
mod = importlib.import_module(tool)
mod.REPO_ROOT = work
docs = work / "docs"
if tool == "generate_byo_rulepack_table":
    mod._doc_path = lambda lang: work / (first if lang == "zh" else second)
    mod.render_table = lambda lang: ""
    mod.replace_sentinel_block = lambda cur, table, doc: "NEW\n"
    sys.argv = [tool, "--generate", "--lang", "all"]
    run = mod.main
elif tool == "generate_rule_pack_stats":
    # The old code made INCLUDE_DIR (beside the copied tree) for the fragment.
    mod.INCLUDE_DIR = docs
    mod.gather_stats = lambda: {}
    mod.generate_markdown_table = lambda stats, lang="zh": "TABLE\n"
    mod._table_body = lambda table: table
    mod.render_design_table = lambda stats, lang="zh": ""
    mod._get_stats_file = lambda lang: docs / f"fragment.{lang}.md"
    mod._arch_doc = lambda lang: work / (first if lang == "zh" else second)
    mod._design_doc = lambda lang: docs / f"design.{lang}.md"
    mod._replace_arch_block = lambda cur, body, rel: "NEW\n"
    mod._replace_block = lambda cur, *a, **k: cur
    sys.argv = [tool, "--generate", "--lang", "all"]
    run = mod.main
elif tool == "validate_docs_versions":
    run = exit_on_output_write_error(lambda: mod._auto_fix(
        [mod.Issue("bilingual-count", "error", first, 1, "x"),
         mod.Issue("bilingual-count", "error", second, 1, "y")],
        96, {"pack_count": 16, "alert": 161}, quiet=True))
elif tool == "gen_adr_checks":
    mod._tracked = lambda root: []
    run = lambda: mod.main(["--write"])
try:
    rc = run()
except SystemExit as exc:
    rc = exc.code
sys.exit(rc if isinstance(rc, int) else 0)
'''


def _batch2_tree(work: Path, tool: str) -> "tuple[Path, Path, str]":
    first_rel, second_rel, stale, others = _BATCH2[tool]
    for rel, text in {first_rel: stale, second_rel: stale, **others}.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text, encoding="utf-8")
    return work / first_rel, work / second_rel, stale


def _batch2_run(tools: Path, work: Path, tool: str, deny: str = "",
                as_uid: "int | None" = None) -> subprocess.CompletedProcess:
    first_rel, second_rel = _BATCH2[tool][:2]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}
    cmd = [sys.executable, "-B", "-c", _BATCH2_DRIVER, str(tools), str(work), deny, tool,
           first_rel, second_rel]
    if as_uid is not None:
        cmd = ["setpriv", f"--reuid={as_uid}", f"--regid={as_uid}", "--clear-groups", *cmd]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, env=env, cwd=work)


@pytest.mark.parametrize("tool", sorted(_BATCH2))
def test_batch2_control_both_stale_targets_are_rewritten(tool, tmp_path):
    """Must fire: without a refusal the driver reaches the writes, so the
    refused runs below are not green for writing nothing anyway."""
    first, second, stale = _batch2_tree(tmp_path, tool)
    proc = _batch2_run(TOOLS, tmp_path, tool)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert first.read_text(encoding="utf-8") != stale, proc.stdout
    assert second.read_text(encoding="utf-8") != stale, proc.stdout


@pytest.mark.parametrize("tool", sorted(_BATCH2))
def test_batch2_a_refused_second_target_leaves_the_first_unwritten(tool, tmp_path):
    """`os.access(W_OK)` false for the second target (what uid 65534 sees on
    a 0444 file): rc 2 naming it, and the first is not rewritten. Before:
    rc 2 with the first already rewritten."""
    first, second, stale = _batch2_tree(tmp_path, tool)
    proc = _batch2_run(TOOLS, tmp_path, tool, deny=str(second))
    assert first.read_text(encoding="utf-8") == stale, (proc.stdout, proc.stderr)
    assert second.read_text(encoding="utf-8") == stale
    assert proc.returncode == 2, (proc.stdout, proc.stderr)
    assert "not writable" in proc.stderr and str(second) in proc.stderr, proc.stderr


@pytest.fixture(scope="module")
def unprivileged_tools():
    """A copy of scripts/tools that uid 65534 can read, under /var/tmp."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        pytest.skip("needs root to run the child as another uid")
    if shutil.which("setpriv") is None:
        pytest.skip("needs setpriv")
    base = Path(tempfile.mkdtemp(dir="/var/tmp"))
    try:
        os.chmod(base, 0o755)
        shutil.copytree(TOOLS, base / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        yield base / "tools"
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.parametrize("tool", sorted(_BATCH2))
def test_batch2_a_read_only_second_target_as_uid_65534_rewrites_neither(
        tool, unprivileged_tools):
    """For real: uid 65534 owns the directory and the first target; the
    second is root's, 0444."""
    work = Path(tempfile.mkdtemp(dir="/var/tmp"))
    try:
        first, second, stale = _batch2_tree(work, tool)
        for d in [work, *(p for p in work.rglob("*") if p.is_dir())]:
            os.chown(d, 65534, 65534)
            os.chmod(d, 0o755)
        for p in work.rglob("*"):
            if p.is_file() and p != second:
                os.chown(p, 65534, 65534)
                os.chmod(p, 0o644)
        os.chmod(second, 0o444)
        proc = _batch2_run(unprivileged_tools, work, tool, as_uid=65534)
        assert first.read_text(encoding="utf-8") == stale, (proc.stdout, proc.stderr)
        assert second.read_text(encoding="utf-8") == stale
        assert proc.returncode == 2, (proc.stdout, proc.stderr)
        assert "not writable" in proc.stderr and str(second) in proc.stderr, proc.stderr
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _two_names_of_one_doc(tmp_path: Path) -> "tuple[Path, Path]":
    from _platform_fs import symlink_or_skip
    real = tmp_path / "docs" / "doc.md"
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("OLD", encoding="utf-8")
    symlink_or_skip(real, tmp_path / "docs" / "doc.en.md")
    return real, tmp_path / "docs" / "doc.en.md"


def test_byo_two_names_of_one_doc_keep_both_languages_edits(tmp_path, monkeypatch):
    """Both languages read up front: keyed by name, each would edit its own
    copy of the text and the second write would drop the first's edit. One
    `(st_dev, st_ino)` is read once and edited in turn."""
    mod = importlib.import_module("generate_byo_rulepack_table")
    real, link = _two_names_of_one_doc(tmp_path)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "_doc_path", lambda lang: real if lang == "zh" else link)
    monkeypatch.setattr(mod, "render_table", lambda lang: f"[{lang}]")
    monkeypatch.setattr(mod, "replace_sentinel_block", lambda cur, table, doc: cur + table)
    monkeypatch.setattr(sys, "argv", ["x", "--generate", "--lang", "all"])
    assert mod.main() == 0
    assert real.read_text(encoding="utf-8") == "OLD[zh][en]"
    assert link.is_symlink()


def test_rule_pack_stats_two_names_of_one_doc_keep_both_languages_edits(tmp_path, monkeypatch):
    mod = importlib.import_module("generate_rule_pack_stats")
    real, link = _two_names_of_one_doc(tmp_path)
    for lang in ("zh", "en"):
        (tmp_path / "docs" / f"fragment.{lang}.md").write_text(f"[{lang}]", encoding="utf-8")
        (tmp_path / "docs" / f"design.{lang}.md").write_text("D", encoding="utf-8")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "gather_stats", lambda: {})
    monkeypatch.setattr(mod, "generate_markdown_table", lambda stats, lang="zh": f"[{lang}]")
    monkeypatch.setattr(mod, "_table_body", lambda table: table)
    monkeypatch.setattr(mod, "render_design_table", lambda stats, lang="zh": "")
    monkeypatch.setattr(mod, "_get_stats_file", lambda lang: tmp_path / "docs" / f"fragment.{lang}.md")
    monkeypatch.setattr(mod, "_arch_doc", lambda lang: real if lang == "zh" else link)
    monkeypatch.setattr(mod, "_design_doc", lambda lang: tmp_path / "docs" / f"design.{lang}.md")
    monkeypatch.setattr(mod, "_replace_arch_block", lambda cur, body, rel: cur + body)
    monkeypatch.setattr(mod, "_replace_block", lambda cur, *a, **k: cur)
    monkeypatch.setattr(sys, "argv", ["x", "--generate", "--lang", "all"])
    before = (tmp_path / "docs" / "fragment.zh.md").stat().st_ino
    assert mod.main() is None
    assert real.read_text(encoding="utf-8") == "OLD[zh][en]"
    # An unchanged fragment is no longer rewritten (#4250: only what changes).
    assert (tmp_path / "docs" / "fragment.zh.md").stat().st_ino == before


def test_rule_pack_stats_rewrites_a_fragment_that_differs_only_in_bytes_or_mode(tmp_path, monkeypatch):
    """Blind review (#4250): "unchanged" is judged on the file's BYTES and
    mode, not the newline-normalised text it reads as — a CRLF fragment and
    a 0600 one are rewritten (to LF, 0644), as every run did before this tool
    stopped rewriting unchanged files; an identical 0644 one is left alone."""
    mod = importlib.import_module("generate_rule_pack_stats")
    docs = tmp_path / "docs"
    docs.mkdir()
    frag = {lang: docs / f"fragment.{lang}.md" for lang in ("zh", "en")}
    frag["zh"].write_bytes(b"[zh]")
    os.chmod(frag["zh"], 0o600)
    frag["en"].write_bytes(b"[en]\r\n")
    os.chmod(frag["en"], 0o644)
    for lang in ("zh", "en"):
        (docs / f"arch.{lang}.md").write_text("A", encoding="utf-8")
        (docs / f"design.{lang}.md").write_text("D", encoding="utf-8")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "gather_stats", lambda: {})
    monkeypatch.setattr(mod, "generate_markdown_table", lambda stats, lang="zh": f"[{lang}]")
    monkeypatch.setattr(mod, "_table_body", lambda table: table)
    monkeypatch.setattr(mod, "render_design_table", lambda stats, lang="zh": "")
    monkeypatch.setattr(mod, "_get_stats_file", lambda lang: frag[lang])
    monkeypatch.setattr(mod, "_arch_doc", lambda lang: docs / f"arch.{lang}.md")
    monkeypatch.setattr(mod, "_design_doc", lambda lang: docs / f"design.{lang}.md")
    monkeypatch.setattr(mod, "_replace_arch_block", lambda cur, body, rel: cur)
    monkeypatch.setattr(mod, "_replace_block", lambda cur, *a, **k: cur)
    monkeypatch.setattr(sys, "argv", ["x", "--generate", "--lang", "all"])
    untouched = (docs / "arch.zh.md").stat().st_ino
    assert mod.main() is None
    assert frag["en"].read_bytes() == b"[en]"
    assert stat.S_IMODE(frag["zh"].stat().st_mode) == 0o644
    assert (docs / "arch.zh.md").stat().st_ino == untouched


# --- third batch: the generators that judged every target, but not writable --
#
# Each already ran `check_repo_artifact` over every target before the first
# write — so a FIFO, a directory or a standard stream stopped the run with
# nothing written — but that check does not ask whether this process may
# write the file. A read-only LAST target was refused by the atomic write
# with every earlier one already rewritten. They hand the batch to
# `write_repo_artifacts` now.
#
# One setup per tool, in process: its inputs stubbed (what to render, where
# the targets are), its real `main` and write path run. The targets are
# listed in the order the tool writes them; the refused runs deny the LAST
# one (a faked `os.access`, what a non-root run sees on a 0444 file) and
# check every target kept its bytes AND its inode (a replace keeps the bytes
# of an unchanged render, never the inode). The control run without a
# refusal proves the setup reaches the writes at all.

_STALE = b"OLD\n"


def _stale(*paths: Path) -> None:
    for p in paths:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(_STALE)


def _snap(paths) -> dict:
    """``{path: (bytes, inode)}``; ``None`` for a path not there."""
    out = {}
    for p in paths:
        try:
            out[p] = (p.read_bytes(), p.stat().st_ino)
        except FileNotFoundError:
            out[p] = None
    return out


def _rc(run) -> int:
    try:
        rc = run()
    except SystemExit as exc:
        rc = exc.code
    return 0 if rc is None else rc


def _b3_alert_reference(tmp_path, mp, request):
    mod = importlib.import_module("generate_alert_reference")
    zh, en = tmp_path / "ALERT-REFERENCE.md", tmp_path / "ALERT-REFERENCE.en.md"
    _stale(zh, en)
    mp.setattr(mod, "load_rule_packs", lambda d: {"p": []})
    mp.setattr(mod, "generate_markdown_zh", lambda alerts: "NEW zh\n")
    mp.setattr(mod, "generate_markdown_en", lambda alerts: "NEW en\n")
    mp.setattr(mod, "_reference_paths", lambda d: (str(zh), str(en)))
    mp.setattr(sys, "argv", ["generate_alert_reference.py", "--output-dir", str(tmp_path)])
    return mod.main, [zh, en]


_B3_PACK = """groups:
  - name: t-normalization
    rules:
      - record: tenant:x:rate
        expr: rate(x[5m])
  - name: t-alerts
    rules:
      - alert: XHigh
        expr: tenant:x:rate > 1
        labels:
          severity: warning
"""


def _b3_rulepack_configmaps(tmp_path, mp, request):
    request.getfixturevalue("da_read_env")
    mod = importlib.import_module("generate_rulepack_configmaps")
    (tmp_path / "rule-packs").mkdir()
    out = tmp_path / "k8s" / "03-monitoring"
    for name in ("alpha", "beta"):
        (tmp_path / "rule-packs" / f"rule-pack-{name}.yaml").write_text(_B3_PACK, encoding="utf-8")
    targets = [out / mod.target_name(name) for name in ("alpha", "beta")]
    _stale(*targets)
    mp.setattr(mod, "_repo_root", lambda: tmp_path)
    mp.setattr(sys, "argv", ["generate_rulepack_configmaps.py"])
    return mod.main, targets


_B3_CLAUSE = '          unless on(tenant)\n          (user_state_filter{filter="maintenance"} == 1)\n'


def _b3_rulepack_derived(tmp_path, mp, request):
    """Two real packs made stale by dropping one maintenance clause each;
    the rest of the copied tree is in step and is not written."""
    request.getfixturevalue("da_read_env")
    mod = importlib.import_module("generate_rulepack_derived")
    rp = tmp_path / "rule-packs"
    shutil.copytree(REPO / "rule-packs", rp, ignore=shutil.ignore_patterns("recipes", "exporters"))
    targets = [rp / "rule-pack-clickhouse.yaml", rp / "rule-pack-redis.yaml"]
    for p in targets:
        text = p.read_text(encoding="utf-8")
        assert _B3_CLAUSE in text, p
        p.write_text(text.replace(_B3_CLAUSE, "", 1), encoding="utf-8")
    return (lambda: mod.main(["--rule-packs-dir", str(rp)])), targets


def _b3_crd_schemas(tmp_path, mp, request):
    """One pinned source, offline: its schema, then the lock (written every
    run)."""
    mod = importlib.import_module("generate_crd_schemas")
    crd = tmp_path / "crd"
    crd.mkdir()
    (crd / "SOURCES.yaml").write_text(
        "sources:\n"
        "  - id: one\n    url: https://example.invalid/v1.0.0/one.yaml\n    ref: v1.0.0\n"
        "    kinds: [{group: a.example, kind: Alpha, version: v1}]\n", encoding="utf-8")
    doc = {"kind": "CustomResourceDefinition",
           "spec": {"group": "a.example", "names": {"kind": "Alpha"},
                    "versions": [{"name": "v1", "schema": {"openAPIV3Schema": {
                        "type": "object", "description": "Alpha schema"}}}]}}
    schema, lock = crd / "a.example" / "Alpha_v1.json", crd / "GENERATED.json"
    _stale(schema)
    lock.write_bytes(b'{"sources": {}}\n')
    mp.setattr(mod, "REPO_ROOT", tmp_path)
    mp.setattr(mod, "CRD_DIR", crd)
    mp.setattr(mod, "SOURCES", crd / "SOURCES.yaml")
    mp.setattr(mod, "LOCK", lock)
    mp.setattr(mod, "_fetch", lambda url: url.rsplit("/", 1)[1].encode())
    mp.setattr(mod, "_load_crd_docs", lambda text: [doc])
    mp.setattr(sys, "argv", ["generate_crd_schemas.py"])
    return mod.main, [schema, lock]


def _b3_platform_data(tmp_path, mp, request):
    """The real build; only the two outputs are moved. The data file is read
    for its `charts` block, so its stale copy is the committed one plus a
    key the build does not write."""
    import json
    mod = importlib.import_module("generate_platform_data")
    out, fallback = tmp_path / "platform-data.json", tmp_path / "data" / "fallback.json"
    _stale(fallback)
    committed = json.loads(mod.OUTPUT_PATH.read_text(encoding="utf-8"))
    out.write_text(json.dumps({**committed, "stale": True}) + "\n", encoding="utf-8")
    mp.setattr(mod, "OUTPUT_PATH", out)
    mp.setattr(mod, "FALLBACK_PATH", fallback)
    mp.setattr(sys, "argv", ["generate_platform_data.py"])
    return mod.main, [out, fallback]


def _b3_sync_schema(tmp_path, mp, request):
    mod = importlib.import_module("sync_schema")
    a, b = tmp_path / "a.py", tmp_path / "b.go"
    _stale(a, b)
    mp.setattr(mod, "load_registry", lambda path: {})
    mp.setattr(mod, "derive", lambda reg: {})
    mp.setattr(mod, "targets", lambda root, d: [(str(a), lambda t: "NEW a\n"),
                                                (str(b), lambda t: "NEW b\n")])
    return (lambda: mod.main(["--update", "--root", str(tmp_path)])), [a, b]


def _b3_recipe_contract(tmp_path, mp, request):
    """Through sync_schema's `write_targets`, with `make_parents`: the first
    copy is a whole-file one not there yet, in a directory not there yet —
    the refused run must not have made the directory either."""
    mod = importlib.import_module("gen_recipe_contract")
    a, b = tmp_path / "portal" / "data" / "a.json", tmp_path / "b.md"
    _stale(b)
    mp.setattr(mod, "load", lambda root: (None, None))
    mp.setattr(mod, "WHOLE_FILE_TARGETS", frozenset({str(a)}))
    mp.setattr(mod, "targets", lambda root, c, grammar: [(str(a), lambda t: "NEW a\n"),
                                                         (str(b), lambda t: "NEW b\n")])
    return (lambda: mod.main(["--update", "--root", str(tmp_path)])), [a, b]


def _b3_tool_registry(tmp_path, mp, request):
    mod = importlib.import_module("sync_tool_registry")
    reg = tmp_path / "tool-registry.yaml"
    reg.write_text("tools: []\n", encoding="utf-8")
    loader, hub = tmp_path / "jsx-loader.html", tmp_path / "index.html"
    _stale(loader, hub)

    def meta(tools, dry_run, verbose, pending):
        pending.append((loader, "NEW loader\n", ["[flow_map] Updated"]))
        return True

    def cards(tools, dry_run, verbose, pending):
        pending.append((hub, "NEW hub\n", ["[hub] Applied"]))
        return True
    mp.setattr(mod, "REGISTRY_PATH", reg)
    mp.setattr(mod, "parse_registry", lambda path: [])
    mp.setattr(mod, "sync_tool_meta", meta)
    mp.setattr(mod, "sync_hub_cards", cards)
    mp.setattr(sys, "argv", ["sync_tool_registry.py"])
    return mod.main, [loader, hub]


def _b3_agent_adapters(tmp_path, mp, request):
    """A generated tree, then the role and the skill's description edited in
    the SSOT: the role adapter, the skill adapter and the AGENTS.md index all
    change (written in that order: sorted)."""
    mod = importlib.import_module("gen_agent_adapters")
    skill = tmp_path / mod.SSOT_SKILLS / "alpha" / "SKILL.md"
    role = tmp_path / mod.SSOT_ROLES / "r.md"
    skill.parent.mkdir(parents=True)
    role.parent.mkdir(parents=True)
    skill.write_bytes(b"---\nname: alpha\ndescription: does alpha\n---\nbody\n")
    role.write_bytes(b"---\nname: r\n---\nrole\n")
    (tmp_path / mod.OUT_ENTRY).write_text(
        f"# Head\n\n{mod.INDEX_BEGIN}\nstale\n{mod.INDEX_END}\n\ntail\n", encoding="utf-8")
    mp.setattr(mod, "REPO_ROOT", str(tmp_path))
    assert _rc(lambda: mod.main(["--generate"])) == 0
    skill.write_bytes(b"---\nname: alpha\ndescription: does alpha, edited\n---\nbody\n")
    role.write_bytes(b"---\nname: r\n---\nrole, edited\n")
    targets = [tmp_path / mod.OUT_ROLES / "r.md", tmp_path / mod.OUT_SKILLS / "alpha" / "SKILL.md",
               tmp_path / mod.OUT_ENTRY]
    rels = [p.relative_to(tmp_path).as_posix() for p in targets]
    assert sorted(mod.planned_outputs()) == rels  # the order they are written in
    return (lambda: mod.main(["--generate"])), targets


def _b3_scaffold_lint(tmp_path, mp, request):
    """`--force` over an existing script and test, and a hook entry inserted
    into the config: three writes, the config last."""
    mod = importlib.import_module("scaffold_lint")
    root = tmp_path / "fake_project"
    lint_dir, test_dir = root / "scripts" / "tools" / "lint", root / "tests" / "lint"
    script, test = lint_dir / "check_dummy.py", test_dir / "test_check_dummy.py"
    _stale(script, test)
    config = root / ".pre-commit-config.yaml"
    config.write_text("repos:\n  - repo: local\n    hooks:\n      - id: a\n\n", encoding="utf-8")
    mp.setattr(mod, "PROJECT_ROOT", root)
    mp.setattr(mod, "LINT_DIR", lint_dir)
    mp.setattr(mod, "TESTS_DIR", test_dir)
    mp.setattr(mod, "PRECOMMIT_CONFIG", config)
    return (lambda: mod.main(["--name", "dummy", "--kind", "text", "--description", "d",
                              "--force"])), [script, test, config]


_BATCH3 = {
    "generate_alert_reference": _b3_alert_reference,
    "generate_rulepack_configmaps": _b3_rulepack_configmaps,
    "generate_rulepack_derived": _b3_rulepack_derived,
    "generate_crd_schemas": _b3_crd_schemas,
    "generate_platform_data": _b3_platform_data,
    "sync_schema": _b3_sync_schema,
    "gen_recipe_contract": _b3_recipe_contract,
    "sync_tool_registry": _b3_tool_registry,
    "gen_agent_adapters": _b3_agent_adapters,
    "scaffold_lint": _b3_scaffold_lint,
}


@pytest.mark.parametrize("tool", sorted(_BATCH3))
def test_batch3_control_every_target_is_written(tool, tmp_path, monkeypatch, request, capsys):
    """Must fire: without a refusal every target is rewritten, so the
    refused runs below are not green for writing nothing anyway."""
    run, targets = _BATCH3[tool](tmp_path, monkeypatch, request)
    before = _snap(targets)
    rc = _rc(run)
    err = capsys.readouterr().err
    assert rc == 0, err
    after = _snap(targets)
    for p in targets:
        assert after[p] is not None and after[p][0] != (before[p] or (None,))[0], (p, err)


@pytest.mark.parametrize("tool", sorted(_BATCH3))
def test_batch3_a_read_only_last_target_leaves_every_target_untouched(
        tool, tmp_path, monkeypatch, request, capsys):
    """`os.access(W_OK)` false for the last target the tool writes: rc 2
    naming it, and every target — the earlier ones included — keeps its
    bytes and its inode (and one not there stays absent). Before: rc 2 with
    the earlier ones already rewritten."""
    run, targets = _BATCH3[tool](tmp_path, monkeypatch, request)
    before = _snap(targets)
    capsys.readouterr()
    _deny_write(monkeypatch, targets[-1])
    rc = _rc(run)
    err = capsys.readouterr().err
    assert _snap(targets) == before, err
    for p in targets:
        if before[p] is None:
            assert not p.parent.exists(), f"{p.parent} was made before the refusal"
    assert rc == 2, err
    assert "not writable" in err and str(targets[-1]) in err, err


# --- #4250 batch 4 ------------------------------------------------------------
#
# Same shape as batch 3; a setup may return a third element, ``(deny, words)``:
# the path whose `os.access(W_OK)` is false and the words the refusal names —
# for a last target not there yet, its directory ("takes no new file").
# workflow_path_filter's pair is in tests/ops/test_workflow_path_filter.py
# (`-k batch4`): its tree is a real atime measurement that file sets up.

sys.path.append(str(REPO / "scripts" / "ops"))

_GO_TEST = "package z\n\nimport \"testing\"\n\nfunc TestZ(t *testing.T) {\n}\n"


def _b4_go_tool(module: str, text: str):
    def setup(tmp_path, mp, request):
        importlib.import_module(module)
        mod = sys.modules[module]
        targets = [tmp_path / "a_test.go", tmp_path / "b_test.go"]
        for p in targets:
            p.write_text(text, encoding="utf-8")
        mp.setattr(sys, "argv", [f"{module}.py", *map(str, targets)])
        return mod.main, targets
    return setup


def _b4_exporter_presence(tmp_path, mp, request):
    mod = importlib.import_module("_lib_exporter_presence")
    targets = [tmp_path / "a.yaml", tmp_path / "b.yaml"]
    _stale(*targets)
    mp.setattr(mod, "alert_exprs", lambda: {("a.yaml", "A"): "x", ("b.yaml", "B"): "y"})
    mp.setattr(mod, "rewrite", lambda text, alert, expr: f"NEW {alert}\n")
    return (lambda: mod.main(["--root", str(tmp_path), "--write"])), targets


def _b4_bump_docs_rules(tmp_path, mp, request):
    """`apply_rules` through `_Staged.commit`: two files, one rule each."""
    import _lib_output as lo
    mod = importlib.import_module("bump_docs")
    targets = [tmp_path / "a.md", tmp_path / "b.md"]
    for p in targets:
        p.write_text("ghcr.io/vencil/da-tools:0.1.0\n", encoding="utf-8")
    mp.setattr(mod, "REPO_ROOT", tmp_path)
    rules = [{"file": p.name, "desc": p.name,
              "pattern": r"ghcr\.io/vencil/da-tools:[0-9]+\.[0-9]+\.[0-9]+",
              "replacement": lambda v: f"ghcr.io/vencil/da-tools:{v}"} for p in targets]
    return lo.exit_on_output_write_error(
        lambda: mod.apply_rules(rules, "0.2.0", check_only=False) and 0), targets


def _b4_bump_docs_changelog(tmp_path, mp, request):
    """`_init_changelog_entry(lang="all")`: CHANGELOG.md changed, then
    CHANGELOG.en.md created — refused by its directory."""
    import _lib_output as lo
    mod = importlib.import_module("bump_docs")
    zh, en = tmp_path / "CHANGELOG.md", tmp_path / "CHANGELOG.en.md"
    zh.write_text("# CL\n\n## [v1.0.0]\n", encoding="utf-8")
    mp.setattr(mod, "REPO_ROOT", tmp_path)
    return (lo.exit_on_output_write_error(
        lambda: mod._init_changelog_entry("2.0.0", lang="all")), [zh, en],
        (tmp_path, "takes no new file"))


def _b4_bump_playbook_versions(tmp_path, mp, request):
    mod = importlib.import_module("bump_playbook_versions")
    targets = [tmp_path / rel for rel in mod.PLAYBOOK_PATHS]
    for p in targets:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("---\nverified-at-version: v2.7.0\n---\n# p\n", encoding="utf-8")
    mp.setattr(mod, "find_repo_root", lambda: tmp_path)
    mp.setattr(sys, "argv", ["bump_playbook_versions.py", "--to", "v2.8.0"])
    return mod.main, targets


def _b4_renovate_fixup(tmp_path, mp, request):
    """Step 3's two compose files; go / make and the other steps stubbed."""
    mod = importlib.import_module("renovate_fixup")
    fed, tl = tmp_path / mod.FEDERATION_COMPOSE, tmp_path / mod.TRY_LOCAL_COMPOSE
    _stale(fed, tl)
    mp.setattr(mod, "_repo_root", lambda: tmp_path)
    mp.setattr(mod.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    mp.setattr(mod, "_run", lambda cmd, cwd, timeout: None)
    mp.setattr(mod, "deployed_tags", lambda repo: {})
    mp.setattr(mod, "fix_proxy_library", lambda repo, deployed, dry_run: None)
    mp.setattr(mod, "fix_federation_compose", lambda repo, deployed, dry_run: (fed, "NEW fed\n"))
    mp.setattr(mod, "fix_trylocal_compose", lambda repo, dry_run: (tl, "NEW try\n"))
    mp.setattr(mod, "fix_image_mirror", lambda repo, dry_run: None)
    mp.setattr(sys, "argv", ["renovate_fixup.py"])
    return mod.main, [fed, tl]


def _b4_fix_file_hygiene(tmp_path, mp, request):
    mod = importlib.import_module("fix_file_hygiene")
    targets = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for p in targets:
        p.write_bytes(b"x")
    mp.setattr(sys, "argv", ["fix_file_hygiene.py", *map(str, targets)])
    return (lambda: 0 if mod.main() == 1 else 9), targets  # 1: "had issues, fixed"


def _b4_check_head_blob_hygiene(tmp_path, mp, request):
    mod = importlib.import_module("check_head_blob_hygiene")
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                       env=env, timeout=60)
    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    git("config", "commit.gpgsign", "false")
    targets = [repo / "a.txt", repo / "b.txt"]
    for p in targets:
        p.write_bytes(b"bad\x00byte\n")
    git("add", ".")
    git("commit", "-q", "-m", "damaged")
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        mp.delenv(name)
    mp.setattr(mod, "PROJECT_ROOT", repo)
    mp.setattr(sys, "argv", ["check_head_blob_hygiene.py", "--fix"])
    return mod.main, targets


def _b4_init_project(tmp_path, mp, request):
    """A first run, then `--force` over it: every file is rewritten,
    `.da-init.yaml` last. conf.d goes first, as da-guard's batch, which
    leaves a file already right as it is — so each conf.d file gets an
    edit (`--force` overwrites an edited file of init's)."""
    request.getfixturevalue("da_guard_env")
    mod = importlib.import_module("init_project")
    out = tmp_path / "out"
    argv = ["init_project.py", "--ci", "github", "--tenants", "tenant-x",
            "--non-interactive", "-o", str(out)]
    mp.setenv("DA_LANG", "en")
    mp.setattr(sys, "argv", argv)
    assert _rc(mod.main) == 0
    marker = out / ".da-init.yaml"
    files = sorted(p for p in out.rglob("*") if p.is_file() and p != marker)
    confd = [p for p in files if p.parent.name == "conf.d"]
    assert confd, files
    for p in confd:
        p.write_text(p.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    mp.setattr(sys, "argv", [*argv, "--force"])
    return mod.main, [*files, marker]


_BATCH4 = {
    "add_t_parallel": _b4_go_tool("add_t_parallel", _GO_TEST),
    "route_metrics_through_field": _b4_go_tool("route_metrics_through_field",
                                               "package z\n\nfunc f() { IncParseFailure() }\n"),
    "use_get_metrics": _b4_go_tool("use_get_metrics", "package z\n\nvar x = m.metrics\n"),
    "_lib_exporter_presence": _b4_exporter_presence,
    "bump_docs_rules": _b4_bump_docs_rules,
    "bump_docs_changelog": _b4_bump_docs_changelog,
    "bump_playbook_versions": _b4_bump_playbook_versions,
    "renovate_fixup": _b4_renovate_fixup,
    "fix_file_hygiene": _b4_fix_file_hygiene,
    "check_head_blob_hygiene": _b4_check_head_blob_hygiene,
    "init_project": _b4_init_project,
}


def _b4_setup(tool, tmp_path, monkeypatch, request):
    got = _BATCH4[tool](tmp_path, monkeypatch, request)
    run, targets = got[0], got[1]
    deny, words = got[2] if len(got) > 2 else (targets[-1], "not writable")
    return run, targets, deny, words


@pytest.mark.parametrize("tool", sorted(_BATCH4))
def test_batch4_control_every_target_is_written(tool, tmp_path, monkeypatch, request, capsys):
    """Must fire: without a refusal every target is rewritten — new bytes or,
    where the rewrite renders the same bytes (init's `--force`), a new inode
    (the atomic replace) — so the refused runs are not green for writing
    nothing anyway."""
    run, targets, _deny, _words = _b4_setup(tool, tmp_path, monkeypatch, request)
    before = _snap(targets)
    rc = _rc(run)
    err = capsys.readouterr().err
    assert rc == 0, err
    after = _snap(targets)
    for p in targets:
        assert after[p] is not None and after[p] != before[p], (p, err)


@pytest.mark.parametrize("tool", sorted(_BATCH4))
def test_batch4_a_read_only_last_target_leaves_every_target_untouched(
        tool, tmp_path, monkeypatch, request, capsys):
    """`os.access(W_OK)` false for the last target the tool writes (or the
    directory a new one goes in): rc 2 naming it, every target keeps its
    bytes and inode, and one not there stays absent. Before: rc 2 (or 0)
    with the earlier ones already rewritten."""
    run, targets, deny, words = _b4_setup(tool, tmp_path, monkeypatch, request)
    before = _snap(targets)
    capsys.readouterr()
    _deny_write(monkeypatch, deny)
    rc = _rc(run)
    err = capsys.readouterr().err
    assert _snap(targets) == before, err
    assert rc == 2, err
    assert words in err and str(targets[-1]) in err, err
