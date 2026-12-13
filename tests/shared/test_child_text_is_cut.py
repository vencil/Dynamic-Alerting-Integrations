"""#4626 第 3 項：出貨工具把子程序自己說的話給人看時，一律經過唯一的截法。

子程序（kubectl、git、openssl、helm、promtool …）的 stderr／stdout 是對端的
文字：長度沒有上限，原因多在尾端。給人看時只有兩條路：

- 多行：``_lib_label.printable_stderr``（留尾、標示省略、控制字元換成 ``?``）；
  kubectl 的再先經 ``_lib_kubectl.kubectl_message`` 去掉 client-go 的 log。
- 一行（表格欄、JSON detail）：``_lib_label.peer_text``（一行、200 字；預設留頭，
  ``keep_end`` 頭尾都留、截中段）；從多行裡挑一行給人看用 ``_lib_label.child_line``。

解碼與切行也只有一份（#4774）：``_lib_label.child_text``／``child_lines``。

本檔從出貨模組（映像的出貨集合，``_shipped_set.compute_tree()``，也就是
``build.sh`` 複製的那份）的 AST 找出繞過它們的五種形狀，必須為零，
不設豁免清單：

- **自截**：``<x>.stderr[...]``／``<x>.stdout[...]`` 的切片（各處各自截，長度與
  截哪一端都不一致）。
- **自接成一行**：``"; ".join(<x>.stderr_lines)``、``" ".join(<x>.stderr.splitlines())``、
  ``[str(e), *e.stderr_lines]`` 的 join（#4774）：一行給人看用
  ``ConsumerReadError.reason()``／``detail()``，多行用 ``printable_lines``。
- **自挑一行**：``<x>.stderr.splitlines()[i]``、``.split("\\n")[i]``，含
  ``(… or [""])[0]`` 與先指派給變數再索引（#4774）。``split()``、
  ``split("=", 1)`` 是解析，不算。
- **原樣內插**：f-string 的 ``{<x>.stderr}``。
- **原樣串接**：``"…" + <x>.stderr``。

``<x>.stderr_lines``（子程序的行）算作切好的行。``<x>.stderr`` 也包含它後面接 ``.decode()``／``.strip()`` 系列、包進
``os.fsdecode(…)``／``child_text(…)``（只解碼）、兩份相加（``out + err``）、
``(<x>.stderr or "")`` 這種寫法，以及同一個函式裡被指派過這些值的變數名
（``out = (proc.stdout or "").strip()``；不看流程，指派過一次就整個函式都算）。
``sys.stderr``、``self.stdout`` 不算（不是子程序的輸出）。

已知盲點（構造上如此）：包進其他函式呼叫都算過（``f"{str(proc.stderr)}"``
不會被抓：述詞認的是形狀，不認是哪個函式；``" ".join(err.split())`` 也是）；
不是由 ``.stderr``／``.stdout`` 指派、而是從函式回傳值或 tuple 解開的名字
（``generator_service`` 的 ``rc, out, err = …``）；參數（helper 收的是文字，
``_lib_kubectl._answer`` 交給 ``child_line`` 前的那種寫法本檔看不到）；``+=``、
``:=``、條件式（``a if c else proc.stderr``）、``for line in
proc.stderr.splitlines()`` 這類指派；先 ``.replace()`` 再切片；
``CalledProcessError.output``；屬性與跨函式的傳遞；以讀取上限截斷的
（``fh.read(N)``）；``.format()``、``%``；``str.join``；出貨清單以外的模組
（``dx/``、多數 ``lint/``）。給程式解析的讀法（``json.loads``、regex、``in``）
本來就不是顯示，不在形狀內。這些盲點裡已修的出口（kubectl、``_render_diff``、
``_lib_parse_tree``、generator service），由本檔末段的行為測試逐處釘住；
``_lib_compat`` 在 import 時不依賴 repo 的模組（會被單獨複製出去），所以在
用到的函式裡才 import ``child_line``，不另留一份截法（#1538：只有一處定義）。

已知誤抓（同樣因為不看流程與範圍）：重新指派成截過的值（``out =
printable_stderr(out)``）、lambda 參數或 comprehension 變數與它同名、給程式解析
的切片（``out[:4] == "JSON"``）。出貨樹目前零誤抓；遇到時改名，不設豁免。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Callable

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "scripts" / "tools"
sys.path.insert(0, str(TOOLS / "lint"))
import _shipped_set  # noqa: E402  (what build.sh copies)

_CHAIN = frozenset({"decode", "strip", "rstrip", "lstrip"})
#: `_lib_label`'s cuts: a join of a child's lines handed to one is cut there.
_CUTS = frozenset({"peer_text", "printable_stderr", "printable_lines", "child_line"})
#: Calls that only decode a child's text: what they give back is still it.
_DECODERS = frozenset({"fsdecode", "child_text"})


def _child_output(node: ast.AST, names: "frozenset[str]" = frozenset()) -> bool:
    """*node* reads a child's stderr / stdout (see the module docstring), or a
    name in *names* that holds one."""
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Attribute) and node.attr in ("stderr", "stdout"):
        return not (isinstance(node.value, ast.Name) and node.value.id in ("sys", "self"))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and node.func.attr in _CHAIN:
        return _child_output(node.func.value, names)
    if isinstance(node, ast.Call) and node.args and _called(node) in _DECODERS:
        return _child_output(node.args[0], names)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return any(_child_output(v, names) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _child_output(node.left, names) or _child_output(node.right, names)
    return False


def _called(call: ast.Call) -> str:
    """The name a call calls: ``f`` of ``f(x)`` and of ``m.f(x)``."""
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _child_lines(node: ast.AST, names: "frozenset[str]", lists: "frozenset[str]") -> bool:
    """*node* is a child's text split into lines (``proc.stderr.splitlines()``,
    ``out.split("\\n")``), or a name in *lists* that holds one."""
    if isinstance(node, ast.Name):
        return node.id in lists
    if isinstance(node, ast.Attribute) and node.attr == "stderr_lines":  # ConsumerReadError's, …
        return True
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):  # (lines or [""])[0]
        return any(_child_lines(v, names, lists) for v in node.values)
    if isinstance(node, (ast.List, ast.Tuple)):  # [str(e), *e.stderr_lines]
        return any(isinstance(v, ast.Starred) and _child_lines(v.value, names, lists)
                   for v in node.elts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):  # ["a"] + e.stderr_lines
        return _child_lines(node.left, names, lists) or _child_lines(node.right, names, lists)
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):  # [ln.strip() for ln in …]
        cut = isinstance(node.elt, ast.Call) and _called(node.elt) in _CUTS
        return not cut and any(_child_lines(g.iter, names, lists) for g in node.generators)
    if isinstance(node, ast.Call) and _called(node) == "child_lines":
        return True
    if isinstance(node, ast.Call) and _called(node) in ("map", "list", "sorted") \
            and node.args and _child_lines(node.args[-1], names, lists):
        fn = node.args[0] if _called(node) == "map" and len(node.args) == 2 else None
        cut = getattr(fn, "id", None) in _CUTS or getattr(fn, "attr", None) in _CUTS
        return not cut  # map(peer_text, lines): each element already cut
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and _child_output(node.func.value, names)):
        return False
    if node.func.attr == "splitlines":
        return True
    # split("\n") is a split into lines; split() and split("=", 1) parse words.
    return (node.func.attr == "split" and len(node.args) >= 1
            and isinstance(node.args[0], ast.Constant) and node.args[0].value == "\n")


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _own_nodes(scope: ast.AST):
    """The nodes of *scope* (a module or a function), not those of the
    functions defined inside it: each is a scope of its own."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, _FUNCTIONS):
            todo.extend(ast.iter_child_nodes(n))


