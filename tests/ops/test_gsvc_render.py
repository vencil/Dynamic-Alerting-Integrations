"""#4570：產生器容器在放行的寫入上回傳 conf.d 的切片（`render: true`）。

- 切片與同一份 base＋writes 在本機直接跑 `da-guard confd-split --config-dir …
  --render-config …` 的輸出逐位元組相同，路徑相對 `--repo`，依路徑排序。
- render 設定檔從 base commit 的 git 物件讀，不讀工作樹，也不讀別的 commit。
- 沒要求 render（`render: false` 或沒帶）時 `rendered` 為 null，也不跑 confd-split。
- base 沒有 render 設定檔、或 conf.d 就是 repo 根時 `rendered` 為 null。
- render 設定檔壞掉 ⇒ `rejected`／`render_config`；樹出不了貨（單檔超過
  512 KiB）⇒ `rejected`／`unshippable`；兩者的細節只進服務的 log。
- 切片跟著 writes 變，前後兩筆請求不串味（切片不快取：每次都切自己判定的樹）。

Tenant ids are fixture names (CLAUDE.md #9).
"""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _gsvc_harness as h  # noqa: E402
from _platform_fs import symlink_or_skip  # noqa: E402

import _gsvc_child as child  # noqa: E402
import _gsvc_proto as proto  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="fork + pidfd + /proc: Linux only")

DEFAULTS = "defaults:\n  mysql_connections: 80\n"
T_A = "tenants:\n  t-a:\n    mysql_connections: \"50\"\n"
T_B = "tenants:\n  t-b:\n    mysql_connections: \"60\"\n"
RENDER = "namespace: monitoring\nname: shard-base\n"
BASE_FILES = {"_defaults.yaml": DEFAULTS, "t-a.yaml": T_A, "t-b.yaml": T_B}

from _init_deploy import _gen_gitattributes  # noqa: E402
from _init_layout import _RENDER_CONFIG_REL  # noqa: E402

#: #4570: the .gitattributes `da-tools init --deploy kustomize` writes beside
#: conf.d — what a base commit needs for the service to render it.
PINNED = _gen_gitattributes()


def _commit(repo: Path, files: dict, render: "str | None", *, symlink: bool = False,
            attributes: "str | None" = PINNED) -> str:
    """conf.d/ ← *files*, the render config beside it ← *render* (None: no
    such file; *symlink*: a symlink to a file holding it), the .gitattributes
    beside them ← *attributes* (None: no such file); commit."""
    cfg = repo / proto.RENDER_CONFIG_FILE
    target = repo / "render-target.yaml"
    ga = repo / ".gitattributes"
    for p in (cfg, target, ga):
        if p.is_symlink() or p.exists():
            p.unlink()
    if attributes is not None:
        ga.write_text(attributes, encoding="utf-8")
    if render is not None:
        if symlink:
            target.write_text(render, encoding="utf-8")
            symlink_or_skip(target.name, cfg)
        else:
            cfg.write_text(render, encoding="utf-8")
    return h.commit_tree(repo, files)


def _real_da_guard() -> str:
    exe = os.environ.get("DA_GUARD_BINARY", "").strip()
    assert exe, "DA_GUARD_BINARY is not set (tests/conftest.py sets it)"
    return exe


def _local_split(tmp: Path, files: dict, render: str) -> "tuple[str, list[tuple[str, bytes]]]":
    """``(out_dir, [(path, bytes)])``: da-guard confd-split run here, as the
    repository's hook runs it, on conf.d/ ← *files* beside a render config
    ← *render*; paths relative to the repository root, sorted."""
    root = tmp
    h.write_tree(root / "conf.d", files)
    (root / proto.RENDER_CONFIG_FILE).write_text(render, encoding="utf-8")
    exe = _real_da_guard()
    cfg = str(root / proto.RENDER_CONFIG_FILE)
    out = subprocess.run([exe, "confd-split", "--render-config", cfg, "--print", "out_dir"],
                         capture_output=True, check=True, timeout=120).stdout.decode().strip()
    subprocess.run([exe, "confd-split", "--config-dir", str(root / "conf.d"), "--render-config", cfg],
                   capture_output=True, check=True, timeout=120)
    got = []
    for dirpath, _dirs, names in os.walk(out):
        for name in names:
            p = Path(dirpath) / name
            got.append((p.relative_to(root).as_posix(), p.read_bytes()))
    return Path(out).relative_to(root).as_posix(), sorted(got)


