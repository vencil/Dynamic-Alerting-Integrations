#!/usr/bin/env python3
"""test_assemble_config_dir.py — assemble_config_dir.py 測試。

pytest style：使用 plain assert + conftest fixtures。

驗證:
  1. discover_yamls() — YAML 檔案探索
  2. _file_sha256() — 確定性 hash 計算
  3. detect_conflicts() — 衝突偵測（含 platform files）
  4. assemble() — 檔案組裝（含 dry-run）
  5. build_manifest() — 組裝清單產生
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from _platform_fs import symlink_or_skip  # noqa: E402
from _go_refusal import refuses  # noqa: E402  (#3206)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "tools"))
import _lib_tenant_uniqueness as tu  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, emit_result  # noqa: E402

from assemble_config_dir import (
    _file_sha256,
    assemble,
    build_manifest,
    detect_conflicts,
    discover_yamls,
    is_platform_file,
)
import assemble_config_dir  # noqa: E402


def main():
    """`assemble_config_dir.main()` the way `run()` ends it (#3216): a
    `--json` Report's document written to stdout, its status returned."""
    return emit_result(assemble_config_dir.main())


# ── Helpers ───────────────────────────────────────────────────

def _refused(capsys, fn, *args):
    """*fn(*args)* ends the run through the shared fail-closed exit (#3206):
    exit 2; its stderr, for the paths it names."""
    with pytest.raises(SystemExit) as ei:
        fn(*args)
    assert ei.value.code == 2
    return capsys.readouterr().err


def _rc():
    """`main()`'s exit: its return, or the code of a `SystemExit` (the
    shared refusal ends the run from inside the reader, #3206)."""
    try:
        return main()
    except SystemExit as exc:
        return exc.code


def _write_file(path, content="a: 1"):
    """寫入檔案並設定安全權限。"""
    p = Path(path)
    p.write_text(content, encoding="utf-8")
    os.chmod(p, 0o600)
    return p


# ============================================================
# discover_yamls
# ============================================================

class TestDiscoverYamls:
    """discover_yamls() YAML 檔案探索。"""

    def test_finds_yaml_files(self, config_dir):
        """正確發現 .yaml 檔案。"""
        _write_file(os.path.join(config_dir, "a.yaml"))
        _write_file(os.path.join(config_dir, "b.yaml"), "b: 2")
        _write_file(os.path.join(config_dir, "c.txt"), "not yaml")
        result = discover_yamls(Path(config_dir))
        assert len(result) == 2
        assert all(f.suffix == ".yaml" for f in result)

    def test_missing_dir_raises(self):
        """不存在的目錄是呼叫端錯誤（#3276：共用的路徑判定）。"""
        from _lib_exitcodes import CallerError
        with pytest.raises(CallerError) as exc:
            discover_yamls(Path("/nonexistent/dir"))
        assert exc.value.reason == "dir_not_found"

    def test_empty_dir(self, config_dir):
        """空目錄回傳空清單。"""
        assert discover_yamls(Path(config_dir)) == []

    def test_sorted_order(self, config_dir):
        """結果按字母排序。"""
        _write_file(os.path.join(config_dir, "c.yaml"))
        _write_file(os.path.join(config_dir, "a.yaml"))
        _write_file(os.path.join(config_dir, "b.yaml"))
        result = discover_yamls(Path(config_dir))
        names = [f.name for f in result]
        assert names == ["a.yaml", "b.yaml", "c.yaml"]

    @pytest.mark.parametrize("carrier", ["alpha.yml", "Alpha.YAML"])
    def test_sees_yml_and_upper_case_the_same_as_yaml(self, tmp_path, carrier):
        """#1603 — a `.yml` / `.YAML` shard file is discovered like `.yaml`.

        WHY: the exporter reads both spellings, so a shard file this tool
        does not discover is a tenant silently missing from the assembled
        config-dir. Measured before the fix: `alpha.yaml` discovered,
        `alpha.yml` / `Alpha.YAML` not — same answer as an empty shard.
        The `none` arm is the sensitivity control.
        """
        seen = {}
        for arm, name in (("yaml", "alpha.yaml"), ("other", carrier),
                          ("none", None)):
            d = tmp_path / arm
            d.mkdir()
            _write_file(d / "_defaults.yaml", "defaults: {}")
            if name:
                _write_file(d / name, "tenants:\n  alpha:\n    x: 1\n")
            seen[arm] = [p.name for p in discover_yamls(d)]
        assert seen["yaml"] != seen["none"], "fixture is vacuous"
        assert len(seen["other"]) == len(seen["yaml"]) and carrier in seen["other"], (
            f"{carrier} was not discovered: {seen['other']}")

    def test_yml_shard_is_merged_and_can_conflict(self, tmp_path):
        """Blast radius of #1603 here: a `.yml` shard now REACHES the merge.

        Before: `alpha.yml` in shard 2 was dropped from `file_map` without
        a word. After: it is merged, and two `.yml` shards with the same
        name and different bodies are a conflict like their `.yaml` twins.
        """
        s1, s2 = tmp_path / "s1", tmp_path / "s2"
        s1.mkdir()
        s2.mkdir()
        _write_file(s1 / "beta.yaml", "tenants:\n  beta:\n    x: 1\n")
        _write_file(s2 / "alpha.yml", "tenants:\n  alpha:\n    x: 1\n")
        conflicts, fmap = detect_conflicts([s1, s2])
        assert "alpha.yml" in fmap and conflicts == {}
        _write_file(s1 / "alpha.yml", "tenants:\n  alpha:\n    x: 2\n")
        conflicts, fmap = detect_conflicts([s1, s2])
        assert "alpha.yml" in conflicts and "alpha.yml" not in fmap


# ============================================================
# _file_sha256
# ============================================================

class TestFileSha256:
    """_file_sha256() 確定性 hash 計算。"""

    def test_deterministic(self, config_dir):
        """同一檔案多次計算 hash 結果相同。"""
        p = _write_file(os.path.join(config_dir, "test.yaml"), "test content")
        h1 = _file_sha256(p)
        h2 = _file_sha256(p)
        assert h1 == h2
        assert len(h1) == 64

    def test_different_content_different_hash(self, config_dir):
        """不同內容產生不同 hash。"""
        p1 = _write_file(os.path.join(config_dir, "a.yaml"), "a: 1")
        p2 = _write_file(os.path.join(config_dir, "b.yaml"), "b: 2")
        assert _file_sha256(p1) != _file_sha256(p2)


# ============================================================
# detect_conflicts
# ============================================================

class TestDetectConflicts:
    """detect_conflicts() 衝突偵測。"""

    def test_no_conflicts(self, config_dir):
        """不同檔名無衝突。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        _write_file(src_a / "db-a.yaml")
        _write_file(src_b / "db-b.yaml", "b: 2")
        conflicts, file_map = detect_conflicts([src_a, src_b])
        assert len(conflicts) == 0
        assert len(file_map) == 2

    def test_real_conflict(self, config_dir):
        """同名不同內容檔案為真實衝突。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        _write_file(src_a / "db-a.yaml", "a: 1")
        _write_file(src_b / "db-a.yaml", "a: 99")
        conflicts, file_map = detect_conflicts([src_a, src_b])
        assert "db-a.yaml" in conflicts
        assert "db-a.yaml" not in file_map

    def test_identical_not_conflict(self, config_dir):
        """同名同內容檔案非衝突。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        content = "tenants:\n  db-a:\n    x: '1'"
        _write_file(src_a / "db-a.yaml", content)
        _write_file(src_b / "db-a.yaml", content)
        conflicts, file_map = detect_conflicts([src_a, src_b])
        assert len(conflicts) == 0
        assert "db-a.yaml" in file_map

    def test_platform_file_first_wins(self, config_dir):
        """Platform 檔案重複時第一個 source 優先。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        _write_file(src_a / "_defaults.yaml", "d: 1")
        _write_file(src_b / "_defaults.yaml", "d: 2")
        conflicts, file_map = detect_conflicts([src_a, src_b])
        assert "_defaults.yaml" in conflicts
        assert "_defaults.yaml" in file_map
        assert file_map["_defaults.yaml"] == src_a / "_defaults.yaml"

    def test_empty_sources(self):
        """空 sources 清單回傳空結果。"""
        conflicts, file_map = detect_conflicts([])
        assert conflicts == {}
        assert file_map == {}

    def test_three_way_conflict(self, config_dir):
        """三方衝突全部報告。"""
        dirs = []
        for name in ["team-a", "team-b", "team-c"]:
            d = Path(config_dir) / name
            d.mkdir()
            _write_file(d / "db-x.yaml", f"val: {name}")
            dirs.append(d)
        conflicts, file_map = detect_conflicts(dirs)
        assert "db-x.yaml" in conflicts
        assert len(conflicts["db-x.yaml"]) == 3


# ============================================================
# assemble
# ============================================================

class TestAssemble:
    """assemble() 檔案組裝。"""

    def test_copies_files(self, config_dir):
        """正確複製檔案到輸出目錄。"""
        src = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        src.mkdir()
        # A tenant file the exporter reads (#3671: a top-level `a:` is no
        # reader's, and da-guard write refuses it).
        _write_file(src / "a.yaml", "tenants:\n  ta:\n    container_cpu: \"1\"\n")
        file_map = {"a.yaml": src / "a.yaml"}
        count = assemble(file_map, out)
        assert count == 1
        assert (out / "a.yaml").exists()
        assert (out / "a.yaml").read_text(encoding="utf-8") == "tenants:\n  ta:\n    container_cpu: \"1\"\n"

    def test_dry_run_does_not_write(self, config_dir):
        """dry-run 模式不寫入檔案。"""
        src = Path(config_dir) / "src"
        src.mkdir()
        _write_file(src / "a.yaml", "tenants:\n  ta:\n    container_cpu: \"1\"\n")
        out = Path(config_dir) / "nonexistent-output"
        file_map = {"a.yaml": src / "a.yaml"}
        count = assemble(file_map, out, dry_run=True)
        assert count == 1
        assert not out.exists()

    def test_empty_file_map(self, config_dir):
        """空 file_map 不複製任何檔案。"""
        out = Path(config_dir) / "out"
        count = assemble({}, out)
        assert count == 0

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="Windows file ACL semantics don't match Unix mode bits "
               "(group/other distinction collapses to 0o666); this test "
               "asserts Unix-specific semantics.",
    )
    def test_file_permissions(self, config_dir):
        """#3206：檔案由 da-guard write 放進去；#3535：conf.d 屬 repo 生成物，
        新檔與被取代的檔一律 0644（不沿用來源或 `--output` 原檔的權限）。"""
        src = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        src.mkdir()
        _write_file(src / "a.yaml", "tenants:\n  t-a: {}\n")
        _write_file(src / "b.yaml", "tenants:\n  t-b: {}\n")
        os.chmod(src / "a.yaml", 0o600)
        out.mkdir()
        _write_file(out / "b.yaml", "tenants:\n  t-b:\n    cpu: '1'\n")
        os.chmod(out / "b.yaml", 0o640)
        assemble({"a.yaml": src / "a.yaml", "b.yaml": src / "b.yaml"}, out)
        assert os.stat(out / "a.yaml").st_mode & 0o777 == 0o644
        assert os.stat(out / "b.yaml").st_mode & 0o777 == 0o644
        assert (out / "b.yaml").read_text(encoding="utf-8") == "tenants:\n  t-b: {}\n"


