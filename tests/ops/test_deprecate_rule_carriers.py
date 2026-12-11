"""
tests/ops/test_deprecate_rule_carriers.py — deprecate_rule writes EVERY
defaults carrier and says 下架完成 only when the key is really gone
(#1609, #1787).

`ThresholdConfig.Defaults` is `map[string]float64`: a string under a root
`defaults:` makes `parsePartialConfig` reject the whole carrier, so 下架
removes the metric's keys, the completion claim is pinned at KEY level, and a
carrier health check mirrors the exporter's decoder. Go/Python links:
`tests/golden/fixtures/deprecate-rule/before.yaml` →
`tests/golden/fixtures/deprecate-rule/after.yaml` (one carrier before and
after the tool; not named `_defaults.yaml` so the reachability lint does not
count it as a shipped conf.d artifact) and
`tests/golden/fixtures/defaults-carrier-oracle.json` (health-check truth
table, Go side is the judge).

Driven through `subprocess` because the contract under test is the
operator-visible report (stdout + rc), not a return value.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import deprecate_rule  # noqa: E402
from _go_refusal import assert_refused, go_refused  # noqa: E402  (#3206)
from _platform_fs import symlink_or_skip  # noqa: E402

TOOL = Path(deprecate_rule.__file__).resolve()
GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "fixtures"


@pytest.fixture(autouse=True)
def _with_da_guard(da_guard_env):
    """#1822: the tool asks the exporter (`da-guard key-refs`) before it
    writes; every contract here is pinned on that path, the one a real run
    takes. Without da-guard CI would only ever measure the 未體檢 path, which
    tests/ops/test_deprecate_rule_exporter_precheck.py covers on its own."""
    return da_guard_env


def _write(root: Path, name: str, body: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(body, encoding="utf-8")


def _ticket_fixture(root: Path) -> Path:
    """The fixture from #1609: two spellings, deliberately different values."""
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_defaults.yml", "defaults:\n  cpu_usage: 90\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: 85\n")
    return root


def _run_metrics(config_dir: Path, metrics: list[str],
                 *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *metrics, "--config-dir",
         str(config_dir), *extra],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def _run(config_dir: Path, *extra: str) -> subprocess.CompletedProcess:
    return _run_metrics(config_dir, ["cpu_usage"], *extra)


def _assert_refused_unchanged(root: Path, paths: list[str], *extra: str,
                              metrics: "list[str] | None" = None,
                              ) -> subprocess.CompletedProcess:
    """The run is the shared refusal (#3206): Go names exactly *paths* on
    *root*, the tool names each, exit 2, and no byte of the tree changed."""
    assert go_refused(root) == sorted(paths), go_refused(root)
    before = _tree_bytes(root)
    r = _run_metrics(root, metrics or ["cpu_usage"], *extra)
    assert_refused(r.returncode, r.stderr, paths)
    assert "下架完成" not in r.stdout and "下架未完成" not in r.stdout, r.stdout
    assert _tree_bytes(root) == before, "a refused run wrote to the tree"
    return r


def _step1_lines(stdout: str) -> list[str]:
    return [ln.strip() for ln in stdout.splitlines()
            if ln.strip().startswith("Step 1:")]


def _tail(stdout: str) -> str:
    assert "下架未完成" in stdout, stdout
    return stdout.split("下架未完成", 1)[1]


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


# ===================================================================
# #1609 — every carrier, and the claim only when found == changed
# ===================================================================