def _files(doc: dict) -> "list[tuple[str, bytes]]":
    rendered = doc["rendered"]
    assert rendered is not None, doc
    out = []
    for f in rendered["files"]:
        data = base64.b64decode(f["content_b64"])
        assert f["sha256"] == hashlib.sha256(data).hexdigest(), f["path"]
        out.append((f["path"], data))
    return out


def _splits(log: Path) -> int:
    """confd-split runs the logging da-guard has seen."""
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines()
               if line.startswith("confd-split "))


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("gsvc-render")
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    log = tmp / "da-guard.log"
    # The service's da-guard: the session's, behind a line of its argv — what
    # tells a render that ran confd-split from one that did not.
    h.stub(bin_dir, "da-guard", f'#!/bin/sh\necho "$*" >> "{log}"\nexec "{_real_da_guard()}" "$@"\n')
    repo = h.init_repo(tmp / "repo")
    base = _commit(repo, BASE_FILES, RENDER)
    svc = h.Service(tmp / "svc", repo, bin_dir=bin_dir)
    yield {"tmp": tmp, "bin": bin_dir, "repo": repo, "base": base, "svc": svc, "log": log}
    svc.stop()


def _write(path: str, text: str) -> dict:
    return {"path": path, "content_b64": h.b64(text)}


# 1
def test_the_split_is_the_one_da_guard_writes_for_the_same_tree(world, tmp_path):
    t_a = "tenants:\n  t-a:\n    mysql_connections: \"55\"\n"
    status, doc = world["svc"].validate(world["base"], [_write("t-a.yaml", t_a)], render=True)
    assert status == 200 and doc["result"] == "pass", doc
    out_dir, want = _local_split(tmp_path, {**BASE_FILES, "t-a.yaml": t_a}, RENDER)
    got = _files(doc)
    assert got == want  # byte for byte, every file, in path order
    assert len(want) >= 2, want  # the manifest and the values fragment, at least
    assert [p for p, _ in got] == sorted(p for p, _ in got)
    assert doc["rendered"]["render_config"] == proto.RENDER_CONFIG_FILE
    assert doc["rendered"]["out_dir"] == out_dir
    assert all(p.startswith(out_dir + "/") for p, _ in got)
    assert b"shard-base" in dict(got)[next(p for p, _ in got if p.endswith("values.yaml"))]


# 2
@pytest.mark.parametrize("render", [False, None], ids=["false", "absent"])
def test_no_render_asked_is_null_and_runs_no_split(world, render):
    before = _splits(world["log"])
    status, doc = world["svc"].validate(world["base"], [_write("t-b.yaml", T_B + "# x\n")], render=render)
    assert status == 200 and doc["result"] == "pass", doc
    assert doc["rendered"] is None
    assert _splits(world["log"]) == before
    status, doc = world["svc"].validate(world["base"], [_write("t-b.yaml", T_B + "# y\n")], render=True)
    assert status == 200 and doc["rendered"] is not None, doc
    assert _splits(world["log"]) == before + 2  # --print out_dir, then the split


# 3
def test_a_base_without_a_render_config_is_null(world):
    base = _commit(world["repo"], BASE_FILES, None)
    try:
        status, doc = world["svc"].validate(base, [_write("t-a.yaml", T_A + "# z\n")], render=True)
        assert status == 200 and doc["result"] == "pass", doc
        assert doc["rendered"] is None
    finally:
        _commit(world["repo"], BASE_FILES, RENDER)


