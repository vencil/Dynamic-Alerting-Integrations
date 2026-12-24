"""The instance-semantics matrix of the custom-alert compiler (#4276).

recipe_contract.json declares, per recipe and mode, what a tenant's alert is
judged on when its metric has several series (instances) in one group:
``per_instance_any`` (ANY one instance crossing fires) or ``tenant_total``
(the tenant's aggregate is compared). This drives every cell the contract
allows — recipe × mode (the keys of ``instances``) × op (the recipe's op
enum: ``fixed_op`` alone, ``==`` only on ``op.eq_recipes``, none for a recipe
without ``op``) — through the compiled pack and promtool: one tenant, two
instances, only the first crosses the threshold. The expectation comes from
the declared semantic, never from the compiler: per_instance_any must fire;
tenant_total fires iff the tenant's aggregate crosses (the second instance
is weighted 100× so the aggregate stays on the non-crossing side wherever the
aggregate is a ratio or a quantile).

A new op or recipe mode grows new cells from the contract. A recipe mode
without an entry in _BUILDERS, or an op without a Python operator in _OPS,
fails its cell by name rather than dropping out: add the builder.

Before #4276 threshold and raw-mode forecast aggregated with ``max`` for every
op, so ``<``/``<=`` fired only when ALL instances were below — the cells
``threshold-default-lt`` / ``-le`` and ``forecast-default-lt`` / ``-le`` were
red against that compiler.

The matrix feeds constant gauges, so a forecast cell cannot tell "predict each
instance, then aggregate" from "aggregate, then predict". The trend-masked
cases (test_a_steady_instance_does_not_mask_a_trending_one) can: one instance
steady, one trending toward the threshold whose current value is never the
extreme. Their expectation is written here, not read from the contract, so a
contract that declared the wrong semantic would not move it.

threshold's ``reduce`` (#4990) gets the same treatment
(test_threshold_reduce_reads_the_window): a rise, a spike gone at evaluation
time and a dip, each under last/avg/max/min, with the expectation written
here.
"""
from __future__ import annotations

import json
import math
import operator
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
import compile_custom_alerts as cc  # noqa: E402
import _lib_tenant_values as tv  # noqa: E402

_CONTRACT = json.loads((_REPO / "components" / "threshold-exporter" / "app" / "pkg" / "config"
                        / "recipe_contract.json").read_text(encoding="utf-8"))
_PROMTOOL = shutil.which("promtool")
pytestmark = pytest.mark.skipif(_PROMTOOL is None, reason="promtool not on PATH")

#: The op → its Python comparison. An op the contract gains without an entry
#: here fails its cells (KeyError named in the assertion).
_OPS: dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq,
}
#: Per-instance rate weights (requests, histogram observations, capacity).
_WEIGHTS = (1, 100)
_MINUTES = 100       # samples per input series, one a minute
_EVAL = "70m"        # past the longest window the cells read at full length (slo 1h)


def _recipe(name):
    return next(r for r in _CONTRACT["recipes"] if r["name"] == name)


def _ops(r) -> list[str]:
    if r.get("fixed_op"):
        return [r["fixed_op"]]
    if "op" not in r["params"]:
        return []
    return [op for op in _CONTRACT["op"]["enum"]
            if op != "==" or r["name"] in _CONTRACT["op"]["eq_recipes"]]


def _cells():
    out = []
    for r in _CONTRACT["recipes"]:
        for mode, semantic in sorted(r["instances"].items()):
            for op in _ops(r):
                out.append((r["name"], mode, op, semantic))
    return out


_CELLS = _cells()


def _slug(op):
    return _CONTRACT["op"]["slug"][op]


def _counter(per_second: float) -> str:
    return f"0+{per_second * 60:g}x{_MINUTES}"


def _gauge(v: float) -> str:
    return f"{v:g}x{_MINUTES}"


def _quantile(q: float, buckets: list[tuple[float, float]]) -> float:
    """Prometheus' classic histogram_quantile over (le, cumulative rate)."""
    total = buckets[-1][1]
    rank = q * total
    prev_le, prev_c = 0.0, 0.0
    for i, (le, c) in enumerate(buckets):
        if c >= rank:
            if math.isinf(le):
                return buckets[i - 1][0]
            if i == 0 and le <= 0:
                return le
            return prev_le + (le - prev_le) * ((rank - prev_c) / (c - prev_c))
        prev_le, prev_c = le, c
    raise AssertionError("unreachable: the +Inf bucket holds every observation")


