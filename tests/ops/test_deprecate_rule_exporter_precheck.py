"""
tests/ops/test_deprecate_rule_exporter_precheck.py — deprecate_rule asks the
exporter before it writes (#1822, D12 = A + C).

`da-guard key-refs` answers, with the exporter's own code, (i) which files of
the tree the exporter's load drops and (ii) which keys the exporter assigns
to the metric being retired (retired alias spellings, `_critical`,
dimensional keys). The tool mirrors none of it.

The two regressions are the shapes measured on main before this change:
  * a tenant writing `mysql_cpu` (the retired alias of
    `mysql_threads_running`) kept it after `--execute`, rc 0 「下架完成」;
  * a root `_defaults.yaml` with `optional_overrides: 5` (the exporter drops
    the whole carrier) previewed rc 0 「✅ 將從 _defaults.yaml 移除」.

Every test but the 未體檢 one runs with the real da-guard (`da_guard_env`);
without it CI would only ever take the unavailable path.
"""

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from _platform_fs import require_shebang_scripts, symlink_or_skip  # noqa: E402

import deprecate_rule  # noqa: E402
from _go_refusal import assert_refused, go_refused, refuses  # noqa: E402  (#3206)

TOOL = Path(deprecate_rule.__file__).resolve()
METRIC = "mysql_threads_running"

_DEFAULTS = "defaults:\n  disk_usage: 80\n  mysql_threads_running: 30\n"


def _tree(root: Path, files: dict[str, str]) -> Path:
    conf_d = root / "conf.d"
    for rel, body in files.items():
        p = conf_d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return conf_d


def _bytes(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _run(conf_d: Path, *extra: str, env=None, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), METRIC, "--config-dir", str(conf_d), *extra],
        capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=cwd,
        env={**(os.environ if env is None else env), "PYTHONIOENCODING": "utf-8"})


def _assert_refused_unchanged(conf_d: Path, paths: list[str], *extra: str) -> subprocess.CompletedProcess:
    """The shared refusal (#3206): Go names exactly *paths*, the tool names
    each, exit 2, and no byte of the tree changed."""
    assert go_refused(conf_d) == sorted(paths), go_refused(conf_d)
    before = _bytes(conf_d)
    r = _run(conf_d, *extra)
    assert_refused(r.returncode, r.stderr, paths)
    assert _bytes(conf_d) == before, "a refused run wrote to the tree"
    return r


def _alias_tree(tmp_path: Path) -> Path:
    return _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "t1.yaml": "tenants:\n  t1:\n    mysql_cpu: \"50\"\n",
        "t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n",
    })


def test_a_tenants_legacy_alias_spelling_is_removed_like_the_canonical_key(
        tmp_path, da_guard_env):
    """Regression 1: on main the tool left t1's `mysql_cpu` and said 下架完成."""
    conf_d = _alias_tree(tmp_path)
    r = _run(conf_d, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "t1.yaml → [tenants.t1] mysql_cpu: 50" in r.stdout
    assert "已移除: t1.yaml → t1.mysql_cpu" in r.stdout
    assert "mysql_cpu" not in (conf_d / "t1.yaml").read_text(encoding="utf-8")
    assert "mysql_threads_running" not in (conf_d / "t2.yaml").read_text(encoding="utf-8")
    assert "下架完成" in r.stdout
    # The exporter, asked again, finds nothing left.
    after = subprocess.run(
        [da_guard_env, "key-refs", "--config-dir", str(conf_d), "--metric", METRIC],
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)
    assert after.returncode == 0, after.stderr
    assert '"mysql_threads_running": []' in after.stdout, after.stdout


def test_every_spelling_the_exporter_assigns_is_cleared_and_nothing_else(
        tmp_path, da_guard_env):
    """`_critical` and dimensional legacy spellings, and a legacy key in the
    carrier, all go; a key that only shares the prefix stays."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  disk_usage: 80\n  mysql_cpu: 30\n",
        "t1.yaml": ("tenants:\n  t1:\n    mysql_cpu_critical: \"90\"\n"
                    "    mysql_cpu{db='a'}: \"5\"\n    disk_usage: \"70\"\n"),
    })
    r = _run(conf_d, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (conf_d / "_defaults.yaml").read_text(encoding="utf-8") == (
        "defaults:\n  disk_usage: 80\n")
    assert (conf_d / "t1.yaml").read_text(encoding="utf-8") == (
        'tenants:\n  t1:\n    disk_usage: "70"\n')


def test_a_root_carrier_the_exporter_drops_refuses_preview_and_execute(
        tmp_path, da_guard_env):
    """Regression 2: on main the preview was rc 0 with ✅ on Step 1. Since
    #3206 such a carrier is a path da-guard validation names: preview and
    `--execute` are both refused before any write, the carrier named."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS + "optional_overrides: 5\n",
        "t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n",
    })
    for mode in ((), ("--execute",)):
        _assert_refused_unchanged(conf_d, ["_defaults.yaml"], *mode)



