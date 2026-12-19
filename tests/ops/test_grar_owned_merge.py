"""#1211 缺口 2：三種輸出模式共用一個合併，base 只當來源（owner 裁決 C′＋S）。

背景：fragment 模式（不帶模式旗標）的檔頭叫 BYO 客戶把輸出「接在自己的路由
後面」，但平台的 4 條路由（Watchdog、custom 隔離、synthetic probe、sentinel
sinkhole）只在 `--output-configmap`／`--apply` 裡注入，而且必須排在最前面。
客戶自有一條 `severity="critical" → noc-pager` 時，照檔頭接上去的結果是：
Watchdog 進客戶預設頻道（dead-man's switch 收不到心跳）、租戶的 critical
custom 告警與 sentinel 叫醒客戶 NOC（#741 的隔離失效）。
`--output-configmap`／`--apply` 則反過來整個取代 `route.routes`，把客戶自有的
路由丟掉。

本檔釘住 owner 拍板的設計：

* fragment 模式移除；只帶 `-o`、或什麼模式都不帶 ⇒ 結束碼 2，不寫檔。
* 輸出 = merge(來源 base, conf.d)。base 是客戶自己的 config，不是本工具上一次
  的輸出（同 Prometheus Operator 的 input／generated Secret）：base 裡出現
  `tenant-*`／`platform-enforced*` receiver ⇒ 結束碼 1、不寫檔；`-o` 指向
  `--base-config` 本身 ⇒ 結束碼 2。
* 合併後順序：[平台 4 條 ＋ enforced NOC] → [客戶路由，原順序] →
  [租戶路由]（有 per-tenant enforced 時，客戶路由與租戶路由收在一條送往 root receiver 的上層路由底下）；客戶的 receiver、inhibit 原樣保留。
* `--apply` 以叢集 ConfigMap 的 `alertmanager.base.yml` 為來源（首次沒有時
  採用 `alertmanager.yml`），寫回時兩個 key 一起寫。
* `watchdog-heartbeat` 沒接 integration：WARN；有真實 base（`--base-config`，
  或 `--apply` 的叢集 config）且 `--strict` 時 ERROR、結束碼 1、不寫檔。

路由一律交給 Alertmanager 自己的路由引擎判（`amtool config routes test
--verify.receivers`，完全相等比對：多送、漏送、順序錯都非 0）。amtool 取得：
PATH 上的 `amtool` 優先，否則用 docker 跑部署 manifest 的 alertmanager image
（同 test_alertmanager_routing_correctness.py）；兩者都沒有則 skip——CI 的
`VIBE_REQUIRE_DOCKER=1` 由該檔的 presence guard 擋住靜默 skip。
租戶 id 都是 fixture 名稱（AGENTS.md NN-tenant-agnostic）。
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

#: 產生器以 judge 身分讀樹（#3206）；同 test_generate_routes_custom_firehose.py。
pytestmark = pytest.mark.usefixtures("judging_run")

import _grar_render as render  # noqa: E402
from _grar_parse import load_tenant_tree  # noqa: E402
from _grar_routes import generate_inhibit_rules, generate_routes  # noqa: E402
from test_alertmanager_amtool_validity import _AM_IMAGE, _DOCKER, ensure_am_image  # noqa: E402
from _kubectl_fake import run_from_argv as kubectl_from_argv  # noqa: E402  (#3539)

_GAR = (Path(__file__).resolve().parents[2] / "scripts" / "tools" / "ops"
        / "generate_alertmanager_routes.py")

# ── fixture tree ────────────────────────────────────────────────────

#: per-tenant enforced NOC（`{{tenant}}`）：每個租戶一條 continue:true 的
#: `platform-enforced-<t>`，沒有 tenant route 的租戶經代替 root 的上層路由回到 root receiver。
_DEFAULTS = textwrap.dedent("""\
    defaults:
      cpu_usage_percent: 80
    _routing_enforced:
      enabled: true
      receiver:
        type: webhook
        url: "https://noc.example.com/{{tenant}}"
""")
_TENANTS = {
    # 有 _routing ⇒ main tenant route（與 custom 子樹下的子路由）。
    "t-routed": textwrap.dedent("""\
        tenants:
          t-routed:
            _routing:
              receiver:
                type: webhook
                url: "https://tenant.example.com/hook"
    """),
    # 只有閾值 ⇒ 沒有 tenant route，經代替 root 的上層路由回到 root receiver。
    "t-thr": "tenants:\n  t-thr:\n    cpu_usage_percent: '85'\n",
}

#: 客戶自有的 Alertmanager：root 有預設頻道、一條 critical → NOC pager 的路由，
#: watchdog-heartbeat 接了 dead-man's switch，另有一條自己的 inhibit。
_CUSTOMER_BASE = textwrap.dedent("""\
    global:
      resolve_timeout: 5m
    route:
      receiver: cust-default
      group_by: [alertname, tenant]
      routes:
        - matchers: ['severity="critical"']
          receiver: noc-pager
        - matchers: ['team="db"']
          receiver: cust-db
    receivers:
      - name: cust-default
        webhook_configs:
          - url: https://cust.example.com/default
      - name: noc-pager
        webhook_configs:
          - url: https://cust.example.com/pager
      - name: cust-db
        webhook_configs:
          - url: https://cust.example.com/db
      - name: watchdog-heartbeat
        webhook_configs:
          - url: https://deadman.example.com/ping
    inhibit_rules:
      # #4355: an operator's own rule excludes migrated alerts too (--strict)
      - source_matchers: ['alertname="CustDown"', 'cluster=~".+"', 'da_migrated=""']
        target_matchers: ['alertname="CustDegraded"', 'cluster=~".+"']
        equal: [cluster]