@dataclass
class Builder:
    """One recipe mode: its declaration, its scale (threshold, high, low),
    the input series of two instances with *values*, each instance's own
    quantity and the tenant's aggregate under that recipe."""
    decl: Callable[[str], str]
    scale: tuple[float, float, float]
    series: Callable[[str, list[float]], list[tuple[str, str]]]
    per_instance: Callable[[list[float]], list[float]]
    total: Callable[[list[float]], float]
    gate: Callable[[float], bool] = lambda _total: True


def _labels(tenant, i, extra=""):
    """Instance 0 serves no version, instance 1 `version="default"`: the rules
    read both as the version "default", so either may be the one that crosses
    and a sum holds both (#5140)."""
    version = ', version="default"' if i else ""
    return f'{{tenant="{tenant}", pod="i{i}"{version}{extra}}}'


def _weighted_mean(vs):
    return sum(v * w for v, w in zip(vs, _WEIGHTS)) / sum(_WEIGHTS)


def _p99_buckets(vs, only=None):
    les = sorted(set(vs)) + [math.inf]
    idx = range(len(vs)) if only is None else [only]
    return [(le, float(sum(_WEIGHTS[i] for i in idx if vs[i] <= le))) for le in les]


def _p99_series(tenant, vs):
    out = []
    for le, _ in _p99_buckets(vs):
        le_s = "+Inf" if math.isinf(le) else f"{le:g}"
        for i, v in enumerate(vs):
            rate = _WEIGHTS[i] if v <= le else 0
            out.append((f"inst_lat_bucket{_labels(tenant, i, f', le=\"{le_s}\"')}", _counter(rate)))
    return out


def _slo_threshold():
    obj = 99.0
    period = _CONTRACT["slo_burn_rate"]["slo_period"]["default"]
    return min(_CONTRACT["slo_burn_rate"]["multipliers"][period].values()) * (1 - obj / 100)


_BAND = _CONTRACT["forecast"]["current_band"]


def _gauge_pair(tenant, vs, num, den):
    """Two gauges per instance with the same labels: instance i's ratio is
    vs[i], its size weighted like the rate recipes' (_WEIGHTS)."""
    return [s for i, v in enumerate(vs) for s in (
        (f"{num}{_labels(tenant, i)}", _gauge(v * _WEIGHTS[i] * 100)),
        (f"{den}{_labels(tenant, i)}", _gauge(_WEIGHTS[i] * 100)))]

def _stepped(before: float, after: float) -> str:
    """A gauge at *before* for the first half of the samples, *after* for
    the second: at _EVAL the value _CHANGE_WINDOW ago is *before*."""
    half = _MINUTES // 2
    return f"{before:g}x{half - 1} {after:g}x{_MINUTES - half - 1}"


#: change reads the value this far back: inside the first half of the samples
#: at _EVAL (70m - 30m = 40m < 50m), so the step at 50m is the change.
_CHANGE_WINDOW = "30m"


def _change_percent(tenant, vs, metric):
    """Instance i moves by the fraction vs[i] of its value window ago, its
    size weighted like the rate recipes' (_WEIGHTS), so the tenant's
    fraction is the weighted mean."""
    return [(f"{metric}{_labels(tenant, i)}", _stepped(_WEIGHTS[i] * 100, _WEIGHTS[i] * 100 * (1 + v)))
            for i, v in enumerate(vs)]


def _change_delta(tenant, vs, metric):
    """Instance i moves by vs[i] from a base of its own size."""
    return [(f"{metric}{_labels(tenant, i)}", _stepped(_WEIGHTS[i] * 100, _WEIGHTS[i] * 100 + v))
            for i, v in enumerate(vs)]


