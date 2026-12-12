"""`--json` 只有一個定義：`_lib_exitcodes.add_json_arg`。

ops 工具（與映像帶的 dx/lint 工具）不再各自手寫
`add_argument("--json", action="store_true", ...)`：旗標的形狀（store_true、
dest 慣例）在一處，工具只給自己的說明文字（`help_text`）與既有的 `dest`。
說明文字不統一——那是使用者看得到的輸出，重構不改。
"""
from __future__ import annotations

import ast
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "scripts" / "tools"
#: 映像帶、但不在 ops/ 底下的工具。
_ALSO = ("dx/tenant_verify.py", "lint/check_rulepack_sync.py")


def hand_written_json_flags(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [n.lineno for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "add_argument"
            and any(isinstance(a, ast.Constant) and a.value == "--json" for a in n.args)]


def test_no_tool_hand_writes_the_json_flag():
    files = sorted(TOOLS.glob("ops/*.py")) + [TOOLS / p for p in _ALSO]
    found = [f"{p.relative_to(TOOLS).as_posix()}:{ln}" for p in files
             for ln in hand_written_json_flags(p)]
    assert not found, ("--json 用 _lib_exitcodes.add_json_arg(parser, <說明>, dest=...) 加，"
                       f"不要手寫: {found}")


def test_the_finder_sees_a_hand_written_flag(tmp_path):
    p = tmp_path / "t.py"
    p.write_text('p.add_argument(\n    "--json", action="store_true")\np.add_argument("--jsonx")\n',
                 encoding="utf-8")
    assert hand_written_json_flags(p) == [1]
