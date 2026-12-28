---
title: "Alert Design Basics"
description: "What to alert on: look at what users feel first, then decide whether to wake someone up"
tags: [best-practices, alerting, sre, fundamentals]
audience: [sre, domain-expert, tenant]
version: v2.9.0
lang: en
---
# Alert Design Basics

> **Language / 語言：** **English (Current)** | [中文](./alerting-design-fundamentals.md)
>
> For teams that are starting to build alerts: what deserves an alert, and what deserves waking someone up. Then read [Alert thresholds and error budgets](alerting-slo-error-budget.en.md) (how strict to be) and [Connecting alerts to automated actions](alerting-best-practices.en.md) (after it fires).

**Do not ask "what is wrong with the machine?" Ask "what do users feel?" first.**

`CPU > 90% → critical` is the most common alert, and it usually watches the wrong thing. A machine with a full CPU may be finishing all its work on time, while CPU can be low when users cannot connect. Such an alert keeps firing when nothing is wrong and stays quiet when something is.

## Alert on symptoms, not causes

- **Symptom**: users can feel it, such as slow pages, failed requests or stale data.
- **Cause**: you look at it while diagnosing, such as CPU, memory, connections or queue length.

One symptom can have dozens of causes, and a cause does not always produce a symptom. So alert on symptoms and keep causes on the dashboard.

| Signal | What it is | How to use it |
|---|---|---|
| Latency, errors | A symptom | The main source of alerts; wakes someone up when severe |
| Traffic | Background for reading other signals | Dashboards, capacity planning |
| Saturation (CPU, connections, disk) | Trouble is near but has not arrived | warning, a ticket, capacity planning |

## When to wake someone up

Only when all three are true **at the same time**:

1. **Urgent**: it gets worse if it waits until morning. If not urgent, open a ticket.
2. **Users can feel it**: otherwise it belongs on a dashboard.
3. **It needs human judgment**: if the fix is always the same, automate it.

The person who gets it must also have something to do. If you cannot write down what to do, do not send the alert.

## Pick metrics by the kind of service

| Service | What users care about | What to alert on |
|---|---|---|
| API, website | Did it work? Was it fast enough? | Error rate, latency |
| Batch, reports, scheduled jobs | Is the data fresh? Did it finish on time? | Time since the last completed run, missed deadlines |
| Storage | Can I write and read? | Success rate of reads and writes |

A batch job that uses all the CPU is normal. The question is whether it finishes on time.

## When there is no symptom metric

Sometimes an exporter cannot see the latency users get. You can then require **two causes at the same time** to reduce false alarms. The built-in `MariaDBSystemBottleneck`, for example, fires only when connections and running threads have both been over their thresholds for a while.

This is second best. `MariaDBHighSlowQueries` in the same Rule Pack (more slow queries) is closer to a symptom, so use that first where you can.

## Do not let saturation trigger a destructive action

An example: when the connection pool is full, the standby node is promoted automatically. This usually makes things worse:

- What is full is the **load**; the node is not broken. Requests move to the new node, which soon fills up too.
- The condition stays true, so it **switches again and again**.
- Every switch cuts off work that would have finished.

Split it like this instead:

- Latency and error rate → tell a person, who decides.
- Connection pool usage → a warning plus capacity planning, and have the application queue or reject new requests when the pool is full.
- Automatic failover → only when the node's health check fails.

## On this platform

- **The built-in [Rule Packs](rule-packs/ALERT-REFERENCE.en.md) follow these principles**, so you can use them as examples. Saturation alerts such as connection counts are warning only by default; for critical, you set a `_critical` threshold yourself.
- **Domain experts decide what a signal means** (which ones are symptoms, how severity is split), and **tenants adjust only their own numbers**. See [How configuration works](design/config-driven.en.md).
- **If a nightly batch often causes false alarms**, use [thresholds by time of day](design/thresholds.en.md#by-time-of-day) to relax them during that period.
- **When one problem has two severities**, only the higher one notifies by default; see [Severity dedup](design/tenant-reserved-keys.en.md#severity-dedup).
- For alerts you write yourself, the platform checks only the format and the number. It **does not judge whether the design is good**.

## Check your alert list

1. When it fires, what do users feel? If you cannot say, move it to a dashboard.
2. Is it urgent, felt by users and in need of human judgment, all three? If one is missing, downgrade it.
3. How many alerts on CPU, memory, connections or disk are critical? Make those that cause no symptom a warning.
4. Do batch job alerts ask about resources or about finishing on time? Change them to the latter.
5. Is any automated action tied to saturation? Take it off first.
6. Review once a month: downgrade or delete any alert that was ignored more than once in 30 days. For queries, see [Find the noisiest alerts](alerting-best-practices.en.md#find-the-noisiest-alerts).

Further reading: [My Philosophy on Alerting](https://docs.google.com/document/d/199PqyG3UsyXlwieHaqbGiWVa8eMWi8zzAn0YfcApr8Q), [Google SRE Book, chapter 6](https://sre.google/sre-book/monitoring-distributed-systems/).
