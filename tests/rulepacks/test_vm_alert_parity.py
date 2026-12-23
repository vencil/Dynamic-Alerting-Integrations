"""Dual-engine rule-pack alerting parity: run every promtool unit-test fixture through
VictoriaMetrics' ``vmalert-tool unittest`` (the MetricsQL engine vmalert runs in
production) and require parity with Prometheus (promtool) EXCEPT for divergences that are
explicitly catalogued in ``vm_deviation_catalog.yaml``.

Why this exists (see docs/integration/victoriametrics-integration.md known-limitations):
MetricsQL deviates from PromQL *by design* (rate / increase / changes at series cold-start,
etc.; VM explicitly does not target 100% PromQL compatibility). A fixture that is green on
promtool can therefore diverge on vmalert, so VM-backend tenants need the production engine
in the loop. promtool stays the Prometheus-backend oracle (Makefile ``rulepack-promtool-test`` + CI
"Lint Rule Packs"); this is the SOLE per-PR VictoriaMetrics-backend oracle — the full fixture
set (fire/no-fire + labels + annotations + ``for:`` + range-function layer) on the MetricsQL
engine. The on-demand ``test_vm_backend_parity.py`` anchor (run on VM-version bumps) licenses
trusting this in-memory tool as a real-vmsingle proxy by cross-checking the two at the pinned
engine version (#947 consolidation).

Gate semantics:
  * uncatalogued fixture diverges on vmalert  -> FAIL (a new, undocumented divergence)
  * catalogued fixture fails at exactly its    -> pass (documented + accepted)
    catalogued points
  * catalogued fixture fails at any other set  -> FAIL (worse: a new point; healed: a
    of points (none included)                     point gone — the catalog stays == reality)

Scope (honest boundary): this is **in-memory rule-evaluation parity** — the MetricsQL math
+ the ``for:`` state machine on synthetic ``input_series``. It does NOT replicate real-TSDB
storage semantics: stale markers, scrape-gap handling and ``-search.maxStalenessInterval``
are modelled by the unittest harness, not the production vmstorage. The MetricsQL math is
verified bit-identical to a live vmsingle (rate cold-start spot-check), but the staleness/
gap *timing* is not, so a storage-layer staleness / absence-over-real-gaps divergence can
still pass here. That storage-layer axis is now characterized on-demand by the sibling
``test_vm_replay_staleness.py`` (``vmalert -replay`` over real gaps against a real vmsingle;
#947 + ADR-106) — pinned as a divergence characterization, not yet promoted to a per-PR gate.

vmalert-tool is located via $VMALERT_TOOL, then PATH (vmalert-tool / vmalert-tool-prod),
then the dev-container default /tmp/vm/vmalert-tool-prod. If none is found the whole module
is skipped (CI provisions it like promtool).
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import compile_custom_alerts  # (scripts/tools/dx on sys.path: conftest)
from vm_harness import find_vmalert_tool  # shared #968 harness (binary discovery only)

_HERE = Path(__file__).resolve().parent          # <repo>/tests/rulepacks
_REPO = _HERE.parents[1]                          # <repo>
_RULE_PACKS = _REPO / "rule-packs"
_CATALOG = _HERE / "vm_deviation_catalog.yaml"

_VMALERT_TOOL = find_vmalert_tool()

pytestmark = pytest.mark.skipif(
    _VMALERT_TOOL is None,
    reason="vmalert-tool not found (set $VMALERT_TOOL or put it on PATH); CI provisions it",
)


def _catalog() -> dict[str, dict]:
    """Deviation-catalog entries keyed by fixture name. Each entry's ``failures`` is
    LOAD-BEARING (the exact points test_rulepack_parity_on_vmalert accepts), not just
    documentation."""
    if not _CATALOG.exists():
        return {}
    data = yaml.safe_load(_CATALOG.read_text(encoding="utf-8")) or {}
    catalog: dict[str, dict] = {}
    for d in data.get("deviations") or []:
        fixture = d["fixture"]
        if fixture in catalog:
            # Fail LOUD on a repeated fixture: a plain dict comprehension would silently
            # last-wins, dropping the earlier entry and weakening the gate
            # (a real divergence could go uncatalogued under the shadowed key). (#958 CodeRabbit)
            raise ValueError(
                f"vm_deviation_catalog.yaml: duplicate fixture {fixture!r} — a repeated entry "
                f"silently overwrites the earlier one and weakens the gate. Merge the "
                f"duplicates into ONE entry (combine their `failures`)."
            )
        catalog[fixture] = d
    return catalog


def _catalogued_fixtures() -> set[str]:
    return set(_catalog())


_VALID_DIRECTIONS = frozenset({"under-fire", "over-fire", "mismatch"})
_POINT_KEYS = ("test", "at", "alert", "direction")


def _point(f: dict) -> tuple[str, str, str, str]:
    """One failing assertion as the catalog spells it: (test, at, alert, direction)."""
    return (f["group"], f["time"], f["alert"], f["direction"])


def _pinned_failures(fixture: str, entry: dict) -> Counter:
    """Validate a catalogued entry and return its ``failures`` as a multiset of
    (test, at, alert, direction).

    #964: the gate compares the exact points, not the set of (alert, direction) —
    a catalogued divergence that starts failing at more evaluation times passed
    the set comparison unseen. vmalert-tool evaluates in memory and is
    deterministic, so there is no run-to-run spread to tolerate. Fails LOUD on a
    malformed entry — a catalog error, not a divergence."""
    points = entry.get("failures")
    ok = isinstance(points, list) and points and all(
        isinstance(p, dict) and set(p) == set(_POINT_KEYS)
        and all(isinstance(p[k], str) for k in _POINT_KEYS)
        and all(p[k] for k in _POINT_KEYS if k != "test")
        and p["direction"] in _VALID_DIRECTIONS
        for p in points)
    assert ok, (
        f"{fixture}: malformed vm_deviation_catalog.yaml entry — `failures` must be a "
        f"non-empty list of {{{', '.join(_POINT_KEYS)}}} with every value a string, "
        f"non-empty but for `test` (\"\" = a test with no `name:`), and direction ∈ {sorted(_VALID_DIRECTIONS)} (got {points!r}). Fix the "
        f"catalog entry — this is a catalog error, not a rule divergence."
    )
    return Counter(tuple(p[k] for k in _POINT_KEYS) for p in points)


def _failures_block(points: Counter) -> str:
    """*points* as the catalog's ``failures:`` lines, ready to paste."""
    q = json.dumps   # a JSON string is a YAML flow scalar: any test name pastes back intact
    return "\n".join(
        f"      - {{test: {q(t)}, at: {q(at)}, alert: {q(a)}, direction: {q(d)}}}"
        for t, at, a, d in sorted(points.elements()))


