"""The container loop record's hold is derived, not chosen (#5014).

`tenant:container_loop:by_container` holds "N events within window W, one of
them within the recency window R" for H. ContainerCrashLoop's restart arm and
ContainerOOMKilledCritical both read it. A loop of period P puts N events in W
only while P <= W/(N-1); at that period the condition is true for a moment once
per cycle, so a hold shorter than W/(N-1) lets the alert resolve and re-notify
every cycle, and a longer one only delays the resolve. So H == W/(N-1).

That is the bound for a strictly periodic loop. Uneven gaps (alternating
28m/31m, 10m/45m) can still put up to ~59m between the moments the condition
holds, so such a loop re-notifies under this hold (#5014). Bridging them needs
a longer hold, i.e. a later resolve; that is a decision, made by changing this
test, not something to slip in by editing the pack.

Every number is read out of the shipped rule pack, so changing the window, the
threshold or the hold alone fails here. What each value does to notifications is
pinned in rule-pack-kubernetes-loop-hold_test.yaml.

The hold reads the loop record less the canonical maintenance clause, so
events in a maintenance window are not held and do not fire once it ends
(#5014); those two records run on the central Prometheus, where the
threshold-exporter serves the maintenance series (ADR-004), as the split tool
routes groups.
"""
from __future__ import annotations

import re
from pathlib import Path

import sys

import yaml

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "rule-packs" / "rule-pack-kubernetes.yaml"

LOOP = "tenant:container_loop:by_container"
LOOP_NOW = "tenant:container_loop_now:by_container"
UNMUTED = "tenant:container_loop_unmuted:by_container"
COUNTS = ("tenant:container_restarts_1h:by_container", "tenant:container_oom_events_1h:by_container")
READERS = ("ContainerCrashLoop", "ContainerOOMKilledCritical")

sys.path.insert(0, str(REPO / "scripts" / "tools" / "dx"))
sys.path.insert(0, str(REPO / "scripts" / "tools" / "ops"))
from generate_rulepack_derived import MAINTENANCE_TAIL  # noqa: E402  (the one spelling)
from generate_rule_pack_split import split_rule_pack  # noqa: E402  (which plane a group runs on)

_UNIT = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0, "y": 31536000.0}
_DUR = re.compile(r"(\d+)(ms|[smhdwy])")


def _seconds(text: str) -> float:
    parts = _DUR.findall(text)
    assert parts and "".join(n + u for n, u in parts) == text, f"not a PromQL duration: {text!r}"
    return sum(int(n) * _UNIT[u] for n, u in parts)


def _ranges(expr: str) -> set[float]:
    return {_seconds(m) for m in re.findall(r"\[([0-9a-z]+)\]", expr)}


def _rules() -> list[dict]:
    doc = yaml.safe_load(PACK.read_text(encoding="utf-8"))
    return [r for g in doc["groups"] for r in g["rules"]]


def _expr(name: str) -> str:
    hits = [r["expr"] for r in _rules() if r.get("record") == name or r.get("alert") == name]
    assert len(hits) == 1, f"{name}: expected one rule in {PACK.name}, found {len(hits)}"
    return hits[0]


def test_hold_is_window_over_threshold_minus_one():
    windows = set()
    for name in COUNTS:
        got = _ranges(_expr(name))
        assert len(got) == 1, f"{name}: counts over more than one window {sorted(got)}"
        windows |= got
    assert len(windows) == 1, f"restart and OOM counts use different windows {sorted(windows)}"
    window = windows.pop()

    loop_now = _expr(LOOP_NOW)
    for name in COUNTS:
        assert name in loop_now, f"{LOOP_NOW} no longer reads {name}"
    thresholds = re.findall(r"\)\s*>=\s*(\d+)\s*$", loop_now.strip())
    assert len(thresholds) == 1, f"{LOOP_NOW}: no single trailing '>= N' threshold"
    threshold = int(thresholds[0])
    assert threshold >= 2

    recency = _ranges(loop_now)
    assert len(recency) == 1, f"{LOOP_NOW}: recency windows differ {sorted(recency)}"
    assert recency.pop() < window

    assert _expr(UNMUTED).strip() == f"{LOOP_NOW}\n{MAINTENANCE_TAIL}", (
        f"{UNMUTED} must be {LOOP_NOW} less the maintenance clause, so the window's events are not held (#5014)")
    loop = _expr(LOOP)
    assert UNMUTED in loop and "max_over_time" in loop, f"{LOOP} is no longer a hold of {UNMUTED}"
    holds = _ranges(loop)
    assert len(holds) == 1
    assert holds.pop() == window / (threshold - 1), (
        f"{LOOP} hold must be window/(threshold-1) = {window / (threshold - 1):.0f}s"
    )


def _reads(name: str, stop: frozenset[str] = frozenset()) -> set[str]:
    """Every record `name` reads, following records through records; a record
    in `stop` is still reported but not followed."""
    records = {r["record"]: r["expr"] for r in _rules() if "record" in r}
    seen: set[str] = set()
    todo = [_expr(name)]
    while todo:
        expr = todo.pop()
        for rec, body in records.items():
            if rec not in seen and re.search(re.escape(rec) + r"(?![\w:])", expr):
                seen.add(rec)
                if rec not in stop:
                    todo.append(body)
    return seen


def test_both_alerts_read_the_held_record():
    for alert in READERS:
        reads = _reads(alert, stop=frozenset({LOOP}))
        assert LOOP in reads, f"{alert} does not read {LOOP}"
        for unheld in (LOOP_NOW, UNMUTED):
            assert unheld not in reads, f"{alert} reads the unheld {unheld} besides the hold"


def test_the_maintenance_gate_and_the_hold_run_on_central():
    """The threshold-exporter serves the maintenance series on the central
    Prometheus (ADR-004): on an edge without it the gate would match nothing
    and hold the window's events."""
    doc = yaml.safe_load(PACK.read_text(encoding="utf-8"))
    _, central = split_rule_pack(doc["groups"])
    on_central = {r.get("record") for g in central for r in g["rules"]}
    for name in (UNMUTED, LOOP):
        assert name in on_central, f"{name} would run on the edge, where the maintenance series is absent"