class TestAssembleWritesThroughDaGuard:
    """#3206（ADR-036 §2：只有 Go 寫 conf.d）：`assemble()` 把 file_map 做成一批
    `copy` 交給 `da-guard write`，整批一次判定、全部通過才寫；`--check` 問同一批的
    dry run。"""

    # #3832: a rootless output tree is judged by the key verdict, so the
    # shard writes keys a reader reads: a default-armed threshold (as written,
    # `010`) and `_metadata` for the non-ASCII text in flow style.
    _BODY = ("# owned by team-b — 團隊 B\ntenants:\n  t-b:\n"
             "    container_cpu: 010 # as written\n    _metadata: {owner: \"警報\"}\n")

    def test_the_bytes_are_the_sources_as_they_are(self, config_dir):
        src = Path(config_dir) / "src"
        src.mkdir()
        (src / "b.yaml").write_bytes(self._BODY.encode("utf-8"))
        out = Path(config_dir) / "out"
        assert assemble({"b.yaml": src / "b.yaml"}, out) == 1
        assert (out / "b.yaml").read_bytes() == self._BODY.encode("utf-8")

    def test_a_symlinked_source_file_is_copied_as_the_file_it_names(self, config_dir):
        """da-guard 不跟隨 copy 來源的 symlink；來源的 walk 經連結讀到的那個檔，
        就是送過去的那個（`copy_entries` 送 realpath）。"""
        real = Path(config_dir) / "real"
        real.mkdir()
        (real / "b.yaml").write_bytes(self._BODY.encode("utf-8"))
        src = Path(config_dir) / "src"
        src.mkdir()
        symlink_or_skip(real / "b.yaml", src / "b.yaml")
        out = Path(config_dir) / "out"
        assemble({"b.yaml": src / "b.yaml"}, out)
        assert (out / "b.yaml").read_bytes() == self._BODY.encode("utf-8")
        assert not (out / "b.yaml").is_symlink()

    def _linked_output(self, config_dir):
        """A source shard, and an `--output` whose `a.yaml` is a file symlink:
        `da-guard write` never replaces a link (reason `symlink`)."""
        src = Path(config_dir) / "src"
        src.mkdir()
        _write_file(src / "a.yaml", "tenants:\n  t-a: {}\n")
        _write_file(src / "c.yaml", "tenants:\n  t-c: {}\n")
        elsewhere = Path(config_dir) / "elsewhere.yaml"
        _write_file(elsewhere, "tenants:\n  t-a: {}\n")
        out = Path(config_dir) / "out"
        out.mkdir()
        symlink_or_skip(elsewhere, out / "a.yaml")
        return src, out

    def test_one_refused_file_writes_none(self, config_dir, cli_argv, capsys):
        src, out = self._linked_output(config_dir)
        cli_argv("assemble", "--sources", str(src), "--output", str(out))
        assert _rc() == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "assemble_config_dir: ERROR: a.yaml: symlink:" in err, err
        assert sorted(p.name for p in out.iterdir()) == ["a.yaml"]  # c.yaml not written either

    def test_check_asks_the_same_batch_and_writes_nothing(self, config_dir, cli_argv, capsys):
        src, out = self._linked_output(config_dir)
        cli_argv("assemble", "--sources", str(src), "--output", str(out), "--check")
        assert _rc() == EXIT_CALLER_ERROR
        assert "assemble_config_dir: ERROR: a.yaml: symlink:" in capsys.readouterr().err
        assert sorted(p.name for p in out.iterdir()) == ["a.yaml"]

    def test_a_refused_batch_leaves_no_new_output_directory(self, config_dir, cli_argv, capsys):
        """`--output` 由這一輪建立時，整批被拒就移除（`write_all_or_exit` 的
        make_root）。這裡被拒的是 worsens_tree 以外的單檔拒絕：一個 parse-tree 讀不了
        的來源（重複鍵）——它在來源端就被共用的 fail-closed 擋下，所以改以函式層呼叫
        `assemble()` 直接送批次。"""
        src = Path(config_dir) / "src"
        src.mkdir()
        _write_file(src / "a.yaml", "tenants:\n  t-a: {}\n")
        _write_file(src / "b.yaml", "tenants:\n  t-b: {}\n  t-b: {}\n")
        out = Path(config_dir) / "new" / "out"
        with pytest.raises(SystemExit) as ei:
            assemble({"a.yaml": src / "a.yaml", "b.yaml": src / "b.yaml"}, out)
        assert ei.value.code == EXIT_CALLER_ERROR
        assert "b.yaml: read_back_mismatch:" in capsys.readouterr().err
        assert not (Path(config_dir) / "new").exists()


# ============================================================
# build_manifest
# ============================================================

class TestBuildManifest:
    """build_manifest() 組裝清單產生。"""

    def test_basic_manifest(self, config_dir):
        """基本清單結構正確。"""
        p = _write_file(os.path.join(config_dir, "a.yaml"))
        file_map = {"a.yaml": p}
        manifest = build_manifest([Path(config_dir)], file_map, {})
        assert manifest["file_count"] == 1
        assert "a.yaml" in manifest["files"]
        assert len(manifest["files"]["a.yaml"]["sha256"]) == 64

    def test_manifest_with_conflicts(self, config_dir):
        """清單正確記錄衝突資訊。"""
        p = _write_file(os.path.join(config_dir, "a.yaml"))
        file_map = {"a.yaml": p}
        conflicts = {
            "_defaults.yaml": [
                ("team-a", Path("/tmp/team-a/_defaults.yaml")),
                ("team-b", Path("/tmp/team-b/_defaults.yaml")),
            ]
        }
        manifest = build_manifest([Path(config_dir)], file_map, conflicts)
        assert "_defaults.yaml" in manifest["conflicts"]
        assert len(manifest["conflicts"]["_defaults.yaml"]) == 2

    def test_manifest_empty_file_map(self, config_dir):
        """空 file_map 清單 file_count=0。"""
        manifest = build_manifest([Path(config_dir)], {}, {})
        assert manifest["file_count"] == 0
        assert manifest["files"] == {}

    def test_manifest_sources_list(self, config_dir):
        """清單正確記錄 sources 路徑。"""
        src_a = Path(config_dir) / "a"
        src_b = Path(config_dir) / "b"
        manifest = build_manifest([src_a, src_b], {}, {})
        assert len(manifest["sources"]) == 2


# ============================================================
# main() CLI integration
# ============================================================

class TestMainCLI:
    """main() CLI 整合測試。"""

    def _setup_sources(self, config_dir):
        """建立兩個 source 目錄，各含一個 tenant YAML。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        # #3832: default-armed keys, read in the rootless output tree too.
        _write_file(src_a / "db-a.yaml", "tenants:\n  db-a:\n    container_cpu: '1'")
        _write_file(src_b / "db-b.yaml", "tenants:\n  db-b:\n    container_memory: '2'")
        return f"{src_a},{src_b}"

    def test_check_mode_no_conflicts(self, config_dir, monkeypatch, cli_argv):
        """--check 模式無衝突回傳 0。"""
        sources = self._setup_sources(config_dir)
        cli_argv("assemble", "--sources", sources, "--check")
        assert main() == 0

    def test_check_mode_json(self, config_dir, monkeypatch, capsys, cli_argv):
        """--check --json 輸出 JSON 格式。"""
        sources = self._setup_sources(config_dir)
        cli_argv("assemble", "--sources", sources, "--check", "--json")
        assert main() == 0
        output = json.loads(capsys.readouterr().out)
        assert output["status"] == "ok"
        assert output["file_count"] == 2

    def test_assemble_mode(self, config_dir, monkeypatch, cli_argv):
        """組裝模式正確複製檔案。"""
        sources = self._setup_sources(config_dir)
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", sources, "--output", str(out))
        assert main() == 0
        assert (out / "db-a.yaml").exists()
        assert (out / "db-b.yaml").exists()

    def test_assemble_with_manifest(self, config_dir, monkeypatch, cli_argv):
        """組裝模式產生 manifest JSON。"""
        sources = self._setup_sources(config_dir)
        out = Path(config_dir) / "output"
        manifest_path = Path(config_dir) / "manifest.json"
        cli_argv("assemble", "--sources", sources, "--output", str(out), "--manifest", str(manifest_path))
        assert main() == 0
        assert manifest_path.exists()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["file_count"] == 2

    def test_conflict_returns_1(self, config_dir, monkeypatch, cli_argv):
        """檔案衝突回傳 exit code 1。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        _write_file(src_a / "db-a.yaml", "a: 1")
        _write_file(src_b / "db-a.yaml", "a: 99")
        cli_argv("assemble", "--sources", f"{src_a},{src_b}", "--check")
        assert main() == 1

    def test_conflict_json_output(self, config_dir, monkeypatch, capsys, cli_argv):
        """衝突時 --json 輸出衝突詳情。"""
        src_a = Path(config_dir) / "team-a"
        src_b = Path(config_dir) / "team-b"
        src_a.mkdir()
        src_b.mkdir()
        _write_file(src_a / "db-a.yaml", "a: 1")
        _write_file(src_b / "db-a.yaml", "a: 99")
        cli_argv("assemble", "--sources", f"{src_a},{src_b}", "--check", "--json")
        assert main() == 1
        output = json.loads(capsys.readouterr().out)
        assert output["status"] == "conflict"
        assert "db-a.yaml" in output["conflicts"]

    def test_missing_source_returns_2(self, config_dir, monkeypatch, cli_argv):
        """不存在的 source 目錄回傳 exit code 2。"""
        cli_argv('assemble', '--sources', '/nonexistent/dir', '--check')
        from _lib_exitcodes import CallerError  # rc 2 at run()'s exit (#3276)
        with pytest.raises(CallerError) as exc:
            main()
        assert exc.value.reason == "dir_not_found"

    def test_assemble_json_output(self, config_dir, monkeypatch, capsys, cli_argv):
        """組裝模式 --json 輸出結構化結果。"""
        sources = self._setup_sources(config_dir)
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", sources, "--output", str(out), "--json")
        assert main() == 0
        output = json.loads(capsys.readouterr().out)
        assert output["status"] == "ok"
        assert output["file_count"] == 2

    def test_a_manifest_file_beside_the_json_document(self, config_dir, capsys, cli_argv):
        """#3107 ④: under --json the report IS the --json document — the tool
        claims stdout under that name, so `run()` printing it is no second
        owner (the safety net in `_write_report` would otherwise refuse it)."""
        from _lib_exitcodes import emit_result
        sources = self._setup_sources(config_dir)
        out = Path(config_dir) / "output"
        manifest = Path(config_dir) / "manifest.json"
        cli_argv("assemble", "--sources", sources, "--output", str(out),
                 "--manifest", str(manifest), "--json")
        assert emit_result(main()) == 0
        captured = capsys.readouterr()
        assert json.loads(captured.out)["status"] == "ok", captured.err
        assert json.loads(manifest.read_text(encoding="utf-8"))["file_count"] == 2

    def test_the_validate_flag_was_removed(self, config_dir, capsys, cli_argv):
        """#3206: every file `--validate` called an ERROR is refused before
        assembly by the shared conf.d refusal, so the flag was removed: it is
        now an unknown argument (usage error, rc 2), nothing written."""
        sources = self._setup_sources(config_dir)
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", sources, "--output", str(out), "--validate")
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == EXIT_CALLER_ERROR
        assert "unrecognized arguments: --validate" in capsys.readouterr().err
        assert not out.exists()