# ⚠️ ACTION-ITEM (gate-hardening, Gemini #958 review): regex-parsing vmalert-tool's
# human-readable stdout is a SHORT-TERM compromise — the SRE-canonical fragility of scraping
# CLI text, brittle against output-format drift across VM versions. The ROOT fix is upstream
# structured output: `vmalert-tool unittest --output=json`, which our pinned engine v1.146.0
# does NOT provide (no JSON mode). When a VM release ships JSON unittest output, switch this
# parser to it and retire the line-anchored regex below. Until then,
# test_failure_parser_pins_vmalert_format is the drift tripwire that fails LOUD on a format change.
#
# vmalert-tool unittest (v1.146.0) prints one block per FAILING assertion, and the block's
# FIRST line names its kind — the only reliable boundary:
#   alert assertion:  [testGroupName: <test name>,]   ← only when the test has a `name:`
#                     groupname: <g>, alertname: <A>, time: <T>,  exp:[...], got:[...]
#   expr assertion:   expr: "<q>", time: <T>,  exp: <sample>, got: <sample>
# Splitting on ``testGroupName:`` (the pre-#964 parser) folded an unnamed test's or an expr
# assertion's failure into the block before it and dropped it — a new divergence there
# passed. Every block is now split at a line-start ``groupname:`` / ``expr:``; the test name
# is the ``testGroupName:`` line right before it, "" when there is none.
# Direction is read from emptiness: under-fire = expected alerts but none fired
# (exp non-empty, got:[]); over-fire = expected none but fired (exp:[], got non-empty);
# mismatch = both non-empty but differ (label/annotation/value drift).
# Every field is matched LINE-ANCHORED (``(?m)^[ \t]*``) so a rendered annotation/label
# *value* containing ``exp:[]`` / ``got:[]`` / ``testGroupName:`` / ``groupname:`` cannot
# corrupt emptiness detection or inject a phantom block (such a value sits mid-line after
# ``Annotations:{``/``Labels:{``). alertname is captured as ``[^,]*`` (not ``\S+``) so an
# empty alertname yields "" -> a point no catalog entry can pin, never a dropped failure.
# test_failure_parser_pins_vmalert_format pins the format + a poison case + the mixed shape.
_HEAD_SPLIT_RE = re.compile(r"(?m)^[ \t]*(?=groupname:|expr:)")
_TEST_NAME_RE = re.compile(r"(?m)^[ \t]*testGroupName:[ \t]*(?P<name>.*?),[ \t]*\Z")
_FAIL_HEAD_RE = re.compile(r"\Agroupname:[^\n]*?alertname:[ \t]*(?P<alert>[^,]*?)[ \t]*,[ \t]*time:[ \t]*(?P<time>[^,]+?)[ \t]*,")
_EXPR_HEAD_RE = re.compile(r"\Aexpr:[ \t]*(?P<expr>.*?),[ \t]*time:[ \t]*(?P<time>[^,]+?)[ \t]*,")
_EMPTY_EXP_RE = re.compile(r"(?m)^[ \t]*exp:[ \t]*\[[ \t]*\]")
_EMPTY_GOT_RE = re.compile(r"(?m)^[ \t]*got:[ \t]*\[[ \t]*\]")