""")
#: 同一份，但 watchdog-heartbeat 只有名字（沒有 integration）。
_BASE_WATCHDOG_UNWIRED = _CUSTOMER_BASE.replace(
    "  - name: watchdog-heartbeat\n    webhook_configs:\n"
    "      - url: https://deadman.example.com/ping\n",
    "  - name: watchdog-heartbeat\n")
assert _BASE_WATCHDOG_UNWIRED != _CUSTOMER_BASE

_PLATFORM_RECEIVERS = ("watchdog-heartbeat", "custom-alerts-firehose",
                       "synthetic-receiver", "sentinel-sinkhole",
                       "migrated-alerts-shadow")


def _tree(tmp_path: Path) -> Path:
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    for tid, body in _TENANTS.items():
        (d / f"{tid}.yaml").write_text(body, encoding="utf-8")
    return d


def _base(tmp_path: Path, text: str = _CUSTOMER_BASE, name: str = "base.yml") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _run(*argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-s", str(_GAR), *argv],
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=300)


def _emit_am(tmp_path: Path, conf_d: Path, base: Path, out_name: str = "am.yml",
             *extra: str) -> str:
    out = tmp_path / out_name
    proc = _run("--config-dir", str(conf_d), "--output-alertmanager",
                "--base-config", str(base), *extra, "-o", str(out))
    assert proc.returncode == 0, proc.stderr[-3000:]
    return out.read_text(encoding="utf-8")


def _generated(conf_d: Path) -> tuple[list[dict], list[dict], list[dict]]:
    tree = load_tenant_tree(str(conf_d))
    routes, receivers, _w = generate_routes(
        tree.routing_configs, enforced_routing=tree.enforced_routing,
        tenants=tree.dedup_configs)
    inhibit_rules, _w2 = generate_inhibit_rules(tree.dedup_configs)
    return routes, receivers, inhibit_rules


# ── amtool：Alertmanager 自己的路由引擎 ─────────────────────────────

_AMTOOL = shutil.which("amtool")


def _routes_test(am_yml: Path, labels: dict, expected: str) -> subprocess.CompletedProcess:
    tail = ["config", "routes", "test", f"--verify.receivers={expected}",
            *[f"{k}={v}" for k, v in sorted(labels.items())]]
    if _AMTOOL:
        return subprocess.run([_AMTOOL, *tail[:3], f"--config.file={am_yml}", *tail[3:]],
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=120)
    if not _DOCKER:
        pytest.skip("neither amtool on PATH nor docker — routing needs Alertmanager's own engine")
    ensure_am_image()
    am_yml.parent.chmod(0o755)
    am_yml.chmod(0o644)
    return subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "amtool",
         "-v", f"{am_yml.parent.as_posix()}:/etc/alertmanager", _AM_IMAGE,
         *tail[:3], f"--config.file=/etc/alertmanager/{am_yml.name}", *tail[3:]],
        capture_output=True, text=True, encoding="utf-8", timeout=300)


#: (labels, 預期 receiver 序列)。每列都對應規格裡的一條主張。
_DELIVERIES = [
    # Watchdog 進 dead-man's switch，不進客戶預設頻道或 NOC。
    ({"alertname": "Watchdog", "severity": "none"}, "watchdog-heartbeat"),
    ({"alertname": "Watchdog", "severity": "critical"}, "watchdog-heartbeat"),
    # 租戶的 critical custom 告警留在 custom 隔離子樹，不叫醒客戶 NOC（#741）。
    ({"alertname": "QHigh", "component": "custom", "tenant": "t-routed",
      "severity": "critical"}, "tenant-t-routed"),
    ({"alertname": "QHigh", "component": "custom", "tenant": "t-thr",
      "severity": "critical"}, "custom-alerts-firehose"),
    # sentinel 進 sinkhole，不 page 人。
    ({"alertname": "TenantSilentWarning", "component": "sentinel",
      "tenant": "t-routed", "severity": "critical"}, "sentinel-sinkhole"),
    # enforced NOC 在客戶路由之前（continue:true）；客戶路由在租戶路由之前。
    ({"alertname": "CpuHigh", "tenant": "t-routed", "severity": "critical"},
     "platform-enforced-t-routed,noc-pager"),
    ({"alertname": "CpuHigh", "tenant": "t-routed", "severity": "warning"},
     "platform-enforced-t-routed,tenant-t-routed"),
    # 沒有 tenant route 的租戶：經代替 root 的上層路由回到客戶的 root receiver（#2519）。
    ({"alertname": "CpuHigh", "tenant": "t-thr", "severity": "warning"},
     "platform-enforced-t-thr,cust-default"),
    # 客戶自己的告警照客戶路由走。
    ({"alertname": "DbDown", "team": "db", "severity": "warning"}, "cust-db"),
    ({"alertname": "Other", "severity": "info"}, "cust-default"),
]


@pytest.mark.parametrize("labels,expected", _DELIVERIES,
                         ids=[f"{d[0]['alertname']}-{d[0].get('severity')}-"
                              f"{d[0].get('tenant', d[0].get('team', '-'))}"
                              for d in _DELIVERIES])
def test_alertmanager_routes_each_alert_where_the_spec_says(tmp_path, labels, expected):
    am = tmp_path / "out"
    am.mkdir()
    (am / "alertmanager.yml").write_text(
        _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path)), encoding="utf-8")
    r = _routes_test(am / "alertmanager.yml", labels, expected)
    assert r.returncode == 0, (f"{labels} did not resolve to [{expected}]\n"
                               f"{r.stdout}\n{r.stderr}")


#: 客戶的 critical 路由帶 `continue: true`（例如雙軌期的上層路由）。
_CONTINUE_BASE = _CUSTOMER_BASE.replace(
    "    - matchers: ['severity=\"critical\"']\n      receiver: noc-pager\n",
    "    - matchers: ['severity=\"critical\"']\n      receiver: noc-pager\n"
    "      continue: true\n")
assert _CONTINUE_BASE != _CUSTOMER_BASE

#: Alertmanager 的 root 只在「沒有任何子路由命中」時才送；客戶自己 continue:true 的
#: 路由命中也算。沒有 tenant route 的租戶不能因為 enforced 路由而多收一份 root。
_CONTINUE_DELIVERIES = [
    ({"alertname": "CpuHigh", "tenant": "t-thr", "severity": "critical"},
     "platform-enforced-t-thr,noc-pager"),
    ({"alertname": "CpuHigh", "tenant": "t-thr", "severity": "warning"},
     "platform-enforced-t-thr,cust-default"),
    ({"alertname": "CpuHigh", "tenant": "t-routed", "severity": "critical"},
     "platform-enforced-t-routed,noc-pager,tenant-t-routed"),
    ({"alertname": "NodeDown", "severity": "critical"}, "noc-pager"),
    ({"alertname": "Other", "severity": "info"}, "cust-default"),
]


@pytest.mark.parametrize("labels,expected", _CONTINUE_DELIVERIES,
                         ids=[f"{d[0]['alertname']}-{d[0].get('severity')}-"
                              f"{d[0].get('tenant', '-')}" for d in _CONTINUE_DELIVERIES])
def test_a_customer_continue_route_does_not_add_a_root_delivery(tmp_path, labels, expected):
    am = tmp_path / "out"
    am.mkdir()
    (am / "alertmanager.yml").write_text(
        _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, _CONTINUE_BASE)), encoding="utf-8")
    r = _routes_test(am / "alertmanager.yml", labels, expected)
    assert r.returncode == 0, (f"{labels} did not resolve to [{expected}]\n"
                               f"{r.stdout}\n{r.stderr}")


def test_control_amtool_rejects_a_wrong_expectation(tmp_path):
    """反例控制組：預期錯時 amtool 必須非 0，否則上面全綠沒有意義。"""
    am = tmp_path / "out"
    am.mkdir()
    (am / "alertmanager.yml").write_text(
        _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path)), encoding="utf-8")
    r = _routes_test(am / "alertmanager.yml", {"alertname": "Watchdog"}, "cust-default")
    assert r.returncode != 0, r.stdout


# ── 結構：保留、順序、冪等 ──────────────────────────────────────────

def _routes_of(am_text: str) -> list[dict]:
    return render.alertmanager_reading(am_text)["route"]["routes"]


def _below_enforced(routes: list[dict]) -> dict:
    """The one route after the enforced routes that plays the root (#2519)."""
    [below] = [r for r in routes if "matchers" not in r]
    assert routes[-1] is below, routes
    return below


def test_customer_routes_are_kept_in_order_between_enforced_and_tenant_routes(tmp_path):
    """Top level: platform routes, enforced routes, then ONE matcher-less
    route to the root receiver holding the customer's routes (in order,
    unchanged) and then the tenant routes."""
    routes = _routes_of(_emit_am(tmp_path, _tree(tmp_path), _base(tmp_path)))
    receivers = [r.get("receiver") for r in routes]
    assert receivers[:len(_PLATFORM_RECEIVERS)] == list(_PLATFORM_RECEIVERS), receivers
    assert all(str(r).startswith("platform-enforced") for r in receivers[len(_PLATFORM_RECEIVERS):-1]), receivers
    below = _below_enforced(routes)
    assert below["receiver"] == "cust-default"
    children = [r.get("receiver") for r in below["routes"]]
    assert children[:2] == ["noc-pager", "cust-db"], children
    assert children[2:] and all(c.startswith("tenant-") for c in children[2:]), children
    # the customer's routes come back exactly as written (as Alertmanager reads them)
    assert below["routes"][0] == {"matchers": ['severity="critical"'], "receiver": "noc-pager"}
    assert below["routes"][1] == {"matchers": ['team="db"'], "receiver": "cust-db"}


def test_without_per_tenant_enforced_routes_the_tree_stays_flat(tmp_path):
    """Control: no `{{tenant}}` enforced routing ⇒ nothing takes the root's
    place, so no extra level."""
    conf_d = _tree(tmp_path)
    (conf_d / "_defaults.yaml").write_text("defaults:\n  cpu_usage_percent: 80\n",
                                           encoding="utf-8")
    routes = _routes_of(_emit_am(tmp_path, conf_d, _base(tmp_path)))
    assert all("matchers" in r for r in routes), routes
    assert [r.get("receiver") for r in routes][len(_PLATFORM_RECEIVERS):len(_PLATFORM_RECEIVERS) + 2] == ["noc-pager", "cust-db"]


def test_the_customer_receivers_and_inhibit_rules_are_kept(tmp_path):
    am = render.alertmanager_reading(_emit_am(tmp_path, _tree(tmp_path), _base(tmp_path)))
    by_name = {r["name"]: r for r in am["receivers"]}
    for name in ("cust-default", "noc-pager", "cust-db"):
        assert name in by_name, sorted(by_name)
    # the base's richer platform receiver wins over the name-only placeholder
    assert by_name["watchdog-heartbeat"]["webhook_configs"][0]["url"] == \
        "https://deadman.example.com/ping"
    cust_inhibits = [r for r in am["inhibit_rules"]
                     if 'alertname="CustDown"' in r.get("source_matchers", [])]
    assert len(cust_inhibits) == 1, am["inhibit_rules"]
    assert am["global"]["resolve_timeout"] == "5m"


def test_the_same_source_renders_the_same_output(tmp_path):
    conf_d = _tree(tmp_path)
    first = _emit_am(tmp_path, conf_d, _base(tmp_path), "first.yml")
    second = _emit_am(tmp_path, conf_d, _base(tmp_path), "second.yml")
    assert second == first


def _without_header(text: str) -> str:
    assert text.startswith(render.GENERATED_OUTPUT_HEADER), text[:200]
    return text[len(render.GENERATED_OUTPUT_HEADER):]


def test_feeding_the_output_back_as_the_base_is_refused(tmp_path):
    """The base is a source: an earlier output (it holds `tenant-*` /
    `platform-enforced*` receivers) is refused, rc 1, nothing written —
    by its receivers, so also with the header line gone (an older output)."""
    conf_d = _tree(tmp_path)
    first = _without_header(_emit_am(tmp_path, conf_d, _base(tmp_path), "first.yml"))
    out = tmp_path / "second.yml"
    proc = _run("--config-dir", str(conf_d), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, first, "base2.yml")), "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert "not an earlier output of this tool" in proc.stderr, proc.stderr[-3000:]
    assert "'tenant-t-routed'" in proc.stderr and "'platform-enforced-t-thr'" in proc.stderr
    assert not out.exists()