# ============================================================
# #1794 — the question the filename key cannot ask
# ============================================================

_TENANT_DOC = "tenants:\n  {t}:\n    mysql_connection_usage_percent: {v}\n"


def _shard(root, name, *files):
    """Build a source dir; `files` are (filename, tenant_id, value) triples."""
    d = Path(root) / name
    d.mkdir(parents=True, exist_ok=True)
    for fn, tenant, value in files:
        _write_file(d / fn, _TENANT_DOC.format(t=tenant, v=value))
    return d


class TestDuplicateTenantRefusal:
    """⛔ The exporter rejects on "one tenant id, two files"; the assembler
    grouped by filename, so it could build that artifact and exit 0.

    `config_hierarchy.go` compares ids and never looks at a name, so the two
    arms below are the same defect wearing different filenames. Both were
    measured on `origin/main` before the fix: rc 0, both carriers written, and
    `validate_config --config-dir <output>` answering `tenant_uniqueness:
    fail` on the very same directory.
    """

    def test_two_spellings_of_one_stem_are_refused(self, config_dir, cli_argv):
        s = _shard(config_dir, "team-a",
                   ("db-a.yaml", "db-a", 50), ("db-a.yml", "db-a", 90))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 1
        assert not out.exists(), "a rejected tree was written anyway"

    def test_two_stems_declaring_one_tenant_are_refused(self, config_dir, cli_argv):
        """The arm a stem-keyed grouping is structurally blind to.

        `db-a.yaml` + `legacy-db-a.yaml` share no stem — and share the same
        `.yaml` spelling, so the extension axis is not even in play — yet they
        reach the identical whole-directory rejection. A fix that grouped by
        stem would leave this exactly as it was.
        """
        s = _shard(config_dir, "team-a",
                   ("db-a.yaml", "db-a", 50), ("legacy-db-a.yaml", "db-a", 90))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 1
        assert not out.exists()

    def test_one_tenant_split_across_two_sources_is_refused(self, config_dir, cli_argv):
        """The module's exit table has always read `1 conflict detected (same
        tenant in multiple sources)`. Until #1794 the filename key implemented
        it only where both carriers happen to share a name (measured on the
        parent commit: two sources, both `db-a.yaml`, rc 1). The moment they
        do not — this test — nothing asked the question."""
        a = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        b = _shard(config_dir, "team-b", ("db-a.yml", "db-a", 90))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", f"{a},{b}", "--output", str(out))
        assert main() == 1

    def test_two_spellings_declaring_different_tenants_still_assemble(
            self, config_dir, cli_argv):
        """CONTROL — must stay quiet.

        The exporter accepts this tree (measured), so a refusal here would be
        a fix that simply rejects any directory holding both spellings. It
        also keeps the refusals above from being satisfiable by the extension
        axis, which is a different question (#1603).
        """
        s = _shard(config_dir, "team-a",
                   ("db-a.yaml", "db-a", 50), ("db-a.yml", "db-b", 90))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
        assert (out / "db-a.yaml").exists() and (out / "db-a.yml").exists()

    def test_check_mode_asks_the_same_question(self, config_dir, cli_argv):
        """`sharded-check` is the dry run of `sharded-assemble`. If the check
        answers a narrower question than the write path, its green is the
        thing that gets trusted."""
        s = _shard(config_dir, "team-a",
                   ("db-a.yaml", "db-a", 50), ("db-a.yml", "db-a", 90))
        cli_argv("assemble", "--sources", str(s), "--check")
        assert main() == 1

    def test_json_refusal_is_one_document_and_names_the_check(
            self, config_dir, capsys, cli_argv):
        s = _shard(config_dir, "team-a",
                   ("db-a.yaml", "db-a", 50), ("db-a.yml", "db-a", 90))
        cli_argv("assemble", "--sources", str(s), "--check", "--json")
        assert main() == 1
        payload = json.loads(capsys.readouterr().out)   # one document or this raises
        # The wire value is pinned as a literal (consumers read it); the
        # check NAME comes from the helper, because a rename there has to
        # travel to whatever this producer prints.
        assert payload["status"] == "duplicate"
        assert payload["check"] == tu.CHECK_NAME
        assert tu.EXIT_FOR[tu.UNMEASURED] == 2, (
            "both producers map could-not-measure to caller error")
        assert any("db-a" in line for line in payload["details"])

    def test_cannot_measure_is_not_read_as_clean(self, config_dir, cli_argv,
                                                 monkeypatch):
        """A validator that cannot be parsed is not a validator that passed.

        Patches `subprocess.run` on the stdlib module — the object
        `_lib_tenant_uniqueness` calls — so the arm under test is the real
        classification path, not a stubbed verdict.
        """
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        out = Path(config_dir) / "output"

        class _R:
            returncode = 0
            stdout = "not json at all"
            stderr = ""

        real_run = subprocess.run

        def run(*a, **k):
            # #3206: the conf.d read is a da-guard subprocess too
            # (`parse-tree`); only the validator is faked.
            cmd = a[0] if a else k.get("args")
            if isinstance(cmd, (list, tuple)) and "parse-tree" in cmd:
                return real_run(*a, **k)
            return _R()

        monkeypatch.setattr(subprocess, "run", run)
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 2
        assert not out.exists()


class TestABrokenCarrierFailsTheAssembly:
    """`--validate` once printed `ERROR: ...` and returned 0 for every input
    (#1794); since #3206 a carrier the exporter cannot serve refuses the
    assembly itself, and the flag is gone."""

    def test_an_unparseable_carrier_refuses_even_without_validate(
            self, config_dir, cli_argv):
        """Deliberate, and a consequence of the duplicate-tenant gate rather
        than of `--validate`: a carrier the checker cannot open is where a
        second declaration hides, so `tenant_uniqueness` answers `warn` and
        this tool refuses instead of writing a tree it could not vet. The
        sibling producer's gate already behaves this way (#1783).
        """
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        _write_file(s / "broken.yaml", "tenants:\n  - [unclosed\n")
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 2
        assert not out.exists()

    def test_a_non_mapping_carrier_is_refused_before_the_gate(
            self, config_dir, cli_argv, capsys):
        """A non-mapping top level parses fine, so `check_tenant_uniqueness`
        skips it — but the exporter does not serve it (`top_level_not_mapping`
        is a path da-guard validation names), so reading the source refuses
        the run (#3206), nothing written.
        """
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        _write_file(s / "scalar.yaml", "just-a-string\n")
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 2
        assert "ERROR: scalar.yaml:" in capsys.readouterr().err
        assert not out.exists()

    def test_an_empty_carrier_does_not_fail(self, config_dir, cli_argv):
        """CONTROL — an empty carrier is a placeholder, not a broken one."""
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        _write_file(s / "placeholder.yaml", "")
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0