def _parse_vmalert_failures(output: str) -> list[dict]:
    """Parse vmalert-tool unittest failure output -> [{group, alert, time, direction, expr}],
    one per failing assertion: ``alert`` for an alert assertion, ``expr`` (the query, quoted
    as printed) for an expr assertion, the other None. Pass stdout+stderr concatenated (the
    failure detail's stream is not contracted)."""
    failures: list[dict] = []
    chunks = _HEAD_SPLIT_RE.split(output)
    for before, chunk in zip(chunks, chunks[1:]):
        name = _TEST_NAME_RE.search(before.rstrip())
        group = name.group("name") if name else ""
        head = _FAIL_HEAD_RE.match(chunk)
        if head is None:
            expr = _EXPR_HEAD_RE.match(chunk)
            assert expr, f"vmalert-tool assertion block not understood:\n{chunk[:500]}"
            failures.append({"group": group, "alert": None, "time": expr.group("time"),
                             "direction": "mismatch", "expr": expr.group("expr")})
            continue
        exp_empty = bool(_EMPTY_EXP_RE.search(chunk))
        got_empty = bool(_EMPTY_GOT_RE.search(chunk))
        direction = ("under-fire" if got_empty and not exp_empty else
                     "over-fire" if exp_empty and not got_empty else "mismatch")
        failures.append({"group": group, "alert": head.group("alert"),
                         "time": head.group("time"), "direction": direction, "expr": None})
    return failures


def _assert_exact_points(fixture: str, pinned: Counter, failures: list[dict], output: str) -> None:
    """The #964 verdict for a catalogued fixture: no expr assertion diverges (the catalog
    pins alert assertions only), and the failing alert assertions are exactly *pinned*.
    A NEW point (another alert, a flipped direction, the same divergence at more
    evaluation times, an unnamed test) is a worse divergence; a GONE point has healed."""
    exprs = [f for f in failures if f["expr"] is not None]
    assert not exprs, (
        f"{fixture}: an expr assertion diverges on vmalert-tool. The catalog pins alert "
        f"assertions only, so this is a new divergence: fix the rule (or the assertion).\n"
        + "".join(f"  • @{f['time']}: expr {f['expr']}\n"
                  for f in exprs)
        + f"\n--- full vmalert-tool output ---\n{output}"
    )
    actual = Counter(_point(f) for f in failures)
    new, gone = actual - pinned, pinned - actual
    assert not new and not gone, (
        f"{fixture}: vmalert-tool fails at other points than vm_deviation_catalog.yaml "
        f"pins. A NEW point (another alert, a flipped direction, or the same divergence "
        f"at more evaluation times) is a worse divergence: fix the rule, or explain it in "
        f"the entry. A point that is GONE has healed: drop it.\n"
        + "".join(f"  + new:  [{a}] {t or '<unnamed test>'} @{at}: {d}\n"
                  for t, at, a, d in sorted(new.elements()))
        + "".join(f"  - gone: [{a}] {t or '<unnamed test>'} @{at}: {d}\n"
                  for t, at, a, d in sorted(gone.elements()))
        + f"\nThe entry's `failures:` as vmalert-tool reports them now:\n"
        f"    failures:\n{_failures_block(actual)}\n"
        + f"\n--- full vmalert-tool output ---\n{output}"
    )


