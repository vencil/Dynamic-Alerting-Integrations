#!/usr/bin/env python3
"""check_build_completeness.py — da-tools 映像出貨集合的完整性檢查。

出貨清單不再手寫：`scripts/tools/lint/_shipped_set.py` 從 entrypoint.py 的
COMMANDS 表（每列的 script）＋ NON_COMMAND_ENTRIES 出發，沿 scripts/tools 內的
import 閉包展開，再加上模組自己宣告的 `SHIPS_WITH`（同目錄讀的資料檔、以路徑
載入的模組），build.sh 照它的輸出複製。本檢查守的是那個機制本身：

  1. 出貨集合算得出來 — 每個命令的 script 恰好解析到一個檔、每個 import
     不歧義、每個 SHIPS_WITH 是字面 tuple 且指向存在的檔、攤平後沒有兩個檔
     同名（否則 `_shipped_set.ShippedSetError`，逐條列出）。
  2. build.sh 照它複製 — build.sh 呼叫 `_shipped_set.py`，且不再有手寫的
     `TOOL_FILES=(` / `REPO_DATA_FILES=(` 陣列（第二份清單會悄悄與計算結果
     分岔，這正是它被取代的原因）。
  3. 版面深度 — 出貨的每支 .py 不得靠「數上去幾層」定位 repo 內的東西
     （#1494、#1501、#1503；映像攤平後只有 3 個祖先）。

原本的雙向比對（COMMAND_MAP ↔ TOOL_FILES）、底線 import 掃描與
REQUIRED_DATA_FILES 對照都由計算取代：漏列不再可能，因為沒有列。

用法:
    python3 scripts/tools/lint/check_build_completeness.py [--ci] [--json]
"""

import ast
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

from _lint_helpers import (
    BUILD_SH_PATH,
    ENTRYPOINT_PATH,
    REPO_ROOT,
    parse_command_map,
)
from _shipped_set import ShippedSetError, compute_tree

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

# Shipped tools live under scripts/tools/ (the shipped set's tool paths are
# relative to this dir; build.sh's cp flattens them into the image).
TOOLS_SRC = REPO_ROOT / "scripts" / "tools"

# 映像把每支工具攤平到 WORKDIR（Dockerfile `WORKDIR /opt/da-tools` + build.sh
# 的 `cp <src> tools/`），所以 `/opt/da-tools/x.py` 只有 3 個祖先
# （/opt/da-tools、/opt、/）→ 從 `__file__` 合法的上溯上限是 **2 層**
# （`.parent` ×2 ≡ `parents[1]` → `/opt`；第 3 層就是 `/`）。⛔ 這是層數，不是
# `parents[]` 的 index——`parents[N]` 是 N+1 層（#1503 盲點 1）。repo 佈局下
# 同一支檔案有 8~9 個，因此任何「數上去幾層」的寫法在兩種佈局下必然分岔，
# 而 repo 佈局會把它藏住。
MAX_IMAGE_ANCESTOR_INDEX = 2

# The hand-written lists build.sh used to carry. A second list beside the
# computed one drifts from it silently, so its return is an error.
_RETIRED_ARRAYS = ("TOOL_FILES", "REPO_DATA_FILES")
_SHIPPED_SET_CALL = "lint/_shipped_set.py"


def check_build_sh_uses_shipped_set(build_sh: Path = None) -> list:
    """build.sh copies the computed set, and lists no files by hand.

    ⛔ Read as text, so a mention in a comment would satisfy the first half;
    the second half is the one that matters (a list reintroduced beside the
    computation), and it anchors on an assignment at line start, the way
    `_lint_helpers.array_open_pattern` reads one.
    """
    src = (build_sh or BUILD_SH_PATH).read_text(encoding="utf-8-sig")
    errors = []
    calls = [ln for ln in src.split("\n")
             if _SHIPPED_SET_CALL in ln and not ln.lstrip().startswith("#")]
    if not calls:
        errors.append((
            "error",
            f"build.sh 沒有執行 {_SHIPPED_SET_CALL}：映像的檔案清單必須取自"
            f"計算結果，而不是另一份清單。"))
    for name in _RETIRED_ARRAYS:
        pattern = re.compile(
            r"^\s*(?:(?:local|declare|export|readonly|typeset)(?:\s+-\w+)*\s+)?"
            + re.escape(name) + r"\+?=\(", re.M)
        for m in pattern.finditer(src):
            line = src[:m.start()].count("\n") + 1
            errors.append((
                "error",
                f"build.sh:{line} 又手寫了 `{name}` 陣列。出貨清單由 "
                f"scripts/tools/lint/_shipped_set.py 計算：新命令加 COMMANDS "
                f"一列、資料檔加在讀它的模組的 SHIPS_WITH。"))
    return errors