class TestPlatformFileSpelling:
    """`PLATFORM_FILES` was two literal `.yaml` names, so the other spellings
    of the same platform ROLE fell through to the tenant path — measured on
    `origin/main`: two sources each holding `_defaults.yml` printed
    `❌ 1 tenant conflict(s)` and exited 1, where the `.yaml` pair printed the
    first-source-wins warning and exited 0.
    """

    @pytest.mark.parametrize("name", [
        "_defaults.yaml", "_defaults.yml", "_defaults.YAML", "_DEFAULTS.yml",
        "_profiles.yaml", "_profiles.yml", "_Profiles.YAML",
    ])
    def test_every_spelling_of_a_platform_role_is_one(self, name):
        assert is_platform_file(name)

    @pytest.mark.parametrize("name", [
        "db-a.yaml", "db-a.yml",
        # ⛔ EXACT, not a prefix: the exporter merges neither of these into a
        # chain, and Go's class (`defaults` only for the two literals) says so.
        "_defaults-multidb.yaml", "_profiles-extra.yaml",
        # Other `_`-prefixed control files keep the tenant-path policy
        # (refuse on divergence) deliberately: first-source-wins would drop a
        # second shard's routing profiles without a word.
        "_routing_profiles.yaml", "_instance_mapping.yaml",
        "_defaults.json", "_defaults",
    ])
    def test_other_names_are_not_platform_files(self, name):
        assert not is_platform_file(name)

    def test_the_defaults_half_is_gos_class(self):
        """⛔ One fact, one owner (#3206): every name Go classes `defaults`
        (names mode) is a platform file here, and the class this module is
        handed decides — not the spelling. A name rule of this module's own
        that disagreed with Go's class would fail the second half."""
        import _lib_parse_tree

        names = ["_defaults.yaml", "_defaults.yml", "_DEFAULTS.YAML",
                 "_defaults-multidb.yaml", "db-a.yaml", "_profiles.yaml"]
        classes = _lib_parse_tree.classify_names(names)
        shared = {n for n in names if classes[n].cls == "defaults"}
        assert shared, "fixture is vacuous — Go classed nothing a carrier"
        assert shared <= {n for n in names if is_platform_file(n)}
        assert is_platform_file("db-a.yaml", "defaults")
        assert not is_platform_file("_defaults.yaml", "tenant")

    def test_a_yml_defaults_pair_takes_the_platform_policy(self, config_dir,
                                                           cli_argv, capsys):
        """First source wins with a warning — not `tenant conflict`, which is
        both the wrong name and the wrong policy for a platform carrier."""
        a = Path(config_dir) / "team-a"
        b = Path(config_dir) / "team-b"
        a.mkdir()
        b.mkdir()
        _write_file(a / "_defaults.yml", "defaults:\n  mysql_connection_usage_percent: 10\n")
        _write_file(b / "_defaults.yml", "defaults:\n  mysql_connection_usage_percent: 20\n")
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", f"{a},{b}", "--output", str(out))
        assert main() == 0
        printed = capsys.readouterr().out
        assert "Platform file duplicates" in printed
        assert "tenant conflict" not in printed
        assert (out / "_defaults.yml").read_text(
            encoding="utf-8") == "defaults:\n  mysql_connection_usage_percent: 10\n"

    def test_two_carrier_spellings_are_one_platform_duplicate(
            self, config_dir, cli_argv, capsys):
        """#1674: `a/_defaults.yaml` + `b/_defaults.yml` used to assemble
        silently (rc 0) into a directory holding BOTH, where every plane now
        reads the `.yaml` only and drops `b`'s defaults. Same policy as the
        identical-name duplicate above: reported, first source wins, one
        carrier in the output."""
        a = Path(config_dir) / "team-a"
        b = Path(config_dir) / "team-b"
        a.mkdir()
        b.mkdir()
        _write_file(a / "_defaults.yaml", "defaults:\n  mysql_connection_usage_percent: 10\n")
        _write_file(b / "_defaults.yml", "defaults:\n  mysql_connection_usage_percent: 20\n")
        # A key the carrier declares: one it does not is read by nothing,
        # and `da-guard write` refuses to write it (#3489).
        _write_file(b / "tenant-b.yaml", "tenants:\n  t-b:\n    mysql_connection_usage_percent: '1'\n")
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", f"{a},{b}", "--output", str(out))
        assert main() == 0
        printed = capsys.readouterr().out
        assert "Platform file duplicates" in printed
        assert "_defaults.yml ← " in printed
        assert (out / "_defaults.yaml").is_file()
        assert not (out / "_defaults.yml").exists()
        assert (out / "tenant-b.yaml").is_file()

    def test_a_leftover_carrier_spelling_in_output_is_refused(
            self, config_dir, cli_argv, capsys):
        """#1674 round 2: source `a/_defaults.yml` + a stale
        `out/_defaults.yaml` from an earlier run used to exit 0 with "the
        exporter reads them too" — false: the exporter reads the stale
        `.yaml` only. Refused, naming the leftover and the remedy."""
        a = Path(config_dir) / "team-a"
        a.mkdir()
        _write_file(a / "_defaults.yml", "defaults:\n  mysql_connection_usage_percent: 10\n")
        _write_file(a / "tenant-a.yaml", "tenants:\n  t-a:\n    x: '1'\n")
        out = Path(config_dir) / "output"
        out.mkdir()
        _write_file(out / "_defaults.yaml", "defaults:\n  mysql_connection_usage_percent: 99\n")
        cli_argv("assemble", "--sources", str(a), "--output", str(out))
        assert main() == 1
        err = capsys.readouterr().err
        assert "_defaults.yaml that no source produces" in err, err
        assert "would read _defaults.yaml" in err, err
        assert "reads them too" not in err, err

    def test_a_leftover_of_the_same_spelling_is_not_this_conflict(
            self, config_dir, cli_argv):
        """Counterfactual: a stale carrier of the SAME name is overwritten by
        the produced one — one carrier, no refusal."""
        a = Path(config_dir) / "team-a"
        a.mkdir()
        _write_file(a / "_defaults.yml", "defaults:\n  mysql_connection_usage_percent: 10\n")
        # A key the carrier declares: one it does not is read by nothing,
        # and `da-guard write` refuses to write it (#3489).
        _write_file(a / "tenant-a.yaml", "tenants:\n  t-a:\n    mysql_connection_usage_percent: '1'\n")
        out = Path(config_dir) / "output"
        out.mkdir()
        _write_file(out / "_defaults.yml", "defaults:\n  mysql_connection_usage_percent: 99\n")
        cli_argv("assemble", "--sources", str(a), "--output", str(out))
        assert main() == 0

    def test_a_single_carrier_is_not_a_duplicate(self, config_dir):
        """Counterfactual: one carrier across all sources is no conflict."""
        a = Path(config_dir) / "team-a"
        b = Path(config_dir) / "team-b"
        a.mkdir()
        b.mkdir()
        _write_file(a / "_defaults.yml", "defaults:\n  x: 1\n")
        _write_file(b / "tenant-b.yaml", "tenants:\n  t-b:\n    x: '1'\n")
        conflicts, file_map = detect_conflicts([a, b])
        assert conflicts == {}
        assert file_map["_defaults.yml"] == a / "_defaults.yml"


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("make") is None,
                    reason="needs GNU make + POSIX sh; the recipe runs on Linux/macOS")
class TestTheRefusalCanActuallyFailTheTarget:
    """⛔ The wire, not the two halves.

    No other case here goes through the Makefile — they call `main()` or the
    helpers in-process, and most never reach `main()` at all. None of
    them notices if
    `make sharded-assemble` stops being able to fail — prefix the recipe line
    with `-`, append `|| true`, and the target reports success on a tree the
    exporter refuses in full. The sibling producer's gate was measured going
    green under exactly that mutation (#1783).
    """

    def test_make_sharded_assemble_stops_before_the_artifact(self, tmp_path):
        REPO = Path(__file__).resolve().parents[2]
        s = tmp_path / "team-a"
        s.mkdir()
        for fn, val in (("db-a.yaml", 50), ("db-a.yml", 90)):
            (s / fn).write_text(
                f"tenants:\n  db-a:\n    mysql_connection_usage_percent: {val}\n",
                encoding="utf-8")

        artifact = REPO / ".build" / "config-dir"
        before = artifact.stat().st_mtime_ns if artifact.exists() else None

        r = subprocess.run(["make", "sharded-assemble", f"SOURCES={s}"],
                           cwd=REPO, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)

        assert r.returncode != 0, (
            "the recipe ran to completion on a tree the exporter would reject "
            f"in full\nstdout: {r.stdout}\nstderr: {r.stderr}")
        assert "tenant_uniqueness" in (r.stdout + r.stderr), r.stdout + r.stderr
        after = artifact.stat().st_mtime_ns if artifact.exists() else None
        assert after == before, "the target wrote its artifact anyway"


class TestTheExporterReadsTheOutputDirNotJustOurCarriers:
    """⛔ `assemble()` never clears `--output`; the exporter reads what is
    THERE, not what this run copied.

    Blind review reached #1794's own symptom by a second route: run the target,
    apply the remediation the tool suggests (one file owns the tenant), run it
    again — the previous carrier is still in the output dir and the exporter
    rejects the whole directory, while the tool prints `✅ Assembled 3 file(s)`
    and exits 0. Measured on the parent commit too, so the accumulation is
    older than #1794; what is new is that a gate claims to speak for the
    artifact, which means it has to look where the artifact actually is.
    """

    def _sources(self, config_dir, *files):
        s = Path(config_dir) / "team"
        s.mkdir(parents=True, exist_ok=True)
        # Declares the key the tenant files write: one it does not declare
        # is read by nothing, and `da-guard write` refuses to write it (#3489).
        _write_file(s / "_defaults.yaml", "defaults:\n  mysql_connection_usage_percent: 1\n")
        for fn, tenant in files:
            _write_file(s / fn, _TENANT_DOC.format(t=tenant, v=1))
        return s

    def test_a_previous_runs_carrier_is_part_of_the_question(
            self, config_dir, cli_argv):
        s = self._sources(config_dir, ("legacy-db-a.yaml", "db-a"))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0

        # the remediation this tool's own message asks for
        (s / "legacy-db-a.yaml").rename(s / "db-a.yaml")
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 1, (
            "the tool reported success for a directory the exporter rejects "
            "in full")

    def test_a_leftover_that_does_not_duplicate_is_disclosed_not_blocked(
            self, config_dir, capsys, cli_argv):
        """CONTROL — refuse only where the exporter would, and say the rest.

        A leftover carrier declaring some OTHER tenant is a directory the
        exporter loads happily, so blocking it would be this tool inventing a
        policy. It is still not something this assembly produced and the
        manifest does not mention it, so it gets named.
        """
        s = self._sources(config_dir, ("db-a.yaml", "db-a"))
        out = Path(config_dir) / "output"
        out.mkdir()
        _write_file(out / "db-z.yaml", _TENANT_DOC.format(t="db-z", v=9))

        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
        assert "db-z.yaml" in capsys.readouterr().err

    def test_check_without_output_says_which_half_it_answered(
            self, config_dir, capsys, cli_argv):
        """⛔ `--check` takes no required `--output`, so it cannot see the
        other half. Saying so is the difference between a narrow answer and a
        wrong one."""
        s = self._sources(config_dir, ("db-a.yaml", "db-a"))
        cli_argv("assemble", "--sources", str(s), "--check")
        assert main() == 0
        assert "these sources only" in capsys.readouterr().out

    def test_check_with_output_does_see_the_other_half(self, config_dir,
                                                       cli_argv):
        s = self._sources(config_dir, ("db-a.yaml", "db-a"))
        out = Path(config_dir) / "output"
        out.mkdir()
        _write_file(out / "legacy-db-a.yaml", _TENANT_DOC.format(t="db-a", v=9))
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--check")
        assert main() == 1

    def test_an_overwritten_leftover_is_neither_blocked_nor_reported(
            self, config_dir, capsys, cli_argv):
        """CONTROL — a leftover this run OVERWRITES is not a leftover.

        The exit code alone cannot see this: the question is a dict keyed by
        carrier name, so re-adding an overwritten name is a no-op there
        (measured — the mutation survives an rc-only assertion). What the
        filter actually governs is the message, and without it a plain re-run
        tells the operator that the files it just wrote were not produced by
        this assembly.
        """
        s = self._sources(config_dir, ("db-a.yaml", "db-a"))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
        capsys.readouterr()

        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0, "a re-run with unchanged sources must stay green"
        assert "not produced by this assembly" not in capsys.readouterr().err