_BUILDERS: dict[tuple[str, str], Builder] = {
    ("threshold", "default"): Builder(
        decl=lambda op: f"{{recipe: threshold, metric: inst_thr, op: '{op}', window: 5m, threshold: '10:warning'}}",
        scale=(10, 50, 1),
        series=lambda t, vs: [(f"inst_thr{_labels(t, i)}", _gauge(v)) for i, v in enumerate(vs)],
        per_instance=lambda vs: list(vs), total=sum),
    ("rate", "default"): Builder(
        decl=lambda op: f"{{recipe: rate, metric: inst_rate_total, op: '{op}', window: 5m, threshold: '10:warning'}}",
        scale=(10, 50, 1),
        series=lambda t, vs: [(f"inst_rate_total{_labels(t, i)}", _counter(v)) for i, v in enumerate(vs)],
        per_instance=lambda vs: list(vs), total=sum),
    ("ratio", "default"): Builder(
        decl=lambda op: (f"{{recipe: ratio, metric: inst_num_total, denominator_metric: inst_den_total, "
                         f"op: '{op}', window: 5m, threshold: '10:warning'}}"),
        scale=(10, 50, 1),
        series=lambda t, vs: [s for i, v in enumerate(vs) for s in (
            (f"inst_num_total{_labels(t, i)}", _counter(v * _WEIGHTS[i])),
            (f"inst_den_total{_labels(t, i)}", _counter(_WEIGHTS[i])))],
        per_instance=lambda vs: list(vs), total=_weighted_mean),
    ("p99_latency", "default"): Builder(
        decl=lambda op: f"{{recipe: p99_latency, metric: inst_lat, op: '{op}', window: 5m, threshold: '10:warning'}}",
        scale=(10, 50, 1),
        series=_p99_series,
        per_instance=lambda vs: [_quantile(0.99, _p99_buckets(vs, only=i)) for i in range(len(vs))],
        total=lambda vs: _quantile(0.99, _p99_buckets(vs))),
    ("forecast", "default"): Builder(
        decl=lambda op: f"{{recipe: forecast, metric: inst_fc, op: '{op}', horizon: 1h, threshold: '10:warning'}}",
        scale=(10, 50, 1),
        series=lambda t, vs: [(f"inst_fc{_labels(t, i)}", _gauge(v)) for i, v in enumerate(vs)],
        per_instance=lambda vs: list(vs), total=sum),
    ("forecast", "capacity_metric"): Builder(
        decl=lambda op: (f"{{recipe: forecast, metric: inst_avail, capacity_metric: inst_cap, op: '{op}', "
                         f"horizon: 1h, threshold: '0.2:warning'}}"),
        scale=(0.2, 0.4, 0.1),
        series=lambda t, vs: [s for i, v in enumerate(vs) for s in (
            (f"inst_avail{_labels(t, i)}", _gauge(v * _WEIGHTS[i] * 100)),
            (f"inst_cap{_labels(t, i)}", _gauge(_WEIGHTS[i] * 100)))],
        per_instance=lambda vs: list(vs), total=_weighted_mean,
        gate=lambda total: total < _BAND),
    ("gauge_ratio", "default"): Builder(
        decl=lambda op: (f"{{recipe: gauge_ratio, metric: inst_used, denominator_metric: inst_size, "
                         f"op: '{op}', threshold: '0.5:warning'}}"),
        scale=(0.5, 0.9, 0.1),
        series=lambda t, vs: _gauge_pair(t, vs, "inst_used", "inst_size"),
        per_instance=lambda vs: list(vs), total=_weighted_mean),
    ("gauge_ratio", "instances"): Builder(
        decl=lambda op: (f"{{recipe: gauge_ratio, metric: inst_used_t, denominator_metric: inst_size_t, "
                         f"instances: tenant_total, op: '{op}', threshold: '0.5:warning'}}"),
        scale=(0.5, 0.9, 0.1),
        series=lambda t, vs: _gauge_pair(t, vs, "inst_used_t", "inst_size_t"),
        per_instance=lambda vs: list(vs), total=_weighted_mean),
    # The default (tenant_total) in measure percent, the switch
    # (per_instance_any) in measure delta.
    ("change", "default"): Builder(
        decl=lambda op: (f"{{recipe: change, metric: inst_chg_pct, op: '{op}', window: {_CHANGE_WINDOW}, "
                         f"measure: percent, threshold: '0.5:warning'}}"),
        scale=(0.5, 0.9, 0.1),
        series=lambda t, vs: _change_percent(t, vs, "inst_chg_pct"),
        per_instance=lambda vs: list(vs), total=_weighted_mean),
    ("change", "instances"): Builder(
        decl=lambda op: (f"{{recipe: change, metric: inst_chg_delta, instances: per_instance_any, op: '{op}', "
                         f"window: {_CHANGE_WINDOW}, threshold: '5:warning'}}"),
        scale=(5, 9, 1),
        series=lambda t, vs: _change_delta(t, vs, "inst_chg_delta"),
        per_instance=lambda vs: list(vs), total=sum),
    ("slo_burn_rate", "default"): Builder(
        decl=lambda _op: ("{recipe: slo_burn_rate, metric: inst_err_total, denominator_metric: inst_req_total, "
                          "objective: '99'}"),
        scale=(_slo_threshold(), 0.5, 0.0),
        series=lambda t, vs: [s for i, v in enumerate(vs) for s in (
            (f"inst_err_total{_labels(t, i)}", _counter(v * _WEIGHTS[i])),
            (f"inst_req_total{_labels(t, i)}", _counter(_WEIGHTS[i])))],
        per_instance=lambda vs: list(vs), total=_weighted_mean),
}


