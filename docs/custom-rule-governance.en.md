---
title: "Custom Rule Governance"
tags: [governance, custom-rules]
audience: [platform-engineer, domain-expert]
lang: en
---
# Custom Rule Governance

> **Language / 語言：** **English (Current)** | [中文](./custom-rule-governance.md)
>
> For platform teams and domain experts: when a tenant needs a new alert, which approach to use, who is responsible, and how hand-written rules are reviewed and retired.

## Choose an approach first

Go from top to bottom and **use the first one that works**. The further down, the more there is to maintain later.

| Need | Approach | Who does it | How the number of rules grows |
|---|---|---|---|
| An alert the platform has, with another number, turned off, or sent elsewhere | [Change the tenant settings](getting-started/for-tenants.en.md) | Tenant | It does not |
| An alert the platform lacks, on one metric, a ratio or a trend | [Custom alerts, `_custom_alerts`](integration/custom-alert-patterns.en.md), without writing PromQL | Tenant | Tenants that declare the same thing share it |
| A combined condition that several tenants need | [Add it to a Rule Pack](getting-started/for-domain-experts.en.md) | Domain expert | All tenants share it |
| Only one tenant needs it, and none of the above works | [Write your own rule](#write-your-own-rule) | Domain expert, for the tenant | Each tenant adds its own |

An example of a combined condition is `MariaDBSystemBottleneck`: it fires only when connection usage and the number of running queries are **both** too high. It has no switch of its own. It works once every threshold it uses is set, and setting one of them to `"disable"` turns it off.

## Write your own rule

Each such rule is maintenance work that serves a single tenant, so first explain why the first three approaches do not work.

### 1. Write the rule file

Put it under `<directory>/<tenant>/`; the directory name is the tenant ID:

```yaml
# rule-packs/custom/shop-a/special-tablespace.yaml
groups:
  - name: custom_shop_a
    interval: 30s                 # a group of its own: if it is slow, the platform's rules are not affected
    rules:
      - alert: ShopASpecialTablespaceFull
        expr: custom_tablespace_usage{tenant="shop-a", tablespace="SPECIAL_APP"} > 95
        for: 5m
        labels:
          tenant: shop-a
          severity: warning
        annotations:
          summary: "The special tablespace is more than 95% full"
          owner: team-shop-a      # who to ask
          expiry: "2099-06-30"    # when to review it again
          justification: "Only this tablespace needs a different limit"
```

Put `owner` and `expiry` in `annotations`, not in `labels`. A label is part of an alert's identity, so changing one makes a firing alert resolve and notify again.

### 2. Check it

```bash
da-tools lint rule-packs/custom/ --ci
```

For what it checks, see [lint in the CLI reference](cli-reference.en.md#lint). Easy mistakes:

| Refused | Why | Write instead |
|---|---|---|
| A selector without `tenant="shop-a"`, or with a regular expression or "not equal" | It reads other tenants' data | The tenant ID with an equals sign |
| `tenant="shop-a"` on kube-state-metrics or cAdvisor metrics | These metrics have no `tenant`, so the rule never fires | `namespace="shop-a", tenant=""` (the tenant's namespace) |
| No `tenant` in `labels` | The notification does not reach the tenant | `tenant: shop-a` |
| A very long query range, or a forbidden function | It slows down everyone's rules | A shorter range, or [`forecast`](integration/custom-alert-patterns.en.md) |

If the tenant's namespace has another name than the tenant ID, [declare it in the conf.d](integration/byo-prometheus-integration.en.md) first, then run `lint` with `--config-dir <conf.d>`, so that it knows which namespaces are the tenant's. The CI that `da-tools init` generates already does. ⚠️ The v2.9.0 image does not have this option <!-- image-caveat: v2.9.0 -->.

⚠️ This check guards against mistakes; it is not a security boundary. Anyone who can change the CI can remove it, and Prometheus will not stop the rule for you.

### 3. Load it

`lint` only checks; it does not deploy. Once it passes, the platform team turns the file into a ConfigMap:

```bash
kubectl create configmap prometheus-rules-custom-shop-a -n monitoring \
  --from-file=special-tablespace.yml=rule-packs/custom/shop-a/special-tablespace.yaml \
  --dry-run=client -o yaml | kubectl apply -f -
```

The first time, also add `prometheus-rules-custom-shop-a` to the `projected.sources` that Prometheus mounts, then reload, the same way as [loading Rule Packs](integration/byo-prometheus-integration.en.md). The file name inside the ConfigMap must end in `.yml`: the `rule_files` on that page reads only those.

### The policy behind the check

This is the default policy. The query range includes the subqueries around it, so `max_over_time(rate(x[5m])[1h:1m])` is 1 hour 5 minutes, which is above the limit.

```yaml
--8<-- ".github/custom-rule-policy.yaml:rules"
```

To change it, copy the [whole policy file](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/custom-rule-policy.yaml) and pass it with `--policy <file>`; keys you leave out keep their default. If a key, a function name or a duration is wrong, `lint` gives the reason and exits with 2 instead of ignoring it.

The policy limits how much each rule computes, not how many rules there are: what slows Prometheus down is usually a few very heavy rules.

## Who is responsible for what

One person can have several roles. What matters is that someone is responsible for each thing.

| What happens | Who deals with it |
|---|---|
| Prometheus or notifications stop working | Platform team |
| A threshold is too low and keeps giving false alarms | Tenant |
| A shared rule has wrong logic | Domain expert |
| A hand-written rule fires wrongly or fails to fire | That tenant (`owner`), even if someone else wrote it for them |
| A hand-written rule slows down Prometheus | The platform team removes it first; it is submitted again once fixed |

## Regular review

⚠️ An expired rule is **not turned off automatically, and there is no reminder**. `lint` only checks that `expiry` is a date, not whether it has passed. We suggest reviewing hand-written rules every quarter:

| Situation | What to do |
|---|---|
| Several tenants have similar rules | A domain expert turns them into one shared rule in a Rule Pack, and the separate ones are removed |
| `expiry` has passed | Ask the `owner` whether to extend or remove it |
| It keeps taking long to evaluate | Ask the `owner` to rewrite it; remove it if that is not done in time |
| Anything else | Keep it until the next review |

## Confirm that the loaded rules match Git

Rules can drift after deployment, for example when a reload fails or someone edits a ConfigMap directly. Git is the only source, so when they differ, change Git and deploy.

**Rule Packs**: compare with [`da-tools runtime-audit`](cli-reference.en.md#runtime-audit). It reads only `rule-pack-*.yaml` in the directory you name, and checks whether each rule is loaded and healthy; it does not compare expressions. It only reports and does not repair anything.

**Rules you wrote yourself**: ask Prometheus directly and compare with `expr` in Git. No output means the rule is not loaded.

```bash
curl -s http://localhost:9090/api/v1/rules | jq '.data.groups[].rules[] | select(.name == "ShopASpecialTablespaceFull") | {query, health}'
```

## Related

- [lint in the CLI reference](cli-reference.en.md#lint): every option, check and exit code
- [Governance and security](governance-security.en.md): who can change what, and how to find out who changed it
- [ADR-105](adr/105-custom-alert-engine.en.md): why filling in parameters replaces PromQL
