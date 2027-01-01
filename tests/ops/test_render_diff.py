"""_render_diff：兩側各渲染一次、比較渲染結果（ADR-204）。

用真的 da-guard（conftest 的 `da_guard_binary`，從本 repo 原始碼 build）與真的路由產生器，
在 repo 出貨的範例 conf.d 副本上每次只改一處。每個「會響」的情境都配一個「只改註解」或
「改到別處」的對照組，證明比較方法不會被格式變動誤導、也不是什麼都報。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

#: The validator / route generator read trees Go names paths on as their own
#: findings: their functions run as judges (`judging_run`, #3206).
pytestmark = pytest.mark.usefixtures("judging_run")

import _render_diff as rd
import _lib_tenant_values as tv

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "components" / "threshold-exporter" / "config" / "conf.d"
AT = "2026-10-10T00:00:00Z"

_ENFORCED = """
_routing_enforced:
  enabled: true
  receiver:
    type: "webhook"
    url: "https://noc.example.com/alerts"
  match:
    - 'severity="critical"'
  group_by: ["alertname", "tenant"]
  group_wait: "15s"
  repeat_interval: "1h"
"""


@pytest.fixture(scope="module")
def da_guard(da_guard_binary) -> str:
    return da_guard_binary


def _copy(tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    shutil.copytree(SAMPLE, dst)
    return dst


def _edit(conf_d: Path, old: str, new: str, rel: str = "_defaults.yaml") -> None:
    p = conf_d / rel
    text = p.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{old!r} occurs {text.count(old)} times in {rel}"
    p.write_text(text.replace(old, new), encoding="utf-8")


def _diff(tmp_path: Path, da_guard: str, edit) -> rd.RenderDiff:
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    edit(pr)
    return rd.compare(base, pr, AT, binary=da_guard)


def _routes(d: rd.RenderDiff, cls=rd.RouteChange) -> list:
    return [c for c in d.routes.changes if isinstance(c, cls)]


# ── ADR-204 決策段的兩個範例 ──────────────────────────────────────


def test_adr_example_group_wait_reaches_the_two_inheriting_tenants(tmp_path, da_guard):
    d = _diff(tmp_path, da_guard, lambda c: _edit(c, '  group_wait: "30s"', '  group_wait: "99s"'))
    got = {c.tenant: c.changes for c in _routes(d)}
    # #3206: the values are Alertmanager's reading (da-read), so 99s is its spelling 1m39s.
    assert got == {"db-a": {"group_wait": ("30s", "1m39s")}, "es-prod": {"group_wait": ("30s", "1m39s")}}
    assert all(c.kind == "changed" for c in _routes(d))
    assert d.served.status == "computed" and d.served.changes == ()  # exporter 不讀 _routing_defaults
    assert d.exit_code == 1


def test_a_duration_respelled_is_not_a_change(tmp_path, da_guard):
    """#3206: the route tree is Alertmanager's reading, where 30s and 0m30s
    are one duration — PyYAML's reading saw two strings and a change."""
    d = _diff(tmp_path, da_guard, lambda c: _edit(c, '  group_wait: "30s"', '  group_wait: "0m30s"'))
    assert _routes(d) == [] and d.exit_code == 0


def test_adr_example_container_memory_reaches_the_four_tenants_not_overriding_it(tmp_path, da_guard):
    # #3832/#3924: the root carries no `defaults:` block (container_memory is
    # built in at 85), so raising it is adding it.
    d = _diff(tmp_path, da_guard, lambda c: _edit(c, "\ndimensions:\n", "\ndefaults:\n  container_memory: 999\n\ndimensions:\n"))
    got = {c.tenant: (c.base, c.pr) for c in d.served.changes if c.field == "values"}
    assert got == {"db-a": (85, 999), "es-prod": (85, 999), "mongo-prod": (85, 999), "redis-prod": (85, 999)}
    assert d.routes.status == "computed" and d.routes.changes == ()
    assert d.exit_code == 1


def test_control_comment_only_change_is_no_change(tmp_path, da_guard):
    """對照組：只改註解，兩個面向都沒有差異、結束碼 0。"""
    d = _diff(tmp_path, da_guard, lambda c: _edit(c, "  container_cpu: [version]\n",
                                                   "  container_cpu: [version]  # note\n"))
    assert (d.served.status, d.routes.status) == ("computed", "computed")
    assert d.served.changes == () and d.routes.changes == ()
    assert d.exit_code == 0


# ── 平台面的載體 ──────────────────────────────────────────────────────