# 4
@pytest.mark.parametrize("render,symlink", [
    (RENDER + "out_dir: elsewhere\n", False),   # a key it does not have
    (RENDER + "extra: 1\n", False),
    ("namespace: Not_A_Namespace\nname: shard-base\n", False),
    (RENDER, True),                             # no regular file
], ids=["out_dir-key", "extra-key", "bad-namespace", "symlink"])
def test_a_render_config_da_guard_refuses_is_rejected(world, render, symlink):
    base = _commit(world["repo"], BASE_FILES, render, symlink=symlink)
    try:
        status, doc = world["svc"].validate(base, [_write("t-a.yaml", T_A + "# r\n")], render=True)
        assert status == 200, doc
        assert (doc["result"], doc["reason"], doc["rendered"]) == ("rejected", "render_config", None), doc
        # the same write without render passes: the refusal is the render's
        status, doc = world["svc"].validate(base, [_write("t-a.yaml", T_A + "# r\n")])
        assert doc["result"] == "pass", doc
    finally:
        _commit(world["repo"], BASE_FILES, RENDER)
    m = world["svc"].metrics()
    assert m['da_generator_rejections_total{reason="render_config"}'] >= 1


# 5
def test_a_tree_that_cannot_ship_is_unshippable(world):
    big = "# " + "x" * (600 * 1024) + "\n" + "tenants:\n  t-c:\n    mysql_connections: \"5\"\n"
    status, doc = world["svc"].validate(world["base"], [_write("t-c.yaml", big)], render=True)
    assert status == 200, doc
    assert (doc["result"], doc.get("reason")) == ("rejected", "unshippable"), doc
    assert doc["rendered"] is None
    log = (world["tmp"] / "svc" / "service.log").read_text(encoding="utf-8", errors="replace")
    assert "rejected (unshippable)" in log  # da-guard's words: the log's, not the answer's


# 6
def test_the_split_follows_the_writes_and_the_base(world, tmp_path):
    svc = world["svc"]
    one = "tenants:\n  t-a:\n    mysql_connections: \"11\"\n"
    two = "tenants:\n  t-a:\n    mysql_connections: \"22\"\n"
    _s, base_doc = svc.validate(world["base"], [], render=True)
    _s, doc1 = svc.validate(world["base"], [_write("t-a.yaml", one)], render=True)
    _s, doc2 = svc.validate(world["base"], [_write("t-a.yaml", two)], render=True)
    _s, doc1_again = svc.validate(world["base"], [_write("t-a.yaml", one)], render=True)
    assert _files(doc1) != _files(base_doc) and _files(doc1) != _files(doc2)
    assert _files(doc1_again) == _files(doc1)
    assert _files(doc2) == _local_split(tmp_path / "two", {**BASE_FILES, "t-a.yaml": two}, RENDER)[1]
    assert _files(base_doc) == _local_split(tmp_path / "base", BASE_FILES, RENDER)[1]
    # A new file the writes add is split too; a deleted one is gone.
    _s, doc = svc.validate(world["base"], [_write("t-d.yaml", "tenants:\n  t-d:\n    mysql_connections: \"9\"\n"),
                                           {"path": "t-b.yaml", "delete": True}], render=True)
    files = {**BASE_FILES, "t-d.yaml": "tenants:\n  t-d:\n    mysql_connections: \"9\"\n"}
    del files["t-b.yaml"]
    assert _files(doc) == _local_split(tmp_path / "add-del", files, RENDER)[1]


def test_the_render_config_is_the_base_commits(world, tmp_path):
    """Not the working tree's, nor HEAD's: the base commit's own."""
    other = "namespace: monitoring\nname: shard-other\n"
    old_base = world["base"]
    new_base = _commit(world["repo"], BASE_FILES, other)  # HEAD now names shard-other
    try:
        # and the working tree a third name, never committed
        (world["repo"] / proto.RENDER_CONFIG_FILE).write_text(
            "namespace: monitoring\nname: shard-worktree\n", encoding="utf-8")
        _s, old = world["svc"].validate(old_base, [], render=True)
        _s, new = world["svc"].validate(new_base, [], render=True)
        assert _files(old) == _local_split(tmp_path / "old", BASE_FILES, RENDER)[1]
        assert _files(new) == _local_split(tmp_path / "new", BASE_FILES, other)[1]
    finally:
        _commit(world["repo"], BASE_FILES, RENDER)


