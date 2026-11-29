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
  * catalogued fixture still diverges         -> pass (documented + accepted)
  * catalogued fixture now passes             -> FAIL (stale entry; remove it so the
                                                 catalog stays == reality)

Scope (honest boundary): this is **in-memory rule-evaluation parity** — the MetricsQL math
+ the ``for:`` state machine on synthetic ``input_series``. It does NOT replicate real-TSDB
storage semantics: stale markers, scrape-gap handling and ``-search.maxStalenessInterval``
are modelled by the unittest harness, not the production vmstorage. The MetricsQL math is
verified bit-identical to a live vmsingle (rate cold-start spot-check), but the staleness/
gap *timing* is not, so a storage-layer staleness / absence-over-real-gaps divergence can
still pass here. That storage-layer axis is now characterized on-demand by the sibling
``test_vm_replay_staleness.py`` (``vmalert -replay`` over real gaps against a real vmsingle;
#947 + ADR-025) — pinned as a divergence characterization, not yet promoted to a per-PR gate.

vmalert-tool is located via $VMALERT_TOOL, then PATH (vmalert-tool / vmalert-tool-prod),
then the dev-container default /tmp/vm/vmalert-tool-prod. If none is found the whole module
is skipped (CI provisions it like promtool).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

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
    """Deviation-catalog entries keyed by fixture name. Each entry's ``rules`` +
    ``direction`` are LOAD-BEARING (enforced by the granularity check in
    test_rulepack_parity_on_vmalert), not just documentation."""
    if not _CATALOG.exists():
        return {}
    data = yaml.safe_load(_CATALOG.read_text(encoding="utf-8")) or {}
    catalog: dict[str, dict] = {}
    for d in data.get("deviations") or []:
        fixture = d["fixture"]
        if fixture in catalog:
            # Fail LOUD on a repeated fixture: a plain dict comprehension would silently
            # last-wins, dropping the earlier entry and weakening the granularity gate
            # (a real divergence could go uncatalogued under the shadowed key). (#958 CodeRabbit)
            raise ValueError(
                f"vm_deviation_catalog.yaml: duplicate fixture {fixture!r} — a repeated entry "
                f"silently overwrites the earlier one and weakens the granularity gate. Merge the "
                f"duplicates into ONE entry (combine their `rules` / `direction`)."
            )
        catalog[fixture] = d
    return catalog


def _catalogued_fixtures() -> set[str]:
    return set(_catalog())


_VALID_DIRECTIONS = frozenset({"under-fire", "over-fire", "mismatch"})


def _allowed_from_entry(fixture: str, entry: dict) -> tuple[set[str], set[str]]:
    """Validate a catalogued entry and return its (allowed_alerts, allowed_directions).

    `rules` MUST be a non-empty LIST: ``set(entry.get("rules") or [])`` on a bare scalar
    string (e.g. ``rules: FooAlert``) yields a CHAR-set {'F','o',...} that passes a
    truthiness check yet makes the rogue-alert membership test (``alert not in allowed``)
    nonsense → a catalog typo gets misclassified as a rogue divergence. `direction` is
    scalar-or-list. Fails LOUD on a malformed entry — a catalog error, not a divergence. (#958)
    """
    rules = entry.get("rules")
    dirs = entry.get("direction")
    allowed_dirs = set(dirs) if isinstance(dirs, list) else {dirs}
    assert isinstance(rules, list) and rules and allowed_dirs <= _VALID_DIRECTIONS, (
        f"{fixture}: malformed vm_deviation_catalog.yaml entry — `rules` must be a non-empty "
        f"list and `direction` ∈ {sorted(_VALID_DIRECTIONS)} (got rules={rules!r}, "
        f"direction={sorted(allowed_dirs)}). Fix the catalog entry — this is a catalog error, "
        f"not a rule divergence."
    )
    return set(rules), allowed_dirs


# ⚠️ ACTION-ITEM (gate-hardening, Gemini #958 review): regex-parsing vmalert-tool's
# human-readable stdout is a SHORT-TERM compromise — the SRE-canonical fragility of scraping
# CLI text, brittle against output-format drift across VM versions. The ROOT fix is upstream
# structured output: `vmalert-tool unittest --output=json`, which our pinned engine v1.146.0
# does NOT provide (no JSON mode). When a VM release ships JSON unittest output, switch this
# parser to it and retire the line-anchored regex below. Until then,
# test_failure_parser_pins_vmalert_format is the drift tripwire that fails LOUD on a format change.
#
# vmalert-tool unittest emits one block per FAILING assertion (no JSON mode as of v1.146.0):
#   testGroupName: <block>, ... alertname: <A>, time: <T>, exp:[...], got:[...]
# Direction is read from emptiness: under-fire = expected alerts but none fired
# (exp non-empty, got:[]); over-fire = expected none but fired (exp:[], got non-empty);
# mismatch = both non-empty but differ (label/annotation/value drift).
# The exp:/got:/testGroupName: fields are matched LINE-ANCHORED (``(?m)^[ \t]*``) so a
# rendered annotation/label *value* containing the literal substring ``exp:[]`` / ``got:[]`` /
# ``testGroupName:`` cannot corrupt emptiness detection or inject a phantom block (such a value
# sits mid-line after ``Annotations:{``/``Labels:{``, never at a field line-start). alertname
# is captured as ``[^,]*`` (not ``\S+``) so an empty alertname yields "" -> a LOUD rogue, not a
# silently-dropped failure. test_failure_parser_pins_vmalert_format pins the format + a poison case.
_BLOCK_SPLIT_RE = re.compile(r"(?m)^[ \t]*testGroupName:")
_FAIL_HEAD_RE = re.compile(r"alertname:[ \t]*(?P<alert>[^,]*?)[ \t]*,[ \t]*time:[ \t]*(?P<time>[^,]+?)[ \t]*,")
_EMPTY_EXP_RE = re.compile(r"(?m)^[ \t]*exp:[ \t]*\[[ \t]*\]")
_EMPTY_GOT_RE = re.compile(r"(?m)^[ \t]*got:[ \t]*\[[ \t]*\]")


def _parse_vmalert_failures(output: str) -> list[dict]:
    """Parse vmalert-tool unittest failure output -> [{group, alert, time, direction}].
    Pass stdout+stderr concatenated (the failure detail's stream is not contracted)."""
    failures: list[dict] = []
    for chunk in _BLOCK_SPLIT_RE.split(output)[1:]:
        head = _FAIL_HEAD_RE.search(chunk)
        if not head:
            continue
        exp_empty = bool(_EMPTY_EXP_RE.search(chunk))
        got_empty = bool(_EMPTY_GOT_RE.search(chunk))
        direction = ("under-fire" if got_empty and not exp_empty else
                     "over-fire" if exp_empty and not got_empty else "mismatch")
        failures.append({
            "group": chunk.split(",", 1)[0].strip(),
            "alert": head.group("alert"),
            "time": head.group("time"),
            "direction": direction,
        })
    return failures


def _fixtures() -> list[str]:
    return sorted(p.name for p in _HERE.glob("*_test.yaml"))


@pytest.fixture(scope="session")
def xlate_dir(tmp_path_factory) -> Path:
    """Copy tests/rulepacks/*.yaml into a tmp dir, transforming each ``*_test.yaml`` so it
    is consumable by vmalert-tool: rename ``promql_expr_test`` -> ``metricsql_expr_test``
    (VM uses the latter key) and resolve ``../../rule-packs/`` to an absolute path. Sibling
    ``*.rules.yaml`` are copied alongside so relative ``rule_files`` still resolve — a
    single-file copy would make those silently "not found" and look like a divergence.
    """
    dst = tmp_path_factory.mktemp("rulepacks_vm")
    for src in _HERE.glob("*.yaml"):
        shutil.copy2(src, dst / src.name)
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
        # Granularity gate: a catalogued fixture must diverge ONLY in the catalogued
        # alert(s) + direction. Without this, the per-fixture catalog key + bare returncode
        # mask a SECOND, unrelated divergence — the fixture is already "expected to fail",
        # so a new break in a different alert OR a direction-flip (under-fire -> wrong-label)
        # is invisible. This turns the entry's `rules`/`direction` from docs into a gate.
        # Validate + extract the catalogued (alerts, directions); see _allowed_from_entry —
        # `rules` must be a non-empty LIST so set() can't char-explode a scalar string. (#958)
        allowed_alerts, allowed_dirs = _allowed_from_entry(fixture, _catalog()[fixture])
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
        rogue = [f for f in failures
                 if f["alert"] not in allowed_alerts or f["direction"] not in allowed_dirs]
        assert not rogue, (
            f"{fixture}: vmalert-tool diverges OUTSIDE the catalogued signature "
            f"(rules={sorted(allowed_alerts)}, direction={sorted(allowed_dirs)}). A NEW, "
            f"uncatalogued divergence is hiding behind the existing catalog entry — exactly "
            f"the per-fixture-key false-negative this granularity check closes. Fix the rule, "
            f"or widen/justify the catalog entry. Rogue assertion(s):\n"
            + "\n".join(f"  • {f['group']} [{f['alert']}] @{f['time']}: {f['direction']}"
                        for f in rogue)
            + f"\n\n--- full vmalert-tool output ---\n{proc.stdout}\n{proc.stderr}"
        )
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
    failure-output shapes the granularity check parses — under-fire (exp non-empty / got:[])
    and over-fire (exp:[] / got non-empty). Both samples are captured VERBATIM from real
    vmalert-tool runs (ha-replicas under-fire; a rate() cold-start over-fire). If vmalert-tool
    changes its output format on a version bump, this fails LOUDLY — otherwise the granularity
    check could silently parse zero rogue divergences and wave a NEW divergence through."""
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
         "direction": "under-fire"},
        {"group": "blk-over", "alert": "OverFire", "time": "30s", "direction": "over-fire"},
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
         "direction": "under-fire"},
    ]


def test_catalog_loader_and_entry_validation_fail_loud(tmp_path, monkeypatch) -> None:
    """#958: the deviation catalog is a LOAD-BEARING gate — a DUPLICATE fixture or a MALFORMED
    entry must FAIL LOUD, never silently weaken the granularity check. Two silent-weakening
    traps this pins: (a) a plain dict-comprehension last-wins on a repeated fixture; (b)
    ``set(entry.get("rules") or [])`` char-explodes a scalar ``rules: FooAlert`` into
    {'F','o',...}, which slips past a truthiness check and breaks the rogue-alert membership
    test → a catalog typo is misread as a rogue divergence."""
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
    # (b) malformed entries -> AssertionError: scalar `rules` (char-set trap), empty list, bad dir.
    for bad in (
        {"rules": "FooAlert", "direction": "under-fire"},
        {"rules": [], "direction": "under-fire"},
        {"rules": ["X"], "direction": "sideways"},
    ):
        with pytest.raises(AssertionError, match="malformed vm_deviation_catalog"):
            _allowed_from_entry("a_test.yaml", bad)
    # A well-formed entry passes and normalises a scalar OR list direction.
    assert _allowed_from_entry("a_test.yaml", {"rules": ["X", "Y"], "direction": "under-fire"}) == (
        {"X", "Y"}, {"under-fire"},
    )
    assert _allowed_from_entry("b_test.yaml", {"rules": ["Z"], "direction": ["under-fire", "mismatch"]}) == (
        {"Z"}, {"under-fire", "mismatch"},
    )
