---
title: "ADR-109: Fault-injection validation of alert rules: for migrations, and as the regression measurement of the shipped rule packs"
tags: [adr, migration, victoriametrics, validation]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---
# ADR-109: Fault-injection validation of alert rules: for migrations, and as the regression measurement of the shipped rule packs

> **Language / 語言：** **English (Current)** | [中文](./109-fault-injection-validation-of-alert-rules.md)

**Decision in brief**: to know whether a set of alert rules fires when it should, inject metric waveforms of known faults and measure how many the rules catch (the catch-rate). The reference answer is **manufactured**: the waveforms are written from real fault behaviour by someone who has not seen the rules, never derived backwards from rule thresholds. The method has two uses: validating new rules when alerts are moved from another system, and measuring on every PR whether the shipped Oracle, DB2 and Kubernetes rule packs got worse. Even when everything is caught, the conclusion covers only the injected faults and cannot by itself justify "ready to cut over".

## Status

**Accepted** (2026-07-19)

## Terms

- **Source system**: the old alerting system to be retired, for example Splunk's scheduled search (run a query on a schedule, alert when the result meets a condition; the stored setting is called a **saved-search**).
- **VM**: VictoriaMetrics, a time-series database; **vmsingle** is its single-node version. **vmalert** is its rule evaluation component; `vmalert -replay` re-runs rules over data already written and writes the firing results back to the database.
- **`ALERTS`**: the metric written to the time-series database when a rule fires, one series per firing alert, before Alertmanager's grouping, inhibition and silencing.
- **Catch-rate**: the share of injected must-fire faults the rules caught. A **false negative (FN)** should have fired and did not; a **false positive (FP)** should not have fired and did.
- **Waveform**: the time-series shape of a metric under some fault, for example a tablespace climbing from 42% to 96% in half an hour. A **waveform library** is a set of such descriptions, written in YAML.
- **Variant**: one waveform produced from a fault, for example the one with noise added. **Fan-out** is one fault appearing on several series at once.
- **SME**: a subject-matter expert, for example a DBA.
- **DTW (dynamic time warping)**: an algorithm that compares whether two time series have similar shapes, allowing the time axis to stretch.
- **Passive soak**: a parallel period in which the new rules see real traffic and are only observed, without taking over alerting.

## Background

When alerts move from a scheduled-query system to VM, the migrating side often cannot obtain two things: the source rules' text (often treated as sensitive) and the source system's firing history. Without both, the new rules have no independent reference answer:

- **Validating the new rules with the new rules is circular.** Static checks find syntax differences and routes with no receiver; they cannot show that the rules catch faults.
- **Matching the old system exactly is the wrong goal.** The old thresholds were tuned to the old system's sampling; schedule intervals, skipped runs and indexing delay are baked into the numbers. Aligning more precisely sampled rules to them produces many false positives.

The platform's own shipped rule packs have the same problem: syntax checks and unit tests show only that rules work as written, not that they fire on the shape of a real fault. After a change to a `for:` or an expression, nothing shows whether detection got better or worse.

The way out is the same for both: the reference answer cannot be observed, but it can be manufactured. Injecting a known fault and seeing whether the rules detect it is the approach of chaos engineering.

## Decision

### 1. Validate "does it catch", not "is it equivalent"

The question is "does this set of rules catch the faults it should", not "is it equal to the old rules one by one". The same tools (`waveform_compile.py`, `inject_waveform.py`, `waveform_score.py`) are used in two places, with different verdicts:

| | Migration validation | Regression measurement of shipped rule packs |
|---|---|---|
| Rules under test ("candidate rules" below) | The migrating side's converted rules | `candidate-{oracle,db2,k8s}.rules.yaml`: the shipped alerts' conditions written directly on the raw metrics |
| Waveforms | Provided by the migrating side's SME; never enter the repo | The fault and benign libraries in `tests/rulepacks/reference-validation/`, written from public vendor documentation and domain knowledge |
| When it runs | Before cutover, in the migrating side's isolated environment | On every PR, in CI's `Lint Rule Packs` job |
| Verdict | Passes only with zero false negatives | Every injected series' outcome must equal `outcome-baseline.yaml` entry by entry, and any difference fails; known misses stay in the record with their reason |

