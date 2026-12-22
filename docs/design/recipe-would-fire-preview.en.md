---
title: "Recipe Would-Fire Preview Design — confirm an alert fires, right in the form"
tags: [architecture, alerting, custom-alerts, recipe, would-fire, preview, design]
audience: [platform-engineer, domain-expert, sre]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Recipe Would-Fire Preview Design

> **Language / 語言：** [中文](./recipe-would-fire-preview.md) | **English (Current)**

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

> ← [Back to main doc](../architecture-and-design.en.md)
>
> **Related**: [ADR-024 Custom Alerts](../adr/024-version-aware-threshold-via-dimensional-label.en.md); tracking issue [#657](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/657). A recipe is the alert rule a tenant defines for themselves in the portal; this doc designs the preview that confirms, right there, whether it would fire.
>
> This design is implemented: the service lives in `components/recipe-preview/`. The portal used to reach it through da-portal's reverse proxy (`portal.recipePreviewUrl`); that path was removed with [ADR-027 §5](../adr/027-tenant-api-caller-identity.en.md). It is now a container in the tenant-api pod (the tenant-api chart's `recipePreview`, on by default): the portal calls `POST /api/v1/tenants/{id}/recipe-preview`, and tenant-api authorizes the caller and forwards over a Unix socket inside the pod. The standalone `helm/recipe-preview` chart is gone. The image is built with `tools/v*`; the next tools release ships the first one, and until then try-local is the only place it runs. This doc focuses on two decisions: **a standalone backend service**, and **how the synthetic input is fed**.
> - **Settled**: the backend's shape (a standalone Python service, try-local first), the API contract, the production guardrails.
> - **First scope**: the threshold recipe (`>` `>=` `<` `<=` `==`) + absence (gap detection — the synthetic series simply doesn't emit the metric).
> - **Deferred**: the remaining recipe types, historical backtest (triggers for each in §9). Production deployment was here too; #1040 landed it.

## 1. The problem

A tenant / domain expert fills in a recipe in the portal form → it's written → git commit, never touching PromQL. **The one step that still takes them out of that screen is "verification"**: after filling it in, they have to go to Grafana's `ALERTS`, or set the recipe to silent mode and watch for a while, to learn whether it fires as intended.

This design brings that verification back into **the same form** (the "preview"): fill it in, click once, and see "fires / doesn't fire" — without leaving the screen.

## 2. Core principle: reuse the existing eval engine, never write a second one

The platform already has a pipeline that compiles a recipe into Prometheus rules and verifies them with `promtool`. The preview **only calls that existing pipeline** — it does not write a second comparison anywhere (frontend or elsewhere).

| Rule class | Authoritative eval engine | Status |
|---|---|---|
| Flat threshold | `backtest_threshold.py` | Built; this change adds "surface recipes explicitly, no longer silently skip them" |
| Custom-alert recipe | compiler `da-guard compile-custom-alerts` (`compile_custom_alerts.py` wraps it) + `promtool` | Engine + test fixtures built; this design wires it into a preview |

**Why not take a shortcut?** threshold looks like "just `value {op} threshold`", which tempts a quick JavaScript compare in the frontend — but the compiler's real semantics also include these four things:

- the threshold fallback when versions don't match (use the exact version, fall back to the default if absent);
- maintenance suppression;
- the `==` "any replica matches" rule;
- the runbook/owner label join (`group_left`).

A second copy in the frontend will get these wrong, and **a wrong preview is worse than no preview** (it gives false confidence). So even the simplest threshold goes through the real compiler + `promtool`. (This "one authoritative engine per rule class" principle comes from past cross-language rewrites that drifted.)

## 3. Preview backend: a standalone Python service (try-local first)

**Decision**: the preview backend is a **standalone Python service** bundling the compiler + `promtool`, landing first in try-local (the local docker-compose trial stack). Production deployment was deferred at first; it has since landed with #1040, as a container in the tenant-api pod (see the header above).

Why a standalone service rather than folding it into the existing tenant-api:

| Option | Upside | Cost |
|---|---|---|
| **A. Standalone Python service (chosen)** | Also Python, so it can **call the compiler directly** (see 5.3), zero cross-language rewrite; `promtool` need not go into the production core image; if an eval hangs, the impact is contained in this one service | Originally: its own nginx route + auth, and production a new deployment → so it shipped try-local first. Now: no route or auth of its own — it is a container in the tenant-api pod, called by tenant-api over a pod-local Unix socket after authorization (#1040) |
| B. Extend the existing tenant-api (Go calling out to a subprocess) | Reuses tenant-api's existing route + auth; production in one shot | Image grows; couples "eval" into the "write" critical path; repeatedly forking a subprocess inside a long-running service risks concurrency issues |

Why A, in one line: the platform consistently keeps production lean and contains failure impact, and the preview's near-term users are in the local trial stage — no reason to couple eval into the production write path for that. (Full A/B comparison is in the [#657](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/657) thread.)

## 4. API contract

The portal calls tenant-api's endpoint ([ADR-027 §5](../adr/027-tenant-api-caller-identity.en.md)); the tenant is in the path:

```http
POST /api/v1/tenants/{id}/recipe-preview
```

**Request**

```json
{
  "recipe":   { "...": "ADR-024 recipe object (same as the portal form emits)" },
  "scenario": { "value": 1500 }
}
```

Once it has authorized the caller, tenant-api hands `{recipe, tenant, scenario, deadline_ms}` to the preview service over a pod-internal Unix socket (`POST /v1/preview`; `deadline_ms` is what is left of the request's time).

- The first version's `scenario` is a single test value (threshold types need no time series).
- The contract fields are forward-compatible: **later**, when time-dependent types arrive, `scenario` can grow into a "period / trend" description, or even a **per-dimension array** (e.g. one value per PVC, `[{pvc, value}, …]`, to demo multi-replica cases like "a big disk masking a small full one") — all of that is future, not the first version.

**Response** (state only — it does not say "who gets paged")

```json
{
  "alertname": "Custom_threshold__order_queue_depth__gt__w5m__for1m",
  "supported": true,
  "states": [
    { "severity": "warning", "mode": "page", "state": "firing", "reason": "value 1500 > threshold 1000" }
  ],
  "warnings": []
}
```

- **Three mutually-exclusive outcomes**: `supported: false` (recipe type not yet supported — no compile attempted); `state: error` (a supported type that failed to compile/eval or timed out); `state: firing | inactive` (a normal eval result).
- `for:` (the recipe's "must hold for N minutes to fire") is shown as explanatory text, not a live "pending" state. Maintenance suppression and multi-replica cases are future extensions.
- **It does not say "who gets paged"** — notification routing belongs to another component; the first version makes no promise there.

### 4.1 Auth and tenant isolation

Authorization is tenant-api's: the route's read check (on the path's tenant, organization scope included) must pass before the preview service is asked, else 403 — otherwise "preview your own recipe" degrades into a cross-tenant query surface. The preview service runs in tenant-api's pod and serves only on a Unix socket in a shared volume (it answers only a process of its own uid); it **reads no identity and no longer checks access itself** ([ADR-027 §5](../adr/027-tenant-api-caller-identity.en.md)). try-local runs the same topology, with the identity injected by tenant-api's dev bypass ([ADR-022](../adr/022-dev-auth-bypass-four-layer-containment.en.md)). `recipe` / `scenario` are user input: the service validates the shape first (or catches the compiler's config error) and **only compiles after it validates** (see 5.2): a body of the wrong type (`recipe` / `scenario` not an object) returns 400; missing fields or a failed compile return `state: error`.

## 5. How the backend computes the state

In three steps: **① turn the test scenario into input `promtool` understands, ② use `promtool` to decide firing, ③ get the rule the compiler produced.**

### 5.1 Synthetic input: feed "the exact set of series the rule compares", not one number

A Prometheus rule compares "series" (labelled time series), not a single number. So the preview feeds not one value but the set of series the rule actually uses at eval time. For threshold (verified against `tests/dx/fixtures/custom_alerts_promtool/threshold.yaml`), the minimal firing set is 3 series (the number after `@` below means "held at this value for the whole window"):

| series | content | source |
|---|---|---|
| observed metric `@` test value | the user's test value | `scenario.value` |
| `user_threshold @ threshold` (with the recipe id + severity + name + mode) | the threshold + labels the rule compares against | the id comes straight from the compiler (see 5.3), not re-derived |
| `tenant_metadata_info @ 1` | for the alert's runbook/owner annotations to query (the rule does not join it, #3483) | a constant |

> The preview's synthetic input **always supplies** `tenant_metadata_info`, so the preview shows the full alert with runbook/owner. (In the real environment, if a tenant lacks it the alert still fires, those annotations are just empty — handled at runtime, unrelated to preview.)

**The key dividing line — only the series' *shape* depends on the recipe type**:

- **threshold types**: a **flat constant series** (the value held steady). This is exactly why threshold previews are cheap: a single fixed value suffices, no slope or trend needed.
- **absence**: gap-shaped — the synthetic series simply **doesn't emit the metric** (the rule's `count_over_time(metric[window])` finds no samples → `unless` fires), so it previews as cheaply as threshold → **supported** (eval clears window + `for:`).
- **rate / ratio / gauge_ratio / change / forecast / p99_latency / slo_burn_rate**: need a type-specific shape (rate needs a slope, ratio and gauge_ratio a numerator + denominator, change the value `window` ago, forecast a trend) → deferred.

> The preview answers "would it fire at this value/scenario", not "is the rule itself correct" (the latter is guaranteed by existing CI tests). So a single test value is enough for threshold types; multi-series cases (replicas, trends) wait for the future.

> **Scope of the verdict (surfaced to the user)**: because the fed series is synthetic and flat, the preview answers "**would this recipe's threshold logic cross at this test value**", **not** "would an alert actually fire in your environment" — it does not model real-data trends/noise, the `for:` timer over time, or Alertmanager silencing/routing. The would-fire panel states this boundary via a persistent note, so "the logic would fire" isn't read as "my alert will page".

### 5.2 Eval mechanism: a proof-by-contradiction that makes `promtool` tell you

`promtool test rules` is an **assert** tool — you give it "which alerts you expect to fire" and it checks; but it won't volunteer "who fired", and the preview is exactly what doesn't know the answer. So we use it in reverse: the same synthetic input is written as **two test groups that assert opposite answers**, and we see which one does not hold.

- `fires` group: asserts the alert **does** fire (`ALERTS{alertname=…, alertstate="firing"}` exists).
- `quiet` group: asserts it does **not** fire, and also asserts that a recording rule the service adds to the rule file (`da_preview_loaded`) exists — proof the rule file was loaded and evaluated.

The result is always read from `promtool test rules --junit`'s report (one testcase per group), never from console text ([#3611](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3611)):

| `fires` group | `quiet` group | verdict |
|---|---|---|
| holds | does not hold | `firing` |
| does not hold | holds | `inactive` |
| anything else (both fail, both hold, an `<error>` in the report, the wrong groups, an exit status that disagrees, no report) | | `error` (**must never be read as fired or not fired**) |

Why two groups: `promtool` records **any** error inside a group — input series it cannot read, a rule that fails to load, a rule that errors when evaluated — as the very same `<failure>` an assertion that does not hold gets. With a single group, "did not run" reads as "fired". With two opposite groups, a real evaluation fails exactly one; one that could not evaluate fails both. A rule file promtool did not load is no error to it (it simply has no rules to run); the `quiet` group's load proof catches that.

Three details that must be followed (skip them and the answer is wrong):

1. **The eval time must be greater than the recipe's `for:` window.** Before `for:` is satisfied an alert is *pending* (not yet firing), and both groups look only at `alertstate="firing"` → too early an eval time reads as `inactive` (even though the value already crossed the threshold). So the synthetic test's eval time must be **strictly greater than `for:`** (e.g. `for: 30m` → eval at 35m), and the series must be long enough to span `for:`.
2. **The test value must be a finite JSON number.** A string (even `"1500"`), a boolean, `NaN` or `Infinity` is `error` before `promtool` runs; the value is written in the same normalized form as the threshold. `promtool`'s series grammar is not Python's `float()`: `"1500\n"` reads as a single sample that is stale by eval time, which would be a false `inactive`.
3. **The groups' names and the verdict table are one definition** (`_recipe_preview._FIRES` / `_QUIET` / `_VERDICT`), and the rule file name is written once, so the side that writes the test and the side that reads the report cannot disagree.

To make sure a compile failure is never mislabeled as "fired", gate in three layers: ① a recipe the exporter rejects (no threshold row served) → `error`, with the exporter's reason; ② the compiled rules first pass `promtool check rules` (its exit status) → failure is `error`; ③ only after that do we run the two opposite groups above.

> Verified locally (promtool 3.15.1): value 1500 > threshold 1000 → `fires` holds, `quiet` does not; value 500 → the reverse; an input it cannot read or a rule that errors when evaluated → both fail. The whole thing uses existing tools — no separate Prometheus instance needed.

### 5.3 Single-recipe compilation + reusing the compiler directly

The service writes the form's single recipe into a temporary one-tenant conf.d and hands it to the same da-guard a deploy uses: `served-values` gives the exporter's verdict and the `user_threshold` row it would serve (labels, severity, value), `compile-custom-alerts` gives the rules and the recipe id ([#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229)). The service image therefore ships da-guard. The synthetic threshold series is the row the exporter serves and `for:` comes from the compiled rule — nothing is re-derived with a regex or in Python, so a recipe the exporter rejects is never previewed as firing. A single recipe compiled on its own is exactly "here's what your recipe would look like", which is what the preview wants.

## 6. Production guardrails

Each `promtool` eval forks an ~1s subprocess; the preview service forks one per request, so it needs:

1. **A concurrency cap** — limit simultaneous forks; queue when full, and return 503 once the queue wait (`PREVIEW_QUEUE_TIMEOUT`) runs out.
2. **A per-request timeout** — kill `promtool` on timeout, return `error`.
3. **Rate limiting** — per tenant, so it can't be used as an attack surface.
4. **Interaction design** — because of the ~1s latency, no live spamming; a manual "Run preview" button + loading state.
5. **A pinned `promtool` version** — the returncode / output format above is a version-bound contract (ci.yml's `Preview would-fire e2e` step re-verifies the markers against whatever version is pinned); the service image pins the version and logs it at startup.

## 7. Honestly mark types that aren't supported yet

The first version supports threshold and absence types. Other types **must not be silent** — for an unsupported type, the portal must clearly show "preview for this type is coming soon" rather than pretend it works or leave a blank.

The reason: if a user can **save** a ratio recipe but **can't see** a preview, they'll assume "saved means correct" — which is false confidence. So "closing the loop" is declared **per type**; supporting threshold does not let us claim the whole thing is done.

The mechanism: the service hardcodes the supported set (`SUPPORTED_RECIPES_MVP` in `scripts/tools/dx/_recipe_preview.py`); anything not in it returns `supported: false` + a note and **does not attempt a compile** — so an unsupported type can never be mislabeled `firing` or `error`.

## 8. Phased delivery

| Phase | Scope | Status |
|---|---|---|
| **Design (this doc)** | Backend shape + contract + guardrails + synthetic-input design; flat tool gets a recipe notice | ✅ |
| **First implementation** | threshold types: standalone Python service (try-local) + synthetic-series generator + portal form rendering + per-type release | ✅ |
| **absence type** | gap-shaped: the synthetic series omits the metric (as cheap as threshold) | ✅ |
| **Remaining types** | recipes outside `SUPPORTED_RECIPES_MVP`: type-specific series generator + scenario model + opened per type | Deferred (see §9) |

## 9. Deferred items (each with a concrete trigger — not a vague TODO)

| Deferred item | Trigger |
|---|---|
| Remaining recipe types | Domain experts / tenants actually need previews for these types |
| Historical backtest ("how many times did my real data fire in the past 24h") | The recipe's recording rule lands; `for:` semantics ready |
| Rule-pack impact-matrix CI (assess fleet-wide impact before changing a rule-pack) | A rule-pack change causes an unexpected fleet-wide alert shift, or a pre-merge impact assessment is needed. Note: the preview uses synthetic input and does **not** need this one's snapshot data |
| "Who gets paged" attribution | A consumer genuinely needs it (belongs to the notification-routing component) |
| Operator migration backtest | When the operator is un-deferred |

## 10. Why this is safe

The preview only evaluates the user's **own** recipe + **synthetic** input, so: **no other tenant's data, no historical pull, no hitting production Prometheus**. Its users are the domain expert (writing a recipe) and the tenant (their own recipe); the cross-tenant guard is in 4.1.

## Related docs

- [ADR-024: version-aware thresholds + custom alerts](../adr/024-version-aware-threshold-via-dimensional-label.en.md) — the recipe engine itself; this design is its "confirm as you write" last mile.
- [ADR-024 §5](../adr/024-version-aware-threshold-via-dimensional-label.en.md) — the decision to keep `promtool` out of the production core image, also a reason the preview is a standalone service.
- [Runtime Canary Design](./runtime-canary.en.md) — likewise a "design-ready, deployment-deferred" sibling design.
- `scripts/tools/ops/backtest_threshold.py` — the flat-threshold eval engine; this change adds the explicit notice when it meets a recipe.
