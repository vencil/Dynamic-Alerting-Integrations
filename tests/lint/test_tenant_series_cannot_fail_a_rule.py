"""One tenant's series cannot make Prometheus fail a shipped rule (#5140).

A rule that fails fires for nobody, so one tenant's exporter would silence
every tenant. Two series that differ in one label are enough where the rule
makes that label equal on both (`label_replace`, the alert's own `labels:`) or
matches one-to-one without it. Here every metric a tenant's exporter can serve
is served by tenant t-a in such pairs — for every label the pack mentions — and
promtool evaluates the pack. Names the scrape drops (test_reserved_series.py)
are left out; the platform's own series are served as they are.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import _lib_consumer_read
import _lib_metric_sources as sources

REPO = Path(__file__).resolve().parents[2]
PACKS = [*_lib_consumer_read.RULE_PACKS.files_under(REPO),
         *_lib_consumer_read.COMPILED_EXAMPLES.files_under(REPO)]

#: What the scrape writes; an exporter's own arrive as `exported_…`.
TARGET = {"tenant": "t-a", "namespace": "t-a", "pod": "p1", "instance": "i1",
          "service": "s", "env": "e", "job": sources.TENANT_EXPORTER_JOB}
#: Labels a rule may carry without naming them in the pack.
ALWAYS = {"zz", "da_cluster", "version", "alertname", "severity", "exported_tenant"}
VALUES = ("", "default", "a", "1")

pytestmark = [pytest.mark.usefixtures("da_read_env"),
              pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not installed")]


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _a_match(pattern: str) -> str:
    """A value *pattern* matches: its first alternative, each class of
    characters read as one digit."""
    first = re.split(r"\|", re.sub(r"\(\??:?([^()|]*)[^()]*\)", r"\1", pattern))[0]
    value = re.sub(r"\[[^\]]*\][+*]?|\\d[+*]?|\.[+*]?", "1", first).replace("\\", "")
    return value if re.fullmatch(pattern, value) else "1"


def _series(rules: list[dict]) -> "tuple[list[str], set[str]]":
    """→ (input series, the tenant-served metric names among them)."""
    selectors: dict[tuple, tuple[str, dict]] = {}
    words = set(ALWAYS)
    for tree in _lib_consumer_read.promql_shape([r["expr"] for r in rules]):
        for n in _walk(tree):
            words |= set(n["labels"]) if n.get("kind") == "aggregate" else set()
            if n.get("kind") == "binary" and n["matching"]:
                words |= set(n["matching"]["labels"]) | set(n["matching"]["include"] or [])
            if n.get("kind") == "string" and re.fullmatch(r"[a-z_]\w*", n["value"]):
                words.add(n["value"])
            if n.get("kind") == "selector" and n["name"]:
                want = {m["name"]: m["value"] if m["type"] == "=" else _a_match(m["value"])
                        for m in n["matchers"]
                        if m["type"] in ("=", "=~") and m["name"] != "__name__"}
                words |= {m["name"] for m in n["matchers"]} - {"__name__"}
                selectors[(n["name"], tuple(sorted(want.items())))] = (n["name"], want)
    for r in rules:
        words |= set(r.get("labels") or {})
    words -= set(TARGET) | {"__name__"}
    reserved = re.compile(sources.reserved_series_regex())
    recorded = {r["record"] for r in rules if "record" in r}

    out, served = set(), set()

    def add(name: str, labels: dict) -> None:
        pairs = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()) if v)
        out.add(f"{name}{{{pairs}}}")

    for name, want in selectors.values():
        if name in recorded or re.match(rf"(?:{'|'.join(sources.RECORDED_PREFIXES)}):", name):
            continue
        if reserved.fullmatch(name):
            for tenant in ("t-a", "t-b"):
                add(name, {"job": "platform", **want, "tenant": tenant})
            if name == "up":
                add(name, {**TARGET, **want})
            continue
        served.add(name)
        add(name, {**want, **TARGET, "instance": "i2", "pod": "p2"})
        for label in words - set(want):
            for value in VALUES:
                add(name, {**want, label: value, **TARGET})
    return sorted(out), served


def _compared_to_zero(rules: list[dict]) -> set[str]:
    return {name for r in rules for name in re.findall(r"(\w+)(?:\{[^}]*\})?\s*== 0\b", r["expr"])}


def _evaluate(tmp_path: Path, pack: Path, series: list[str], values: str,
              zero: "set[str]" = frozenset()) -> str:
    doc = {"rule_files": [str(pack)], "evaluation_interval": "10m",
           "tests": [{"interval": "1m",
                      "input_series": [{"series": s, "values": "0x120" if s.split("{")[0] in zero else values}
                                       for s in series],
                      "promql_expr_test": [{"expr": "vector(1)", "eval_time": "2h",
                                            "exp_samples": [{"labels": "{}", "value": 1}]}]}]}
    path = tmp_path / "t.yaml"
    path.write_text(yaml.dump(doc, width=10**6), encoding="utf-8")
    run = subprocess.run(["promtool", "test", "rules", str(path)], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=120, check=False)
    return "" if run.returncode == 0 else run.stdout + run.stderr


def _pack_rules(pack: Path) -> list[dict]:
    doc = yaml.safe_load(pack.read_text(encoding="utf-8"))
    return [r for g in doc.get("groups") or [] for r in g["rules"]]


@pytest.mark.parametrize("values", ["0x120", "1x120", "5+70x120"], ids=["zero", "one", "rising"])
@pytest.mark.parametrize("pack", PACKS, ids=lambda p: p.stem)
def test_no_rule_fails_on_what_a_tenant_can_serve(tmp_path, pack, values):
    series, _ = _series(_pack_rules(pack))
    failed = sorted(set(re.findall(r"(?:rule|group): .*", _evaluate(tmp_path, pack, series, values))))
    assert not failed, "\n".join(line[:300] for line in failed)


@pytest.mark.parametrize("pack", PACKS, ids=lambda p: p.stem)
def test_nor_where_one_metric_is_zero_and_another_is_not(tmp_path, pack):
    """A rule of `a == 0 and b > 0` yields nothing while every metric has one
    value, so its labels would not be judged."""
    rules = _pack_rules(pack)
    failed = sorted(set(re.findall(r"(?:rule|group): .*", _evaluate(
        tmp_path, pack, _series(rules)[0], "5+70x120", _compared_to_zero(rules)))))
    assert not failed, "\n".join(line[:300] for line in failed)


def test_the_packs_read_what_a_tenant_serves():
    """Not passing because nothing was served."""
    served = {name for p in PACKS for name in _series(_pack_rules(p))[1]}
    assert {"mysql_up", "redis_up", "order_queue_depth"} <= served
    assert len(served) > 100


@pytest.mark.parametrize("expr,labels", [
    ('label_replace(m_a, "pack", "x", "", "")', {}),
    ('m_a and on(tenant) (m_a == 1)', {"pack": "x"}),
    ('m_a * on(tenant) m_a', {}),
], ids=["label_replace", "an alert's own label", "a one-to-one match"])
def test_a_rule_that_can_fail_is_caught(tmp_path, expr, labels):
    rules = [{"alert": "A", "expr": expr, "labels": {"severity": "warning", **labels}}]
    pack = tmp_path / "pack.yaml"
    pack.write_text(yaml.safe_dump({"groups": [{"name": "g", "rules": rules}]}), encoding="utf-8")
    assert "err" in _evaluate(tmp_path, pack, _series(rules)[0], "1x120")