The regression measurement does not require zero false negatives, because it asks "did this change alter detection behaviour". When a known miss no longer happens, the reason entry left behind fails the test too, so the record cannot go stale.

False negatives are a hard gate and false positives a soft one. The scorer does not compute false positives; the regression measurement also records every series of the benign libraries, so an extra alert on a benign waveform is reported in the same way.

The cost is that **identical behaviour between old and new cannot be proven**; if change management strictly requires proof of equivalence, this approach cannot satisfy it. **Compliance alerts are outside the catch-rate**: a catch-rate cannot show that "no new blind spot was introduced", so for alerts such as audit log, SOC 2 and PCI the corresponding fault classes (the waveform's `fault_class`, not the alert name) are listed in the tolerance file's `carve_outs`, excluded from the denominator, and covered instead by two people independently reviewing the rule logic.

### 2. The reference answer is manufactured: inject fault waveforms

Write the metric waveforms a fault would produce into an isolated VM, re-run the candidate rules over them, and record which alerts fire and when.

**Waveforms must not be derived from rule thresholds.** Looking at the threshold and then building a waveform that crosses it makes "the rule was hit, so it passes" say nothing. So the waveform parameters come from **someone who took no part in writing or converting the rules**, provided without having seen them; the compiler refuses a library whose `independent_of_rule_conversion` is not `true`.

**Waveforms must carry realistic noise and time-axis disturbance.** Clean waveforms overstate the catch-rate: a signal oscillating near the threshold keeps resetting the timer of `for:` (how long a condition must hold before firing), and a single series cannot exercise multi-series behaviour. So besides the original waveform, every fault always produces three more variants: everyday noise added; oscillation that drops back to the normal level during the fault; and several series at once (fan-out). When the SME says it does not drop back, the oscillation is still produced but only as a probe: its result is reported and does not affect the verdict. A boolean metric has no noise to add, so the first two are replaced by repeated flipping and by data stopping at the start of the fault. A library can also declare timestamp jitter, missed scrapes and reporting that stops at the tail, because most differences between scheduled queries and streaming evaluation are on the time axis.

**The SME fills in a questionnaire and need not understand sampling.** The template `scripts/tools/dx/waveform_pack_template.yaml` asks for the normal level, the fault level, how fast it degrades, how long it lasts, how much it wobbles day to day, whether it temporarily drops back, whether data still arrives during the fault, and whether to be woken at night for it. If the everyday wobble of a non-boolean metric is missing, the compiler sends it back to the SME.

The cost: a manufactured answer covers only known faults that can be injected and does not reach the long tail (see section 8).

### 3. Reuse the vmalert replay setup; no real fault injection

Writing, replaying and querying reuse the existing test harness `tests/rulepacks/vm_harness.py` instead of making real components fail with chaos-mesh (a fault-injection tool for Kubernetes). The gain is a small blast radius and reproducibility; the cost is that exporter-layer failures are not covered: whether the exporter actually sent the metric during the fault.

Time matching is only "comparing sets of events within a time window"; it is not an event-correlation engine. When misjudged matches are so frequent that rules have to keep being added, stop improving the home-grown matching and evaluate an existing platform instead.

### 4. Three planes, each with its own method

| Plane | Question | Method | Owner |
|---|---|---|---|
| Decision | Was the fault alerted on | Inject waveforms and see whether what should fire does and what should not does not | This ADR |
| Data | Were the metrics reproduced faithfully | DTW | The migrating side |
| Content | Are annotations and labels rendered correctly | Rule unit tests in promtool and vmalert-tool | Existing tests |

Alerts are discrete events and metrics are continuous signals; DTW compares shapes and cannot answer "did what should fire, fire". The content plane cannot be skipped either: catching the fault but rendering the annotation wrong is just as much of an operational disaster.

### 5. Time tolerance is set per alert class, with a default ceiling locked first

How long after the fault ends a firing still counts as caught is set per alert class, not by one global window. Tolerance is easy to game: widen 5 minutes to 15 and a false negative becomes "late but caught". So a **ceiling matrix** by severity is set first, its values derived from the case's service level objectives (SLO) and mean time to acknowledge (MTTA), and locked **before** any difference is seen; only classes the defaults do not fit are negotiated separately, and whoever sets the tolerance cannot be an engineer carrying out the migration; every exception records its reason and approver.

The tolerance file has exactly this shape: `defaults` is the severity-to-ceiling matrix and `overrides` holds the per-class exceptions, each requiring `justification` and `approved_by`. If an exception exceeds the ceiling of the severity it declares, the scorer refuses with exit code 2. Firing later than the ceiling always counts as a false negative.

### 6. Predict false positives from saved-search scheduling settings

This section applies only to migrations from Splunk and is done by people; the repo has no tool for it. A saved-search's schedule (`cron_schedule`), dedup (`alert.suppress`), severity (`alert.severity`) and query time window (`dispatch.earliest_time` / `dispatch.latest_time`) are fields separate from the query itself, so they may be obtainable even when the query is not. Use them to predict where the new rules will produce many false positives and to decide which rules need new thresholds; thresholds are not copied from the old system but set anew during the parallel period. The cost: without seeing the query, only tendencies can be predicted, not exact numbers.

### 7. Scope: only the rule-firing layer is measured

**The measuring point is `ALERTS`, not notification delivery.** If Alertmanager's grouping, inhibition or silences are wrong, the catch-rate can be 100% while on-call receives nothing. These tools do not claim to validate notification delivery, nor whether the waveforms are reproduced faithfully (the migrating side handles the data plane with DTW); they **assume** the metrics are sent as they are.

**Counting unit: the gate counts by (fault, variant).** Each must-fire variant of each fault counts once, and each fan-out series counts once as well; if any one is not caught, validation fails. Counting only by fault would let the clean original waveform hide the misses of the other variants.

The scorer also discloses two sets of numbers, neither of which affects the verdict:

- **The catch ratio by "fault event × alert class".** An event is one injected fault within one report, including all its variants; a class is the name of an alert attributed to it, whether it fired inside or outside the tolerance. If the class fires within tolerance on any variant of the event, the pair counts as caught; an event with no alert at all counts as one uncaught pair. Only scored must-fire variants count. It is close to the source system's view of "one query, one alert", which makes comparison with the migrating side easier.
- **The number of alerts per series**, and the number of injected fan-out series. More than 1 means one series triggered several alerts (for example both warning and critical); converging them is the job of inhibit rules.

A rule that aggregates several series into one drops the labels that tell series apart, so its alert cannot be attributed to a fault. When the report contains such an alert, must-fire variants that were not caught are recorded as **indeterminate**, and the overall verdict cannot be a pass. An alert confirmed to be constant noise can be listed in the tolerance file's `ignored_unattributed`; those variants are then recorded as false negatives instead.

### 8. Guardrails against wrongly concluding "ready to cut over"

The worst failure is: the report says "it held" → the migrating side retires the source system (irreversible) → a real fault is missed. Four guardrails:

1. **Zero false negatives is a hard gate, but only for injected faults.** It guarantees nothing about the long tail that was not injected; do not read it as "zero misses in production". Its force depends on the ceilings in section 5.
2. **Never claim equivalence, and list what was not validated.** Every report carries a scope statement, and the JSON report's `scope.not_covered` lists what is not covered item by item; variants excluded from the denominator are counted and listed too.
3. **No "ready to cut over" verdict before both injection and passive soak pass.** Passive soak has no tool yet, so these tools alone cannot give that conclusion. This is deliberate.
4. **"The tool is broken" must never read as "caught" or "not caught".** A missing vmalert, an unreachable VM or injected samples that are not present all stop with exit code 2; every replay also carries one rule that must fire, proving the whole path works.

### Example 1: inject a disk filling up

The waveform library (a fake metric for testing the tools themselves, which is why the command carries `--allow-selftest`):

```yaml {.quote src="tests/dx/fixtures/waveform/selftest_disk_used_percent.yaml"}
  - description: "自測用：磁碟空間在半小時內從常態爬升到近滿，並持續兩小時"
    # ...
    normal_level: 42
    fault_level: 96
    onset_duration: 30m
    hold_duration: 2h
    typical_wobble: 1.5
    dips_back: false
    agent_keeps_reporting: true
    must_detect: true
    metric: selftest_disk_used_percent
```

The candidate rule is `selftest_disk_used_percent > 80`, `for: 2m`, `severity: warning`. In an environment with an isolated vmsingle (`-retentionPeriod=100y`) and vmalert, run:

```bash
python3 scripts/tools/dx/inject_waveform.py --allow-selftest \
    --rules tests/dx/fixtures/waveform/rules/selftest_disk.rules.yaml \
    --rules-delay-s 30 --seed 1 --out inject.json \
    tests/dx/fixtures/waveform/selftest_disk_used_percent.yaml
python3 scripts/tools/dx/waveform_score.py inject.json \
    --tolerances tests/dx/fixtures/waveform/tolerances/selftest_tolerances.yaml
```

Injection output (excerpt). One fault produces six series, five of them must-fire; the oscillation one is a probe because the SME said it does not drop back:

```text
  [must_detect]   sig0 disk-fill base                      FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill noise                     FIRED @+1680s (SelftestDiskUsedHigh)
  [probe]         sig0 disk-fill oscillation               FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill fanout/f01                FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill fanout/f02                FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill fanout/f03                FIRED @+1680s (SelftestDiskUsedHigh)
  未歸因 alerts: 0
```

Scoring output (exit code 0; the `reason:` and `scope:` lines are omitted). It reads: 5 of 5 caught; 1 probe outside the denominator; 5 early-onset firings; at most 1 alert per series and 3 injected fan-out series; 1 of 1 by event:

```text
verdict: PASS  (catch 5/5 = 100.0%, FN=0)
  must_detect 總數 5 = scored 5 + indeterminate 0 + carve-out 0（守恆）；probe/informational 不入分母 1 筆
  ⚠️ early-onset 過敏開火 5 筆（規則在 onset 段就開火、遮蔽過度敏感；只揭露不 gate）
  每條 series 的告警數: p50=1 p90=1 max=1；注入的 fan-out series 數: 3（只揭露不 gate）
  按事件計（故障事件 × 告警類別）: 1/1 = 100.0%（只揭露不 gate）
```

Early-onset means the rule fired while the fault was still climbing, which may be oversensitive. Change the threshold to `> 99` (above the fault level 96) and the score becomes `verdict: FAIL  (catch 0/5 = 0.0%, FN=5)`, exit code 1.

### Example 2: the regression record of the shipped rule packs

`outcome-baseline.yaml` holds one entry per injected series: whether anything fired, which alerts, and for each alert its first firing time (`first`, seconds), the number of firing stretches (`runs`) and the longest stretch (`longest`, seconds); must-fire entries also record caught (`hit`) or false negative (`fn`). Two DB2 entries:

```yaml {.quote src="tests/rulepacks/reference-validation/outcome-baseline.yaml"}
    - {fault_class: bufferpool-thrash-fullscan, occurrence: 0, variant: base, series: null, expects: must_detect, fired: true, alerts: {DB2LowBufferpoolHitRatio: {first: 990, runs: 1, longest: 3390}}, status: hit}
    # ...
    - {fault_class: exporter-staleness-connection-leak, occurrence: 0, variant: base, series: null, expects: must_detect, fired: false, alerts: {}, status: fn, fn_reason: no_fire}
```

The second is a known miss, with its reason in the same file's `known_false_negatives`. After a change to the candidate rules or a waveform library, if the firing time, the number of stretches or caught-or-not differs in any entry, CI names that entry and uploads the regenerated record for review. For how to regenerate it, see [`reference-validation/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/reference-validation/README.md).

## Consequences and known limitations

- **Only known faults are covered.** The long tail depends on passive soak, which is not built.
- **The regression measurement covers only three rule packs: Oracle, DB2 and Kubernetes.** The others have no waveform library. Kubernetes has a fault library but no benign one, so its rules becoming oversensitive would mostly go unnoticed.
- **The regression measurement bypasses the shipped rules' recording rules (queries precomputed and stored as new series).** The shipped rules first aggregate, for example with `max by(tenant)`, which removes the attribution labels, so candidate rules written directly on the raw metrics are tested instead. If the aggregation is wrong, it still passes; that layer is covered by the rule packs' own promtool tests and the vmalert parity test.
- **Candidate rules can drift from the shipped ones.** `for:` and severity are locked rule by rule by `test_reference_validation_sync.py`, and deliberate differences are written in `divergence-ledger.yaml`. Selectors are compared per metric only: a candidate may not lack a matcher that the whole rule pack always applies to that metric, nor carry one the pack never uses; a change to a single selector among the shipped rules is not necessarily pointed out. Threshold numbers are not locked.
- **A waveform library is not a specification.** Tuning a rule to make one waveform pass defeats the measurement; the reason to change a rule can only come from the fault itself.
- **Waveform libraries go stale when labels change.** Once labels change, selectors no longer match, faults that used to fire stop firing, and the test fails. Faults already recorded as not firing have no such protection: their result stays the same when their labels go stale.
- **An isolated vmsingle and vmalert are needed.** One vmsingle cannot run two injections at the same time.
- **Three things to settle with the migrating side before starting a migration:** which alerts are compliance alerts; how long metrics are retained; and whether an exporter failing to send metrics during a fault is a real risk.

### Deferred work and triggers

| Work | Trigger |
|---|---|
| Replaying real incidents | Incident records are available and metric retention covers the incident's time window |
| Passive soak | Environment access is granted for the overlap period before the source system is retired |
| Real fault injection with chaos-mesh | Exporters failing to send metrics is confirmed as a real risk, or staging access is granted |
| Turning migration validation into a product | A second migration of the same kind appears |
| Automated re-tuning of thresholds | Saved-search settings are in hand and the parallel period first shows many false positives |

## Alternatives considered

- **Proving equivalence before and after conversion**: needs the old rules or old firing history, which are often unavailable; aligning to old thresholds also carries over the old system's sampling bias.
- **Static checks only**: find defects in the rules themselves but cannot show that they catch faults.
- **Making real components fail with chaos-mesh**: covers the exporter layer, but has a large blast radius and needs authorization, so it is deferred.
- **One fixed global time window**: one number does not fit every alert; it ends up either too strict or widened into a way to turn results green.
- **Answering the decision question with DTW**: similar shapes do not mean everything that should fire did.
- **Overlaying the live topology at injection time**: breaks reproducibility.
- **Comparing only the total catch-rate in the regression measurement**: it is diluted as injected faults are added and does not show which entry changed, so entries are compared one by one.

## Related

- Tools: `waveform_compile.py` (validate, read back, produce injection data), `inject_waveform.py` (inject and replay) and `waveform_score.py` (score) in `scripts/tools/dx/`; formats [`waveform-pack.schema.json`](../schemas/waveform-pack.schema.json) and [`waveform-tolerances.schema.json`](../schemas/waveform-tolerances.schema.json)
- Regression measurement: `tests/rulepacks/test_reference_validation_baseline.py`, `tests/rulepacks/reference-validation/`
- [Waveform elicitation and translation SOP](../internal/waveform-elicitation-sop.md), [air-gap self-service validation runbook](../internal/airgap-self-service-runbook.md) (both in Chinese)
- Paper [Validating Alerts in Cloud-Native Observability](https://arxiv.org/abs/2510.23970); design discussion [#948](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/948)