def test_a_tree_key_refs_drops_a_file_of_is_refused_before_key_refs(tmp_path, da_guard_env):
    """`da-guard key-refs` exits 3 on this tree (the exporter drops the
    carrier); the run is refused before it asks key-refs (#3206), so none of
    key-refs' lines is passed on — the refusal names the carrier."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS + "optional_overrides: 5\n",
        "t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n",
    })
    direct = subprocess.run(
        [da_guard_env, "key-refs", "--config-dir", str(conf_d), "--metric", METRIC],
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)
    assert direct.returncode == 3
    r = _assert_refused_unchanged(conf_d, ["_defaults.yaml"])
    assert deprecate_rule.DA_GUARD_PREFIX not in r.stderr, r.stderr



def test_a_carrier_this_round_would_repair_is_refused_first(tmp_path, da_guard_env):
    """The exporter drops the carrier today only because of a key this round
    deletes (`mysql_threads_running: [1]`; since #3250 a scalar such as
    `disable` refuses that key alone and drops nothing). It is still a path Go names
    on the tree as it is: refused, named, unchanged (#3206) — fix it by hand
    first; the tool no longer repairs a tree the exporter cannot serve."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  disk_usage: 80\n  mysql_threads_running: [1]\n",
        "t2.yaml": "tenants:\n  t2:\n    disk_usage: \"70\"\n",
    })
    _assert_refused_unchanged(conf_d, ["_defaults.yaml"], "--execute")



def test_da_guard_exit_2_is_unchecked_not_a_refusal(tmp_path, da_guard_env):
    """F5: da-guard's exit 2 (here a tenant declared twice) is 未體檢 with its
    reason and stderr, and the run behaves as without da-guard — not blocked."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "a.yaml": "tenants:\n  t1:\n    mysql_threads_running: \"40\"\n",
        "b.yaml": "tenants:\n  t1:\n    disk_usage: \"70\"\n",
    })
    r = _run(conf_d, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "未體檢：da-guard 無法回答" in r.stdout
    assert "拒絕" not in r.stdout
    assert f"{deprecate_rule.DA_GUARD_PREFIX}" in r.stderr and "duplicate" in r.stderr
    assert "mysql_threads_running" not in (conf_d / "a.yaml").read_text(encoding="utf-8")


def test_a_file_name_da_guard_cannot_put_in_json_is_exit_2(tmp_path, da_guard_env):
    """F5: a non-UTF-8 file name makes da-guard exit 2 although the exporter
    takes the tree. Since ADR-036 §2 (#2906) the tool reads the tree through
    `da-guard parse-tree`, which cannot write such a name into JSON either:
    there is no reading of the tree, so rc 2 and nothing written (it used to
    be 未體檢 from key-refs alone)."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n",
    })
    try:
        (Path(os.fsdecode(os.fsencode(str(conf_d)) + b"/t\xff.yaml"))
         .write_text("tenants:\n  t3:\n    mysql_threads_running: \"1\"\n", encoding="utf-8"))
    except (OSError, UnicodeError):
        pytest.skip("this filesystem does not take a non-UTF-8 file name")
    r = _run(conf_d, "--execute")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "da-guard parse-tree" in r.stderr and "not valid UTF-8" in r.stderr
    assert "mysql_threads_running" in (conf_d / "t2.yaml").read_text(encoding="utf-8")