def test_routing_enforced_adds_a_platform_route_and_receiver(tmp_path, da_guard):
    d = _diff(tmp_path, da_guard, lambda c: (c / "_defaults.yaml").write_text(
        (c / "_defaults.yaml").read_text(encoding="utf-8") + _ENFORCED, encoding="utf-8"))
    added = [c for c in _routes(d) if c.kind == "added"]
    assert added and all(c.tenant == rd.PLATFORM for c in added), added
    receivers = _routes(d, rd.ReceiverChange)
    assert [r.kind for r in receivers] == ["added"]
    # 憑證（webhook URL）不出現在差異裡
    assert "noc.example.com" not in repr(d.routes.changes)


def test_state_filter_severity_change_is_seen_through_served_values(tmp_path, da_guard):
    d = _diff(tmp_path, da_guard, lambda c: _edit(c, '    severity: "critical"', '    severity: "warning"'))
    sf = [c for c in d.served.changes if c.field == "state_filters"]
    assert sf and {c.key for c in sf} == {"container_crashloop"}
    assert all((c.base, c.pr) == ("critical", "warning") for c in sf)
    assert not [c for c in d.served.changes if c.field == "values"]  # `_state_*` 的 true/false 不變


@pytest.mark.parametrize("secret", ["?token=SEKRET-1", "bearer"], ids=["url-token", "bearer-token"])
def test_credentials_do_not_leak_through_served_values(tmp_path, da_guard, secret):
    """`values._routing` 帶著租戶的 receiver：served 那一面也要遮罩，任何地方都不得出現憑證。"""
    text = (SAMPLE / "db-b.yaml").read_text(encoding="utf-8")
    url = next(ln.split("url:", 1)[1].strip().strip('"\'') for ln in text.splitlines() if "url:" in ln)

    def edit(c):
        if secret == "bearer":
            line = next(ln for ln in text.splitlines() if "url:" in ln)
            indent = line[:len(line) - len(line.lstrip())]
            _edit(c, line, line + f"\n{indent}http_config:\n{indent}  bearer_token: \"BT-SEKRET-2\"", rel="db-b.yaml")
        else:
            _edit(c, url, url + secret, rel="db-b.yaml")
    d = _diff(tmp_path, da_guard, edit)
    assert d.served.changes or d.routes.changes  # 對照：這個變更確實被看到了
    assert "SEKRET" not in repr(d), [c for c in d.served.changes]
    routing = [c for c in d.served.changes if c.key.startswith("_routing.")]
    assert routing and all(rd.MASKED in (c.base, c.pr) for c in routing), routing


def test_receiver_credential_change_is_reported_masked(tmp_path, da_guard):
    """db-b 自己的 webhook URL 改了：歸給 db-b，前後值都遮罩。"""
    text = (SAMPLE / "db-b.yaml").read_text(encoding="utf-8")
    url = next(ln.split("url:", 1)[1].strip().strip('"\'') for ln in text.splitlines() if "url:" in ln)
    d = _diff(tmp_path, da_guard, lambda c: _edit(c, url, url + "-rotated", rel="db-b.yaml"))
    rc = _routes(d, rd.ReceiverChange)
    assert [(r.tenants, r.kind) for r in rc] == [(("db-b",), "changed")]
    assert all(v == (rd.MASKED, rd.MASKED) for v in rc[0].changes.values())
    assert url not in repr(d.routes.changes)


# ── 渲染失敗的處理表（docs/cli-reference.md 的 config-diff，原則在 ADR-204 §4） ──

_BROKEN = "tenants:\n  broken:\n    x: [1\n"


def test_pr_side_broken_config_is_not_computed(tmp_path, da_guard):
    d = _diff(tmp_path, da_guard, lambda c: (c / "zz-broken.yaml").write_text(_BROKEN, encoding="utf-8"))
    assert d.served.status == "not_computed" and d.routes.status == "not_computed"
    assert "PR side" in d.served.reason and "zz-broken.yaml" in d.served.reason
    assert d.exit_code == 2


