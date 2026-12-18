#!/usr/bin/env python3
"""test_config_history.py — config_history.py pytest 風格測試。

驗證:
  1. _sha256() — SHA-256 雜湊運算與截斷
  2. 語言偵測（canonical detect_cli_lang；環境變數順序 + DA_LANG=en 必勝 regression）
  3. _t() — 雙語文本 helper
  4. _scan_config_dir() — YAML 掃描與排序
  5. _scan_config_dir() 缺失目錄 → sys.exit()
  6. _history_dir() — 歷史目錄建立
  7. _load_history() / _save_history() — 往返序列化
  8. cmd_snapshot() 初始快照（無前次、建立 snap-1/）
  9. cmd_snapshot() 檢測變更（added/modified/removed）
  10. cmd_snapshot() 無變更跳過（composite hash 相同）
  11. cmd_log() 空歷史
  12. cmd_log() 列出快照條目（格式化輸出）
  13. cmd_log() --limit 限制條目數
  14. cmd_show() 有效 ID
  15. cmd_show() 無效 ID → sys.exit()
  16. cmd_diff() 兩個快照間比對（added/modified/removed）
  17. cmd_diff() 顯示行級差異
  18. cmd_diff() 缺失快照 → sys.exit()
  19. cmd_diff() 無差異
  20. End-to-End：snapshot → 修改 → snapshot → log → diff
"""

import json
import os
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

import config_history as ch  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402
from _platform_fs import symlink_or_skip  # noqa: E402


# ── 1. _sha256 ──────────────────────────────────────────────────────

class TestSha256:
    """_sha256() 雜湊運算與截斷測試。"""

    def test_deterministic(self):
        """相同內容應產生相同雜湊。"""
        content = "threshold: 100\nalerts: true\n"
        h1 = ch._sha256(content)
        h2 = ch._sha256(content)
        assert h1 == h2

    def test_truncated_to_16_chars(self):
        """雜湊應截斷為 16 字元。"""
        h = ch._sha256("test content")
        assert len(h) == 16

    def test_hex_format(self):
        """結果應為十六進制格式。"""
        h = ch._sha256("test")
        assert all(c in '0123456789abcdef' for c in h)

    def test_different_content_different_hash(self):
        """不同內容應產生不同雜湊。"""
        h1 = ch._sha256("content1")
        h2 = ch._sha256("content2")
        assert h1 != h2

    def test_empty_content(self):
        """空內容應產生雜湊。"""
        h = ch._sha256("")
        assert len(h) == 16
        assert isinstance(h, str)

    def test_unicode_content(self):
        """Unicode 內容應正確處理。"""
        h = ch._sha256("閾值：100\n")
        assert len(h) == 16


# ── 2. 語言偵測（r3 W2 起走 canonical detect_cli_lang）───────────────
#
# rogue `_detect_lang`（只檢查 zh 前綴 → DA_LANG=en 輸給 LC_ALL=zh）已在
# r3 W2 移除；模組現 import `_lib_python.detect_cli_lang`。本區改釘
# 「config_history 模組取得的偵測結果」符合 canonical 契約。

class TestDetectLang:
    """config_history 的語言偵測（canonical detect_cli_lang）測試。"""

    def test_da_lang_priority(self):
        """DA_LANG 應優先檢查。"""
        with patch.dict(os.environ, {'DA_LANG': 'zh_TW', 'LANG': 'en_US.UTF-8'}):
            # 必須重新加載模組以重新評估 _LANG
            import importlib
            import config_history
            importlib.reload(config_history)
            assert config_history.detect_cli_lang() == 'zh'

    def test_lc_all_second_priority(self):
        """LC_ALL 在 DA_LANG 不存在時檢查。"""
        with patch.dict(os.environ, {'DA_LANG': '', 'LC_ALL': 'zh_TW', 'LANG': 'en_US.UTF-8'},
                        clear=False):
            # 直接呼叫函式避免模組層級的副作用
            import config_history
            orig_lang = config_history._LANG
            try:
                config_history._LANG = config_history.detect_cli_lang()
                # DA_LANG 空字串視同未設 → LC_ALL=zh_TW 應勝出（斷具體值，
                # 非恆真的 membership；CodeRabbit PR#1126 outside-diff）
                assert config_history.detect_cli_lang() == 'zh'
            finally:
                config_history._LANG = orig_lang

    def test_lang_fallback(self):
        """環境變數都不存在時預設英文。"""
        with patch.dict(os.environ, {}, clear=True):
            result = ch.detect_cli_lang()
            assert result == 'en'

    def test_zh_startswith_prefix(self):
        """只檢查 'zh' 前綴。"""
        with patch.dict(os.environ, {'DA_LANG': 'zh_CN'}, clear=True):
            result = ch.detect_cli_lang()
            assert result == 'zh'

    def test_non_zh_returns_en(self):
        """非 'zh' 前綴預設英文。"""
        with patch.dict(os.environ, {'DA_LANG': 'ja_JP', 'LC_ALL': 'fr_FR'}, clear=True):
            result = ch.detect_cli_lang()
            assert result == 'en'

    def test_da_lang_en_wins_over_lc_all_zh(self):
        """r3 W2 regression：顯式 DA_LANG=en 必勝 LC_ALL=zh。

        rogue 版對 DA_LANG=en 不 return、落到 LC_ALL → 錯回 'zh'。
        """
        with patch.dict(os.environ,
                        {'DA_LANG': 'en', 'LC_ALL': 'zh_TW.UTF-8',
                         'LANG': 'zh_TW.UTF-8'}, clear=True):
            assert ch.detect_cli_lang() == 'en'

    def test_da_lang_en_lc_all_zh_english_output(self, tmp_path):
        """端到端 regression：DA_LANG=en + LC_ALL=zh_TW → CLI 錯誤訊息為英文。

        走真實子行程（_LANG 在 import 時凍結，須以環境變數起新行程驗證），
        用缺失 config-dir 的 caller-error 路徑取一行已知雙語訊息。
        """
        script = os.path.join(os.path.dirname(__file__), '..', '..',
                              'scripts', 'tools', 'ops', 'config_history.py')
        env = {**os.environ,
               'DA_LANG': 'en', 'LC_ALL': 'zh_TW.UTF-8', 'LANG': 'zh_TW.UTF-8',
               'PYTHONIOENCODING': 'utf-8'}
        proc = subprocess.run(
            [sys.executable, script,
             '--config-dir', str(tmp_path / 'missing'), 'snapshot'],
            env=env, capture_output=True, text=True, encoding='utf-8',
            timeout=60,
        )
        assert proc.returncode == EXIT_CALLER_ERROR, (proc.stdout, proc.stderr)
        assert f"Error: --config-dir {tmp_path / 'missing'}: " in proc.stderr
        assert '錯誤' not in proc.stderr


# ── 3. _t() ──────────────────────────────────────────────────────────

class TestBilingualText:
    """_t() 雙語 helper 測試。"""

    def test_returns_chinese_when_lang_zh(self):
        """_LANG == 'zh' 時回傳中文。"""
        with patch.object(ch, '_LANG', 'zh'):
            result = ch._t('中文', 'English')
            assert result == '中文'

    def test_returns_english_when_lang_en(self):
        """_LANG != 'zh' 時回傳英文。"""
        with patch.object(ch, '_LANG', 'en'):
            result = ch._t('中文', 'English')
            assert result == 'English'

    def test_mixed_content(self):
        """混合語言內容。"""
        with patch.object(ch, '_LANG', 'zh'):
            result = ch._t('快照 #1', 'Snapshot #1')
            assert result == '快照 #1'


# ── 4. _scan_config_dir ──────────────────────────────────────────────

