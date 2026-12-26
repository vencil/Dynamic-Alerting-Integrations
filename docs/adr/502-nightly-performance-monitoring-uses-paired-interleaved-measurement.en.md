---
title: "ADR-502: Nightly performance monitoring uses paired interleaved measurement, not a sliding cross-night anchor"
tags: [adr, benchmark, ci, perf-trend, measurement]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-502: Nightly performance monitoring uses paired interleaved measurement, not a sliding cross-night anchor

> **Language / 語言：** **English (Current)** | [中文](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md)

**Decision in brief**: every night, two versions are measured interleaved on the same machine: a fixed reference version and today's main. The verdict looks only at the ratio of the two. The speed of the one machine mostly cancels out in the ratio; the threshold and the number of consecutive nights absorb what different CPU models leave behind. The verdict is written to the run summary for people to read; it neither opens nor closes issues.

## Status

**Accepted** (2026-08-15)

## Decision

```text
Not used:       tonight's number  ÷  median of earlier nights
                                     └─ the denominator slides over time, and may come from a machine with a different CPU

This decision:  tonight's main    ÷  tonight's reference version
                                     └─ measured on the same machine, over the same period
```

- **The reference version** is written in [`.github/bench-reference.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/bench-reference.yaml). It is a published threshold-exporter release, pinned by commit SHA (a tag can be moved). It does not follow new tags automatically; changing it takes a PR.
- **The measurement** runs in the nightly `bench-record.yaml`: 6 rounds per side, one 3-second sample per benchmark per round (1 second for the control benchmark in the next item), with the two sides taking turns going first.
- **The control canary** (`BenchmarkControlCanaryCPU`) is a fixed computation with no product code in it. The same binary runs on both sides, so its true ratio is exactly 1.000. How far it deviates is that night's measurement bias for this one benchmark; other benchmarks may react to the machine differently, so it is not the error of each benchmark.
- **The verdict** (`paired_trend_watch.py`) reads the last 14 completed nightly runs: it is a finding only when the same benchmark's ratio is above **+10%** on **3** consecutive counted nights. A night on which the control canary deviates by more than **±1.0%**, or has no reading, is not counted.
- **Informational only.** The verdict job has no permission to write issues, and its failure does not turn the nightly run red.

### Example: replaying six archived nights

```bash
python3 scripts/tools/dx/paired_trend_watch.py --dataset docs/internal/audit-reports/bench-paired-2026-08
```

Output (exit code 0; excerpt):

```text
**CLEAR** over 6 of 6 calendar night(s) in the series (2026-08-16 .. 2026-08-21) — 6 of 6 run(s) counted.

Rule: ratio > **10.00%** on **3** consecutive counted nights. Baseline is 1.000 by construction — no window median, no anchor.

### Over the threshold, but not sustained

| benchmark | nights over | worst |
|---|---|---|
| `BenchmarkIncrementalLoad_1000_OneFileChanged` | 1 (08-21) | +25.02% |
```

Only one night went over the threshold. That is not a finding, but it is still listed, because otherwise a reader could not tell "not mentioned" from "did not happen". Benchmarks that meet the "3 consecutive nights" rule are listed in a separate `Would have fired` table.

## Context: the reference point slides

CI does not get the same machine every night, and the CPU models are mixed. Comparing tonight's absolute time with the median of earlier nights causes three problems with one root:

| Problem | Symptom |
|---|---|
| **Mixed machines** | When the baseline comes from another CPU, the comparison measures hardware, not code |
| **Wrong closes** | A permanent regression that stays in the comparison window long enough becomes part of the baseline, the new normal; "no longer over the threshold" is read as "fixed" |
| **Silence** | A regression that blends into the baseline slowly never goes over the threshold, so it never alerts |

"Compare only with nights on the same CPU model" avoids the first problem, but a night without enough same-model nights cannot be evaluated, and the other two problems remain.

### Why paired interleaving works

```text
measured number  =  true cost of the code  ×  how fast the machine is  ×  random jitter at that moment
```

Divide two numbers from the same machine and "how fast the machine is" mostly cancels. What remains comes from the two versions of the code not reacting to different CPUs in quite the same way; its measured size is in [evidence 4](#4-the-noise-of-the-nightly-run-itself-89-nights-2026-09-26-to-12-24). **Interleaving**, rather than finishing one side first, makes machine changes during the measurement (throttling, interference from other work on the same host) fall on both sides. The performance comparison before a PR is merged uses the same script, [`bench_interleave.sh`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/bench/bench_interleave.sh).

## Evidence

### 1. A sliding baseline always closes wrongly

Take a real 30-night series, inject a permanent +20% regression into each benchmark in turn, and replay a monitor with a sliding baseline night by night. Of the 120 scenarios with at least 10 observable nights after the issue opened, **all 120 were closed wrongly**, with a median of 6 nights and a maximum of 9 from open to close. The other scenarios did not have enough nights to observe; that does not mean they were safe, and they must not be used to compute a rate. Data and method: [`audit-reports/bench-trend-2026-08/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/89cab23ddcb96b89d6a5e74850f790d82c1f0962/docs/internal/audit-reports/bench-trend-2026-08).