def test_base_side_broken_config_is_not_compared_and_does_not_block(tmp_path, da_guard):
    """main 上的設定已壞、這個 PR 修好它：不擋（rc 1），兩個面向都列為沒有比對。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    (base / "zz-broken.yaml").write_text(_BROKEN, encoding="utf-8")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert (d.served.status, d.routes.status) == ("not_compared", "not_compared")
    assert "base side" in d.served.reason and "zz-broken.yaml" in d.served.reason
    assert d.exit_code == 1


def test_base_side_duplicate_tenant_is_the_configs_fault(tmp_path, da_guard):
    """da-guard 認得參數卻回 2（同一租戶宣告兩次）：算設定壞了，不是工具壞了。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    (base / "zz-dup.yaml").write_text((SAMPLE / "db-a.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert (d.served.status, d.routes.status) == ("not_compared", "not_compared"), d
    assert d.exit_code == 1


def test_base_side_routing_tree_refusal_is_the_configs_fault(tmp_path, da_guard):
    """產生器以結束碼 2 拒收樹的形狀（子目錄的 `_routing_enforced`）：是設定壞了，不擋 PR。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    (base / "team").mkdir()
    (base / "team" / "_defaults.yaml").write_text(_ENFORCED, encoding="utf-8")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert d.routes.status == "not_compared", d.routes
    assert "_routing_enforced" in d.routes.reason
    assert d.exit_code == 1
    # #4600：served 面向比較過 base 側，所以照樣問 base 側的鍵判決
    assert d.base_verdict is not None and d.base_verdict.status == "computed", d.base_verdict


#: #4097 移除的宣告寫法：同一版 da-guard 的 key verdict 判它 error（擋整棵樹），
#: served-values 卻只是不讀它。
_REMOVED_DECLARATION = ("    _expected_exporters: [mariadb]\n",
                        "    _metadata:\n      db_type: [mariadb]\n")


def _refused(d):
    assert d.base_verdict is not None and d.base_verdict.status == "computed", d.base_verdict
    return {(r.file, r.key, r.tenants) for r in d.base_verdict.changes}


def test_base_side_setting_this_version_refuses_is_named_beside_the_change(tmp_path, da_guard):
    """#4600：遷移 PR 把 main 上已移除的寫法改成新寫法。兩側都用這一版渲染，報告照常算出
    db-a 的宣告「`[]` → `["mariadb"]`」（這一版確實不讀舊寫法），同時點名 base 側那個被拒收
    的設定，讀者才看得出這一列可能只是改寫法。不改結束碼的成因：照常是 1（有變更）。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    _edit(base, *_REMOVED_DECLARATION, rel="db-a.yaml")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert (d.served.status, d.routes.status) == ("computed", "computed"), d
    assert ("db-a", "_expected_exporters") in {(c.tenant, c.key) for c in d.served.changes}
    assert _refused(d) == {("db-a.yaml", "_metadata", ("db-a",))}
    (r,) = d.base_verdict.changes
    assert "db_type" in r.line and "error" in r.line, r.line
    assert d.exit_code == 1


def test_control_a_non_blocking_finding_on_the_base_side_is_not_named(tmp_path, da_guard):
    """對照組：base 側的 finding 只是 warning（沒有作用的 `disable`）時不點名。`blocks` 是
    Go 的單一規則，不是「有 finding 就點名」。先確認這個 finding 真的存在，免得對照組空轉。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    _edit(base, '    container_memory: "90"\n',
          '    container_memory: "90"\n    redis_memory_used_bytes: "disable"\n', rel="db-b.yaml")
    findings = rd.kv.judge_tree(base, at=AT, binary=da_guard).findings
    assert any(f.key == "redis_memory_used_bytes" and not f.blocks for f in findings), findings
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert _refused(d) == set()


def test_control_the_same_setting_on_the_pr_side_alone_is_not_named(tmp_path, da_guard):
    """對照組：擋下的寫法只在 PR 側時不點名。報告照常算出 db-a 失去宣告；PR 側寫錯由
    validate-config 擋，不歸 config-diff。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    _edit(pr, *_REMOVED_DECLARATION, rel="db-a.yaml")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert (d.served.status, d.routes.status) == ("computed", "computed"), d
    assert {(c.tenant, c.key) for c in d.served.changes} >= {("db-a", "_expected_exporters")}
    assert _refused(d) == set()


def test_first_import_asks_no_verdict(tmp_path, da_guard):
    """第一次匯入沒有 base 可以點名。"""
    d = rd.compare(tmp_path / "missing", _copy(tmp_path, "pr"), AT, binary=da_guard)
    assert d.base_verdict is None


def test_base_side_policy_rules_that_do_not_read_are_named(tmp_path, da_guard):
    """#4600：base 側根目錄的 `_policies` 讀不了時，兩支渲染程式照樣渲染，這一版的
    validate-config 卻會拒收整棵樹——同樣點名，是設定的事，不是工具失敗（不是 rc 2）。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    p = base / "_defaults.yaml"
    p.write_text(p.read_text(encoding="utf-8") + "_policies: oops\n", encoding="utf-8")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert (d.served.status, d.routes.status) == ("computed", "computed"), d
    assert _refused(d) == {("_defaults.yaml", "_policies", ())}
    # 點名錯在哪，讀者才知道要改什麼
    assert "expected a list of rules" in d.base_verdict.changes[0].line, d.base_verdict.changes[0].line
    assert d.exit_code == 0


def test_key_verdict_parse_failure_on_the_base_side_is_the_configs(tmp_path, da_guard, monkeypatch):
    """key verdict 回報檔案解不開，是設定的事（點名，不是 rc 2）。served-values 對同一個檔
    會先回 3，所以實際流程走不到這裡；以注入釘住分類。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")

    def parse_failed(conf_d, *, at=None, binary=None, timeout=None, **_):
        # 照 _lib_tenant_values 的寫法：path 帶 conf.d 前綴、parse_failed 是根目錄相對路徑
        raise rd.tv.ParseFailedError(str(Path(conf_d) / "db-a.yaml"), ValueError("bad yaml"),
                                     ["parse_failed: db-a.yaml"], parse_failed=["db-a.yaml", "team/x.yaml"])

    monkeypatch.setattr(rd.kv, "judge_tree", parse_failed)
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert {f for f, _k, _t in _refused(d)} == {"db-a.yaml", "team/x.yaml"}
    assert d.exit_code == 0


def test_policy_carrier_that_does_not_read_on_the_base_side_is_the_configs(tmp_path, da_guard, monkeypatch):
    """政策規則的載體讀不了（`YamlFileError`，不是 ParseFailedError）是設定的事，點名而不是
    crash。served-values 對同一個檔會先失敗，實際流程走不到；以注入釘住，免得它變成 traceback。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")

    def unreadable(conf_d, *, at=None, binary=None, timeout=None, **_):
        raise rd.tv.YamlFileError(str(Path(conf_d) / "_defaults.yaml"), OSError("unreadable"))

    monkeypatch.setattr(rd.kv, "judge_tree", unreadable)
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert _refused(d) == {("_defaults.yaml", "_policies", ())}
    assert d.exit_code == 0


@pytest.mark.parametrize("rc", [1, 2])
def test_key_verdict_failure_on_the_base_side_is_the_tools(tmp_path, da_guard, monkeypatch, rc):
    """base 側的 key verdict 跑不起來是工具的事（rc 2）：報不出 base 側有沒有被拒收的設定，
    不能當成「沒有」。兩個面向的比較結果照留。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")

    def broken(conf_d, *, at=None, binary=None, timeout=None, **_):
        # rc 2 也算：base 側 served-values 渲染得出來，key-verdict 卻拒收，是判不清
        raise rd.kv.KeyVerdictError("key-verdict", rc, "boom")

    monkeypatch.setattr(rd.kv, "judge_tree", broken)
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert (d.served.status, d.routes.status) == ("computed", "computed"), d
    assert d.base_verdict.status == "not_computed" and "key-verdict" in d.base_verdict.reason
    assert d.exit_code == 2


def test_report_names_the_refused_setting_and_the_changed_tenant(tmp_path, da_guard):
    """config_diff 的報告：Markdown 有一節點名 base 側被拒收的設定與本報告裡有變更的租戶；
    JSON 的 `base_refused` 帶同樣的資料。"""
    import config_diff as cd
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    _edit(base, *_REMOVED_DECLARATION, rel="db-a.yaml")
    d = rd.compare(base, pr, AT, binary=da_guard, served_report=cd.served_sections)
    report = cd.build_report(d, base, pr)
    code = cd.report_exit_code(d, report)
    report = cd.mask_report(report, d.secrets)
    md = cd.render_markdown(report)
    assert "## :warning: Base Side Settings This Version Refuses" in md
    section = md.split("## :warning: Base Side Settings This Version Refuses", 1)[1].split("\n## ", 1)[0]
    assert "_metadata" in section and "**changed in this report:** `db-a`" in section, section
    out = cd.report_json(report, code)
    assert [(r["file"], r["key"], r["tenants"], r["changed_tenants"]) for r in out["base_refused"]] \
        == [("db-a.yaml", "_metadata", ["db-a"], ["db-a"])]
    assert out["views"]["base_verdict"]["status"] == "computed"
    assert code == 1


def test_changed_tenants_are_only_those_this_report_changes(tmp_path, da_guard):
    """平台檔的一個拒收設定觸及每個租戶；PR 只改到 db-b。`changed_tenants` 只列 db-b，
    `tenants` 照判決列全部——兩者不能混成同一份。"""
    import config_diff as cd
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    for side in (base, pr):  # 退役的鍵（#3778）寫在 defaults：判 error、觸及每個租戶
        p = side / "_defaults.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "\ndefaults:\n  mysql_connections: 80\n",
                     encoding="utf-8")
    _edit(pr, '    container_memory: "90"\n', '    container_memory: "91"\n', rel="db-b.yaml")
    d = rd.compare(base, pr, AT, binary=da_guard, served_report=cd.served_sections)
    report = cd.build_report(d, base, pr)
    rows = [r for r in report["base_refused"] if r["key"] == "mysql_connections"]
    assert rows and all(len(r["tenants"]) > 1 for r in rows), report["base_refused"]
    assert all(r["changed_tenants"] == ["db-b"] for r in rows), rows


def test_base_refused_section_lists_changed_first_and_caps():
    """Markdown 那一節：有變更租戶的先列；超過上限的寫成「+N more」，JSON 才列全部。"""
    import config_diff as cd
    n = cd.BASE_REFUSED_LIMIT + 2
    rows = [{"file": f"t{i}.yaml", "key": "k", "line": f"t{i}.yaml: error: k", "tenants": [f"t{i}"],
             "changed_tenants": [f"t{i}"] if i == n - 1 else []} for i in range(n)]
    lines: list[str] = []
    cd._render_base_refused(rows, lines)
    items = [ln for ln in lines if ln.startswith("- ")]
    assert f"t{n - 1}.yaml" in items[0] and "changed in this report" in items[0], items[0]
    assert len(items) == cd.BASE_REFUSED_LIMIT + 1
    assert items[-1] == "- (+2 more; the JSON report lists them all)"


def test_generator_tree_refusal_wording_is_what_we_match():
    """產生器拒收行的措辭一改，上面的分類就會失效：在這裡釘住。"""
    import generate_alertmanager_routes as gar
    lines = gar.routing_tree_errors_refusal([("k", "f.yaml", "field", "msg")])
    assert rd.GENERATOR_TREE_REFUSAL in lines[0]


def test_first_import_counts_every_tenant_as_added(tmp_path, da_guard):
    pr = _copy(tmp_path, "pr")
    for base in (tmp_path / "missing", tmp_path / "empty"):
        if base.name == "empty":
            base.mkdir()
        d = rd.compare(base, pr, AT, binary=da_guard)
        added = {c.tenant for c in d.served.changes if c.field == "tenant"}
        assert added == {"db-a", "db-b", "es-prod", "mongo-prod", "redis-prod"}, base
        assert all(c.base is None and c.pr is True for c in d.served.changes if c.field == "tenant")
        # 產生器對沒有租戶的樹什麼都不寫，所以平台自己的 route 也算新增
        route_tenants = {c.tenant for c in _routes(d) if c.kind == "added"}
        assert route_tenants == added | {rd.PLATFORM}
        assert d.exit_code == 1


def test_pr_side_without_config_is_not_computed(tmp_path, da_guard):
    base = _copy(tmp_path, "base")
    (tmp_path / "empty").mkdir()
    for pr in (tmp_path / "missing", tmp_path / "empty"):
        d = rd.compare(base, pr, AT, binary=da_guard)
        assert (d.served.status, d.routes.status) == ("not_computed", "not_computed")
        assert d.exit_code == 2


def test_tool_failure_on_the_base_side_still_blocks(tmp_path, da_guard, monkeypatch):
    """工具本身失敗不論哪一側都是 rc 2：base 側找不到 da-guard 不能降級成「沒有比對」。"""
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    real = rd.render_served

    def flaky(conf_d, at, *, binary=None, timeout=rd.DEFAULT_TIMEOUT):
        if Path(conf_d) == base:
            return real(conf_d, at, binary=str(tmp_path / "no-such-da-guard"), timeout=timeout)
        return real(conf_d, at, binary=binary, timeout=timeout)

    monkeypatch.setattr(rd, "render_served", flaky)
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert d.served.status == "not_computed" and "base side" in d.served.reason
    assert d.routes.status == "computed"
    assert d.exit_code == 2


def test_both_sides_broken_follows_the_pr_side(tmp_path, da_guard):
    base, pr = _copy(tmp_path, "base"), _copy(tmp_path, "pr")
    for side in (base, pr):
        (side / "zz-broken.yaml").write_text(_BROKEN, encoding="utf-8")
    d = rd.compare(base, pr, AT, binary=da_guard)
    assert d.served.status == "not_computed" and "PR side" in d.served.reason
    assert d.exit_code == 2


def test_generator_refusal_names_the_file_it_could_not_read(tmp_path, da_guard):
    """#1405：租戶檔變成目錄時，served-values 照樣算得出來（它只當那個租戶不見了），
    擋下來的只有產生器。報告要說出是哪個檔，不能只剩產生器最後那行通用警告。"""
    def to_dir(c: Path) -> None:
        (c / "db-a.yaml").unlink()
        (c / "db-a.yaml").mkdir()
    d = _diff(tmp_path, da_guard, to_dir)
    assert d.routes.status == "not_computed", d.routes
    # #3206 R7: the reason is da-guard's (kind + message), not a Python wording.
    assert "db-a.yaml: cannot be read as a config file (not_regular_file): a directory" \
        in d.routes.reason, d.routes.reason
    assert d.exit_code == 2


def test_generator_refusal_on_stdout_is_in_the_reason(monkeypatch, tmp_path):
    """產生器對「什麼都沒產生」的拒收寫在 stdout，stderr 最後一行只是 INFO：原因要帶到 stdout 那句。"""
    class P:
        returncode = 1
        stdout = "Config files: 1 read\nNo valid routes or inhibit rules generated.\n"
        stderr = ("  INFO: t: severity_dedup disabled, excluded from the severity "
                  "dedup inhibit rule\n")
    monkeypatch.setattr(rd.subprocess, "run", lambda *a, **k: P)
    with pytest.raises(rd.RenderError) as ei:
        rd.render_routes(tmp_path)
    assert ei.value.failure.kind == "config"
    assert "No valid routes or inhibit rules generated." in ei.value.failure.reason


def test_refusal_reads_only_the_fail_block():
    stderr = ("  WARN: skip a.yaml: x\nFAIL: 1 config file(s) could not be read:\n"
              "  a.yaml: is a directory\n  ⛔ Every tenant in a skipped file is ABSENT\n"
              "Done.\n  unrelated: indented line\n")
    assert rd._refusal(stderr) == "FAIL: 1 config file(s) could not be read:; a.yaml: is a directory"
    assert rd._refusal("no fail block\n") == ""


# ── 分類與比對的單元行為（不需 da-guard） ────────────────────────────


@pytest.mark.parametrize("err, kind", [
    (tv.ParseFailedError("t.yaml", ValueError("x"), []), "config"),
    (tv.ServedValuesError("exited 2", 2, "duplicate tenant"), "config"),
    (tv.ServedValuesError("exited 2", 2, "", stale=True), "tool"),
    (tv.ServedValuesError("bad json", 0, "", broken=True), "tool"),
    (tv.ServedValuesError("did not finish", None, ""), "tool"),
    (tv.ServedValuesError("killed", -9, ""), "tool"),
    (tv.DaGuardNotFoundError("no da-guard"), "tool"),
    (tv.ServedValuesError("exited 2", 2, "panic: runtime error: index out of range\n\ngoroutine 1 [running]:\n"), "tool"),
], ids=["parse-failed", "tree-rejected", "stale", "broken", "timeout", "signal", "missing", "go-panic"])
def test_served_failure_classification(monkeypatch, err, kind):
    def boom(*a, **k):
        raise err
    monkeypatch.setattr(tv, "load_served_tree", boom)
    with pytest.raises(rd.RenderError) as ei:
        rd.render_served("x", AT)
    assert ei.value.failure.kind == kind


@pytest.mark.parametrize("rc, stderr, kind", [
    (1, "t.yaml: failed to parse", "config"),
    (1, "Traceback (most recent call last):\n  File ...\nKeyError: 'x'", "tool"),
    (2, "ERROR: config directory not found", "tool"),
    (2, "ERROR: 1 routing-tree error(s) — nothing was generated, written or applied", "config"),
])
def test_generator_failure_classification(monkeypatch, tmp_path, rc, stderr, kind):
    class P:
        returncode, stdout = rc, ""
    P.stderr = stderr
    monkeypatch.setattr(rd.subprocess, "run", lambda *a, **k: P)
    with pytest.raises(rd.RenderError) as ei:
        rd.render_routes(tmp_path)
    assert ei.value.failure.kind == kind


def test_exit_code_table():
    ok, chg = rd.ViewResult("computed", ""), rd.ViewResult("computed", "", ("x",))
    nc, ncmp = rd.ViewResult("not_computed", "r"), rd.ViewResult("not_compared", "r")
    assert rd.RenderDiff(AT, ok, ok).exit_code == 0
    assert rd.RenderDiff(AT, chg, ok).exit_code == 1
    assert rd.RenderDiff(AT, ok, ncmp).exit_code == 1
    assert rd.RenderDiff(AT, ncmp, nc).exit_code == 2
    assert rd.RenderDiff(AT, chg, nc).exit_code == 2


def test_route_identity_is_the_matcher_path_not_the_receiver_name():
    """產生器替 receiver 改名不是「路由搬家」：同一 matcher 路徑只報 receiver 欄位變更。"""
    def cfg(recv):
        return {"route": {"receiver": "default", "routes": [
            {"matchers": ['tenant="a"'], "receiver": recv, "routes": [{"matchers": ['severity="critical"'], "receiver": recv}]},
            {"matchers": ['tenant="a"'], "receiver": "second"},
        ]}, "receivers": [{"name": "default"}, {"name": recv}, {"name": "second"}]}
    out = [c for c in rd.diff_routes(cfg("old"), cfg("new")) if isinstance(c, rd.RouteChange)]
    assert {(c.path, c.kind) for c in out} == {
        (('tenant="a"',), "changed"), (('tenant="a"', 'severity="critical"'), "changed")}
    assert all(c.tenant == "a" and set(c.changes) == {"receiver"} for c in out)
    # 第二個同 matcher 的兄弟節點以 #2 區分，沒有變更就不報
    assert ('tenant="a" #2',) in rd.flatten_routes(cfg("x"))


def test_the_route_standing_in_for_the_root_is_not_a_level_of_its_own():
    """With per-tenant enforced routing the merge puts the base's and the
    tenant routes under one matcher-less route to the root receiver (#2519):
    the same routes, not moved ones — no `""` step, no change reported."""
    flat = {"route": {"receiver": "d", "routes": [
        {"matchers": ['tenant="a"'], "receiver": "platform-enforced-a", "continue": True},
        {"matchers": ['team="db"'], "receiver": "db"},
        {"matchers": ['tenant="a"'], "receiver": "tenant-a"}]}}
    nested = {"route": {"receiver": "d", "routes": [
        {"matchers": ['tenant="a"'], "receiver": "platform-enforced-a", "continue": True},
        {"receiver": "d", "routes": [
            {"matchers": ['team="db"'], "receiver": "db"},
            {"matchers": ['tenant="a"'], "receiver": "tenant-a"}]}]}}
    assert rd.flatten_routes(nested) == rd.flatten_routes(flat)
    assert [c for c in rd.diff_routes(flat, nested) if isinstance(c, rd.RouteChange)] == []


def test_an_empty_same_receiver_route_before_a_sibling_is_a_level():
    """Not the last child, it takes every alert before its later siblings —
    a real delivery change, which the diff must report."""
    flat = {"route": {"receiver": "d", "routes": [
        {"matchers": ['team="db"'], "receiver": "db"}]}}
    shadowing = {"route": {"receiver": "d", "routes": [
        {"receiver": "d"},
        {"matchers": ['team="db"'], "receiver": "db"}]}}
    assert rd.flatten_routes(shadowing) != rd.flatten_routes(flat)
    assert [c for c in rd.diff_routes(flat, shadowing) if isinstance(c, rd.RouteChange)]


def test_control_a_matcher_less_route_to_another_receiver_is_a_level():
    cfg = {"route": {"receiver": "d", "routes": [{"receiver": "other", "routes": [
        {"matchers": ['team="db"'], "receiver": "db"}]}]}}
    assert ("", 'team="db"') in rd.flatten_routes(cfg)


def test_matcher_spelling_alone_is_no_change():
    """Alertmanager 讀成同一個 matcher 的寫法（空白、沒加引號）不算路由變更。"""
    def cfg(m):
        return {"route": {"receiver": "d", "routes": [{"matchers": [m, 'tenant="a"'], "receiver": "r"}]}}
    assert rd.diff_routes(cfg('severity="critical"'), cfg("severity = critical")) == []
    assert rd.diff_routes(cfg('severity="critical"'), cfg('severity="warning"')) != []  # 對照組


def test_inhibit_rules_compare_as_a_multiset_and_belong_to_their_tenant():
    rule = {"source_matchers": ['severity="critical"', 'tenant="a"'], "target_matchers": ['severity="warning"', 'tenant="a"'], "equal": ["alertname"]}
    plat = {"source_matchers": ['severity="critical"'], "target_matchers": ['severity="warning"'], "equal": ["alertname"]}
    base = {"route": {}, "inhibit_rules": [rule, plat]}
    pr = {"route": {}, "inhibit_rules": [plat, rule, rule]}
    out = [c for c in rd.diff_routes(base, pr) if isinstance(c, rd.InhibitChange)]
    assert [(c.tenant, c.kind) for c in out] == [("a", "added")]
    out = [c for c in rd.diff_routes(pr, {"route": {}, "inhibit_rules": []}) if isinstance(c, rd.InhibitChange)]
    assert sorted((c.tenant, c.kind) for c in out) == [(rd.PLATFORM, "removed"), ("a", "removed"), ("a", "removed")]


def _dedup(*excluded):
    from _grar_routes import build_dedup_inhibit_rules
    return {"route": {}, "inhibit_rules": build_dedup_inhibit_rules(list(excluded))}


def test_a_tenant_switching_dedup_off_owns_the_exclusion_list_change():
    """#3899: the same dedup rules for every tenant; `t-b` set to disable changes
    only their `tenant!~` list, and that change is t-b's, not the platform's.
    #4097: there are two such rules (alerts with a cluster label, alerts
    without), so the change shows once for each."""
    out = [c for c in rd.diff_routes(_dedup(), _dedup("t-b")) if isinstance(c, rd.InhibitChange)]
    assert [(c.tenant, c.kind) for c in out] == [("t-b", "removed"), ("t-b", "added")] * 2
    assert [c.rule["target_matchers"][-2:] for c in out if c.kind == "added"] == [
        ['tenant!~"t-b"', 'alert_source!="platform"']] * 2
    assert ([c.rule["equal"] for c in out if c.kind == "added"]
            == [["tenant", "metric_group", "da_cluster"], ["tenant", "metric_group"]])


def test_each_tenant_the_exclusion_list_gains_or_loses_owns_the_change():
    out = [c for c in rd.diff_routes(_dedup("t-a", "a.b"), _dedup("a.b", "t-c"))
           if isinstance(c, rd.InhibitChange)]
    assert sorted({c.tenant for c in out}) == ["t-a", "t-c"]
    assert sorted(c.kind for c in out) == ["added"] * 4 + ["removed"] * 4


def test_an_unchanged_exclusion_list_is_no_change():
    assert [c for c in rd.diff_routes(_dedup("t-b"), _dedup("t-b"))
            if isinstance(c, rd.InhibitChange)] == []


def test_the_dedup_rule_appearing_is_still_the_platforms():
    """No pair to compare against (the first tenant with dedup on): the rule
    names no tenant, so it stays the platform's."""
    out = [c for c in rd.diff_routes({"route": {}, "inhibit_rules": []}, _dedup())
           if isinstance(c, rd.InhibitChange)]
    assert [(c.tenant, c.kind) for c in out] == [(rd.PLATFORM, "added")] * 2


def test_a_non_literal_exclusion_is_not_attributed():
    base, pr = _dedup(), _dedup()
    pr["inhibit_rules"][0]["target_matchers"].append('tenant!~"t-.*"')
    out = [c for c in rd.diff_routes(base, pr) if isinstance(c, rd.InhibitChange)]
    assert [(c.tenant, c.kind) for c in out] == [(rd.PLATFORM, "removed"), (rd.PLATFORM, "added")]


@pytest.mark.parametrize("matcher, tenant", [
    ('tenant="db-a"', "db-a"), ("tenant=db-a", "db-a"), ('tenant =  "x"', "x"),
    ('tenant=~"db-.*"', None), ('tenant!="db-a"', None), ('tenants="db-a"', None),
])
def test_tenant_matcher(matcher, tenant):
    assert rd._tenant_of_matcher(matcher) == tenant


def test_generator_renders_no_tenant_routing_for_a_tree_without_tenants(tmp_path):
    """產生器對沒有租戶的樹回 0：#1211 缺口 2 起照樣寫出（只有 base 與平台
    路由），讀成沒有任何租戶內容的設定，不是工具失敗。"""
    (tmp_path / "_defaults.yaml").write_text("defaults:\n  x: 1\n", encoding="utf-8")
    cfg = rd.render_routes(tmp_path)
    names = [r["name"] for r in cfg["receivers"]]
    assert not [n for n in names if n.startswith(("tenant-", "platform-enforced"))], names
    assert [r["receiver"] for r in cfg["route"]["routes"]] == [
        "watchdog-heartbeat", "custom-alerts-firehose", "synthetic-receiver",
        "sentinel-sinkhole", "migrated-alerts-shadow"], cfg["route"]


def test_generator_is_found_beside_this_module():
    """repo 與 da-tools 映像（扁平）都把產生器放在本模組旁邊。"""
    assert rd.GENERATOR.is_file() and rd.GENERATOR.parent == Path(rd.__file__).resolve().parent
    assert sys.executable


def test_unserved_routing_value_as_written_is_masked():
    """`unserved` 照原文帶出路由鍵（例如寫錯的 `_routing` 是一段字串）：整段遮罩。"""
    def t(raw):
        return tv.TenantValues("a", {}, {}, {"_routing": raw, "x": raw}, {}, None, {}, {}, {})
    out = rd.diff_served({"a": t("url: https://h/SEKRET-1")}, {"a": t("url: https://h/SEKRET-2")})
    by_key = {c.key: (c.base, c.pr) for c in out}
    assert by_key["_routing"] == (rd.MASKED, rd.MASKED)
    assert by_key["x"] == ("url: https://h/SEKRET-1", "url: https://h/SEKRET-2")  # 對照：一般鍵照原值


def test_silence_made_open_ended_is_seen_by_the_served_comparison():
    """`time_boxes` 也在 served 比對裡：靜默改成無期限，送出的讀數不變，時效變了。"""
    def t(boxes):
        return {"a": tv.TenantValues("a", {"_silent_mode": ["warning"]}, {}, {}, {}, None, {}, {}, boxes)}
    boxed = {"_silent_mode": (tv.TimeBox("warning", "2027-01-01T00:00:00Z", False),)}
    out = rd.diff_served(t(boxed), t({}))
    assert [(c.field, c.key) for c in out] == [("time_boxes", "_silent_mode")]