def test_writing_the_output_over_the_source_is_a_caller_error(tmp_path):
    base = _base(tmp_path)
    before = base.read_bytes()
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(base), "-o", str(base))
    assert proc.returncode == 2, proc.stderr[-3000:]
    assert "names the --base-config file itself" in proc.stderr
    assert base.read_bytes() == before, "the source was overwritten"


def test_a_removed_tenant_leaves_nothing_behind(tmp_path):
    """Rendered again from the same source after a tenant is removed: none of
    its routes, receivers or inhibit rules remain."""
    conf_d = _tree(tmp_path)
    first = _emit_am(tmp_path, conf_d, _base(tmp_path), "first.yml")
    assert "tenant-t-routed" in first
    (conf_d / "t-routed.yaml").unlink()
    second = _emit_am(tmp_path, conf_d, _base(tmp_path), "second.yml")
    assert "t-routed" not in second, "a removed tenant survived"
    # ...and the customer's own content is still there
    assert "noc-pager" in second and "CustDown" in second


def test_output_configmap_carries_the_same_alertmanager_yml(tmp_path):
    conf_d = _tree(tmp_path)
    am_text = _emit_am(tmp_path, conf_d, _base(tmp_path))
    cm = tmp_path / "cm.yaml"
    proc = _run("--config-dir", str(conf_d), "--output-configmap",
                "--base-config", str(_base(tmp_path)), "-o", str(cm))
    assert proc.returncode == 0, proc.stderr[-3000:]
    assert render.emitted_alertmanager_yml(cm.read_text(encoding="utf-8")) == am_text


def test_the_apply_merge_keeps_the_cluster_routes_too(tmp_path):
    """`--apply` 從「整個取代 route.routes」改為同一個合併：來源的客戶路由保留，
    且結果與 --output-alertmanager 對同一份 base 的輸出相同。"""
    conf_d = _tree(tmp_path)
    routes, receivers, inhibit_rules = _generated(conf_d)
    existing = render.alertmanager_reading(_CUSTOMER_BASE)
    merged = render.merge_generated(existing, routes, receivers, inhibit_rules)
    emitted = render.alertmanager_reading(_emit_am(tmp_path, conf_d, _base(tmp_path)))
    assert render.alertmanager_reading(
        yaml.dump(merged, default_flow_style=False, allow_unicode=True,
                  sort_keys=False)) == emitted


def test_a_customer_tenant_route_is_kept_whatever_its_spelling(tmp_path):
    """客戶寫 `tenant = "t-routed"` 送到自己的 receiver：來源裡的路由一律是
    客戶的，原樣保留（da-read 正規化 matcher 寫法）。"""
    base = _CUSTOMER_BASE.replace(
        "    - matchers: ['team=\"db\"']\n",
        "    - matchers: ['tenant = \"t-routed\"']\n"
        "      receiver: cust-db\n"
        "    - matchers: ['team=\"db\"']\n")
    assert base != _CUSTOMER_BASE
    routes = _below_enforced(_routes_of(
        _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, base))))["routes"]
    assert {"matchers": ['tenant="t-routed"'], "receiver": "cust-db"} in routes


# ── CLI：沒有模式就沒有輸出 ─────────────────────────────────────────

@pytest.mark.parametrize("argv", [["-o", "OUT"], [], ["--dry-run"]],
                         ids=["only-o", "bare", "dry-run-only"])
def test_no_mode_flag_is_a_caller_error_and_writes_nothing(tmp_path, argv):
    out = tmp_path / "routes.yaml"
    proc = _run("--config-dir", str(_tree(tmp_path)),
                *[str(out) if a == "OUT" else a for a in argv])
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-2000:])
    assert "--output-alertmanager" in proc.stderr, proc.stderr[-2000:]
    assert not out.exists()
    assert "route:" not in proc.stdout, "a fragment still reached stdout"


def test_render_output_is_gone():
    assert not hasattr(render, "render_output")


# ── watchdog-heartbeat 沒接 integration ────────────────────────────

def _watchdog_lines(proc: subprocess.CompletedProcess) -> list[str]:
    return [ln for ln in proc.stderr.splitlines()
            if "watchdog-heartbeat" in ln and "integration" in ln]


def test_unwired_watchdog_with_a_base_config_is_an_error_under_strict(tmp_path):
    out = tmp_path / "am.yml"
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, _BASE_WATCHDOG_UNWIRED)),
                "--strict", "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    [line] = _watchdog_lines(proc)
    assert line.startswith("ERROR:"), line
    assert not out.exists(), "a refused config was written"


def test_unwired_watchdog_without_strict_is_a_warning_and_is_written(tmp_path):
    out = tmp_path / "am.yml"
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, _BASE_WATCHDOG_UNWIRED)),
                "-o", str(out))
    assert proc.returncode == 0, proc.stderr[-3000:]
    [line] = _watchdog_lines(proc)
    assert line.startswith("WARN:"), line
    assert out.is_file()


def test_the_built_in_base_is_unwired_by_design_so_strict_only_warns(tmp_path):
    """內建 base 本來就沒接；CI 的 --strict 不能因此壞掉。"""
    out = tmp_path / "cm.yaml"
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-configmap",
                "--strict", "-o", str(out))
    assert proc.returncode == 0, proc.stderr[-3000:]
    [line] = _watchdog_lines(proc)
    assert line.startswith("WARN:"), line