@dataclass(frozen=True)
class TrendMasked:
    """A raw-mode forecast case where aggregating first hides the alert:
    ``steady`` holds one value; ``trend`` starts at ``start`` and moves
    ``slope`` a minute toward ``threshold`` without ever becoming the extreme
    the op aggregates with, and is predicted across it within the horizon."""
    op: str
    threshold: float
    steady: float
    start: float
    slope: float

    @property
    def tenant(self) -> str:
        return f"t-forecast-trend-masked-{_slug(self.op)}"

    def decl(self) -> str:
        return (f"{{recipe: forecast, metric: inst_trend, op: '{self.op}', horizon: 1h, "
                f"threshold: '{self.threshold:g}:warning'}}")

    def series(self) -> list[tuple[str, str]]:
        sign = "+" if self.slope >= 0 else "-"
        return [(f"inst_trend{_labels(self.tenant, 0)}", _gauge(self.steady)),
                (f"inst_trend{_labels(self.tenant, 1)}", f"{self.start:g}{sign}{abs(self.slope):g}x{_MINUTES}")]


#: The trend-masked cases: ``<`` is the #4665 review's reproduction (A steady
#: at 50, B falling from 110 by 0.5/min: 60 at 100m, 30 predicted an hour on,
#: threshold 40), ``>`` its mirror.
_TREND_MASKED = (
    TrendMasked(op="<", threshold=40, steady=50, start=110, slope=-0.5),
    TrendMasked(op=">", threshold=60, steady=50, start=-10, slope=0.5),
)
_TREND_EVAL_MIN = _MINUTES
_HORIZON_MIN = 60


#: threshold's reduce (#4990): last reads the instant value; avg/max/min read
#: <reduce>_over_time over the window. One case is two instances under one
#: op: ``steady`` holds one value, ``moving`` is ``base`` except the minutes in
#: ``bumps``. Its expectation per reduce is written here, not derived from the
#: compiler; the test only checks it against the samples as a premise.
_REDUCES = ("last", "avg", "max", "min")
_REDUCE_THRESHOLD = 10
_REDUCE_WINDOW_MIN = 5
_REDUCE_EVAL_MIN = 60
_REDUCE_LEN = 70


@dataclass(frozen=True)
class ReduceCase:
    name: str
    op: str
    steady: float
    base: float
    bumps: tuple[tuple[int, float], ...]
    fires: tuple[str, ...]   # the reduces under which the alert fires

    def tenant(self, reduce: str) -> str:
        return f"t-reduce-{self.name}-{reduce}"

    def decl(self, reduce: str) -> str:
        return (f"{{recipe: threshold, metric: inst_reduce_{self.name.replace('-', '_')}, op: '{self.op}', "
                f"window: {_REDUCE_WINDOW_MIN}m, reduce: {reduce}, for: 0s, "
                f"threshold: '{_REDUCE_THRESHOLD}:warning'}}")

    def samples(self) -> list[float]:
        bumps = dict(self.bumps)
        return [bumps.get(m, self.base) for m in range(_REDUCE_LEN + 1)]

    def series(self, reduce: str) -> list[tuple[str, str]]:
        metric = f"inst_reduce_{self.name.replace('-', '_')}"
        t = self.tenant(reduce)
        return [(f"{metric}{_labels(t, 0)}", f"{self.steady:g}x{_REDUCE_LEN}"),
                (f"{metric}{_labels(t, 1)}", " ".join(f"{v:g}" for v in self.samples()))]