def _assigned(scope: ast.AST, holds: "Callable[[ast.AST], bool]") -> "set[str]":
    """Every plain name in *scope* assigned a value *holds* is true of."""
    return {t.id for n in _own_nodes(scope)
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None
            and holds(n.value)
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
            if isinstance(t, ast.Name)}


def _held_names(scope: ast.AST) -> "frozenset[str]":
    """Every plain name assigned a child's text anywhere in *scope*
    (``out = (proc.stdout or "").strip()``), to a fixed point. Not by flow:
    a name once assigned one holds one throughout its scope."""
    names: "set[str]" = set()
    while True:
        more = _assigned(scope, lambda v: _child_output(v, frozenset(names)))
        if more <= names:
            return frozenset(names)
        names |= more


def _held_lists(scope: ast.AST, names: "frozenset[str]") -> "frozenset[str]":
    """Every plain name assigned a child's text split into lines anywhere in
    *scope* (``lines = proc.stderr.strip().splitlines()``, ``why = [ln for ln
    in e.stderr_lines …]``), as :func:`_held_names` reads names."""
    lists: "set[str]" = set()
    while True:
        more = _assigned(scope, lambda v: _child_lines(v, names, frozenset(lists)))
        if more <= lists:
            return frozenset(lists)
        lists |= more


