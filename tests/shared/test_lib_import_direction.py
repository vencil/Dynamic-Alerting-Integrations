"""共用函式庫的依賴方向：`scripts/tools/_lib_*.py` 不往上 import 工具。

兩道閘門，都讀 AST（函式內的 lazy import 也算——lazy 只是延後，依賴仍在）：

1. 沒有 `_lib_*.py` import `scripts/tools/ops/` 底下的模組。工具依賴函式庫，
   反過來就是函式庫被工具的 CLI 細節綁住（以前 `_lib_parse_tree`／
   `_lib_tenant_values` 經 `ops/guard_dispatch` 取 da-guard 的解析、
   `_lib_key_verdict` import `ops/policy_engine`；現在分別在
   `_lib_godispatch.DA_GUARD` 與 `_lib_policy_rules`）。
2. `_lib_*` 之間的 import cycle 只准是下面列出的那幾個，且一個都不准變大；
   `_lib_confd` 不得在任何 cycle 裡（它與 `_lib_parse_cache` 曾互相 import；
   `warn_skipped_nested_carriers` 搬進 `_lib_confd` 後，`_lib_parse_cache` 不再
   import 它）。

兩份例外清單都只減不增：列了卻已不成立的也是紅，逼人把它刪掉。
"""
from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "scripts" / "tools"

#: (函式庫, 它 import 的 ops 模組) → 為何還留著。只減不增。
LIB_TO_OPS_EXCEPTIONS = {
    ("_lib_exporter_presence", "_registry_lib"):
        "repo 內工具專用（不進 da-tools 映像），讀 threshold registry；registry 的讀取在 "
        "ops/_registry_lib.py（2.6k 行、onboarding 工具共用），搬下來是另一件事",
}

#: 現存的 `_lib_*` import cycle（強連通分量，含 lazy import）。只減不增：
#: 拆掉一條邊讓某個 cycle 變小或消失時，這裡要跟著改成新的樣子。
KNOWN_CYCLES = frozenset({
    frozenset({"_lib_atomic_write", "_lib_output"}),
    frozenset({"_lib_io", "_lib_parse_cache", "_lib_parse_tree", "_lib_validation"}),
})


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            out.add(n.module.split(".")[0])
    return out


def _libs() -> dict[str, set[str]]:
    return {p.stem: _imports(p) for p in sorted(TOOLS.glob("_lib_*.py"))}


def lib_to_ops_edges(libs: dict[str, set[str]]) -> set[tuple[str, str]]:
    ops = {p.stem for p in (TOOLS / "ops").glob("*.py")}
    return {(lib, mod) for lib, mods in libs.items() for mod in mods & ops}


def cycles(libs: dict[str, set[str]]) -> set[frozenset[str]]:
    """The strongly connected components of more than one module (Tarjan)."""
    graph = {lib: mods & libs.keys() for lib, mods in libs.items()}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    found: set[frozenset[str]] = set()

    def visit(v: str) -> None:
        index[v] = low[v] = len(index)
        stack.append(v)
        on_stack.add(v)
        for w in sorted(graph[v]):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = set()
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.add(w)
                if w == v:
                    break
            if len(comp) > 1:
                found.add(frozenset(comp))

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return found


def test_no_lib_imports_an_ops_module():
    edges = lib_to_ops_edges(_libs())
    new = sorted(edges - LIB_TO_OPS_EXCEPTIONS.keys())
    assert not new, (
        f"函式庫 import 了 scripts/tools/ops 的模組: {new}。把它要的那塊搬進 _lib_*"
        "（例：da-guard 的解析在 _lib_godispatch.DA_GUARD），不要讓函式庫依賴工具。")
    stale = sorted(LIB_TO_OPS_EXCEPTIONS.keys() - edges)
    assert not stale, f"例外已不成立，從 LIB_TO_OPS_EXCEPTIONS 刪掉: {stale}"


def test_lib_import_cycles_only_shrink():
    found = cycles(_libs())
    assert found == KNOWN_CYCLES, (
        f"_lib_* 的 import cycle 變了。\n  現在: {sorted(map(sorted, found))}\n"
        f"  清單: {sorted(map(sorted, KNOWN_CYCLES))}\n"
        "新的或變大的 cycle：拆掉那條 import；變小或消失：把 KNOWN_CYCLES 改成現況。")
    for comp in found:
        assert "_lib_confd" not in comp, comp  # 它與 _lib_parse_cache 曾互相 import


def test_the_cycle_finder_sees_a_cycle():
    """閘門自己的反例：三個模組繞一圈是一個 cycle，自我 import 不算。"""
    libs = {"a": {"b"}, "b": {"c"}, "c": {"a", "os"}, "d": {"d", "a"}}
    assert cycles(libs) == {frozenset({"a", "b", "c"})}
