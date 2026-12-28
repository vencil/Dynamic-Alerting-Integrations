"""Tests for scripts/tools/dx/verify_diff.py（測試 ROI 第六輪 W6-E）。

Coverage:
  - rules YAML schema 驗證（justification 必填 / 未知欄位 / version）
  - glob 語意（** 跨層、* 不跨 /）
  - 映射建置：AST import 反查 / 文字路徑掃描 / 段接式路徑（含兩層變數
    dataflow）/ special basename
  - 選擇引擎：import / identity / dir-rule(pytest 與 external) /
    always-run additive / full-run trigger / safe-ignore / fail-closed /
    suite 去重
  - --check：未映射 fail 與例外表、殭屍例外條目、語法壞的 test 檔
  - test 檔解碼：BOM / PEP 263 cookie 依直譯器方式處理（#2641）
  - CLI：無輸入 → exit 2；--json 單一 JSON 文件；--check exit code
  - 真實 repo 煙霧測試：sync_counts.py → test_sync_counts.py 映射存在
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import verify_diff as vd  # noqa: E402
from _lib_exitcodes import emit_result  # noqa: E402  (#3216: in-process main() → exit status)

_TOOLS = Path(__file__).resolve().parents[2] / "scripts" / "tools"


# ============================================================
# Synthetic repo fixture
# ============================================================

def _write(p: Path, text: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def synth_repo(tmp_path):
    """最小合成 repo：一個 dx 工具 + 各式引用型態的測試。"""
    root = tmp_path / "repo"
    _write(root / "scripts" / "tools" / "dx" / "mytool.py", "X = 1\n")
    _write(root / "scripts" / "tools" / "dx" / "orphantool.py", "Y = 2\n")
    _write(root / "scripts" / "tools" / "_lib_exitcodes.py", "EXIT_OK = 0\n")
    _write(root / "rule-packs" / "pack-a.yaml", "groups: []\n")
    _write(root / "helm" / "chart" / "values.yaml", "a: 1\n")
    _write(root / "tests" / "conftest.py", "import sys\n")
    # import 反查
    _write(root / "tests" / "dx" / "test_mytool.py",
           "import mytool\n\ndef test_x():\n    assert mytool.X == 1\n")
    # 文字路徑掃描（literal）
    _write(root / "tests" / "ops" / "test_pack.py",
           'P = "rule-packs/pack-a.yaml"\n\ndef test_p():\n    assert P\n')
    # 段接式路徑（兩層變數 dataflow）
    _write(root / "tests" / "ops" / "test_joined.py",
           "from pathlib import Path\n"
           "_ROOT = Path(__file__).resolve().parents[2]\n"
           '_DX = _ROOT / "scripts" / "tools" / "dx"\n'
           "def test_j():\n"
           '    assert (_DX / "mytool.py")\n')
    # 什麼都不引用（--check 的未映射案例）
    _write(root / "tests" / "ops" / "test_orphan.py",
           "def test_nothing():\n    assert True\n")
    return root


def _rules(**over):
    """最小合法 rules dict（select_tests 直接吃 dict）。"""
    base = {
        "version": 1,
        "always_run": {
            "trigger": "scripts/tools/**/*.py",
            "tests": [{"path": "tests/shared/test_sweep.py",
                       "justification": "glob 收集所有工具"}],
        },
        "full_run_triggers": [
            {"pattern": "tests/conftest.py", "justification": "全套 fixture"},
            {"pattern": "scripts/tools/_lib_*.py", "justification": "共用 lib"},
        ],
        "dir_rules": [
            {"name": "helm", "source": "helm/**", "suite": "tests/helm",
             "runner": "pytest", "justification": "chart guard"},
            {"name": "contract", "source": "tests/contract/**",
             "suite": "tests/contract", "runner": "make contract-test",
             "justification": "schemathesis 非 pytest"},
        ],
        "safe_ignore": [
            {"pattern": "**/*.md", "justification": "無 pytest 面"},
        ],
        "overrides": [],
        "unmapped_test_ok": [],
    }
    base.update(over)
    return base


# ============================================================
# rules YAML schema
# ============================================================

class TestRulesSchema:
    def test_real_rules_file_loads(self):
        rules = vd.load_rules(vd.DEFAULT_RULES_PATH)
        assert rules["version"] == 1
        assert rules["always_run"]["tests"]

    def test_missing_justification_rejected(self, tmp_path):
        p = _write(tmp_path / "r.yaml", yaml.safe_dump({
            "version": 1,
            "always_run": {"trigger": "x", "tests": [{"path": "t.py"}]},
        }, allow_unicode=True))
        with pytest.raises(vd.RulesError, match="justification"):
            vd.load_rules(p)

    def test_unknown_key_rejected(self, tmp_path):
        p = _write(tmp_path / "r.yaml", yaml.safe_dump(
            {"version": 1, "always_run": {"trigger": "x", "tests": []},
             "totally_new_key": []}))
        with pytest.raises(vd.RulesError, match="totally_new_key"):
            vd.load_rules(p)

    def test_bad_version_rejected(self, tmp_path):
        p = _write(tmp_path / "r.yaml", "version: 99\n")
        with pytest.raises(vd.RulesError, match="version"):
            vd.load_rules(p)

    def test_missing_file_rejected(self, tmp_path):
        with pytest.raises(vd.RulesError, match="不存在"):
            vd.load_rules(tmp_path / "nope.yaml")


# ============================================================
# glob 語意
# ============================================================

class TestGlob:
    @pytest.mark.parametrize("pattern,path,expect", [
        ("helm/**", "helm/chart/values.yaml", True),
        ("helm/**", "helm", False),
        ("helm/**", "helmet/x", False),
        ("**/*.md", "docs/a/b.md", True),
        ("**/*.md", "README.md", True),
        ("*.md", "docs/a.md", False),          # * 不跨 /
        ("scripts/tools/*/_*.py", "scripts/tools/dx/_recipe_preview.py", True),
        ("scripts/tools/*/_*.py", "scripts/tools/dx/tool.py", False),
        ("scripts/tools/_lib_*.py", "scripts/tools/_lib_io.py", True),
        ("scripts/tools/_lib_*.py", "scripts/tools/ops/_lib_io.py", False),
        ("scripts/tools/**/*.py", "scripts/tools/ops/a.py", True),
        ("scripts/tools/**/*.py", "scripts/tools/a.py", True),  # ** 可為空
    ])
    def test_glob_semantics(self, pattern, path, expect):
        assert bool(vd._glob_to_re(pattern).match(path)) is expect


# ============================================================
# 映射建置
# ============================================================

class TestBuildMap:
    def test_import_reverse_lookup(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        assert "tests/dx/test_mytool.py" in \
            vmap["import_map"]["scripts/tools/dx/mytool.py"]

    def test_text_ref_literal(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        assert "tests/ops/test_pack.py" in \
            vmap["text_map"]["rule-packs/pack-a.yaml"]

    def test_joined_path_two_level_dataflow(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        assert "tests/ops/test_joined.py" in \
            vmap["text_map"]["scripts/tools/dx/mytool.py"]

    def test_joined_path_dir_not_collected(self, synth_repo):
        """段接結果是目錄 → 不收（防 tmp fixture 假樹過選）。"""
        vmap = vd.build_map(synth_repo)
        assert "scripts/tools/dx" not in vmap["text_map"]

    def test_orphan_tool_not_mapped(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        assert "scripts/tools/dx/orphantool.py" not in vmap["import_map"]
        assert "scripts/tools/dx/orphantool.py" not in vmap["text_map"]


# ============================================================
# 選擇引擎
# ============================================================

class TestSelect:
    def test_import_hit(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["scripts/tools/dx/mytool.py"], vmap, _rules(),
                            synth_repo)
        assert r["mode"] == "subset"
        assert "tests/dx/test_mytool.py" in r["selected"]
        assert any(x.startswith("import") for x in
                   r["selected"]["tests/dx/test_mytool.py"])
        # always-run additive
        assert "tests/shared/test_sweep.py" in r["selected"]

    def test_identity(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["tests/ops/test_orphan.py"], vmap, _rules(),
                            synth_repo)
        assert r["mode"] == "subset"
        assert "tests/ops/test_orphan.py" in r["selected"]

    def test_full_run_trigger(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["tests/conftest.py"], vmap, _rules(), synth_repo)
        assert r["mode"] == "full"
        assert r["full_run_triggers_hit"][0]["pattern"] == "tests/conftest.py"

    def test_shared_lib_full_run(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["scripts/tools/_lib_exitcodes.py"], vmap,
                            _rules(), synth_repo)
        assert r["mode"] == "full"

    def test_fail_closed_unmapped(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["mystery/unknown.bin"], vmap, _rules(),
                            synth_repo)
        assert r["mode"] == "full"
        assert r["unmapped"] == ["mystery/unknown.bin"]

    def test_orphan_tool_fail_closed_despite_always_run(self, synth_repo):
        """沒有專屬測試的工具變更：always-run 有選、但仍 fail-closed 全跑。"""
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["scripts/tools/dx/orphantool.py"], vmap,
                            _rules(), synth_repo)
        assert r["mode"] == "full"
        assert "scripts/tools/dx/orphantool.py" in r["unmapped"]
        assert "tests/shared/test_sweep.py" in r["selected"]

    def test_safe_ignore(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["docs/readme-like.md"], vmap, _rules(),
                            synth_repo)
        assert r["mode"] == "empty"
        assert r["ignored"][0]["path"] == "docs/readme-like.md"

    def test_dir_rule_pytest_suite(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["helm/chart/values.yaml"], vmap, _rules(),
                            synth_repo)
        assert r["mode"] == "subset"
        assert "tests/helm" in r["selected"]

    def test_an_included_makefile_selects_what_the_makefile_selects(self, synth_repo):
        """make/*.mk is read with the Makefile (#5021 PR-6b); tests only spell
        "Makefile", so a change there selects the tests that name it."""
        vmap = {"import_map": {}, "text_map": {"Makefile": ["tests/ops/test_mk.py"]}}
        r = vd.select_tests(["make/lint.mk"], vmap, _rules(), synth_repo)
        assert r["mode"] == "subset"
        assert "tests/ops/test_mk.py" in r["selected"]
        r = vd.select_tests(["make/sub/x.mk"], vmap, _rules(), synth_repo)
        assert "tests/ops/test_mk.py" not in r["selected"]

    def test_dir_rule_external_runner(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests(["tests/contract/run_contract_tests.py"], vmap,
                            _rules(), synth_repo)
        assert r["mode"] == "subset"
        assert not r["selected"]
        assert r["external_suites"]["tests/contract"]["runner"] == \
            "make contract-test"

    def test_suite_dedupe_absorbs_files(self, synth_repo):
        """已選 suite 目錄時，其下單檔合併進 suite（pytest 跑目錄即含檔）。"""
        vmap = vd.build_map(synth_repo)
        rules = _rules(dir_rules=[
            {"name": "ops", "source": "rule-packs/**", "suite": "tests/ops",
             "runner": "pytest", "justification": "x"},
        ])
        r = vd.select_tests(
            ["rule-packs/pack-a.yaml", "tests/ops/test_orphan.py"],
            vmap, rules, synth_repo)
        assert "tests/ops" in r["selected"]
        assert "tests/ops/test_orphan.py" not in r["selected"]

    def test_windows_paths_normalized(self, synth_repo):
        vmap = vd.build_map(synth_repo)
        r = vd.select_tests([r"scripts\tools\dx\mytool.py"], vmap, _rules(),
                            synth_repo)
        assert "tests/dx/test_mytool.py" in r["selected"]


# ============================================================
# pytest argv 組裝（sequential vs -n auto）
# ============================================================

class TestPytestArgv:
    def _result(self, n):
        return {"mode": "subset",
                "selected": {f"tests/dx/test_{i}.py": ["r"] for i in range(n)},
                "external_suites": {}}

    def test_small_set_sequential(self):
        argv = vd.build_pytest_argv(self._result(3), xdist_threshold=10)
        assert "-n" not in argv

    def test_large_set_uses_xdist(self):
        argv = vd.build_pytest_argv(self._result(11), xdist_threshold=10)
        assert argv[-2:] == ["-n", "auto"]

    def test_full_mode_runs_whole_suite(self):
        argv = vd.build_pytest_argv(
            {"mode": "full", "selected": {}, "external_suites": {}},
            xdist_threshold=10)
        assert "tests/" in argv and "--ignore=tests/federation-e2e" in argv


# ============================================================
# --check（test 檔可達性）
# ============================================================

class TestCheck:
    def test_check_flags_unmapped_test(self, synth_repo, tmp_path):
        problems, _ = vd.check_map(synth_repo, _rules())
        assert any("test_orphan.py" in p for p in problems)

    def test_check_respects_exception_table(self, synth_repo, tmp_path):
        rules = _rules(unmapped_test_ok=[
            {"test": "tests/ops/test_orphan.py", "justification": "純語意測試"},
        ])
        problems, _ = vd.check_map(synth_repo, rules)
        assert not any("未映射" in p for p in problems)

    def test_check_flags_zombie_exception(self, synth_repo, tmp_path):
        rules = _rules(unmapped_test_ok=[
            {"test": "tests/ops/test_orphan.py", "justification": "ok"},
            {"test": "tests/gone/test_gone.py", "justification": "殭屍"},
        ])
        problems, _ = vd.check_map(synth_repo, rules)
        assert any("殭屍" in p for p in problems)

    def test_check_flags_syntax_broken_test(self, synth_repo, tmp_path):
        """F2（CodeRabbit #3608510382）：語法壞的 test 檔 → --check 必紅。

        解析失敗的 test 其 import/text 反查全落空；若被 dir-rule/override
        覆蓋，覆蓋率檢查會假綠——parse_errors 無條件 fail-closed 補這個洞。
        """
        _write(synth_repo / "tests" / "ops" / "test_broken.py",
               "def test_x(:\n    pass\n")  # 故意語法錯
        problems, _ = vd.check_map(synth_repo, _rules())
        assert any("AST 解析失敗" in p and "test_broken.py" in p
                   for p in problems)

    def test_build_map_records_parse_errors(self, synth_repo):
        _write(synth_repo / "tests" / "ops" / "test_bad.py", "def f(:\n")
        vmap = vd.build_map(synth_repo)
        assert "tests/ops/test_bad.py" in vmap["parse_errors"]


# ============================================================
# #2641 —— test 檔依直譯器方式解碼（BOM / PEP 263 cookie）
# ============================================================

_BOM = b"\xef\xbb\xbf"
_IMPORTS_MYTOOL = b"import mytool\n\ndef test_x():\n    assert mytool.X == 1\n"


class TestSourceDecoding:
    """pytest 收得到的 test 檔，映射就要收得到（#2641）。

    每個 fixture 都先過 compile(bytes)——oracle 是直譯器本身。舊寫法
    read_text("utf-8") + ast.parse(str) 把 BOM 留成 U+FEFF 而解析失敗：
    --dry-run 漏選、--check 誤報「AST 解析失敗」。
    """

    def _put(self, root: Path, data: bytes) -> str:
        rel = "tests/dx/test_bom_tool.py"
        path = root / rel
        path.write_bytes(data)
        compile(data, str(path), "exec")  # 直譯器接受
        return rel

    def test_bom_test_file_is_mapped(self, synth_repo):
        rel = self._put(synth_repo, _BOM + _IMPORTS_MYTOOL)
        vmap = vd.build_map(synth_repo)
        assert rel not in vmap["parse_errors"]
        assert rel in vmap["import_map"]["scripts/tools/dx/mytool.py"]

    def test_bom_test_file_is_selected(self, synth_repo):
        rel = self._put(synth_repo, _BOM + _IMPORTS_MYTOOL)
        r = vd.select_tests(["scripts/tools/dx/mytool.py"],
                            vd.build_map(synth_repo), _rules(), synth_repo)
        assert rel in r["selected"]

    def test_bom_test_file_is_no_parse_error_under_check(self, synth_repo):
        rel = self._put(synth_repo, _BOM + _IMPORTS_MYTOOL)
        problems, _ = vd.check_map(synth_repo, _rules())
        assert not any("AST 解析失敗" in p for p in problems)
        assert not any(rel in p for p in problems)

    def test_latin1_cookie_test_file_is_mapped(self, synth_repo):
        rel = self._put(synth_repo,
                        b"# -*- coding: latin-1 -*-\n"
                        b"S = '\xe9'\n"  # 單獨看不是合法 UTF-8
                        + _IMPORTS_MYTOOL)
        vmap = vd.build_map(synth_repo)
        assert rel in vmap["import_map"]["scripts/tools/dx/mytool.py"]

    def test_double_bom_is_a_parse_error_like_the_interpreter(self, synth_repo):
        rel = "tests/dx/test_bom2.py"
        data = _BOM + _BOM + _IMPORTS_MYTOOL
        with pytest.raises(SyntaxError):
            compile(data, rel, "exec")
        (synth_repo / rel).write_bytes(data)
        assert rel in vd.build_map(synth_repo)["parse_errors"]


# ============================================================
# CLI（main）
# ============================================================

@pytest.fixture
def synth_cli(synth_repo, tmp_path):
    """合成 repo 的 CLI 參數組（rules YAML 落地）。"""
    rules_path = _write(tmp_path / "rules.yaml",
                        yaml.safe_dump(_rules(), allow_unicode=True))
    return ["--repo-root", str(synth_repo), "--rules", str(rules_path)]


class TestCli:
    def _run_main(self, cli_argv, args):
        cli_argv("verify_diff.py", *args)
        # #3216: a run that ends with a document returns it (run() encodes
        # it); the others still exit — either way, the status run() would end at.
        try:
            return emit_result(vd.main())
        except SystemExit as e:
            return e.code

    def test_no_input_is_caller_error(self, cli_argv, synth_cli):
        assert self._run_main(cli_argv, synth_cli) == 2

    def test_json_single_document(self, cli_argv, synth_cli, capsys):
        code = self._run_main(
            cli_argv, [*synth_cli, "--json", "scripts/tools/dx/mytool.py"])
        assert code == 0
        doc = json.loads(capsys.readouterr().out)  # 全文 parse＝單一文件
        assert doc["mode"] == "subset"
        assert "tests/dx/test_mytool.py" in doc["selected"]

    def test_dry_run_text_report(self, cli_argv, synth_cli, capsys):
        code = self._run_main(
            cli_argv, [*synth_cli, "--dry-run", "tests/conftest.py"])
        assert code == 0
        assert "全跑" in capsys.readouterr().out

    def test_check_ok_after_exception(self, cli_argv, synth_repo, tmp_path,
                                      capsys):
        rules_path = _write(
            tmp_path / "rules2.yaml",
            yaml.safe_dump(_rules(unmapped_test_ok=[
                {"test": "tests/ops/test_orphan.py",
                 "justification": "純語意測試"}]), allow_unicode=True))
        code = self._run_main(cli_argv, [
            "--repo-root", str(synth_repo), "--rules", str(rules_path),
            "--check"])
        assert code == 0

    def test_check_fails_on_unmapped(self, cli_argv, synth_cli):
        assert self._run_main(cli_argv, [*synth_cli, "--check"]) == 1

    def test_bad_rules_is_caller_error(self, cli_argv, synth_repo, tmp_path):
        bad = _write(tmp_path / "bad.yaml", "version: 7\n")
        code = self._run_main(cli_argv, [
            "--repo-root", str(synth_repo), "--rules", str(bad), "x.py"])
        assert code == 2

    def test_external_unacked_exits_violation(self, cli_argv, synth_cli,
                                              capsys):
        """F4 fail-closed：外部套件未跑且未 --ack-external → exit 1。"""
        code = self._run_main(
            cli_argv, [*synth_cli, "tests/contract/run_contract_tests.py"])
        assert code == 1
        out = capsys.readouterr().out
        assert "外部套件未跑" in out

    def test_external_acked_exits_ok(self, cli_argv, synth_cli):
        code = self._run_main(
            cli_argv, [*synth_cli, "--ack-external",
                       "tests/contract/run_contract_tests.py"])
        assert code == 0

    def test_json_run_keeps_stdout_one_document(self, cli_argv, synth_cli,
                                                capfd, monkeypatch):
        """#3448：--json --run 時 pytest 的輸出不得進 stdout——stdout 全文是
        run() 寫出的那份文件，pytest 的輸出在 stderr。用 fd 層 capture：子行程
        寫的是 fd 1／fd 2，不是 sys.stdout。"""
        monkeypatch.setattr(vd, "build_pytest_argv", lambda result, n: [
            sys.executable, "-c", "print('PYTEST-NOISE')"])
        code = self._run_main(
            cli_argv, [*synth_cli, "--json", "--run", "scripts/tools/dx/mytool.py"])
        assert code == 0
        out, err = capfd.readouterr()
        doc = json.loads(out)  # 全文 parse＝單一文件
        assert "tests/dx/test_mytool.py" in doc["selected"]
        assert "PYTEST-NOISE" in err

    @pytest.mark.parametrize("json_flag", [[], ["--json"]], ids=["text", "json"])
    def test_run_with_stderr_closed_at_start(self, synth_cli, tmp_path, json_flag):
        """#3448 審查：fd 2 在啟動時就關了（sys.stderr 為 None）時，結束碼與
        修正前相同（0），pytest 的輸出不進 stdout。#3558 起關閉的 fd 2 以唯讀
        /dev/null 補上、sys.stderr 指向可寫的 /dev/null：工具自己的 stderr 行
        也不再進 stdout。"""
        import shutil
        if shutil.which("sh") is None:
            pytest.skip("needs a POSIX sh to start the tool with fd 2 closed")
        script = tmp_path / "drive.py"
        script.write_text(
            "import sys\n"
            f"sys.path[:0] = [{str(_TOOLS / 'dx')!r}, {str(_TOOLS)!r}]\n"
            "import verify_diff as vd, _lib_exitcodes\n"
            "vd.build_pytest_argv = lambda result, n: [sys.executable, '-c', "
            "\"print('PYTEST' + '-NOISE')\"]\n"  # argv itself never spells it
            "_lib_exitcodes.run(vd.main)\n", encoding="utf-8")
        argv = [sys.executable, str(script), *synth_cli, "--run", *json_flag,
                "scripts/tools/dx/mytool.py"]
        proc = subprocess.run(["sh", "-c", '"$@" 2>&-', "sh", *argv],
                              capture_output=False, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8", timeout=120)
        assert proc.returncode == 0, proc.stdout
        if json_flag:
            assert "PYTEST-NOISE" not in proc.stdout

    def test_text_run_keeps_pytest_on_stdout(self, cli_argv, synth_cli,
                                             capfd, monkeypatch):
        """沒有 --json 時不變：pytest 的輸出照舊在 stdout。"""
        monkeypatch.setattr(vd, "build_pytest_argv", lambda result, n: [
            sys.executable, "-c", "print('PYTEST-NOISE')"])
        assert self._run_main(
            cli_argv, [*synth_cli, "--run", "scripts/tools/dx/mytool.py"]) == 0
        assert "PYTEST-NOISE" in capfd.readouterr().out

    def test_json_carries_unrun_external(self, cli_argv, synth_cli, capsys):
        code = self._run_main(
            cli_argv, [*synth_cli, "--json",
                       "tests/contract/run_contract_tests.py"])
        assert code == 1
        doc = json.loads(capsys.readouterr().out)
        assert doc["unrun_external"] == [
            {"suite": "tests/contract", "runner": "make contract-test"}]

    def test_run_external_only_no_full_collection(self, cli_argv, synth_cli,
                                                  monkeypatch):
        """F1（CodeRabbit #3608510380）：external-only diff + --run 不得退化成
        全 repo 收集，且 exit code 仍走 fail-closed（1）。

        監視 subprocess.run——external-only 時**完全不該**呼叫 pytest（空
        target 的 pytest 會收集整個 repo）。exit 1 由 unacked_external 負責。
        """
        calls = []
        real_run = subprocess.run

        def _spy(argv, *a, **kw):
            calls.append(argv)
            # 若真的組出 pytest 就攔下（不讓它真跑全 repo）——但本測試預期
            # 根本走不到這裡。
            if isinstance(argv, list) and "pytest" in argv:
                raise AssertionError(f"不該呼叫 pytest: {argv}")
            return real_run(argv, *a, **kw)

        monkeypatch.setattr(vd.subprocess, "run", _spy)
        code = self._run_main(
            cli_argv, [*synth_cli, "--run",
                       "tests/contract/run_contract_tests.py"])
        assert code == 1  # unacked external → fail-closed
        assert not any(isinstance(c, list) and "pytest" in c for c in calls)

    def test_run_external_only_acked_exits_ok(self, cli_argv, synth_cli,
                                             monkeypatch):
        """external-only + --run + --ack-external → 不跑 pytest、exit 0。

        （只攔 pytest；映射建置用的 git ls-files 仍需放行。）
        """
        real_run = subprocess.run

        def _spy(argv, *a, **kw):
            if isinstance(argv, list) and "pytest" in argv:
                raise AssertionError(f"不該呼叫 pytest: {argv}")
            return real_run(argv, *a, **kw)

        monkeypatch.setattr(vd.subprocess, "run", _spy)
        code = self._run_main(
            cli_argv, [*synth_cli, "--run", "--ack-external",
                       "tests/contract/run_contract_tests.py"])
        assert code == 0


# ============================================================
# 真實 repo 煙霧測試
# ============================================================

# ============================================================
# 映射建置決定性（PR #1156 CI 紅根治：tracked-set 為準的存在性判定）
# ============================================================

class TestTrackedSetDeterminism:
    """存在性判定以 git tracked 集合為準——三類平台相依差異的 regression。

    事故（PR #1156，F5 dict-compare 抓到）：host（Windows worktree）建的
    map 與 CI（Linux normal checkout）現場重建 text_map 不符。三類元凶全是
    檔案系統 .exists() 的平台相依：
      1. `.git` 在 worktree 是檔案、normal checkout 是目錄 → `X/".git"/"HEAD"`
         類 joined-chain 兩邊收進方向相反的垃圾 entries；
      2. Windows FS 大小寫不敏感 → "readme.md" 誤中 README.md；
      3. host-only untracked 產物被收進映射。
    """

    @pytest.fixture
    def git_repo(self, tmp_path):
        """真 git repo（init + add，不需 commit——ls-files 讀 index）。"""
        root = tmp_path / "grepo"
        _write(root / "scripts" / "tools" / "dx" / "mytool.py", "X = 1\n")
        _write(root / "rule-packs" / "pack-a.yaml", "groups: []\n")
        _write(root / "README.md", "# readme\n")
        _write(root / "tests" / "dx" / "test_mytool.py",
               "from pathlib import Path\n"
               "import mytool\n"
               "_ROOT = Path(__file__).resolve().parents[2]\n"
               'P1 = "rule-packs/pack-a.yaml"\n'
               'P2 = "rule-packs/untracked.yaml"\n'
               '_GIT_HEAD = _ROOT / ".git" / "HEAD"\n'
               '_LOWER = _ROOT / "readme.md"\n'
               "def test_x():\n    assert mytool.X == 1\n")
        subprocess.run(["git", "init", "-q"], cwd=str(root), timeout=30,
                       check=True)
        subprocess.run(["git", "add", "-A"], cwd=str(root), timeout=30,
                       check=True)
        # tracked 集合定案後才落地的 host-only 檔（模擬 bench-results 類）
        _write(root / "rule-packs" / "untracked.yaml", "groups: []\n")
        return root

    def test_tracked_ref_in_untracked_ref_out(self, git_repo):
        vmap = vd.build_map(git_repo)
        assert "rule-packs/pack-a.yaml" in vmap["text_map"]
        # 磁碟上存在但 untracked → 不進映射（host-only 產物類）
        assert "rule-packs/untracked.yaml" not in vmap["text_map"]

    def test_git_metadata_chain_never_mapped(self, git_repo):
        """`X/".git"/"HEAD"` chain：.git/HEAD 在磁碟真實存在仍不得入映射。"""
        assert (git_repo / ".git" / "HEAD").is_file()  # 前提成立
        vmap = vd.build_map(git_repo)
        assert ".git" not in vmap["text_map"]
        assert ".git/HEAD" not in vmap["text_map"]

    def test_case_exact_no_lowercase_alias(self, git_repo):
        """`X/"readme.md"` chain：tracked 是 README.md，大小寫必須精確。

        Windows FS 大小寫不敏感時 .is_file() 會誤判存在——tracked 集合
        查表天然 case-exact，本測試在 Windows host 上才是真反例。
        """
        vmap = vd.build_map(git_repo)
        assert "readme.md" not in vmap["text_map"]

    def test_build_map_is_deterministic(self, git_repo):
        m1 = vd.build_map(git_repo)
        _write(git_repo / "scratch-not-tracked.bin", "x\n")  # 干擾檔
        m2 = vd.build_map(git_repo)
        assert m1 == m2

    def test_non_git_falls_back_with_warning(self, synth_repo, capsys):
        assert vd.git_tracked_paths(synth_repo) is None
        vd.build_map(synth_repo)
        assert "非 git 環境" in capsys.readouterr().err

    def test_real_repo_tracked_set_available(self):
        tracked = vd.git_tracked_paths(vd.REPO_ROOT)
        assert tracked is not None
        files, dirs = tracked
        assert "scripts/tools/dx/verify_diff.py" in files
        assert "scripts/tools/dx" in dirs
        assert not any(p.startswith(".git/") or p == ".git" for p in files)


@pytest.fixture(scope="module")
def real_map():
    """真實 repo 的映射（module scope——build 一次 ~1.5s，多測試共用）。"""
    return vd.build_map(vd.REPO_ROOT)


@pytest.fixture(scope="module")
def real_rules():
    return vd.load_rules(vd.DEFAULT_RULES_PATH)


class TestRealRepoSmoke:
    def test_sync_counts_maps_to_its_test(self, real_map):
        assert "tests/dx/test_sync_counts.py" in \
            real_map["import_map"]["scripts/tools/dx/sync_counts.py"]

    def test_repo_check_is_green(self, real_rules):
        """全 test 檔可達（--check 的 repo 守門）。"""
        problems, _ = vd.check_map(vd.REPO_ROOT, real_rules)
        assert problems == [], problems

    # ── 外審 F1-F3 反例釘死：非 pytest gate 輸入 / module 常數間接依賴 ──

    @pytest.mark.parametrize("changed", [
        "try-local/alertmanager.yml",
        "k8s/03-monitoring/configmap-alertmanager.yaml",
    ])
    def test_am_config_change_flags_inhibit_gate(self, real_map, real_rules,
                                                 changed):
        """F1：手寫 AM config 變更必須提示 #1132 inhibit 語意 gate。"""
        r = vd.select_tests([changed], real_map, real_rules, vd.REPO_ROOT)
        ext = r["external_suites"]
        assert "tests/alertmanager-inhibit" in ext
        assert ext["tests/alertmanager-inhibit"]["runner"] == \
            "make test-am-inhibit"

    @pytest.mark.parametrize("changed,expected_test", [
        # F2：live-file dogfood via module 常數（三層自動映射構不到）
        ("docs/internal/dev-rules.md",
         "tests/lint/test_check_dev_rules_enforcement.py"),
        ("components/da-tools/app/entrypoint.py",
         "tests/lint/test_check_cli_coverage.py"),
        # F3：docstring 承重的 text-ref 固化為 override
        ("docs/interactive/index.html",
         "tests/lint/test_check_hub_badge_drift.py"),
    ])
    def test_module_constant_dependencies_selected(self, real_map, real_rules,
                                                   changed, expected_test):
        r = vd.select_tests([changed], real_map, real_rules, vd.REPO_ROOT)
        # 可能被併進已選 suite 目錄；檢查單檔或其所屬 suite 任一在選集
        hit = expected_test in r["selected"] or any(
            expected_test.startswith(d.rstrip("/") + "/")
            for d in r["selected"] if not d.endswith(".py"))
        assert hit, (changed, sorted(r["selected"]))
        reasons = r["selected"].get(expected_test, [])
        assert any(x.startswith("override") for x in reasons), reasons