def _text(node: ast.AST) -> bool:
    return isinstance(node, ast.JoinedStr) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str))


def uncut_sites(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, shape) of every place in *tree* a child's text is cut by hand or
    shown as it came, read in each function with the names it holds that text
    in (the module's own top level as one more scope)."""
    found = set()
    for scope in [tree, *(n for n in ast.walk(tree) if isinstance(n, _FUNCTIONS))]:
        names = _held_names(scope)
        lists = _held_lists(scope, names)
        # a join handed straight to the one cut is that cut's input, not a display
        cut_inputs = {id(x) for c in _own_nodes(scope)
                      if isinstance(c, ast.Call) and c.args and _called(c) in _CUTS
                      for x in ast.walk(c.args[0])}
        for n in _own_nodes(scope):
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice) \
                    and _child_output(n.value, names):
                found.add((n.lineno, "slice"))
            elif isinstance(n, ast.Subscript) and not isinstance(n.slice, ast.Slice) \
                    and _child_lines(n.value, names, lists):
                found.add((n.lineno, "line"))
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                    and n.func.attr == "join" and _text(n.func.value) and n.args \
                    and _child_lines(n.args[0], names, lists) and id(n) not in cut_inputs:
                found.add((n.lineno, "join"))
            elif isinstance(n, ast.FormattedValue) and _child_output(n.value, names):
                found.add((n.lineno, "f-string"))
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) and (
                    (_child_output(n.left, names) and _text(n.right))
                    or (_child_output(n.right, names) and _text(n.left))):
                found.add((n.lineno, "concat"))
    return sorted(found)


#: The module the cuts are defined in: it picks and joins a child's lines to
#: make them, so it is the one shipped module the scan does not read. Its
#: laws are tests/shared/test_property_tools.py's (#4774).
_THE_SOURCE = "_lib_label.py"


def _shipped() -> list[str]:
    return sorted(p for p in _shipped_set.compute_tree().tool_paths()
                  if p.endswith(".py") and p != _THE_SOURCE)


def test_the_population_is_the_shipped_tools() -> None:
    shipped = _shipped()
    # The tools whose relays #4626 fixed are shipped: an empty or a wrong
    # population would make the gate below pass on nothing.
    for rel in ("_lib_engine.py", "ops/_grar_render.py", "ops/grafana_import.py",
                "ops/generator_service.py", "ops/federation_keygen.py"):
        assert rel in shipped, rel
    for rel in shipped:
        assert (TOOLS / rel).is_file(), rel


