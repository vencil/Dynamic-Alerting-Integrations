"""#4626 第 3 項：出貨工具把子程序自己說的話給人看時，一律經過唯一的截法。

子程序（kubectl、git、openssl、helm、promtool …）的 stderr／stdout 是對端的
文字：長度沒有上限，原因多在尾端。給人看時只有兩條路：

- 多行：``_lib_label.printable_stderr``（留尾、標示省略、控制字元換成 ``?``）；
  kubectl 的再先經 ``_lib_kubectl.kubectl_message`` 去掉 client-go 的 log。
- 一行（表格欄、JSON detail）：``_lib_label.peer_text``（留頭、一行、200 字）。

本檔從出貨模組（映像的出貨集合，``_shipped_set.compute_tree()``，也就是
``build.sh`` 複製的那份）的 AST 找出繞過它們的三種形狀，必須為零，
不設豁免清單：

- **自截**：``<x>.stderr[...]``／``<x>.stdout[...]`` 的切片（各處各自截，長度與
  截哪一端都不一致）。
- **原樣內插**：f-string 的 ``{<x>.stderr}``。
- **原樣串接**：``"…" + <x>.stderr``。

``<x>.stderr`` 也包含它後面接 ``.decode()``／``.strip()`` 系列，以及
``(<x>.stderr or "")`` 這種寫法，以及同一個函式裡被指派過這些值的變數名
（``out = (proc.stdout or "").strip()``；不看流程，指派過一次就整個函式都算）。
``sys.stderr``、``self.stdout`` 不算（不是子程序的輸出）。

已知盲點（構造上如此）：包進任何函式呼叫都算過（``f"{str(proc.stderr)}"``
不會被抓：述詞認的是形狀，不認是哪個函式）；不是由 ``.stderr``／``.stdout``
指派、而是從函式回傳值或 tuple 解開的名字（``generator_service`` 的
``rc, out, err = …``；``_lib_tenant_values`` 的 ``stderr = _stderr_text(…)`` 屬於
「包進函式呼叫」）；``+=``、``:=``、條件式（``a if c else proc.stderr``）、
``for line in proc.stderr.splitlines()`` 這類指派；``.splitlines()`` 後索引
（``lines[0]``：``_lib_compat`` 的 git 首行即此形狀，該模組刻意只依賴 stdlib、
被單獨複製進 workflow，不改；``_render_diff._last_line`` 也是，da-guard 把要修的
檔名放在行尾，留頭的 ``peer_text`` 會截掉它，不改）；先 ``.replace()`` 再切片；
``CalledProcessError.output``；屬性與跨函式的傳遞；以讀取上限截斷的
（``fh.read(N)``）；``.format()``、``%``；``str.join``；出貨清單以外的模組
（``dx/``、多數 ``lint/``）。給程式解析的讀法（``json.loads``、regex、``in``）
本來就不是顯示，不在形狀內。

已知誤抓（同樣因為不看流程與範圍）：重新指派成截過的值（``out =
printable_stderr(out)``）、lambda 參數或 comprehension 變數與它同名、給程式解析
的切片（``out[:4] == "JSON"``）。出貨樹目前零誤抓；遇到時改名，不設豁免。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "scripts" / "tools"
sys.path.insert(0, str(TOOLS / "lint"))
import _shipped_set  # noqa: E402  (what build.sh copies)

_CHAIN = frozenset({"decode", "strip", "rstrip", "lstrip"})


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
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return any(_child_output(v, names) for v in node.values)
    return False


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


def _held_names(scope: ast.AST) -> "frozenset[str]":
    """Every plain name assigned a child's text anywhere in *scope*
    (``out = (proc.stdout or "").strip()``), to a fixed point. Not by flow:
    a name once assigned one holds one throughout its scope."""
    names: "set[str]" = set()
    while True:
        more = {t.id for n in _own_nodes(scope)
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None
                and _child_output(n.value, frozenset(names))
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
                if isinstance(t, ast.Name)}
        if more <= names:
            return frozenset(names)
        names |= more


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
        for n in _own_nodes(scope):
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice) \
                    and _child_output(n.value, names):
                found.add((n.lineno, "slice"))
            elif isinstance(n, ast.FormattedValue) and _child_output(n.value, names):
                found.add((n.lineno, "f-string"))
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) and (
                    (_child_output(n.left, names) and _text(n.right))
                    or (_child_output(n.right, names) and _text(n.left))):
                found.add((n.lineno, "concat"))
    return sorted(found)


def _shipped() -> list[str]:
    return sorted(p for p in _shipped_set.compute_tree().tool_paths() if p.endswith(".py"))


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
        "_lib_label.printable_stderr (lines; kubectl's through _lib_kubectl.kubectl_message) "
        f"or _lib_label.peer_text (one line): {found}")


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
])
def test_the_scan_leaves(src: str) -> None:
    assert uncut_sites(ast.parse(src)) == []