class TestScanConfigDir:
    """_scan_config_dir() YAML 掃描測試。"""

    def test_scan_valid_yaml_files(self):
        """掃描目錄內的 YAML 檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')
            (config_dir / 'db-b.yaml').write_text('threshold: 200\n')

            result = ch._scan_config_dir(str(config_dir))

            assert len(result) == 2
            assert result[0]['name'] == 'db-a.yaml'
            assert result[1]['name'] == 'db-b.yaml'

    def test_sorted_by_filename(self):
        """檔案應按名稱排序。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'z.yaml').write_text('z: 1\n')
            (config_dir / 'a.yaml').write_text('a: 1\n')
            (config_dir / 'm.yaml').write_text('m: 1\n')

            result = ch._scan_config_dir(str(config_dir))

            names = [f['name'] for f in result]
            assert names == ['a.yaml', 'm.yaml', 'z.yaml']

    def test_skip_dotfiles(self):
        """應跳過以 . 開頭的檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('config: 1\n')
            (config_dir / '.hidden.yaml').write_text('hidden: 1\n')

            result = ch._scan_config_dir(str(config_dir))

            assert len(result) == 1
            assert result[0]['name'] == 'db-a.yaml'

    def test_returns_hash_content_size(self):
        """每個檔案應包含 hash、content、size。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            content = "threshold: 100\n"
            (config_dir / 'test.yaml').write_text(content)

            result = ch._scan_config_dir(str(config_dir))
            file_info = result[0]

            assert 'name' in file_info
            assert 'hash' in file_info
            assert 'content' in file_info
            assert 'size' in file_info
            assert file_info['content'] == content
            assert file_info['size'] == len(content)
            assert len(file_info['hash']) == 16

    def test_empty_directory(self):
        """空目錄應回傳空列表。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            result = ch._scan_config_dir(str(config_dir))

            assert result == []

    @pytest.mark.parametrize("carrier", ["alpha.yml", "Alpha.YAML"])
    def test_sees_yml_and_upper_case_the_same_as_yaml(self, tmp_path, carrier):
        """#1603 — a `.yml` / `.YAML` carrier is scanned like `.yaml`.

        WHY: the exporter hot-reloads both spellings, so a carrier this scan
        cannot see is a tenant whose changes never reach a snapshot or a
        diff. Measured before the fix with byte-identical bodies:
        `alpha.yaml` → 2 files, `alpha.yml` / `Alpha.YAML` → 1 — the same
        answer as a tree with no tenant (`none`, the sensitivity control).
        """
        body = "tenants:\n  alpha:\n    pg_connections: 90\n"
        seen = {}
        for arm, name in (("yaml", "alpha.yaml"), ("other", carrier),
                          ("none", None)):
            d = tmp_path / arm
            d.mkdir()
            (d / "_defaults.yaml").write_text("defaults: {}\n", encoding="utf-8")
            if name:
                (d / name).write_text(body, encoding="utf-8")
            seen[arm] = {f["name"]: f["hash"] for f in ch._scan_config_dir(str(d))}
        assert seen["yaml"] != seen["none"], "fixture is vacuous"
        assert carrier in seen["other"], sorted(seen["other"])
        assert sorted(seen["other"].values()) == sorted(seen["yaml"].values())

    def test_skip_non_yaml_files(self):
        """只掃描設定載體（`.yaml` / `.yml`，Go 的 `role`），`.txt` / `.py` 不算。

        ⚠️ 這行 docstring 原本寫「只掃描 *.yaml 檔案」——#1603 之後那句是假的
        （`.yml` 也是載體）。這支測試本身沒變，它餵的兩個鄰居本來就不是任何
        一種拼法；拼法軸由 `TestScanAcceptsBothSpellings` 釘。
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'config.yaml').write_text('yaml: 1\n')
            (config_dir / 'readme.txt').write_text('text: 1\n')
            (config_dir / 'script.py').write_text('python: 1\n')

            result = ch._scan_config_dir(str(config_dir))

            assert len(result) == 1
            assert result[0]['name'] == 'config.yaml'


# ── 5. --config-dir judged once (#3751) ─────────────────────────────

_SCRIPT = os.path.join(os.path.dirname(__file__), '..', '..',
                       'scripts', 'tools', 'ops', 'config_history.py')


def _cli(*argv, lang='en'):
    return subprocess.run([sys.executable, _SCRIPT, *argv], capture_output=True, text=True,
                          encoding='utf-8', timeout=120, env={**os.environ, 'DA_LANG': lang})


class TestConfigDirJudgedOnce:
    """#3751: `snapshot` judges --config-dir (declared: `declared_trees`);
    the read-only subcommands read the history beside it."""

    def test_scan_never_judges_again(self, tmp_path):
        """A directory gone since it was judged fails closed in da-guard's
        listing — never an empty snapshot (every file "removed")."""
        with pytest.raises(ch._lib_parse_cache.ParseTreeError):
            ch._scan_config_dir(str(tmp_path / 'gone'))

    def test_snapshot_of_a_missing_dir_writes_nothing(self, tmp_path):
        proc = _cli('--config-dir', str(tmp_path / 'missing'), 'snapshot')
        assert proc.returncode == EXIT_CALLER_ERROR, proc.stderr
        assert f"Error: --config-dir {tmp_path / 'missing'}: " in proc.stderr
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize('action', [['log'], ['show', '1'], ['diff', '1', '2']])
    def test_a_read_creates_no_history(self, tmp_path, action):
        """A read made `.da-history` beside any path it was given."""
        conf = tmp_path / 'conf.d'
        conf.mkdir()
        _cli('--config-dir', str(conf), *action)
        assert not (tmp_path / '.da-history').exists()

    @pytest.mark.parametrize('lang, said', [
        ('en', 'and no snapshot history at'), ('zh', '沒有快照歷史')])
    def test_a_read_with_neither_is_refused_naming_both(self, tmp_path, lang, said):
        """It printed "no snapshots yet", rc 0, for a --config-dir typed wrong."""
        proc = _cli('--config-dir', str(tmp_path / 'typo'), 'log', lang=lang)
        assert proc.returncode == EXIT_CALLER_ERROR, proc.stdout
        assert f"--config-dir {tmp_path / 'typo'}: " in proc.stderr
        assert said in proc.stderr and str(tmp_path / '.da-history') in proc.stderr
        assert proc.stdout == ''
        assert list(tmp_path.iterdir()) == []

    def test_the_history_of_a_deleted_conf_d_is_still_read(self, tmp_path):
        """The recovery path: conf.d deleted after its snapshot, `log` and
        `show` read the history."""
        conf = tmp_path / 'conf.d'
        conf.mkdir()
        (conf / 'db-a.yaml').write_text('tenants:\n  db-a: {}\n', encoding='utf-8')
        assert _cli('--config-dir', str(conf), 'snapshot').returncode == 0
        (conf / 'db-a.yaml').unlink()
        conf.rmdir()
        log = _cli('--config-dir', str(conf), 'log')
        assert log.returncode == 0, log.stderr
        assert '#  1' in log.stdout
        assert _cli('--config-dir', str(conf), 'show', '1').returncode == 0

    def test_a_missing_config_dir_beside_a_history_is_said(self, tmp_path):
        """The history belongs to the parent: a typo of a sibling reads its
        history — never in silence (#3751 review)."""
        conf = tmp_path / 'conf.d'
        conf.mkdir()
        (conf / 'db-a.yaml').write_text('tenants:\n  db-a: {}\n', encoding='utf-8')
        assert _cli('--config-dir', str(conf), 'snapshot').returncode == 0
        proc = _cli('--config-dir', str(tmp_path / 'conf.dd'), 'log')
        assert proc.returncode == 0, proc.stderr
        assert (f"WARN: --config-dir {tmp_path / 'conf.dd'}: " in proc.stderr
                and str(tmp_path / '.da-history') in proc.stderr), proc.stderr

    def test_an_empty_config_dir_is_never_the_current_directory(self, tmp_path):
        """#3406: `''` read `./.da-history` at rc 0."""
        (tmp_path / '.da-history').mkdir()
        proc = subprocess.run([sys.executable, os.path.abspath(_SCRIPT), '--config-dir', '',
                               'log'], capture_output=True, text=True, encoding='utf-8',
                              timeout=120, cwd=tmp_path, env={**os.environ, 'DA_LANG': 'en'})
        assert proc.returncode == EXIT_CALLER_ERROR, proc.stdout
        assert proc.stdout == ''

    def test_a_config_dir_that_is_a_file_is_refused_for_a_read(self, tmp_path):
        (tmp_path / '.da-history').mkdir()
        (tmp_path / 'conf.d').write_text('x', encoding='utf-8')
        proc = _cli('--config-dir', str(tmp_path / 'conf.d'), 'log')
        assert proc.returncode == EXIT_CALLER_ERROR
        assert f"--config-dir {tmp_path / 'conf.d'}: not a directory" in proc.stderr

    def test_a_dangling_history_link_is_refused_not_read_as_none(self, tmp_path):
        (tmp_path / 'conf.d').mkdir()
        symlink_or_skip(str(tmp_path / 'nowhere'), str(tmp_path / '.da-history'))
        proc = _cli('--config-dir', str(tmp_path / 'conf.d'), 'log')
        assert proc.returncode == EXIT_CALLER_ERROR, proc.stdout
        assert 'snapshot history' in proc.stderr

    def test_a_history_that_is_no_directory_is_refused(self, tmp_path):
        (tmp_path / 'conf.d').mkdir()
        (tmp_path / '.da-history').write_text('x', encoding='utf-8')
        proc = _cli('--config-dir', str(tmp_path / 'conf.d'), 'log')
        assert proc.returncode == EXIT_CALLER_ERROR
        assert 'snapshot history' in proc.stderr and 'not a directory' in proc.stderr


# ── 6. _history_dir ──────────────────────────────────────────────────