class TestANonRegularCarrierIsAnInputFactNotAFailedMeasurement:
    """A shard's broken symlink or a directory named `subteam.yaml`.

    The exporter serves this tree (`config_hierarchy.go` logs a WARN and moves
    on) and the sibling producer passes it. Measured regression from the first
    cut of #1794: staging the entry raised, the copy failure was classified as
    `could not measure`, and `sharded-check` answered rc 2 where the parent
    commit answered rc 0.
    """

    def _tree(self, config_dir):
        s = Path(config_dir) / "team"
        s.mkdir(parents=True, exist_ok=True)
        _write_file(s / "_defaults.yaml", "defaults:\n  x: 1\n")
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        return s

    @pytest.mark.skipif(sys.platform == "win32",
                        reason="needs POSIX symlink creation")
    def test_a_broken_symlink_does_not_become_could_not_measure(
            self, config_dir, capsys, cli_argv):
        s = self._tree(config_dir)
        symlink_or_skip("../gone/dangling.yaml", (s / "dangling.yaml"))
        cli_argv("assemble", "--sources", str(s), "--check")
        # #3206: a path validation names refuses the run (exit 2), named —
        # neither dropped in silence nor "could not measure".
        assert _rc() == 2
        err = capsys.readouterr().err
        assert "ERROR: dangling.yaml:" in err, err
        assert "could not measure" not in err, err

    def test_a_directory_named_like_a_carrier_does_not_become_an_error(
            self, config_dir, capsys, cli_argv):
        s = self._tree(config_dir)
        (s / "subteam.yaml").mkdir()
        cli_argv("assemble", "--sources", str(s), "--check")
        assert _rc() == 2
        assert "ERROR: subteam.yaml:" in capsys.readouterr().err

    def test_a_real_unreadable_stage_is_still_could_not_measure(
            self, config_dir, cli_argv, monkeypatch):
        """CONTROL — the UNMEASURED arm must survive the filter above.

        Dropping unreadable ENTRIES must not turn into swallowing a staging
        failure: if the copy fails for a carrier we did accept, that is still
        `could not measure`.
        """
        s = self._tree(config_dir)
        out = Path(config_dir) / "output"

        real_copy = shutil.copy2

        def _boom(src, dst, *a, **k):
            if Path(src).name == "db-a.yaml":
                raise OSError(5, "simulated I/O error")
            return real_copy(src, dst, *a, **k)

        monkeypatch.setattr(tu.shutil, "copy2", _boom)
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 2
class TestZeroCarriersIsAMisPointedSources:
    """The sibling producer refuses a `--config-dir` holding no carrier and
    writes down why: that is a mis-pointed path far more often than an
    intentional empty deploy. This side had no such arm — `--sources ","`, an
    empty directory, and (once unreadable entries stopped being fatal) a tree
    whose only config-named entry is unreadable all produced an empty
    config-dir and exited 0, which the exporter reads as a platform with no
    tenants.

    ⛔ Not a tenant-count policy: a source holding only `_defaults.yaml` is one
    carrier and stays allowed, exactly as the sibling allows it.
    """

    def test_a_degenerate_sources_value_is_refused(self, config_dir, cli_argv):
        cli_argv("assemble", "--sources", ",", "--output",
                 str(Path(config_dir) / "out"))
        assert main() == 1

    def test_a_source_with_no_carrier_is_refused(self, config_dir, cli_argv):
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "notes.txt", "not yaml")
        cli_argv("assemble", "--sources", str(s), "--check")
        assert main() == 1

    def test_an_unreadable_only_source_is_refused_not_assembled_empty(
            self, config_dir, cli_argv):
        """The shape PR #1814's pin exercises, and the reason it still passes.

        Its fixture is a source whose only config-named entry is a DIRECTORY
        called `x.yaml`. Dropping unreadable entries (blind review) made that
        tree assemble zero files and exit 0; since #3206 it is a path
        da-guard validation names, so the run is refused (exit 2), nothing
        written.
        """
        s = Path(config_dir) / "team"
        s.mkdir()
        (s / "x.yaml").mkdir()
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 2
        assert not out.exists()

    def test_a_defaults_only_source_is_still_allowed(self, config_dir,
                                                     cli_argv):
        """CONTROL — the boundary the sibling states in words."""
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "_defaults.yaml", "defaults:\n  x: 1\n")
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
        assert (out / "_defaults.yaml").exists()
class TestASourceTreeIsMergedAsATree:
    """#4266 D′: the output is a conf.d TREE — a source's subdirectory files
    are copied to the same relative path, so the root and subtree
    `_defaults.yaml` apply in the output as in the source (configmap-assemble
    then ships them under path-encoded keys). Step 1 of #4266 refused such a
    source; before it, its subdirectory files were a WARN and missing."""

    def _nested(self, config_dir, rel, body, name="team-a"):
        s = _shard(config_dir, name, ("db-a.yaml", "db-a", 50))
        target = s / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_file(target, body)
        return s

    def test_subdirectory_files_land_at_their_paths(self, config_dir, cli_argv):
        s = self._nested(config_dir, "eu/db-b.yaml", _TENANT_DOC.format(t="db-b", v=1))
        # The root declares `x`, so the subtree value is one the exporter serves.
        _write_file(s / "_defaults.yaml", "defaults:\n  x: 5\n")
        _write_file(s / "eu" / "_defaults.yaml", "defaults:\n  x: 1\n")
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 0
        assert (out / "eu" / "db-b.yaml").read_text(encoding="utf-8") == \
            _TENANT_DOC.format(t="db-b", v=1)
        assert (out / "eu" / "_defaults.yaml").exists()
        assert (out / "db-a.yaml").exists()

    def test_two_sources_merge_their_subtrees(self, config_dir, cli_argv, capsys):
        a = self._nested(config_dir, "eu/db-b.yaml", _TENANT_DOC.format(t="db-b", v=1))
        c = _shard(config_dir, "team-c", ("db-c.yaml", "db-c", 7))
        (c / "us").mkdir()
        _write_file(c / "us" / "db-d.yaml", _TENANT_DOC.format(t="db-d", v=1))
        cli_argv("assemble", "--sources", f"{a},{c}", "--check", "--json")
        assert _rc() == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["files"] == ["db-a.yaml", "db-c.yaml", "eu/db-b.yaml", "us/db-d.yaml"], doc

    def test_a_subdirectory_defaults_two_sources_hold_differently_conflicts(
            self, config_dir, cli_argv, capsys):
        """First-source-wins is the ROOT platform files' policy: no source
        owns a subtree, so two different `eu/_defaults.yaml` are a conflict."""
        a = self._nested(config_dir, "eu/_defaults.yaml", "defaults:\n  x: 1\n")
        b = self._nested(config_dir, "eu/_defaults.yaml", "defaults:\n  x: 2\n", name="team-b")
        _write_file(b / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=50))
        cli_argv("assemble", "--sources", f"{a},{b}", "--check")
        assert _rc() == 1
        printed = capsys.readouterr().out
        # #4570: a defaults clash, not a tenant one — no tenant is involved.
        assert "1 subdirectory defaults conflict(s)" in printed, printed
        assert "tenant conflict" not in printed, printed
        assert f"eu/_defaults.yaml ← {a}" in printed and f"eu/_defaults.yaml ← {b}" in printed

    def test_two_sources_spelling_a_subdirectory_carrier_differently_conflict(
            self, config_dir, cli_argv, capsys):
        """`a/eu/_defaults.yaml` + `b/eu/_defaults.yml` are two names but one
        carrier slot: the exporter reads one of them in `eu/` and ignores the
        other. Unlike the root (first source wins), no source owns a subtree,
        so it is a conflict naming both sources, and neither is copied."""
        a = self._nested(config_dir, "eu/_defaults.yaml", "defaults:\n  x: 1\n")
        b = self._nested(config_dir, "eu/_defaults.yml", "defaults:\n  x: 2\n", name="team-b")
        _write_file(b / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=50))
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", f"{a},{b}", "--output", str(out))
        assert _rc() == 1
        printed = capsys.readouterr().out
        # #4570: each source under the file it holds — `b` holds the `.yml`,
        # not the `.yaml` the conflict is keyed by.
        assert f"eu/_defaults.yaml ← {a}" in printed, printed
        assert f"eu/_defaults.yml ← {b}" in printed, printed
        assert "tenant conflict" not in printed, printed
        assert not (out / "eu" / "_defaults.yaml").exists()
        assert not (out / "eu" / "_defaults.yml").exists()

    def test_the_json_conflict_names_the_file_each_source_holds(
            self, config_dir, cli_argv, capsys):
        a = self._nested(config_dir, "eu/_defaults.yaml", "defaults:\n  x: 1\n")
        b = self._nested(config_dir, "eu/_defaults.yml", "defaults:\n  x: 2\n", name="team-b")
        cli_argv("assemble", "--sources", f"{a},{b}", "--check", "--json")
        assert _rc() == 1
        doc = json.loads(capsys.readouterr().out)
        (entries,) = doc["conflicts"].values()
        assert [(e["source"], e["path"]) for e in entries] == [
            (str(a), "eu/_defaults.yaml"), (str(b), "eu/_defaults.yml")], entries

    def test_a_subdirectory_carrier_its_directory_does_not_select_is_not_copied(
            self, config_dir, cli_argv, capsys):
        """One source holding both spellings in `eu/`: the walk reads the
        `.yaml` (Go's selection) and nothing reads the `.yml`, so it is named
        on stderr and left out — the output holds what the source's walk
        reads, and `da-guard write` would refuse a file no reader reads."""
        s = self._nested(config_dir, "eu/_defaults.yaml", "defaults:\n  x: 1\n")
        _write_file(s / "_defaults.yaml", "defaults:\n  x: 5\n")
        _write_file(s / "eu" / "_defaults.yml", "defaults:\n  x: 2\n")
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 0
        err = capsys.readouterr().err
        assert "_defaults.yml is not copied: no reader reads it" in err, err
        assert (out / "eu" / "_defaults.yaml").read_text(encoding="utf-8") == "defaults:\n  x: 1\n"
        assert not (out / "eu" / "_defaults.yml").exists()

    def test_a_nested_duplicate_tenant_is_refused(self, config_dir, cli_argv, capsys):
        """A tenant declared at the root of one source and in a subdirectory of
        another ships twice, which the exporter rejects in full."""
        a = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        b = _shard(config_dir, "team-b", ("db-b.yaml", "db-b", 5))
        (b / "eu").mkdir()
        _write_file(b / "eu" / "dup.yaml", _TENANT_DOC.format(t="db-a", v=1))
        cli_argv("assemble", "--sources", f"{a},{b}", "--check")
        assert _rc() == 1
        assert "tenant_uniqueness" in capsys.readouterr().err

    def test_a_leftover_in_an_output_subdirectory_is_residue(
            self, config_dir, cli_argv, capsys):
        """#4466: a carrier left in a SUBDIRECTORY of `--output` is read by the
        exporter (the output is a tree; configmap-assemble ships it under a
        path-encoded key), so it is residue exactly like a root leftover —
        named, counted, rc 0 — not something the flat world dropped."""
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        out = Path(config_dir) / "out"
        (out / "sub").mkdir(parents=True)
        _write_file(out / "sub" / "db-x.yaml", _TENANT_DOC.format(t="db-x", v=1))
        cli_argv("assemble", "--sources", str(s), "--output", str(out), "--json")
        assert _rc() == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["residue"] == ["sub/db-x.yaml"], doc
        assert doc["artifact_file_count"] == 2, doc

    def test_a_leftover_in_an_output_subdirectory_counts_for_uniqueness(
            self, config_dir, cli_argv, capsys):
        """The same leftover declaring a tenant a source also declares: the
        exporter would reject the whole tree, so the run is refused and the
        leftover — not the source — is blamed."""
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        out = Path(config_dir) / "out"
        (out / "sub").mkdir(parents=True)
        _write_file(out / "sub" / "db-x.yaml", _TENANT_DOC.format(t="db-a", v=1))
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 1
        err = capsys.readouterr().err
        assert "-> sub/db-x.yaml is in" in err and "left over" in err, err
        assert not (out / "db-a.yaml").exists(), "nothing written on a refusal"

    def test_a_hidden_subdirectory_is_not_merged(self, config_dir, cli_argv):
        """The walk prunes a `.`-prefixed directory: the exporter does not
        read it, so it is not copied."""
        s = self._nested(config_dir, ".draft/db-b.yaml", _TENANT_DOC.format(t="db-b", v=1))
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 0
        assert (out / "db-a.yaml").exists()
        assert not (out / ".draft").exists()

    def test_a_flat_source_still_assembles(self, config_dir, cli_argv):
        """必響對照組."""
        s = _shard(config_dir, "team-a", ("db-a.yaml", "db-a", 50))
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert _rc() == 0
        assert sorted(x.name for x in out.iterdir()) == ["db-a.yaml"]


