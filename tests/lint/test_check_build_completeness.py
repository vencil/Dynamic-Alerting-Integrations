"""Tests for scripts/tools/lint/check_build_completeness.py.

這支 lint 原本做 COMMAND_MAP ↔ build.sh TOOL_FILES 的雙向比對、底線 import
配對、模組 ↔ 資料檔配對（REQUIRED_DATA_FILES）。那三份手寫清單已經被
``scripts/tools/lint/_shipped_set.py`` 的計算取代（入口集合 → import 閉包 →
SHIPS_WITH），所以「清單漏了一檔」這一類在構造上不存在；計算本身的測試在
``tests/lint/test_shipped_set.py``。

本檔留下的是 lint 現在還在守的事：

  - build.sh 照計算結果複製，且沒有把手寫陣列加回來
    （``check_build_sh_uses_shipped_set``）
  - 出貨集合算不出來時是一筆 error，不是 traceback（``check_shipped_set``）
  - 出貨檔沒有「數上去幾層」的版面深度假設（``check_layout_depth_assumptions``）
  - 報告格式、``--json`` 文件、exit code、repo 級迴歸
  - 舊 tag 用的 build.sh 陣列 reader（``TestBuildShArrayReaderMatchesBash``；
    ``check_image_pin_capability`` 讀舊 tag 的 build.sh 時仍靠它）
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_build_completeness.py"

# Add the lint dir to sys.path so the script's `from _lint_helpers import …`
# works when we exec it via importlib.
_LINT_DIR = str(REPO_ROOT / "scripts" / "tools" / "lint")
if _LINT_DIR not in sys.path:
    sys.path.insert(0, _LINT_DIR)

_spec = importlib.util.spec_from_file_location("check_build_completeness", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["check_build_completeness"] = mod
_spec.loader.exec_module(mod)
from _lib_exitcodes import emit_result, encode_json  # noqa: E402  (#3216)


# ============================================================
# Helpers
# ============================================================


def _write(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


_GOOD_BUILD_SH = """#!/bin/bash
SHIPPED="$(python3 "$TOOLS_SRC/lint/_shipped_set.py")" || exit 1
printf '%s\\n' "$SHIPPED" | while IFS= read -r rel; do cp "$rel" .; done
"""

_ENTRYPOINT = """from typing import NamedTuple


class Cmd(NamedTuple):
    script: str
    stage: str
    zh: str
    en: str