#: The custom-alert recipes' goldens (one per recipe and mode, run on promtool by
#: tests/dx/test_custom_alerts_promtool.py against the compiled example tree). A
#: tenant's own alerts are evaluated by vmalert as much as the shipped packs, so they
#: are judged here too, under the name ``recipe-<golden>_test.yaml``.
_RECIPE_GOLDENS = _REPO / "tests" / "dx" / "fixtures" / "custom_alerts_promtool"
_RECIPE_EXAMPLES = _REPO / "rule-packs" / "recipes" / "examples" / "conf.d"
_RECIPE_PACK = "rule-pack-custom-alerts.yaml"      # what each golden's rule_files names


def _recipe_fixture(golden: Path) -> str:
    return f"recipe-{golden.stem}_test.yaml"


def _fixtures() -> list[str]:
    return sorted([p.name for p in _HERE.glob("*_test.yaml")]
                  + [_recipe_fixture(p) for p in _RECIPE_GOLDENS.glob("*.yaml")])


def test_every_recipe_is_judged_on_vmalert() -> None:
    """Each recipe kind of the contract has a golden among the fixtures: a new recipe
    without one would run on VictoriaMetrics for the first time at a tenant's."""
    contract = json.loads((_REPO / "components/threshold-exporter/app/pkg/config"
                           / "recipe_contract.json").read_text(encoding="utf-8"))
    rules = "".join(p.read_text(encoding="utf-8") for p in _RECIPE_GOLDENS.glob("*.yaml"))
    kinds = [r["name"] for r in contract["recipes"] if r["status"] == "active"]
    missing = [k for k in kinds if f"alertname: Custom_{k}__" not in rules]
    assert kinds and not missing, missing


@pytest.fixture(scope="session")
def xlate_dir(tmp_path_factory, da_guard_binary) -> Path:
    """Copy tests/rulepacks/*.yaml into a tmp dir, transforming each ``*_test.yaml`` so it
    is consumable by vmalert-tool: rename ``promql_expr_test`` -> ``metricsql_expr_test``
    (VM uses the latter key) and resolve ``../../rule-packs/`` to an absolute path. Sibling
    ``*.rules.yaml`` are copied alongside so relative ``rule_files`` still resolve — a
    single-file copy would make those silently "not found" and look like a divergence.
    """
    dst = tmp_path_factory.mktemp("rulepacks_vm")
    for src in _HERE.glob("*.yaml"):
        shutil.copy2(src, dst / src.name)
    for golden in _RECIPE_GOLDENS.glob("*.yaml"):
        shutil.copy2(golden, dst / _recipe_fixture(golden))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DA_GUARD_BINARY", da_guard_binary)
        pack = compile_custom_alerts.build_pack(_RECIPE_EXAMPLES)
    (dst / _RECIPE_PACK).write_text(
        compile_custom_alerts._render(pack.rules_yaml), encoding="utf-8")
    for fixture in dst.glob("*_test.yaml"):
        text = fixture.read_text(encoding="utf-8")
        text = text.replace("promql_expr_test", "metricsql_expr_test")
        text = text.replace("../../rule-packs/", f"{_RULE_PACKS.as_posix()}/")
        fixture.write_text(text, encoding="utf-8")
    return dst


#: Wall-clock limit for one ``vmalert-tool unittest`` run. It is there to end a
#: run that hangs, not to judge speed: vmalert-tool replays every evaluation
#: interval up to a group's largest ``eval_time``, so a fixture's cost is its
#: steps times the rules it loads. The heaviest today
#: (tenant-log-query-platform: six groups reaching 1530m for an ``offset 1d``
#: baseline; unset-thresholds: sixteen groups over eleven packs) take 70-150 s
#: on a 4-core machine under load, and the earlier limit of 120 s failed the
#: required check on a slow runner with nothing wrong (#4118).
_VMALERT_TIMEOUT_S = 600