class TestTheOutputScanFollowsTheExporterIntoSubdirectories:
    """The exporter WALKS the config-dir, so a flat scan of it under-reports.

    Caught by the repo's own `test_confd_enumeration_contract` on the first
    cut of the output-dir question, and it is not a formality: a carrier the
    exporter loads out of a subdirectory is a second declaration the gate
    would never have seen.
    """

    def test_a_nested_leftover_still_counts(self, config_dir, cli_argv):
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        out = Path(config_dir) / "output"
        (out / "archive").mkdir(parents=True)
        _write_file(out / "archive" / "db-a.yaml",
                    _TENANT_DOC.format(t="db-a", v=9))

        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 1, (
            "a nested carrier declaring the same tenant is a file the "
            "exporter loads, so the directory is rejected in full")

    def test_same_basename_in_two_subdirectories_is_two_files(
            self, config_dir, cli_argv):
        """⛔ Staging keys on the relative PATH, not the basename.

        Flattening these two would let one overwrite the other in the staged
        tree and take a real duplicate back out of the question — a fail-open
        produced by the measurement, not by the config.
        """
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "_defaults.yaml", "defaults:\n  x: 1\n")
        out = Path(config_dir) / "output"
        for sub in ("a", "b"):
            (out / sub).mkdir(parents=True)
            _write_file(out / sub / "db-a.yaml",
                        _TENANT_DOC.format(t="db-a", v=1))

        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 1

    def test_a_nested_carrier_for_another_tenant_is_not_a_refusal(
            self, config_dir, cli_argv):
        """CONTROL — recursion must not turn into refusing every nested tree."""
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        out = Path(config_dir) / "output"
        (out / "archive").mkdir(parents=True)
        _write_file(out / "archive" / "db-z.yaml",
                    _TENANT_DOC.format(t="db-z", v=1))

        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
class TestEveryFaceDescribesTheArtifact:
    """`✅ Assembled N`, `--json`, and the manifest all counted what this run
    COPIED, while the exporter reads the directory.

    Measured: retire a shard at source, re-run, and all three say 1 file while
    the artifact holds 2 — the retired tenant keeps alerting and no
    machine-readable face mentions it. `--json` was worse than the text mode,
    because the disclosure was printed only when `--json` was absent, and the
    JSON document is the face a CI parses.
    """

    def _run_twice_then_retire(self, config_dir, cli_argv, extra=()):
        s = Path(config_dir) / "team"
        s.mkdir(parents=True, exist_ok=True)
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        _write_file(s / "app-x.yaml", _TENANT_DOC.format(t="app-x", v=1))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
        (s / "app-x.yaml").unlink()          # the shard is retired at source
        cli_argv("assemble", "--sources", str(s), "--output", str(out), *extra)
        return s, out

    def test_the_success_line_names_the_total_the_exporter_will_read(
            self, config_dir, capsys, cli_argv):
        _, out = self._run_twice_then_retire(config_dir, cli_argv)
        capsys.readouterr()          # drop the first run's output
        assert main() == 0
        printed = capsys.readouterr()
        assert sorted(p.name for p in out.iterdir()) == ["app-x.yaml", "db-a.yaml"]
        assert "holds 2 carrier(s) the exporter will read" in printed.out, printed.out

    def test_json_carries_the_residue_and_the_artifact_count(
            self, config_dir, capsys, cli_argv):
        """⛔ The CI-readable face. Silence here was the whole defect."""
        _, out = self._run_twice_then_retire(config_dir, cli_argv, ("--json",))
        capsys.readouterr()          # the first run printed text, not JSON
        assert main() == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["file_count"] == 1
        assert payload["artifact_file_count"] == 2
        assert payload["residue"] == ["app-x.yaml"]

    def test_the_manifest_records_it_too(self, config_dir, cli_argv):
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        _write_file(s / "app-x.yaml", _TENANT_DOC.format(t="app-x", v=1))
        out = Path(config_dir) / "output"
        mani = Path(config_dir) / "m.json"
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--manifest", str(mani))
        assert main() == 0
        (s / "app-x.yaml").unlink()
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--manifest", str(mani))
        assert main() == 0
        assert json.loads(mani.read_text(encoding="utf-8"))["residue"] == [
            "app-x.yaml"]

    def test_a_clean_run_says_nothing_about_residue(self, config_dir, capsys,
                                                    cli_argv):
        """CONTROL — no residue, no extra noise on any face."""
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        out = Path(config_dir) / "output"
        mani = Path(config_dir) / "m.json"
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--manifest", str(mani), "--json")
        assert main() == 0
        payload = json.loads(capsys.readouterr().out)
        assert "residue" not in payload
        assert "artifact_file_count" not in payload
        assert "residue" not in json.loads(mani.read_text(encoding="utf-8"))


class TestTheRefusalDoesNotSendTheOperatorSomewhereWorse:
    """⛔ The forwarded advice was measured end to end and it made things worse.

    `tenant_uniqueness` says "decide which single file owns each tenant and
    remove the other". When one of the two files is a LEFTOVER in `--output`,
    the operator cannot edit it — it is in no source. Following the sentence
    verbatim ended at rc 0 with that leftover still shipping and the operator's
    rename silently undone: strictly worse than the refusal they started from.
    """

    def _stale_duplicate(self, config_dir, cli_argv):
        s = Path(config_dir) / "team"
        s.mkdir(parents=True, exist_ok=True)
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        out = Path(config_dir) / "output"
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        assert main() == 0
        (s / "db-a.yaml").rename(s / "dba-primary.yaml")   # renamed at source
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        return s, out

    def test_it_names_the_leftover_and_the_directory(self, config_dir, capsys,
                                                     cli_argv):
        self._stale_duplicate(config_dir, cli_argv)
        assert main() == 1
        err = capsys.readouterr().err
        assert "db-a.yaml" in err
        assert "left over from an earlier run" in err, err
        assert "no source produces it" in err, err

    def test_it_does_not_forward_the_edit_your_sources_advice(
            self, config_dir, capsys, cli_argv):
        """The sentence that sends them the wrong way must be absent HERE.

        Not deleted globally — it is the right advice when both carriers are
        in the sources, which the control below keeps green.
        """
        self._stale_duplicate(config_dir, cli_argv)
        assert main() == 1
        assert "Decide which single file owns" not in capsys.readouterr().err

    def test_a_source_only_duplicate_still_gets_the_checks_own_advice(
            self, config_dir, capsys, cli_argv):
        """CONTROL — both carriers are the operator's to edit, so the
        check's own wording is the correct one and must survive."""
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        _write_file(s / "legacy-db-a.yaml", _TENANT_DOC.format(t="db-a", v=9))
        cli_argv("assemble", "--sources", str(s), "--output",
                 str(Path(config_dir) / "out"))
        assert main() == 1
        err = capsys.readouterr().err
        assert "Decide which single file owns" in err, err
        assert "left over from an earlier run" not in err


class TestAssemblerRenderHasItsOwnDirectory:
    """#1832: `assembler-render` wrote its CR-rendered tenant files into the
    directory `sharded-assemble` assembles into. The two write the same shape
    of file, so one target's output read as the other's leftovers — a
    sharded assembly refused a tenant id `assembler-render` had left there.

    Asked of make itself (`make -n`): the directory each recipe really hands
    its tool, after every variable is expanded."""

    @staticmethod
    def _flag_value(target: str, flag: str, *args: str) -> str:
        if shutil.which("make") is None:
            pytest.fail("make is not on PATH: the Makefile cannot be asked")
        root = Path(__file__).resolve().parents[2]
        r = subprocess.run(["make", "-n", "--no-print-directory", target, *args],
                           cwd=root, capture_output=True, text=True, encoding="utf-8",
                           timeout=60, check=False)
        assert r.returncode == 0, r.stderr
        found = re.findall(rf"{re.escape(flag)} (\S+)", r.stdout)
        assert len(found) == 1, (target, flag, r.stdout)
        return found[0]

    def test_the_two_targets_write_different_directories(self):
        sharded = self._flag_value("sharded-assemble", "--output", "SOURCES=a")
        rendered = self._flag_value("assembler-render", "--config-dir", "CR=x.yaml")
        assert os.path.normpath(sharded) != os.path.normpath(rendered), (sharded, rendered)


class TestAssemblerRenderDefaultCr:
    """#4960: `make assembler-render` had no default `CR`, so a bare run
    handed `--render-cr` an empty string, and its help named
    `k8s/crd/example-thresholdconfig.yaml`, a file that does not exist.

    The CR is asked of make itself (`make -n`, CR unset in the environment):
    the path the recipe really hands the tool. A specific break that reddens
    this: point the Makefile's `CR ?=` back at the old path, or drop it."""

    _ROOT = Path(__file__).resolve().parents[2]

    def _default_cr(self) -> str:
        if shutil.which("make") is None:
            pytest.fail("make is not on PATH: the Makefile cannot be asked")
        # Neither the environment nor an outer make (its command-line
        # variables reach this one through MAKEFLAGS) may set CR here.
        env = {k: v for k, v in os.environ.items()
               if k not in ("CR", "MAKEFLAGS", "MAKEOVERRIDES", "MFLAGS")}
        r = subprocess.run(["make", "-n", "--no-print-directory", "assembler-render"],
                           cwd=self._ROOT, env=env, capture_output=True, text=True,
                           encoding="utf-8", timeout=60, check=False)
        assert r.returncode == 0, r.stderr
        # The recipe's own `@#` comment also says `--render-cr`; the call is
        # the one followed by `--config-dir`.
        found = re.findall(r"--render-cr (\S+) --config-dir", r.stdout)
        assert len(found) == 1, r.stdout
        return found[0]

    def test_the_default_cr_is_a_file_in_the_repo(self):
        cr = self._default_cr()
        assert cr, "assembler-render hands --render-cr an empty CR"
        assert (self._ROOT / cr).is_file(), cr

    def test_the_help_line_names_the_default(self):
        """The help text is a `##` comment: make does not expand it, so it
        repeats the path, and this keeps the copy equal to the value."""
        text = (self._ROOT / "Makefile").read_text(encoding="utf-8")
        help_line = next(line for line in text.splitlines()
                         if line.startswith("assembler-render:"))
        assert f"CR={self._default_cr()}" in help_line, help_line


