---
title: "ADR-503: Deliberate performance costs go into an in-repo acceptance ledger, which the bench gates check against measurements"
tags: [adr, benchmark, ci, perf-regression]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-503: Deliberate performance costs go into an in-repo acceptance ledger, which the bench gates check against measurements

> **Language / 語言：** [中文](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md) | **English (Current)**

## Status

**Accepted** (2026-10-31)

## Decision in brief

**A deliberate performance cost is written into `.github/bench-accepted.toml` in the same PR that introduces it. The two performance gates (on PRs and after merging, see "Background") use only the entries that the change being judged added, and check the measurement against the bound each entry declares.**

## Background

There are two bench gates sharing one verdict. Both run only when a change touches threshold-exporter's non-test Go code, its Go module files, or the measurement tooling itself:

- **On the PR**: PR head against the merge-base. Informational, does not block merging; draft PRs are skipped.
- **After merging**: the last commit of the push to main against its parent. A regression opens an issue, which closes automatically only when a re-run of the same commit is no longer judged a regression.

Some regressions are deliberate: an extra decode for correctness, one more field in a struct. If the trade-off is only written in a PR comment, the post-merge gate cannot read it and opens an issue; a real trade-off does not go away on a re-run, so someone has to look at the issue and close it by hand.

## Decision

An entry in `.github/bench-accepted.toml` states four things: which benchmarks (full names, no regular expressions), which metric (`sec/op`, `B/op` or `allocs/op`), the allowed bound (a percentage), and a one-line reason. The optional `issue` holds the number of the regression issue, for costs declared after the fact. One entry from the current ledger (the reason says that the merge done by the write check now also includes the built-in layer, which adds 11 keys):

```toml {.quote src=".github/bench-accepted.toml"}
[[accepted]]
benches = ["BenchmarkMergeParsedPlatform_1000_Cached"]
metric = "allocs/op"
max_delta_pct = 8
reason = "寫入檢查的合併也墊內建層（#3832），多 11 個鍵；根層讀不讀得了改用已快取的解碼，不再每次重解"
```