def test_control_a_wired_watchdog_reports_nothing(tmp_path):
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(_base(tmp_path)), "--strict",
                "-o", str(tmp_path / "am.yml"))
    assert proc.returncode == 0, proc.stderr[-3000:]
    assert _watchdog_lines(proc) == []


# ── --apply：叢集 ConfigMap 的 alertmanager.base.yml 是來源 ────────────

class _Calls(list):
    """Every kubectl argv, in order; ``stdin`` maps a call's index to the
    manifest it was handed (#3900: --apply sends it on stdin)."""
    def __init__(self):
        super().__init__()
        self.stdin: dict[int, str] = {}


_NO_MANAGED_FIELDS = object()


def _fake_cluster(monkeypatch, am_yml: str, base_yml: str | None = None,
                  managers: "list | object" = (), *, operation: str = "Apply",
                  key: str = "alertmanager.yml", extra: "dict | None" = None) -> _Calls:
    """A cluster whose ConfigMap holds *am_yml* (and *base_yml*); each of
    *managers* owns its `data.<key>` by *operation* (managedFields, #3900);
    `_NO_MANAGED_FIELDS`: the object carries none. *extra* is merged into
    the object (labels, other keys, a resourceVersion…)."""
    calls = _Calls()
    data = {"alertmanager.yml": am_yml}
    if base_yml is not None:
        data["alertmanager.base.yml"] = base_yml
    obj = {"apiVersion": "v1", "kind": "ConfigMap",
           "metadata": {"name": "alertmanager-config", "namespace": "monitoring"}, "data": data}
    if managers is not _NO_MANAGED_FIELDS:
        obj["metadata"]["managedFields"] = [
            {"manager": m, "operation": operation, "fieldsV1": {"f:data": {f"f:{key}": {}}}}
            for m in managers]
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(obj.get(k), dict):
            obj[k] = {**obj[k], **v}
        else:
            obj[k] = v

    def fake(argv, *, timeout, stdin_text=None):
        if stdin_text is not None:
            calls.stdin[len(calls)] = stdin_text
        calls.append(list(argv))
        out = json.dumps(obj) if argv[:2] == ["kubectl", "get"] else ""
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    monkeypatch.setattr(render, "_run_binary", fake)
    monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
    return calls


def _apply(tmp_path, *extra) -> int:
    import generate_alertmanager_routes as gar
    conf_d = tmp_path / "conf.d"
    if not conf_d.is_dir():
        _tree(tmp_path)
    try:
        gar.main(["--config-dir", str(conf_d), "--apply", "--yes", *extra])
    except SystemExit as exc:
        return exc.code
    return 0


def _replaced(calls: _Calls) -> dict:
    """The object `kubectl replace -f -` was handed on stdin (#3900)."""
    [i] = [n for n, c in enumerate(calls) if c[:2] == ["kubectl", "replace"]]
    return yaml.safe_load(calls.stdin[i])


def _created(calls: _Calls) -> dict[str, str]:
    """The `data` of that object, as kubectl reads it."""
    [i] = [n for n, c in enumerate(calls) if c[:2] == ["kubectl", "replace"]]
    return render.emitted_configmap_data(calls.stdin[i])


def test_apply_adopts_the_cluster_config_as_the_source_then_keeps_it(tmp_path, monkeypatch, capsys):
    """First --apply (no base key): the running alertmanager.yml is the
    source; the ConfigMap then holds the output AND that source."""
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE)
    assert _apply(tmp_path) == 0, capsys.readouterr().err[-3000:]
    keys = _created(calls)
    assert keys["alertmanager.base.yml"] == _CUSTOMER_BASE
    out = render.alertmanager_reading(keys["alertmanager.yml"])
    assert "tenant-t-routed" in {r["name"] for r in out["receivers"]}


def test_apply_renders_from_the_base_key_not_from_its_own_output(tmp_path, monkeypatch, capsys):
    """Second --apply: alertmanager.yml is the previous output; the source is
    the base key, and the new output equals a render from that source."""
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE)
    assert _apply(tmp_path) == 0
    first = _created(calls)
    capsys.readouterr()
    calls2 = _fake_cluster(monkeypatch, first["alertmanager.yml"], first["alertmanager.base.yml"])
    assert _apply(tmp_path) == 0, capsys.readouterr().err[-3000:]
    second = _created(calls2)
    assert second == first


def test_apply_refuses_a_cluster_config_that_is_already_an_output(tmp_path, monkeypatch, capsys):
    """No base key, but alertmanager.yml already holds generated routing (an
    older --apply): there is no source to render from — refused, nothing
    applied."""
    conf_d = _tree(tmp_path)
    generated = _without_header(_emit_am(tmp_path, conf_d, _base(tmp_path)))
    calls = _fake_cluster(monkeypatch, generated)
    assert _apply(tmp_path) == 1
    assert "not an earlier output of this tool" in capsys.readouterr().err
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


@pytest.mark.parametrize("base,strict,rc,level", [
    (_BASE_WATCHDOG_UNWIRED, True, 1, "ERROR:"),
    (_BASE_WATCHDOG_UNWIRED, False, 0, "WARN:"),
    (_CUSTOMER_BASE, True, 0, None),
], ids=["unwired-strict", "unwired", "wired-strict"])
def test_apply_judges_the_clusters_watchdog_receiver(tmp_path, monkeypatch, capsys,
                                                     base, strict, rc, level):
    calls = _fake_cluster(monkeypatch, base)
    code = _apply(tmp_path, *(["--strict"] if strict else []))
    err = capsys.readouterr().err
    assert code == rc, err[-3000:]
    applied = [c for c in calls if c[:2] == ["kubectl", "replace"]]
    assert bool(applied) is (rc == 0), calls
    lines = [ln for ln in err.splitlines()
             if "watchdog-heartbeat" in ln and "integration" in ln]
    if level is None:
        assert lines == [], lines
    else:
        [line] = lines
        assert line.startswith(level), line


# ── root 的位置與來源：客戶自己的路由、root receiver 改名、空樹 ────────

def test_a_customer_tenant_route_to_the_root_receiver_is_kept(tmp_path):
    """An operator's own `tenant="x"` → root route is the operator's, kept
    where it was — for a tenant in conf.d and for one that is not."""
    base = _CUSTOMER_BASE.replace(
        "  routes:\n",
        "  routes:\n"
        "    - matchers: ['tenant=\"t-thr\"']\n"
        "      receiver: cust-default\n"
        "    - matchers: ['tenant = \"t-gone\"']\n"
        "      receiver: cust-default\n", 1)
    assert base != _CUSTOMER_BASE
    am_text = _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, base))
    routes = _below_enforced(render.alertmanager_reading(am_text)["route"]["routes"])["routes"]
    cust_at = [i for i, r in enumerate(routes) if r.get("receiver") == "noc-pager"][0]
    assert routes[cust_at - 2:cust_at] == [
        {"matchers": ['tenant="t-thr"'], "receiver": "cust-default"},
        {"matchers": ['tenant="t-gone"'], "receiver": "cust-default"}], routes
    am = tmp_path / "out"
    am.mkdir()
    (am / "alertmanager.yml").write_text(am_text, encoding="utf-8")
    # the customer's route takes t-thr's critical alert before its noc-pager route
    r = _routes_test(am / "alertmanager.yml",
                     {"alertname": "CpuHigh", "tenant": "t-thr", "severity": "critical"},
                     "platform-enforced-t-thr,cust-default")
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_renamed_root_receiver_moves_the_roots_place_with_it(tmp_path):
    """The source's root receiver renamed: the route that plays the root is
    rendered from the source, so it names the new root."""
    renamed = _CUSTOMER_BASE.replace("  receiver: cust-default\n  group_by",
                                     "  receiver: noc-pager\n  group_by", 1)
    assert renamed != _CUSTOMER_BASE
    am = render.alertmanager_reading(
        _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, renamed)))
    assert _below_enforced(am["route"]["routes"])["receiver"] == "noc-pager"


