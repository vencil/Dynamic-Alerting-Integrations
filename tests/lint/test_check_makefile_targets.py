"""Tests for check_makefile_targets.py — DX tool ↔ automation reachability lint.

兩條不變式：

1. **dead-exemption hygiene**：豁免寫在 `lint-exemptions.toml`
   （`lint = "makefile-targets"`、工具路徑、沒有 `match`），只在工具**確實**沒被
   引用時才算用到。一個**死豁免**（被豁免卻其實仍被 Makefile / pre-commit 引用）
   因此什麼都沒蓋到，`--ci` 會把它報成過期——否則那條引用日後若被移除，lint 仍全綠、
   無人接住。`generate_changelog.py` 正是這樣在 `parse_automation_references()`
   長出 pre-commit 掃描後死掉卻無人察覺。

2. **exemption rationale pinning**（#1066）：`generate_tenant_metadata.py` 的豁免
   前提是「它被 generate_platform_data.py 以 module 匯入呼叫」。若 refactor 把那條
   import 拿掉，這個豁免就會腐爛成 v2.4.0 事故重演——`TestTenantMetadataExemptionRationale`
   走 public 產生路徑行為性釘住它。
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest


import check_makefile_targets as cmt  # noqa: E402
import _lint_exemptions  # noqa: E402
from _pysource import parse_py
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DX_DIR = _REPO_ROOT / "scripts" / "tools" / "dx"


def _exemptions(*tools):
    """A makefile-targets LintExemptions holding one whole-file entry per tool."""
    entries = [_lint_exemptions.Exemption(
        lint="makefile-targets", path=f"scripts/tools/dx/{t}", reason="imported only")
        for t in tools]
    return _lint_exemptions.LintExemptions("makefile-targets", scope="full",
                                           whole_file=True, entries=entries)


# ---------------------------------------------------------------------------
# check_coverage — the core decision
# ---------------------------------------------------------------------------
class TestCheckCoverage:
    """一個 DX 工具是 violation iff 它不在任何 Makefile / pre-commit 引用裡、也沒被豁免。"""

    def test_referenced_tool_passes(self):
        assert cmt.check_coverage({"generate_foo.py"}, {"generate_foo.py"}) == []

    def test_unreferenced_tool_flagged(self):
        issues = cmt.check_coverage({"generate_foo.py"}, {"generate_bar.py"})
        assert [i["tool"] for i in issues] == ["generate_foo.py"]
        assert all(i["severity"] == "error" for i in issues)

    def test_exempt_unreferenced_tool_passes_and_uses_its_entry(self):
        ex = _exemptions("generate_foo.py")
        assert cmt.check_coverage({"generate_foo.py"}, set(), ex) == []
        assert [e.path for e in ex.used] == ["scripts/tools/dx/generate_foo.py"]

    def test_an_entry_covers_only_its_own_tool(self):
        ex = _exemptions("generate_foo.py")
        issues = cmt.check_coverage({"generate_foo.py", "sync_bar.py"}, set(), ex)
        assert [i["tool"] for i in issues] == ["sync_bar.py"]


# ---------------------------------------------------------------------------
# check_stale_exemptions — the hygiene predicate
# ---------------------------------------------------------------------------
class TestStaleExemptions:
    """An entry is stale iff it covered no unreferenced tool this run."""

    def _stale(self, tools, refs, *exempt):
        ex = _exemptions(*exempt)
        cmt.check_coverage(tools, refs, ex)
        return [i["tool"] for i in cmt.check_stale_exemptions(tools, ex)]

    def test_unreachable_exemption_is_alive(self):
        assert self._stale({"generate_internal.py"}, {"generate_other.py"},
                           "generate_internal.py") == []

    def test_reachable_exemption_is_dead(self):
        assert self._stale({"generate_foo.py"}, {"generate_foo.py"},
                           "generate_foo.py") == ["generate_foo.py"]

    def test_empty_exemption_set_is_vacuously_clean(self):
        assert self._stale({"generate_foo.py"}, {"generate_foo.py"}) == []

    def test_reports_every_dead_entry(self):
        tools = {"generate_a.py", "generate_b.py", "generate_c.py"}
        refs = {"generate_a.py", "generate_c.py"}
        assert sorted(self._stale(tools, refs, "generate_b.py", "generate_a.py",
                                  "generate_c.py")) == ["generate_a.py", "generate_c.py"]


# ---------------------------------------------------------------------------
# find_dx_generators — every generator is scanned; exemptions do not shrink it
# ---------------------------------------------------------------------------
class TestFindDxGenerators:
    def test_every_generator_and_sync_tool_is_found(self, tmp_path):
        for name in ("generate_a.py", "sync_b.py", "helper.py"):
            (tmp_path / name).write_text("", encoding="utf-8")
        assert cmt.find_dx_generators(tmp_path) == {"generate_a.py", "sync_b.py"}

    def test_missing_dir_yields_empty(self, tmp_path):
        assert cmt.find_dx_generators(tmp_path / "nope") == set()

    def test_scope_is_the_tools_it_finds(self):
        assert cmt.in_exemption_scope("scripts/tools/dx/generate_tenant_metadata.py")
        assert cmt.in_exemption_scope("scripts/tools/dx/sync_x.py")
        assert not cmt.in_exemption_scope("scripts/tools/dx/helper.py")
        assert not cmt.in_exemption_scope("scripts/tools/ops/generate_x.py")


# ---------------------------------------------------------------------------
# Exemption hygiene — the tripwire that would have caught generate_changelog.py
# ---------------------------------------------------------------------------
class TestExemptHygiene:
    """Every live entry must be genuinely unreachable and used.

    `test_live_tree_uses_every_entry` is the tripwire proper; `test_dogfood_*`
    proves the tripwire actually fires on a reachable tool.
    """

    def test_live_tree_uses_every_entry(self):
        ex = cmt.LintExemptions("makefile-targets", scope="full", whole_file=True)
        tools = cmt.find_dx_generators(_DX_DIR)
        refs = cmt.parse_automation_references()
        assert cmt.check_coverage(tools, refs, ex) == []
        assert cmt.check_stale_exemptions(tools, ex) == [], (
            "lint-exemptions.toml 有 makefile-targets 條目，但那支工具其實已被"
            " Makefile / .pre-commit-config.yaml 引用——請刪掉該條目。")
        assert ex.used

    def test_dogfood_reachable_entry_is_flagged(self):
        """Plant a known-reachable tool as an exemption → hygiene must flag it.

        `generate_platform_data.py` is referenced by both the Makefile and
        pre-commit, so it stands in for the historical `generate_changelog.py`
        dead entry without touching the live lint-exemptions.toml.
        """
        tools = cmt.find_dx_generators(_DX_DIR)
        refs = cmt.parse_automation_references()
        ex = _exemptions("generate_platform_data.py")
        cmt.check_coverage(tools, refs, ex)
        issues = cmt.check_stale_exemptions(tools, ex)
        assert len(issues) == 1
        assert issues[0]["severity"] == "error"
        assert issues[0]["tool"] == "generate_platform_data.py"


# ---------------------------------------------------------------------------
# parse_automation_references — both sources are scanned
# ---------------------------------------------------------------------------
class TestParseAutomationReferences:
    def test_scans_makefile_and_precommit(self):
        refs = cmt.parse_automation_references()
        # Makefile reference
        assert "generate_platform_data.py" in refs
        # pre-commit reference (the tool this lint used to exempt as dead)
        assert "generate_changelog.py" in refs

    def test_exempt_tenant_metadata_is_genuinely_unreachable(self):
        """The one live exemption must be absent from both automation sources —
        that is precisely what makes exempting it correct rather than dead."""
        refs = cmt.parse_automation_references()
        assert "generate_tenant_metadata.py" not in refs


# ---------------------------------------------------------------------------
# Regression: 釘住 generate_tenant_metadata.py 豁免所依賴的 import 路徑（#1066）
# ---------------------------------------------------------------------------
class TestTenantMetadataExemptionRationale:
    """豁免理由：generate_platform_data.py 以 module 匯入 build_tenant_metadata。

    這條 import 是 tenant metadata 進入 docs/assets/platform-data.json 的
    唯一路徑（Makefile platform-data target 只呼叫 generate_platform_data.py）。
    它一旦消失，generate_tenant_metadata.py 就真的無人引用 → 豁免必須撤銷。
    """

    def test_generate_tenant_metadata_is_exempt(self):
        paths = {e.path for e in _lint_exemptions.load_exemptions(_REPO_ROOT)
                 if e.lint == "makefile-targets"}
        assert "scripts/tools/dx/generate_tenant_metadata.py" in paths

    @pytest.mark.usefixtures("da_guard_env")  # #2115 0-B/B4: tenants via da-guard served-values
    def test_platform_data_output_actually_embeds_tenant_metadata(self):
        """行為性釘法：走 public 產生路徑 build_platform_data()，不是 grep 原始碼。

        兩種較弱的寫法都會漏：
        - grep 原始碼 → 被 docstring / 註解裡的字串騙過（import 拿掉了，
          提及還在）。
        - 只呼叫 `_load_tenant_metadata()` → loader 本身還活著，但若
          `build_platform_data()` 不再把它的結果併進輸出，測試照樣綠、
          而 platform-data.json 已經沒有 tenant metadata。

        所以這裡斷言的是**最終產物**：build_platform_data() 的輸出必須
        真的帶著非空的 tenant_metadata / tenant_groups。`_load_tenant_metadata()`
        內部 swallow 例外並回傳 ({}, {})，而 build_platform_data() 在兩者
        皆空時會整個略過這兩個 key——所以 import 斷掉或整合被拔掉，
        這個 assertion 都會紅。

        註：build_platform_data() 只組 dict、不寫檔（寫檔在 main()），
        因此本測試不會汙染 docs/assets/platform-data.json。
        """
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "_gpd_under_test", str(_DX_DIR / "generate_platform_data.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        data = mod.build_platform_data()

        assert data.get("tenant_metadata"), (
            "build_platform_data() 的輸出不含非空的 tenant_metadata —"
            " generate_tenant_metadata.py 已不再被實際使用，"
            " lint-exemptions.toml 對它的豁免理由失效："
            " 請改回 Makefile target 或 pre-commit hook 直接引用它。"
        )

        # tenant_groups 只斷言「key 存在」，不斷言非空：它由 tenant 的
        # environment 推導，而現行 conf.d 的租戶都沒宣告 environment
        # （名稱也不帶 prod-/staging-/dev- 前綴），所以合法地是 {}。
        # build_platform_data() 在 `if tenant_groups or tenant_metadata:`
        # 下同時塞這兩個 key，故 key 存在本身即證明整合區塊有跑到。
        assert "tenant_groups" in data

        sample = next(iter(data["tenant_metadata"].values()))
        # #4141: no `rule_packs` any more; `_expected_exporters` is what a
        # tenant declares (#4097).
        assert "expected_exporters" in sample and "metric_count" in sample

    def test_build_tenant_metadata_is_still_defined(self):
        """被匯入的那個函式必須真的存在（import 字串對得上實體）。"""
        tree = parse_py(_DX_DIR / "generate_tenant_metadata.py")
        funcs = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        assert "build_tenant_metadata" in funcs

    def test_platform_data_target_is_the_only_wiring(self):
        """Makefile 只透過 generate_platform_data.py 產生 tenant metadata。"""
        makefile = _lib_makefile.text(_REPO_ROOT)
        assert "dx/generate_platform_data.py" in makefile
        assert "dx/generate_tenant_metadata.py" not in makefile, (
            "Makefile 又直接呼叫 generate_tenant_metadata.py 了 — "
            "若那是刻意的，請把它從 lint-exemptions.toml 移除。"
        )


# ---------------------------------------------------------------------------
# Real-repo integration — the wired repo must be clean
# ---------------------------------------------------------------------------
class TestRealRepo:
    def test_repo_is_clean(self):
        script = _REPO_ROOT / "scripts" / "tools" / "lint" / "check_makefile_targets.py"
        result = subprocess.run(
            [sys.executable, str(script), "--ci"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60, cwd=str(_REPO_ROOT),
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_ci_exits_nonzero_on_dead_exemption(self, monkeypatch):
        """--ci must fail (not just warn) when a dead exemption is present."""
        monkeypatch.setattr(cmt, "LintExemptions",
                            lambda *a, **k: _exemptions("generate_platform_data.py"))
        monkeypatch.setattr(sys, "argv", ["check_makefile_targets.py", "--ci"])
        with pytest.raises(SystemExit) as exc:
            cmt.main()
        assert exc.value.code == 1

    def test_an_unreadable_makefile_is_rc_2_not_a_clean_pass(self, monkeypatch, capsys):
        """No make on PATH (or make refusing the Makefile) leaves the targets
        unknown: that is a caller error, never "no tool is missing a target"."""
        def _no_make(*_a, **_k):
            raise _lib_makefile.MakeUnavailable("`make` is not on PATH")
        monkeypatch.setattr(cmt, "parse_automation_references", _no_make)
        monkeypatch.setattr(sys, "argv", ["check_makefile_targets.py", "--ci"])
        with pytest.raises(SystemExit) as exc:
            cmt.main()
        assert exc.value.code == 2
        assert "`make` is not on PATH" in capsys.readouterr().err

    def test_unreadable_exemption_file_is_rc_2(self, tmp_path, monkeypatch):
        (tmp_path / "lint-exemptions.toml").write_text("not = [toml", encoding="utf-8")
        monkeypatch.setattr(cmt, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(sys, "argv", ["check_makefile_targets.py", "--ci"])
        with pytest.raises(SystemExit) as exc:
            cmt.main()
        assert exc.value.code == 2
