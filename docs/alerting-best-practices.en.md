---
title: "Connecting Alerts to Automated Actions"
description: "Alerts arrive more than once: make actions safe to repeat, add protection, and find the noisiest alerts"
tags: [best-practices, alerting, sre, automation]
audience: [sre, platform-engineer]
version: v2.9.0
lang: en
---
# Connecting Alerts to Automated Actions

> **Language / 語言：** **English (Current)** | [中文](./alerting-best-practices.md)
>
> For teams that receive alerts through a webhook and run actions automatically. For what to alert on, see [Alert design basics](alerting-design-fundamentals.en.md).

**The same alert arrives more than once.** A failed delivery is retried, an alert that is still firing is sent again at intervals, and an unstable state triggers it again. So any action behind it must cope with running more than once.

An example: the primary node is unhealthy and the alert triggers an automatic failover. The failover is done, but the metrics have not recovered, so the alert is sent again and the script replaces the new node that just took over.

The platform only sends the alert. **Whether the action is safe is up to the receiver**, and all the protection below belongs in your webhook receiver.

## Prefer actions that are safe to repeat

Ask: **is there a visible target state that can be checked again and again, and corrected until it is reached?**

| | Ensure a state | Run once |
|---|---|---|
| Example | Keep 3 replicas, make sure a ticket exists | Restart a machine, rotate a credential, fail over |
| Run twice | Same result | May do harm |
| Advice | Prefer this | Add the protection below |

Many actions can be rewritten, for example from "restart the machine" to "make sure the service is healthy". A state that can be kept automatically all the time is better left to a controller, without an alert in between.

## Actions that run once: add five kinds of protection

Check in this order:

1. **Main switch**: it can stop all automation at once, and you have practiced using it.
2. **Block repeats**: one alert runs the action only once within a period; see below.
3. **Stop after repeated failure**: if the same action has not helped after a few tries, stop and tell a person.
4. **Hand over step by step**: a person runs it first, then the system proposes and a person approves, and only then fully automatic.
5. **Record everything**: including what was blocked, with one ID across the alert, the notification and the action. When automation goes wrong, usually nobody notices right away.

### How to block repeats

With an Alertmanager webhook, use `fingerprint` plus `startsAt` as the key, and put it in storage that expires. If the key already exists, do not run.

- One delivery holds a group of alerts, so go through `alerts[]` one by one.
- Act only on those whose `status` is `firing`. `resolved` is a recovery notice: record it, but do not run the action.
- If running twice does harm, keep the key until the alert is resolved instead of relying on the expiry. Once it expires, an alert that is still firing triggers the action again.
- When an alert keeps resolving and firing again, `startsAt` changes, so add a cool-down period too.

## Actions that cannot be undone

With an action such as deleting data, a wrong first run is already too late; the protection above only stops the second. Stop it before it runs:

- **Do not try it out in production.**
- **A dry run must list what would be affected**, and you compare that before running it. "The syntax is valid" does not catch a wrong target. In the [AWS S3 outage of 2017](https://aws.amazon.com/message/41926/), a wrong parameter removed too many servers.
- **Always require a person's approval; never make it fully automatic.** People misread too, so practice the recovery as well. [In 2017 GitLab](https://about.gitlab.com/blog/2017/02/10/postmortem-of-database-outage-of-january-31/) deleted the data on the wrong host, and only then found that none of its backups worked.

## While migrating the alerting system

When the old and new systems run at the same time, one problem notifies twice and the action also runs twice. Before you start, confirm that blocking repeats works, or turn the automation off for now. For the steps, see the [migration guide](migration-guide.en.md).

## Find the noisiest alerts

Run these in Prometheus. We suggest looking once a month.

How long each fired in 30 days (hours):

```promql
sort_desc(
  sum by (tenant, alertname) (
    sum_over_time(ALERTS{alertstate="firing"}[30d])
  ) * 15 / 3600   # 15 is the evaluation interval of the rule in seconds; use yours
)
```

How many times each triggered in 30 days (pending ones included):

```promql
sort_desc(sum by (tenant, alertname) (changes(ALERTS_FOR_STATE[30d])))
```

The most alerts firing at once for each tenant:

```promql
max_over_time(count by (tenant) (ALERTS{alertstate="firing"})[30d:5m])
```

- The numbers are approximate. Use them to compare which alerts are noisiest, not as a basis for an SLA.
- Use them only in manual queries and dashboards; **do not put them in an alert rule**.
- They show how noisy an alert is, not whether anyone handled it. For that, look at the records of your on-call tool.
- For SLO alerts only, add `{slo_burn="true"}`.

## What the platform takes care of

| Item | Platform | Notes |
|---|---|---|
| Rules with a wrong format, or too many of them | Always blocked | It does not judge whether an alert is designed well |
| Notification settings are correct | Always checked | The alert for failed delivery covers only webhooks; see [monitoring the platform itself](integration/alerting-plane-self-liveness.en.md) |
| A record is kept during a silence | Always kept | Only the notification stops; the alert is still evaluated |
| Only the higher severity notifies | On by default | Tenants can turn it off; see [Severity dedup](design/tenant-reserved-keys.en.md#severity-dedup) |
| No notifications during maintenance | You can set it | It resumes by itself only if you set `expires`; see [Silence or maintenance](design/tenant-reserved-keys.en.md#silence-or-maintenance) |
| Notification grouping and repeat interval | Has defaults | This reduces repeats but does not replace blocking them yourself |
| Protection for actions, as on this page | Not covered | Do it in the receiver |