@pytest.mark.parametrize("keep_enforced", [True, False],
                         ids=["enforced-left:no-valid-routes", "nothing-left:no-tenants"])
def test_an_output_mode_on_an_empty_tree_writes_the_source_and_platform_routes(
        tmp_path, keep_enforced):
    """With no tenant left an output mode still writes (the source plus the
    platform routes) — the output is always a render of (source, conf.d).
    Both early exits: `_routing_enforced` still declared (no route generated)
    and nothing routable declared at all (no tenants found)."""
    conf_d = _tree(tmp_path)
    for t in _TENANTS:
        (conf_d / f"{t}.yaml").unlink()
    if not keep_enforced:
        (conf_d / "_defaults.yaml").write_text(
            "defaults:\n  cpu_usage_percent: 80\n", encoding="utf-8")
    out = _emit_am(tmp_path, conf_d, _base(tmp_path), "empty.yml")
    assert "tenant-" not in out and "platform-enforced" not in out, out
    assert "watchdog-heartbeat" in out and "noc-pager" in out and "CustDown" in out


def test_control_apply_keeps_refusing_an_empty_tree(tmp_path, monkeypatch, capsys):
    """--apply keeps the early exit on an empty tree (a wrong --config-dir
    must not strip the cluster's routing): nothing is applied."""
    import generate_alertmanager_routes as gar
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE)
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text("defaults:\n  cpu_usage_percent: 80\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        gar.main(["--config-dir", str(d), "--apply", "--yes"])
    assert exc.value.code == 0
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


def test_a_base_that_carries_the_platform_routes_gets_each_once(tmp_path):
    """The platform's own base (k8s/03-monitoring) writes the four platform
    routes itself; they are the platform's, emitted canonically once, first."""
    base = _CUSTOMER_BASE.replace(
        "  routes:\n",
        "  routes:\n"
        "    - matchers: ['alertname=\"Watchdog\"']\n"
        "      receiver: watchdog-heartbeat\n"
        "    - matchers: ['component=\"sentinel\"']\n"
        "      receiver: sentinel-sinkhole\n", 1)
    base = base.replace("receivers:\n", "receivers:\n  - name: sentinel-sinkhole\n", 1)
    routes = _routes_of(_emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, base)))
    receivers = [r.get("receiver") for r in routes]
    for name in _PLATFORM_RECEIVERS:
        assert receivers.count(name) == 1, receivers
    assert receivers[:len(_PLATFORM_RECEIVERS)] == list(_PLATFORM_RECEIVERS), receivers


def test_a_gitops_configmap_carries_its_source_so_apply_can_take_over(
        tmp_path, monkeypatch, capsys):
    """--output-configmap writes the source beside the output (the pair
    --apply keeps); --apply on that ConfigMap then renders from the source
    and produces the same output — not a refusal of its own output."""
    conf_d = _tree(tmp_path)
    cm = tmp_path / "cm.yaml"
    proc = _run("--config-dir", str(conf_d), "--output-configmap",
                "--base-config", str(_base(tmp_path)), "-o", str(cm))
    assert proc.returncode == 0, proc.stderr[-3000:]
    data = yaml.safe_load(cm.read_text(encoding="utf-8"))["data"]
    assert render.alertmanager_reading(data["alertmanager.base.yml"]) == \
        render.alertmanager_reading(_CUSTOMER_BASE)
    calls = _fake_cluster(monkeypatch, data["alertmanager.yml"], data["alertmanager.base.yml"])
    assert _apply(tmp_path) == 0, capsys.readouterr().err[-3000:]
    applied = _created(calls)
    assert render.alertmanager_reading(applied["alertmanager.yml"]) == \
        render.alertmanager_reading(data["alertmanager.yml"])


# ── 盲審 F1／F3／F4：來源判準不只靠 receiver 名稱 ─────────────────────

#: 沒有任何 _routing／_routing_enforced 的樹：輸出裡沒有 tenant-*／
#: platform-enforced* receiver，只有每租戶的 dedup inhibit。
_ROUTELESS_DEFAULTS = "defaults:\n  cpu_usage_percent: 80\n"


def _routeless_tree(tmp_path: Path) -> Path:
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text(_ROUTELESS_DEFAULTS, encoding="utf-8")
    (d / "t-thr.yaml").write_text(_TENANTS["t-thr"], encoding="utf-8")
    return d


def test_every_output_says_it_is_an_output_and_the_source_does_not(tmp_path):
    conf_d = _tree(tmp_path)
    out = _emit_am(tmp_path, conf_d, _base(tmp_path))
    assert out.splitlines()[0].startswith(render.GENERATED_OUTPUT_MARKER), out[:300]
    cm = _run("--config-dir", str(conf_d), "--output-configmap",
              "--base-config", str(_base(tmp_path)))
    assert cm.returncode == 0, cm.stderr[-3000:]
    data = yaml.safe_load(cm.stdout)["data"]
    assert data["alertmanager.yml"] == out
    assert render.GENERATED_OUTPUT_MARKER not in data["alertmanager.base.yml"]


def test_a_routeless_output_fed_back_is_refused(tmp_path):
    """F1：沒有 tenant-* receiver 的輸出（只有 dedup inhibit）餵回去也拒收 ——
    否則 inhibit 每跑一次多一份、刪掉的租戶規則留著。"""
    conf_d = _routeless_tree(tmp_path)
    first = _emit_am(tmp_path, conf_d, _base(tmp_path), "first.yml")
    assert not any(render.is_generated_receiver_name(r["name"])
                   for r in yaml.safe_load(first)["receivers"]), "前提：沒有產生的 receiver"
    out = tmp_path / "second.yml"
    proc = _run("--config-dir", str(conf_d), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, first, "base2.yml")), "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert "is an output of da-tools generate-routes" in proc.stderr, proc.stderr[-3000:]
    assert not out.exists()


def test_a_routeless_output_without_its_marker_fed_back_is_refused(tmp_path):
    """#3899：上面那條路徑的 marker 被刪掉時（舊輸出、或手動整理過），輸出裡
    沒有任何產生的 receiver，以往會被當成來源收下、dedup 規則再併進一次。
    現在 base 裡的 dedup 規則本身就拒收（rc 1、不寫檔）。"""
    conf_d = _routeless_tree(tmp_path)
    first = _without_header(_emit_am(tmp_path, conf_d, _base(tmp_path), "first.yml"))
    assert render.GENERATED_OUTPUT_MARKER not in first
    out = tmp_path / "second.yml"
    proc = _run("--config-dir", str(conf_d), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, first, "base2.yml")), "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert "holds the route generator's own severity dedup rule(s)" in proc.stderr, \
        proc.stderr[-3000:]
    assert not out.exists()


_PER_TENANT_DEDUP = ("  - source_matchers: ['severity=\"critical\"', 'metric_group=~\".+\"',"
                     " 'tenant=\"t-thr\"']\n"
                     "    target_matchers: ['severity=\"warning\"', 'metric_group=~\".+\"',"
                     " 'tenant=\"t-thr\"']\n"
                     "    equal: [metric_group]\n")
#: The generator's own rule (#3899) in legacy match maps, and with several
#: matchers in one element and an exclusion list: still its shape.
_LEGACY_MAP_DEDUP = ("  - source_match: {severity: critical}\n"
                     "    source_match_re: {metric_group: '.+', tenant: '.+'}\n"
                     "    target_match: {severity: warning}\n"
                     "    target_match_re: {metric_group: '.+', tenant: '.+'}\n"
                     "    equal: [tenant, metric_group]\n")