class TestBothShardedTargetsAskAboutTheSameDirectory:
    """`sharded-check` is the dry run of `sharded-assemble`. It could not pass
    `--output`, so the hint printed by the tool ("pass --output …") named an
    action that entry point cannot perform, and the two targets returned
    opposite verdicts for one tree.

    Read out of the Makefile rather than retyped: a copy here would let the
    recipes drift apart again with nothing noticing.
    """

    def _recipe(self, name: str) -> str:
        text = (Path(__file__).resolve().parents[2] / "Makefile").read_text(
            encoding="utf-8")
        start = text.index(f"\n{name}:")
        end = text.index("\n\n", start)
        return text[start:end]

    def test_check_and_assemble_target_the_same_output(self):
        check = self._recipe("sharded-check")
        assemble_ = self._recipe("sharded-assemble")
        assert "--output $(SHARDED_OUTDIR)" in check, check
        assert "--output $(SHARDED_OUTDIR)" in assemble_, assemble_

    def test_the_dry_run_does_not_create_the_directory(self, config_dir,
                                                       cli_argv):
        """⛔ Passing `--output` to a dry run must stay a dry run."""
        s = Path(config_dir) / "team"
        s.mkdir()
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        out = Path(config_dir) / "never-created"
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--check")
        assert main() == 0
        assert not out.exists()
class TestBlameLandsOnTheRightFile:
    """⛔ The leftover-specific advice is chosen by matching residue names
    against the check's detail lines. A substring test blames the wrong file.

    `db-a.yaml` is a substring of `legacy-db-a.yaml`, and both are names this
    repo actually uses. Measured on the substring version: a duplicate living
    entirely between two SOURCE files blamed an unrelated leftover, and the
    `elif` then swallowed the only advice that applied — worse than forwarding
    unconditionally, which is what the parent commit did.
    """

    def _tree(self, config_dir, leftover_name):
        s = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        s.mkdir(parents=True, exist_ok=True)
        out.mkdir(parents=True, exist_ok=True)
        # the duplicate is entirely between two SOURCE files
        _write_file(s / "legacy-db-a.yaml", _TENANT_DOC.format(t="db-x", v=1))
        _write_file(s / "other.yaml", _TENANT_DOC.format(t="db-x", v=2))
        _write_file(out / leftover_name, _TENANT_DOC.format(t="db-a", v=1))
        return s, out

    def test_a_leftover_whose_name_is_a_substring_is_not_blamed(
            self, config_dir, capsys, cli_argv):
        s, out = self._tree(config_dir, "db-a.yaml")
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--check")
        assert main() == 1
        err = capsys.readouterr().err
        assert "Decide which single file owns" in err, (
            "the advice that actually applies was swallowed:\n" + err)
        assert "left over from an earlier run" not in err, err

    def test_a_leftover_that_really_is_a_participant_is_still_blamed(
            self, config_dir, capsys, cli_argv):
        """CONTROL — the leftover-specific advice must survive for the case it
        was written for."""
        s = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        s.mkdir()
        out.mkdir()
        _write_file(s / "dba-primary.yaml", _TENANT_DOC.format(t="db-a", v=1))
        _write_file(out / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=9))
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--check")
        assert main() == 1
        err = capsys.readouterr().err
        assert "left over from an earlier run" in err, err
        assert "Decide which single file owns" not in err


class TestAnUnreadableSubtreeUnderOutputIsNotClean:
    """⛔ `iter_config_files` walks with `onerror=None`: a subdirectory it
    cannot enumerate vanishes, taking any declaration inside it with it.

    Measured as a non-root user (as root the mode bits are ignored, so the
    first probe wrongly showed nothing wrong): with the subtree unreadable the
    gate answered rc 0 and printed nothing, while the identical tree readable
    was correctly refused. A subtree we could not read is "could not measure",
    which is the single thing this gate must not round down to clean — since
    #3206 the shared conf.d refusal, which names it before the gate runs.
    """

    def _tree(self, config_dir):
        s = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        s.mkdir(parents=True, exist_ok=True)
        (out / "locked").mkdir(parents=True, exist_ok=True)
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        _write_file(out / "locked" / "dup.yaml", _TENANT_DOC.format(t="db-a", v=9))
        return s, out

    @pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0,
                        reason="mode bits are advisory for root and on Windows; "
                               "the arm under test is a real permission denial")
    def test_it_refuses_instead_of_reporting_clean(self, config_dir, capsys,
                                                   cli_argv):
        s, out = self._tree(config_dir)
        os.chmod(out / "locked", 0o000)
        try:
            cli_argv("assemble", "--sources", str(s), "--output", str(out),
                     "--check")
            with refuses("locked") as err:
                main()
            assert "(read_failure: " in err.getvalue(), err.getvalue()
        finally:
            os.chmod(out / "locked", 0o755)

    def test_the_same_tree_readable_is_refused_for_the_real_reason(
            self, config_dir, capsys, cli_argv):
        """CONTROL — the duplicate must be found when we CAN see it, or the
        arm above could be satisfied by a check that refuses everything."""
        s, out = self._tree(config_dir)
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--check")
        assert main() == 1
        assert "tenant_uniqueness" in capsys.readouterr().err

    def test_a_clean_output_tree_stays_green(self, config_dir, cli_argv):
        """CONTROL — no unreadable subtree, no refusal."""
        s = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        s.mkdir()
        (out / "sub").mkdir(parents=True)
        _write_file(s / "db-a.yaml", _TENANT_DOC.format(t="db-a", v=1))
        _write_file(out / "sub" / "db-z.yaml", _TENANT_DOC.format(t="db-z", v=1))
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--check")
        assert main() == 0


class TestTheArtifactTotalUsesOnePredicate:
    """Every face answers the exporter's carrier question with ONE predicate.

    `artifact_file_count` is re-derived from the directory through
    `iter_config_files` rather than summed as `count + len(residue)` — the
    sum once added two different predicates and claimed 3 where the exporter
    reads 2. Since #1827 `discover_yamls` applies the same `.`-prefix skip
    (Go's walk, which does not list a hidden entry), so `file_count` (what was copied), `residue` and
    `artifact_file_count` all leave the hidden carrier out, and the artifact
    itself does not contain it. The re-derivation stays: a carrier already in
    `--output` is still counted by the walk, not by this run's copy.
    """

    def test_a_hidden_carrier_is_on_no_face_but_is_named(self, config_dir,
                                                          capsys, cli_argv):
        s = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        s.mkdir()
        out.mkdir()
        _write_file(s / "a.yaml", _TENANT_DOC.format(t="a", v=1))
        _write_file(s / ".hidden.yaml", _TENANT_DOC.format(t="h", v=1))
        _write_file(out / "old.yaml", _TENANT_DOC.format(t="old", v=1))
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--json")
        assert main() == 0
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["file_count"] == 1          # a.yaml only was copied
        assert payload["residue"] == ["old.yaml"]
        # a.yaml + old.yaml — the hidden one is neither copied nor read
        assert payload["artifact_file_count"] == 2
        assert not (out / ".hidden.yaml").exists()
        assert ".hidden.yaml" in captured.err


class TestHiddenCarriersAreNotAssembled:
    """#1827 (conf.d family #1911): a `.`-prefixed carrier is what the
    exporter's walker skips, so this tool must not copy it, count it or
    record it — and must SAY which one it left out.

    Measured before the fix (issue body): sources `_defaults.yaml` +
    `.db-c.yaml` → "Assembled 2 file(s)", manifest `file_count 2`, exporter
    reads 1; tenant `db-c` had no alerts at rc 0 with nothing printed.

    The production change that reddens every arm below: removing the
    hidden-entry WARN (`_hidden_config_named`) from `discover_yamls`.
    """

    def _sources(self, config_dir, carrier_name):
        s = Path(config_dir) / "src"
        s.mkdir(parents=True, exist_ok=True)
        _write_file(s / "_defaults.yaml", "defaults:\n  mysql_connection_usage_percent: 5\n")
        _write_file(s / carrier_name, _TENANT_DOC.format(t="db-c", v=1))
        return s

    def test_assemble_with_manifest_leaves_the_hidden_carrier_out(
            self, config_dir, capsys, cli_argv):
        s = self._sources(config_dir, ".db-c.yaml")
        out = Path(config_dir) / "out"
        mani = Path(config_dir) / "m.json"
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--manifest", str(mani))
        assert main() == 0
        captured = capsys.readouterr()
        # the artifact: not there
        assert sorted(p.name for p in out.iterdir()) == ["_defaults.yaml"]
        # the manifest: not recorded, not counted
        manifest = json.loads(mani.read_text(encoding="utf-8"))
        assert manifest["file_count"] == 1
        assert sorted(manifest["files"]) == ["_defaults.yaml"]
        # the human face: the count is the exporter's count
        assert "Assembled 1 file(s)" in captured.out
        # #3206: the new files' 0600 is said where the run succeeds
        assert f"New files are mode 0600: if the exporter reads {out}" in captured.out
        # loud and precise: the skipped carrier is named, on stderr
        warn = [ln for ln in captured.err.splitlines() if ".db-c.yaml" in ln]
        assert len(warn) == 1, captured.err
        assert "skipped" in warn[0] and "exporter" in warn[0], warn[0]
        # ⛔ an operator message stands on its own — no ticket pointer
        # (the same rule `warn_nested` is pinned to)
        assert re.search(r"#\d+", warn[0]) is None, warn[0]

    def test_assemble_json_face_counts_only_what_the_exporter_reads(
            self, config_dir, capsys, cli_argv):
        s = self._sources(config_dir, ".db-c.yaml")
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--json")
        assert main() == 0
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["status"] == "ok"
        assert payload["file_count"] == 1
        assert not (out / ".db-c.yaml").exists()
        # stderr, not stdout: the JSON document stays parseable and the
        # operator still learns which carrier was left out
        assert ".db-c.yaml" in captured.err
        assert ".db-c.yaml" not in captured.out

    def test_check_mode_reports_the_same_answer(self, config_dir, capsys,
                                                cli_argv):
        """`--check` is the CI entry point (`make sharded-check`): it must not
        promise 2 files that the assembly then ships as 1."""
        s = self._sources(config_dir, ".db-c.yaml")
        cli_argv("assemble", "--sources", str(s), "--check")
        assert main() == 0
        captured = capsys.readouterr()
        assert "1 file(s) ready" in captured.out
        assert ".db-c.yaml" not in captured.out
        assert ".db-c.yaml" in captured.err

    def test_check_json_mode_reports_the_same_answer(self, config_dir, capsys,
                                                     cli_argv):
        s = self._sources(config_dir, ".db-c.yaml")
        cli_argv("assemble", "--sources", str(s), "--check", "--json")
        assert main() == 0
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["file_count"] == 1
        assert payload["files"] == ["_defaults.yaml"]
        assert ".db-c.yaml" in captured.err

    def test_a_hidden_only_source_is_an_empty_source(self, config_dir, capsys,
                                                     cli_argv):
        """The zero-carrier refusal must see the hidden carrier the way the
        exporter does — as nothing — or a source holding only `.db-c.yaml`
        assembles a tree the exporter reads as "no tenants" at rc 0."""
        s = Path(config_dir) / "src"
        s.mkdir()
        _write_file(s / ".db-c.yaml", _TENANT_DOC.format(t="db-c", v=1))
        cli_argv("assemble", "--sources", str(s), "--check")
        assert main() == 1
        err = capsys.readouterr().err
        assert "no config carrier found" in err
        assert ".db-c.yaml" in err

    def test_the_same_carrier_unhidden_is_copied_and_counted(
            self, config_dir, capsys, cli_argv):
        """MUST-FIRE CONTROL — the arms above are not satisfied by a filter
        that drops every tenant carrier: `db-c.yaml` (same body, no dot) is
        copied, counted, recorded, and NOT warned about."""
        s = self._sources(config_dir, "db-c.yaml")
        out = Path(config_dir) / "out"
        mani = Path(config_dir) / "m.json"
        cli_argv("assemble", "--sources", str(s), "--output", str(out),
                 "--manifest", str(mani))
        assert main() == 0
        captured = capsys.readouterr()
        assert sorted(p.name for p in out.iterdir()) == [
            "_defaults.yaml", "db-c.yaml"]
        manifest = json.loads(mani.read_text(encoding="utf-8"))
        assert manifest["file_count"] == 2
        assert sorted(manifest["files"]) == ["_defaults.yaml", "db-c.yaml"]
        assert "Assembled 2 file(s)" in captured.out
        assert "db-c.yaml" not in captured.err, captured.err

    def test_discover_yamls_itself_excludes_and_names(self, config_dir, capsys):
        """Unit face of the same contract, on the function the fix lives in."""
        s = self._sources(config_dir, ".db-c.yaml")
        found = discover_yamls(s)
        assert [p.name for p in found] == ["_defaults.yaml"]
        assert ".db-c.yaml" in capsys.readouterr().err

    def test_only_a_hidden_config_name_is_warned_about(self, config_dir, capsys):
        """#3206: the WARN is for a hidden name WITH a config extension — Go's
        `config_extension`, which names mode answers for a hidden name too.
        A hidden `.notcfg` is no carrier anyone would miss: no WARN."""
        s = self._sources(config_dir, ".x.yaml")
        _write_file(s / ".notcfg", "anything\n")
        found = discover_yamls(s)
        assert [p.name for p in found] == ["_defaults.yaml"]
        err = capsys.readouterr().err
        assert ".x.yaml is hidden" in err, err
        assert ".notcfg" not in err, err