def test_no_shipped_tool_shows_a_childs_text_uncut() -> None:
    found = []
    for rel in _shipped():
        tree = ast.parse((TOOLS / rel).read_text(encoding="utf-8"), filename=rel)
        found += [f"scripts/tools/{rel}:{line} {shape}" for line, shape in uncut_sites(tree)]
    assert not found, (
        "a child's own text shown as it came or cut by hand (#4626): pass it through "
        "_lib_label.printable_stderr (lines; kubectl's through _lib_kubectl.kubectl_message), "
        f"_lib_label.child_line (one line of it) or _lib_label.peer_text (one line): {found}")


@pytest.mark.parametrize("src, shape", [
    ('f"x {proc.stderr}"', "f-string"),
    ('f"x {proc.stderr.decode(\'utf-8\', \'replace\').strip()}"', "f-string"),
    ('f"x {(proc.stderr or \'\').strip()}"', "f-string"),
    ('"x: " + run.stderr.decode("utf-8")', "concat"),
    ('proc.stdout + " tail"', "concat"),
    ("proc.stderr[:60]", "slice"),
    ('(proc.stderr or "").strip()[-2000:]', "slice"),
    ('def f(proc):\n    out = (proc.stdout or "").strip()\n    raise E(f"x {out[:300]}")', "slice"),
    ('def f(proc):\n    err = proc.stderr.decode()\n    raise E(f"x {err}")', "f-string"),
    # #4774: a line picked by hand, a decoder around it, two children's texts added
    ("proc.stderr.strip().splitlines()[0]", "line"),
    ('(proc.stderr or proc.stdout or "").strip().splitlines()[-1]', "line"),
    ('os.fsdecode(proc.stderr).split("\\n")[0]', "line"),
    ('def f(proc):\n    lines = proc.stderr.splitlines()\n    return lines[0]', "line"),
    ('def f(proc):\n    d = os.fsdecode(proc.stderr).strip().splitlines()\n    g(d[0])', "line"),
    ('(os.fsdecode(proc.stderr).splitlines() or [""])[0]', "line"),
    ('def f(proc):\n    s = child_text(proc.stderr)\n    g((s.split("\\n") or ["x"])[0])', "line"),
    ('f"x {os.fsdecode(proc.stderr)}"', "f-string"),
    ('f"x {child_text(proc.stderr)}"', "f-string"),
    ('f"x {(text + proc.stderr).strip()}"', "f-string"),
    ('def f(res):\n    t = res.stdout.decode()\n    e = res.stderr.decode()\n    w(f"x {(t + e).strip()}")',
     "f-string"),
    ('"; ".join(e.stderr_lines) or str(e)', "join"),
    ('" | ".join([str(self), *self.stderr_lines])', "join"),
    ('" ".join(proc.stderr.splitlines())', "join"),
    ("e.stderr_lines[0]", "line"),
    # #4774 (second blind review): lines derived from a child's, then joined
    ('"; ".join(ln.strip() for ln in e.stderr_lines)', "join"),
    ('def f(e):\n    why = [ln.strip() for ln in e.stderr_lines if g(ln)]\n    return "; ".join(["a"] + why)',
     "join"),
    ('"; ".join(["a"] + e.stderr_lines)', "join"),
    ('"; ".join(map(str.strip, e.stderr_lines))', "join"),
    ('"; ".join(child_lines(proc.stderr))', "join"),
])
def test_the_scan_sees(src: str, shape: str) -> None:
    assert [s for _, s in uncut_sites(ast.parse(src))] == [shape]