_MULTI_DEDUP = ("  - source_matchers: ['severity=\"critical\",metric_group=~\".+\",tenant=~\".+\"']\n"
                "    target_matchers: ['{tenant!~\"t-off\", severity=\"warning\"}',"
                " 'metric_group=~\".+\"', 'tenant=~\".+\"']\n"
                "    equal: [metric_group, tenant]\n")


@pytest.mark.parametrize("mode", ["--output-alertmanager", "--output-configmap"])
@pytest.mark.parametrize("rule", [_PER_TENANT_DEDUP, _LEGACY_MAP_DEDUP, _MULTI_DEDUP],
                         ids=["pre-3899-per-tenant", "legacy-match-maps",
                              "several-matchers-in-one-element"])
def test_a_dedup_rule_in_the_base_is_refused(tmp_path, mode, rule):
    """#3899：dedup 規則只由產生器從 conf.d 產生。base 裡手寫的一條會被原樣
    併進輸出，`disable` 的租戶照樣被 dedup——所以拒收：rc 1、不寫檔、
    訊息指出是哪一條、該怎麼改。"""
    base = _CUSTOMER_BASE + rule
    out = tmp_path / "o.yml"
    proc = _run("--config-dir", str(_tree(tmp_path)), mode,
                "--base-config", str(_base(tmp_path, base)), "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert "own severity dedup rule(s) (inhibit_rules[1])" in proc.stderr, \
        proc.stderr[-3000:]
    assert "Remove them from the base config" in proc.stderr
    assert not out.exists()


@pytest.mark.parametrize("base_key", [True, False], ids=["base-key", "first-apply"])
def test_apply_refuses_a_cluster_source_with_a_dedup_rule(tmp_path, monkeypatch, capsys,
                                                           base_key):
    """#3899 on --apply: the source is the cluster's, so the remedy names the
    ConfigMap and its `alertmanager.base.yml` key, and nothing is applied."""
    source = _CUSTOMER_BASE + _PER_TENANT_DEDUP
    calls = (_fake_cluster(monkeypatch, _CUSTOMER_BASE, base_yml=source) if base_key
             else _fake_cluster(monkeypatch, source))
    assert _apply(tmp_path) == 1
    err = capsys.readouterr().err
    assert "own severity dedup rule(s) (inhibit_rules[1])" in err, err[-3000:]
    assert "the source in ConfigMap monitoring/alertmanager-config" in err, err[-3000:]
    assert "delete those rules from the source under the ConfigMap's " \
           "'alertmanager.base.yml' key" in err, err[-3000:]
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


def test_an_operators_own_broader_policy_in_the_base_is_kept(tmp_path):
    """#3899 (owner decision B): only the generator's own shapes are refused.
    An operator's rule — here a tenant's critical muting all its warnings —
    is operator policy: not judged, merged as written, even though it mutes
    what `_severity_dedup: disable` would let through. (`alert_source=""`
    keeps it off platform alerts, which a different invariant requires.)"""
    policy = ("  - source_matchers: ['severity=\"critical\"', 'tenant=~\".+\"']\n"
              "    target_matchers: ['severity=\"warning\"', 'tenant=~\".+\"', 'alert_source=\"\"']\n"
              "    equal: [tenant]\n")
    out = _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, _CUSTOMER_BASE + policy))
    rules = yaml.safe_load(out)["inhibit_rules"]
    # The output is Alertmanager's reading (matchers sorted): compare as sets.
    kept = [r for r in rules if r.get("equal") == ["tenant"]
            and set(r["source_matchers"]) == {'severity="critical"', 'tenant=~".+"'}]
    assert len(kept) == 1, rules
    assert set(kept[0]["target_matchers"]) == {
        'severity="warning"', 'tenant=~".+"', 'alert_source=""'}, kept


def test_a_v290_output_fed_back_is_refused(tmp_path):
    """The v2.9.0 upgrade path: no output v2.9.0 wrote (--apply's included)
    has the GENERATED marker, and it holds the per-tenant dedup rules of that
    time. Fed back as the source it is refused (rc 1), nothing written."""
    old = (Path(__file__).parent / "fixtures" / "pre3899_output_without_marker.yml"
           ).read_text(encoding="utf-8")
    assert render.GENERATED_OUTPUT_MARKER not in old
    out = tmp_path / "o.yml"
    proc = _run("--config-dir", str(_routeless_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, old)), "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert "own severity dedup rule(s) (inhibit_rules[0], inhibit_rules[1])" in proc.stderr, \
        proc.stderr[-3000:]
    assert "no output v2.9.0 wrote has the GENERATED marker" in proc.stderr
    assert not out.exists()


def test_control_the_shipped_k8s_base_holds_no_dedup_rule():
    """repo 自帶的 base（k8s/03-monitoring/configmap-alertmanager.yaml）過得了
    #3899 的守衛：它的 Silent Mode／CustomRecipeSilent 規則不是 dedup 形狀。"""
    cm = yaml.safe_load((Path(__file__).resolve().parents[2] / "k8s" / "03-monitoring"
                         / "configmap-alertmanager.yaml").read_text(encoding="utf-8"))
    base = yaml.safe_load(cm["data"]["alertmanager.yml"])
    assert base["inhibit_rules"], "前提：base 有自己的 inhibit 規則"
    render.assert_base_has_no_dedup_rule(base)


def test_apply_refuses_to_adopt_a_routeless_output(tmp_path, monkeypatch, capsys):
    conf_d = _routeless_tree(tmp_path)
    calls = _fake_cluster(monkeypatch, _emit_am(tmp_path, conf_d, _base(tmp_path)))
    assert _apply(tmp_path) == 1
    assert "is an output of da-tools generate-routes" in capsys.readouterr().err
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


def test_apply_refuses_an_output_written_into_the_base_key(tmp_path, monkeypatch, capsys):
    conf_d = _routeless_tree(tmp_path)
    generated = _emit_am(tmp_path, conf_d, _base(tmp_path))
    calls = _fake_cluster(monkeypatch, generated, base_yml=generated)
    assert _apply(tmp_path) == 1
    assert "is an output of da-tools generate-routes" in capsys.readouterr().err
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


@pytest.mark.parametrize("name", ["platform-enforced", "platform-enforcedX",
                                  "platform-enforced-t-thr", "tenant-x"])
def test_the_whole_generated_namespace_is_refused_in_the_base(tmp_path, name):
    """F3：訊息與文件寫 `platform-enforced*`，判準就是它（含剛好 `platform-enforced`）。"""
    base = _CUSTOMER_BASE.replace("  - name: cust-db\n", f"  - name: {name}\n").replace(
        "receiver: cust-db", f"receiver: {name}")
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(_base(tmp_path, base)), "-o", str(tmp_path / "o.yml"))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert repr(name) in proc.stderr, proc.stderr[-3000:]


def test_control_a_name_outside_the_namespace_is_accepted(tmp_path):
    base = _CUSTOMER_BASE.replace("  - name: cust-db\n", "  - name: platformenforced\n").replace(
        "receiver: cust-db", "receiver: platformenforced")
    _emit_am(tmp_path, _tree(tmp_path), _base(tmp_path, base))


def test_findings_json_over_the_source_is_a_caller_error(tmp_path):
    """F4：--findings-json 指向 --base-config 會蓋掉來源 —— 跟 -o 一樣拒絕。"""
    base = _base(tmp_path)
    before = base.read_bytes()
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(base), "-o", str(tmp_path / "o.yml"),
                "--findings-json", str(base))
    assert proc.returncode == 2, proc.stderr[-3000:]
    assert "--base-config file itself" in proc.stderr, proc.stderr[-3000:]
    assert base.read_bytes() == before, "the source was overwritten"