class TestHistoryDir:
    """_history_dir() 歷史目錄建立測試。"""

    def test_creates_history_directory(self):
        """應建立 .da-history 目錄。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            hdir = ch._history_dir(str(config_dir))

            assert hdir.exists()
            assert hdir.name == '.da-history'
            assert hdir.parent == Path(tmpdir)

    def test_idempotent_creation(self):
        """多次呼叫應安全（已存在）。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            hdir1 = ch._history_dir(str(config_dir))
            hdir2 = ch._history_dir(str(config_dir))

            assert hdir1 == hdir2
            assert hdir1.exists()


# ── 7. _load_history / _save_history ────────────────────────────────

class TestHistoryRoundtrip:
    """_load_history() / _save_history() 序列化測試。"""

    def test_empty_history_on_first_load(self):
        """首次加載應回傳空列表。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            history = ch._load_history(str(config_dir))

            assert history == []

    def test_save_and_load_roundtrip(self):
        """保存與加載應往返一致。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            original = [
                {
                    'id': 1,
                    'timestamp': '2026-03-17T10:00:00+00:00',
                    'composite_hash': 'abc123',
                    'message': 'initial',
                    'file_count': 2,
                    'files': [{'name': 'a.yaml', 'hash': 'h1', 'size': 10}],
                    'changes': []
                }
            ]

            ch._save_history(str(config_dir), original)
            loaded = ch._load_history(str(config_dir))

            assert loaded == original

    def test_save_creates_history_json(self):
        """保存應建立 history.json。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            ch._save_history(str(config_dir), [])

            history_file = Path(tmpdir) / '.da-history' / 'history.json'
            assert history_file.exists()

    def test_history_json_valid_format(self):
        """history.json 應為有效 JSON。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            data = [{'id': 1, 'timestamp': '2026-03-17T10:00:00+00:00'}]
            ch._save_history(str(config_dir), data)

            history_file = Path(tmpdir) / '.da-history' / 'history.json'
            loaded = json.loads(history_file.read_text(encoding='utf-8'))
            assert loaded == data


# ── 8. cmd_snapshot initial ─────────────────────────────────────────

class TestCmdSnapshotInitial:
    """cmd_snapshot() 初始快照測試。"""

    def test_initial_snapshot_creates_snap_1(self):
        """首次快照應建立 snap-1/ 目錄。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')

            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            snap_dir = Path(tmpdir) / '.da-history' / 'snap-1'
            assert snap_dir.exists()

    def test_initial_snapshot_copies_files(self):
        """快照應複製設定檔案到 snap-N/。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            content = "threshold: 100\nalerts: true\n"
            (config_dir / 'db-a.yaml').write_text(content)

            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            snap_file = Path(tmpdir) / '.da-history' / 'snap-1' / 'db-a.yaml'
            assert snap_file.exists()
            assert snap_file.read_text() == content

    @pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
    def test_snapshot_files_are_0600(self):
        """快照可能含敏感設定：每個檔都是 0600，即使先前已存在、權限較寬
        （#3107：由唯一的輸出寫入器設定）。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')
            snap = Path(tmpdir) / '.da-history' / 'snap-1'
            snap.mkdir(parents=True)
            (snap / 'db-a.yaml').write_text('old\n')
            (snap / 'db-a.yaml').chmod(0o644)

            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            assert (snap / 'db-a.yaml').stat().st_mode & 0o777 == 0o600
            assert (snap / 'db-a.yaml').read_text() == 'threshold: 100\n'

    def test_initial_snapshot_records_metadata(self):
        """快照應記錄元資料（id、timestamp、hash、files）。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('config: 1\n')

            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            assert len(history) == 1
            entry = history[0]
            assert entry['id'] == 1
            assert 'timestamp' in entry
            assert 'composite_hash' in entry
            assert entry['file_count'] == 1
            assert len(entry['files']) == 1

    def test_initial_snapshot_no_changes_recorded(self):
        """初始快照應無 changes 記錄。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('config: 1\n')

            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            assert len(history[0]['changes']) == 0

    def test_initial_snapshot_prints_success(self):
        """應輸出成功訊息。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('config: 1\n')

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_snapshot(str(config_dir))
                output = fake_stdout.getvalue()
                assert '✓' in output or 'Snapshot #1' in output


# ── 9. cmd_snapshot with changes ────────────────────────────────────