class TestTheOutputIsReadAsTheExporterReadsIt:
    """#1827: a broken `.stale.yaml` pre-placed in `--output` once made the
    artifact scan (`--validate`, removed in #3206) refuse a deploy over a
    file the exporter never reads. The output is now read through the run's
    index only: a hidden leftover does not fail the run; the same file
    unhidden is a path da-guard validation names, refused (#3206).
    """

    _BROKEN = "- not\n- a mapping\n"
    _ISSUE = "stale.yaml top-level is not a mapping"

    def _run(self, config_dir, stale_name, cli_argv):
        s = Path(config_dir) / "src"
        out = Path(config_dir) / "out"
        s.mkdir()
        out.mkdir()
        _write_file(s / "_defaults.yaml", "defaults:\n  mysql_connection_usage_percent: 5\n")
        _write_file(out / stale_name, self._BROKEN)
        cli_argv("assemble", "--sources", str(s), "--output", str(out))
        return main()

    def test_a_hidden_broken_file_in_output_does_not_fail_validation(
            self, config_dir, capsys, cli_argv):
        rc = self._run(config_dir, ".stale.yaml", cli_argv)
        captured = capsys.readouterr()
        assert rc == 0, captured.err
        assert "not a mapping" not in captured.out + captured.err
        assert ".stale.yaml" not in captured.out

    def test_the_same_file_unhidden_still_fails_validation(
            self, config_dir, capsys, cli_argv):
        """MUST-FIRE CONTROL — a carrier the exporter WILL read: same body,
        no dot. The output is read before anything is written, and the file
        is one da-guard validation names: rc 2, named (#3206)."""
        try:
            rc = self._run(config_dir, "stale.yaml", cli_argv)
        except SystemExit as exc:
            rc = exc.code
        captured = capsys.readouterr()
        assert rc == 2
        assert "ERROR: stale.yaml:" in captured.err, captured.err
        assert "skipped" not in captured.err, captured.err

class TestManifestOnlyNamesTheMissingFlag:
    """`--manifest` only saves; there is no load path (#1829). Alone it used to
    run the assembly over zero sources and overwrite the manifest at rc 0, and
    later at rc 1 — a flag combination the caller got wrong is rc 2."""

    def test_it_says_sources_is_required(self, config_dir, capsys, cli_argv):
        cli_argv("assemble", "--manifest", str(Path(config_dir) / "m.json"),
                 "--output", str(Path(config_dir) / "out"))
        assert main() == EXIT_CALLER_ERROR
        assert "--sources is required" in capsys.readouterr().err

    def test_an_existing_manifest_is_left_alone(self, config_dir, cli_argv):
        """The damage #1829 reported: the manifest was rewritten with zero
        sources. Refused before anything is written."""
        m = Path(config_dir) / "m.json"
        m.write_text('{"file_count": 2}\n', encoding="utf-8")
        cli_argv("assemble", "--manifest", str(m),
                 "--output", str(Path(config_dir) / "out"))
        assert main() == EXIT_CALLER_ERROR
        assert m.read_text(encoding="utf-8") == '{"file_count": 2}\n'
        assert not (Path(config_dir) / "out").exists()

    def test_sources_naming_no_directory_says_so(self, config_dir, capsys,
                                                 cli_argv):
        """`--sources ,` stays on the zero-carrier arm (rc 1, see
        TestZeroCarriersIsAMisPointedSources) but must not mention a
        `--manifest` the caller never passed."""
        cli_argv("assemble", "--sources", ",", "--check")
        assert main() == 1
        err = capsys.readouterr().err
        assert "--sources names no directory" in err
        assert "--manifest" not in err

    def test_a_real_empty_source_still_blames_the_source(self, config_dir,
                                                         capsys, cli_argv):
        """CONTROL — when sources WERE given, name them."""
        s = Path(config_dir) / "src"
        s.mkdir()
        _write_file(s / "notes.txt", "not yaml")
        cli_argv("assemble", "--sources", str(s), "--check")
        assert main() == 1
        err = capsys.readouterr().err
        assert "no config carrier found in" in err
        assert str(s) in err


class TestManifestOnStdoutIsRefusedBeforeAnyWrite:
    """The assembly report owns stdout (#3107), so `--manifest -` can only
    fail. It is refused with the other flag checks: `--output` is not
    written for a run that answers rc 2."""

    def _src(self, config_dir):
        s = Path(config_dir) / "src"
        s.mkdir()
        _write_file(s / "ok.yaml", _TENANT_DOC.format(t="ok", v=1))
        return s

    def test_nothing_is_written(self, config_dir, capsys, cli_argv):
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(self._src(config_dir)),
                 "--output", str(out), "--manifest", "-")
        assert main() == EXIT_CALLER_ERROR
        assert not out.exists()
        assert "--manifest cannot write to standard output" in capsys.readouterr().err

    def test_json_rejection_is_one_document(self, config_dir, capsys, cli_argv):
        cli_argv("assemble", "--sources", str(self._src(config_dir)),
                 "--output", str(Path(config_dir) / "out"), "--manifest", "-",
                 "--json")
        assert main() == EXIT_CALLER_ERROR
        # #3617: a rejection prints no document; the cause is on stderr.
        out = capsys.readouterr()
        assert out.out == ""
        assert "error: --manifest cannot write to standard output" in out.err, out.err

    def test_a_file_manifest_still_assembles(self, config_dir, cli_argv):
        """CONTROL — a manifest path that is not stdout writes both."""
        out, m = Path(config_dir) / "out", Path(config_dir) / "m.json"
        cli_argv("assemble", "--sources", str(self._src(config_dir)),
                 "--output", str(out), "--manifest", str(m))
        assert main() == 0
        assert out.is_dir() and json.loads(m.read_text(encoding="utf-8"))


class TestCheckRefusesFlagsItCannotHonour:
    """#1828: `--check` returns before anything is assembled, so a flag that
    acts on the assembled output never ran under it: `--manifest` answered
    rc 0 and wrote no manifest (`--validate`, the other such flag, was
    removed in #3206). The pair is refused (dev-rules #13)."""

    _BROKEN = "- not\n- a mapping\n"

    def _src(self, config_dir):
        s = Path(config_dir) / "src"
        s.mkdir()
        _write_file(s / "ok.yaml", _TENANT_DOC.format(t="ok", v=1))
        _write_file(s / "notmap.yaml", self._BROKEN)
        return s

    def test_check_with_manifest_is_refused(self, config_dir, cli_argv):
        s = self._src(config_dir)
        m = Path(config_dir) / "m.json"
        cli_argv("assemble", "--sources", str(s), "--check",
                 "--manifest", str(m))
        assert main() == EXIT_CALLER_ERROR
        assert not m.exists()

    def test_json_rejection_is_one_document(self, config_dir, capsys,
                                            cli_argv):
        s = self._src(config_dir)
        cli_argv("assemble", "--sources", str(s), "--check", "--manifest",
                 str(Path(config_dir) / "m.json"), "--json")
        assert main() == EXIT_CALLER_ERROR
        # #3617: a rejection prints no document; the cause is on stderr.
        out = capsys.readouterr()
        assert out.out == ""
        assert "error: --manifest records an assembly and --check assembles nothing" \
            in out.err, out.err

    def test_check_alone_refuses_the_source(self, config_dir, cli_argv, capsys):
        """CONTROL — `--check` by itself reads the source too, and the broken
        carrier is a path da-guard validation names: rc 2, named (#3206),
        not the flag refusal above."""
        cli_argv("assemble", "--sources", str(self._src(config_dir)),
                 "--check")
        assert _rc() == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "ERROR: notmap.yaml:" in err and "--validate" not in err, err

    def test_assembly_does_fire_on_this_source(self, config_dir, capsys,
                                               cli_argv):
        """CONTROL — the fixture is one the tool rejects: reading it refuses
        the run (#3206), nothing written."""
        s = self._src(config_dir)
        out = Path(config_dir) / "out"
        cli_argv("assemble", "--sources", str(s),
                 "--output", str(out))
        assert _rc() == 2
        assert "ERROR: notmap.yaml:" in capsys.readouterr().err
        assert not out.exists()

    def test_assembly_without_output_is_refused_with_a_document(
            self, config_dir, capsys, cli_argv):
        """Same family: assembly needs `--output`. Refused before the sources
        are read. #3617: under `--json` stdout stays empty (it used to get a
        one-line `caller_error` document); the cause is on stderr."""
        cli_argv("assemble", "--sources", str(self._src(config_dir)),
                 "--json")
        assert main() == EXIT_CALLER_ERROR
        out = capsys.readouterr()
        assert out.out == ""
        assert "error: --output is required for assembly" in out.err, out.err
        assert "notmap.yaml" not in out.err  # refused before the sources are read
