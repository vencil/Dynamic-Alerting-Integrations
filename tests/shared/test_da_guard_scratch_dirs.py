"""#4492：給 da-guard 跑的暫存目錄一律經 ``_lib_parse_tree.scratch_root``。

da-guard 的 file mode（``read_text_as``／``run_files_raw``）與 ``write
--dry-run`` 預覽，都在一個空的私有暫存目錄裡跑。那個目錄建不出來（磁碟滿、
``ulimit -f``、TMPDIR 不可寫）時，``tempfile`` 丟出的 ``OSError`` 若沒被
接住，會一路穿到 ``_lib_exitcodes.run`` 的 crash handler：讀者看到
traceback 加「unexpected internal error」，被說成工具的 bug。
``scratch_root`` 把它轉成 ``ParseTreeError``（呼叫端本來就把它當「da-guard
沒有回答」處理：一行說明、rc 2），並記下 da-guard 的工具故障
（``exec_failed``，同 #4296 對 da-read 的處理）。

本檔從 ``scripts/tools/**`` 的 AST 算出「自己建暫存目錄、再把它交給
da-guard 執行函式」的地方，必須是零。述詞：

- 暫存目錄：``tempfile.TemporaryDirectory(...)``／``tempfile.mkdtemp(...)``
  綁到的名字（``with ... as X``、``X = ...``）；
- 交給 da-guard：在同一個函式裡，``X`` 是某個呼叫的引數，而被呼叫的是
  ``_lib_parse_tree``／``_lib_parse_cache``／``_lib_confedit`` 的函式——
  以模組屬性呼叫（``_lib_confedit.write_all(X, …)``）、從那三個模組
  ``from … import`` 進來的名字，或在那三個模組自己裡面呼叫的本模組函式
  （``_one(COMMAND, X, …)``）。

``tempfile`` 以 ``import tempfile [as …]`` 或 ``from tempfile import
TemporaryDirectory [as …]`` 引入都認得。

已知盲點（構造上如此）：暫存目錄存在屬性上（``patch_config._ConfdView``
的 ``self._tmp``，改用 ``scratch_dir``）、經過另一個函式才交給 da-guard，
或交給的是 ``_lib_tenant_values`` 等其他執行函式。下方逐站的行為測試
（``_SITE_NAMES``）不靠這個述詞：每一站在沒有暫存目錄時都要是
``ParseTreeError``。da-guard 以外的工具自建暫存目錄（helm、amtool 等）不在
本檔。da-guard 由 ``tests/conftest.py`` 在 session 開始時提供。
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _tree import REPO_ROOT, repo_files

#: The modules whose functions run da-guard in a directory they are given.
RUNNER_MODULES = frozenset({"_lib_parse_tree", "_lib_parse_cache", "_lib_confedit"})
_TEMP_MAKERS = frozenset({"TemporaryDirectory", "mkdtemp"})
TOOLS = REPO_ROOT / "scripts" / "tools"


def _tempfile_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """(names of the `tempfile` module, bare names of its directory makers)
    in *tree*: `import tempfile [as tf]`, `from tempfile import
    TemporaryDirectory [as TD]`."""
    modules: set[str] = set()
    makers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name == "tempfile")
        elif isinstance(node, ast.ImportFrom) and node.module == "tempfile":
            makers.update(a.asname or a.name for a in node.names if a.name in _TEMP_MAKERS)
    return modules, makers


def _is_temp_maker(node: ast.AST, modules: set[str], makers: set[str]) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return ((isinstance(f, ast.Attribute) and f.attr in _TEMP_MAKERS
             and isinstance(f.value, ast.Name) and f.value.id in modules)
            or (isinstance(f, ast.Name) and f.id in makers))


def _temp_names(fn: ast.AST, modules: set[str], makers: set[str]) -> set[str]:
    """The names a temporary directory is bound to in *fn*."""
    names: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.withitem) and _is_temp_maker(node.context_expr, modules, makers):
            if isinstance(node.optional_vars, ast.Name):
                names.add(node.optional_vars.id)
        elif isinstance(node, ast.Assign) and _is_temp_maker(node.value, modules, makers):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return names


def _runner_names(tree: ast.Module, module: str) -> tuple[set[str], set[str]]:
    """(module aliases, bare function names) through which *module*'s code
    calls a runner module."""
    aliases: set[str] = set()
    bare: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in RUNNER_MODULES:
                    aliases.add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom) and node.module in RUNNER_MODULES:
            bare.update(a.asname or a.name for a in node.names)
    if module in RUNNER_MODULES:
        bare.update(f.name for f in tree.body
                    if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return aliases, bare


def scratch_dirs_handed_to_da_guard(path: Path, text: str) -> list[str]:
    """``rel:line function`` of every function in *text* that hands a
    temporary directory it made to a da-guard runner."""
    tree = ast.parse(text)
    module = path.stem
    aliases, bare = _runner_names(tree, module)
    modules, makers = _tempfile_names(tree)
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        temps = _temp_names(fn, modules, makers)
        if not temps:
            continue
        for call in ast.walk(fn):
            if not isinstance(call, ast.Call):
                continue
            f = call.func
            to_runner = ((isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                          and f.value.id in aliases)
                         or (isinstance(f, ast.Name) and f.id in bare))
            args = [*call.args, *(k.value for k in call.keywords)]
            if to_runner and any(isinstance(a, ast.Name) and a.id in temps for a in args):
                found.append(f"{path.as_posix()}:{fn.lineno} {fn.name}")
                break
    return found


def test_every_da_guard_scratch_dir_goes_through_scratch_root() -> None:
    hits = []
    files = [p for p in repo_files(".py") if TOOLS in p.parents]
    assert len(files) > 100, f"the scan read {len(files)} files under scripts/tools"
    for p in files:
        hits += scratch_dirs_handed_to_da_guard(p.relative_to(REPO_ROOT),
                                                p.read_text(encoding="utf-8"))
    assert hits == [], (
        "a temporary directory made here and handed to da-guard: one that cannot be "
        "made escapes as a traceback (#4492). Use `_lib_parse_tree.scratch_root`:\n  "
        + "\n  ".join(hits))


@pytest.mark.parametrize("src", [
    # module attribute, `with … as`
    "import tempfile, _lib_confedit\n"
    "def f(e):\n    with tempfile.TemporaryDirectory() as t:\n"
    "        return _lib_confedit.write_all(t, e, dry_run=True)\n",
    # `from … import`, assignment, keyword argument
    "import tempfile\nfrom _lib_parse_cache import read_text_as\n"
    "def f(d):\n    t = tempfile.mkdtemp()\n    return read_text_as(root=t, rel='a', data=d)\n",
    # `from tempfile import … as`, `import tempfile as`
    "from tempfile import TemporaryDirectory as TD\nimport _lib_parse_tree\n"
    "def f(d):\n    with TD() as t:\n        return _lib_parse_tree.run(t)\n",
    "import tempfile as tf\nimport _lib_parse_tree as pt\n"
    "def f(d):\n    with tf.TemporaryDirectory() as t:\n        return pt.run(t)\n",
])
def test_the_predicate_sees_a_scratch_dir_handed_to_da_guard(src) -> None:
    line = next(i for i, ln in enumerate(src.splitlines(), 1) if ln.startswith("def f"))
    assert scratch_dirs_handed_to_da_guard(Path("scripts/tools/x.py"), src) == [
        f"scripts/tools/x.py:{line} f"]


def test_the_predicate_sees_an_in_module_runner() -> None:
    src = ("import tempfile\n"
           "def _one(command, root):\n    pass\n"
           "def preview():\n    with tempfile.TemporaryDirectory() as t:\n"
           "        return _one('write', t)\n")
    assert scratch_dirs_handed_to_da_guard(Path("scripts/tools/_lib_confedit.py"), src) == [
        "scripts/tools/_lib_confedit.py:4 preview"]
    # The same code in a module that is no runner calls its own `_one`.
    assert scratch_dirs_handed_to_da_guard(Path("scripts/tools/other.py"), src) == []


# ── behaviour: the directory cannot be had ──────────────────────────────

def test_a_scratch_dir_that_cannot_be_made_is_parse_tree_error(monkeypatch) -> None:
    import _lib_parse_tree as pt
    import _lib_tool_fault
    import tempfile

    def refuse(*_a, **_k):
        raise OSError(28, "No space left on device")

    _lib_tool_fault.clear()
    monkeypatch.setattr(tempfile, "TemporaryDirectory", refuse)
    with pytest.raises(pt.ParseTreeError) as exc_info:
        with pt.scratch_root("x-", "write"):
            pytest.fail("the block ran without a directory")
    assert str(exc_info.value) == (
        "cannot create a temporary directory for `da-guard write`: No space left on device")
    assert [f.as_dict() for f in _lib_tool_fault.faults()] == [
        {"binary": "da-guard", "subcommand": "write", "reason": "exec_failed"}]
    _lib_tool_fault.clear()


def test_a_scratch_dir_is_private_and_removed() -> None:
    import _lib_parse_tree as pt
    with pt.scratch_root("x-") as root:
        assert os.path.isdir(root) and os.listdir(root) == []
        if os.name == "posix":
            assert os.stat(root).st_mode & 0o777 == 0o700
    assert not os.path.exists(root)


# The real thing: each CLI that reaches a da-guard scratch dir, under a
# file-size limit of 0 (`gettempdir()`'s probe write fails), set in the child
# only. Before #4492 each printed a traceback and "unexpected internal error"
# (or "... crashed"); now one line naming da-guard, rc 2.
_CLI_CASES = {
    "inventory": ["scripts/tools/_lib_doc_yaml_inventory.py"],
    "md_yaml_drift": ["scripts/tools/lint/check_md_yaml_drift.py", "--check", "fences", "--ci"],
    "unit_sanity": ["scripts/tools/lint/check_threshold_unit_sanity.py", "--ci"],
    "reachability": ["scripts/tools/lint/check_threshold_reachability.py", "--ci"],
}


def _fsize_zero() -> None:
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


def _child_env() -> dict:
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("COV_CORE_", "COVERAGE_"))}


@pytest.mark.parametrize("case", sorted(_CLI_CASES))
def test_no_temporary_directory_is_one_line_and_exit_2(case) -> None:
    pytest.importorskip("resource")
    proc = subprocess.run([sys.executable, "-X", "utf8", *_CLI_CASES[case]],
                          cwd=REPO_ROOT, capture_output=True, encoding="utf-8",
                          timeout=600, preexec_fn=_fsize_zero, env=_child_env())
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-2000:])
    assert "Traceback" not in proc.stderr, proc.stderr[-2000:]
    assert "internal error" not in proc.stderr and "crashed" not in proc.stderr, proc.stderr
    errors = [ln for ln in proc.stderr.splitlines() if ln.startswith("ERROR:")]
    assert len(errors) == 1 and "cannot create a temporary directory for `da-guard" in errors[0], (
        proc.stderr)


def test_a_tenant_config_file_alone_needs_a_scratch_dir_too(tmp_path) -> None:
    """`read_text_alone` (analyze-gaps' --tenant-config, policy files)."""
    pytest.importorskip("resource")
    tools = str(TOOLS)
    code = (
        "import sys\n"
        f"sys.path.insert(0, {tools!r})\n"
        "import _lib_parse_cache as pc, _lib_tool_fault as tf\n"
        "try:\n"
        "    pc.read_text_alone(b'a: 1\\n', label='t.yaml')\n"
        "except pc.ParseTreeError as e:\n"
        "    print(type(e).__name__, '|', e)\n"
        "print([f.as_dict() for f in tf.faults()])\n")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          encoding="utf-8", timeout=60, preexec_fn=_fsize_zero,
                          env=_child_env())
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith(
        "ParseTreeError | cannot create a temporary directory for `da-guard parse-tree`"), proc.stdout
    assert "{'binary': 'da-guard', 'subcommand': 'parse-tree', 'reason': 'exec_failed'}" in proc.stdout