### 2. Which machine it is dominates the noise

In the experiment in the next section, when the same code is measured once on each of two machines, the median difference is 2.32% between machines with the same CPU model and 23.23% between different models. The nightly threshold is 10%.

### 3. Control experiment: the same code on 16 machines

16 parallel jobs each compiled the same source on their own machine. All the binaries had the same SHA-256, and the jobs landed on 5 CPU models. Both sides are the same code, so the true ratio is always 1.000 and any deviation is measurement error.

| Comparison | Median error | 90th percentile | Share over 5% | Samples |
|---|---|---|---|---|
| **Same machine** (this decision) | **0.34%** | 1.57% | **2.1%** | 48 |
| Across machines (against the median of machines with the same model) | 1.38% | 5.26% | 12.5% | 48 |

Both rows use the same 12 machines. The cross-machine comparison needs at least three machines of a model; the other 4 did not have that and could not be evaluated. The same-machine comparison can evaluate all 16.

One round in the experiment is 5 samples per side. With only 1 round, the median error of the same-machine comparison is 0.66% (0.37% with 6 rounds; all 16 machines). One round of the nightly run is 1 sample per side, 6 in total, which by count is closest to 1 round of the experiment; but 0.66% is not a measurement of the nightly run itself.

The numbers of sections 2 and 3 can be reproduced (those of section 1 cannot; the original tool was not kept): `python3 -I docs/internal/audit-reports/bench-xmachine-2026-08/reproduce.py`.

### 4. The noise of the nightly run itself (89 nights, 2026-09-26 to 12-24)

Between two nights with identical product code, the median difference of the ratio is 0.95% on the same CPU model and 4.26% on different models. The ratio therefore still moves with the CPU model of the night, and that is the main source of nightly noise.

Removing the long-term changes of each benchmark, keeping only the noise, and applying different rules to it:

| Rule (control-canary gate 1.0%) | False alarms in 89 nights (all 16 benchmarks) | Listed within 14 nights with no slowdown | 5% slowdown found | 10% slowdown | 15% slowdown |
|---|---|---|---|---|---|
| +5%, 2 consecutive nights | 52 | 32% | 81% | 100% | 100% |
| +5%, 3 consecutive nights | 14 | 11% | 46% | 98% | 100% |
| +10%, 2 consecutive nights | 22 | 15% | 32% | 81% | 100% |
| **+10%, 3 consecutive nights** (this decision) | **4** | 3% | 12% | 46% | 98% |

"Found" is the average over the 16 benchmarks and assumes a ratio that started at 1.00. Benchmarks differ a lot: under this decision, between 17% and 100% of 10% slowdowns are found. The "no slowdown" column is noise alone, and the "found" shares contain that part too. Loosening the gate to 2% gives more false alarms (5 instead of 4); tightening it to 0.5% makes no difference.

This section can be reproduced: `python3 -I docs/internal/audit-reports/bench-paired-2026-12/reproduce.py`.

### How far to trust these numbers

- The false-alarm counts of evidence 4 come from a noise model: long-term changes are removed with the median of nearby nights, so a real but short-lived regression also counts as noise. They are good for comparing rules, not as exact counts.
- Same-machine and cross-machine error differ by about 4×, but from only 48 samples and a single dispatch, which samples the machine supply at one moment.
- Both sides of the experiment are the same source, so it measures the floor of the noise; the nightly run compares different versions and will be higher (evidence 4).
- It measures measurement error, not the rate of wrong closes.

## Workload-definition drift: the ratio only holds when both sides do the same work

Reading the ratio as "the same work, is the old or the new implementation more expensive" requires that both sides really do the same work. The reference version stays pinned for weeks to months, while on main the benchmarks themselves and the code that builds their test data keep changing. For example, `BenchmarkMergePartialConfigs_1000` merges the settings of a thousand tenants; add one field per tenant to the test data and its ratio goes up, although the product code is no slower. A change like this is a permanent step that looks exactly like a real regression.

### Decision: disclose, do not intervene