class TestCmdSnapshotChanges:
    """cmd_snapshot() 變更偵測測試。"""

    def test_detects_added_file(self):
        """應偵測新增檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Snapshot 1：單個檔案
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            # Snapshot 2：新增檔案
            (config_dir / 'db-b.yaml').write_text('threshold: 200\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            changes = history[1]['changes']
            added = [c for c in changes if c['type'] == 'added']
            assert len(added) == 1
            assert added[0]['file'] == 'db-b.yaml'

    def test_detects_modified_file(self):
        """應偵測修改的檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Snapshot 1
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            # Snapshot 2：修改檔案
            (config_dir / 'db-a.yaml').write_text('threshold: 200\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            changes = history[1]['changes']
            modified = [c for c in changes if c['type'] == 'modified']
            assert len(modified) == 1
            assert modified[0]['file'] == 'db-a.yaml'

    def test_detects_removed_file(self):
        """應偵測移除的檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Snapshot 1：兩個檔案
            (config_dir / 'db-a.yaml').write_text('a: 1\n')
            (config_dir / 'db-b.yaml').write_text('b: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            # Snapshot 2：移除一個檔案
            (config_dir / 'db-b.yaml').unlink()
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            changes = history[1]['changes']
            removed = [c for c in changes if c['type'] == 'removed']
            assert len(removed) == 1
            assert removed[0]['file'] == 'db-b.yaml'

    def test_multiple_changes_recorded(self):
        """應同時偵測 added/modified/removed。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Snapshot 1
            (config_dir / 'a.yaml').write_text('content: 1\n')
            (config_dir / 'b.yaml').write_text('content: 1\n')
            (config_dir / 'c.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            # Snapshot 2：a 修改、b 移除、d 新增
            (config_dir / 'a.yaml').write_text('modified: 1\n')
            (config_dir / 'b.yaml').unlink()
            (config_dir / 'd.yaml').write_text('new: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            changes = history[1]['changes']
            assert any(c['type'] == 'modified' and c['file'] == 'a.yaml' for c in changes)
            assert any(c['type'] == 'removed' and c['file'] == 'b.yaml' for c in changes)
            assert any(c['type'] == 'added' and c['file'] == 'd.yaml' for c in changes)


# ── 10. cmd_snapshot no-change skip ─────────────────────────────────

class TestCmdSnapshotNoChange:
    """cmd_snapshot() 無變更跳過測試。"""

    def test_skips_snapshot_on_no_changes(self):
        """相同 composite hash 應跳過快照。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')

            # Snapshot 1
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            # Snapshot 2：無變更
            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_snapshot(str(config_dir))
                output = fake_stdout.getvalue()
                assert 'No changes detected' in output or '未變更' in output

            history = ch._load_history(str(config_dir))
            assert len(history) == 1  # 仍只有一筆

    def test_no_new_snapshot_dir_on_skip(self):
        """跳過時不應建立新 snap-N/ 目錄。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()
            (config_dir / 'db-a.yaml').write_text('content: 1\n')

            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))
                ch.cmd_snapshot(str(config_dir))

            snap_2 = Path(tmpdir) / '.da-history' / 'snap-2'
            assert not snap_2.exists()


# ── 11. cmd_log empty history ───────────────────────────────────────

class TestCmdLogEmpty:
    """cmd_log() 空歷史測試。"""

    def test_empty_history_message(self):
        """空歷史應輸出提示訊息。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                assert 'No snapshots' in output or '尚無快照' in output


# ── 12. cmd_log with entries ────────────────────────────────────────

class TestCmdLogEntries:
    """cmd_log() 列表輸出測試。"""

    def test_displays_all_entries(self):
        """應顯示所有快照條目。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Create 2 snapshots
            (config_dir / 'test.yaml').write_text('v1: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'test.yaml').write_text('v2: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                assert '#' in output and '1' in output
                assert '#' in output and '2' in output

    def test_displays_in_reverse_order(self):
        """應按反向時間順序顯示（最新優先）。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('v1: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'test.yaml').write_text('v2: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                # #  2 should appear before #  1 (id formatted with :3d)
                pos_2 = output.find('  2  ')
                pos_1 = output.find('  1  ')
                assert pos_2 < pos_1

    def test_includes_timestamp(self):
        """應包含時間戳記。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                assert '2026' in output or '202' in output  # 年份

    def test_includes_file_count(self):
        """應包含檔案數量。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'a.yaml').write_text('a: 1\n')
            (config_dir / 'b.yaml').write_text('b: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                assert '2' in output and 'files' in output or '2' in output and '個檔案' in output

    def test_includes_composite_hash(self):
        """應顯示 composite hash。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                # Hash should be 16 hex chars
                assert any(len(word) == 16 and all(c in '0123456789abcdef' for c in word)
                          for word in output.split())

    def test_includes_changes_summary(self):
        """應顯示變更統計（+/-/~）。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'a.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'b.yaml').write_text('new: 1\n')
            (config_dir / 'a.yaml').write_text('modified: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                # Should show changes
                assert '+' in output or '~' in output


# ── 13. cmd_log --limit ─────────────────────────────────────────────

class TestCmdLogLimit:
    """cmd_log() --limit 限制測試。"""

    def test_limit_constrains_output(self):
        """--limit 應限制顯示的條目數。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Create 3 snapshots
            for i in range(3):
                (config_dir / 'test.yaml').write_text(f'v: {i}\n')
                with patch('sys.stdout', new=StringIO()):
                    ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir), limit=2)
                output = fake_stdout.getvalue()
                # Should show entries 3 and 2 (formatted as #  3 etc.)
                assert 'showing 2' in output or '顯示 2' in output
                lines = output.strip().split('\n')
                assert len([l for l in lines if '  3  ' in l or '  2  ' in l]) >= 2
                # Hard to guarantee #1 is absent due to potential in other text
                # but we can at least check the displaying 2 items message

    def test_limit_none_shows_all(self):
        """limit=None 應顯示所有條目。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            for i in range(3):
                (config_dir / 'test.yaml').write_text(f'v: {i}\n')
                with patch('sys.stdout', new=StringIO()):
                    ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir), limit=None)
                output = fake_stdout.getvalue()
                # id is formatted with :3d so #  1 not #1
                assert '1' in output
                assert '2' in output
                assert '3' in output


# ── 14. cmd_show valid ID ──────────────────────────────────────────

class TestCmdShowValid:
    """cmd_show() 有效 ID 測試。"""

    def test_shows_snapshot_details(self):
        """應顯示快照詳情。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'db-a.yaml').write_text('content1: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir), message='Test snapshot')

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=1)
                output = fake_stdout.getvalue()
                assert '#1' in output or 'Snapshot' in output or '快照' in output

    def test_includes_timestamp(self):
        """應包含時間戳記。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=1)
                output = fake_stdout.getvalue()
                assert 'Time' in output or '時間' in output

    def test_includes_composite_hash(self):
        """應包含 composite hash。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=1)
                output = fake_stdout.getvalue()
                assert 'Hash' in output

    def test_includes_file_list(self):
        """應包含檔案清單與 hash。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'db-a.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=1)
                output = fake_stdout.getvalue()
                assert 'db-a.yaml' in output or 'File list' in output or '檔案清單' in output

    def test_includes_message_if_present(self):
        """如有訊息應顯示。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir), message='Important change')

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=1)
                output = fake_stdout.getvalue()
                assert 'Important change' in output

    def test_includes_changes_if_present(self):
        """如有變更應顯示。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'a.yaml').write_text('a: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'b.yaml').write_text('b: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=2)
                output = fake_stdout.getvalue()
                assert 'Changes' in output or '變更' in output


# ── 15. cmd_show invalid ID ────────────────────────────────────────

class TestCmdShowInvalid:
    """cmd_show() 無效 ID 測試。"""

    def test_invalid_id_exits(self):
        """無效 ID 應呼叫 sys.exit(EXIT_CALLER_ERROR)。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with pytest.raises(SystemExit) as exc_info:
                ch.cmd_show(str(config_dir), snapshot_id=999)
            assert exc_info.value.code == EXIT_CALLER_ERROR

    def test_invalid_id_stderr_message(self):
        """應輸出錯誤訊息到 stderr。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            with patch('sys.stderr', new=StringIO()) as fake_stderr:
                with pytest.raises(SystemExit):
                    ch.cmd_show(str(config_dir), snapshot_id=999)
                output = fake_stderr.getvalue()
                assert 'Error' in output or '錯誤' in output


# ── 16. cmd_diff between snapshots ─────────────────────────────────

class TestCmdDiff:
    """cmd_diff() 快照比對測試。"""

    def test_shows_added_files(self):
        """應顯示新增的檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'a.yaml').write_text('a: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'b.yaml').write_text('b: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert '[+]' in output and 'b.yaml' in output

    def test_shows_removed_files(self):
        """應顯示移除的檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'a.yaml').write_text('a: 1\n')
            (config_dir / 'b.yaml').write_text('b: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'b.yaml').unlink()
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert '[-]' in output and 'b.yaml' in output

    def test_shows_modified_files(self):
        """應顯示修改的檔案。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('v1: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'test.yaml').write_text('v2: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert '[~]' in output and 'test.yaml' in output


# ── 17. cmd_diff line differences ───────────────────────────────────

class TestCmdDiffLines:
    """cmd_diff() 行級差異測試。"""

    def test_shows_line_diffs_for_modified_files(self):
        """應顯示修改檔案的行級差異。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('line1: 1\nline2: 1\nline3: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'test.yaml').write_text('line1: 1\nmodified: 1\nline3: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert 'L2' in output  # Line 2 changed
                assert '-' in output and '+' in output

    def test_shows_added_lines_in_diff(self):
        """應顯示新增的行。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('line1: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'test.yaml').write_text('line1: 1\nline2: 1\nline3: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                # Should show L2 and L3 as added
                assert '+' in output

    def test_shows_removed_lines_in_diff(self):
        """應顯示移除的行。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('line1: 1\nline2: 1\nline3: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            (config_dir / 'test.yaml').write_text('line1: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert '-' in output


# ── 18. cmd_diff missing snapshot ──────────────────────────────────

class TestCmdDiffMissing:
    """cmd_diff() 缺失快照測試。"""

    def test_missing_first_snapshot_exits(self):
        """快照 A 不存在應 sys.exit(EXIT_CALLER_ERROR)。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with pytest.raises(SystemExit) as exc_info:
                ch.cmd_diff(str(config_dir), id_a=999, id_b=1)
            assert exc_info.value.code == EXIT_CALLER_ERROR

    def test_missing_second_snapshot_exits(self):
        """快照 B 不存在應 sys.exit(EXIT_CALLER_ERROR)。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            with pytest.raises(SystemExit) as exc_info:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=999)
            assert exc_info.value.code == EXIT_CALLER_ERROR

    def test_missing_snapshot_stderr_message(self):
        """應輸出錯誤訊息。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            with patch('sys.stderr', new=StringIO()) as fake_stderr:
                with pytest.raises(SystemExit):
                    ch.cmd_diff(str(config_dir), id_a=999, id_b=1)
                output = fake_stderr.getvalue()
                assert 'Error' in output or '錯誤' in output


# ── 19. cmd_diff no differences ────────────────────────────────────

class TestCmdDiffNoDiff:
    """cmd_diff() 無差異測試。"""

    def test_no_differences_message(self):
        """相同快照應顯示無差異訊息。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            (config_dir / 'test.yaml').write_text('content: 1\n')
            with patch('sys.stdout', new=StringIO()):
                ch.cmd_snapshot(str(config_dir))

            # Get the real hash from snapshot 1
            saved_history = ch._load_history(str(config_dir))
            real_files = saved_history[0]['files']

            # Create identical snapshot 2 with same hashes
            entry2 = {
                'id': 2,
                'timestamp': '2026-03-17T10:00:00+00:00',
                'composite_hash': saved_history[0]['composite_hash'],
                'message': '',
                'file_count': 1,
                'files': real_files,  # same file hashes
                'changes': []
            }
            hdir = Path(tmpdir) / '.da-history'
            snap_2 = hdir / 'snap-2'
            snap_2.mkdir(exist_ok=True)
            (snap_2 / 'test.yaml').write_text('content')

            saved_history.append(entry2)
            ch._save_history(str(config_dir), saved_history)

            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert 'No differences' in output or '無差異' in output


# ── 20. End-to-End Flow ────────────────────────────────────────────

class TestEndToEnd:
    """End-to-End 完整工作流程測試。"""

    def test_full_workflow(self):
        """snapshot → 修改 → snapshot → log → diff 完整流程。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Step 1: Initial snapshot
            (config_dir / 'db-a.yaml').write_text('threshold: 100\n')
            (config_dir / 'db-b.yaml').write_text('threshold: 200\n')
            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_snapshot(str(config_dir), message='Initial config')
                assert '✓' in fake_stdout.getvalue() or 'Snapshot' in fake_stdout.getvalue()

            # Step 2: Modify files
            (config_dir / 'db-a.yaml').write_text('threshold: 150\n')  # modified
            (config_dir / 'db-c.yaml').write_text('threshold: 300\n')  # added
            (config_dir / 'db-b.yaml').unlink()  # removed

            # Step 3: Second snapshot
            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_snapshot(str(config_dir), message='Updated thresholds')
                output = fake_stdout.getvalue()
                assert '✓' in output or 'Snapshot' in output or 'Changes' in output

            # Step 4: View log
            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_log(str(config_dir))
                output = fake_stdout.getvalue()
                assert '1' in output and '2' in output

            # Step 5: Show snapshot
            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_show(str(config_dir), snapshot_id=2)
                output = fake_stdout.getvalue()
                assert '#2' in output

            # Step 6: Diff snapshots
            with patch('sys.stdout', new=StringIO()) as fake_stdout:
                ch.cmd_diff(str(config_dir), id_a=1, id_b=2)
                output = fake_stdout.getvalue()
                assert ('[~]' in output and 'db-a.yaml' in output) or 'modified' in output

            # Verify history file
            history = ch._load_history(str(config_dir))
            assert len(history) == 2
            assert history[0]['id'] == 1
            assert history[1]['id'] == 2

    def test_multiple_snapshots_accumulate(self):
        """多個快照應累積在歷史中。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_dir = Path(tmpdir) / 'conf.d'
            config_dir.mkdir()

            # Create 5 snapshots
            for i in range(5):
                (config_dir / 'test.yaml').write_text(f'v: {i}\n')
                with patch('sys.stdout', new=StringIO()):
                    ch.cmd_snapshot(str(config_dir))

            history = ch._load_history(str(config_dir))
            assert len(history) == 5
            assert history[0]['id'] == 1
            assert history[4]['id'] == 5
            assert history[4]['file_count'] == 1


# ── 21. _scan_config_dir 的副檔名拼法（#1603）────────────────────────

class TestScanAcceptsBothSpellings:
    """快照的母體必須與 exporter 服務的那一組相同（#1603）。

    `glob("*.yaml")` 讓 `db-b.yml` 這個 exporter 正在服務的租戶檔從未進過
    任何一份快照 ⇒ 它可以在兩次 `config-history snapshot` 之間被新增、修改
    或刪除，而 `cmd_diff` 一片空白、rc=0。

    三面：LOWER（`.yml` 必須被收）／CONTROL（`.yaml` 照舊，這一列不響就是
    fixture 壞了）／UPPER（exporter 不收的名字必須仍被排除）。

    ⚠️ 只有拼法軸。大小寫（`DB-A.YAML`，#1588）與 `is_file`（名為
    `notes.yaml/` 的目錄，#1607）在本次改動前後實測不變，不在此斷言涵蓋內。
    """

    def _scan(self, tmp_path, names):
        d = tmp_path / "conf.d"
        d.mkdir()
        for n in names:
            (d / n).write_text("mysql_connections: 100\n", encoding="utf-8")
        return {f["name"] for f in ch._scan_config_dir(str(d))}

    def test_yml_carrier_enters_the_snapshot(self, tmp_path):
        """LOWER + CONTROL。"""
        got = self._scan(tmp_path, ["db-a.yaml", "db-b.yml"])
        assert got == {"db-a.yaml", "db-b.yml"}

    def test_non_config_extensions_stay_out(self, tmp_path):
        """UPPER — `*.y*` 只是預過濾，判定是 Go 的 `role`（#3206）。"""
        got = self._scan(tmp_path,
                         ["db-a.yaml", "db-c.json", "db-d.yang",
                          "plain.y", "notes.txt"])
        assert got == {"db-a.yaml"}

    def test_hidden_carriers_still_skipped(self, tmp_path):
        """既有的 `.` 前綴排除未被本次改動碰到（#1630 是另一條軸）。"""
        got = self._scan(tmp_path, ["db-a.yaml", ".hidden.yaml", ".hidden.yml"])
        assert got == {"db-a.yaml"}


if __name__ == '__main__':
    pytest.main([__file__, '-v'])


# ── #3216: history.json goes out through the one encoder ─────────────

@pytest.mark.real_crash_exit_code
@pytest.mark.usefixtures("da_guard_env")
@pytest.mark.parametrize('key, said', [
    # A key `snapshot` does not write is not judged on read: the encoder is
    # what refuses its NaN.
    pytest.param('note', '[0].note: nan is not a JSON number', id='encoder'),
    # #4694: a field `snapshot` writes is judged on read, before the encoder.
    pytest.param('file_count', 'entry 1 `file_count` is not an integer', id='on-read'),
])
def test_a_history_holding_nan_is_refused_not_written_back(tmp_path, key, said):
    """#3216 (owner-approved 0→2): `json.loads` takes `NaN`, which is not
    JSON; the old formatter wrote it back and the snapshot was rc 0. Through
    `encode_json` the run is refused at rc 2, naming where the value sits,
    before anything is written: history.json as it was, no snap-2/."""
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'tools' / 'ops' / 'config_history.py'
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    (confd / '_defaults.yaml').write_text('defaults: {}\n', encoding='utf-8')

    def snapshot():
        return subprocess.run(
            [sys.executable, str(script), '--config-dir', str(confd), 'snapshot'],
            capture_output=True, text=True, encoding='utf-8', timeout=120)

    first = snapshot()
    assert first.returncode == 0, first.stderr
    history = tmp_path / '.da-history' / 'history.json'
    entries = json.loads(history.read_text(encoding='utf-8'))
    entries[0][key] = float('nan')
    history.write_text(json.dumps(entries), encoding='utf-8')  # NaN, as json.dumps spells it
    before = history.read_bytes()
    (confd / '_defaults.yaml').write_text('defaults: {cpu: 1}\n', encoding='utf-8')

    second = snapshot()
    assert second.returncode == 2, (second.stdout, second.stderr)
    assert said in second.stderr, second.stderr
    assert history.read_bytes() == before
    assert sorted(p.name for p in history.parent.iterdir()) == ['history.json', 'snap-1']


class TestReviewFollowUps:
    """#3751 CodeRabbit review."""

    def test_a_dangling_config_dir_link_is_not_a_deleted_conf_d(self, tmp_path):
        (tmp_path / '.da-history').mkdir()
        symlink_or_skip(str(tmp_path / 'nowhere'), str(tmp_path / 'conf.d'))
        proc = _cli('--config-dir', str(tmp_path / 'conf.d'), 'log')
        assert proc.returncode == EXIT_CALLER_ERROR, proc.stdout
        assert 'WARN' not in proc.stderr

    def test_a_file_gone_after_the_judgement_is_named_not_a_traceback(self, tmp_path, monkeypatch):
        """The run's reader keeps the listing it judged; a file removed since
        is refused through the one read of a selected file."""
        import argparse
        conf = tmp_path / 'conf.d'
        conf.mkdir()
        (conf / 'db-a.yaml').write_text('tenants:\n  db-a: {}\n', encoding='utf-8')
        p = argparse.ArgumentParser()
        ch._lib_input.add_input(p, '--config-dir', select=ch._lib_input.DA_GUARD_LISTS)
        with ch._lib_parse_cache.session():
            [root] = ch._lib_parse_cache.declared_trees(
                p.parse_args(['--config-dir', str(conf)]), 'config_dir', lang='en')
            (conf / 'db-a.yaml').unlink()
            with pytest.raises(ch.CallerError) as e:
                ch._scan_config_dir(str(root))
        assert e.value.reason == 'file_unreadable'
        assert f"--config-dir {conf / 'db-a.yaml'}" in str(e.value)
        assert not (tmp_path / '.da-history').exists()


# ── #3982 (owner 2026-11-18): the history is read back, so it is replaced whole ──
def _history_tree(tmp_path, n):
    """A conf.d of one small file and *n* snapshots, so history.json is the
    largest file a snapshot writes."""
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'tools' / 'ops' / 'config_history.py'
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    shard = confd / 't1.yaml'
    shard.write_text('tenants:\n  t1:\n    cpu: "80"\n', encoding='utf-8')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('COV_CORE_', 'COVERAGE_'))}

    def run(*argv, preexec=None):
        return subprocess.run([sys.executable, str(script), '--config-dir', str(confd), *argv],
                              capture_output=True, text=True, encoding='utf-8', timeout=120,
                              env=env, preexec_fn=preexec)
    for i in range(n):
        with shard.open('a', encoding='utf-8') as fh:
            fh.write(f'# {i}\n')
        assert run('snapshot', '-m', f'm{i}').returncode == 0
    return confd, shard, run


@pytest.mark.skipif(os.name != 'posix', reason='RLIMIT_FSIZE')
def test_a_failed_index_write_leaves_the_previous_index_and_log_still_reads_it(tmp_path):
    """Measured on main before #3982: the index cut at 4096 bytes, and every
    later run — `log` included — died on JSONDecodeError."""
    import signal
    resource = pytest.importorskip('resource')
    confd, shard, run = _history_tree(tmp_path, 12)
    index = tmp_path / '.da-history' / 'history.json'
    before = index.read_bytes()
    assert len(before) > 4096, len(before)
    with shard.open('a', encoding='utf-8') as fh:
        fh.write('# last\n')

    def limit():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))

    r = run('snapshot', '-m', 'fails', preexec=limit)
    assert r.returncode == 2, r.stderr
    assert 'cannot write' in r.stderr and 'history.json' in r.stderr
    assert 'Traceback' not in r.stderr
    assert index.read_bytes() == before
    log = run('log')
    assert log.returncode == 0, log.stderr
    assert 'm11' in log.stdout