STAGES = {"g": ("G", "組", "Group")}
COMMANDS = {
    "a": Cmd("a.py", "g", "甲", "A"),
}
"""


def _make_entrypoint(tmp_path: Path) -> Path:
    f = tmp_path / "entrypoint.py"
    _write(f, _ENTRYPOINT)
    return f


def _make_build_sh(tmp_path: Path, body: str = _GOOD_BUILD_SH) -> Path:
    f = tmp_path / "build.sh"
    _write(f, body)
    return f


class _FakeShipped:
    """What main() reads off a ShippedSet: files and tool_paths()."""

    def __init__(self, files=("scripts/tools/a.py",)):
        self.files = tuple(files)

    def tool_paths(self):
        prefix = "scripts/tools/"
        return tuple(f[len(prefix):] for f in self.files
                     if f.startswith(prefix))


def _point_main_at(monkeypatch, tmp_path, build_sh_body=_GOOD_BUILD_SH,
                   shipped=None, problems=None):
    """Aim main() at a synthetic entrypoint/build.sh and a canned shipped set."""
    monkeypatch.setattr(mod, "ENTRYPOINT_PATH", _make_entrypoint(tmp_path))
    monkeypatch.setattr(mod, "BUILD_SH_PATH",
                        _make_build_sh(tmp_path, build_sh_body))

    def _compute(_root=None):
        if problems:
            raise mod.ShippedSetError(problems)
        return shipped or _FakeShipped()

    monkeypatch.setattr(mod, "compute_tree", _compute)
    # the layout scanner reads real files; the fake set names none that exist
    monkeypatch.setattr(mod, "TOOLS_SRC", tmp_path / "no-tools-here")


# ============================================================
# check_build_sh_uses_shipped_set
# ============================================================


class TestBuildShUsesShippedSet:
    """build.sh 照計算結果複製；手寫清單不得回來。"""

    _REAL = REPO_ROOT / "components" / "da-tools" / "app" / "build.sh"

    def _build_sh(self, tmp_path, extra):
        p = tmp_path / "build.sh"
        p.write_text(self._REAL.read_text(encoding="utf-8") + extra,
                     encoding="utf-8")
        return p

    def test_the_real_build_sh_is_clean(self):
        """正控制：今天的 build.sh 沒有違規，所以下面的紅不是背景噪音。"""
        assert mod.check_build_sh_uses_shipped_set(self._REAL) == []

    @pytest.mark.parametrize("extra,name", [
        ("\nTOOL_FILES=(\n  ops/_lib_brandnew.py\n)\n", "TOOL_FILES"),
        ("\nTOOL_FILES+=(\n  ops/_lib_brandnew.py\n)\n", "TOOL_FILES"),
        ("\ndeclare -a REPO_DATA_FILES=( k8s/x.yaml )\n", "REPO_DATA_FILES"),
        ("\n  local REPO_DATA_FILES+=( k8s/x.yaml )\n", "REPO_DATA_FILES"),
    ])
    def test_a_reintroduced_hand_list_is_an_error(self, tmp_path, extra, name):
        errors = mod.check_build_sh_uses_shipped_set(
            self._build_sh(tmp_path, extra))
        assert len(errors) == 1, errors
        severity, message = errors[0]
        assert severity == "error"
        assert f"`{name}`" in message
        assert "SHIPS_WITH" in message, "訊息要告訴人該改哪裡"

    def test_a_mention_of_the_array_is_not_an_error(self, tmp_path):
        """⛔ 反方向：守衛不能把「提及」當成「指派」。"""
        assert mod.check_build_sh_uses_shipped_set(self._build_sh(
            tmp_path, '\necho "TOOL_FILES=( ghost )"\n# TOOL_FILES=(\n')) == []

    def test_no_call_to_the_computation_is_an_error(self, tmp_path):
        p = _make_build_sh(tmp_path, "#!/bin/bash\ncp -r scripts/tools/* .\n")
        errors = mod.check_build_sh_uses_shipped_set(p)
        assert [s for s, _ in errors] == ["error"]
        assert "lint/_shipped_set.py" in errors[0][1]

    def test_a_commented_out_call_does_not_count(self, tmp_path):
        p = _make_build_sh(
            tmp_path, '#!/bin/bash\n# python3 "$T/lint/_shipped_set.py"\n')
        assert len(mod.check_build_sh_uses_shipped_set(p)) == 1


# ============================================================
# check_shipped_set
# ============================================================


class TestCheckShippedSet:

    def test_each_problem_becomes_an_error(self, monkeypatch):
        def _boom(_root=None):
            raise mod.ShippedSetError(["first cause", "second cause"])

        monkeypatch.setattr(mod, "compute_tree", _boom)
        errors, shipped = mod.check_shipped_set()
        assert shipped is None
        assert [s for s, _ in errors] == ["error", "error"]
        assert "first cause" in errors[0][1]
        assert "second cause" in errors[1][1]

    def test_the_real_tree_computes(self):
        errors, shipped = mod.check_shipped_set()
        assert errors == []
        assert "components/da-tools/app/entrypoint.py" not in shipped.files
        assert any(f.endswith("/_lib_exitcodes.py") for f in shipped.files)


# ============================================================
# format_text_report
# ============================================================


class TestFormatTextReport:

    def test_clean_report_has_success_marker(self):
        out = mod.format_text_report([], {"a": "a.py"}, {"scripts/tools/a.py"})
        assert "✓" in out
        assert "出貨集合算得出來" in out

    def test_error_report_has_error_prefix(self):
        errors = [("error", "boom")]
        out = mod.format_text_report(errors, {}, set())
        assert "✗ ERROR" in out
        assert "boom" in out
        assert "1 錯誤" in out
        assert "0 警告" in out

    def test_warning_report_has_warning_prefix(self):
        errors = [("warning", "noise")]
        out = mod.format_text_report(errors, {}, set())
        assert "⚠ WARNING" in out
        assert "noise" in out
        assert "1 警告" in out

    def test_counts_in_header(self):
        out = mod.format_text_report(
            [], {"a": "a.py", "b": "b.py"}, {"x/a.py", "x/b.py", "x/c.json"})
        assert "2 命令" in out
        assert "3 檔案" in out


# ============================================================
# json_document
# ============================================================


class TestFormatJsonReport:

    def test_clean_payload_passes(self):
        payload = mod.json_document([], {"a": "a.py"}, {"scripts/tools/a.py"})
        assert payload["check"] == "build-completeness"
        assert payload["command_map_count"] == 1
        assert payload["shipped_count"] == 1
        assert payload["errors"] == []
        assert payload["pass"] is True

    def test_error_payload_does_not_pass(self):
        errors = [("error", "boom"), ("warning", "noise")]
        payload = mod.json_document(errors, {}, set())
        # `pass` flag tracks errors only, not warnings.
        assert payload["pass"] is False
        assert len(payload["errors"]) == 2
        assert {e["severity"] for e in payload["errors"]} == {"error", "warning"}

    def test_warning_only_payload_passes(self):
        payload = mod.json_document([("warning", "noise")], {}, set())
        assert payload["pass"] is True

    def test_unicode_preserved(self):
        # Property: `ensure_ascii=False` keeps Chinese characters legible
        # in CI logs — run()'s one encoder (#3216).
        errors = [("error", "中文錯誤訊息")]
        s = encode_json(mod.json_document(errors, {}, set()))
        assert "中文錯誤訊息" in s
        assert "\\u" not in s


# ============================================================
# main — CLI / exit codes
# ============================================================


class TestMainCLI:

    def test_missing_entrypoint_exits_two(
        self, tmp_path, monkeypatch, capsys
    ):
        # Property: missing entrypoint.py is a CONFIG error (exit 2),
        # not a lint failure.
        monkeypatch.setattr(mod, "ENTRYPOINT_PATH", tmp_path / "nope.py")
        monkeypatch.setattr(mod, "BUILD_SH_PATH", tmp_path / "anywhere.sh")
        monkeypatch.setattr(sys, "argv", ["check_build_completeness"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 2
        assert "entrypoint.py" in capsys.readouterr().err

    def test_missing_build_sh_exits_two(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.setattr(mod, "ENTRYPOINT_PATH", _make_entrypoint(tmp_path))
        monkeypatch.setattr(mod, "BUILD_SH_PATH", tmp_path / "nope.sh")
        monkeypatch.setattr(sys, "argv", ["check_build_completeness"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 2
        assert "build.sh" in capsys.readouterr().err

    def test_clean_exits_zero(self, tmp_path, monkeypatch, capsys):
        _point_main_at(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["check_build_completeness", "--ci"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "出貨集合算得出來" in out
        assert "COMMANDS: 1 命令" in out

    def test_a_hand_list_in_build_sh_exits_one_with_ci(
        self, tmp_path, monkeypatch, capsys
    ):
        _point_main_at(monkeypatch, tmp_path, build_sh_body=(
            _GOOD_BUILD_SH + "TOOL_FILES=(\n  ops/x.py\n)\n"))
        monkeypatch.setattr(sys, "argv", ["check_build_completeness", "--ci"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 1
        assert "TOOL_FILES" in capsys.readouterr().out

    def test_an_uncomputable_set_exits_one_with_ci(
        self, tmp_path, monkeypatch, capsys
    ):
        """⛔ 算不出來是紅，不是「0 檔案、沒有錯」。"""
        _point_main_at(monkeypatch, tmp_path,
                       problems=["ops/x.py: SHIPS_WITH names a missing file"])
        monkeypatch.setattr(sys, "argv", ["check_build_completeness", "--ci"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 1
        assert "SHIPS_WITH names a missing file" in capsys.readouterr().out

    def test_errors_without_ci_exit_zero(self, tmp_path, monkeypatch):
        # Property: without `--ci`, errors are report-only.
        _point_main_at(monkeypatch, tmp_path, problems=["x"])
        monkeypatch.setattr(sys, "argv", ["check_build_completeness"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 0

    def test_json_flag_emits_parseable_json(
        self, tmp_path, monkeypatch, capsys
    ):
        _point_main_at(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["check_build_completeness", "--json"])
        assert emit_result(mod.main()) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["check"] == "build-completeness"
        assert payload["shipped_count"] == 1
        assert payload["pass"] is True


# ============================================================
# Repo-level smoke regression guard
# ============================================================


class TestRepoSmoke:

    def test_actual_repo_passes(self, monkeypatch):
        """The real entrypoint.py + build.sh + shipped set must pass the lint.

        Belt-and-suspenders alongside the pre-commit hook: the hook's
        ``files:`` filter can keep it from firing on a PR.
        """
        monkeypatch.setattr(sys, "argv", ["check_build_completeness", "--ci"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 0, "the repo fails its own build-completeness lint"


def _make_tool(tools_src: Path, rel: str, body: str) -> None:
    """Write a fake shipped tool at ``tools_src/<rel>`` with ``body``."""
    p = tools_src / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    _write(p, body)


class TestCheckLayoutDepthAssumptions:
    """#1494 — 出貨檔不得靠「數上去幾層」定位 repo 內的東西。

    映像把工具攤平到 ``/opt/da-tools/``（3 個祖先），repo 佈局有 8~9 個，
    所以這一類在 repo 測試裡永遠是綠的、在客戶手上永遠是壞的。
    """

    def test_module_scope_parents_index_is_error(self, tmp_path):
        # 這正是 #1494 的形狀：module scope、import 期就會 IndexError。
        _make_tool(tmp_path, "ops/t.py",
                   "from pathlib import Path\n"
                   "ROOT = Path(__file__).resolve().parents[3] / 'k8s'\n")
        errors = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)
        assert len(errors) == 1
        sev, msg = errors[0]
        assert sev == "error"
        assert "ops/t.py:2" in msg and "module scope" in msg

    def test_parent_chain_is_error_even_inside_a_function(self, tmp_path):
        """⛔ 安靜的那一種也要抓。

        ``.parent`` 鏈超過根目錄不會拋錯，它**飽和**在 ``/``，所以只斷言
        「import 不會爆」的守衛看不到它（實測：映像深度下 ``.parent`` 四次
        得到 ``/`` 而非例外）。這一格就是那個差別。
        """
        _make_tool(tmp_path, "dx/t.py",
                   "from pathlib import Path\n"
                   "def f():\n"
                   "    return Path(__file__).resolve()"
                   ".parent.parent.parent.parent\n")
        errors = mod.check_layout_depth_assumptions(
            {"dx/t.py"}, tools_src=tmp_path)
        assert len(errors) == 1
        assert "函式內" in errors[0][1]
        # ⛔ 後果必須由拼法決定：`.parent` 鏈飽和、不拋錯。訊息若說成
        # IndexError，讀到的人會低估（或高估）優先級。
        assert "不會拋錯" in errors[0][1] and "飽和" in errors[0][1]
        assert "IndexError" not in errors[0][1]

    def test_nested_dirname_counts_the_same(self, tmp_path):
        """巢狀 dirname 與 parents/.parent 同樣被計數。

        ⚠️ 這一格**不**證明「換拼法不是轉綠的路」——規則只認建模過的拼法。
        `".."` 段與 `_THIS_DIR` 賦值已由下方各格釘住（#1503）；仍繞得過的
        拼法逐條列在 `check_layout_depth_assumptions` 的 docstring 裡。
        """
        _make_tool(tmp_path, "ops/t.py",
                   "import os\n"
                   "ROOT = os.path.dirname(os.path.dirname(os.path.dirname(\n"
                   "    os.path.abspath(__file__))))\n")
        errors = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)
        assert len(errors) == 1

    def test_parents_index_message_says_indexerror_not_saturation(
        self, tmp_path
    ):
        """⛔ index 分支的訊息也要被釘住。

        盲審實測：把 `_ascent_kind` 整個塌成 `return "chain"`，
        `-k LayoutDepth` 全綠——也就是 index 與 mixed 兩個分支當時沒有任何
        斷言，`parents[3]`（#1494 原形）被報成「不會拋錯、安靜飽和」也不會
        有人發現，而那正是這項修正宣稱要防的誤導。
        """
        _make_tool(tmp_path, "ops/t.py",
                   "from pathlib import Path\n"
                   "ROOT = Path(__file__).resolve().parents[3]\n")
        msg = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)[0][1]
        assert "IndexError" in msg
        assert "飽和" not in msg

    def test_mixed_spelling_message_admits_it_depends(self, tmp_path):
        """兩種拼法混用時，後果取決於運算順序——訊息不得假裝確定。"""
        _make_tool(tmp_path, "ops/t.py",
                   "from pathlib import Path\n"
                   "ROOT = Path(__file__).resolve().parent.parents[2]\n")
        msg = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)[0][1]
        assert "視實際運算順序" in msg

    def test_non_literal_index_is_reported_not_waved_through(self, tmp_path):
        """讀不出來的 index 是「無法擔保」，不是「沒問題」（fail-closed）。"""
        _make_tool(tmp_path, "ops/t.py",
                   "from pathlib import Path\n"
                   "N = 3\n"
                   "ROOT = Path(__file__).resolve().parents[N]\n")
        errors = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)
        assert len(errors) == 1
        assert "不是字面常數" in errors[0][1]

    # ── #1503：docstring 七個盲點裡「已關」的那幾條，各自一格 ─────────────
    #
    # ⛔ 每一格只靠**一種**機制轉紅，所以撤回那一種機制就只有那一格轉綠——
    # 這是反事實能分辨「哪個機制在做事」的前提。

    @staticmethod
    def _levels(tmp_path, body):
        _make_tool(tmp_path, "ops/t.py", body)
        errors = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)
        return errors

    def test_parents_index_counts_n_plus_one(self, tmp_path):
        """盲點 1／7：`parents[2]` 是 3 層，與 `.parent` ×3 判決相同。"""
        by_index = self._levels(
            tmp_path, "from pathlib import Path\n"
                      "ROOT = Path(__file__).resolve().parents[2]\n")
        assert len(by_index) == 1 and "上溯 3 層" in by_index[0][1]
        by_chain = self._levels(
            tmp_path, "from pathlib import Path\n"
                      "ROOT = Path(__file__).resolve().parent.parent.parent\n")
        assert len(by_chain) == 1 and "上溯 3 層" in by_chain[0][1]

    def test_chained_parents_accumulate(self, tmp_path):
        """盲點 2：`parents[1].parents[1]` 是 2+2 = 4 層。"""
        errors = self._levels(
            tmp_path, "from pathlib import Path\n"
                      "ROOT = Path(__file__).parents[1].parents[1]\n")
        assert len(errors) == 1 and "上溯 4 層" in errors[0][1]

    @pytest.mark.parametrize("expr", [
        "os.path.join(os.path.dirname(__file__), '..', '..')",
        "os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)",
        "os.path.join(os.path.dirname(__file__), '../..')",
        "Path(__file__).parent.joinpath('..', '..')",
        "Path(__file__).parent / '..' / '..'",
        "Path(os.path.dirname(__file__), '..', '..')",
        # 非字面段計 0（不往寬鬆方向花掉未知）
        "os.path.join(os.path.dirname(__file__), sub, '..', '..')",
        # 判的是峰值不是淨值：爬到 3 再下探回 2 仍然碰過 `/`
        "os.path.join(os.path.dirname(__file__), '..', '..', 'rule-packs')",
    ])
    def test_literal_pardir_segments_count(self, tmp_path, expr):
        """盲點 4：字面 `..` / `os.pardir` 段計為上溯（不經任何賦值）。"""
        errors = self._levels(
            tmp_path, f"import os\nfrom pathlib import Path\nsub = 'x'\n"
                      f"ROOT = {expr}\n")
        assert len(errors) == 1, errors
        assert "上溯 3 層" in errors[0][1] and "飽和" in errors[0][1]

    def test_module_scope_assignment_is_followed(self, tmp_path):
        """盲點 3：隔一層賦值不再看不見（不含任何 `..`）。"""
        errors = self._levels(
            tmp_path, "from pathlib import Path\n"
                      "HERE = Path(__file__).resolve().parent\n"
                      "ROOT = HERE.parent.parent\n")
        assert len(errors) == 1 and "ops/t.py:3" in errors[0][1]
        assert "上溯 3 層" in errors[0][1]

    def test_function_scope_assignment_is_followed(self, tmp_path):
        """盲點 3（函式內）：區域變數同樣依序追蹤，且看得到 module 的名字。"""
        errors = self._levels(
            tmp_path, "import os\n"
                      "_THIS_DIR = os.path.dirname(__file__)\n"
                      "def f():\n"
                      "    here = os.path.dirname(_THIS_DIR)\n"
                      "    return os.path.dirname(here)\n")
        assert len(errors) == 1 and "ops/t.py:5" in errors[0][1]
        assert "函式內" in errors[0][1]

    def test_the_issue_1501_shape_is_caught(self, tmp_path):
        """⛔ 活體原形：`_THIS_DIR` + 三個 `".."`（賦值 + `..` 兩個機制合力）。

        只報定義那一行：用到 `_REPO_ROOT` 的後續各行不重複報，否則一個缺陷
        會變成十幾條訊息。
        """
        errors = self._levels(
            tmp_path,
            "import os\n"
            "_THIS_DIR = os.path.dirname(os.path.abspath(__file__))\n"
            "_REPO_ROOT = os.path.abspath(os.path.join(_THIS_DIR, '..', '..', '..'))\n"
            "P = os.path.join(_REPO_ROOT, 'rule-packs')\n"
            "Q = os.path.join(_REPO_ROOT, 'docs', 'schemas')\n")
        assert len(errors) == 1, errors
        assert "ops/t.py:3" in errors[0][1] and "上溯 4 層" in errors[0][1]

    @pytest.mark.parametrize("body", [
        # 2 層是映像的上限（→ `/opt`）。`parents[1]` ≡ `.parent` ×2。
        # ⛔ 先前這一格放的是 `parents[2]`——那是 3 層、在映像解析成 `/`，
        # 釘成合法等於把盲點 1／7 寫進測試（#1503）。它現在在報錯側。
        "from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n",
        # 同目錄尋址：映像 flat layout 的正解，必須不被擋
        "from pathlib import Path\nD = Path(__file__).resolve().parent / 'x.yaml'\n",
        # 與 __file__ 無關的深度運算不歸這條規則管
        "from pathlib import Path\nROOT = Path('/etc/a/b').parents[2]\n",
        # 出貨檔幾乎每支都有的 repo-layout sys.path：_THIS_DIR(1) + ".." = 2 層
        "import os, sys\n_THIS_DIR = os.path.dirname(os.path.abspath(__file__))\n"
        "sys.path.insert(0, os.path.join(_THIS_DIR, '..'))\n",
        # 先下探再上來：峰值只到 1 層
        "import os\nP = os.path.join(os.path.dirname(__file__), 'sub', '..', 'x')\n",
        # 名字被重新賦值成與 __file__ 無關的東西之後，不再算 rooted
        "import os\nD = os.path.dirname(__file__)\nD = '/etc'\n"
        "P = os.path.join(D, '..', '..', '..')\n",
    ])
    def test_legal_shapes_stay_green(self, tmp_path, body):
        """⛔ 誤紅面。這些都是正當寫法，擋掉它們會讓人把規則刪掉。"""
        _make_tool(tmp_path, "ops/t.py", body)
        assert mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path) == []

    def test_unparseable_shipped_file_is_an_error_not_a_skip(self, tmp_path):
        """讀不到就等於沒查過——沉默地略過是 fail-open。"""
        _make_tool(tmp_path, "ops/t.py", "def (\n")
        errors = mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path)
        assert len(errors) == 1
        assert "無法確認" in errors[0][1]

    def test_a_bom_prefixed_shipped_file_is_not_a_finding(self, tmp_path):
        """⛔ BOM 的檔案 Python 跑得動，掃描器不得報成解析失敗。

        Windows 編輯器存出來的 UTF-8 檔常帶 BOM；`ast.parse` 對 U+FEFF 會拋
        `invalid non-printable character`，但 `python x.py` rc=0。計算出貨
        集合那一側的同一格在 `tests/lint/test_shipped_set.py`。
        """
        p = tmp_path / "ops" / "t.py"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(
            b"\xef\xbb\xbffrom pathlib import Path\n"
            b"D = Path(__file__).resolve().parent\n")
        assert mod.check_layout_depth_assumptions(
            {"ops/t.py"}, tools_src=tmp_path) == []

    def test_non_python_entries_are_ignored(self, tmp_path):
        """出貨集合也含資料檔，別拿 ast 去解析 YAML。"""
        _make_tool(tmp_path, "ops/x.yaml", "a: 1\n")
        assert mod.check_layout_depth_assumptions(
            {"ops/x.yaml"}, tools_src=tmp_path) == []

    def test_actual_repo_has_no_depth_assumptions(self):
        """Repo 級迴歸：出貨的每一支 .py 一處都不許有。"""
        from _shipped_set import compute_tree
        errors = mod.check_layout_depth_assumptions(
            set(compute_tree().tool_paths()))
        assert errors == [], (
            "shipped tool(s) still count directory levels:\n"
            + "\n".join(m for _, m in errors)
        )


class TestBuildShArrayReaderMatchesBash:
    """陣列 reader 對「bash 讀得到的東西」不得比 bash 嚴格。"""

    @pytest.mark.parametrize("entry_line,expected", [
        ("    ops/a.py", "ops/a.py"),
        ('    "ops/a.py"', "ops/a.py"),
        # ⛔ 行內註解：bash 視為同一個 word，reader 先前把註解一起吃進檔名，
        # 於是該檔被讀成不存在 → 雙向檢查報「TOOL_FILES 缺少此檔案」，而
        # 訊息完全沒提到註解。最便宜的轉綠是刪掉註解，也就是這條守衛的
        # 實質規則變成「不准替出貨清單寫註解」。
        ("    ops/a.py   # BYO preflight", "ops/a.py"),
        # ⛔ bash 只在 word 開頭起註解。實測 `printf '[%s]' "${TOOL_FILES[@]}"`：
        # `ops/a.py#no-space` 與 `"ops/c#d.py"` 都保持完整。截短檔名的方向是
        # fail-open——`is_file()` 為 False，該檔就被靜默跳過不掃描。
        ("    ops/a.py#no-space", "ops/a.py#no-space"),
        ('    "ops/c#d.py"', "ops/c#d.py"),
    ])
    def test_entry_forms_bash_accepts(self, tmp_path, entry_line, expected):
        from _lint_helpers import _parse_build_sh_array
        bs = tmp_path / "build.sh"
        bs.write_text(
            "TOOL_FILES=(\n"
            "    # whole-line comment\n"
            f"{entry_line}\n"
            ")\n", encoding="utf-8")
        assert _parse_build_sh_array(bs, "TOOL_FILES") == {expected}

    @pytest.mark.parametrize("expansion", [
        "ops/b$(( 0 + 1 )).py",     # 算術展開，自帶兩層 `)`
        "$(echo ops/generated.py)",  # 命令替換
        "$(f $(g))",                 # 巢狀
    ])
    def test_an_expansion_does_not_close_the_array(self, tmp_path, expansion):
        """⛔ 展開自帶的 `)` 不得被當成陣列收尾。

        ⚠️ 這一格釘的是**「它後面的條目不會消失」**，不是「展開被求值」。
        reader 不是 shell，`$(…)` 的值它拿不到——那一點在 docstring 揭露。但把
        第一個 `)` 當收尾會讓**其後每一條真條目靜默消失**（實測：
        `TOOL_FILES=( a  b$(( 0 + 1 )).py  diagnose.py )` 掉了 `diagnose.py`），
        而改動前的 reader 三條都在。這是回歸，不是既有限制。
        """
        from _lint_helpers import _parse_build_sh_array
        bs = tmp_path / "build.sh"
        bs.write_text(
            f"TOOL_FILES=(\n  ops/first.py\n  {expansion}\n  ops/last.py\n)\n",
            encoding="utf-8")
        got = _parse_build_sh_array(bs, "TOOL_FILES")
        assert "ops/first.py" in got, got
        assert "ops/last.py" in got, (
            f"展開 {expansion!r} 之後的條目被吞掉了：{sorted(got)}")

    def test_absent_array_is_empty_not_an_error(self, tmp_path):
        """舊版 build.sh 沒有 REPO_DATA_FILES —— 空集合，不是例外。"""
        from _lint_helpers import _parse_build_sh_array
        bs = tmp_path / "build.sh"
        bs.write_text("TOOL_FILES=(\n    ops/a.py\n)\n", encoding="utf-8")
        assert _parse_build_sh_array(bs, "REPO_DATA_FILES") == set()

    @pytest.mark.parametrize("source,expected,why", [
        (
            "# TOOL_FILES=(\n    ops/ghost.py\n)\nSOMETHING=2\n",
            set(),
            "被註解掉的陣列頭不得開啟區塊（實測會撈到 ops/ghost.py）",
        ),
        (
            "TOOL_FILES=(\n    ops/a.py\n)  # end of list\nRANDOM_LINE=3\njunk\n",
            {"ops/a.py"},
            "帶尾註解的收尾括號要能關閉區塊（實測會把檔案剩下的行全部吞進來）",
        ),
        (
            "EXTRA_TOOL_FILES=(\n    ops/extra.py\n)\n",
            set(),
            "陣列名要在 word 起點對齊（實測 `in` 子字串比對會配到 EXTRA_ 前綴）",
        ),
        (
            "OTHER=1\nTOOL_FILES=(\n    ops/a.py\n)\n",
            {"ops/a.py"},
            "正控制：正常的陣列必須照樣讀得到，否則上面三格可能只是 reader 壞了",
        ),
        # ⛔ 以下四格釘的是同一件事：**陣列頭那一行的剩餘內容也要解析**。
        # 少了它，「開了但這一行就關掉」與「開了而條目就在同一行」兩種合法寫法
        # 都會讓區塊永不關閉，於是解析器把 build.sh 剩下的每一行都當成條目。
        # 這與 `) # end of list` 是同一個失敗模式、不同根因——所以修法不是再補
        # 幾個樣式，而是「解析那一行」。
        (
            "TOOL_FILES=()\nSOMETHING=1\njunk_line\n",
            set(),
            "空陣列必須當場關閉（實測會吞掉 SOMETHING=1 / junk_line）",
        ),
        (
            "TOOL_FILES=( ops/a.py ops/b.py )\nSOMETHING=1\n",
            {"ops/a.py", "ops/b.py"},
            "單行式要讀得到自己的條目並當場關閉（實測兩者皆失敗）",
        ),
        (
            "TOOL_FILES=( ops/a.py\n    ops/b.py\n)\n",
            {"ops/a.py", "ops/b.py"},
            "陣列頭與第一個條目同行：那個條目不得被丟掉",
        ),
        # ⛔ 以下五格的期望值**逐格對真 bash 量過**（`source build.sh` 後
        # `printf '%s\n' "${TOOL_FILES[@]}"`），不是推想的。前三格是「開了但
        # 永不關」那一類的第六、第七個成員——前一版只把「解析那一行」套在陣列
        # 頭、收尾仍是 `endswith(")")` 樣式比對，於是 `);` 與 `) > /dev/null`
        # 這兩個普通寫法照樣吞掉檔案剩下的每一行。收尾與開頭現在共用同一條
        # quote-aware 的規則。
        (
            "TOOL_FILES=(\n    ops/a.py\n);\nX=1\njunk_line\n",
            {"ops/a.py"},
            "`);` 收尾（bash: ops/a.py）",
        ),
        (
            "TOOL_FILES=(\n    ops/a.py\n) > /dev/null\nX=1\njunk\n",
            {"ops/a.py"},
            "`) > /dev/null` 收尾（bash: ops/a.py）",
        ),
        (
            'TOOL_FILES=( "ops/a(1).py" ops/b.py )\nX=1\n',
            {"ops/a(1).py", "ops/b.py"},
            "引號內的 `)` 不得收尾（bash 兩個條目都在）",
        ),
        (
            "TOOL_FILES=(\n    ops/a.py \\\n    ops/b.py\n)\n",
            {"ops/a.py", "ops/b.py"},
            "行尾續行的 `\\` 不是條目（bash 只有兩個條目）",
        ),
        (
            'TOOL_FILES=(\n    "ops/a b.py"\n    ops/c.py\n)\n',
            {"ops/a b.py", "ops/c.py"},
            "含空白的引號檔名要保持完整（bash 給兩個條目）",
        ),
        # ⛔ 以下六格釘的是**反方向**：文字裡「提到」陣列不是「指派」陣列。
        # ⚠️ **提及在陣列「之前」與「之後」是兩個不同的缺陷，必須各釘一次。**
        # 只放「之後」那三格時，reader 在自己的 `)` 就 break 了、根本沒讀到那
        # 幾行——那三格釘的是 `break`，不是「提及 ≠ 指派」。把順序對調後實測
        # 三格全部靜默答錯（回傳 ghost 清單**取代**真陣列）。兩個方向的期望值
        # 都取自真 bash。
        (
            'usage() { echo "  packaged: TOOL_FILES=( ops/ghost.py )"; }\n'
            "TOOL_FILES=(\n  ops/a.py\n  ops/b.py\n)\n",
            {"ops/a.py", "ops/b.py"},
            "提及在陣列之前（echo）——第一個文字提及不得獲勝",
        ),
        (
            "cat <<EOF\nsee TOOL_FILES=( ops/doc.py )\nEOF\n"
            "TOOL_FILES=(\n  ops/a.py\n)\n",
            {"ops/a.py"},
            "提及在陣列之前（heredoc）",
        ),
        (
            'if [ "$M" = 1 ]; then TOOL_FILES=( ops/tiny.py ); fi\n'
            "TOOL_FILES=(\n  ops/a.py\n)\n",
            {"ops/a.py"},
            "不會執行的分支在陣列之前",
        ),
        # ⛔ 這兩格是行首錨點的反方向代價，**只有真實語料抓得到**：出貨測試表
        # 的其他列沒有任何一列帶宣告關鍵字，所以一個裸 `^` 錨點在表上全綠、
        # 卻讓這兩種普通寫法整個陣列讀成空。
        (
            "local TOOL_FILES=(\n  ops/a.py\n)\n",
            {"ops/a.py"},
            "`local` 宣告的陣列仍要讀得到",
        ),
        (
            "declare -a TOOL_FILES=(\n  ops/a.py\n)\n",
            {"ops/a.py"},
            "`declare -a` 宣告的陣列仍要讀得到",
        ),
        (
            'TOOL_FILES=(\n  ops/a.py\n  ops/b.py\n)\nusage() { echo "  TOOL_FILES=( ops/x.py )"; }\n',
            {"ops/a.py", "ops/b.py"},
            "echo 裡提到陣列不得取代它（bash: a+b）",
        ),
        (
            'TOOL_FILES=(\n  ops/a.py\n)\nif [ "$M" = 1 ]; then TOOL_FILES=( ops/tiny.py ); fi\n',
            {"ops/a.py"},
            "不會執行的分支不得取代它（bash: a）",
        ),
        (
            "TOOL_FILES=(\n  ops/a.py\n)\ncat <<EOF\nsee TOOL_FILES=( ops/doc.py )\nEOF\n",
            {"ops/a.py"},
            "heredoc 裡提到不得取代它（bash: a）",
        ),
        # ⛔ BOM 走 text 這條路徑。檔案 wrapper 用 `utf-8-sig` 擋得住，但讀 git
        # tag blob 的呼叫端是用 `utf-8` 解出來的字串，BOM 會原封不動進來；
        # `﻿` 不是空白，word 錨點配不到第 1 行的陣列頭 ⇒ **整個陣列讀成空**，
        # 是「少撈」這個更糟的方向。只修 wrapper 等於讓共用 reader 帶著缺陷服務
        # 另一個呼叫端。
        (
            "﻿TOOL_FILES=(\n    ops/a.py\n)\n",
            {"ops/a.py"},
            "BOM 在第 1 行且陣列頭也在第 1 行",
        ),
    ])
    def test_block_boundaries_are_word_anchored(
        self, tmp_path, source, expected, why
    ):
        """⛔ 三種邊界失誤全部是**多**撈東西，而多撈的方向是 fail-open。

        解析出來的集合會餵進 `check_required_data_files` 與
        `check_layout_depth_assumptions`，多出來的名字在那裡會變成「這個檔沒
        出貨」之類與真因無關的訊息。三格都實測過現況會怎麼錯（見各自的 why）。
        """
        from _lint_helpers import _parse_build_sh_array
        bs = tmp_path / "build.sh"
        bs.write_text(source, encoding="utf-8")
        assert _parse_build_sh_array(bs, "TOOL_FILES") == expected, why

    @pytest.mark.parametrize(
        "source,expected,why",
        test_block_boundaries_are_word_anchored.pytestmark[0].args[1],
    )
    def test_the_tag_blob_parser_has_the_same_boundaries(
        self, source, expected, why
    ):
        """⛔ 鏡像 parser 必須同步，否則只是把缺陷搬進等價測試裡。

        `check_image_pin_capability.py` 讀的是 git TAG 的 blob（文字而非檔案），
        現在它 delegate 給同一支 reader，只在外面套 basename。這一格釘住那個
        delegate 沒有被人「為了獨立性」再抄回去。

        ⛔ 案例表與上一格**共用同一份**，不是手抄的第二份。兩份四列的表原本各自
        維護，而它們正是在防「只修一邊」——加第五列時漏抄一邊不會有任何東西紅，
        等於把同一個漂移搬進了測試資料層。期望值的差異（basename）由推導產生。
        """
        from check_image_pin_capability import parse_tool_files_text
        assert parse_tool_files_text(source) == {
            os.path.basename(x) for x in expected}, why


class TestUnreadableToolIsReportedNotRaised:
    """讀不了的出貨檔要變成一筆 error，而不是讓 main() 帶 traceback 死。

    ⛔ 自成一類：這一格測的是 `check_layout_depth_assumptions` 的例外處理，
    與 build.sh 陣列 reader 無關（計算出貨集合那一側的同一類在
    `tests/lint/test_shipped_set.py`）。原本掛在 `TestBuildShArrayReaderMatchesBash` 底下，順帶讓
    `property-coverage.yaml` 那句「`_array_words` 由該 class 的每一格
    覆蓋」變成假話。
    """

    @pytest.mark.parametrize("name,payload,kind", [
        ("bad_syntax.py", b"import os\n\n\n\ndef f(:\n    pass\n", "SyntaxError"),
        ("bad_enc.py", b"import os\n# \xe9\xe9\xe9 not utf-8\n", "UnicodeDecodeError"),
    ])
    def test_the_layout_scanner_reports_the_same_way(
        self, tmp_path, name, payload, kind
    ):
        """訊息必須帶 `str(exc)`：只印型別名的話，`SyntaxError` 連行號都沒有。"""
        (tmp_path / "ops").mkdir()
        (tmp_path / "ops" / name).write_bytes(payload)
        errors = mod.check_layout_depth_assumptions(
            {f"ops/{name}"}, tools_src=tmp_path)
        assert len(errors) == 1, errors
        severity, message = errors[0]
        assert severity == "error"
        assert f"{kind}: " in message, message

