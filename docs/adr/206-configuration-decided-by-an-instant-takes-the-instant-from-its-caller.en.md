---
title: "ADR-206: Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock"
tags: [adr, architecture, exporter, testing, ci]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-206: Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock

> **Language / 語言：** [中文](./206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md) | **English (Current)**

## Status

**Accepted** (2026-12-05)

## Decision in brief

threshold-exporter's config library `pkg/config` reads no wall clock. Whoever loads a config must give the instant to load it at; giving none (the zero value) panics. The wall clock is read only at a program's entry. Tests that still read the wall clock are found by a weekly CI job, which moves Go's `time.Now()` into the future and runs every Go test.

## Background

A threshold value in the config may carry `expires:`. Past that instant it counts as not written and the next layer down applies; when no layer below has a value, the expired value goes on being served. This is decided at load, when the config tree is merged, so one tree loaded at different instants can give different configs.

A library that read the wall clock itself would cause two problems:

- **One run would use two instants.** The load reads the clock, a later judgement reads it again, and when an `expires:` falls in between the two steps contradict each other.
- **Tests would hold time bombs.** The test compares the result at a fixed instant but loads the config at the wall clock. While the real date has not reached some `expires:` in the fixture, the two sides agree; once it has, the test is red on every run, whatever changed that day.

## Decision

1. **Every load and merge entry requires an instant.** There is no version without one, so a caller that forgets it does not compile; a zero value (what an entry that takes the instant in an input struct, such as `BuildFlatConfig`, gets when it is left out) panics with a message saying to take the instant at the entry point, and never falls back to `time.Now()`. When the directory walk needs a clock (to judge whether a file has just changed, to measure how long the walk took), the caller passes it in the scan options. How each entry takes its instant is listed in [test-map.md](../internal/test-map.md) under 〈依時點決定的設定：入口與時點〉 (in Chinese).
2. **Lint forbids `pkg/config` to read the wall clock.** golangci-lint's forbidigo (a linter that forbids calls to given names) stops `time.Now`, `time.Since` and `time.Until`, in test files too; it matches by type, so an alias for `time` is still caught. A test also refuses `nolint` comments that would get around it.
3. **The wall clock is read only at the composition root.** The composition root is where a program assembles its dependencies, and the only place that knows which instant this run stands for:
   - `da-guard` (the command-line tool that reads a whole config tree and reports problems and the values actually served) takes one instant at each subcommand's entry (a subcommand with `--at` can be given another), and the load and the later judgements use it.
   - The exporter's `ConfigManager` reads its own clock on every reload. The default is the real clock; tests swap in a fake one at construction or right after.
   - tenant-api takes one instant per request when it writes or reads a single tenant's config. The tenant list is served from a cached snapshot, which takes one instant when it is rebuilt; its `log-projection` subcommand takes one per load.
4. **A clock-shift test runs weekly.** CI copies the Go toolchain, moves the copy's `time.Now()` forward, and runs the tests of every Go module in the repo with it. There are two cells: 398 days ahead (a little over a year, crossing year, month and weekday boundaries) and the fixed date 2080-06-01. If the copy cannot be rewritten, or the tests would not run with the copy, the job fails; it never runs everything on an unshifted clock and reports green.

Not bound by this decision:

- **Settings judged at read time.** Schedule windows, and the `expires` of `_silent_mode` and `_state_maintenance`, are judged by the instant passed to the read, whatever the load instant was. The read functions require an instant too, but do not check for the zero value.
- **Timestamps that do not affect the resulting config**, such as the reload-duration metric, or the parse time in `da-parser`'s output.

### Example: what a time bomb looks like

The config tree has two files. Tenant `db-x` writes 10 for `mysql_replication_lag`, until 2027-01-01; the root default is 30:

```yaml {.confd}
# conf.d/_defaults.yaml
defaults:
  mysql_replication_lag: 30
```

```yaml {.confd}
# conf.d/db-x.yaml
tenants:
  db-x:
    mysql_replication_lag:
      default: "10"
      expires: "2027-01-01T00:00:00Z"
```

Load at some instant with `LoadDirAt`, then read `db-x`'s `mysql_replication_lag` at some instant with `ResolveAt`:

| Loaded at | Read at | Value | `ValidAt(read instant)` |
|---|---|---|---|
| 2026-12-31 | 2026-12-31 | 10 | true |
| 2026-12-31 | 2027-01-02 | 10 | false |
| 2027-01-02 | 2027-01-02 | 30 | true |