@pytest.mark.skipif(os.name != 'posix', reason='POSIX modes')
def test_the_index_keeps_its_mode_and_the_copies_are_0600(tmp_path):
    """The index's mode is what it was (a new one: 0666 less the umask), so a
    `.da-history` shared through a group stays usable by the group; the
    copies, which hold the config, are 0600 (#3982 independent review)."""
    import stat
    confd, shard, run = _history_tree(tmp_path, 1)
    hdir = tmp_path / '.da-history'
    index = hdir / 'history.json'
    assert stat.S_IMODE((hdir / 'snap-1' / 't1.yaml').stat().st_mode) == 0o600
    index.chmod(0o664)
    with shard.open('a', encoding='utf-8') as fh:
        fh.write('# again\n')
    assert run('snapshot', '-m', 'again').returncode == 0
    assert stat.S_IMODE(index.stat().st_mode) == 0o664
    assert stat.S_IMODE((hdir / 'snap-2' / 't1.yaml').stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != 'posix', reason='POSIX modes')
def test_a_new_index_follows_the_umask(tmp_path):
    import stat
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'tools' / 'ops' / 'config_history.py'
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    (confd / 't1.yaml').write_text('tenants:\n  t1:\n    cpu: "80"\n', encoding='utf-8')
    r = subprocess.run([sys.executable, str(script), '--config-dir', str(confd), 'snapshot'],
                       capture_output=True, text=True, encoding='utf-8', timeout=120,
                       preexec_fn=lambda: os.umask(0o002))
    assert r.returncode == 0, r.stderr
    assert stat.S_IMODE((tmp_path / '.da-history' / 'history.json').stat().st_mode) == 0o664