@pytest.mark.parametrize("src", [
    'f"x {printable_stderr(proc.stderr)}"',
    'f"x {peer_text(kubectl_message(proc.stderr))}"',
    '"x: " + printable_stderr(run.stderr)',
    'f"x {sys.stderr}"',
    'f"x {self.stdout}"',
    "json.loads(proc.stdout)",
    'proc.stdout + proc.stderr',
    'proc.stderr[0]',
    # a name holds a child's text in its own function only
    'def f(proc):\n    out = proc.stdout\ndef g(out):\n    return f"x {out}"',
    'def f(proc):\n    out = printable_stderr(proc.stdout)\n    return f"x {out}"',
    # #4774: a line through the one picker; lines read by a program, not shown
    'child_line(proc.stderr, last=True)',
    'f"x {child_line(proc.stderr or proc.stdout)}"',
    'any(ln.startswith("panic:") for ln in proc.stderr.splitlines())',
    'def f(text):\n    return text.splitlines()[0]',
    'fmt, _, prefix = proc.stdout.partition("\\n")',
    'modulus.split("=", 1)[1]',
    'peer_text("; ".join(e.stderr_lines))',
    '"\\n".join(printable_lines(e.stderr_lines))',
    '[ln for ln in e.stderr_lines if f in ln]',
    'peer_text("x: " + "; ".join(e.stderr_lines))',
    '"; ".join(peer_text(ln) for ln in e.stderr_lines)',
    '"; ".join(map(peer_text, e.stderr_lines))',
    'def f(e):\n    why = [peer_text(ln) for ln in e.stderr_lines]\n    return "; ".join(["a"] + why)',
    'def f(proc):\n    words = proc.stdout.decode().split()\n    return words[-1]',
    'def f(proc):\n    m = proc.stdout.decode()\n    return m.split("=", 1)[1]',
])
def test_the_scan_leaves(src: str) -> None:
    assert uncut_sites(ast.parse(src)) == []


# ── #4774: the exits the scan cannot see (a call wraps them) ────────────────
# Each pinned by what it shows: one line, cut by `_lib_label`, the right end kept.

sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ops"))
_LONG = "x" * 5000


def test_lib_compat_names_gits_first_line_cut(tmp_path, monkeypatch, capsys) -> None:
    """`require_git_project_root` shows git's refusal through `child_line`
    (imported where it is used: `_lib_compat` imports nothing of the repo's
    at import time), not a copy of the cut (#1538: one definition)."""
    import subprocess
    import _lib_compat
    import _lib_label
    stderr = ("fatal: " + _LONG + "\x1b[2J\nhint: y\n").encode()
    monkeypatch.setattr(_lib_compat, "require_project_root", lambda start: tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess(a[0], 128, b"", stderr))
    with pytest.raises(SystemExit):
        _lib_compat.require_git_project_root(tmp_path)
    said = capsys.readouterr().err
    assert _lib_label.child_line(stderr) in said and "hint" not in said, said[-80:]
    assert len(said) < 600, len(said)


def test_kubectl_reason_is_one_cut_line() -> None:
    import _lib_kubectl
    import _lib_label
    assert _lib_kubectl.kubectl_reason("error: boom \t\n") == "error: boom"
    said = _lib_kubectl.kubectl_reason("error: " + _LONG + "\n")
    assert said == _lib_label.peer_text("error: " + _LONG), said[-20:]


def test_kubectl_failure_names_its_last_line_cut(monkeypatch) -> None:
    import subprocess
    import _lib_kubectl
    import _lib_label
    stderr = "E1206 memcache.go:265] couldn't get\nerror: " + _LONG + "\x1b[2J\n"
    monkeypatch.setattr(_lib_kubectl, "kubectl_run", lambda *a, **k:
                        subprocess.CompletedProcess([], 1, "", stderr))
    with pytest.raises(_lib_kubectl.KubectlError) as caught:
        _lib_kubectl._answer("get", [], "read x", 5.0, kubeconfig=None)
    assert str(caught.value) == ("read x failed (exit 1): "
                                 + _lib_label.peer_text("error: " + _LONG + "\x1b[2J"))


def test_render_diff_keeps_the_file_da_guard_names_last() -> None:
    import _lib_tenant_values as tv
    import _render_diff
    e = tv.DaGuardError("da-guard served-values exited 2", 2,
                        "warn: a\n" + _LONG + " conf.d/bad file.yaml\n")
    failure = _render_diff._da_guard_failure(e, "served-values")
    assert failure.reason.endswith("conf.d/bad file.yaml"), failure.reason[-40:]
    assert len(failure.reason) < 300, len(failure.reason)


