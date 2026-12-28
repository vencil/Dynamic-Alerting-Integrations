---
title: "Alert Thresholds and Error Budgets"
description: "Use an SLO to decide how strict an alert should be, and set it up with slo_burn_rate"
tags: [best-practices, alerting, sre, slo]
audience: [sre, domain-expert, tenant]
version: v2.9.0
lang: en
---
# Alert Thresholds and Error Budgets

> **Language / 語言：** **English (Current)** | [中文](./alerting-slo-error-budget.md)
>
> For teams that already know [what to alert on](alerting-design-fundamentals.en.md) and now need a threshold. If you only want a configuration example, go to [Set it up on the platform](#set-it-up-on-the-platform).

A threshold set by feel is either too loose and misses problems, or too tight and keeps waking you up. It works better to decide **how many errors you can accept** first, and then watch **how fast errors add up**.

| Term | Meaning | Example |
|---|---|---|
| SLI | The share of requests that were good | Successful requests ÷ all requests |
| SLO | The target for the SLI | 99.9% succeed over 30 days |
| Error budget | The amount of errors the target allows | 0.1% × 30 days, about 43 minutes of full outage |
| Burn rate | How fast the budget is used | 1 means it lasts exactly 30 days |

## 1. Pick the metrics

- Two or three for each important user flow are enough.
- Write down what "good" means: the request succeeded, it answered within 300 ms, or the data is no more than 10 minutes old.
- Leave errors you did not cause out of the denominator, such as 4xx from wrong input.

## 2. Set the target

- **Start from what you achieve now**: look up the SLI of the last 28 to 30 days. If it is 99.94%, start with 99.9%.
- **Never set 100%**: that means no change is allowed. Every extra 9 costs much more, and users can hardly tell.
- **Adjust it after a month or two.**
- At 99.999% the budget for 30 days is only 26 seconds, too short for an alert to help. That level depends on design, such as gradual rollouts.

Agree **in advance** with product, development and operations whether releases pause when the budget runs out. A tool can only tell you how much is left.

## 3. Alert on the burn rate

"Alert when the error rate is over 0.1%" fires all the time, and a longer period tells you too late. Watch how fast the budget burns instead, at two levels:

| | Condition | Burn rate (30 days) | Two periods to look at | What to do |
|---|---|---|---|---|
| Fast burn | 2% of the budget used in 1 hour | 14.4 | 1 hour and 5 minutes | Handle it now |
| Slow burn | 5% of the budget used in 6 hours | 6 | 6 hours and 30 minutes | Handle it today |

- **It fires only when both periods are over.** The long one confirms it is not a short spike; the short one makes the alert stop soon after the problem ends.
- **The multiplier depends on the number of days.** Multiplier = share used × total hours of the budget ÷ hours observed, for example 0.02 × 720 ÷ 1 = 14.4. With 28 days it is 13.44 and 5.6.
- **Very low traffic misleads.** With 2 requests in 5 minutes and 1 failure, the error rate is 50%, so a minimum number of errors is needed too.

The method comes from the [SRE Workbook](https://sre.google/workbook/alerting-on-slos/). The book also notifies at once for the slow burn; it is one level lower here to make it easier for teams that are starting out.

## Set it up on the platform

One `slo_burn_rate` entry produces both levels above, with no PromQL to write:

```yaml
_custom_alerts:
  - recipe: slo_burn_rate
    name: checkout_availability
    metric: checkout_requests_errors_total        # counter of errors
    denominator_metric: checkout_requests_total   # counter of all requests
    objective: "99.9"                             # target (percent, in quotes)
    slo_period: 30d                               # 28d or 30d, default 30d
```

Fast burn is critical and slow burn is warning. Changing `objective` later only changes a number, not the rules.

- **Services with low traffic**: `min_events` (default 10) is the minimum number of errors in 5 minutes; it fires only above that. For slow burn the minimum is 6 times as high, over 30 minutes. So if errors stay under 2 a minute, neither level fires. For such a service, lower `min_events`, with the same value for all tenants where you can; or add traffic with a probe, or count several small services together.
- **Only success rate is supported.** For latency and freshness, see the [recipe notes](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md).
- **For a simple error ratio alert**, use the `ratio` recipe.
- **Resource thresholds** do not need an SLO: [`da-tools threshold-recommend`](cli-reference.en.md#threshold-recommend) suggests them from past data.

Further reading: [Google SRE Book, chapter 4](https://sre.google/sre-book/service-level-objectives/), [SRE Workbook: implementing SLOs](https://sre.google/workbook/implementing-slos/).