@pytest.mark.skipif(os.name != 'posix', reason='hard links')
def test_an_index_the_writer_cannot_replace_is_written_in_place_with_a_warn(tmp_path):
    """The shared writer's way out where a replace would lose something — a
    hard link here; another user's index in a group directory takes the same
    path (#3982 independent review: `atomic_only` closed it, and the index
    changed owner). Every name sees the new index; one WARN line says why."""
    confd, shard, run = _history_tree(tmp_path, 1)
    index = tmp_path / '.da-history' / 'history.json'
    other = tmp_path / 'index-link.json'
    os.link(index, other)
    with shard.open('a', encoding='utf-8') as fh:
        fh.write('# again\n')
    r = run('snapshot', '-m', 'again')
    assert r.returncode == 0, r.stderr
    assert 'WARN' in r.stderr
    assert os.stat(index).st_ino == os.stat(other).st_ino
    assert len(json.loads(other.read_text(encoding='utf-8'))) == 2


def test_a_snapshot_directory_left_by_a_failed_run_is_not_reused(tmp_path):
    """#4072: a snap-N/ the index does not list (a snapshot that failed after
    its copies) used to be written into, keeping the earlier run's files
    beside this run's."""
    confd, shard, run = _history_tree(tmp_path, 1)
    orphan = tmp_path / '.da-history' / 'snap-2'
    orphan.mkdir()
    (orphan / 't2.yaml').write_text('tenants:\n  t2: {}\n', encoding='utf-8')
    index = tmp_path / '.da-history' / 'history.json'
    before = index.read_bytes()
    with shard.open('a', encoding='utf-8') as fh:
        fh.write('# changed\n')
    r = run('snapshot', '-m', 'next')
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert 'snap-2' in r.stderr and 'Traceback' not in r.stderr, r.stderr
    assert index.read_bytes() == before
    assert sorted(p.name for p in orphan.iterdir()) == ['t2.yaml']


def test_a_leftover_below_the_snapshot_directory_is_named_too(tmp_path):
    """#4072: the snapshot directory is not a conf.d, so a leftover one level
    down is as much a leftover as one at the top; it is named, nothing written."""
    confd, shard, run = _history_tree(tmp_path, 1)
    orphan = tmp_path / '.da-history' / 'snap-2'
    (orphan / 'sub').mkdir(parents=True)
    (orphan / 'sub' / 'old.yaml').write_text('x: 1\n', encoding='utf-8')
    index = tmp_path / '.da-history' / 'history.json'
    before = index.read_bytes()
    with shard.open('a', encoding='utf-8') as fh:
        fh.write('# changed\n')
    r = run('snapshot', '-m', 'next')
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert 'old.yaml' in r.stderr and 'Traceback' not in r.stderr, r.stderr
    assert index.read_bytes() == before


def test_a_snapshot_directory_that_cannot_be_listed_is_refused(tmp_path, monkeypatch):
    """#4072: os.walk skips a directory it cannot list, so a snap-N/ whose
    listing fails (mode 0300 for a non-root user) read as empty and the
    snapshot went ahead beside whatever it held. The listing's error now
    stops the snapshot before anything is written. Listing is made to fail
    in-process: the suite may run as root, which a chmod would not stop."""
    confd, shard, _run = _history_tree(tmp_path, 1)
    orphan = tmp_path / '.da-history' / 'snap-2'
    orphan.mkdir()
    (orphan / 'old.yaml').write_text('x: 1\n', encoding='utf-8')
    index = tmp_path / '.da-history' / 'history.json'
    before = index.read_bytes()
    with shard.open('a', encoding='utf-8') as fh:
        fh.write('# changed\n')
    real_scandir = os.scandir

    def scandir(path='.'):
        if os.fspath(path) == os.fspath(orphan):
            raise PermissionError(13, 'Permission denied', os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, 'scandir', scandir)
    with pytest.raises(PermissionError):
        ch._left_in(orphan, set())
    with pytest.raises(ch.OutputWriteError) as ei:
        ch.cmd_snapshot(str(confd), 'next')
    assert 'snap-2' in str(ei.value), str(ei.value)
    monkeypatch.undo()
    assert index.read_bytes() == before
    assert sorted(p.name for p in orphan.iterdir()) == ['old.yaml']


# ── #4694: the history is judged as a caller's input is ─────────────────

def _entry(i, files):
    return {'id': i, 'timestamp': 't', 'composite_hash': f'c{i}', 'file_count': len(files),
            'files': [{'name': n, 'hash': h, 'size': 1} for n, h in files]}


def _history_of(tmp_path, body):
    """A conf.d beside a `.da-history/history.json` holding *body* (bytes)."""
    conf = tmp_path / 'conf.d'
    conf.mkdir()
    hdir = tmp_path / '.da-history'
    hdir.mkdir()
    (hdir / 'history.json').write_bytes(body)
    return conf, hdir


_GOOD = _entry(1, [('t1.yaml', 'h1')])


@pytest.mark.parametrize('body, said', [
    pytest.param(b'[{', 'not valid JSON', id='not-json'),
    pytest.param(b'[\xff]', 'UTF-8', id='not-utf8'),
    pytest.param(b'[{"id": 1, "id": 2}]', "the name 'id' is given twice", id='dup-name'),
    pytest.param(b'{"a": 1}', 'the top level is not a list', id='not-a-list'),
    pytest.param(b'[1]', 'entry 1 is not an object', id='entry-not-object'),
    pytest.param(json.dumps([{'id': 1}]).encode(), 'entry 1 has no `timestamp`', id='no-key'),
    pytest.param(json.dumps([{**_GOOD, 'id': True}]).encode(), '`id` is not an integer',
                 id='id-bool'),
    pytest.param(json.dumps([{**_GOOD, 'id': 2}]).encode(), '`id` is 2, not 1', id='id-gap'),
    pytest.param(json.dumps([_GOOD, _GOOD]).encode(), 'entry 2 `id` is 1, not 2', id='id-twice'),
    pytest.param(json.dumps([{**_GOOD, 'message': 3}]).encode(), '`message` is not a string',
                 id='message'),
    pytest.param(json.dumps([_entry(1, [('../t1.yaml', 'h')])]).encode(),
                 "'../t1.yaml' is not a path relative to the config directory", id='name-climbs'),
    pytest.param(json.dumps([_entry(1, [('a/../../b.yaml', 'h')])]).encode(),
                 "'a/../../b.yaml' is not a path relative to the config directory", id='name-climbs-inside'),
    pytest.param(json.dumps([_entry(1, [('/etc/b.yaml', 'h')])]).encode(),
                 "'/etc/b.yaml' is not a path relative to the config directory", id='name-absolute'),
    pytest.param(json.dumps([_entry(1, [('a//b.yaml', 'h')])]).encode(),
                 "'a//b.yaml' is not a path relative to the config directory", id='name-empty-part'),
    pytest.param(json.dumps([_entry(1, [('..', 'h')])]).encode(),
                 "'..' is not a path relative to the config directory", id='name-dotdot'),
    pytest.param(json.dumps([_entry(1, [('t1.yaml', 'h'), ('t1.yaml', 'h')])]).encode(),
                 "'t1.yaml' is listed twice", id='name-twice'),
    pytest.param(json.dumps([{**_GOOD, 'files': [{'name': 't1.yaml', 'hash': 'h'}]}]).encode(),
                 '`files[0]`.size is not an integer', id='file-field'),
    pytest.param(json.dumps([{**_GOOD, 'files': ['t1.yaml']}]).encode(),
                 '`files[0]` is not an object', id='file-not-an-object'),
    pytest.param(json.dumps([{**_GOOD, 'changes': [{'type': 'gone', 'file': 'x'}]}]).encode(),
                 '`changes` is not a list', id='changes'),
])
def test_a_history_not_as_snapshot_writes_it_is_refused(tmp_path, body, said):
    """Measured on main before #4694: a duplicate id, a `../` name and a
    missing copy were rc 0 (the `../` name read outside the history); a
    list-less or key-less index and a directory were a traceback. Each is
    now rc 2, naming --config-dir and the file, with no traceback."""
    conf, hdir = _history_of(tmp_path, body)
    for argv in (('log',), ('show', '1')):
        r = _cli('--config-dir', str(conf), *argv)
        assert r.returncode == EXIT_CALLER_ERROR, (argv, r.stdout, r.stderr)
        assert f"--config-dir {hdir / 'history.json'}" in r.stderr, r.stderr
        assert said in r.stderr, r.stderr
        assert 'Traceback' not in r.stderr