def test_a_usage_error_does_not_write_findings_over_the_source(tmp_path):
    """The findings document is written on every exit, a usage error too."""
    base = _base(tmp_path)
    before = base.read_bytes()
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(base), "--findings-json", str(base), "--no-such-flag")
    assert proc.returncode == 2, proc.stderr[-3000:]
    assert base.read_bytes() == before, "the source was overwritten"


def test_control_findings_json_elsewhere_is_written(tmp_path):
    fj = tmp_path / "f.json"
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                "--base-config", str(_base(tmp_path)), "-o", str(tmp_path / "o.yml"),
                "--findings-json", str(fj))
    assert proc.returncode == 0, proc.stderr[-3000:]
    assert json.loads(fj.read_text(encoding="utf-8"))["exit_code"] == 0


# ── 第二輪盲審 ─────────────────────────────────────────────────────

@pytest.mark.parametrize("spelling", ["--base", "--base-con", "--base=", "--base-c=",
                                      "--bsae-config", "--bsae-config="])
def test_an_abbreviated_base_config_with_a_usage_error_keeps_the_source(tmp_path, spelling):
    """縮寫與拼錯的旗標都是 usage error（parser 拒收縮寫，#4056），而
    findings 文件在 usage error 時照樣寫（#2766）：此時只有早期掃描在看，
    它不認旗標名稱，把每個參數都當成可能的路徑（#4686），所以使用者想指名
    的來源檔不會被蓋掉。"""
    base = _base(tmp_path)
    before = base.read_bytes()
    pair = ([spelling + str(base)] if spelling.endswith("=") else [spelling, str(base)])
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                *pair, "--findings-json", str(base), "--no-such-flag")
    assert proc.returncode == 2, proc.stderr[-3000:]
    assert base.read_bytes() == before, "the source was overwritten"


@pytest.mark.parametrize("flag", ["--base-config", "-o", "--policy", "--secret-mounts-out",
                                  "--findings-json"])
def test_a_path_flag_given_twice_is_a_usage_error(tmp_path, flag):
    """argparse 對重複的旗標只留最後一個；被丟掉的那個檔案，parse 後的
    namespace 看不到，findings 守衛也就看不到。所以重複的路徑旗標以 rc 2
    拒收（#4686），parser 仍是這些旗標唯一的讀法。"""
    first = tmp_path / "first.yml"
    first.write_text("kept\n", encoding="utf-8")
    twice = [flag, str(first), flag, str(tmp_path / "second.yml")]
    if flag == "--findings-json":
        # 兩個都是 findings 的目標，沒有別的檔案要守：只量拒收本身。
        proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager", *twice)
    else:
        proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager", *twice,
                    "--findings-json", str(first))
    assert proc.returncode == 2, proc.stderr[-3000:]
    assert "given more than once" in proc.stderr, proc.stderr[-3000:]
    if flag != "--findings-json":
        assert first.read_text(encoding="utf-8") == "kept\n", "the first file was overwritten"


@pytest.mark.parametrize("second", [["--base-config=SRC"], ["-oSRC"], ["--base-config", "SRC"]])
def test_a_flag_right_after_a_bare_findings_json_is_still_read(tmp_path, second):
    """`--findings-json` 後面緊接的若是另一個旗標，它不是 findings 的值，
    早期掃描也不把它當成 findings 的值；守衛也不能把它略過，否則前面
    `--findings-json=SRC` 的文件會蓋掉 SRC（#4686 盲審）。"""
    base = _base(tmp_path)
    before = base.read_bytes()
    tail = [a.replace("SRC", str(base)) for a in second]
    proc = _run("--config-dir", str(_tree(tmp_path)), "--output-alertmanager",
                f"--findings-json={base}", "--findings-json", *tail)
    assert proc.returncode == 2, proc.stderr[-3000:]
    assert base.read_bytes() == before, "the source was overwritten"


def test_a_config_dir_that_is_a_file_is_not_replaced(tmp_path):
    """--config-dir 指向一般檔案時（打錯），findings 文件也不能蓋掉它（#4686 盲審）。"""
    wrong = tmp_path / "am.yml"
    wrong.write_text("kept\n", encoding="utf-8")
    proc = _run("--config-dir", str(wrong), "--validate", "--findings-json", str(wrong))
    assert proc.returncode != 0, proc.stderr[-3000:]
    assert wrong.read_text(encoding="utf-8") == "kept\n", "the file was overwritten"


def test_refusing_repeats_twice_on_one_parser_still_parses(tmp_path):
    """包兩次不能讓 action 互相呼叫到無限遞迴（#4686 盲審）。"""
    import generate_alertmanager_routes as gar
    parser = gar._build_parser()
    gar._refuse_repeated_path_flags(parser)
    args = parser.parse_args(["--config-dir", str(tmp_path), "--validate", "-o", "x.yml"])
    assert args.output == "x.yml"


def test_a_bom_in_front_of_the_marker_is_still_an_output(tmp_path):
    conf_d = _routeless_tree(tmp_path)
    first = _emit_am(tmp_path, conf_d, _base(tmp_path), "first.yml")
    bom = tmp_path / "bom.yml"
    bom.write_bytes(b"\xef\xbb\xbf" + first.encode("utf-8"))
    out = tmp_path / "second.yml"
    proc = _run("--config-dir", str(conf_d), "--output-alertmanager",
                "--base-config", str(bom), "-o", str(out))
    assert proc.returncode == 1, proc.stderr[-3000:]
    assert "is an output of da-tools generate-routes" in proc.stderr
    assert not out.exists()


def test_apply_refusal_names_the_remedy_apply_can_take(tmp_path, monkeypatch, capsys):
    """--apply 不收 --base-config：補救是把來源放進 alertmanager.base.yml。"""
    conf_d = _routeless_tree(tmp_path)
    _fake_cluster(monkeypatch, _emit_am(tmp_path, conf_d, _base(tmp_path)))
    assert _apply(tmp_path) == 1
    assert "alertmanager.base.yml" in capsys.readouterr().err


# ── #3900：經 stdin 換掉兩個 key，不搶別的工具管的欄位 ──────────────────

def test_apply_sends_the_object_on_stdin_to_kubectl_replace(tmp_path, monkeypatch, capsys):
    """The cluster's object, with the two keys replaced, goes on stdin to one
    `kubectl replace`: no argument carries the config (its size meets no argv
    limit), and no client-side `last-applied-configuration` is written."""
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, managers=["kubectl-client-side-apply"])
    assert _apply(tmp_path) == 0, capsys.readouterr().err[-3000:]
    writes = [c for c in calls if c[:2] in (["kubectl", "apply"], ["kubectl", "create"],
                                            ["kubectl", "replace"])]
    assert writes == [["kubectl", "replace", "--field-manager=da-generate-routes", "-f", "-"]], writes
    assert all(len(a) < 200 for c in calls for a in c), calls


def test_apply_keeps_everything_but_the_two_keys(tmp_path, monkeypatch, capsys):
    """An object a client-side `kubectl apply` wrote before (labels, another
    annotation, another key such as a notification template): all of it
    stays; the resourceVersion is sent back, so a ConfigMap changed since it
    was read is refused by the API server rather than overwritten. Its
    last-applied annotation does not: `kubectl replace` would rewrite it with
    the whole object (the annotation limit again)."""
    extra = {"metadata": {"labels": {"app": "alertmanager"}, "resourceVersion": "4711",
                          "annotations": {"kubectl.kubernetes.io/last-applied-configuration": "{}",
                                          "team": "sre"}},
             "data": {"alertmanager.yml": _CUSTOMER_BASE, "custom.tmpl": "{{ define \"x\" }}{{ end }}"},
             "binaryData": {"logo.png": "iVBORw0K"}}
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, managers=["kubectl-client-side-apply"], extra=extra)
    assert _apply(tmp_path) == 0, capsys.readouterr().err[-3000:]
    body = _replaced(calls)
    assert body["metadata"]["labels"] == {"app": "alertmanager"}
    assert body["metadata"]["resourceVersion"] == "4711"
    assert body["metadata"]["annotations"] == {"team": "sre"}
    assert "managedFields" not in body["metadata"]
    assert body["data"]["custom.tmpl"] == extra["data"]["custom.tmpl"]
    assert body["binaryData"] == {"logo.png": "iVBORw0K"}
    assert body["data"]["alertmanager.base.yml"] == _CUSTOMER_BASE
    assert "tenant-t-routed" in {r["name"] for r in
                                 render.alertmanager_reading(body["data"]["alertmanager.yml"])["receivers"]}