#: The Go runtime of each vmalert-tool run gets ONE OS thread for Go code.
#: Measured on a 4-core machine, the heaviest fixture (tenant-log-query-platform)
#: alone: GOMAXPROCS=1 took 109-112 s wall at 0.99 CPU/wall, while 2, 4 or the
#: default took 171-229 s at 1.2-1.35 CPU/wall — more threads spend ~120 s of
#: extra CPU and finish LATER. So the extra threads are pure contention, and
#: with xdist running one fixture per core they also starve the neighbours:
#: the whole module took 689 s serial and 301 s on four workers by default,
#: 404 s serial and 191 s on four workers with GOMAXPROCS=1 (#4224). Set on
#: the vmalert-tool child only, never on the job: the session's `go build` of
#: the repo's binaries keeps every core.
_VMALERT_GOMAXPROCS = "1"


def _run_vmalert_unittest(fixture: str, xlate_dir: Path) -> subprocess.CompletedProcess:
    """Run one translated fixture through ``vmalert-tool unittest``. Running
    out of time fails the test by name as a timeout — it says nothing about
    parity, and a bare ``TimeoutExpired`` traceback reads like a divergence."""
    cmd = [
        _VMALERT_TOOL, "unittest", "--disableAlertgroupLabel",
        f"--files={(xlate_dir / fixture).as_posix()}",
    ]
    try:
        return subprocess.run(
            cmd, cwd=str(xlate_dir), capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=_VMALERT_TIMEOUT_S,
            env={**os.environ, "GOMAXPROCS": _VMALERT_GOMAXPROCS},
        )
    except subprocess.TimeoutExpired:
        pytest.fail(
            f"{fixture}: vmalert-tool did not finish within {_VMALERT_TIMEOUT_S}s. "
            "This is a TIMEOUT, not a parity divergence — no verdict was reached. "
            "Run it alone to see how long it takes: "
            f"`{' '.join(cmd[:3])} --files=<translated {fixture}>`; a fixture whose "
            "groups reach a large eval_time, or that loads many rule files, is the "
            "usual cause (see _VMALERT_TIMEOUT_S).",
            pytrace=False)


@pytest.mark.parametrize("fixture", _fixtures())
def test_rulepack_parity_on_vmalert(fixture: str, xlate_dir: Path) -> None:
    catalogued = fixture in _catalogued_fixtures()
    proc = _run_vmalert_unittest(fixture, xlate_dir)
    diverged = proc.returncode != 0

    if catalogued:
        assert diverged, (
            f"{fixture} is listed in vm_deviation_catalog.yaml but now PASSES on "
            f"vmalert-tool — the divergence appears healed. Remove the stale catalog entry "
            f"so the catalog stays in sync with reality."
        )
        # Exact-points gate (#964): a catalogued fixture must fail at exactly the
        # catalogued points. A new point in another alert, a direction flip, or the
        # same divergence at more evaluation times is a worse divergence hiding behind
        # the entry; a point that no longer fails is a partial heal. Both are red.
        pinned = _pinned_failures(fixture, _catalog()[fixture])
        failures = _parse_vmalert_failures(proc.stdout + "\n" + proc.stderr)
        schema_err = "unmarshal" in proc.stderr or "not found in type" in proc.stderr
        assert failures, (
            f"{fixture} is catalogued and vmalert-tool returned non-zero, but NO per-assertion "
            f"divergence parsed. " + (
                "vmalert-tool reports a SCHEMA/parse error (unmarshal / not found in type) — the "
                "fixture or xlate broke, NOT a behavioural divergence; fix that."
                if schema_err else
                "This is a non-assertion error path (panic / unsupported function) OR vmalert-tool "
                "output-format drift (the teeth-test pins the assertion-block shape, not error "
                "paths). Do NOT assume the catalogued divergence still holds — investigate."
            ) + f"\n\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
        )
        _assert_exact_points(fixture, pinned, failures, proc.stdout + "\n" + proc.stderr)
    else:
        # Distinguish a real MetricsQL behavioural divergence from a harness/format gap:
        # the promql_expr_test -> metricsql_expr_test key rename is a blunt string swap, so a
        # future promtool-only schema field would make vmalert-tool fail to PARSE (non-zero)
        # without any behavioural divergence. Don't mislabel that as a rule divergence.
        schema_err = "unmarshal" in proc.stderr or "not found in type" in proc.stderr
        reason = (
            "could NOT be parsed by vmalert-tool — schema drift / a construct the "
            "promql->metricsql key rename does not cover. This is a HARNESS/format gap, "
            "NOT a MetricsQL behavioural divergence: fix the xlate step or the fixture."
            if schema_err else
            "DIVERGES on vmalert-tool (MetricsQL) but is green on promtool (PromQL). For "
            "VM-backend tenants this rule behaves differently than its promtool unit test "
            "asserts. Either make the rule backend-portable, or add an entry to "
            "tests/rulepacks/vm_deviation_catalog.yaml (mechanism + prod impact + disposition)."
        )
        assert not diverged, (
            f"{fixture} {reason}\n\n"
            f"--- vmalert-tool stdout ---\n{proc.stdout}\n"
            f"--- vmalert-tool stderr ---\n{proc.stderr}"
        )