def test_execute_writes_the_read_carrier_and_names_the_unread_one(tmp_path):
    """(a) The ticket fixture: the key is gone from the carrier the exporter
    reads (`_defaults.yaml`); the `_defaults.yml` beside it no reader reads,
    so ADR-036 §2 (#2906) forbids writing it — it still holding the key is a
    named residue, rc 1 (it would come back the day `_defaults.yaml` goes)."""
    root = _ticket_fixture(tmp_path / "conf.d")
    yml_before = (root / "_defaults.yml").read_bytes()

    r = _run(root, "--execute")

    assert r.returncode == 1, r.stdout + r.stderr
    assert _step1_lines(r.stdout) == ["Step 1: _defaults.yaml",
                                      "Step 1: _defaults.yml"], r.stdout
    text = (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in text and "disable" not in text, text
    assert (root / "_defaults.yml").read_bytes() == yml_before
    tail = _tail(r.stdout)
    assert "_defaults.yml" in tail and "沒有任何讀取端讀它" in tail, tail
    alpha = (root / "alpha.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in alpha, alpha


def test_execute_with_one_carrier_is_complete(tmp_path):
    """(a') The same tree without the unread spelling: everything goes, rc 0."""
    root = _ticket_fixture(tmp_path / "conf.d")
    (root / "_defaults.yml").unlink()

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架完成" in r.stdout and "下架未完成" not in r.stdout
    assert "cpu_usage" not in (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in (root / "alpha.yaml").read_text(encoding="utf-8")


def test_preview_names_both_carriers_and_writes_nothing(tmp_path):
    """(b) Preview mode names every carrier it WOULD write, rc 0, no writes."""
    root = _ticket_fixture(tmp_path / "conf.d")
    before = _tree_bytes(root)

    r = _run(root)

    # The unread `_defaults.yml` holding the key is a residue in preview too.
    assert r.returncode == 1, r.stdout + r.stderr
    assert _step1_lines(r.stdout) == ["Step 1: _defaults.yaml",
                                      "Step 1: _defaults.yml"], r.stdout
    assert "_defaults.yml" in _tail(r.stdout)
    assert _tree_bytes(root) == before, "preview mode wrote to the tree"


def test_an_unreadable_carrier_degrades_the_whole_run_to_preview(tmp_path):
    """(c) One root `_` file the exporter decodes and cannot read → the run
    is refused (#3206): writes NOTHING, names it once, rc 2.

    ⚠️ The unreadable shape is a broken YAML document, not mode bits: the
    suite runs as root, where `chmod` denies nothing. (A `_defaults.yml` no
    reader reads, beside `_defaults.yaml`, is not decoded by the exporter.)
    """
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_shared.yaml", "defaults: [\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: 85\n")
    r = _assert_refused_unchanged(root, ["_shared.yaml"], "--execute")
    assert r.stderr.count("_shared.yaml") == 1, r.stderr   # 同一檔只列一次


def test_single_carrier_control_keeps_todays_shape(tmp_path):
    """(d) One `_defaults.yaml` → one Step 1 line, 下架完成, rc 0."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: 85\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert _step1_lines(r.stdout) == ["Step 1: _defaults.yaml"], r.stdout
    assert "下架完成" in r.stdout
    assert "下架未完成" not in r.stdout
    text = (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in text, text
    assert "已移除 cpu_usage（原值: 80）" in r.stdout, r.stdout


def test_no_carrier_control_names_the_canonical_path_and_is_incomplete(
        tmp_path):
    """(e) No defaults carrier at all → Step 1 names `_defaults.yaml`,
    reports 不存在, and the run is incomplete (rc 1)."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: 85\n")

    r = _run(root, "--execute")

    assert _step1_lines(r.stdout) == ["Step 1: _defaults.yaml"], r.stdout
    assert "_defaults.yaml 不存在" in r.stdout, r.stdout
    assert r.returncode == 1, r.stdout + r.stderr
    assert "下架未完成" in r.stdout, r.stdout
    assert "下架完成！" not in r.stdout, r.stdout
    # Step 2 still ran: the tenant override was removed.
    alpha = (root / "alpha.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in alpha, alpha


def test_defaults_carriers_returns_exact_names_only_sorted(tmp_path):
    """(f) Exact-name carriers in any casing; prefix cousins, tenants and
    directories are not carriers."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults: {}\n")
    _write(root, "_DEFAULTS.YML", "defaults: {}\n")
    _write(root, "_defaults-multidb.yaml", "defaults: {}\n")
    _write(root, "alpha.yaml", "tenants: {}\n")
    (root / "sub").mkdir()
    _write(root / "sub", "_defaults.yml", "defaults: {}\n")

    got = deprecate_rule.defaults_carriers(root)

    assert got == [root / "_DEFAULTS.YML", root / "_defaults.yaml"], got


def test_non_carrier_files_with_a_defaults_block_follow_the_exporter_rule(
        tmp_path):
    """A tenant file's `defaults:` is dropped by the exporter → named, not
    counted; since #1676 a `_`-prefixed non-carrier's block is dropped too
    (the exporter WARNs and strips it) → named, not counted, rc 0."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml",
           "defaults:\n  cpu_usage: 70\ntenants:\n  alpha:\n    cpu_usage: 85\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架完成" in r.stdout
    assert "alpha.yaml 的 defaults 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "未寫入" not in r.stdout, r.stdout

    root2 = tmp_path / "conf.d2"
    root2.mkdir()
    _write(root2, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root2, "_defaults-multidb.yaml", "defaults:\n  cpu_usage: 60\n")

    r = _run(root2, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "_defaults-multidb.yaml 的 defaults 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "未寫入" not in r.stdout, r.stdout
    assert "cpu_usage" not in (
        root2 / "_defaults.yaml").read_text(encoding="utf-8")


def test_a_tenant_file_hit_names_the_block_the_exporter_drops(tmp_path):
    """The warning names the block that was hit — `optional_overrides`, not a
    `defaults` block the file does not have."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", "optional_overrides:\n- cpu_usage\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "alpha.yaml 的 optional_overrides 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "alpha.yaml 的 defaults 區塊" not in r.stdout, r.stdout


def test_a_carrier_whose_defaults_key_is_null_does_not_traceback(tmp_path):
    """`defaults:` with no value is an empty block: named no-op, bytes kept."""
    root = tmp_path / "conf.d"
    root.mkdir()
    body = "# header\ndefaults:\n"
    _write(root, "_defaults.yaml", body)

    r = _run(root, "--execute")

    assert "Traceback" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stdout + r.stderr
    assert "_defaults.yaml 沒有 cpu_usage 相關 key，略過" in r.stdout, r.stdout
    assert (root / "_defaults.yaml").read_text(encoding="utf-8") == body


def test_a_carrier_whose_defaults_is_not_a_mapping_is_refused_unchanged(tmp_path):
    """`defaults:` as a list is a broken file the exporter cannot decode
    either: the run is refused (#3206), the file named, rc 2, bytes
    untouched — preview too."""
    root = tmp_path / "conf.d"
    root.mkdir()
    body = "# hdr\ndefaults:\n  - cpu_usage\n  - mem\n"
    _write(root, "_defaults.yaml", body)

    for mode in ((), ("--execute",)):
        _assert_refused_unchanged(root, ["_defaults.yaml"], *mode)

# ===================================================================
# #1787 — 下架＝刪 key。以下釘的是「刪掉了什麼」與「沒有新增什麼」。
# ===================================================================


def test_a_carrier_holding_only_the_critical_variant_loses_it_and_gains_nothing(
        tmp_path):
    """只有 `cpu_usage_critical` 的載體：該 key 被刪，且**沒有**新增 base key。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  cpu_usage_critical: 95\n  mem_usage: 90\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "已移除 cpu_usage_critical（原值: 95）" in r.stdout, r.stdout
    data = yaml.safe_load((root / "_defaults.yaml").read_text(encoding="utf-8"))
    assert "cpu_usage_critical" not in data["defaults"], data
    assert "cpu_usage" not in data["defaults"], data
    assert data["defaults"] == {"mem_usage": 90}, data


def test_a_root_without_the_metric_is_a_named_noop_byte_for_byte(tmp_path):
    """root 本來就沒有這個 metric ⇒ 具名回報，且這條 no-op 路徑位元組不變。

    ⛔ 射程只到 no-op 路徑：真的有 key 要刪時寫回是 header 註解之外的整份
    `safe_dump`——其餘註解消失、YAML 1.1 拼法的純量改型。
    """
    root = tmp_path / "conf.d"
    root.mkdir()
    body = ("# platform defaults\n"
            "defaults:\n"
            "  mem_usage: 90\n"
            "state_filters:\n"
            "  container_crashloop:\n"
            "    reasons: [\"CrashLoopBackOff\"]\n"
            "    severity: \"critical\"\n")
    _write(root, "_defaults.yaml", body)
    before = (root / "_defaults.yaml").read_bytes()

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "_defaults.yaml 沒有 cpu_usage 相關 key，略過" in r.stdout, r.stdout
    assert (root / "_defaults.yaml").read_bytes() == before, (
        "a carrier with nothing to do was rewritten")


def test_the_tool_output_is_the_golden_after_file(tmp_path):
    """`deprecate-rule/before.yaml` as `_defaults.yaml` → tool → bytes equal
    `deprecate-rule/after.yaml`.

    The Go side (`config_deprecation_terminal_shape_test.go`) loads the same
    `after.yaml` through the exporter's loader — that is the byte-level link
    between what the tool writes and what the exporter reads.
    """
    root = tmp_path / "conf.d"
    root.mkdir()
    shutil.copy(GOLDEN / "deprecate-rule" / "before.yaml", root / "_defaults.yaml")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    want = (GOLDEN / "deprecate-rule" / "after.yaml").read_bytes()
    assert (root / "_defaults.yaml").read_bytes() == want, (
        (root / "_defaults.yaml").read_text(encoding="utf-8"))


def test_a_key_left_in_a_subdirectory_withholds_the_claim_until_that_subtree_is_run(
        tmp_path):
    """本工具不遞迴寫入，但完成度重掃往下看：子目錄裡的殘留具名、rc 1，並指出
    要對哪個子樹跑 `--subtree`；跑過之後 root 再跑就是 rc 0。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  mem_usage: 90\n")
    sub = root / "finance"
    sub.mkdir()
    _write(sub, "_defaults.yaml", "defaults:\n  cpu_usage: 60\n")

    r = _run(root, "--execute")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "cpu_usage" not in (root / "_defaults.yaml").read_text(encoding="utf-8")
    tail = _tail(r.stdout)
    assert "finance/_defaults.yaml" in tail, tail
    assert f"--config-dir {sub.parent} --subtree {sub.name}`" in tail, tail
    assert "cpu_usage: 60" in (sub / "_defaults.yaml").read_text(encoding="utf-8")

    r2 = _run(sub.parent, "--subtree", sub.name, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    sub_text = (sub / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in sub_text, sub_text
    assert "disable" not in sub_text, sub_text

    r3 = _run(root, "--execute")
    assert r3.returncode == 0, r3.stdout + r3.stderr
    assert "下架完成" in r3.stdout, r3.stdout


def test_a_nested_tenant_files_platform_block_is_a_warning_not_a_residue(tmp_path):
    """子目錄裡租戶檔的 `defaults:` 區塊 exporter 依 basename 丟棄：只警告、
    rc 0。成對反例：同一個區塊放在子樹自有 `_defaults.yaml` 才是殘留。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  mem_usage: 90\n")
    (root / "finance").mkdir()
    _write(root / "finance", "t1.yaml",
           "defaults:\n  cpu_usage: 70\ntenants:\n  t1: {}\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "finance/t1.yaml 的 defaults 區塊 exporter 不讀" in r.stdout, r.stdout

    _write(root / "finance", "_defaults.yaml", "defaults:\n  cpu_usage: 70\n")
    r2 = _run(root, "--execute")
    assert r2.returncode == 1, r2.stdout + r2.stderr
    assert "finance/_defaults.yaml" in _tail(r2.stdout), r2.stdout


def test_a_subtree_without_its_own_carrier_follows_the_guidance_to_green(tmp_path):
    """子目錄租戶檔的 `tenants:` 殘留：root 指引對該子樹跑 `--subtree`；
    那一跑沒有載體不算失敗（跳過 Step 1）、刪掉租戶 key、rc 0；root 再跑 rc 0。
    成對反例：root 這一層（不給 `--subtree`） 下沒有載體仍是 rc 1。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    sub = root / "finance"
    sub.mkdir()
    _write(sub, "t1.yaml", "tenants:\n  t1:\n    cpu_usage: '70'\n")

    r = _run(root, "--execute")
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"--config-dir {sub.parent} --subtree {sub.name}`" in _tail(r.stdout), r.stdout

    r2 = _run(sub.parent, "--subtree", sub.name, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "此子樹沒有自己的載體，跳過" in r2.stdout, r2.stdout
    assert "不存在" not in r2.stdout, r2.stdout
    assert "cpu_usage" not in (sub / "t1.yaml").read_text(encoding="utf-8")

    r3 = _run(root, "--execute")
    assert r3.returncode == 0, r3.stdout + r3.stderr

    r4 = _run(sub, "--execute")
    assert r4.returncode == 1, r4.stdout + r4.stderr
    assert "_defaults.yaml 不存在" in r4.stdout, r4.stdout


def test_a_nested_underscore_file_other_than_defaults_is_not_read_by_the_exporter(
        tmp_path):
    """子目錄裡 `_defaults` 以外的 `_` 檔 exporter 完全不讀（isNestedPlatformFile）：
    只警告「不讀」、rc 0。成對反例：同一內容改名 `_defaults.yaml` 就是子樹殘留
    rc 1。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    (root / "finance").mkdir()
    _write(root / "finance", "_shared.yaml", "defaults:\n  cpu_usage: 60\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "finance/_shared.yaml 的 defaults 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "併進全域" not in r.stdout, r.stdout

    (root / "finance" / "_shared.yaml").rename(root / "finance" / "_defaults.yaml")
    r2 = _run(root, "--execute")
    assert r2.returncode == 1, r2.stdout + r2.stderr
    assert "finance/_defaults.yaml" in _tail(r2.stdout), r2.stdout


def test_a_reference_the_writer_cannot_clear_blocks_the_completion_claim(
        tmp_path):
    """`_shared.yaml` 的 `tenants:` 區塊：掃描看得見、Step 2 依設計不寫 ⇒ rc 1、
    具名「請手動移除」，不是「重掃仍有引用」；載體那一半仍然被清掉。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_shared.yaml", "tenants:\n  shared:\n    cpu_usage: \"70\"\n")

    r = _run(root, "--execute")

    assert r.returncode == 1, r.stdout + r.stderr
    assert "下架完成！" not in r.stdout, r.stdout
    tail = _tail(r.stdout)
    assert "_shared.yaml" in tail, tail
    assert "tenants.shared" in tail and "cpu_usage" in tail, tail
    assert "本工具依設計不寫任何 `_` 前綴檔的 `tenants:` 區塊，請手動移除" in tail, tail
    assert "重掃仍有引用" not in tail, tail
    assert "cpu_usage" not in (root / "_defaults.yaml").read_text(encoding="utf-8")


def test_a_profile_holding_the_key_is_out_of_reach_in_both_modes(tmp_path):
    """`_profiles.yaml` 的 `profiles:` 平面：掃描列出、兩種模式都判「射程外」rc 1。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_profiles.yaml", "profiles:\n  p1:\n    cpu_usage: '70'\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    _profile: p1\n")
    before = _tree_bytes(root)

    preview = _run(root)
    assert preview.returncode == 1, preview.stdout + preview.stderr
    assert "[profiles.p1] cpu_usage" in preview.stdout, preview.stdout
    tail = _tail(preview.stdout)
    assert "_profiles.yaml" in tail and "`profiles:` 區塊本工具射程外" in tail, tail
    assert _tree_bytes(root) == before

    executed = _run(root, "--execute")
    assert executed.returncode == 1, executed.stdout + executed.stderr
    assert _tail(executed.stdout) == tail, executed.stdout
    assert "cpu_usage" not in (root / "_defaults.yaml").read_text(encoding="utf-8")


def test_an_unreadable_tenant_file_refuses_the_run_and_is_named_once(tmp_path):
    """讀不了的租戶檔不是 rc 0：它是 da-guard 驗證點名的路徑，整次執行在寫入前被拒
    （#3206），具名一次、rc 2；載體那一半也不寫——修好那個檔再跑。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", "cpu_usage: [\n")

    r = _assert_refused_unchanged(root, ["alpha.yaml"], "--execute")
    assert r.stderr.count("ERROR: alpha.yaml:") == 1, r.stderr

def test_odd_tenant_file_shapes_do_not_traceback(tmp_path):
    """`tenants:` 為空值的檔是空的；頂層是 list 的檔是 Go 點名的路徑（#3206）。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", "tenants:\n")

    r = _run(root, "--execute")
    assert "Traceback" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stdout + r.stderr

    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "beta.yaml", "- alpha\n")
    _assert_refused_unchanged(root, ["beta.yaml"], "--execute")

# ===================================================================
# #1787 契約鏡射：exporter 讀得下去嗎（真值表在 golden fixture）
# ===================================================================

_ORACLE = json.loads((GOLDEN / "defaults-carrier-oracle.json").read_text(
    encoding="utf-8"))["cases"]
_ORACLE_BY_NAME = {c["name"]: c for c in _ORACLE}
assert len(_ORACLE_BY_NAME) == len(_ORACLE), "duplicate case name in the oracle"


#: ADR-036 §2 (#2906): the verdict reads parse-tree's nodes. These rows are
#: outside its closed list (a duplicate key anywhere, a second document, a tag
#: it does not read, a tag yaml.v3's decode refuses, a plain `<<` value):
#: parse-tree cannot read the file, so the tool refuses the carrier WHOLE, with
#: the key unnamed. Since ADR-036 step 6 (#3206) the exporter drops each of
#: these files whole too (the oracle's `dropped`); the rows where the oracle
#: still names a key are the ones the exporter's own decode refuses at that
#: key. Pinned as a set, so a row that leaves or joins it is a decision, not
#: drift.
_CLOSED_LIST_ROWS = {
    "dup-in-custom-alerts-recipe", "dup-in-unknown-section", "merge-token-as-value",
    "multi-document", "tagged-binary", "tagged-custom", "tagged-float-on-word",
    "tagged-int-on-float", "tagged-null-on-int",
}


@pytest.mark.parametrize("case_name", sorted(_ORACLE_BY_NAME))
def test_carrier_health_matches_the_exporter(case_name):
    """產線的 `exporter_verdicts`（parse-tree 節點的型別判定）對每一格給出 Go
    `TestDefaultsCarrierOracle` 量到的判定：accepted ⇒ 無項；dropped ⇒ 恰一個
    UNPARSEABLE（結構性的 key 為 None）；absent ⇒ 恰一個 NULL_NOT_DECLARED。帶
    `python` 覆寫欄位的格，與 parse-tree 封閉清單以外的格（`_CLOSED_LIST_ROWS`），
    是刻意的 fail-closed（本工具整檔擋），以它為準。`carrier_health` 在這一層
    之上再加 PyYAML（產生寫回文字）讀不讀得了。"""
    case = _ORACLE_BY_NAME[case_name]
    got = deprecate_rule.exporter_verdicts(case["doc"].encode("utf-8"))
    want, key = case["exporter"], case["key"]
    if "python" in case:
        assert case["python"] == "unparseable", case
        want, key = "dropped", None
    if case_name in _CLOSED_LIST_ROWS:
        assert len(got) == 1 and got[0][0] is None, f"{case_name}: {got}"
        assert got[0][2] == deprecate_rule.UNPARSEABLE, f"{case_name}: {got}"
        assert got[0][1].split("：", 1)[0] in (
            "duplicate_key", "multiple_documents", "tag_not_allowed",
            "decode_error"), f"{case_name}: {got}"
        return
    if want == "accepted":
        assert got == [], f"{case_name}: {case['doc']!r} → {got}"
        return
    assert len(got) == 1, f"{case_name}: {case['doc']!r} → {got}"
    got_key, _raw, kind = got[0]
    assert got_key == key, f"{case_name}: {got}"
    assert kind == (deprecate_rule.UNPARSEABLE if want == "dropped"
                    else deprecate_rule.NULL_NOT_DECLARED), f"{case_name}: {got}"


def test_every_closed_list_row_exists():
    assert _CLOSED_LIST_ROWS <= set(_ORACLE_BY_NAME)


def test_carrier_health_invalid_utf8_bytes():
    """非 UTF-8 位元組進不了 JSON 表：與 Go 側同名的一格，整檔 UNPARSEABLE。"""
    got = deprecate_rule.carrier_health(b"defaults:\n  k: 80\n  neighbour: \xe9\n")
    assert len(got) == 1, got
    assert got[0][0] is None and got[0][2] == deprecate_rule.UNPARSEABLE, got


def test_the_written_root_defaults_still_decodes_as_map_string_float64(tmp_path):
    """執行後 root `_defaults.yaml` 餵產線的 `carrier_health` → 無項，並附一支
    合成負向控制（mapping 值餵同一支 → 紅；#3250 起 `disable` 這類純量只拒收那個
    key、載體照樣載入，不再是負向控制）。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  cpu_usage: 80\n  cpu_usage_critical: 95\n"
           "  mem_usage: 90\n  disk_usage: 85\n")

    r = _run(root, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr

    written = (root / "_defaults.yaml").read_bytes()
    assert deprecate_rule.carrier_health(written) == [], written
    assert yaml.safe_load(written)["defaults"] == {"mem_usage": 90,
                                                   "disk_usage": 85}, written

    dropped = (b"defaults:\n  cpu_usage: {default: 80}\n"
               b"  cpu_usage_critical: 95\n  mem_usage: 90\n"
               b"  disk_usage: 85\n")
    assert deprecate_rule.carrier_health(dropped) == [
        ("cpu_usage", "<mapping>", deprecate_rule.UNPARSEABLE)], (
        "the same checker must call a dropped carrier out")


# ===================================================================
# 述詞與批次
# ===================================================================


def test_a_neighbouring_metric_sharing_the_prefix_is_not_this_metrics_key(
        tmp_path):
    """`container_cpu` 的下架不能被 `container_cpu_throttle_critical` 卡住，
    也不得刪它——那是另一個指標的資料。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  container_cpu: 80\n  container_cpu_throttle: 25\n")
    _write(root, "alpha.yaml",
           "tenants:\n  alpha:\n    container_cpu_critical: '95'\n"
           "    container_cpu_throttle_critical: '50'\n"
           "    container_cpu_throttle{pod=\"x\"}: '60'\n")

    r = _run_metrics(root, ["container_cpu"], "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架完成" in r.stdout, r.stdout
    assert "下架未完成" not in r.stdout, r.stdout
    defaults = yaml.safe_load(
        (root / "_defaults.yaml").read_text(encoding="utf-8"))["defaults"]
    assert defaults == {"container_cpu_throttle": 25}, defaults
    tenant = yaml.safe_load(
        (root / "alpha.yaml").read_text(encoding="utf-8"))["tenants"]["alpha"]
    assert "container_cpu_critical" not in tenant, tenant
    assert tenant["container_cpu_throttle_critical"] == "50", tenant
    assert tenant['container_cpu_throttle{pod="x"}'] == "60", tenant


def test_a_carrier_the_exporter_drops_is_not_repaired(tmp_path):
    """`old_metric: {default: 30}` in `defaults:` makes the exporter drop the
    whole carrier, so it is a path da-guard validation names: the run is
    refused before any write (#3206), the carrier named — this tool no longer
    repairs a tree with such a file (fix it, then run again)."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  cpu_usage: 80\n  old_metric: {default: 30}\n  mem_usage: 90\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\n")

    _assert_refused_unchanged(root, ["_defaults.yaml"], "--execute",
                              metrics=["cpu_usage", "old_metric"])

def test_a_plain_batch_of_two_live_metrics_stays_clean(tmp_path):
    """上一支的合法呼叫對照：兩個普通 metric 一次下架仍是 rc 0。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  cpu_usage: 80\n  mem_usage: 90\n  disk_usage: 85\n")
    _write(root, "alpha.yaml",
           "tenants:\n  alpha:\n    cpu_usage: '85'\n    mem_usage: '70'\n")

    r = _run_metrics(root, ["cpu_usage", "mem_usage"], "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架完成" in r.stdout, r.stdout
    defaults = yaml.safe_load(
        (root / "_defaults.yaml").read_text(encoding="utf-8"))["defaults"]
    assert defaults == {"disk_usage": 85}, defaults


# ===================================================================
# 載體體檢：紅則整輪降級為預覽
# ===================================================================


def test_a_non_scalar_default_refuses_the_run_whichever_metric_it_is(tmp_path):
    """A `defaults:` value that is no scalar — another metric's or the one
    being deprecated — makes the exporter drop the carrier: refused, named,
    no write (#3206), where this tool used to degrade to preview or repair it."""
    for i, body in enumerate(("defaults:\n  cpu_usage: 80\n  old_metric: [1]\n  mem_usage: 90\n",
                              "defaults:\n  cpu_usage: [1]\n  mem_usage: 90\n")):
        root = tmp_path / f"conf.d{i}"
        root.mkdir()
        _write(root, "_defaults.yaml", body)
        _assert_refused_unchanged(root, ["_defaults.yaml"], "--execute")


def test_a_non_numeric_scalar_default_no_longer_refuses_the_run(tmp_path):
    """#3250: `old_metric: disable` refuses that key alone — the carrier
    loads, so it is no path da-guard validation names and the run writes;
    the deprecated key goes, the refused one stays for its own fix."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  old_metric: disable\n  mem_usage: 90\n")
    r = _run(root, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    defaults = yaml.safe_load((root / "_defaults.yaml").read_text(encoding="utf-8"))["defaults"]
    assert defaults == {"old_metric": "disable", "mem_usage": 90}, defaults

def test_a_refused_execute_run_is_identical_to_preview(tmp_path):
    """A carrier the exporter drops (`neighbour: [1]` is no scalar) refuses
    preview and `--execute` alike (#3206): same rc, same refusal, every byte
    of the tree unchanged."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  neighbour: [1]\n")
    _write(root, "alpha.yaml",
           "tenants:\n  alpha:\n    cpu_usage: \"85\"\n    window: 1:30\n")
    refused = go_refused(root)
    preview = _assert_refused_unchanged(root, refused)
    executed = _assert_refused_unchanged(root, refused, "--execute")
    assert executed.stderr == preview.stderr

def test_a_healthy_carrier_is_still_written(tmp_path):
    """成對反例：沒有殘留時照常寫，`--subtree` 也照常寫（子樹平面的字串值合法：
    這個平面不經共用的拒絕，#3206 的已知缺口，見 deprecate_rule `_main`）。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  mem_usage: 90\n")

    r = _run(root, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "cpu_usage" not in (root / "_defaults.yaml").read_text(encoding="utf-8")

    sub = tmp_path / "sub"
    sub.mkdir()
    _write(sub, "_defaults.yaml",
           'defaults:\n  cpu_usage: 80\n  _state_maintenance: "disable"\n')
    r2 = _run(sub.parent, "--subtree", sub.name, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    text = (sub / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in text, text
    assert "disable" in text, text

def test_every_underscore_file_the_exporter_drops_refuses_the_run(tmp_path):
    """`_shared.yaml` with a bad `defaults:` value is dropped whole by the
    exporter: a path Go names, so the run is refused, named, no write
    (#3206) — it used to degrade the run to a preview."""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_shared.yaml", "defaults:\n  x: [1]\n")
    _assert_refused_unchanged(root, ["_shared.yaml"], "--execute")

def test_a_tenant_file_the_exporter_cannot_decode_is_left_alone(tmp_path):
    """租戶檔 exporter 讀不進去（`defaults:` 值型別、重複 key）⇒ 警告、Step 2 不碰
    它、它的殘留具名 rc 1（理由與警告同一句）；兩個 plane 一樣。重複 key 不再被
    safe_dump 靜默折疊。成對反例：乾淨的租戶檔照舊刪 key、rc 0、沒有任何 ⚠️。"""
    bad_value = "defaults:\n  x: [1]\ntenants:\n  alpha:\n    cpu_usage: '85'\n"
    dup_key = ("tenants:\n  alpha:\n    mem: '1'\n    mem: '2'\n"
               "    cpu_usage: '85'\n")
    # #3206: on the root plane such a file refuses the run before any write.
    root = tmp_path / "conf.d-root"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", bad_value)
    for mode in ((), ("--execute",)):
        _assert_refused_unchanged(root, ["alpha.yaml"], *mode)
    # The subtree plane takes the same refusal, on the ROOT's whole tree.
    root = tmp_path / "conf.d-sub"
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root / "team", "alpha.yaml", bad_value)
    for mode in ((), ("--execute",)):
        _assert_refused_unchanged(root, ["team/alpha.yaml"], "--subtree", "team", *mode)

    # A repeated key is outside parse-tree's closed list (ADR-036 §2): the
    # tool cannot read the file at all — named unreadable, never written.
    root = tmp_path / "conf.d-dup"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", dup_key)
    r = _assert_refused_unchanged(root, ["alpha.yaml"], "--execute")
    assert "duplicate_key" in r.stderr, r.stderr

    clean = tmp_path / "clean"
    clean.mkdir()
    _write(clean, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(clean, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\n")
    r = _run(clean, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "⚠️" not in r.stdout, r.stdout
    assert "cpu_usage" not in (clean / "alpha.yaml").read_text(encoding="utf-8")


def test_a_tenant_file_only_yaml_v3_reads_is_written(tmp_path):
    """租戶檔 PyYAML 讀不了、yaml.v3 讀得了（tab）: 掃描照讀（parse-tree，ADR-036 §2），
    寫回也是 Go 的（da-guard write，#3206）——照常刪、rc 0。（先前寫回的文字由 PyYAML
    產生，這個形狀整輪不寫、rc 1。）"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\t\n    mem: '1'\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "alpha.yaml → [tenants.alpha] cpu_usage: 85" in r.stdout, r.stdout
    assert (root / "alpha.yaml").read_text(encoding="utf-8") == (
        "tenants:\n  alpha:\n    mem: '1'\n")


def test_under_plane_subtree_a_root_style_underscore_file_is_not_read(tmp_path):
    """`--subtree` 下，這一層 `_defaults` 以外的 `_` 檔 exporter 不讀：root
    的指引（對該子樹跑）走到 rc 0，不再以「併進全域」判手動。同一個檔在
    root 這一層（不給 `--subtree`） 也不是殘留：#1676 起 exporter 只從 defaults 載體讀
    `defaults:`，非載體 `_` 檔的會 WARN 後剝除 ⇒ 只提示、不列入未完成。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    sub = root / "finance"
    sub.mkdir()
    _write(sub, "_shared.yaml", "defaults:\n  cpu_usage: 60\n")
    _write(sub, "t1.yaml", "tenants:\n  t1:\n    cpu_usage: '70'\n")

    r = _run(root, "--execute")
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"--config-dir {sub.parent} --subtree {sub.name}`" in _tail(r.stdout), r.stdout

    r2 = _run(sub.parent, "--subtree", sub.name, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "_shared.yaml 的 defaults 區塊 exporter 不讀" in r2.stdout, r2.stdout
    assert "併進全域" not in r2.stdout, r2.stdout
    assert "cpu_usage" not in (sub / "t1.yaml").read_text(encoding="utf-8")
    assert "cpu_usage: 60" in (sub / "_shared.yaml").read_text(encoding="utf-8")

    r3 = _run(root, "--execute")
    assert r3.returncode == 0, r3.stdout + r3.stderr

    r4 = _run(sub, "--execute")
    # rc 1 only because this layer has no `_defaults.yaml` to write — the
    # `_shared.yaml` block itself is no longer residue.
    assert r4.returncode == 1, r4.stdout + r4.stderr
    assert "_shared.yaml" not in _tail(r4.stdout), r4.stdout
    assert "併進全域" not in r4.stdout, r4.stdout
    assert "_shared.yaml 的 defaults 區塊 exporter 不讀" in r4.stdout, r4.stdout


def test_a_subtree_carriers_tenants_and_profiles_blocks_are_not_read(tmp_path):
    """子樹 `_defaults.yaml` 的 `tenants:`／`profiles:` 區塊 exporter 不讀（只讀它的
    `defaults:`）：只警告，root 的指引走到 rc 0。成對反例：root 層 `_defaults.yaml`
    自己的 `tenants:` 區塊 exporter 會讀，仍是手動殘留 rc 1。"""
    carrier = ("defaults:\n  mem: 1\ntenants:\n  t9:\n    cpu_usage: '70'\n"
               "profiles:\n  p:\n    cpu_usage: '1'\n")
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    sub = root / "finance"
    sub.mkdir()
    _write(sub, "_defaults.yaml", carrier)
    _write(sub, "t1.yaml", "tenants:\n  t1:\n    cpu_usage: '70'\n")

    r = _run(root, "--execute")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "finance/_defaults.yaml 的 tenants 區塊 exporter 不讀" in r.stdout, r.stdout
    tail = _tail(r.stdout)
    assert "tenants.t9" not in tail and "profiles.p" not in tail, tail

    r2 = _run(sub.parent, "--subtree", sub.name, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    r3 = _run(root, "--execute")
    assert r3.returncode == 0, r3.stdout + r3.stderr

    top = tmp_path / "conf.d2"
    top.mkdir()
    _write(top, "_defaults.yaml", carrier.replace("mem: 1", "cpu_usage: 80"))
    r4 = _run(top, "--execute")
    assert r4.returncode == 1, r4.stdout + r4.stderr
    tail = _tail(r4.stdout)
    assert "tenants.t9" in tail and "profiles.p" in tail, tail


def test_an_unreadable_carrier_is_the_tools_problem_in_the_banner_too(
        tmp_path, monkeypatch, capsys):
    """OS 層讀不到的載體：降級 banner 與結尾理由都說「本工具讀不了」，不說
    「exporter 讀不進去」。成對反例：exporter 讀不進去的值 banner 說的是 exporter。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    real = deprecate_rule.carrier_health_at
    monkeypatch.setattr(
        deprecate_rule, "carrier_health_at",
        lambda p: ([(None, "Permission denied", deprecate_rule.UNREADABLE)]
                   if p.name == "_defaults.yaml" else real(p)))
    monkeypatch.setattr(sys, "argv", ["deprecate_rule.py", "cpu_usage",
                                      "--config-dir", str(root), "--execute"])
    with pytest.raises(SystemExit) as exc:
        deprecate_rule.main()
    out = capsys.readouterr().out
    assert exc.value.code == 1, out
    banner = [ln for ln in out.splitlines() if "本輪降級為預覽" in ln][0]
    assert "本工具讀不了" in banner and "exporter 讀不進去" not in banner, banner
    assert "本工具讀不了（無法讀取：Permission denied）" in _tail(out), out

    # A value the exporter cannot read is no longer a banner: the shared
    # refusal names the carrier before anything runs (#3206).
    monkeypatch.setattr(deprecate_rule, "carrier_health_at", real)
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  old: [1]\n")
    _assert_refused_unchanged(root, ["_defaults.yaml"], "--execute")


def test_under_plane_subtree_a_refused_file_degrades_the_run(tmp_path):
    """`--subtree` 下 da-guard write 拒寫其中一個檔（這裡是 symlink 的租戶檔：
    edit 不改寫 symlink）時，與 root 平面對稱：兩段式的第一段就停，子樹載體
    也不寫、整輪降級、rc 1、結尾具名。成對反例：拿掉 symlink，子樹載體（含
    root 判不過、子樹平面合法的字串值）與租戶檔照常寫——edit 在 root 上判
    子樹的路徑（#3206）。"""
    sub = tmp_path / "finance"
    sub.mkdir()
    _write(sub, "_defaults.yaml", 'defaults:\n  cpu_usage: 60\n  _state_maintenance: "disable"\n')
    _write(sub, "real-t2.yml.txt", "tenants:\n  t2:\n    cpu_usage: '75'\n")
    symlink_or_skip("real-t2.yml.txt", sub / "t2.yaml")
    _write(sub, "t1.yaml", "tenants:\n  t1:\n    cpu_usage: '70'\n")
    before = _tree_bytes(sub)

    r = _run(sub.parent, "--subtree", sub.name, "--execute")

    assert r.returncode == 1, r.stdout + r.stderr
    assert "本輪降級為預覽" in r.stdout, r.stdout
    tail = _tail(r.stdout)
    assert "t2.yaml" in tail and "symlink" in tail, tail
    assert _tree_bytes(sub) == before, "a degraded subtree run wrote to the tree"

    (sub / "t2.yaml").unlink()
    r2 = _run(sub.parent, "--subtree", sub.name, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "cpu_usage" not in (sub / "t1.yaml").read_text(encoding="utf-8")
    assert (sub / "_defaults.yaml").read_text(encoding="utf-8") == (
        'defaults:\n  _state_maintenance: "disable"\n')


def test_an_empty_value_only_warns_and_the_run_still_writes(tmp_path):
    """`key:`（空值）不是 exporter 讀不進去：只警告（講沒宣告，#2518），照寫、rc 0。
    成對反例：同一位置換成 list 就是 blocking——整輪降級、零寫入、rc 1（#3250 起換成
    字串不是：只拒收那個 key）。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  legacy_key:\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架未完成" not in r.stdout, r.stdout
    assert "⚠️" in r.stdout and "legacy_key" in r.stdout and "當作沒寫" in r.stdout, r.stdout
    assert "解成 0" not in r.stdout, r.stdout
    assert "永遠觸發" not in r.stdout, r.stdout
    assert "cpu_usage" not in (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in (root / "alpha.yaml").read_text(encoding="utf-8")

    root2 = tmp_path / "conf.d2"
    root2.mkdir()
    _write(root2, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  legacy_key: [x]\n")
    _write(root2, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\n")
    _assert_refused_unchanged(root2, ["_defaults.yaml"], "--execute")  # #3206


def test_a_tab_the_exporter_accepts_is_no_longer_the_tools_limit(tmp_path):
    """yaml.v3 收得下的 tab：PyYAML 讀不了，先前因此擋寫入（寫回的文字由 PyYAML
    產生）；寫回改由 da-guard write 做之後（#3206）照常寫、rc 0，tab 所在的那一行
    之外照原樣。"""
    body = "# kept\ndefaults:\n  cpu_usage: 80\t\n  mem_usage: 90\t# kept too\n"
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", body)

    r = _run(root, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "本工具讀不了" not in r.stdout, r.stdout
    assert (root / "_defaults.yaml").read_text(encoding="utf-8") == (
        "# kept\ndefaults:\n  mem_usage: 90 # kept too\n")


def test_every_comment_outside_the_removed_keys_survives(tmp_path):
    """先前寫回只保留檔頭連續的 `#` 行（`_header_of`），其餘註解全丟；da-guard write
    （#3206）只動被刪的節點：檔頭、區塊中間、行尾的註解都留著。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "# head\ndefaults:\n  # platform cpu\n  cpu_usage: 80\n"
           "  # platform mem\n  mem_usage: 90 # GiB\n")
    _write(root, "alpha.yaml",
           "# owner: team-a\ntenants:\n  alpha:\n    # raised for batch\n"
           "    cpu_usage: '85'\n    mem_usage: '95' # temporary\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    carrier = (root / "_defaults.yaml").read_text(encoding="utf-8")
    tenant = (root / "alpha.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in carrier and "cpu_usage" not in tenant, (carrier, tenant)
    for kept in ("# head\n", "  # platform mem\n", "  mem_usage: 90 # GiB\n"):
        assert kept in carrier, carrier
    for kept in ("# owner: team-a\n", "    mem_usage: '95' # temporary\n"):
        assert kept in tenant, tenant


def test_a_write_that_silently_does_nothing_is_not_masked_by_the_rescan(
        tmp_path, monkeypatch, capsys):
    """`--execute` 後的判定是真實重掃：寫檔函式回報成功但什麼都不寫 ⇒
    「重掃仍有引用」rc 1。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  mem_usage: 90\n")
    before = (root / "_defaults.yaml").read_bytes()

    monkeypatch.setattr(deprecate_rule._lib_confedit, "edit_all",
                        lambda *a, **k: [])
    monkeypatch.setattr(sys, "argv",
                        ["deprecate_rule.py", "cpu_usage",
                         "--config-dir", str(root), "--execute"])

    with pytest.raises(SystemExit) as exc:
        deprecate_rule.main()

    out = capsys.readouterr().out
    assert exc.value.code == 1, out
    assert "重掃仍有引用" in out and "cpu_usage" in out, out
    assert "下架完成！" not in out, out
    assert (root / "_defaults.yaml").read_bytes() == before


# ===================================================================
# 預覽＝執行的判斷；--subtree
# ===================================================================


def test_preview_reaches_the_same_verdict_as_execute(tmp_path):
    """預覽模式不得對一棵 `--execute` 會拒絕的樹回「乾淨」。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_shared.yaml",
           "tenants:\n  shared:\n    cpu_usage: \"70\"\n")
    before = _tree_bytes(root)

    preview = _run(root)

    assert preview.returncode == 1, preview.stdout + preview.stderr
    tail = _tail(preview.stdout)
    assert "_shared.yaml" in tail, tail
    assert "本工具依設計不寫任何 `_` 前綴檔的 `tenants:` 區塊，請手動移除" in tail, tail
    assert _tree_bytes(root) == before

    executed = _run(root, "--execute")
    assert executed.returncode == preview.returncode, executed.stdout


def test_preview_on_a_clean_tree_still_reads_clean(tmp_path):
    """成對反例：預覽把乾淨的樹判成未完成，上一條就沒有價值。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n  mem_usage: 90\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\n")

    r = _run(root)

    assert r.returncode == 0, r.stdout + r.stderr
    assert "預覽模式" in r.stdout, r.stdout
    assert "下架未完成" not in r.stdout, r.stdout


# `config_subtree_reach_test.go` 的 `state-filter-disable` 那棵樹：子樹載體的
# 字串值是**合法且生效**的設定。
_SUBTREE_ROOT = ("defaults:\n  mysql_connections: 80\n"
                 "state_filters:\n  maintenance:\n    severity: warning\n"
                 "    default_state: enable\n")
_SUBTREE_CHILD = 'defaults:\n  _state_maintenance: "disable"\n'


def test_plane_subtree_skips_the_root_type_rule(tmp_path):
    """`--subtree` 跳過載體體檢，而且是顯式的。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", _SUBTREE_ROOT)
    sub = root / "finance"
    sub.mkdir()
    _write(sub, "_defaults.yaml", _SUBTREE_CHILD)
    _write(sub, "t1.yaml", "tenants:\n  t1: {}\n")

    r = _run(sub.parent, "--subtree", sub.name, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架未完成" not in r.stdout, r.stdout
    assert "子樹載體不做型別體檢" in r.stdout, r.stdout
    assert "disable" in (sub / "_defaults.yaml").read_text(encoding="utf-8")


def test_a_subtree_directory_without_a_carrier_prints_no_type_check_notice(
        tmp_path):
    """沒有載體的子樹目錄不印 ℹ️——那行講的是載體。"""
    sub = tmp_path / "finance"
    sub.mkdir()
    _write(sub, "t1.yaml", "tenants:\n  t1:\n    cpu_usage: '70'\n")

    r = _run(sub.parent, "--subtree", sub.name)

    assert "子樹載體不做型別體檢" not in r.stdout, r.stdout


def test_the_default_plane_is_root_and_it_names_the_escape_hatch(tmp_path):
    """預設（不給旗標）是 root：exporter 會丟掉的根載體在寫入前被拒（#3206），
    點名該檔；子樹平面的說明不出現。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           'defaults:\n  _state_maintenance: {a: 1}\n  cpu_usage: 80\n')

    r = _assert_refused_unchanged(root, ["_defaults.yaml"], "--execute")
    assert "子樹載體不做型別體檢" not in r.stdout, r.stdout


@pytest.mark.parametrize("fixture_name", ["full-l0-l3", "mixed-mode"])
def test_the_shipped_golden_subtrees_run_clean_under_plane_subtree(
        tmp_path, fixture_name):
    """既有的兩個正典子樹形狀，`--subtree` 下都是 rc 0、位元組不變。
    full-l0-l3 的根 `_defaults.yaml` exporter 不服務（tests/golden/not_served.json），
    #3206 起子樹平面也以整棵樹的索引判，所以那棵樹被拒絕、點名該檔、不寫。"""
    fixture = GOLDEN / fixture_name / "conf.d"
    if not (fixture / "db" / "_defaults.yaml").exists():
        pytest.skip(f"golden fixture moved: {fixture}")
    root = tmp_path / "conf.d"
    shutil.copytree(fixture, root)
    if fixture_name == "full-l0-l3":
        _assert_refused_unchanged(root, ["_defaults.yaml"], "--subtree", "db", "--execute")
        return
    before = _tree_bytes(root)

    r = _run(root, "--subtree", "db", "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架未完成" not in r.stdout, r.stdout
    assert _tree_bytes(root) == before


# ===================================================================
# 宣告層 optional_overrides；defaults 清空
# ===================================================================


def test_the_declared_tier_is_deprecated_with_the_valued_one(tmp_path):
    """`optional_overrides:` 是同一個載體的第二個平面，一起清。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  cpu_usage: 80\n  mem_usage: 90\n"
           "optional_overrides:\n- cpu_usage\n- oracle_pga_usage_percent\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "optional_overrides" in r.stdout, r.stdout
    data = yaml.safe_load((root / "_defaults.yaml").read_text(encoding="utf-8"))
    assert data["defaults"] == {"mem_usage": 90}, data
    assert data["optional_overrides"] == ["oracle_pga_usage_percent"], data


def test_a_declared_only_carrier_empties_the_list_rather_than_leaving_it(
        tmp_path):
    """清空的 `optional_overrides:` 整個拿掉，不留 `[]`。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  mem_usage: 90\noptional_overrides:\n- cpu_usage\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    text = (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "optional_overrides" not in text, text
    assert yaml.safe_load(text) == {"defaults": {"mem_usage": 90}}, text


def test_deleting_the_last_default_removes_the_block_and_a_null_block_stays_null(
        tmp_path):
    """`defaults:` 與 `optional_overrides:` 對稱：清空就整個拿掉；本輪沒動到的
    `defaults:` 原本是空值就還是空值，不會被無中生有成 `{}`。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "# h\ndefaults:\n  cpu_usage: 80\n")

    r = _run(root, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    text = (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "defaults" not in text, text

    _write(root, "_defaults.yaml", "# h\ndefaults:\noptional_overrides:\n- cpu_usage\n- x\n")
    r2 = _run(root, "--execute")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    data = yaml.safe_load((root / "_defaults.yaml").read_text(encoding="utf-8"))
    assert data == {"defaults": None, "optional_overrides": ["x"]}, data


def test_a_non_carrier_underscore_file_declaring_the_metric_is_inert(
        tmp_path):
    """#1676：`_shared.yaml` 的 `optional_overrides:` exporter 會 WARN 後剝除，
    不是會生效的殘留——掃描仍列出、點名「exporter 不讀」，但不讓整輪失敗。
    （#1676 之前 exporter 會把它併進全域，這裡判手動、rc 1。）"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "_shared.yaml", "optional_overrides:\n- cpu_usage\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "下架完成！" in r.stdout, r.stdout
    assert "_shared.yaml 的 optional_overrides 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "需手動處理" not in r.stdout, r.stdout


def test_the_scan_itself_lists_the_declared_tier(tmp_path):
    """`[optional_overrides]` 出現在 Step 1 之前的「發現 N 處引用」。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  mem_usage: 90\noptional_overrides:\n- cpu_usage\n")

    r = _run(root)

    head = r.stdout.split("Step 1:", 1)[0]
    assert "發現 1 處引用" in head, r.stdout
    assert "[optional_overrides] cpu_usage" in head, r.stdout


def test_a_declared_only_carrier_does_not_grow_an_empty_defaults_block(
        tmp_path):
    """只有宣告層的載體處置後不得長出 `defaults: {}`。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "# hdr\noptional_overrides:\n- cpu_usage\n- oracle_pga_usage_percent\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    text = (root / "_defaults.yaml").read_text(encoding="utf-8")
    assert "defaults" not in text, text
    assert yaml.safe_load(text) == {
        "optional_overrides": ["oracle_pga_usage_percent"]}, text


# ===================================================================
# 射程外的載體：印一次
# ===================================================================


def test_files_the_tool_cannot_reach_are_named_before_the_metric_loop(tmp_path):
    """子目錄、`_` 前綴檔（含 `_defaults.yaml` 自己）的 `tenants:`／`profiles:`
    區塊：一次調用印一次，不是每個 metric 印一次。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml",
           "defaults:\n  cpu_usage: 80\ntenants:\n  own:\n    disk_usage: '1'\n")
    _write(root, "_shared.yaml", "tenants:\n  shared:\n    disk_usage: '70'\n")
    _write(root, "_profiles.yaml", "profiles:\n  p1:\n    disk_usage: '70'\n")
    (root / "finance").mkdir()
    _write(root / "finance", "t1.yaml", "tenants:\n  t1:\n    disk_usage: '70'\n")

    r = _run_metrics(root, ["cpu_usage", "mem_usage"], "--execute")

    banner = "本工具射程外"
    assert r.stdout.count(banner) == 1, r.stdout
    block = r.stdout.split(banner, 1)[1].split("Processing:", 1)[0]
    assert "finance/" in block and "不遞迴寫入" in block, block
    assert "_shared.yaml" in block and "`tenants:` 區塊" in block, block
    assert "_defaults.yaml" in block, block
    assert "_profiles.yaml" in block and "`profiles:` 區塊" in block, block
    # 沒有一個持有本輪的 metric ⇒ 列出來不等於未完成。
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_clean_flat_tree_says_nothing_about_unreachable_files(tmp_path):
    """成對反例：沒有那幾類檔時不印那段。"""
    root = tmp_path / "conf.d"
    root.mkdir()
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root, "alpha.yaml", "tenants:\n  alpha:\n    cpu_usage: '85'\n")

    r = _run(root, "--execute")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "本工具射程外" not in r.stdout, r.stdout


# ===================================================================
# --subtree reads the ROOT's index (#3206)
# ===================================================================

def test_plane_subtree_refuses_on_a_broken_file_elsewhere_in_the_tree(tmp_path):
    """A subtree is not a root: the run's index is the conf.d root's
    tree-mode document, so a file the exporter cannot read OUTSIDE the
    subtree refuses the subtree run too — named, nothing written. The
    control: the same tree without it runs as before (rc 0, the key gone,
    the subtree carrier's string value not called unreadable)."""
    def tree(root: Path, broken: bool) -> Path:
        _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
        _write(root / "team", "_defaults.yaml",
               'defaults:\n  cpu_usage: "70"\n  mem: "disable"\n')
        _write(root / "team", "t1.yaml", "tenants:\n  t1:\n    cpu_usage: '60'\n")
        if broken:
            _write(root / "other", "bad.yaml", "tenants:\n  tb: [\n")
        return root

    root = tree(tmp_path / "broken", True)
    _assert_refused_unchanged(root, ["other/bad.yaml"], "--subtree", "team", "--execute")

    root = tree(tmp_path / "clean", False)
    assert go_refused(root) == []
    r = _run(root, "--subtree", "team", "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "cpu_usage" not in (root / "team" / "_defaults.yaml").read_text(encoding="utf-8")
    assert "cpu_usage" not in (root / "team" / "t1.yaml").read_text(encoding="utf-8")
    assert "cpu_usage: 80" in (root / "_defaults.yaml").read_text(encoding="utf-8")


def test_a_subtree_is_a_directory_the_walk_enters_under_the_root(tmp_path):
    """`--subtree` (#3902) is a path relative to --config-dir, the conf.d
    root: one that is absolute, climbs out (`..`), is the root itself, is not
    there or is a file is a usage error (rc 2) before any read of it — and
    the flags it replaced are no longer taken."""
    root = tmp_path / "conf.d"
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root / "team", "t1.yaml", "tenants:\n  t1: {}\n")
    other = tmp_path / "elsewhere"
    other.mkdir()
    for argv, words in [
            ((root, "--subtree", str(root / "team")), "不是 --config-dir 底下的相對路徑"),
            ((root, "--subtree", "../elsewhere"), "不是 --config-dir 底下的相對路徑"),
            ((root, "--subtree", "team/../team"), "不是 --config-dir 底下的相對路徑"),
            ((root, "--subtree", "."), "is not a directory"),
            ((root, "--subtree", ""), "is not a directory"),
            ((root, "--subtree", "nope"), "is not a directory"),
            ((root, "--subtree", "team/t1.yaml"), "is not a directory"),
            ((root / "team", "--plane", "subtree", "--root-dir", str(root)),
             "unrecognized arguments")]:
        r = _run(*argv)
        assert r.returncode == 2 and words in r.stderr, (argv, r.stderr)
        assert "Traceback" not in r.stderr, r.stderr


def test_the_printed_subtree_guidance_is_runnable_from_either_plane(tmp_path):
    """The guidance a run prints for a residue below it names the conf.d
    ROOT as `--config-dir` and the subtree relative to it (#3902), whichever
    plane printed it. Followed as printed, each step runs
    (a wrong root would judge `team1/_defaults.yaml`'s legal string value as
    a root default and refuse), and the last one leaves nothing behind."""
    import re
    import shlex
    root = tmp_path / "conf.d"
    _write(root, "_defaults.yaml", "defaults:\n  cpu_usage: 80\n")
    _write(root / "team1", "_defaults.yaml",
           'defaults:\n  cpu_usage: "70"\n  mem: "disable"\n')
    _write(root / "team1" / "sub", "_defaults.yaml", 'defaults:\n  cpu_usage: "60"\n')
    assert go_refused(root) == []
    guidance = re.compile(r"`(--config-dir \S+ --subtree \S+)`")

    r = _run(root, "--execute")
    seen = []
    for _ in range(3):
        tail = _tail(r.stdout) if "下架未完成" in r.stdout else ""
        steps = sorted(set(guidance.findall(tail)))
        if not steps:
            break
        argv = shlex.split(steps[0])
        assert argv[1] == str(root), steps
        seen.append(steps[0])
        r = _run_metrics(Path(argv[1]), ["cpu_usage"], *argv[2:], "--execute")
        assert "Traceback" not in r.stderr, r.stderr
        assert "da-guard validation names" not in r.stderr, (steps[0], r.stderr)
    assert r.returncode == 0, (seen, r.stdout + r.stderr)
    assert any(s.endswith("--subtree team1/sub") for s in seen), seen
    for carrier in ("team1/_defaults.yaml", "team1/sub/_defaults.yaml"):
        assert "cpu_usage" not in (root / carrier).read_text(encoding="utf-8"), carrier


# ── #2825: the subtree is judged where it really is ──────────────────────
# Who reads a block is parse-tree's `rendered_by` (Go), asked of the conf.d
# ROOT and cut to the subtree; key-refs likewise. Each test below is red on
# the tool before #2825.

def _team_tree(tmp_path: Path, carrier: str, *extra: "tuple[str, str]") -> Path:
    root = tmp_path / "conf.d"
    _write(root, "_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
    _write(root, "t1.yaml", "tenants:\n  t1:\n    other_metric: '1'\n")
    team = root / "team"
    _write(team, "_defaults.yaml", carrier)
    _write(team, "t2.yaml", "tenants:\n  t2:\n    mysql_connections: '91'\n")
    for name, body in extra:
        _write(team, name, body)
    return root


@pytest.mark.parametrize("mode", [(), ("--execute",)], ids=["preview", "execute"])
def test_a_subtree_underscore_file_nobody_reads_is_never_a_residue(tmp_path, mode):
    """`--subtree` 的一輪自始至終用同一個判定：Step 1 之後也不改用 root 的規則
    （#2825：迴圈變數蓋掉了判定子樹的那個變數，結尾把 exporter 不讀的
    `_profiles.yaml` 判成「請手動移除」、rc 1）。"""
    root = _team_tree(tmp_path, "defaults:\n  mysql_connections: 70\n",
                      ("_profiles.yaml", "profiles:\n  p:\n    mysql_connections: 60\n"))
    r = _run_metrics(root, ["mysql_connections"], "--subtree", "team", *mode)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "_profiles.yaml 的 profiles 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "下架未完成" not in r.stdout, r.stdout


def test_a_subtree_carrier_value_a_root_carrier_may_not_hold_is_written(tmp_path):
    """子樹載體可以有 root 載體不能有的值（`[1]`）：exporter 從 root 載入時照收。
    `--execute` 寫完後的重讀仍以 root 的文件判，不會把子樹當 root 判、在寫完之後
    說「什麼都沒讀、沒寫」、rc 2（#2825）。"""
    root = _team_tree(tmp_path, "defaults:\n  mysql_connections: 70\n  other_metric: [1]\n")
    r = _run_metrics(root, ["mysql_connections"], "--subtree", "team", "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    team = root / "team"
    assert "mysql_connections" not in (team / "_defaults.yaml").read_text(encoding="utf-8")
    assert "mysql_connections" not in (team / "t2.yaml").read_text(encoding="utf-8")


def test_a_nested_carriers_optional_overrides_is_not_a_residue(tmp_path):
    """子目錄載體的 `optional_overrides:` exporter 不讀（它只讀那一層的
    `defaults:`）：root 這一輪不把它列成未完成（#2825：Python 自己那份規則判成
    手動、rc 1；parse-tree 的 rendered_by 說沒有讀取端）。"""
    root = tmp_path / "conf.d"
    _write(root, "_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
    _write(root, "t1.yaml", "tenants:\n  t1:\n    mysql_connections: '90'\n")
    _write(root / "team", "_defaults.yaml", "defaults:\n  other: 1\noptional_overrides: [mysql_connections]\n")
    _write(root / "team", "t2.yaml", "tenants:\n  t2: {}\n")
    r = _run_metrics(root, ["mysql_connections"], "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "team/_defaults.yaml 的 optional_overrides 區塊 exporter 不讀" in r.stdout, r.stdout


def test_a_block_nobody_reads_that_the_run_clears_is_not_called_unwritten(tmp_path):
    """子樹載體的 `optional_overrides:` exporter 不讀，但 Step 1 照樣清掉它：
    警告只說「exporter 不讀、不是殘留」，不說「本工具不寫入」——同一輪不能
    一邊說不寫、一邊印「已移除」（#2825 審查）。"""
    root = tmp_path / "conf.d"
    _write(root, "_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
    _write(root, "t1.yaml", "tenants:\n  t1: {}\n")
    _write(root / "team", "_defaults.yaml", "defaults:\n  other: 1\noptional_overrides: [mysql_connections]\n")
    _write(root / "team", "t2.yaml", "tenants:\n  t2: {}\n")
    r = _run_metrics(root, ["mysql_connections"], "--subtree", "team", "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "_defaults.yaml 的 optional_overrides 區塊 exporter 不讀" in r.stdout, r.stdout
    assert "已移除 optional_overrides 的 mysql_connections" in r.stdout, r.stdout
    assert "本工具不寫入" not in r.stdout, r.stdout


def test_no_answer_on_who_reads_a_block_is_not_nobody():
    """parse-tree 沒回答誰讀（較舊的 da-guard、或不在回答裡的檔）是錯誤，不是
    「沒有讀取端」——當成沒有讀取端就是把殘留放過（#2825）。"""
    import _lib_parse_tree

    class _Tree:
        rendered_by = {"t.yaml": {"tenants": ("exporter", "generator")}}

    assert deprecate_rule.readers_of(_Tree, "t.yaml", "tenants.t") == ("exporter", "generator")
    for name, section in (("t.yaml", "profiles.p"), ("u.yaml", "tenants.u")):
        with pytest.raises(_lib_parse_tree.ParseTreeError):
            deprecate_rule.readers_of(_Tree, name, section)