# 7
def test_conf_d_at_the_repository_root_is_always_null(tmp_path):
    bin_dir = tmp_path / "bin"
    repo = h.init_repo(tmp_path / "repo")
    # A render config at the root too: conf.d IS the root, so it has no
    # parent to hold one beside it.
    h.write_tree(repo, {**BASE_FILES, proto.RENDER_CONFIG_FILE: RENDER})
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "commit", "-q", "-m", "tree")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    with h.Service(tmp_path / "svc", repo, bin_dir=bin_dir, subdir="") as svc:
        status, doc = svc.validate(commit, [_write("t-a.yaml", T_A + "# q\n")], render=True)
    assert status == 200 and doc["result"] == "pass", doc
    assert doc["rendered"] is None


def test_findings_are_not_rendered(world):
    before = _splits(world["log"])
    dup = "tenants:\n  t-b:\n    mysql_connections: \"1\"\n"  # t-b is declared twice
    status, doc = world["svc"].validate(world["base"], [_write("t-dup.yaml", dup)], render=True)
    assert status == 200 and doc["result"] == "findings", doc
    assert doc["rendered"] is None
    assert _splits(world["log"]) == before


# ── 盲審第二輪：過大的結果、會改寫 checkout 的 git 屬性 ─────────────────

def _log_text(world) -> str:
    return (world["tmp"] / "svc" / "service.log").read_text(encoding="utf-8", errors="replace")


def _commit_with_attributes(repo: Path, attributes: "str | None") -> str:
    """The base tree and render config, with *attributes* as the
    .gitattributes beside them (None: none)."""
    return _commit(repo, BASE_FILES, RENDER, attributes=attributes)


_ONLY_RENDER_CONFIG = "/" + proto.RENDER_CONFIG_FILE


@pytest.mark.parametrize("attributes,rejected", [
    (PINNED, False),
    ("* text eol=lf\n", False),
    ("* -text\n", False),
    ("* binary\n", False),                     # the macro: -text -diff -merge
    (None, True),                              # no attribute: the checkout's core.autocrlf decides
    ("*.md text eol=lf\n", True),              # pins none of the judged paths
    ("*.yaml eol=lf\n", True),                 # text unspecified
    ("* text\n", True),                        # eol unspecified: core.eol decides
    ("* text=auto eol=lf\n", True),
    ("* text eol=crlf\n", True),
    (PINNED + "*.yaml filter=no-such-driver\n", True),  # named, even with no driver here
    (PINNED + "*.yaml ident\n", True),
    (PINNED + "*.yaml working-tree-encoding=ISO-8859-1\n", True),
    (PINNED + "*.yaml crlf\n", True),
    (PINNED + _ONLY_RENDER_CONFIG + " working-tree-encoding=ISO-8859-1\n", True),
    (PINNED + _ONLY_RENDER_CONFIG + " filter=no-such-driver\n", True),
    (PINNED + _ONLY_RENDER_CONFIG + " -text\n", False),
    ("* text eol=lf\n/{OUT}/** text eol=crlf\n", True),  # only the split's own paths
], ids=["init", "all-lf", "no-text", "binary", "none", "other-files", "eol-lf-alone", "text",
        "text-auto-lf", "text-eol-crlf", "filter", "ident", "encoding", "crlf",
        "render-config-encoding", "render-config-filter", "render-config-no-text", "out-dir-only"])