def _cr() -> dict:
    return {"apiVersion": "dynamicalerting.io/v1alpha1", "kind": "DynamicAlertingTenant",
            "metadata": {"name": "t1", "namespace": "t1"},
            "spec": {"tenants": {}}}  # nothing a reader would leave unread


def _sites(tmp_path):
    """Every site the guard above keeps on `scratch_root`, called as its
    callers call it."""
    import _lib_confedit
    import _lib_doc_yaml_inventory
    import _lib_parse_cache
    import assemble_config_dir
    import check_account_registry_monotonic
    import check_threshold_reachability
    import da_assembler
    import deprecate_rule
    import onboard_platform
    import patch_config
    src = tmp_path / "_defaults.yaml"
    src.write_text("defaults:\n  cpu: 80\n", encoding="utf-8")
    return {
        "read_confd_texts": lambda: _lib_doc_yaml_inventory.read_confd_texts(["a: 1\n"]),
        "read_text_alone": lambda: _lib_parse_cache.read_text_alone(b"a: 1\n", label="t.yaml"),
        "reachability": lambda: check_threshold_reachability._parse_artifact(
            "components/threshold-exporter/config/conf.d/t1.yaml", b"a: 1\n"),
        "account_registry": lambda: check_account_registry_monotonic.parse_next_account_id(
            b"next_account_id: 5\n"),
        "confedit_preview": lambda: _lib_confedit.NewFile(
            "t1.yaml", {"tenants": {"t1": {"cpu": "80"}}}).preview(),
        "render_cr_files": lambda: da_assembler.render_cr_files(_cr()),
        "write_rendered_dry_run": lambda: da_assembler.write_rendered(
            tmp_path / "absent", da_assembler.render_entries(_cr()), dry_run=True),
        "assemble_check": lambda: assemble_config_dir.judge({"_defaults.yaml": src}, None),
        "onboard_routing": lambda: onboard_platform.generate_tenant_routing_yamls(
            {"t1": {"receiver": {"type": "webhook", "url": "https://example.invalid/"}}}),
        "patch_config_hash": lambda: patch_config.config_hash({"t1.yaml": b"a: 1\n"}),
        "patch_config_view": lambda: patch_config._ConfdView({"t1.yaml": "a: 1\n"}),
        "deprecate_rule": lambda: deprecate_rule.exporter_verdicts(b"defaults:\n  cpu: 80\n"),
    }