def test_a_timeout_is_reported_as_a_timeout_not_a_divergence(tmp_path, monkeypatch) -> None:
    """#4118: a fixture that runs out of time fails by name as a timeout — not
    with a bare TimeoutExpired traceback, which reads like the engine
    diverging — and the limit it ran under is the module's one constant."""
    seen: dict = {}

    def never_finishes(cmd, **kwargs):
        seen.update(kwargs, cmd=cmd)
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", never_finishes)
    with pytest.raises(pytest.fail.Exception) as failed:
        _run_vmalert_unittest("slow_test.yaml", tmp_path)
    message = str(failed.value)
    assert "slow_test.yaml" in message
    assert "TIMEOUT, not a parity divergence" in message
    assert f"{_VMALERT_TIMEOUT_S}s" in message
    assert seen["timeout"] == _VMALERT_TIMEOUT_S
    assert seen["cmd"][-1] == f"--files={(tmp_path / 'slow_test.yaml').as_posix()}"
    # The single-thread runtime is what makes the fixtures parallelisable
    # (see _VMALERT_GOMAXPROCS); a call that dropped it would quietly make the
    # parallel step slower than the serial one it replaced.
    assert seen["env"]["GOMAXPROCS"] == "1"
    # The measured heaviest fixtures need 70-150 s on a loaded 4-core machine;
    # a limit near that is the bug this test is here for.
    assert _VMALERT_TIMEOUT_S >= 4 * 150


def test_gate_detects_a_known_divergence(tmp_path: Path) -> None:
    """Teeth check: the harness must actually flag a known MetricsQL cold-start divergence,
    so a future vmalert-tool flag/format change cannot silently turn the parity gate into a
    no-op. rate(c[1m]) @30s on a fresh counter is 1.667 on promtool (no fire) but 3.333 on
    vmalert (fires), so an ``exp_alerts: []`` assertion at 30s must FAIL on vmalert-tool."""
    (tmp_path / "rules.yml").write_text(
        "groups:\n"
        "  - name: teeth\n"
        "    rules:\n"
        "      - alert: ColdStartRate\n"
        "        expr: rate(c[1m]) > 3.2\n"
        "        for: 0s\n",
        encoding="utf-8",
    )
    fixture = tmp_path / "teeth_test.yaml"
    fixture.write_text(
        "rule_files:\n  - rules.yml\n"
        "evaluation_interval: 15s\n"
        "tests:\n"
        "  - interval: 15s\n"
        "    input_series:\n"
        "      - series: 'c{instance=\"t\"}'\n"
        "        values: '0+50x16'\n"
        "    alert_rule_test:\n"
        "      - eval_time: 30s\n"
        "        alertname: ColdStartRate\n"
        "        exp_alerts: []\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [_VMALERT_TOOL, "unittest", "--disableAlertgroupLabel",
         f"--files={fixture.as_posix()}"],
        cwd=str(tmp_path), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode != 0, (
        "vmalert-tool did NOT flag the known rate() cold-start divergence — the parity "
        "gate may have become a no-op (vmalert-tool flag/format drift?).\n"
        f"{proc.stdout}\n{proc.stderr}"
    )