def test_only_attributes_that_pin_every_checkout_are_rendered(world, attributes, rejected):
    """The service splits git objects; the repository's CI splits a checkout
    and compares the two. Every judged conf.d file, the render config and
    every file of the split must be pinned by the base commit's attributes
    (`check-attr --source`): `text eol=lf` or `-text`, and nothing that
    rewrites bytes. Anything else — no attribute at all included — refuses."""
    if attributes and "{OUT}" in attributes:
        _s, doc = world["svc"].validate(world["base"], [], render=True)
        attributes = attributes.replace("{OUT}", doc["rendered"]["out_dir"])
    base = _commit_with_attributes(world["repo"], attributes)
    try:
        before = _log_text(world).count("rejected (render_config)")
        status, doc = world["svc"].validate(base, [_write("t-a.yaml", T_A + "# ga\n")], render=True)
        assert status == 200, doc
        if rejected:
            assert (doc["result"], doc["reason"], doc["rendered"]) == ("rejected", "render_config", None), doc
            assert _log_text(world).count("rejected (render_config)") == before + 1
            assert "must give each of these paths `-text` (or `text eol=lf`)" in _log_text(world)
        else:
            assert doc["result"] == "pass" and doc["rendered"] is not None, doc
        # without render, the attributes are no business of the judgement
        status, doc = world["svc"].validate(base, [_write("t-a.yaml", T_A + "# ga\n")])
        assert doc["result"] == "pass", doc
    finally:
        _commit_with_attributes(world["repo"], PINNED)


def test_the_attributes_are_the_base_commits_not_the_working_trees(world):
    """`check-attr --source <base>`: --repo's working tree (or a bare
    --repo's none) says nothing — init's attributes only there, over a base
    without them, refuse; a base with them passes with the working tree's
    .gitattributes gone."""
    ga = world["repo"] / ".gitattributes"
    bare = _commit_with_attributes(world["repo"], None)
    try:
        ga.write_text(PINNED, encoding="utf-8")  # only in the working tree
        status, doc = world["svc"].validate(bare, [_write("t-a.yaml", T_A + "# wt1\n")], render=True)
        assert (doc["result"], doc.get("reason")) == ("rejected", "render_config"), doc
        pinned = _commit_with_attributes(world["repo"], PINNED)
        ga.unlink()  # only in the commit
        status, doc = world["svc"].validate(pinned, [_write("t-a.yaml", T_A + "# wt2\n")], render=True)
        assert doc["result"] == "pass" and doc["rendered"] is not None, doc
    finally:
        _commit_with_attributes(world["repo"], PINNED)


def test_a_write_of_a_gitattributes_is_rejected(world):
    status, doc = world["svc"].validate(world["base"], [_write(".gitattributes", "* text eol=lf\n")],
                                        render=True)
    assert status == 200, doc
    assert (doc["result"], doc.get("reason"), doc["rendered"]) == ("rejected", "render_config", None), doc


def _checked_out_split(tmp: Path, repo: Path, commit: str, autocrlf: str) -> "tuple[list, bytes]":
    """*commit* cloned with ``core.autocrlf=<autocrlf>`` (a Windows clone's
    setting), then split as the repository's CI splits it — conf.d and
    da-render.yaml of that checkout: ``([(path, bytes)], conf.d/t-a.yaml's
    checked-out bytes)``, paths relative to the clone."""
    dst = tmp / f"clone-{autocrlf}"
    tmp.mkdir(parents=True, exist_ok=True)
    h.run_git(tmp, "clone", "-q", "--no-checkout", "--config", f"core.autocrlf={autocrlf}",
              str(repo), str(dst))
    h.run_git(dst, "checkout", "-q", commit)
    exe = _real_da_guard()
    cfg = str(dst / proto.RENDER_CONFIG_FILE)
    out = subprocess.run([exe, "confd-split", "--render-config", cfg, "--print", "out_dir"],
                         capture_output=True, check=True, timeout=120).stdout.decode().strip()
    shutil.rmtree(out, ignore_errors=True)
    subprocess.run([exe, "confd-split", "--config-dir", str(dst / "conf.d"), "--render-config", cfg],
                   capture_output=True, check=True, timeout=120)
    got = sorted((p.relative_to(dst).as_posix(), p.read_bytes())
                 for p in Path(out).rglob("*") if p.is_file())
    return got, (dst / "conf.d" / "t-a.yaml").read_bytes()