_SITE_NAMES = ["read_confd_texts", "read_text_alone", "reachability", "account_registry",
               "confedit_preview", "render_cr_files", "write_rendered_dry_run",
               "assemble_check", "onboard_routing", "patch_config_hash", "patch_config_view",
               "deprecate_rule"]


@pytest.mark.parametrize("site", _SITE_NAMES)
def test_each_site_names_a_scratch_dir_it_cannot_have(site, tmp_path, monkeypatch) -> None:
    """Each site, with no temporary directory to be had, raises the
    ParseTreeError its callers already turn into one line and rc 2 — and the
    same site with one runs (so the refusal, not some other failure, is
    what is measured)."""
    import _lib_parse_tree as pt
    import _lib_tool_fault
    import tempfile
    call = _sites(tmp_path)[site]
    call()  # the baseline: it runs

    def refuse(*_a, **_k):
        raise OSError(28, "No space left on device")

    _lib_tool_fault.clear()
    monkeypatch.setattr(tempfile, "TemporaryDirectory", refuse)
    with pytest.raises(pt.ParseTreeError, match=r"^cannot create a temporary directory for "
                                                r"`da-guard (parse-tree|write)`: No space left"):
        call()
    assert [f.as_dict()["reason"] for f in _lib_tool_fault.faults()] == ["exec_failed"]
    _lib_tool_fault.clear()