_REDUCE_CASES = (
    # A short rise the instant read sees and the window average does not
    # reach; max sees it too, min does not (it is not sustained).
    ReduceCase("rise", ">", steady=0, base=0, bumps=((59, 20), (60, 20)), fires=("last", "max")),
    # A spike gone at evaluation time: only max over the window catches it.
    ReduceCase("spike", ">", steady=0, base=0, bumps=((57, 40),), fires=("max",)),
    # Above except a one-minute dip: min (sustained above) stays silent.
    ReduceCase("dip", ">", steady=0, base=20, bumps=((58, 0),), fires=("last", "avg", "max")),
    # The mirror under `<`: a dip gone at evaluation time, caught by min only.
    ReduceCase("dip-lt", "<", steady=20, base=20, bumps=((57, 0),), fires=("min",)),
)


def _tenant(recipe, mode, op):
    return f"t-{recipe}-{mode}-{_slug(op)}".replace("_", "-")


def _values(b: Builder, cmp) -> list[float]:
    """[crossing, not crossing]: the first of (high, low, threshold) each way."""
    t, high, low = b.scale
    cands = (high, low, t)
    return [next(c for c in cands if cmp(c, t)), next(c for c in cands if not cmp(c, t))]


@pytest.fixture(scope="module")
def compiled(tmp_path_factory, da_guard_binary):
    """One tree with one tenant per cell, compiled and served once."""
    root = tmp_path_factory.mktemp("instance_semantics")
    confd = root / "conf.d"
    confd.mkdir()
    (confd / "_defaults.yaml").write_text("defaults:\n  cpu: 80\n", encoding="utf-8")
    for recipe, mode, op, _sem in _CELLS:
        b = _BUILDERS.get((recipe, mode))
        if b is None:
            continue  # the cell fails by name below
        tenant = _tenant(recipe, mode, op)
        (confd / f"{tenant}.yaml").write_text(
            f"tenants:\n  {tenant}:\n    _custom_alerts:\n      - {{name: a, {b.decl(op)[1:]}\n",
            encoding="utf-8")
    for c in _TREND_MASKED:
        (confd / f"{c.tenant}.yaml").write_text(
            f"tenants:\n  {c.tenant}:\n    _custom_alerts:\n      - {{name: a, {c.decl()[1:]}\n",
            encoding="utf-8")
    for c in _REDUCE_CASES:
        for reduce in _REDUCES:
            (confd / f"{c.tenant(reduce)}.yaml").write_text(
                f"tenants:\n  {c.tenant(reduce)}:\n    _custom_alerts:\n      - {{name: a, {c.decl(reduce)[1:]}\n",
                encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DA_GUARD_BINARY", da_guard_binary)
        pack = cc.build_pack(confd)
        served = tv.load_served_tree(confd).tenants
    (root / "pack.yaml").write_text(cc._render(pack.rules_yaml), encoding="utf-8")
    return root, served


def _threshold_series(tenant, values):
    out = []
    for row in values.values.get("_custom_alerts") or []:
        labels = {**row["labels"], "component": "custom", "metric": row["metric"],
                  "severity": row["severity"], "tenant": tenant}
        body = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
        out.append((f"user_threshold{{{body}}}", f"{row['value']}x{_MINUTES}"))
    return out


def test_the_matrix_covers_every_op_and_recipe_mode():
    """The cells are read from the contract, not listed: every op of the
    enum and every declared recipe mode that takes an op is in them."""
    assert {op for _, _, op, _ in _CELLS} == set(_CONTRACT["op"]["enum"])
    with_ops = {(r["name"], m) for r in _CONTRACT["recipes"] if _ops(r) for m in r["instances"]}
    assert {(r, m) for r, m, _, _ in _CELLS} == with_ops
    assert {"per_instance_any", "tenant_total"} <= {s for *_, s in _CELLS}


@pytest.mark.parametrize("recipe, mode, op, semantic", _CELLS,
                         ids=[f"{r}-{m}-{_slug(o)}" for r, m, o, _ in _CELLS])
def test_one_instance_crossing(recipe, mode, op, semantic, compiled):
    b = _BUILDERS.get((recipe, mode))
    assert b is not None, f"no builder for recipe {recipe!r} mode {mode!r}: add one to _BUILDERS"
    assert op in _OPS, f"op {op!r} has no Python comparison: add it to _OPS"
    cmp = _OPS[op]
    t = b.scale[0]
    values = _values(b, cmp)
    each = b.per_instance(values)
    assert [cmp(v, t) for v in each] == [True, False], (
        f"premise: only the first instance crosses {op} {t}: {each}")
    if semantic == "per_instance_any":
        fires = True
    elif semantic == "tenant_total":
        total = b.total(values)
        fires = cmp(total, t) and b.gate(total)
    else:
        raise AssertionError(f"unknown instance semantic {semantic!r} in the contract")

    root, served = compiled
    tenant = _tenant(recipe, mode, op)
    assert tenant in served, f"{tenant} is not served: {sorted(served)}"
    series = b.series(tenant, values) + _threshold_series(tenant, served[tenant])
    (root / f"{tenant}.test.yaml").write_text(yaml.safe_dump({
        "rule_files": ["pack.yaml"],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [{"series": s, "values": v} for s, v in series],
            "promql_expr_test": [
                # A silent cell is only evidence while both sides of the
                # comparison exist: the tenant's threshold row and its metric
                # side (a pack that fails to load is silent too). `==` has no
                # metric-side record: its core compares the raw series, which
                # are this test's own input.
                *({"expr": f'clamp_max(count by (tenant) ({{__name__=~"{name}", tenant="{tenant}"}}), 1)',
                   "eval_time": _EVAL,
                   "exp_samples": [{"labels": f'{{tenant="{tenant}"}}', "value": 1}]}
                  for name in ("custom:threshold:.+", "custom:(metric|fcbase):.+")
                  if not (op == "==" and name.startswith("custom:(metric"))),
                {"expr": f'max by (tenant) (ALERTS{{alertstate="firing", component="custom", tenant="{tenant}"}})',
                 "eval_time": _EVAL,
                 "exp_samples": [{"labels": f'{{tenant="{tenant}"}}', "value": 1}] if fires else []},
            ],
        }],
    }, sort_keys=False), encoding="utf-8")
    r = subprocess.run([_PROMTOOL, "test", "rules", f"{tenant}.test.yaml"], cwd=root,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, (
        f"{recipe}/{mode} op {op} declares {semantic}: two instances {values} (each {each}), "
        f"threshold {t}, expected {'FIRING' if fires else 'silent'}\n{r.stdout}\n{r.stderr}")


@pytest.mark.parametrize("case", _TREND_MASKED, ids=[f"trend-masked-{_slug(c.op)}" for c in _TREND_MASKED])
def test_a_steady_instance_does_not_mask_a_trending_one(case, compiled):
    """A raw-mode forecast fires when ONE instance is predicted across the
    threshold, even while another, steady instance holds the extreme current
    value. Predicting the min/max aggregate reads the steady instance alone
    (flat, never across) and stays silent; predicting each instance and then
    aggregating fires. The expectation is fixed here, independent of the
    contract's declaration (#4665 review)."""
    cmp = _OPS[case.op]
    extreme = min if case.op in ("<", "<=") else max
    trend = [case.start + case.slope * m for m in range(_TREND_EVAL_MIN + 1)]
    # Premise: the aggregate is the steady instance at every sample up to the
    # evaluation, so a prediction of it is flat and does not cross ...
    assert all(extreme(case.steady, v) == case.steady for v in trend), trend
    assert not cmp(case.steady, case.threshold)
    # ... while the trending instance, not across now, is predicted across.
    now, predicted = trend[-1], trend[-1] + case.slope * _HORIZON_MIN
    assert not cmp(now, case.threshold) and cmp(predicted, case.threshold)

    root, served = compiled
    assert case.tenant in served, f"{case.tenant} is not served: {sorted(served)}"
    series = case.series() + _threshold_series(case.tenant, served[case.tenant])
    eval_time = f"{_TREND_EVAL_MIN}m"
    (root / f"{case.tenant}.test.yaml").write_text(yaml.safe_dump({
        "rule_files": ["pack.yaml"],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [{"series": s, "values": v} for s, v in series],
            "promql_expr_test": [
                {"expr": f'max by (tenant) (ALERTS{{alertstate="firing", component="custom", tenant="{case.tenant}"}})',
                 "eval_time": eval_time,
                 "exp_samples": [{"labels": f'{{tenant="{case.tenant}"}}', "value": 1}]},
            ],
        }],
    }, sort_keys=False), encoding="utf-8")
    r = subprocess.run([_PROMTOOL, "test", "rules", f"{case.tenant}.test.yaml"], cwd=root,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, (
        f"raw forecast op {case.op} threshold {case.threshold:g}: steady instance at {case.steady:g}, "
        f"trending one at {now:g}, predicted {predicted:g} in {_HORIZON_MIN}m: expected FIRING at "
        f"{eval_time}\n{r.stdout}\n{r.stderr}")


def _reduce(reduce: str, window: list[float]) -> float:
    return {"last": lambda w: w[-1], "avg": lambda w: sum(w) / len(w), "max": max, "min": min}[reduce](window)


@pytest.mark.parametrize("case, reduce", [(c, r) for c in _REDUCE_CASES for r in _REDUCES],
                         ids=[f"reduce-{c.name}-{r}" for c in _REDUCE_CASES for r in _REDUCES])
def test_threshold_reduce_reads_the_window(case, reduce, compiled):
    """threshold's reduce: last compares the instant value (what every
    threshold compiled to before reduce existed); avg/max/min compare
    <reduce>_over_time over the window, per instance, before the
    per_instance_any aggregation. The steady instance never crosses."""
    cmp = _OPS[case.op]
    fires = reduce in case.fires
    samples = case.samples()
    assert not cmp(case.steady, _REDUCE_THRESHOLD)
    # Premise: the expectation holds whether the range includes its left
    # edge (Prometheus 2) or not (Prometheus 3).
    e, w = _REDUCE_EVAL_MIN, _REDUCE_WINDOW_MIN
    for window in (samples[e - w + 1:e + 1], samples[e - w:e + 1]):
        got = cmp(_reduce(reduce, window), _REDUCE_THRESHOLD)
        assert got == fires, f"premise: {reduce} over {window} {case.op} {_REDUCE_THRESHOLD} is {got}"

    root, served = compiled
    tenant = case.tenant(reduce)
    assert tenant in served, f"{tenant} is not served: {sorted(served)}"
    series = case.series(reduce) + _threshold_series(tenant, served[tenant])
    eval_time = f"{_REDUCE_EVAL_MIN}m"
    (root / f"{tenant}.test.yaml").write_text(yaml.safe_dump({
        "rule_files": ["pack.yaml"],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [{"series": s, "values": v} for s, v in series],
            "promql_expr_test": [
                # Silence is only evidence while both sides of the comparison exist.
                *({"expr": f'clamp_max(count by (tenant) ({{__name__=~"{name}", tenant="{tenant}"}}), 1)',
                   "eval_time": eval_time,
                   "exp_samples": [{"labels": f'{{tenant="{tenant}"}}', "value": 1}]}
                  for name in ("custom:threshold:.+", "custom:metric:.+")),
                {"expr": f'max by (tenant) (ALERTS{{alertstate="firing", component="custom", tenant="{tenant}"}})',
                 "eval_time": eval_time,
                 "exp_samples": [{"labels": f'{{tenant="{tenant}"}}', "value": 1}] if fires else []},
            ],
        }],
    }, sort_keys=False), encoding="utf-8")
    r = subprocess.run([_PROMTOOL, "test", "rules", f"{tenant}.test.yaml"], cwd=root,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, (
        f"threshold reduce {reduce} op {case.op} ({case.name}): expected "
        f"{'FIRING' if fires else 'silent'} at {eval_time}\n{r.stdout}\n{r.stderr}")