def test_inits_attributes_make_any_checkout_split_what_the_service_split(world, tmp_path):
    """With init's .gitattributes in the base, a `core.autocrlf=true` clone
    checks out the objects' bytes, and its split is the service's, byte for
    byte. Without them the same clone checks out CRLF — the setting is live
    here, and the service, which cannot know it, refuses that base."""
    status, doc = world["svc"].validate(world["base"], [], render=True)
    assert status == 200 and doc["result"] == "pass", doc
    got, t_a = _checked_out_split(tmp_path / "pinned", world["repo"], world["base"], "true")
    assert b"\r\n" not in t_a
    assert got == _files(doc)
    bare = _commit_with_attributes(world["repo"], None)
    try:
        _got, t_a = _checked_out_split(tmp_path / "bare", world["repo"], bare, "true")
        assert b"\r\n" in t_a  # the clone's setting converts what no attribute pins
        _s, doc = world["svc"].validate(bare, [], render=True)
        assert (doc["result"], doc.get("reason")) == ("rejected", "render_config"), doc
    finally:
        _commit_with_attributes(world["repo"], PINNED)


def test_a_check_attr_git_cannot_run_is_a_tool_fault(tmp_path):
    """A git that takes no `check-attr --source` (older than 2.40: exit 129)
    is the program's fault, never a retryable git_read: 503 tool_fault
    naming git, and the self-check's check-attr probe keeps the service not
    ready while that git is the one it runs."""
    real = h.GIT
    shim = tmp_path / "git-shim"
    shim.write_text("#!/bin/sh\n"
                    'for a in "$@"; do [ "$a" = check-attr ] && '
                    "{ echo \"error: unknown option \\`source'\" >&2; exit 129; }; done\n"
                    f'exec "{real}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    repo = h.init_repo(tmp_path / "repo")
    base = _commit(repo, BASE_FILES, RENDER)
    with h.Service(tmp_path / "svc", repo, bin_dir=tmp_path / "bin",
                   args=("--git", str(shim))) as svc:
        _s, st = svc.call("GET", "/v1/status")
        assert st["self_check"]["failures"] == [{"binary": "git", "reason": "stale"}], st
        assert st["ready"] is False
        status, doc = svc.validate(base, [_write("t-a.yaml", T_A + "# old git\n")], render=True)
        assert status == 503, doc
        assert (doc["error"], doc["reason"]) == ("VALIDATOR_UNAVAILABLE", "tool_fault"), doc
        assert {"binary": "git", "subcommand": "check-attr", "reason": "stale"} in doc["tool_fault"], doc
        # the same write without render reads no attribute: judged as ever
        status, doc = svc.validate(base, [_write("t-a.yaml", T_A + "# old git\n")])
        assert status == 200 and doc["result"] == "pass", doc
    log = (tmp_path / "svc" / "service.log").read_text(encoding="utf-8", errors="replace")
    assert "check-attr --source exited 129" in log


def test_attributes_from_outside_the_commit_are_not_read(tmp_path):
    """#4570: what a render judges are the base commit's attributes, the ones
    every checkout elsewhere reads. A per-user attributes file (HOME's
    ~/.config/git/attributes, or core.attributesFile through the global
    config) pinning every path does not make an unpinned base pass, and does
    not fail the self-check's probe either: neither is read."""
    home = tmp_path / "home"
    (home / ".config" / "git").mkdir(parents=True)
    (home / ".config" / "git" / "attributes").write_text("* -text\n", encoding="utf-8")
    other = tmp_path / "attributes"
    other.write_text("* -text\n", encoding="utf-8")
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(f"[core]\n\tattributesFile = {other}\n", encoding="utf-8")
    repo = h.init_repo(tmp_path / "repo")
    bare = _commit(repo, BASE_FILES, RENDER, attributes=None)
    for env in ({"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")},
                {"GIT_CONFIG_GLOBAL": str(gitconfig)}):
        name = "home" if "HOME" in env else "global"
        with h.Service(tmp_path / f"svc-{name}", repo, bin_dir=tmp_path / f"bin-{name}",
                       env=env) as svc:
            _s, st = svc.call("GET", "/v1/status")
            assert st["self_check"]["failures"] == [], (name, st)
            status, doc = svc.validate(bare, [], render=True)
            assert status == 200, (name, doc)
            assert (doc["result"], doc.get("reason")) == ("rejected", "render_config"), (name, doc)