@pytest.mark.parametrize("stderr, said", [
    # confd-split: a heading, then the files and why, one a line below it
    ("da-guard confd-split: conf.d was not read whole, so nothing was written:\\n"
     "  broken.yaml: the exporter cannot read it\\033[2J\\n  b.yaml: too\\n",
     "nothing was written: broken.yaml: the exporter cannot read it?[2J b.yaml: too"),
    # longer than printable_stderr keeps: its end, the cut marked
    (f"start {_LONG}\\n  conf.d/the-file.yaml\\n", "x conf.d/the-file.yaml"),
    # only the line breaks fold: a name's own spaces (NBSP, runs) are kept
    ("  conf.d/a\\302\\240\\302\\240b  c.yaml: bad\\n", "exited 1: conf.d/a  b  c.yaml: bad"),
    # U+2028 breaks a line for a reader as LF does: it folds too
    ("conf.d/a.yaml: bad\\342\\200\\250line2\\n", "exited 1: conf.d/a.yaml: bad line2"),
])
def test_parse_tree_refusal_names_all_of_da_guards_words_bounded(tmp_path, stderr, said) -> None:
    """#4774: da-guard's words in one line, through printable_stderr (its end
    kept, at most CHILD_TEXT_MAX). Blind reviews found its end alone cut to
    200 (a panic lost its first line), then its first line alone
    (confd-split's files, on the lines below it, were dropped)."""
    import _lib_parse_tree
    fake = tmp_path / "da-guard"
    fake.write_text(f"#!/bin/sh\nprintf '{stderr}' >&2\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(_lib_parse_tree.InputRefused) as caught:
        _lib_parse_tree._run_stdout(["parse-tree"], str(fake), 10.0)
    text = str(caught.value)
    assert text.endswith(said), text[-90:]
    assert len(text.splitlines()) == 1 and len(text) < 4200, len(text)
    if len(stderr) > 4000:
        assert "earlier characters not shown)" in text, text[:120]


def test_consumer_read_reasons_are_cut() -> None:
    """#4774 (blind review): a reader's refusal shown in one line, or in lines."""
    import _lib_consumer_read as c
    import _lib_label
    e = c.ConsumerReadError("da-crdecode exited 2", ["error: " + _LONG + "\x1b[2J", "more"])
    lines = _lib_label.printable_lines(e.stderr_lines)
    assert e.reason() == "; ".join(lines) and e.reason().endswith("?[2J; more")
    assert e.detail() == "da-crdecode exited 2 | " + " | ".join(lines)
    assert "\x1b" not in e.reason() and len(e.reason()) < 4200, len(e.reason())
    assert "earlier characters not shown)" in e.reason(), e.reason()[:80]
    # a reader's line — a long path, why, kubectl's words — shown whole (#4774:
    # any 200-character cut of it dropped one of the three)
    line = "/" + "p" * 150 + "/a.yaml: the document is array, not a mapping (kubectl: cannot unmarshal)"
    assert c.ConsumerReadError("x", [line]).reason() == line
    assert c._reason(e) == e.reason() and c._reason(c.ConsumerReadError("x")) == "x"
    shown = c.error_text(e).split("\n")
    assert shown[0] == "da-crdecode exited 2" and shown[-1] == "  more", shown[-1]
    assert all("\x1b" not in ln for ln in shown) and len(c.error_text(e)) < 4200
    assert c.error_text(c.ConsumerReadError("x", ["", "  "])) == "x"   # nothing to show: no line
    assert _lib_label.printable_lines([]) == [] == _lib_label.printable_lines(["\n"])
    import _lib_doc_yaml_inventory  # not shipped, so outside the scan: pinned here
    assert _lib_doc_yaml_inventory._refusal_detail(e) == e.reason()


def test_generator_service_head_is_unborn_names_gits_words_cut() -> None:
    """#4774 (blind review): `_head_is_unborn`'s `said`, the same shape as the
    first refusal, was left uncut."""
    import generator_service as gs
    import _lib_label
    steps = gs._repo_judgement("git", "/r")
    next(steps)
    steps.send((0, b"sha1\n\n", b"", False))          # object format, no prefix
    steps.send((1, b"", b"", False))                    # HEAD^{commit}: none
    steps.send((128, b"", b"fatal: " + _LONG.encode() + b"\n", False))  # symbolic-ref
    with pytest.raises(gs.RepoRefused) as caught:       # HEAD^{commit} once more: none
        steps.send((1, b"", b"", False))
    assert _lib_label.peer_text("fatal: " + _LONG) in str(caught.value), str(caught.value)[-80:]


def test_generator_service_refuses_repo_naming_gits_words_cut() -> None:
    import generator_service as gs
    import _lib_label
    steps = gs._repo_judgement("git", "/r")
    next(steps)
    with pytest.raises(gs.RepoRefused) as caught:
        steps.send((128, b"", b"fatal: " + _LONG.encode() + b"\n\x1b[2J", False))
    assert str(caught.value) == "--repo /r: " + _lib_label.peer_text("fatal: " + _LONG + " \x1b[2J")


def test_render_diff_names_each_skipped_files_reason_cut(monkeypatch) -> None:
    """#4774 (second blind review): the lines naming the files da-guard skips."""
    import _lib_tenant_values as tv
    import _render_diff
    import _lib_label
    line = "W " + _LONG + " a.yaml: does not decode\x1b[2J"

    def refuse(*a, **k):
        raise tv.ParseFailedError("a.yaml", ValueError("x"), [line, "other"], parse_failed=["a.yaml"])
    monkeypatch.setattr(tv, "load_served_tree", refuse)
    with pytest.raises(_render_diff.RenderError) as caught:
        _render_diff.render_served("/nowhere", "HEAD")
    reason = caught.value.failure.reason
    assert reason.endswith("; " + _lib_label.peer_text(line, keep_end=True)), reason[-60:]


def test_validate_config_shows_da_guards_lines_cut(monkeypatch) -> None:
    import _lib_tenant_values as tv
    import validate_config as vc
    rep = tv.GuardReport([], 3, ["a.yaml"], [], 0, ["error: " + _LONG + "\x1b[2J", "  next"])
    monkeypatch.setattr(vc, "load_guard_report", lambda d: rep)
    details = vc.check_guard_errors("/nowhere")["details"]
    shown = [d for d in details if d.startswith(vc.DA_GUARD_PREFIX)]
    assert shown[-1] == vc.DA_GUARD_PREFIX + "  next", shown[-1]
    assert "\x1b" not in "".join(shown) and len("".join(shown)) < 4300, len("".join(shown))


@pytest.mark.parametrize("which", ["alertmanager", "prometheus"])
def test_onboard_platform_shows_a_readers_lines_cut(monkeypatch, which) -> None:
    import _lib_consumer_read
    import onboard_platform as op
    k8s = _lib_consumer_read.ConsumerReadError("k8s", ["k: " + _LONG])
    monkeypatch.setattr(op, "_config_text", lambda *a, **k: ("x", False, k8s))

    def refuse(*a, **k):
        raise _lib_consumer_read.ConsumerReadError("refused", ["error: " + _LONG + "\x1b[2J"])
    monkeypatch.setattr(_lib_consumer_read, f"{which}_config", refuse)
    with pytest.raises(op.ConsumerConfigError) as caught:
        getattr(op, f"parse_{which}_config")("/x")
    lines = caught.value.detail_lines
    assert all("\x1b" not in ln and len(ln) <= 4000 for ln in lines), [len(ln) for ln in lines]
    assert any(ln.startswith("… (") for ln in lines), lines[0][:60]