def test_failure_parser_pins_vmalert_format() -> None:
    """Teeth-test for _parse_vmalert_failures: pin the exact vmalert-tool v1.146.0 unittest
    failure-output shapes the exact-points gate parses — under-fire (exp non-empty / got:[])
    and over-fire (exp:[] / got non-empty). Both samples are captured VERBATIM from real
    vmalert-tool runs (ha-replicas under-fire; a rate() cold-start over-fire). If vmalert-tool
    changes its output format on a version bump, this fails LOUDLY — otherwise the gate
    could silently parse fewer failures and wave a NEW divergence through."""
    under = (
        'failed to run unit test for file "x": \n[\n'
        'testGroupName: blk-under,\n    groupname: , alertname: TenantHAReplicasDegraded, '
        'time: 16m0s, \n        exp:[\n            0:\n              Labels:{tenant="t1"}\n'
        '            ], \n        got:[]  \n'
    )
    over = (
        'testGroupName: blk-over,\n    groupname: , alertname: OverFire, time: 30s, \n'
        '        exp:[], \n        got:[\n            0:\n              '
        'Labels:{alertname="OverFire", instance="t"}\n              Annotations:{}\n'
        '            ] ]2026/06/29 05:11:30 unittest failed'
    )
    assert _parse_vmalert_failures(under + over) == [
        {"group": "blk-under", "alert": "TenantHAReplicasDegraded", "time": "16m0s",
         "direction": "under-fire", "expr": None},
        {"group": "blk-over", "alert": "OverFire", "time": "30s", "direction": "over-fire",
         "expr": None},
    ]
    # A green run (or any output without failing-assertion blocks) parses to no failures.
    assert _parse_vmalert_failures("Unit Testing: x\n  SUCCESS\n") == []

    # Poison: an annotation VALUE that contains the literal exp:[] / got:[] / testGroupName: /
    # alertname: tokens must NOT corrupt emptiness detection or inject a phantom block — the
    # line-anchored field match ignores mid-line occurrences. Regression guard: pre-fix parser
    # (free re.search + bare split) mis-classified this under-fire as mismatch AND hallucinated a
    # "Ghost" alert; the line-anchored parser yields exactly the one real under-fire failure.
    poison = (
        'failed to run unit test for file "x": \n[\n'
        'testGroupName: blk-poison,\n    groupname: , alertname: TenantHAReplicasDegraded, '
        'time: 16m0s, \n        exp:[\n            0:\n              Labels:{tenant="t1"}\n'
        '              Annotations:{summary="value with exp:[] got:[] testGroupName: x, '
        'alertname: Ghost, time: 9s"}\n            ], \n        got:[]  \n'
    )
    assert _parse_vmalert_failures(poison) == [
        {"group": "blk-poison", "alert": "TenantHAReplicasDegraded", "time": "16m0s",
         "direction": "under-fire", "expr": None},
    ]

    # #964: a named test's alert failures each carry `testGroupName:`; an expr assertion's
    # failure and an UNNAMED test's alert failure carry none. Captured verbatim from
    # vmalert-tool v1.146.0 (one named test failing two alert points and one expr, then an
    # unnamed test). The pre-#964 parser split on `testGroupName:` and returned only the
    # first two — the last two failures were folded into the block before and dropped.
    mixed = (
        'failed to run unit test for file "mixed_test.yaml": \n[\n'
        'testGroupName: named-a,\n    groupname: , alertname: ColdStartRate, time: 30s, \n'
        '        exp:[], \n        got:[\n            0:\n'
        '              Labels:{alertname="ColdStartRate", instance="t"}\n'
        '              Annotations:{}\n            ]  \n'
        'testGroupName: named-a,\n    groupname: , alertname: ColdStartRate, time: 45s, \n'
        '        exp:[], \n        got:[\n            0:\n'
        '              Labels:{alertname="ColdStartRate", instance="t"}\n'
        '              Annotations:{}\n            ]  \n'
        '    expr: "c:rate", time: 30s,\n'
        '        exp: {__name__="c:rate", instance="t"} 1.5E+00\n'
        '        got: {__name__="c:rate", instance="t"} 3.333333333333E+00 \n'
        '    groupname: , alertname: ColdStartRate, time: 30s, \n'
        '        exp:[], \n        got:[\n            0:\n'
        '              Labels:{alertname="ColdStartRate", instance="t"}\n'
        '              Annotations:{}\n'
        '            ] ]2026/12/03 16:30:20 unittest failed\n'
    )
    over = {"alert": "ColdStartRate", "direction": "over-fire", "expr": None}
    assert _parse_vmalert_failures(mixed) == [
        dict(over, group="named-a", time="30s"),
        dict(over, group="named-a", time="45s"),
        {"group": "", "alert": None, "time": "30s", "direction": "mismatch",
         "expr": '"c:rate"'},
        dict(over, group="", time="30s"),
    ]

    # The verdict on those points: an expr divergence is never catalogued; the alert
    # points must match exactly, the unnamed test's point (test "") included.
    parsed = _parse_vmalert_failures(mixed)
    alerts = [f for f in parsed if f["expr"] is None]
    pinned = Counter(_point(f) for f in alerts)
    with pytest.raises(AssertionError, match="an expr assertion diverges"):
        _assert_exact_points("m_test.yaml", pinned, parsed, mixed)
    _assert_exact_points("m_test.yaml", pinned, alerts, mixed)
    with pytest.raises(AssertionError, match=r"\+ new:  \[ColdStartRate\] <unnamed test> @30s"):
        _assert_exact_points("m_test.yaml", pinned - Counter([("", "30s", "ColdStartRate",
                                                               "over-fire")]), alerts, mixed)