def test_repo_info_attributes_fail_the_self_check(tmp_path):
    """#4570: --repo's $GIT_DIR/info/attributes cannot be turned off and
    outranks a commit's .gitattributes, so the probe that finds it answering
    keeps the service not ready (`foreign_attributes`), never `stale` with
    advice to upgrade git; gone, the next round passes."""
    repo = h.init_repo(tmp_path / "repo")
    _commit(repo, BASE_FILES, RENDER)
    info = repo / ".git" / "info" / "attributes"
    info.parent.mkdir(parents=True, exist_ok=True)
    info.write_text("* text=auto\n", encoding="utf-8")
    with h.Service(tmp_path / "svc", repo, bin_dir=tmp_path / "bin",
                   args=("--self-check-seconds", "1")) as svc:
        _s, st = svc.call("GET", "/v1/status")
        assert st["self_check"]["failures"] == [{"binary": "git", "reason": "foreign_attributes"}], st
        assert st["ready"] is False
        info.unlink()
        _until_ready(svc)
    log = (tmp_path / "svc" / "service.log").read_text(encoding="utf-8", errors="replace")
    assert "info/attributes gives `text: auto`" in log and "2.40" not in log


def _until_ready(svc, timeout: float = 30.0) -> None:
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _s, st = svc.call("GET", "/v1/status")
        if st["ready"]:
            return
        time.sleep(0.2)
    raise AssertionError(f"not ready within {timeout}s: {st}")


def test_a_result_over_max_result_bytes_is_too_large(tmp_path):
    """--max-result-bytes small: the judgement measures its result and says
    too_large, never a frame the service drops unread (incomplete)."""
    bin_dir = tmp_path / "bin"
    repo = h.init_repo(tmp_path / "repo")
    base = _commit(repo, BASE_FILES, RENDER)
    # A comment the split carries (base64, ~27 KB) and the verdict does not.
    big = [_write("t-a.yaml", T_A + "# " + "x" * 20000 + "\n")]
    with h.Service(tmp_path / "svc", repo, bin_dir=bin_dir, args=("--max-result-bytes", "10000")) as svc:
        status, doc = svc.validate(base, big, render=True)
        assert status == 200, doc
        assert (doc["result"], doc.get("reason"), doc["rendered"]) == ("rejected", "too_large", None), doc
        assert proto.validate_answer_problem(status, doc) is None
        # the same judgement without the split fits
        status, small = svc.validate(base, big)
        assert small["result"] == "pass", small
        assert svc.metrics()['da_generator_rejections_total{reason="too_large"}'] == 1
    log = (tmp_path / "svc" / "service.log").read_text(encoding="utf-8", errors="replace")
    assert "rejected (too_large): the result is" in log and "--max-result-bytes 10000" in log


# ── units ─────────────────────────────────────────────────────────────────

def test_result_payload_measures_against_the_limit():
    result = {"outcome": "ran", "validated": 3, "hit_keys": ["k"], "big": "x" * 5000}
    assert child.result_payload(result, 0) == child.json.dumps(result).encode()
    assert child.result_payload(result, 100000) == child.json.dumps(result).encode()
    small = child.json.loads(child.result_payload(result, 1000))
    assert small["outcome"] == "too_large" and small["limit"] == 1000
    assert small["size"] == len(child.json.dumps(result).encode())
    assert small["validated"] == 3 and "big" not in small
    # kept keys that are over the limit themselves: the outcome alone
    huge = {**result, "hit_keys": ["k" * 3000]}
    alone = child.json.loads(child.result_payload(huge, 1000))
    assert set(alone) == {"outcome", "size", "limit"}