def test_a_history_index_that_is_a_directory_is_refused(tmp_path):
    conf = tmp_path / 'conf.d'
    conf.mkdir()
    (tmp_path / '.da-history' / 'history.json').mkdir(parents=True)
    r = _cli('--config-dir', str(conf), 'log')
    assert r.returncode == EXIT_CALLER_ERROR, r.stderr
    assert f"--config-dir {tmp_path / '.da-history' / 'history.json'}" in r.stderr
    assert 'Traceback' not in r.stderr


def test_an_entry_refusal_is_in_the_callers_language(tmp_path):
    conf, _ = _history_of(tmp_path, json.dumps([{**_GOOD, 'id': 2}]).encode())
    r = _cli('--config-dir', str(conf), 'log', lang='zh')
    assert r.returncode == EXIT_CALLER_ERROR, r.stderr
    assert '第 1 筆的 `id` 是 2，應為 1' in r.stderr, r.stderr


def _two_snapshots(tmp_path, old, new):
    h1, h2 = ch._sha256(old), ch._sha256(new)
    conf, hdir = _history_of(tmp_path, json.dumps(
        [_entry(1, [('t1.yaml', h1)]), _entry(2, [('t1.yaml', h2)])]).encode())
    for n, text in ((1, old), (2, new)):
        (hdir / f'snap-{n}').mkdir()
        # bytes, not write_text: on Windows that writes CRLF (#4694 review)
        (hdir / f'snap-{n}' / 't1.yaml').write_bytes(text.encode('utf-8'))
    return conf, hdir


def test_diff_reads_the_copies_the_index_names(tmp_path):
    conf, _ = _two_snapshots(tmp_path, 'a: 1\n', 'a: 2\n')
    r = _cli('--config-dir', str(conf), 'diff', '1', '2')
    assert r.returncode == 0, r.stderr
    assert '- a: 1' in r.stdout and '+ a: 2' in r.stdout


@pytest.mark.parametrize('lang, said', [
    pytest.param('en', "snapshot #2's copy is not there", id='en'),
    pytest.param('zh', '快照 #2 的副本不在', id='zh'),
])
def test_diff_refuses_a_copy_the_index_lists_but_is_not_there(tmp_path, lang, said):
    """Owner ruling 2026-12-11 (#4694): rc 2 — before, rc 0 with that file's
    change left out and nothing said. Refused before anything is printed."""
    conf, hdir = _two_snapshots(tmp_path, 'a: 1\n', 'a: 2\n')
    (hdir / 'snap-2' / 't1.yaml').unlink()
    r = _cli('--config-dir', str(conf), 'diff', '1', '2', lang=lang)
    assert r.returncode == EXIT_CALLER_ERROR, (r.stdout, r.stderr)
    assert f"--config-dir {hdir / 'snap-2' / 't1.yaml'}" in r.stderr
    assert said in r.stderr, r.stderr
    # `snapshot` skips when conf.d has not changed: a new one is no remedy
    # (#4694 review); what is there to compare, `log` lists.
    assert '`log`' in r.stderr and 'snapshot`' not in r.stderr, r.stderr
    assert r.stdout == ''


def test_a_hash_with_a_line_break_is_said_on_one_line(tmp_path):
    """The index's hash goes into the diagnostic through safe_label
    (#4694 review): an index someone wrote cannot add lines to it."""
    conf, hdir = _two_snapshots(tmp_path, 'a: 1\n', 'a: 2\n')
    idx = hdir / 'history.json'
    history = json.loads(idx.read_text(encoding='utf-8'))
    history[0]['files'][0]['hash'] = 'h\nFORGED: line'
    idx.write_text(json.dumps(history), encoding='utf-8')
    r = _cli('--config-dir', str(conf), 'diff', '1', '2')
    assert r.returncode == EXIT_CALLER_ERROR, (r.stdout, r.stderr)
    assert "does not match the index's hash" in r.stderr, r.stderr
    assert not any(line.startswith('FORGED') for line in r.stderr.splitlines()), r.stderr


@pytest.mark.skipif(os.name == 'nt', reason="`:` is no name's character on Windows")
def test_a_colon_is_a_names_character_on_posix():
    assert ch._flat_name('a:b.yaml')


@pytest.mark.skipif(os.name != 'nt', reason='a drive is a Windows path part')
def test_a_name_with_a_drive_is_refused_on_windows():
    """`snap-N` / `C:x.yaml` is `C:x.yaml`, off the snapshot (#4694 review)."""
    assert not ch._flat_name('C:x.yaml')


def test_diff_refuses_a_copy_whose_content_is_not_the_indexs(tmp_path):
    conf, hdir = _two_snapshots(tmp_path, 'a: 1\n', 'a: 2\n')
    (hdir / 'snap-1' / 't1.yaml').write_text('a: 9\n', encoding='utf-8')
    r = _cli('--config-dir', str(conf), 'diff', '1', '2')
    assert r.returncode == EXIT_CALLER_ERROR, (r.stdout, r.stderr)
    assert f"--config-dir {hdir / 'snap-1' / 't1.yaml'}" in r.stderr
    assert "does not match the index's hash" in r.stderr, r.stderr
    assert r.stdout == ''


def test_diff_refuses_a_copy_that_is_not_utf8(tmp_path):
    conf, hdir = _two_snapshots(tmp_path, 'a: 1\n', 'a: 2\n')
    (hdir / 'snap-2' / 't1.yaml').write_bytes(b'a: \xff\n')
    r = _cli('--config-dir', str(conf), 'diff', '1', '2')
    assert r.returncode == EXIT_CALLER_ERROR, (r.stdout, r.stderr)
    assert f"--config-dir {hdir / 'snap-2' / 't1.yaml'}" in r.stderr
    assert 'Traceback' not in r.stderr


@pytest.mark.usefixtures("da_guard_env")
def test_a_bom_and_crlf_tree_snapshots_and_diffs(tmp_path):
    """What `snapshot` writes is read back: a copy keeps its BOM and CRLF,
    and its hash is the index's (#4694 review: nothing pinned this)."""
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    shard = confd / 't1.yaml'
    shard.write_bytes(b'\xef\xbb\xbftenants:\r\n  t1:\r\n    cpu: "1"\r\n')
    assert _cli('--config-dir', str(confd), 'snapshot').returncode == 0
    shard.write_bytes(b'\xef\xbb\xbftenants:\r\n  t1:\r\n    cpu: "2"\r\n')
    assert _cli('--config-dir', str(confd), 'snapshot').returncode == 0
    r = _cli('--config-dir', str(confd), 'diff', '1', '2')
    assert r.returncode == 0, r.stderr
    assert '-     cpu: "1"' in r.stdout and '+     cpu: "2"' in r.stdout, r.stdout


@pytest.mark.skipif(os.sep == '\\', reason='a backslash is a separator on Windows')
@pytest.mark.usefixtures("da_guard_env")
def test_a_name_with_a_backslash_is_one_name_on_posix(tmp_path):
    """On POSIX `a\\b.yaml` is one file; `snapshot` records it, so reading
    the history back takes it (#4694 review: it was refused, and every later
    run with it)."""
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    (confd / 'a\\b.yaml').write_text('tenants:\n  t1:\n    cpu: "1"\n', encoding='utf-8')
    assert _cli('--config-dir', str(confd), 'snapshot').returncode == 0
    for argv in (('log',), ('show', '1'), ('snapshot',)):
        r = _cli('--config-dir', str(confd), *argv)
        assert r.returncode == 0, (argv, r.stderr)