@pytest.mark.parametrize("operation", ["Apply", "Update"])
@pytest.mark.parametrize("key", ["alertmanager.yml", "alertmanager.base.yml"])
@pytest.mark.parametrize("manager", ["argocd-controller", "kustomize-controller", "helm",
                                     "kubectl-argo-rollouts"])
def test_apply_refuses_keys_another_tool_manages(tmp_path, monkeypatch, capsys, manager, key, operation):
    """Owner decision B: a key another tool manages — a GitOps controller,
    Helm, a kubectl plugin that sets no field manager — by any operation, is
    not taken over: refused, the manager named, nothing applied."""
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, base_yml=_CUSTOMER_BASE,
                          managers=["kubectl-client-side-apply", manager], key=key, operation=operation)
    assert _apply(tmp_path) == 2  # the cluster's state, not the config
    err = capsys.readouterr().err
    assert f"managed by '{manager}'" in err and "nothing was applied" in err, err[-2000:]
    assert not [c for c in calls if c[:2] in (["kubectl", "apply"], ["kubectl", "replace"])], calls


@pytest.mark.parametrize("manager", ["kubectl", "kubectl-edit", "before-first-apply", "da-generate-routes"])
def test_apply_takes_over_from_kubectl_itself(tmp_path, monkeypatch, capsys, manager):
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, managers=[manager], operation="Update")
    assert _apply(tmp_path) == 0, capsys.readouterr().err[-3000:]
    assert [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


def test_apply_refuses_when_who_manages_the_keys_cannot_be_told(tmp_path, monkeypatch, capsys):
    """No managedFields in kubectl's answer (a kubectl that strips them):
    unknown is no "nobody else" — refused, nothing applied."""
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, managers=_NO_MANAGED_FIELDS)
    assert _apply(tmp_path) == 2
    assert "returned no managedFields" in capsys.readouterr().err
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls
    [get] = [c for c in calls if c[:2] == ["kubectl", "get"]]
    assert "--show-managed-fields" in get, get


@pytest.mark.parametrize("other", [
    {"data": {"templates.md": "é" * (520 * 1024)}},  # 1 040 KiB of UTF-8, 520 Ki characters
    {"binaryData": {"blob.bin": base64.b64encode(b"x" * (1024 * 1024)).decode()}},
], ids=["multibyte-data", "binary-data"])
def test_apply_refuses_a_configmap_kubernetes_would_refuse(tmp_path, monkeypatch, capsys, other):
    """The values this run writes plus every other key the object keeps, as
    Kubernetes counts them (UTF-8 bytes; binaryData decoded), over its limit:
    refused before anything is sent, naming the bytes."""
    import _lib_kubectl
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, managers=[], extra=other)
    assert _apply(tmp_path) == 1  # a verdict on the config, as --output-configmap's
    err = capsys.readouterr().err
    assert str(_lib_kubectl.CONFIGMAP_DATA_LIMIT_BYTES) in err and "nothing was applied" in err, err[-2000:]
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


@pytest.mark.parametrize("text", ["route: {}\n# \x80 \x9f C1\n", "route: {}\n# 告警 🚨\n",
                                  "route: {}\n# tab\there\n"],
                         ids=["c1", "cjk-emoji", "tab"])
def test_the_replaced_object_reads_back_as_written(text):
    """What the gate reads back (Kubernetes' reading of the body) is what was
    written: the body is YAML, the reading kubectl applies to it."""
    body = render.replaced_configmap({"metadata": {"name": "c"}}, {"alertmanager.yml": text}, "c", "ns")
    assert render.emitted_configmap_data(body)["alertmanager.yml"] == text


def test_apply_refuses_an_immutable_configmap(tmp_path, monkeypatch, capsys):
    calls = _fake_cluster(monkeypatch, _CUSTOMER_BASE, extra={"immutable": True})
    assert _apply(tmp_path) == 2
    assert "is immutable" in capsys.readouterr().err
    assert not [c for c in calls if c[:2] == ["kubectl", "replace"]], calls


def test_a_failed_replace_says_to_run_apply_again(monkeypatch, capsys):
    """A refused replace (the ConfigMap changed since it was read, say):
    False, kubectl's words, and how to go on."""
    def kubectl_run(verb, args, **kw):
        return subprocess.CompletedProcess([verb, *args], 1, "", "the object has been modified")
    monkeypatch.setattr(render, "kubectl_run", kubectl_run)
    assert render._apply_merged_configmap("kind: ConfigMap\n", "monitoring", "c") is False
    err = capsys.readouterr().err
    assert "the object has been modified" in err and "run --apply again" in err, err


def test_binary_data_counts_decoded_bytes():
    """A base64 value counts as what it decodes to — 4/3 of it is not."""
    assert render.configmap_binary_bytes({"b": base64.b64encode(b"x" * 300).decode()}) == 300


def _output_configmap(tmp_path, monkeypatch, **limits) -> "tuple[int, str, Path]":
    """`--output-configmap` in-process with the k8s limits the generator
    checks against lowered to *limits* (#3900)."""
    import generate_alertmanager_routes as gar
    for name, value in limits.items():
        monkeypatch.setattr(gar, name, value)
    conf_d = _tree(tmp_path)
    out = tmp_path / "cm.yaml"
    try:
        gar.main(["--config-dir", str(conf_d), "--output-configmap",
                  "--base-config", str(_base(tmp_path)), "-o", str(out)])
        code = 0
    except SystemExit as exc:
        code = exc.code
    return code, out


def test_output_configmap_over_the_data_limit_is_refused(tmp_path, monkeypatch, capsys):
    """#3900: values Kubernetes would refuse are not written; the message
    names the bytes and the limit."""
    code, out = _output_configmap(tmp_path, monkeypatch, CONFIGMAP_DATA_LIMIT_BYTES=100)
    err = capsys.readouterr().err
    assert code == 1 and not out.exists(), err[-2000:]
    assert "Kubernetes refuses a ConfigMap over 100 bytes" in err and "nothing was written" in err, err


def test_output_configmap_over_the_annotation_limit_warns_and_writes(tmp_path, monkeypatch, capsys):
    """Over the annotation limit only a client-side apply fails: a WARN that
    names the server-side apply, and the ConfigMap is written."""
    code, out = _output_configmap(tmp_path, monkeypatch, ANNOTATION_TOTAL_LIMIT_BYTES=100)
    err = capsys.readouterr().err
    assert code == 0 and out.exists(), err[-2000:]
    [warn] = [ln for ln in err.splitlines() if "annotations" in ln]
    assert warn.startswith("WARN:") and "kubectl apply --server-side" in warn, warn


def test_output_configmap_under_both_limits_says_nothing_of_them(tmp_path, monkeypatch, capsys):
    code, out = _output_configmap(tmp_path, monkeypatch)
    err = capsys.readouterr().err
    assert code == 0 and out.exists(), err[-2000:]
    assert "annotations" not in err and "refuses a ConfigMap" not in err, err