def test_catalog_loader_and_entry_validation_fail_loud(tmp_path, monkeypatch) -> None:
    """#958: the deviation catalog is a LOAD-BEARING gate — a DUPLICATE fixture or a MALFORMED
    entry must FAIL LOUD, never silently weaken the gate: (a) a plain dict-comprehension
    last-wins on a repeated fixture; (b) a `failures` entry that is not a non-empty list of
    complete points (or still has the pre-#964 `rules` / `direction` shape) is refused."""
    import sys
    # (a) duplicate fixture key -> ValueError (not a silent last-wins overwrite).
    dup = tmp_path / "dup.yaml"
    dup.write_text(
        "deviations:\n"
        "  - {fixture: a_test.yaml, rules: [X], direction: under-fire}\n"
        "  - {fixture: a_test.yaml, rules: [Y], direction: over-fire}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys.modules[__name__], "_CATALOG", dup)
    with pytest.raises(ValueError, match="duplicate fixture"):
        _catalog()
    # (b) malformed entries -> AssertionError, never a silently weaker pin.
    good = {"test": "t", "at": "5m0s", "alert": "X", "direction": "under-fire"}
    for bad in (
        {"failures": []},
        {"failures": good},                                   # a mapping, not a list
        {"failures": [dict(good, direction="sideways")]},
        {"failures": [{k: v for k, v in good.items() if k != "at"}]},
        {"failures": [dict(good, at="")]},
        {"failures": [dict(good, extra="y")]},
        {"rules": ["X"], "direction": "under-fire"},           # the pre-#964 shape
    ):
        with pytest.raises(AssertionError, match="malformed vm_deviation_catalog"):
            _pinned_failures("a_test.yaml", bad)
    assert _pinned_failures("a_test.yaml", {"failures": [good, good]}) == Counter(
        {("t", "5m0s", "X", "under-fire"): 2})
    # The block the gate prints for pasting reads back as the same points, whatever the
    # test is called (free text: a `: `, a YAML keyword, nothing at all).
    points = Counter({("weird: name, really", "5m0s", "X", "over-fire"): 1,
                      ("yes", "1m0s", "X", "under-fire"): 1, ("", "30s", "Y", "mismatch"): 2})
    pasted = yaml.safe_load("failures:\n" + _failures_block(points))
    assert _pinned_failures("a_test.yaml", pasted) == points


def test_exact_points_gate_catches_a_worse_and_a_healed_divergence(
        tmp_path, monkeypatch, xlate_dir) -> None:
    """#964 teeth: run a real catalogued fixture against a catalog that pins one point too
    few (the divergence got WORSE: same alert, same direction, more evaluation times — what
    the old (alert, direction) set check let through) and one too many (partly HEALED).
    Both must fail by name, and the message carries the block to paste."""
    import sys
    fixture = "rule-pack-kubernetes-ha-replicas_test.yaml"
    real = _catalog()[fixture]
    points = real["failures"]
    assert len(points) > 1, "needs a fixture failing at several points"
    for pinned, marker in ((points[:-1], "+ new:"),
                           (points + [dict(points[0], at="99m0s")], "- gone:")):
        cat = tmp_path / f"cat{len(pinned)}.yaml"
        cat.write_text(yaml.safe_dump({"deviations": [dict(real, failures=pinned)]}),
                       encoding="utf-8")
        monkeypatch.setattr(sys.modules[__name__], "_CATALOG", cat)
        with pytest.raises(AssertionError) as failed:
            test_rulepack_parity_on_vmalert(fixture, xlate_dir)
        message = str(failed.value)
        assert marker in message, message[:2000]
        # pytest re-indents an assert message's lines, so each pasteable line is looked for.
        for line in _failures_block(_pinned_failures(fixture, real)).splitlines():
            assert line.strip() in message, line
