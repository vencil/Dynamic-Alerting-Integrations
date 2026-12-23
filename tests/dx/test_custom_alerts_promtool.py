"""promtool behavioral golden tests for the Custom Alerts compiler (#741 S1+S2).

S1+S2 delivers the COMPILER, not a committed/deployed rule pack — the exporter
does not yet emit `user_threshold{recipe_id,name}` (that is S3), and the repo's
#731 closed-label contract (rulepack_contract_test.go) rightly refuses a pack
that references not-yet-emittable labels. So these promtool goldens live OUTSIDE
tests/rulepacks/ (which the #731 fixture contract scans) and are driven HERE:
compile the example fixture → a temp pack → run `promtool test rules` against it.

Coverage: fire / no-version main path / version fallback / maintenance suppress
/ selector filtering / ratio division-by-zero / absence scope-isolation /
p99 quantile / forecast / eq-match / mode routing / slo burn-rate tiers /
gauge_ratio per instance and as the tenant's sums / change as a delta and a
percent, min_base, scale-in and rename in both instance semantics, cold start (one
golden per fixture file under fixtures/custom_alerts_promtool/ — all 9 recipes
plus the equals/mode_routing behavioral goldens) / one tenant in two clusters
(per_cluster.yaml: every recipe judged per `da_cluster`, absence tenant-wide;
the raw-mode forecast, which the example tree does not declare, is driven by
test_forecast_raw_mode_is_judged_per_cluster).

Skips cleanly when promtool is absent (e.g. a CI job without it); runs fully in
the dev container and any promtool-equipped environment.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import compile_custom_alerts as cc  # noqa: E402

_REPO = Path(__file__).resolve().parents[2]
_EXAMPLES = _REPO / "rule-packs" / "recipes" / "examples" / "conf.d"
_GOLDENS = sorted((_REPO / "tests" / "dx" / "fixtures" / "custom_alerts_promtool").glob("*.yaml"))

_PROMTOOL = shutil.which("promtool")
pytestmark = pytest.mark.skipif(_PROMTOOL is None, reason="promtool not on PATH")


@pytest.fixture(scope="module")
def compiled_pack(tmp_path_factory, da_guard_binary):
    """Compile the example fixture into a temp pack the goldens point at —
    read through da-guard, as the compiler reads every tree (#3042)."""
    workdir = tmp_path_factory.mktemp("custom_alerts_promtool")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DA_GUARD_BINARY", da_guard_binary)
        pack = cc.build_pack(_EXAMPLES)
    (workdir / "rule-pack-custom-alerts.yaml").write_text(
        cc._render(pack.rules_yaml), encoding="utf-8"
    )
    return workdir


@pytest.mark.parametrize("golden", _GOLDENS, ids=lambda p: p.stem)
def test_promtool_golden(golden, compiled_pack):
    # co-locate the golden next to the compiled pack (its rule_files is same-dir)
    dest = compiled_pack / golden.name
    dest.write_text(golden.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [_PROMTOOL, "test", "rules", golden.name],
        cwd=compiled_pack, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert result.returncode == 0, (
        f"promtool failed for {golden.name}:\n{result.stdout}\n{result.stderr}"
    )


def test_goldens_present():
    """Guard against an empty glob silently passing (echo-chamber)."""
    assert len(_GOLDENS) == 12, f"expected 12 goldens (9 recipes + equals + mode_routing + per_cluster), found {[p.name for p in _GOLDENS]}"


def test_adversarial_selector_value_compiles_to_valid_promql(tmp_path, compiled_pack, da_guard_env):
    """ADR §S5: a spec-valid selector VALUE containing a double-quote is escaped
    by the compiler (Go escapeSelectorValue) into a well-formed quoted literal — promtool
    accepts it. Proves the Go preflight accepting any key-valid value is safe:
    the value can never break out of the quoted matcher / inject (CI backstop)."""
    confd = tmp_path / "conf.d"
    confd.mkdir()
    (confd / "shop.yaml").write_text(
        'tenants:\n  shop-a:\n    _custom_alerts:\n'
        '      - {recipe: rate, name: adv, metric: http_requests_total, '
        'selectors: {path: \'a"b\'}, op: ">", window: 5m, threshold: "1:warning"}\n',
        encoding="utf-8")
    pack = cc.build_pack(confd)
    rendered = cc._render(pack.rules_yaml)
    assert 'path="a\\"b"' in rendered          # the " is escaped, stays inside the literal
    out = tmp_path / "rule-pack-custom-alerts.yaml"
    out.write_text(rendered, encoding="utf-8")
    r = subprocess.run([_PROMTOOL, "check", "rules", str(out)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, f"promtool rejected escaped selector:\n{r.stdout}\n{r.stderr}"


def test_one_tenants_two_alerts_of_one_shape_leave_the_shared_rule_working(tmp_path, da_guard_env):
    """#3112: the pack has ONE rule per (recipe_id, severity) for every tenant,
    joined on(tenant) to the tenant's threshold row. A tenant writing
    two alerts of that shape and severity under different names used to get
    both rows served — two series on the joined side, so the rule's
    evaluation failed ("many-to-many matching not allowed") and NO tenant of
    the shape alerted. Driven end to end: the rows are what da-guard
    served-values says the exporter serves, the rules are the compiled pack."""
    import yaml
    import _lib_tenant_values as tv

    confd = tmp_path / "conf.d"
    confd.mkdir()
    thr = "recipe: threshold, metric: m1, op: '>', window: 5m"
    (confd / "_defaults.yaml").write_text("defaults:\n  cpu: 80\n", encoding="utf-8")
    (confd / "ta.yaml").write_text(
        f"tenants:\n  ta:\n    _custom_alerts:\n      - {{{thr}, name: a, threshold: '5:warning'}}\n"
        f"      - {{{thr}, name: b, threshold: '7:warning'}}\n", encoding="utf-8")
    (confd / "tb.yaml").write_text(
        f"tenants:\n  tb:\n    _custom_alerts:\n      - {{{thr}, name: c, threshold: '5:warning'}}\n",
        encoding="utf-8")
    pack = cc.build_pack(confd)
    (tmp_path / "pack.yaml").write_text(cc._render(pack.rules_yaml), encoding="utf-8")

    def label_set(labels: dict) -> str:
        return "{" + ",".join(f'{k}="{v}"' for k, v in sorted(labels.items())) + "}"

    series = []
    for tenant, values in tv.load_served_tree(confd).tenants.items():
        for row in values.values.get("_custom_alerts") or []:
            labels = {**row["labels"], "component": "custom", "metric": row["metric"],
                      "severity": row["severity"], "tenant": tenant}
            series.append((f"user_threshold{label_set(labels)}", f"{row['value']}x20"))
        series.append((f'm1{{tenant="{tenant}"}}', "10x20"))
    (tmp_path / "test.yaml").write_text(yaml.safe_dump({
        "rule_files": ["pack.yaml"],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [{"series": s, "values": v} for s, v in series],
            "promql_expr_test": [{
                "expr": 'count by (tenant) (ALERTS{alertstate="firing", component="custom"})',
                "eval_time": "10m",
                "exp_samples": [{"labels": '{tenant="ta"}', "value": 1},
                                {"labels": '{tenant="tb"}', "value": 1}],
            }],
        }],
    }, sort_keys=False), encoding="utf-8")
    result = subprocess.run(
        [_PROMTOOL, "test", "rules", "test.yaml"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_forecast_raw_mode_is_judged_per_cluster(tmp_path, da_guard_env):
    """ADR-401 "one tenant in several clusters", for the one recipe mode the
    example tree does not declare: a raw-mode forecast (no capacity_metric).
    East sits high and flat (900, under the 1000 threshold, predicted to stay
    there); west is low and climbing 10/min, predicted over 1000 within the
    hour. Per cluster, west fires, and the alert carries west's `da_cluster`
    alone — so it exists in this shape only while the aggregation of the
    per-instance predictions keeps `da_cluster` (#4665 review: the raw-mode
    base is each instance's own series, custom:fcinst:<id>, predicted before
    it is aggregated)."""
    import yaml

    confd = tmp_path / "conf.d"
    confd.mkdir()
    (confd / "_defaults.yaml").write_text("defaults:\n  cpu: 80\n", encoding="utf-8")
    (confd / "ta.yaml").write_text(
        "tenants:\n  ta:\n    _custom_alerts:\n"
        "      - {recipe: forecast, name: backlog_will_overflow, metric: queue_backlog, "
        "op: '>', horizon: 1h, threshold: '1000:warning'}\n", encoding="utf-8")
    pack = cc.build_pack(confd)
    (tmp_path / "pack.yaml").write_text(cc._render(pack.rules_yaml), encoding="utf-8")
    bases = [r["record"] for g in pack.groups for r in g["rules"]
             if r.get("record", "").startswith("custom:fcinst:")]
    assert len(bases) == 1, bases
    rid = bases[0].removeprefix("custom:fcinst:")
    threshold = ('user_threshold{component="custom", metric="queue_backlog", '
                 f'recipe_id="{rid}", tenant="ta", severity="warning", name="backlog_will_overflow"}}')
    (tmp_path / "test.yaml").write_text(yaml.safe_dump({
        "rule_files": ["pack.yaml"],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [
                {"series": 'queue_backlog{tenant="ta", da_cluster="east", pod="q-0"}', "values": "900x120"},
                {"series": 'queue_backlog{tenant="ta", da_cluster="west", pod="q-0"}', "values": "0+10x120"},
                {"series": threshold, "values": "1000x120"},
            ],
            "promql_expr_test": [
                # the premise: west's own current value is still under east's
                {"expr": f"{bases[0]}", "eval_time": "80m",
                 "exp_samples": [
                     {"labels": f'{bases[0]}{{tenant="ta", da_cluster="east", pod="q-0"}}', "value": 900},
                     {"labels": f'{bases[0]}{{tenant="ta", da_cluster="west", pod="q-0"}}', "value": 800}]},
                {"expr": 'count by (tenant, da_cluster) (ALERTS{alertstate="firing", component="custom"})',
                 "eval_time": "80m",
                 "exp_samples": [{"labels": '{tenant="ta", da_cluster="west"}', "value": 1}]},
            ],
        }],
    }, sort_keys=False), encoding="utf-8")
    result = subprocess.run(
        [_PROMTOOL, "test", "rules", "test.yaml"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_metric_side_series_grow_with_declarations_not_emitters(tmp_path, da_guard_env):
    """The recorded metric side of the pack: 50 tenants emit the metrics
    (two instances each), 2 of them declare a threshold, a raw-mode forecast
    and an slo_burn_rate. Per declaring tenant that is 6 custom:metric series
    (threshold 1, forecast 1, slo one per burn window: 4), 2 custom:fcinst
    (one per instance) and 2 custom:bad (one per short window); the 48 tenants
    that declared nothing record none. benchmarks.md §1.2 quotes these
    counts."""
    import yaml
    import _lib_tenant_values as tv

    emitting, declaring = 50, 2
    confd = tmp_path / "conf.d"
    confd.mkdir()
    (confd / "_defaults.yaml").write_text("defaults:\n  cpu: 80\n", encoding="utf-8")
    tenants = [f"t{i:02d}" for i in range(emitting)]
    for t in tenants[:declaring]:
        (confd / f"{t}.yaml").write_text(
            f"tenants:\n  {t}:\n    _custom_alerts:\n"
            "      - {recipe: threshold, name: a, metric: app_queue, op: '>', window: 5m, threshold: '100:warning'}\n"
            "      - {recipe: forecast, name: b, metric: app_disk_used, op: '>', horizon: 4h, threshold: '1000:warning'}\n"
            "      - {recipe: slo_burn_rate, name: c, metric: app_err_total, "
            "denominator_metric: app_req_total, objective: '99.9'}\n", encoding="utf-8")
    pack = cc.build_pack(confd)
    (tmp_path / "pack.yaml").write_text(cc._render(pack.rules_yaml), encoding="utf-8")
    served = tv.load_served_tree(confd).tenants

    series = []
    for t in tenants:
        for pod in ("p0", "p1"):
            series += [(f'app_queue{{tenant="{t}", pod="{pod}"}}', "10+0x40"),
                       (f'app_disk_used{{tenant="{t}", pod="{pod}"}}', "10+1x40"),
                       (f'app_err_total{{tenant="{t}", pod="{pod}"}}', "0+1x40"),
                       (f'app_req_total{{tenant="{t}", pod="{pod}"}}', "0+100x40")]
        for row in (served[t].values.get("_custom_alerts") or []) if t in served else []:
            labels = {**row["labels"], "component": "custom", "metric": row["metric"],
                      "severity": row["severity"], "tenant": t}
            body = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
            series.append((f"user_threshold{{{body}}}", f"{row['value']}x40"))
    per_declaring = {"metric": 6, "fcinst": 2, "bad": 2}
    family = ('label_replace({__name__=~"custom:(metric|fcbase|fcinst|bad):.+"}, '
              '"family", "$1", "__name__", "custom:([a-z]+):.*")')
    (tmp_path / "test.yaml").write_text(yaml.safe_dump({
        "rule_files": ["pack.yaml"],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [{"series": s, "values": v} for s, v in series],
            "promql_expr_test": [
                {"expr": f"count by (family) ({family})", "eval_time": "30m",
                 "exp_samples": [{"labels": f'{{family="{f}"}}', "value": n * declaring}
                                 for f, n in per_declaring.items()]},
                {"expr": f"count by (tenant) ({family})", "eval_time": "30m",
                 "exp_samples": [{"labels": f'{{tenant="{t}"}}', "value": sum(per_declaring.values())}
                                 for t in tenants[:declaring]]},
            ],
        }],
    }, sort_keys=False), encoding="utf-8")
    result = subprocess.run(
        [_PROMTOOL, "test", "rules", "test.yaml"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_a_split_absence_reads_every_cluster(tmp_path, da_guard_env):
    """rule-pack-split: the edges answer "is there a sample here", central judges.
    A healthy tenant running in one of two clusters does not fire; one with no
    sample in either does."""
    import yaml
    import generate_rule_pack_split as split

    packs = tmp_path / "packs"
    packs.mkdir()
    (packs / "rule-pack-custom-alerts.yaml").write_text(
        cc._render(cc.build_pack(_EXAMPLES).rules_yaml), encoding="utf-8")
    assert split.process_rule_packs(str(packs), str(tmp_path))["status"] == "success"
    rid = "absence__app_heartbeat_total__absent__w10m__for1m"
    threshold = ('user_threshold{component="custom", metric="app_heartbeat_total", '
                 f'recipe_id="{rid}", tenant="%s", severity="critical", name="heartbeat_gone"}}')

    def run(name, plane, series, tests):
        (tmp_path / name).write_text(yaml.safe_dump({
            "rule_files": [f"{plane}/rule-pack-custom-alerts.yaml"], "evaluation_interval": "15s",
            "tests": [{"interval": "15s", **tests,
                       "input_series": [{"series": s, "values": v} for s, v in series]}],
        }), encoding="utf-8")
        r = subprocess.run([_PROMTOOL, "test", "rules", name], cwd=tmp_path, timeout=60,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert r.returncode == 0, f"{plane}:\n{r.stdout}\n{r.stderr}"

    # Each edge: the cluster with the heartbeat records it, the other nothing —
    # with no threshold there either, so a broken federation from central does
    # not read as "gone".
    for beat, want in ((True, [{"labels": f'custom:present:{rid}{{tenant="shop-a"}}', "value": 1}]),
                       (False, [])):
        run("edge.yaml", "edge-rules",
            [('app_heartbeat_total{tenant="shop-a", pod="p"}', "0+1x60")] if beat else [],
            {"promql_expr_test": [
                {"expr": f"custom:present:{rid}", "eval_time": "14m", "exp_samples": want},
                {"expr": f'{{__name__=~"custom:{rid}:.*"}}', "eval_time": "14m", "exp_samples": []}]})
    run("central.yaml", "central-rules",
        [(threshold % "shop-a", "0x60"), (threshold % "shop-b", "0x60"),
         (f'custom:present:{rid}{{tenant="shop-a", da_cluster="edge-a"}}', "1x60")],
        {"promql_expr_test": [{
            "expr": f'count by(tenant) (ALERTS{{alertname="Custom_{rid}", alertstate="firing"}})',
            "eval_time": "14m", "exp_samples": [{"labels": '{tenant="shop-b"}', "value": 1}]}]})