def check_shipped_set() -> "tuple[list, object]":
    """(errors, shipped set or None): each reason it cannot be computed."""
    try:
        return [], compute_tree(REPO_ROOT)
    except ShippedSetError as exc:
        return [("error", f"出貨集合算不出來：{p}") for p in exc.problems], None


class _Ascent(NamedTuple):
    """How far an expression rooted at ``__file__`` sits above the file.

    ``cur`` is the net level the expression ENDS at (``__file__`` is 0, its
    directory 1). ``peak`` is the highest level any step *inside this
    expression* reaches — the number that decides saturation, because
    ``os.path.join(d, "..", "..", "..", "rule-packs")`` ends one level lower
    than it climbed, and it is the climb that hits ``/``. A name looked up in
    the assignment table contributes its ``cur`` but NOT a peak: its own
    definition line is where its climb is reported, so every later use does
    not repeat the finding.
    """

    cur: int
    peak: int
    unknown: bool
    kinds: frozenset


_NO_PEAK = -1
# Callables that hand back (a form of) their first argument's path.
_PASSTHROUGH_FUNCS = frozenset({
    "abspath", "realpath", "normpath", "fspath", "str", "expanduser",
    "Path", "PurePath", "PosixPath", "PurePosixPath", "WindowsPath",
    "PureWindowsPath",
})
# Of those, the pathlib constructors also JOIN their further arguments.
_JOINING_CTORS = frozenset({
    "Path", "PurePath", "PosixPath", "PurePosixPath", "WindowsPath",
    "PureWindowsPath",
})
_OS_PATH_OWNERS = frozenset({"path", "posixpath", "ntpath", "osp"})


def _func_name(func: ast.AST) -> "str | None":
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_os_path_func(func: ast.AST, name: str) -> bool:
    """``os.path.<name>`` / ``path.<name>`` / a bare ``<name>`` import."""
    if isinstance(func, ast.Name):
        return func.id == name
    if not (isinstance(func, ast.Attribute) and func.attr == name):
        return False
    owner = func.value
    return ((isinstance(owner, ast.Attribute) and owner.attr == "path")
            or (isinstance(owner, ast.Name) and owner.id in _OS_PATH_OWNERS))