def test_a_copy_an_older_snapshot_wrote_with_crlf_is_the_indexs(tmp_path):
    """Before #1363 the hash was of `read_text` (LF) and the copy went out
    through `write_text`, CRLF on Windows: `diff` reads it as it did then."""
    conf, hdir = _two_snapshots(tmp_path, 'a: 1\nb: 1\n', 'a: 2\nb: 1\n')
    for n in (1, 2):
        copy = hdir / f'snap-{n}' / 't1.yaml'
        copy.write_bytes(copy.read_bytes().replace(b'\n', b'\r\n'))
    r = _cli('--config-dir', str(conf), 'diff', '1', '2')
    assert r.returncode == 0, r.stderr
    assert '- a: 1' in r.stdout and '+ a: 2' in r.stdout, r.stdout



# ── 重構 W2：size 是檔案的位元組數，不是字元數 ───────────────────────
@pytest.mark.usefixtures("da_guard_env")
def test_size_is_the_files_bytes_not_its_characters(tmp_path):
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    body = 'tenants:\n  t1:\n    note: "é漢"\n'
    (confd / 't1.yaml').write_text(body, encoding='utf-8')
    [f] = ch._scan_config_dir(str(confd))
    assert f['size'] == len(body.encode('utf-8')) != len(body), f


class TestHierarchicalConfD:
    """ADR-016 allows a conf.d in sub-directories and the exporter reads the
    whole tree. A snapshot holds every file, named by its path relative to
    --config-dir; its copy in `snap-N/` is kept at that same path, so a
    top-level file keeps the place every snapshot before gave it. Before, only the top level was kept: a change
    below the root was "No changes detected, snapshot skipped"."""

    @staticmethod
    def _tree(conf, files):
        for rel, text in files.items():
            p = conf / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding='utf-8')

    def test_a_change_below_the_root_is_a_snapshot(self, tmp_path):
        conf = tmp_path / 'conf.d'
        self._tree(conf, {'t0.yaml': 'tenants: {t0: {v: 1}}\n',
                          'eu/t.yaml': 'tenants: {e: {v: 1}}\n',
                          'us/t.yaml': 'tenants: {u: {v: 1}}\n'})
        assert _cli('--config-dir', str(conf), 'snapshot').returncode == 0
        self._tree(conf, {'us/t.yaml': 'tenants: {u: {v: 2}}\n'})
        r = _cli('--config-dir', str(conf), 'snapshot')
        assert r.returncode == 0 and '[~] us/t.yaml' in r.stdout, r.stdout + r.stderr

        hdir = tmp_path / '.da-history'
        index = json.loads((hdir / 'history.json').read_text(encoding='utf-8'))
        assert [f['name'] for f in index[1]['files']] == ['eu/t.yaml', 't0.yaml', 'us/t.yaml']
        assert sorted(p.relative_to(hdir / 'snap-2').as_posix()
                      for p in (hdir / 'snap-2').rglob('*') if p.is_file()) == [
            'eu/t.yaml', 't0.yaml', 'us/t.yaml']
        r = _cli('--config-dir', str(conf), 'diff', '1', '2')
        assert r.returncode == 0, r.stderr
        assert '[~] us/t.yaml' in r.stdout and '+ tenants: {u: {v: 2}}' in r.stdout, r.stdout
        assert 'eu/t.yaml' not in r.stdout and 't0.yaml' not in r.stdout, r.stdout

    def test_a_flat_snapshot_taken_before_is_read_and_diffed(self, tmp_path):
        """The index and copies a snapshot wrote before: top-level names, the
        copy under the name itself. `diff` reads it beside a new one."""
        old = 'tenants: {t0: {v: 1}}\n'
        conf, hdir = _history_of(tmp_path, json.dumps(
            [_entry(1, [('t0.yaml', ch._sha256(old))])]).encode())
        (hdir / 'snap-1').mkdir()
        (hdir / 'snap-1' / 't0.yaml').write_text(old, encoding='utf-8')
        self._tree(conf, {'t0.yaml': 'tenants: {t0: {v: 2}}\n',
                          'eu/t.yaml': 'tenants: {e: {v: 1}}\n'})
        assert _cli('--config-dir', str(conf), 'snapshot').returncode == 0
        r = _cli('--config-dir', str(conf), 'diff', '1', '2')
        assert r.returncode == 0, r.stderr
        assert '[+] eu/t.yaml' in r.stdout and '[~] t0.yaml' in r.stdout, r.stdout
        assert '- tenants: {t0: {v: 1}}' in r.stdout, r.stdout

    def test_names_holding_dots_are_kept_apart(self, tmp_path):
        """A `/` written `..` would have made these one copy (#4726 review):
        a top-level `eu..t.yaml` beside `eu/t.yaml`, and `a..b/c.yaml`
        beside `a/b..c.yaml`. Kept at their own paths, each is its own."""
        conf = tmp_path / 'conf.d'
        files = {'eu..t.yaml': 'tenants: {a: {v: 1}}\n',
                 'eu/t.yaml': 'tenants: {b: {v: 1}}\n',
                 'a..b/c.yaml': 'tenants: {c: {v: 1}}\n',
                 'a/b..c.yaml': 'tenants: {d: {v: 1}}\n'}
        self._tree(conf, files)
        r = _cli('--config-dir', str(conf), 'snapshot')
        assert r.returncode == 0, r.stdout + r.stderr
        self._tree(conf, {'eu/t.yaml': 'tenants: {b: {v: 2}}\n',
                          'a/b..c.yaml': 'tenants: {d: {v: 2}}\n'})
        assert _cli('--config-dir', str(conf), 'snapshot').returncode == 0
        r = _cli('--config-dir', str(conf), 'diff', '1', '2')
        assert r.returncode == 0, r.stderr
        assert '[~] eu/t.yaml' in r.stdout and '[~] a/b..c.yaml' in r.stdout, r.stdout
        assert 'eu..t.yaml' not in r.stdout and 'a..b/c.yaml' not in r.stdout, r.stdout
        r = _cli('--config-dir', str(conf), 'show', '1')
        assert r.returncode == 0, r.stderr

    @pytest.mark.parametrize('left, named', [
        pytest.param({'eu/old.yaml': 'x: 1\n'}, 'old.yaml', id='file-in-a-written-directory'),
        pytest.param({'us/': None}, 'us', id='empty-directory-not-written'),
    ])
    def test_a_leftover_beside_the_copies_directories_is_refused(self, tmp_path, left, named):
        """#4072 with copies in sub-directories (#4726 review): the
        directories this snapshot writes into are its own, but what else is
        in them, or a directory it does not write, is a failed run's leftover."""
        conf = tmp_path / 'conf.d'
        self._tree(conf, {'eu/t.yaml': 'tenants: {e: {v: 1}}\n'})
        snap = tmp_path / '.da-history' / 'snap-1'
        for rel, text in left.items():
            target = snap / rel
            if text is None:
                target.mkdir(parents=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding='utf-8')
        r = _cli('--config-dir', str(conf), 'snapshot')
        assert r.returncode == EXIT_CALLER_ERROR, r.stdout + r.stderr
        assert named in r.stderr and 'Traceback' not in r.stderr, r.stderr
        assert not (tmp_path / '.da-history' / 'history.json').exists()
        assert not (snap / 'eu' / 't.yaml').exists()

    def test_a_directory_left_by_a_failed_run_is_written_into(self, tmp_path):
        """The directory a copy goes in, left empty by a failed run, is one
        this snapshot writes: not a leftover."""
        conf = tmp_path / 'conf.d'
        self._tree(conf, {'eu/t.yaml': 'tenants: {e: {v: 1}}\n'})
        (tmp_path / '.da-history' / 'snap-1' / 'eu').mkdir(parents=True)
        r = _cli('--config-dir', str(conf), 'snapshot')
        assert r.returncode == 0, r.stdout + r.stderr
        assert (tmp_path / '.da-history' / 'snap-1' / 'eu' / 't.yaml').is_file()

    def test_a_deep_tree_of_long_names_is_snapshotted(self, tmp_path):
        """Each part of a copy's path is the tree's own name: no copy name
        is longer than a name the tree already holds (#4726 review — two
        130-byte directories joined into one name passed the 255-byte
        limit, errno 36)."""
        conf = tmp_path / 'conf.d'
        deep = f"{'d' * 130}/{'e' * 130}/tenant.yaml"
        self._tree(conf, {deep: 'tenants: {t: {v: 1}}\n'})
        r = _cli('--config-dir', str(conf), 'snapshot')
        assert r.returncode == 0, r.stdout + r.stderr
        assert (tmp_path / '.da-history' / 'snap-1' / deep).is_file()
        r = _cli('--config-dir', str(conf), 'show', '1')
        assert r.returncode == 0, r.stderr