While the nightly run has the source of both versions at hand, it compares the files that define the work, and writes the result to that night's result file `bench-paired.json` and to the run summary. People judge it.

- **What is compared** is `workload_closure` in `.github/bench-reference.yaml`: `*bench_test.go` is found automatically, and the helper files those use are listed by hand.
- **Two outputs**: `workload_drift` lists the files that differ between the sides; `workload_digest` is a hash of the whole set for each side, which changes when content changes or a file is added, removed or renamed.
- **What could not be checked says so.** Each output carries a status: `checked`, `unreadable`, or `not-requested`. When a file in the set exists on neither side, or that night's paired measurement failed, both are `unreadable`.
- **The nightly run does not compare across nights.** It only records tonight's hash; "which night it changed" is derived by the verdict tool, which reads the whole series.

| Not adopted | Why |
|---|---|
| Mark drifted benchmarks as not evaluable | Most of these files drift, so the whole set would stop working until the next reference change |
| Reset the baseline automatically | It requires remembering across nights when each benchmark's step happened; see "Freezing the baseline" |
| Change the reference version often | Changing the reference absorbs regressions by itself; see question 1 |

⚠️ Disclosure is a heuristic, not proof: a change in a helper file that is not listed goes unseen. To measure how much a benchmark is affected by the workload definition, trigger `bench-workload-effect.yaml` by hand; usage is in [`benchmark-playbook.md`](../internal/benchmark-playbook.md).

## Consequences and known limitations

- **Small regressions are missed.** About half of 10% slowdowns are found, and most 5% ones are not (evidence 4). This trades detection for few false alarms.
- **The older the reference version, the fewer benchmarks can be judged.** A benchmark that is much faster than the reference must become several times slower before it goes over the threshold; one that has long been over it is listed every night, and a new regression hides in it. In 2026-12 there were 5 of each, out of 16.
- **Changing the reference version absorbs regressions.** This is the largest unsolved problem of this decision; see question 1.
- **Workload-definition drift is disclosed, not judged**; see the previous section.
- **The verdict is one night late.** Tonight's numbers are first read by the next nightly run's verdict.
- **There is no automatic nightly alert.** Drift where every commit stays under the threshold but the total is large can currently only be spotted by people reading the run summary; for what is to take over, see [ADR-503](503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md) §Not yet decided.
- **The nightly run takes about twice as long**; see question 4.

## Open and settled design questions

The numbers are fixed: code and docs cite them as `ADR-502 §待決 N` ("question N" in this document).

### 1. Absorption returns when the reference version changes (open, the largest unsolved problem)

A new reference version is cut from main, so the new reference point absorbs whatever main holds at that moment. A regression that was detected, evaluated and left unfixed for now goes back to a ratio of 1.00 after the change and looks fixed. So the fewer changes the better; but the fewer there are, the further the two sides' workload definitions diverge.

**Invariant (hard): changing the reference version must not close a performance issue that is not resolved.** The size of an unresolved regression is converted and restated against the new reference; if it is still over the threshold after conversion, the issue stays open, and if there is no basis for converting it, the issue also stays open.

How to convert is not decided yet. The candidates are measuring three sides (new reference, old reference and main) on the same machine on the night of the change, or keeping both reference versions for an overlap period. It is decided together with what the acceptance ledger does when the reference changes; see [ADR-503](503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md) §Not yet decided.

### 2. Benchmarks added on main (implemented)

A benchmark that appears on only one side is recorded as not evaluable, with a note on whether the reference version lacks it (added on main) or main lacks it (removed). It has no ratio, is never counted as clean, and does not turn the nightly run red.

### 3. The reference version fails to build (implemented)

When the reference version does not build, or no usable tag and SHA can be read from `.github/bench-reference.yaml`, that night's paired measurement is recorded as not evaluable and an error annotation is left. The nightly run itself does not fail, and the baseline file of the main side (`bench-baseline.txt`, later attached to the GitHub Release) is still produced.

### 4. Nightly run time (measured)

The whole nightly run went from 649 to 1249 seconds, 1.92×. The main side's numbers are used directly as that night's baseline file, which is why it is twice and not three times.

### 5. Verdict parameters and the three states (implemented)

The series as a whole has three verdicts: findings (`FINDINGS`), no findings (`CLEAR`), and could not evaluate (`INCONCLUSIVE`). "Could not evaluate" must not be read as "no findings". A single night and a single benchmark have their own "could not measure" states, which the run summary writes separately:

| State | Meaning | Where to look |
|---|---|---|
| Whole night `unreadable` | The data cannot be read: failed download, wrong format, missing required fields, or the nightly run itself reported it could not evaluate | The pipeline |
| Whole night `not-counted` | The data can be read, but the control canary deviated too far or has no reading | The machine that night |
| One benchmark `inconclusive` | The night is usable, but this benchmark has no usable ratio | That benchmark |

Parameters:

- **A +10% threshold, 3 consecutive nights and a 1.0% control-canary gate**, based on evidence 4. With a fixed reference point, waiting a few more nights does not make a real regression disappear, so waiting buys fewer false alarms. The run summary also lists what thresholds of 10% / 5% / 3% / 2% / 1% with 2 or 3 consecutive nights, and gates of 0.5% / 1% / 2%, would each have produced.
- **The nights need not cover two or more CPU models.** Requiring that would lower false alarms from 4 to 1, but it would also find fewer 10% slowdowns (40% instead of 46%), and a stretch of nights on one model could never be judged.
- **The control canary only decides whether the night counts**; it is not used to derive a threshold for each benchmark. A clean canary does not mean every benchmark was stable that night: on the +25.02% night in the example above, the canary deviated by only 0.02%.
- **A night that is not counted breaks the run of consecutive nights** (`--gap break`). For comparison, the run summary also lists the result of skipping it and treating the nights around it as consecutive (`--gap skip`).

### 6. Whether the paired verdict opens and closes regression issues (decided: no)

The paired verdict only writes the nightly run summary; it neither opens nor closes issues. What it measures is still time; residual noise and workload-definition drift remain, and opening issues from it would repeat the cycle of issues opening and closing in the noise. Trend detection goes instead to a cumulative budget on memory allocation (`B/op`, `allocs/op`), which machine speed does not affect; its design is in [ADR-503](503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md) §Not yet decided. Workload-definition drift applies to those metrics as well.

One requirement still holds: when the ratio series starts from nothing, the sustained rule needs several nights before it can fire, and those nights must report "could not evaluate", not "no findings". ⚠️ This does not hold yet when the reference version changes: the verdict counts nights measured against the old and the new reference as one run.

### 7. A third exit: "real, but not necessarily worth fixing" (handed to ADR-503)

The ratio measures the accumulated difference between implementations, and part of that is the deliberate cost of features: the slowdown is real, but not necessarily worth fixing. None of the three verdicts can express it; it would only leave a finding that never goes away.

So a third exit is needed, "attributed and accepted". [ADR-503](503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md) decides where it lives and how fine-grained it is. It is used only by the two performance gates, on PRs and after merging; the nightly run summary does not apply it, so an accepted regression is still listed there.

## Alternatives considered but not adopted

### Dedicated self-hosted machines

Measure on our own physical machines and the machine difference does not exist. But maintenance is a continuing cost, and a machine that runs this project's code needs its own isolation, patching and access control. Re-evaluate if paired measurement cannot reach the precision needed.

### Freezing the baseline

Freeze the baseline when a regression is detected so that it stops absorbing. This requires the nightly run to remember state for each benchmark across runs, and that state is hard to keep correct; it also solves only wrong closes, not silence or mixed machines.

### One set of reference points per machine model

It requires maintaining a list of models and data for each, starting from zero every time CI brings in a new CPU.

### Change-point detection

Use statistics to find steps in the series automatically. It needs a detector that does not exist here; and with a fixed reference point a step simply stays in the ratio, so there is no need to go looking for it.

### Normalizing with one fixed control benchmark

Run only one known, fixed benchmark and use it to divide out machine speed, with no second version to run. This assumes that "when a machine is slow, all benchmarks are slow in proportion", which the experiment data does not support: across the 16 machines, the times of two benchmarks dominated by file reads have a correlation of 1.00, but between one dominated by file reads and one that is pure computation it is only 0.58. It also leaves the sliding reference point as it is, so wrong closes and silence remain.

## Related

- [ADR-503](503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md): the acceptance ledger, and the cumulative budget that is not yet decided
- [`benchmark-playbook.md`](../internal/benchmark-playbook.md): operating details of the nightly run and the paired verdict
- [`audit-reports/bench-xmachine-2026-08/`](../internal/audit-reports/bench-xmachine-2026-08/README.md): the dataset and reproduction script for evidence 2 and 3
- [`audit-reports/bench-paired-2026-08/`](../internal/audit-reports/bench-paired-2026-08/README.md): the six nights replayed in the example
- [`audit-reports/bench-paired-2026-12/`](../internal/audit-reports/bench-paired-2026-12/README.md): the 89 nights and reproduction script of evidence 4