def _segment_steps(node: ast.AST) -> "list[int]":
    """Level changes one join argument makes: ``+1`` per ``..``, ``-1`` per name.

    ⛔ A segment this reader cannot evaluate (a variable, a ``*parts``) counts
    as **0**, not as a descent. Counting it as ``-1`` would let
    ``join(d, var, "..", "..", "..")`` net out below the threshold — i.e. the
    unknown would be spent in the permissive direction.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        steps = []
        for part in node.value.replace("\\", "/").split("/"):
            if part == "..":
                steps.append(1)
            elif part not in ("", "."):
                steps.append(-1)
        return steps
    if ((isinstance(node, ast.Attribute) and node.attr == "pardir")
            or (isinstance(node, ast.Name) and node.id == "pardir")):
        return [1]
    return [0]


def _apply_segments(base: _Ascent, segments) -> _Ascent:
    cur, peak, kinds = base.cur, base.peak, base.kinds
    for seg in segments:
        for step in _segment_steps(seg):
            cur += step
            if step > 0:
                # Only a CLIMB moves the peak: descending from an inherited
                # level is not this expression reaching it.
                kinds = kinds | {"chain"}
                peak = max(peak, cur)
    return _Ascent(cur, peak, base.unknown, kinds)


def _climb(base: _Ascent, levels: int, kind: str) -> _Ascent:
    cur = base.cur + levels
    return _Ascent(cur, max(base.peak, cur), base.unknown,
                   base.kinds | {kind})


def _evaluate_ascent(node: ast.AST, names: dict) -> "_Ascent | None":
    """Where *node* sits relative to ``__file__``, or None if it is not rooted there.

    Rooted means: built from ``__file__`` itself or from a name whose
    assignment this scan already evaluated (``names``). Four spellings climb:
    ``parents[N]`` (N+1 levels), ``.parent``, ``dirname(...)``, and a literal
    ``..`` / ``os.pardir`` join segment (``os.path.join``, ``joinpath``,
    ``Path(a, b)``, the ``/`` operator).
    """
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return _Ascent(0, 0, False, frozenset())
        entry = names.get(node.id)
        if entry is None:
            return None
        return _Ascent(entry.cur, _NO_PEAK, False, entry.kinds)
    if isinstance(node, ast.Attribute):
        if node.attr == "parent":
            base = _evaluate_ascent(node.value, names)
            return None if base is None else _climb(base, 1, "chain")
        return None
    if isinstance(node, ast.Subscript):
        target = node.value
        if not (isinstance(target, ast.Attribute) and target.attr == "parents"):
            return None
        base = _evaluate_ascent(target.value, names)
        if base is None:
            return None
        idx = node.slice
        if isinstance(idx, ast.Constant) and isinstance(idx.value, int):
            # ⛔ parents[N] is N+1 levels: parents[0] is already the directory.
            return _climb(base, idx.value + 1, "index")
        return _Ascent(base.cur, base.peak, True, base.kinds | {"index"})
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        base = _evaluate_ascent(node.left, names)
        return None if base is None else _apply_segments(base, [node.right])
    if not isinstance(node, ast.Call):
        return None

    func = node.func
    if _is_os_path_func(func, "dirname"):
        base = _evaluate_ascent(node.args[0], names) if node.args else None
        return None if base is None else _climb(base, 1, "chain")
    if _is_os_path_func(func, "join") and node.args:
        base = _evaluate_ascent(node.args[0], names)
        return None if base is None else _apply_segments(base, node.args[1:])
    if isinstance(func, ast.Attribute) and func.attr == "joinpath":
        base = _evaluate_ascent(func.value, names)
        return None if base is None else _apply_segments(base, node.args)
    name = _func_name(func)
    if name in _PASSTHROUGH_FUNCS and node.args:
        base = _evaluate_ascent(node.args[0], names)
        if base is not None:
            if name in _JOINING_CTORS:
                return _apply_segments(base, node.args[1:])
            return base
    if isinstance(func, ast.Attribute):
        # A method on a rooted path (`.resolve()`, `.absolute()`, …) keeps it.
        base = _evaluate_ascent(func.value, names)
        if base is not None:
            return base
    # ⛔ Any other call that takes a rooted argument is assumed to hand it back
    # (the conservative reading: it keeps a climb inside visible rather than
    # letting an unmodelled wrapper launder it).
    for arg in node.args:
        base = _evaluate_ascent(arg, names)
        if base is not None:
            return base
    return None


_ASCENT_NODES = (ast.Attribute, ast.Subscript, ast.Call, ast.BinOp)


def _scan_depth(tree: ast.Module) -> "dict[int, _Ascent]":
    """Every line whose expression climbs past the image, with its worst ascent.

    Statements are visited IN ORDER per scope, so an assignment is known to
    the lines after it (``_THIS_DIR = os.path.dirname(__file__)`` then
    ``os.path.join(_THIS_DIR, "..", "..", "..")``). Functions are visited
    after their enclosing scope, seeded with that scope's final table —
    which is what they see when called.
    """
    worst: "dict[int, _Ascent]" = {}

    def emit(expr: ast.AST, names: dict) -> None:
        for n in ast.walk(expr):
            if not isinstance(n, _ASCENT_NODES):
                continue
            r = _evaluate_ascent(n, names)
            if r is None or not (r.unknown or r.peak > MAX_IMAGE_ANCESTOR_INDEX):
                continue
            prev = worst.get(n.lineno)
            if (prev is None or (r.unknown and not prev.unknown)
                    or (not prev.unknown and r.peak > prev.peak)):
                worst[n.lineno] = r

    def assign(stmt: ast.stmt, names: dict) -> None:
        if isinstance(stmt, ast.Assign):
            targets, value = stmt.targets, stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            targets, value = [stmt.target], stmt.value
        else:
            return
        r = _evaluate_ascent(value, names)
        for t in targets:
            if not isinstance(t, ast.Name):
                continue
            if r is None:
                names.pop(t.id, None)
            else:
                names[t.id] = r

    def visit(stmts, names: dict, funcs: list) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs.append(stmt)
                continue
            if isinstance(stmt, ast.ClassDef):
                visit(stmt.body, dict(names), funcs)
                continue
            for _, value in ast.iter_fields(stmt):
                items = value if isinstance(value, list) else [value]
                if items and all(isinstance(i, ast.stmt) for i in items):
                    visit(items, names, funcs)
                    continue
                for item in items:
                    if isinstance(item, (ast.excepthandler, ast.match_case)):
                        visit(item.body, names, funcs)
                    elif isinstance(item, ast.withitem):
                        emit(item.context_expr, names)
                    elif isinstance(item, ast.expr):
                        emit(item, names)
            assign(stmt, names)

    module_names: dict = {}
    pending: list = []
    visit(tree.body, module_names, pending)
    scopes = [(fn, module_names) for fn in pending]
    while scopes:
        fn, outer = scopes.pop()
        local = dict(outer)
        inner: list = []
        visit(fn.body, local, inner)
        scopes.extend((f, local) for f in inner)
    return worst


def _ascent_kind(kinds: frozenset) -> str:
    """Which spelling produced the ascent: ``index`` / ``chain`` / ``mixed``.

    ⛔ The CONSEQUENCE differs by spelling, not by scope, and the failure
    message has to say which one: ``parents[N]`` past the end raises
    ``IndexError`` (loud, wherever it sits), while a ``.parent`` chain, nested
    ``dirname`` or a ``..`` segment SATURATES at the filesystem root and
    returns a wrong path with no exception (quiet). An earlier version of this
    message keyed the consequence off module-vs-function scope, which is
    unrelated: a ``parents[N]`` inside a function still raises.
    """
    if "index" in kinds and "chain" in kinds:
        return "mixed"
    return "index" if "index" in kinds else "chain"


def check_layout_depth_assumptions(
    tool_rel_paths: set, tools_src: Path = None
) -> list:
    """出貨檔不得靠「數上去幾層」定位 repo 內的東西（#1494、#1501、#1503）。

    映像把每支工具攤平（``/opt/da-tools/x.py``，3 個祖先），repo 佈局下同一支
    有 8~9 個。任何 ``__file__`` 起算、上溯超過
    :data:`MAX_IMAGE_ANCESTOR_INDEX` 層的寫法，在 repo 測試裡永遠是對的，在
    客戶手上的映像裡永遠是錯的 —— 這正是本 repo 全套 5000+ 測試看不到
    ``_grar_validate.py`` 那一行的原因。

    ⚠️ **這是 best-effort 的補刀，不是完整的類別守衛。** 它認得四種上溯
    （``parents[N]`` / ``.parent`` 鏈 / 巢狀 ``dirname`` / 字面 ``..`` 段），
    而**與拼法無關**的那一支是 ``tests/ops/test_image_flat_layout.py``（實際
    import、實跑 ``--generate-observed-map``，任何拼法都躲不掉）。本規則的價值
    在於補「安靜飽和」那一半，代價是它只覆蓋建模過的拼法。

    ⛔ 三輪對抗式盲審實測出來的七個盲點，逐條標明現況（issue 1503）：

    1. **已關** — ``parents[N]`` 記成 **N+1** 層（``parents[2]`` ≡
       ``.parent`` ×3）。``test_legal_shapes_stay_green`` 原本把
       ``parents[2]`` 釘成合法，那一格已移到報錯側。
    2. **已關** — 鏈式 ``parents[1].parents[1]`` 逐段累加（2+2=4 層）。
    3. **已關（範圍內）** — 同一 scope 內**依序**追蹤 ``NAME = <rooted 運算式>``
       賦值（module scope 與函式 scope 皆然，函式以外層 scope 的最終表為起點），
       所以 ``_THIS_DIR = os.path.dirname(__file__)`` 之後的
       ``os.path.join(_THIS_DIR, "..", "..", "..")`` 會被算成 4 層。
       **知情保留**：跨模組（``from x import _THIS_DIR``）、屬性
       （``self.root``）、函式參數、tuple 解構、``global`` 回寫、``AugAssign``
       不追——它們需要的是資料流分析，而本規則刻意維持單檔、單趟 AST。
    4. **已關（範圍內）** — 字面 ``".."`` / ``os.pardir`` 段在
       ``os.path.join`` / ``joinpath`` / ``Path(a, b, …)`` / ``p / ".."`` 中
       計為上溯，``"../.."`` 這類複合字串逐段拆開；一般名稱段計為下探，而
       ``peak``（途中爬到的最高點）才是判決依據。**知情保留**：非字面段
       （變數、``*parts``）計為 0——既不上也不下，刻意不往寬鬆方向花掉未知；
       字串拼接（``d + "/.."``、f-string）不計，出貨檔今天零處（改寫成
       ``os.path.join`` 即落回範圍內）。
    5. **知情保留** — ``Path(*p.parts[:-4])`` 這類切片不計數。要建模得模擬
       序列運算；今天出貨檔零處，觸發條件是第一處出現——屆時它仍逃不過
       ``test_image_flat_layout`` 的實跑，只是安靜的那一半要靠那支測試的
       具體斷言。
    6. **知情保留** — ``try/except IndexError`` 包起來的 ``parents[N]`` 仍會
       被報。捕到例外不代表退路正確（#1494 那種退到常數的退路正是 fail-open），
       而誤紅的代價是改寫成「找檔案」，那本來就是正解。
    7. **已關** — 隨第 1 條一起關：``parents[2]`` 與 ``.parent`` ×3 現在判決
       相同，把一種改寫成另一種不再是轉綠路。

    ⛔ **本規則在 CI 有兩個執行點**：``ci.yml`` Lint job 的
    ``pre-commit run build-completeness-check --all-files``（issue 1503 接上，
    先前 47 條 ``pre-commit run`` 裡沒有它），以及
    ``tests/lint/test_check_build_completeness.py`` 的 repo-level 迴歸
    （``test_actual_repo_has_no_depth_assumptions`` 與 ``TestRepoSmoke``，由
    ``python-tests-run`` 帶到）。後者仍是必要的：新規則若只加在 hook 側、
    twin 沒跟上，hook 的 ``files:`` 過濾可能讓它在 PR 上不觸發。

    Returns:
        list of (severity, message) tuples
    """
    tools_src = TOOLS_SRC if tools_src is None else tools_src
    errors = []
    for rel in sorted(tool_rel_paths):
        if not rel.endswith(".py"):
            continue
        src_path = tools_src / rel
        # ⛔ 「不存在」與「存在但驗不了」是兩個問題，這裡只管後者。
        # 出貨集合裡不存在的檔案由 _shipped_set 自己報（ShippedSetError），
        # 在這裡重複報會讓本規則對合成 fixture 誤紅——而誤紅正是守衛被刪掉
        # 的原因。
        if not src_path.is_file():
            continue
        try:
            # utf-8-sig, not utf-8: a BOM is invisible to Python's own import
            # machinery but makes `ast.parse` raise on U+FEFF, so a perfectly
            # runnable tool (saved by a Windows editor, which this repo has)
            # would be reported as unverifiable.
            tree = ast.parse(src_path.read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            errors.append((
                "error",
                f"{rel}: 檔案在，但解析失敗（{type(exc).__name__}: {exc}），"
                f"無法確認它有沒有做佈局深度假設。"
            ))
            continue
        # innermost def/class per line → module scope is "no enclosing scope"
        enclosing = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                for ln in range(node.lineno,
                                (node.end_lineno or node.lineno) + 1):
                    enclosing.setdefault(ln, True)
        for lineno, r in sorted(_scan_depth(tree).items()):
            where = "函式內" if lineno in enclosing else "module scope"
            how = ("上溯層數不是字面常數，無法驗證"
                   if r.unknown else f"從 __file__ 上溯 {r.peak} 層")
            # ⛔ 後果由**拼法**決定，不是由 scope 決定。
            consequence = {
                "index": "超出範圍時 IndexError（module scope 就是 import 期死）",
                "chain": "不會拋錯，飽和在檔案系統根目錄——安靜地算出錯的路徑",
                "mixed": "視實際運算順序而定：可能 IndexError，也可能安靜飽和",
            }[_ascent_kind(r.kinds)]
            errors.append((
                "error",
                f"{rel}:{lineno} ({where}) {how}，"
                f"但映像攤平後只有 {MAX_IMAGE_ANCESTOR_INDEX + 1} 個祖先 → "
                f"{consequence}。改成「找檔案」而不是「數層數」"
                f"（見 _lib_compat.find_project_root）。"
            ))
    return errors


def format_text_report(errors: list, command_map: dict, shipped: set) -> str:
    """格式化文字報告。"""
    lines = []
    lines.append("=" * 60)
    lines.append("da-tools 映像出貨集合檢查")
    lines.append("=" * 60)
    lines.append(f"COMMANDS: {len(command_map)} 命令")
    lines.append(f"出貨檔案（計算所得）: {len(shipped)} 檔案")
    lines.append("")

    err_count = sum(1 for s, _ in errors if s == "error")
    warn_count = sum(1 for s, _ in errors if s == "warning")

    if not errors:
        lines.append("✓ 出貨集合算得出來、build.sh 照它複製、沒有版面深度假設。")
    else:
        for severity, msg in errors:
            prefix = "✗ ERROR" if severity == "error" else "⚠ WARNING"
            lines.append(f"  {prefix}: {msg}")
        lines.append("")
        lines.append(f"總計: {err_count} 錯誤, {warn_count} 警告")

    return "\n".join(lines)


def json_document(errors: list, command_map: dict, shipped: set) -> dict:
    """The --json document (run() encodes it, #3216)."""
    return {
        "check": "build-completeness",
        "command_map_count": len(command_map),
        "shipped_count": len(shipped),
        "errors": [{"severity": s, "message": m} for s, m in errors],
        "pass": not any(s == "error" for s, _ in errors),
    }


def main():
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="da-tools 映像出貨集合檢查（計算所得的清單 + build.sh + 版面深度）")
    parser.add_argument("--ci", action="store_true",
                        help="CI 模式: 有 error 時 exit 1")
    parser.add_argument("--json", action="store_true",
                        help="JSON 格式輸出")
    args = parser.parse_args()

    if not ENTRYPOINT_PATH.is_file():
        print(f"ERROR: entrypoint.py 不存在: {ENTRYPOINT_PATH}",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    if not BUILD_SH_PATH.is_file():
        print(f"ERROR: build.sh 不存在: {BUILD_SH_PATH}",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    command_map = parse_command_map(ENTRYPOINT_PATH)
    errors = check_build_sh_uses_shipped_set(BUILD_SH_PATH)
    shipped_errors, shipped = check_shipped_set()
    errors += shipped_errors
    files = set(shipped.files) if shipped is not None else set()
    if shipped is not None:
        errors += check_layout_depth_assumptions(set(shipped.tool_paths()))

    has_errors = any(s == "error" for s, _ in errors)
    status = EXIT_VIOLATION if args.ci and has_errors else EXIT_OK
    if args.json:
        return Report(json_document(errors, command_map, files), status)
    print(format_text_report(errors, command_map, files))
    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