# A directory that is had, and a file that cannot be put in it: the same
# ParseTreeError (`scratch_failed`). os.chmod is what each of these three
# writes calls after the bytes are in; refused here as a full disk would.
_WRITE_SITES = {
    "confedit_preview": "cannot write the preview's root _defaults.yaml for `da-guard write`",
    "patch_config_hash": "cannot write the ConfigMap's keys out for `da-guard parse-tree`",
    "patch_config_view": "cannot write the ConfigMap's keys out for `da-guard parse-tree`",
}


@pytest.mark.parametrize("site", sorted(_WRITE_SITES))
def test_a_file_that_cannot_be_put_in_the_scratch_dir_is_named(site, tmp_path, monkeypatch) -> None:
    import _lib_parse_tree as pt
    import _lib_tool_fault
    call = _sites(tmp_path)[site]
    call()  # the baseline: it runs

    def refuse(*_a, **_k):
        raise OSError(27, "File too large")

    _lib_tool_fault.clear()
    monkeypatch.setattr(os, "chmod", refuse)
    with pytest.raises(pt.ParseTreeError) as exc_info:
        call()
    assert str(exc_info.value) == _WRITE_SITES[site] + ": File too large"
    assert [f.as_dict()["reason"] for f in _lib_tool_fault.faults()] == ["exec_failed"]
    _lib_tool_fault.clear()