The gates use benchstat (Go's benchmark comparison tool) to flag regressed rows: statistically significant and at least +5%. Each row is then judged by this table:

| Entries added by this change | Verdict | What the gate does |
|---|---|---|
| No matching entry | Regression | Comments on the PR and applies the `perf-regression` label; opens an issue after merge |
| Name and metric match, measurement ≤ bound | Accepted | No label, no issue; listed in the run summary only |
| Name and metric match, measurement > bound | Regression | Same as the first row, and shows the declared bound and the measurement |

- Name and metric must both match: an entry for `allocs/op` does not cover a `B/op` regression of the same benchmark. When several entries match, the widest bound applies.
- If only `sec/op` rows are left once accepted rows are removed, the gate measures a second, independent pass; only rows flagged in both passes count as regressions.
- When the runner is unstable and the measurement cannot be trusted, the result is "inconclusive": no comment, no issue, and the run has to be repeated.

### Example

The entry above was added by this change, and benchstat flags a single row (the numbers below are illustrative). The measurement, +6.50%, is within the +8% bound, and `bench_verdict.py verdict` prints (excerpt):

```text
regression_basis=accepted
regression=false
accepted<<__ACCEOF__
MergeParsedPlatform_1000_Cached-4   8.000k ± 0%   8.520k ± 0%  +6.50% (p=0.002 n=6)  [declared ≤ +8%: 寫入檢查的合併也墊內建層（#3832），多 11 個鍵；根層讀不讀得了改用已快取的解碼，不再每次重解]
__ACCEOF__
```

With the same entry, had the measurement been +9.20% (excerpt):

```text
regression_basis=deterministic
regression=true
over_bound<<__OVEREOF__
MergeParsedPlatform_1000_Cached-4   8.000k ± 0%   8.736k ± 0%  +9.20% (p=0.002 n=6)  [declared ≤ +8% in .github/bench-accepted.toml]
__OVEREOF__
```

### What counts as an entry added by this change

Take the ledger at the commits on both ends of the comparison and keep the entries that are at the head and not at the base.

| Gate | Base | Head |
|---|---|---|
| On the PR | merge-base (the commit where the PR branched off main) | PR head |
| After merge, a single-commit push | the parent commit | this commit |
| After merge, a push of several commits | main before the push | main after the push |

Two entries with the same benchmark set, metric and bound are the same entry. Reformatting, rewording the reason or adding `issue` therefore does not bring an old entry back into effect; widening the bound, changing the metric, or adding or removing benchmarks is a new acceptance and needs a new review.

The file holds no commit SHAs. Git decides which commit an entry belongs to, which survives squashing. Reverting the PR that introduced a cost removes its entry together with the code.

### Who can accept, and how the ledger is guarded

- **Accepting means merging a PR that carries the entry.** CODEOWNERS names an owner for the ledger file, so changing it requests the owner's review; branch protection does not require approval, so this is a request, not a mechanical block.
- **A broken ledger fails the verdict step.** Invalid TOML, an unknown field, a missing required field or a wrong type gives exit code 2. It is read neither as "no entries" nor as "everything accepted".
- **Names must match the code.** Every benchmark name must be defined in exactly one place in the threshold-exporter tests, otherwise CI's Python tests turn red. An entry left behind by a renamed or removed benchmark is therefore noticed; two definitions of one name are rejected as well, because the gates match on the name alone.
- **An increase from 0 cannot be covered.** A path that did not allocate and now does has no percentage; the verdict treats it as an unbounded increase, and no bound applies.

## Consequences and known limitations

- **Authors have to estimate a bound.** `B/op` and `allocs/op` barely change for the same input, so the number measured on the PR plus a small margin is enough; `sec/op` is noisy and needs more room. The PR and post-merge comparisons can have different bases, and the latter is the one that opens issues, so the bound should cover both.
- **Accepting after the fact means closing the issue by hand.** Add the entry in a later PR (the `issue` field is available), then after it merges link the entry on the issue and close it.
- **For a push of several commits, only the last one is measured.** Entries added anywhere in the push count, but regressions in the commits in between are not measured.
- **Sub-benchmarks (`BenchmarkX/case`, created by `b.Run`) cannot be declared.** threshold-exporter has none today; the naming rule must be extended when one appears.
- **Drift that stays below 5% each time but adds up has no nightly automatic detection.** The nightly paired verdict only writes a run summary; it opens no issues and does not read the ledger. The comparison that runs after a platform release (`bench-gate-release.yaml`, against the previous platform release, |Δ| ≥ 10% and p < 0.05) reports such regressions without blocking the release.

## Not yet decided

| Item | When it gets decided |
|---|---|
| **A cumulative budget for `B/op` and `allocs/op`**: compare main with a fixed reference version, to catch drift that stays below the threshold each time | The nightly run already records both sides' medians and their ratio in the `deterministic` field of its output, recorded and not judged. The budget is set after at least four weeks of data show the real night-to-night noise. The design has to avoid one problem: if the expected value is the product of the bounds, every accepted bound becomes headroom that later regressions can spend |
| **Blocking merges on PRs for undeclared `B/op` and `allocs/op` regressions** | The owner decides once the ledger has been live for four weeks and every such regression flagged in that period could be resolved with the ledger |
| **What the ledger does when the reference version changes** | Decided together with the cumulative budget. If the budget opens issues, it must keep the requirement in [ADR-502](502-nightly-performance-monitoring-uses-paired-interleaved-measurement.en.md): changing the reference must not close an open performance issue |
| **Whether benchmarks whose `sec/op` splits into a high and a low group get a class of their own**: `BenchmarkIncrementalLoad_1000_OneFileChanged` measured ratios of +3.98% and +30.38% on the same day ([#1497](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1497)); when both passes happen to land in the high group, the gate flags a regression that does not exist | When either gate flags it on `sec/op` alone and the second pass flags it too (the output says `regression_basis=timing-replicated`), the numbers from those two passes decide between a class of its own and putting its `sec/op` in the ledger |

## Alternatives considered

| Alternative | Why not |
|---|---|
| A label on the issue | Not version-controlled, cannot carry a bound, does not disappear on revert |
| A commit-message trailer (e.g. `Perf-Accepted:`) | The squash message is written at merge time and is not visible in review; several entries are awkward to write |
| A "one-click acknowledge" in an external service | The record is not in the repo, so it cannot be reviewed or reverted with the code |
| Resetting the baseline to the new value on acceptance | That is silent absorption: a further regression looks like nothing happened |
| Benchmark names without a bound | A larger regression would be covered entirely |
| Regular expressions for benchmarks | Can cover benchmarks nobody meant to accept, and a rename goes unnoticed |

## Related

- Ledger: `.github/bench-accepted.toml` (field reference in its header)
- Verdict: `scripts/tools/dx/bench_verdict.py`; measuring and invoking it: `scripts/bench/bench_gate_compare.sh`
- The two gates: `.github/workflows/bench-gate-pr.yaml`, `.github/workflows/bench-attrib-main.yaml`
- Tests and the ledger check: `tests/dx/test_bench_verdict.py`
- [ADR-502](502-nightly-performance-monitoring-uses-paired-interleaved-measurement.en.md): paired interleaved nightly measurement