def test_the_files_are_sorted_whatever_order_the_directory_lists(tmp_path, monkeypatch):
    """`render` in this process, the directory listing reversed: the answer
    is still in path order (a filesystem lists in its own order)."""
    repo = h.init_repo(tmp_path / "repo")
    base = _commit(repo, BASE_FILES, RENDER)
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    job = child.ChildJob(request=proto.ValidateRequest(base, (), 1000, True), job_dir=str(job_dir),
                         repo=str(repo), config_subdir="conf.d", git=h.GIT, object_format="sha1",
                         memory_limit=0, policy_copy=None, policy_sha256=None, store_entries={},
                         max_transfer=0)
    tree_dir = h.write_tree(Path(child.judged_tree_dir(job)), BASE_FILES)
    real_walk = os.walk

    def reversed_walk(top, *a, **k):
        for dirpath, dirs, names in real_walk(top, *a, **k):
            yield dirpath, dirs, sorted(names, reverse=True)
    monkeypatch.setattr(child.os, "walk", reversed_walk)
    got = child.render(job, str(tree_dir))["rendered"]
    paths = [f["path"] for f in got["files"]]
    assert len(paths) >= 2 and paths == sorted(paths), paths
    assert proto.rendered_problem(got) is None

def test_the_render_config_name_is_init_projects():
    assert proto.RENDER_CONFIG_FILE == _RENDER_CONFIG_REL


@pytest.mark.parametrize("sub,want", [("", None), ("conf.d", "da-render.yaml"),
                                      ("deploy/conf.d", "deploy/da-render.yaml")])
def test_the_render_config_is_beside_conf_d(sub, want):
    want = want and want.replace("da-render.yaml", proto.RENDER_CONFIG_FILE)
    assert child.render_config_rel(sub) == want


@pytest.mark.parametrize("value", ["true", "1", "null", "\"yes\""])
def test_render_must_be_a_boolean(value):
    body = ('{"base_commit": "%s", "writes": [], "deadline_ms": 1000, "render": %s}'
            % ("a" * 40, value)).encode()
    with pytest.raises(proto.RequestError) if value != "true" else _nothing():
        req = proto.parse_validate_request(body, "sha1", 10)
        assert req.render is True


def _nothing():
    import contextlib
    return contextlib.nullcontext()


def test_render_defaults_to_false():
    body = ('{"base_commit": "%s", "writes": [], "deadline_ms": 1000}' % ("a" * 40)).encode()
    assert proto.parse_validate_request(body, "sha1", 10).render is False


def test_rendered_shape_is_closed():
    f = {"path": "a/x.yaml", "content_b64": "", "sha256": "0"}
    ok = {"render_config": "da-render.yaml", "out_dir": "a", "files": [f]}
    assert proto.rendered_problem(None) is None
    assert proto.rendered_problem(ok) is None
    assert proto.rendered_problem({**ok, "message": "x"})
    assert proto.rendered_problem({**ok, "files": [{**f, "extra": 1}]})
    g = {**f, "path": "a/a.yaml"}
    assert proto.rendered_problem({**ok, "files": [f, g]})  # not sorted
    assert proto.rendered_problem({**ok, "files": [f, f]})  # twice
    assert proto.rendered_problem({**ok, "files": [g, f]}) is None
    assert {"render_config", "unshippable"} <= set(proto.REJECT_REASONS)


def test_the_go_client_knows_every_reason_and_capability_the_service_gives():
    """The service's closed sets (`_gsvc_proto`) against tenant-api's Go
    constants: a reason the client does not name shows as `unknown`, and a
    capability it does not name is never used."""
    import re
    go = Path(__file__).resolve().parents[2] / "components" / "tenant-api" / "internal" / "generator"
    consts = dict(re.findall(r'^\s*(?:const\s+)?(Reason\w+|Capability\w+)\s*=\s*"([^"]*)"',
                             (go / "errors.go").read_text(encoding="utf-8")
                             + (go / "client.go").read_text(encoding="utf-8"), re.M))
    listed = re.search(r"var RejectionReasons = \[\]string\{(.*?)\n\}",
                       (go / "errors.go").read_text(encoding="utf-8"), re.S).group(1)
    in_list = {consts[n] for n in re.findall(r"\b(Reason\w+)\b", listed)}
    assert set(proto.REJECT_REASONS) <= in_list, set(proto.REJECT_REASONS) - in_list
    assert set(proto.CAPABILITIES) == {v for k, v in consts.items() if k.startswith("Capability")}
