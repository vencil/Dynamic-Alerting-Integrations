---
title: "Performance Benchmarks"
tags: [performance, benchmarks]
audience: [platform-engineer, sre, decision-maker]
lang: en
---
# Performance Benchmarks

> **Language / 語言：** | [中文](./benchmarks.md) | **English (current)**

This page answers three questions: how many tenants it can hold, how fast alerts arrive, and how much memory and CPU to plan for.

**Every number was measured on synthetic data. None comes from a customer environment, and none is an SLA.** The tables are generated from the recorded results; the conditions are under each table.

## The short answers

| Your question | Answer | Details |
|---|---|:-:|
| How many tenants can it hold? | Measured up to 2,500 tenants on 4 CPUs without missing a rule evaluation, also with every database down; 2 CPUs are not enough for every database down | [§1](#1-scale-how-many-tenants) |
| Does adding tenants slow it down? | Yes, but the rule count stays the same, and it is much faster than one copy of the rules per tenant | [§1.1](#11-platform-rules-a-fixed-rule-count-evaluation-time-that-grows-with-tenants) |
| How fast do alerts arrive? | It depends mostly on the intervals and waits you set, very little on the tenant count | [§2](#2-speed-how-fast-do-alerts-arrive) |
| How much memory and CPU do I need? | Start from the measured table, then calibrate with your own exporters | [§3](#3-capacity-how-to-size-it) |
| Does it leak memory over time? | A 60-minute stress test found no leak | [§4](#4-stability-does-it-leak-memory-over-time) |

---

## 1. Scale: how many tenants?

### 1.1 Platform rules: a fixed rule count, evaluation time that grows with tenants

One rule covers every tenant, so a new tenant adds no rules. Each evaluation has more data to process, so time and memory still grow.

<!-- RULE_SCALE_BENCH_START -->

| Scenario | Rules | Evaluation time | Slowest group | Prometheus CPU | Prometheus memory |
|---|---:|---:|---:|---:|---:|
| 2 tenants | 544 | 90 ms | 10 ms | 0.01 CPUs | 136 MiB |
| 100 tenants | 544 | 384 ms | 43 ms | 0.04 CPUs | 241 MiB |
| 500 tenants | 544 | 1,571 ms | 212 ms | 0.16 CPUs | 635 MiB |
| 1,000 tenants | 544 | 3,129 ms | 440 ms | 0.29 CPUs | 1,034 MiB |
| 2,500 tenants | 544 | 10,865 ms | 1,667 ms | 0.97 CPUs | 2,865 MiB |
| 500 tenants, every database down | 544 | 3,533 ms | 878 ms | 0.38 CPUs | 670 MiB |
| 2,500 tenants, every database down | 544 | 36,455 ms | 8,611 ms | 2.50 CPUs | 3,683 MiB |

| 100 tenants, the same alerts | Rules | Evaluation time | Prometheus CPU | Prometheus memory |
|---|---:|---:|---:|---:|
| One shared rule set (this platform) | 114 | 88 ms | 0.01 CPUs | 227 MiB |
| One copy per tenant | 11,400 | 1,141 ms | 0.11 CPUs | 272 MiB |

For the same alerts, the shared set has 1/100 of the rules, evaluates about 13× faster and uses about 17% less memory.

Measured 2027-01-02 on Prometheus 3.17.0, 4 CPUs (x86_64), evaluating every 15 s as the reference deployment does (groups with their own interval keep it), a single run per scenario, each sampled 60 minutes after start. Every tenant has MariaDB, Redis, PostgreSQL and Kubernetes metrics, 289 series in all (only the metrics the rules read; real exporters usually send more). Evaluation time is the sum over all rule groups; groups run in parallel, so the wall-clock time is shorter. CPU is what Prometheus used on average while sampled, scraping included.

<!-- RULE_SCALE_BENCH_END -->

The tables are generated from [`rule-scale-bench.json`](assets/rule-scale-bench.json); do not edit them. To measure again, run `make bench-rule-scale`.

- **Reading the headroom**: the slowest group must take less than the evaluation interval, or evaluations are skipped.
- **Give Prometheus at least 4 CPUs for 2,500 tenants**: with every database down, the average use alone exceeds 2 CPUs (see the table above). On 2026-12-30, one of two such runs on 2 CPUs missed evaluations.
- **Read the absolute times as orders of magnitude**: the speed of the cloud host varies. On 2026-12-30, with three runs per scenario, runs of the same scenario differed by up to about 1.6×.
- **Unused rule packs can stay**: with no exporter there is no data to compute, so they take almost no time. You do not need to choose rule packs.

### 1.2 Tenant custom alerts: rules grow with the kinds of alert

Alerts that tenants define also share rules, but only when they use the same metric, the same recipe and the same parameter shape.

| Situation | Rule count |
|---|---|
| More tenants declare the same kind of alert | Unchanged |
| Someone declares a new kind (a different metric, for example) | One more set |

- **For capacity planning**: count the different kinds of custom alert on the whole platform, not the tenants.
- **Limit**: 20 threshold rows per tenant (one `slo_burn_rate` counts as two). There is no limit yet on the total for the platform.
- **Data is recorded only for tenants that declare the alert**: another tenant that sends the same metric adds no series.

For the reasons behind this design, see [ADR-105](adr/105-custom-alert-engine.en.md).

### 1.3 How long loading the config takes

<!-- CONFIG_LOAD_BENCH_START -->

| 1,000 tenants | Time | When it happens |
|---|---:|---|
| Load the whole config directory | 112–170 ms | Once, when the pod starts |
| One poll, nothing changed | 2.3–4.2 ms | Every poll (every 30 s by default) |
| Reload after one tenant file changed | 13–25 ms | Every change, when the config directory is mounted directly |

Medians of 4 nightly CI runs from 2026-12-23 to 2026-12-26, lowest to highest. It is a range because CI gets a different machine each night.

<!-- CONFIG_LOAD_BENCH_END -->

With the chart, a config change triggers a rolling restart ([ADR-207](adr/207-configuration-split-into-immutable-configmaps.en.md)), so the third row does not apply.

---

## 2. Speed: how fast do alerts arrive?

```mermaid
flowchart LR
    A["Metric crosses the threshold"] --> B["Prometheus scrapes<br/>scrape interval"]
    B --> C["Rule is evaluated<br/>evaluation interval"]
    C --> D["Must stay over the threshold<br/>for of the rule"]
    D --> E["Alertmanager groups notifications<br/>group_wait"]
    E --> F["Notification arrives"]
```

In production, expect roughly the sum of the four waits in the diagram. Each alert's `for` is in the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md).

The measurement below shows how much time the platform itself takes. The test keeps the waits very short: 5 s for config polling, scraping and evaluation, no `for`, and a `group_wait` of 0 s.

<!-- E2E_LATENCY_BENCH_START -->

| From the event to receiving the notification | Half of the time | 95% of the time | 99% of the time |
|---|---:|---:|---:|
| 1,000 tenants: config changed, alert fires | 4.7 s | 5.0 s | 5.0 s |
| 5,000 tenants: config changed, alert fires | 4.7 s | 5.0 s | 5.0 s |
| 1,000 tenants: metric recovers, alert resolves | 4.7 s | 5.0 s | 5.0 s |
| 5,000 tenants: metric recovers, alert resolves | 4.8 s | 5.4 s | 5.8 s |

Measured 2026-12-27 on GitHub Actions, 30 rounds each ([1,000](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/52074696594), [5,000](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/52074698243)).

<!-- E2E_LATENCY_BENCH_END -->

- **Five times the tenants, almost the same time for an alert to fire**: most of the time is spent waiting for the 5 s intervals.
- **What it does not cover**: the test loads a single rule, and leaves out the delay of the notification service itself (Slack, PagerDuty and so on). For evaluation time with many rules, see [§1.1](#11-platform-rules-a-fixed-rule-count-evaluation-time-that-grows-with-tenants).
- **Before you put a latency in a contract**: measure again with your own config, as described in the [Benchmark Playbook](internal/benchmark-playbook.md#端到端告警延遲).

This is the size of the alert path. Writing config through tenant-api has its own supported size: see "Supported size" in the [CLI reference](cli-reference.en.md).

---

## 3. Capacity: how to size it?

**Prometheus memory and CPU**: start from the [measured table in §1.1](#11-platform-rules-a-fixed-rule-count-evaluation-time-that-grows-with-tenants). Memory depends mostly on how many series your tenants' exporters send; once real exporters are connected, calibrate with your own `prometheus_tsdb_head_series`. Size CPU for every database down, which needs more than normal operation.

**threshold-exporter**: a tenant's `user_threshold` series are roughly its effective thresholds; `count by(tenant) (user_threshold)` shows the real number.

For how much memory and CPU to give it, see the [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.en.md#how-much-memory-and-cpu).

### Alertmanager memory

It uses little in normal operation; size it for every tenant's databases going down at once. With too low a limit, Alertmanager is killed during the outage and restarts again and again: notifications arrive late, ones already sent go out again, and warnings that should have been inhibited are sent too.

| Tenants | Normal operation | Peak, every database down | Recommended `resources.limits.memory` |
|---:|---:|---:|---|
| 250 | 25 MiB | 104 MiB | 256Mi (the reference deployment's default) |
| 500 | 41 MiB | 183 MiB | 256Mi (the reference deployment's default) |
| 1,000 | 64 MiB | 364 MiB | 512Mi |
| 2,500 | 129 MiB | 886 MiB | 1.5Gi |

- **Turn on `--auto-gomemlimit`** (Alertmanager 0.35 and later): from 90% of the limit on, it reclaims memory harder. The reference deployment has it on. It is not enough on its own: with 128Mi for 500 tenants, Alertmanager was still killed in one of 3 runs (in all 3 without it).
- **Allow more for more notification channels**: in the test each tenant has one webhook and 9 alerts at a time. An unreachable webhook raises the peak too: 215 MiB at 500 tenants.
- **CPU**: 200m delivered everything at every size; at 2,500 tenants, 500m got the last notification out about 10 seconds sooner.

Measured on 2027-01-01 with Alertmanager 0.35.1, on synthetic data; the peaks are the highest of at least 3 runs. The recommended limits for 500 tenants and up were run as well: no kill, every notification delivered, none sent twice.

---

## 4. Stability: does it leak memory over time?

No leak was found. In May 2026 it ran for 60 minutes with 1,000 tenants and a config change every 15 seconds; neither the number of live objects nor the number of goroutines grew.

**Memory taken from the operating system rises slowly, and that is normal**: Go keeps used memory for a while before giving it back. When the test made Go collect more aggressively, the rise almost disappeared.

For the data and the settings you can change, see the [Benchmark Playbook](internal/benchmark-playbook.md#memory-characteristics-under-reload-pressure-459).

---

## 5. Where these numbers come from

| Number | How it is measured | Recorded in |
|---|---|---|
| Rule evaluation, Prometheus CPU and memory (§1.1) | `make bench-rule-scale` starts a real Prometheus and threshold-exporter | [`rule-scale-bench.json`](assets/rule-scale-bench.json) |
| Time to load the config (§1.3) | Go benchmarks that run on CI every night | [`latency-bench.json`](assets/latency-bench.json) |
| How fast alerts arrive (§2) | The whole chain on CI, until the webhook is received | [`latency-bench.json`](assets/latency-bench.json) |
| Alertmanager memory (§3) | A real Alertmanager in a container with a memory limit, sent the alerts of an all-down outage at once | §3 on this page |
| Memory leaks (§4) | `make soak-readiness` | [Benchmark Playbook](internal/benchmark-playbook.md#memory-characteristics-under-reload-pressure-459) |

- **Do not compare times across machines**: the same code can take very different times; the ranges in §1.3 show it.
- **How slowdowns are caught**: a PR that changes the threshold-exporter code is compared with the version before it on the same machine. A clear slowdown gets a comment and a label on the PR; it does not block the merge.
- **Numbers for your own environment**: the exporter has metrics for scans and reloads, see the [exporter reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/REFERENCE.md#指標).

For how to measure again and what to watch out for, see the [Benchmark Playbook](internal/benchmark-playbook.md).