def test_a_tenant_file_the_exporter_drops_refuses_the_run(tmp_path, da_guard_env):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        # t4's body is a list: the exporter's decode refuses the whole file.
        "t3.yaml": "tenants:\n  t3:\n    mysql_threads_running: \"40\"\n  t4: [1]\n",
    })
    _assert_refused_unchanged(conf_d, ["t3.yaml"], "--execute")



def _key_refs_fails(tmp_path, da_guard):
    """A da-guard that answers parse-tree and fails key-refs (exit 2)."""
    require_shebang_scripts()  # the wrapper below is one
    wrapper = tmp_path / "da-guard-no-key-refs"
    wrapper.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = key-refs ]; then echo 'key-refs: refused' >&2; exit 2; fi\n"
        f"exec {shlex.quote(str(da_guard))} \"$@\"\n", encoding="utf-8")
    wrapper.chmod(0o755)
    return {**os.environ, "DA_GUARD_BINARY": str(wrapper)}


def test_without_da_guard_the_run_is_exit_2_and_writes_nothing(tmp_path):
    """ADR-036 §2 (#2906): the tree is read through `da-guard parse-tree`; with
    no da-guard there is no reading of it — rc 2, nothing written."""
    conf_d = _alias_tree(tmp_path)
    before = (conf_d / "t2.yaml").read_bytes()
    env = {**os.environ, "DA_GUARD_BINARY": str(tmp_path / "no-such-da-guard")}
    r = _run(conf_d, "--execute", env=env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "da-guard parse-tree" in r.stderr
    assert (conf_d / "t2.yaml").read_bytes() == before


def test_without_key_refs_the_run_says_unchecked_and_behaves_as_before(
        tmp_path, da_guard_binary):
    """key-refs unanswerable (parse-tree answering): 未體檢, the tool's own
    verdict and rc unchanged (D12: never blocks)."""
    conf_d = _alias_tree(tmp_path)
    env = _key_refs_fails(tmp_path, da_guard_binary)
    r = _run(conf_d, "--execute", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "未體檢：da-guard 無法回答" in r.stdout
    summary = r.stdout.split("=" * 60)[-2]
    assert "未體檢" in summary and "下架完成" in summary
    # Without the exporter's answer the alias spelling is not known to the tool.
    assert "mysql_cpu" in (conf_d / "t1.yaml").read_text(encoding="utf-8")


# ── #3755：da-guard 沒有回答的那一輪，不再同時宣稱「未發現任何引用」 ────────────

_NO_REFERENCE = "✅ 未發現任何引用"
_OWN_SCAN_ONLY = "本工具自己的掃描沒有找到引用——但 da-guard 沒有回答"


def test_no_reference_is_claimed_only_with_the_exporters_answer(tmp_path, da_guard_binary):
    """A tree that does not reference the metric: with key-refs answering the
    run says 「未發現任何引用」 (the control); with key-refs failing (exit 2,
    named on stderr) the same tree's run must not say it — it was printed
    beside da-guard's error. rc is the same either way (D12: never blocks)."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  disk_usage: 80\n",
        "t1.yaml": "tenants:\n  t1:\n    disk_usage: \"70\"\n",
    })
    answered = _run(conf_d, env={**os.environ, "DA_GUARD_BINARY": da_guard_binary})
    assert answered.returncode == 0, answered.stdout + answered.stderr
    assert _NO_REFERENCE in answered.stdout, answered.stdout
    assert _OWN_SCAN_ONLY not in answered.stdout, answered.stdout
    failed = _run(conf_d, env=_key_refs_fails(tmp_path, da_guard_binary))
    assert failed.returncode == answered.returncode, failed.stdout + failed.stderr
    assert "key-refs: refused" in failed.stderr, failed.stderr
    assert "未體檢：da-guard 無法回答" in failed.stdout, failed.stdout
    assert _NO_REFERENCE not in failed.stdout, failed.stdout
    assert _OWN_SCAN_ONLY in failed.stdout, failed.stdout


def test_an_empty_conf_d_does_not_claim_no_reference(tmp_path, da_guard_env):
    """The shape #3755 measured: an empty --config-dir (allowed: it selects
    nothing) — da-guard key-refs refuses it ("no .yaml files found", on
    stderr) and the run went on to print 「✅ 未發現任何引用」. rc stays 1 (the
    `_defaults.yaml` it cannot clean is named at the end)."""
    conf_d = tmp_path / "conf.d"
    conf_d.mkdir()
    r = _run(conf_d)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "no .yaml files found" in r.stderr, r.stderr
    assert _NO_REFERENCE not in r.stdout, r.stdout
    assert _OWN_SCAN_ONLY in r.stdout, r.stdout


# ── F1／F2：寫入後的判定只看 root 層 `_` 檔，照 exporter 的 walk 取檔 ─────────

_BROKEN_CARRIER = _DEFAULTS + "optional_overrides: 5\n"


def test_a_relative_symlink_carrier_is_judged_from_outside_conf_d(tmp_path, da_guard_env):
    """The carrier is `_defaults.yaml -> ../store/_defaults.yaml` and the tool
    runs with its CWD outside conf.d: the link resolves from its own
    directory, so the dropped carrier still refuses the run (#3206)."""
    conf_d = _tree(tmp_path, {"t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n"})
    store = tmp_path / "store"
    store.mkdir()
    (store / "_defaults.yaml").write_text(_BROKEN_CARRIER, encoding="utf-8")
    symlink_or_skip(Path("..") / "store" / "_defaults.yaml", conf_d / "_defaults.yaml")
    # Deeper than conf.d, so the link text read against the CWD names nothing.
    elsewhere = tmp_path / "x" / "y" / "elsewhere"
    elsewhere.mkdir(parents=True)
    before = (store / "_defaults.yaml").read_bytes()
    assert go_refused(conf_d) == ["_defaults.yaml"]
    r = _run(conf_d, "--execute", cwd=elsewhere)
    assert_refused(r.returncode, r.stderr, ["_defaults.yaml"])
    assert (store / "_defaults.yaml").read_bytes() == before



def test_a_directory_symlink_is_not_followed(tmp_path, da_guard_env):
    """The exporter does not follow a directory symlink, so a link to a
    directory declaring t1 is no duplicate tenant: nothing is blocked and
    nothing is 未體檢."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "a/t1.yaml": "tenants:\n  t1:\n    disk_usage: \"70\"\n",
    })
    symlink_or_skip(conf_d / "a", conf_d / "link", target_is_directory=True)
    r = _run(conf_d, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "未體檢" not in r.stdout
    assert (conf_d / "_defaults.yaml").read_text(encoding="utf-8") == "defaults:\n  disk_usage: 80\n"


def test_a_fifo_in_a_subdirectory_does_not_let_a_dropped_carrier_through(
        tmp_path, da_guard_env):
    """A FIFO below (not a config name) changes nothing: the dropped carrier
    refuses the run, named, unchanged (#3206)."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFOs on this platform")
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _BROKEN_CARRIER,
        "sub/t2.yaml": "tenants:\n  t2:\n    disk_usage: \"40\"\n",
    })
    os.mkfifo(conf_d / "sub" / "pipe")
    before = (conf_d / "_defaults.yaml").read_bytes()
    assert go_refused(conf_d) == ["_defaults.yaml"]
    r = _run(conf_d, "--execute")
    assert_refused(r.returncode, r.stderr, ["_defaults.yaml"])
    assert (conf_d / "_defaults.yaml").read_bytes() == before



def test_a_broken_carrier_is_refused_before_the_after_write_check_runs(
        tmp_path, da_guard_env, monkeypatch):
    """Fail-closed, earlier than it was: the carrier the exporter drops
    refuses the run before the after-write check could fail (#3206)."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _BROKEN_CARRIER,
        "t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n",
    })
    before = (conf_d / "_defaults.yaml").read_bytes()

    def boom(*_a, **_k):
        raise AssertionError("the after-write check ran on a refused tree")
    monkeypatch.setattr(deprecate_rule.tempfile, "mkdtemp", boom)
    monkeypatch.setattr(sys, "argv", ["deprecate_rule", METRIC, "--config-dir",
                                      str(conf_d), "--execute"])
    with refuses("_defaults.yaml"):
        deprecate_rule.main()
    assert (conf_d / "_defaults.yaml").read_bytes() == before



# ── F4：子目錄 `_` 檔的 legacy 拼法算殘留 ──────────────────────────────────


def test_a_legacy_spelling_in_a_subtree_carrier_withholds_the_claim(tmp_path, da_guard_env):
    for key in ("mysql_threads_running", "mysql_cpu"):
        conf_d = _tree(tmp_path / key, {
            "_defaults.yaml": _DEFAULTS,
            "sub/_defaults.yaml": f"defaults:\n  {key}: 20\n",
            "sub/t2.yaml": "tenants:\n  t2:\n    disk_usage: \"40\"\n",
        })
        r = _run(conf_d, "--execute")
        assert r.returncode == 1, (key, r.stdout + r.stderr)
        tail = r.stdout.split("下架未完成", 1)[1]
        assert f"sub/_defaults.yaml" in tail and "--subtree sub`" in tail, (key, tail)
        assert key in tail, (key, tail)


# ── F6：未體檢時 Step 3 留著 alias 提醒；有 exporter 的答案時不印 ─────────────


def test_the_alias_reminder_shows_only_when_unchecked(tmp_path, da_guard_env):
    reminder = "若此 metric 在 exporter alias 表"
    conf_d = _alias_tree(tmp_path / "with")
    assert reminder not in _run(conf_d).stdout
    conf_d = _alias_tree(tmp_path / "without")
    env = _key_refs_fails(tmp_path, da_guard_env)
    assert reminder in _run(conf_d, env=env).stdout


def test_a_carrier_with_a_value_the_exporter_drops_is_refused_beside_an_unreadable_file(
        tmp_path, da_guard_env, monkeypatch):
    """r2's tree (`old_metric: [1]`, the key this round deletes, beside a
    root `_` file this process cannot open): the carrier is a path Go names,
    so the run is refused before any file is staged or written (#3206)."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  disk_usage: 80\n  old_metric: [1]\n",
        "_profiles.yaml": "profiles:\n  p1:\n    disk_usage: 1\n",
        "t1.yaml": "tenants:\n  t1:\n    disk_usage: \"70\"\n",
    })
    before = _bytes(conf_d)
    real_open = open

    def refusing_open(file, *a, **k):
        if os.path.basename(str(file)) == "_profiles.yaml":
            raise PermissionError(13, "Permission denied", str(file))
        return real_open(file, *a, **k)
    monkeypatch.setattr(deprecate_rule, "open", refusing_open, raising=False)
    monkeypatch.setattr(sys, "argv", ["deprecate_rule", "old_metric", "--config-dir",
                                      str(conf_d), "--execute"])
    with refuses("_defaults.yaml"):
        deprecate_rule.main()
    assert _bytes(conf_d) == before


@pytest.mark.parametrize("via_link", [False, True], ids=["dir", "symlink"])
def test_a_legacy_spelling_in_a_subtree_carrier_is_removed(tmp_path, da_guard_env, via_link):
    """alias 表的舊名由 key-refs 回答；它對 conf.d 的 root 跑、再切到子樹（#2825）。
    對子樹直接跑時，旁邊的 `[1]`（子樹載體合法、root 載體不收）讓它把載體判成讀不
    進去、不列其中的引用 ⇒ 舊名原封不動卻回報下架完成。子樹以指向它的 symlink 給出
    時，以真實路徑切。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "team/_defaults.yaml": "defaults:\n  mysql_cpu: 70\n  other_metric: [1]\n",
        "team/t2.yaml": "tenants:\n  t2:\n    disk_usage: '1'\n",
    })
    given = "team"
    if via_link:
        symlink_or_skip(conf_d / "team", conf_d / "teamlink")
        given = "teamlink"
    r = _run(conf_d, "--subtree", given, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "mysql_cpu" not in (conf_d / "team" / "_defaults.yaml").read_text(encoding="utf-8")