The second row shows that `expires:` is decided at load: when the expiry passes after the load, the value does not change; `ValidAt` tells the reader that this config no longer stands for that instant and has to be loaded again (which is what the exporter does).

So a test that compares "the value is 10" at the fixed instant 2026-12-31 but loads at the wall clock starts going red once the real date passes 2027-01-01. Loading and comparing at the same fixed instant avoids it:

```go
cfg, _, err := config.LoadDirAt(dir, nil, fixedNow) // there is no LoadDir without an instant
```

## Consequences and known limitations

- **Every caller has to decide on an instant.** That includes any program outside the repo that imports `pkg/config` directly.
- **The lint covers only `pkg/config`.** Code and tests in other packages can still read the wall clock, because a composition root has to; time bombs there are left to the clock-shift test.
- **A `ConfigManager` whose clock is not swapped uses the real one.** So a test of the exporter's main program can still load at the wall clock. If the clock-shift test catches a time bomb there, the clock becomes mandatory at construction.
- **The clock-shift test catches things after the fact, and looks at two instants only.** It does not run on PRs, and it only catches a bomb whose load result, at one of those two instants, already differs from the value the test compares with. For a value with a single `expires:` the result does not change back after the expiry, so one that expires before 2080-06-01 is reported by the next weekly run, and one that expires later is reported by the 398-day cell about a year before it expires.
- **A window between two expiries is not always caught.** When several layers each have an `expires:`, the result can change and then change back. For example the tenant's 10 expires on 2027-01-02, the 30 from its profile (a shared set of thresholds that ranks after the tenant's own values) expires on 2027-01-04, and the root default is 10: a test that loads at the wall clock is red only between those two days, while a load in 2028 or in 2080 gives 10. The 398-day cell moves forward one week every week, so a window is sure to be sampled only if it ends after the shifted instant of the next weekly run and is at least a week wide.
- **The shift stops at 2083-12-31.** The test certificate built into Go's `httptest` expires on 2084-01-29; shifting further fails every TLS test, which says nothing about this repo's code, so the tool refuses a later target. Bombs that expire after the ceiling are not caught.
- **Only Go's `time.Now()` is shifted.** File modification times written by the kernel, and timestamps produced by git, helm and Python, stay real. Under the shift a file just written therefore looks long unchanged; the behaviour "a file that has just changed is read again" is covered by unit tests with an injected clock instead.

## Alternatives considered

- **A dedicated instant type in place of `time.Time`.** For example `type Instant struct{ t time.Time }`. It does not keep the zero value out: `var x Instant` can still be written, so a runtime check is still needed; what it adds is a type conversion in the library and in every caller.
- **Leave the API alone and forbid, by lint only, calls to loaders that take no instant.** A lint's scope is written down, so a new caller (another module, another wrapper) outside it slips through; with no such function, every caller fails to compile.
- **A guard that looks for time bombs by syntax shape.** It would scan test sources for "one function names a fixed instant and also loads at the wall clock". It can block on a PR, whatever day the expiry falls on; but it cannot see helpers across functions or an instant computed elsewhere, and is only guessing from syntax. The price of not having it is that no check is sure to stop the two kinds of bomb above, the window and the one past the ceiling.
- **libfaketime.** It intercepts libc's time functions; Go on Linux does not go through libc for the time, so it has no effect.
- **Changing the CI machine's system time.** It needs root and affects the whole machine: TLS certificate checks, caches, git and GitHub's tokens all depend on the right time.
- **Linux time namespaces.** They can shift only the monotonic clock and the boot-time clock, not the wall clock that `time.Now()` reads.
- **`testing/synctest`.** It swaps the clock only inside tests wrapped in `synctest.Test`, so every test would first have to be rewritten into it, while what we are looking for is precisely "which test did not think about time".
- **Forbidding future dates in fixtures.** The bomb is not the date itself but loading and comparing at different instants; testing behaviour before an expiry needs a future date anyway.

## Where it is implemented

- Zero-value check: `components/threshold-exporter/app/pkg/config/expiry.go`; the test that a zero value panics is `must_at_test.go` in the same directory
- Lint: `components/threshold-exporter/app/.golangci.yml`; the test that refuses workarounds is `pkg/config/no_clock_nolint_test.go`
- Clock-shift test: `.github/workflows/weekly-clock-shift.yaml`, `scripts/ops/go_clock_shift.py`

## Related

- [test-map.md](../internal/test-map.md) (in Chinese): how each entry takes its instant, and how tests fix it
- [#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)
