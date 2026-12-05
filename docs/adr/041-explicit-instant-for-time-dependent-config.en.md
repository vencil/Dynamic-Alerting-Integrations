---
title: "ADR-041: Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock"
tags: [adr, architecture, exporter, testing, ci]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-041: Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock

> **Language / 語言：** [中文](./041-explicit-instant-for-time-dependent-config.md) | **English (Current)**

## Status

✅ **Accepted** (2026-12-05). When this was written, none of the API change, the lint rule or the clock-shift test below had landed: today's `pkg/config` still has loaders that take no instant, and still falls back to the wall clock when the instant is the zero value. Order of landing: the API change and the lint land together; the clock-shift test follows; the existing go/ast guard is deleted only after the clock-shift test first passes. Until they land, this ADR is what decides how new code is written.

## Decision

**In threshold-exporter's config library (`pkg/config`), every function whose result depends on "what time it is now" takes the instant from its caller; the library itself reads no wall clock and panics when given none (the zero value). The wall clock is read once, at the composition root. In addition, a weekly CI job pushes Go's `time.Now()` into the future and runs every Go test, to find the tests that still read the wall clock.**

Terms used here:

- **Configuration decided by an instant**: a threshold value with `expires:` in the config; past that instant it counts as not written and the next layer down applies. This is decided when the config tree is merged (at load), so one tree loaded at different instants can give different configs. Schedule windows, by contrast, are judged at read time from the instant passed in; the read functions (`ResolveAt`) already require one.
- **Composition root**: the entry point where a program assembles its dependencies — `cmd/*/main.go`, each subcommand's entry, the exporter's `ConfigManager`, tenant-api's request entry. Only there is it known which instant this run stands for.
- **Time bomb**: a test that compares the result at a fixed instant but loads the config at the wall clock. While real time has not reached some `expires:` in the fixture the two sides agree; once it has, they never agree again, and the test is red on every run from that day on, whatever changed that day.

Concretely, six things.

1. **The API requires the instant.** `pkg/config` keeps only the loaders that take an instant: `LoadDirAt`, `LoadDirReportAt`, `LoadDirReportWrittenAt`, `LoadDirFromScanAt`; `LoadDir`, `LoadDirReport`, `LoadDirReportWritten` and `LoadDirFromScan`, which take none, are deleted. `LoadDirReport` had no counterpart taking an instant; the new `LoadDirReportAt` replaces it. With the old names gone every old call site fails to compile, so the compiler lists the migration one site at a time instead of relying on anyone remembering. The merge entry points (the whole-tree build, single-file mode, the per-tenant merge, the exporter's full merge on reload) call one shared check when the instant is the zero value and panic saying "the caller gave no instant", instead of falling back to `time.Now()`. The per-tenant merge currently has three exported wrappers that all end up calling it with the zero value (tenant-api uses them to read and write a tenant); their signatures gain an instant parameter with no zero-value fallback, and tenant-api takes one instant at the request entry and passes it in.
2. **`pkg/config` may not read the wall clock, enforced by lint.** threshold-exporter's golangci-lint config adds forbidigo (a linter that forbids calls to named identifiers) with `analyze-types` (type-resolved matching, so an aliased `import t "time"` is still caught), forbidding `time.Now`, `time.Since` and `time.Until` in every file under `pkg/config`, tests included. A test fails when a `nolint:forbidigo` comment appears in `pkg/config`, so the rule cannot be commented away. The places where the directory scan reads the wall clock today (the scan-duration and scan-completed metrics, and the mtime check that "re-reads a file changed within the last few seconds"; mtime is the last-modified time the file system records) take a clock injected through the scan options; the places in `pkg/config` tests that read the clock directly use the injected clock or a fixed instant.
3. **The wall clock is read only at the composition root, and only once per run.** Each subcommand of da-guard (the command-line tool that reads a whole config tree and reports problems and the values actually served, sharing `pkg/config` with the exporter) takes one instant at its entry, and the load and every later judgement use it. The `severity-dedup` subcommand loads with `LoadDirFromScan`, which takes no instant, today; it moves to `LoadDirFromScanAt`. Today `compile-custom-alerts` loads with the zero value (the library reading the clock itself) and then reads the clock again when judging whether `/metrics` can be gathered — two different instants, against this rule. It is fixed together with item 1, with a test.
4. **The exporter's `ConfigManager` keeps a wall clock by default.** The signatures of `NewConfigManager*` do not change; construction installs the real clock, and tests swap in a fake one with `SetClock`. The manager is itself a composition root: on reload it reads its clock and hands the instant to the library. This means a `package main` test can still build a manager without swapping the clock and load at the wall clock; item 5 catches that kind of time bomb. **Trigger for requiring the clock at construction instead: item 5 catches a time bomb in `package main`.**
5. **A weekly clock-shift behaviour test.** A new CI workflow copies Go's GOROOT (the Go toolchain's install directory; the standard library's source lives there and is compiled into the tests from there), adds `sec += <shift in seconds>` in `Now()` in `src/time/time.go`, on the line after `sec, nsec, mono := runtimeNow()`, and runs the tests with `GOTOOLCHAIN=local GOROOT=<copy>`.
   - Two cells in the matrix: 398 days ahead (a little over a year, crossing year, month and weekday boundaries; Debian's reproducible-builds tests on amd64 and arm64 put the two builds' clocks 398 days apart) and the fixed date 2080-06-01. Existing test fixtures that write an `expires:` in 2098 or 2099 have not expired in the 2080 cell, so they do not go red and need no change first.
   - The scope is every Go module in the repository, listed from the `go.mod` files, not by hand; `go test -timeout 60m` (da-guard's single package measured 275 to 506 seconds locally, the latter under the clock shift, already close to `go test`'s default 10 minutes, so the timeout is raised to 60 minutes; the time on a CI runner was not measured).
   - The script that rewrites `time.go` lives in the repository and has its own test: when the line to insert after cannot be found (a Go upgrade rewrote `Now()`) it fails, instead of silently running every test on an unshifted clock. Before the tests, the workflow runs a small program asserting that `time.Now()` does land on the expected shifted date.
   - Only the wall-clock seconds are shifted; `mono` (the monotonic clock reading) is untouched. So `time.Since` whose two ends both come from `time.Now()`, and timers and timeouts (which run on the monotonic clock), still measure real elapsed time; where one end does not, that no longer holds — for example the directory scan measures with `time.Since` how long ago a file's mtime was, the mtime is not shifted, and the result is larger by the whole shift (see "Consequences and known limitations").
6. **The existing go/ast guard is retired only after item 5 first passes.** threshold-exporter has a test that looks for time bombs by syntax shape (`loaddir_wallclock_guard_test.go`), over tests outside `pkg/config`: a function that names a fixed instant and also calls a loader without an instant, or builds a manager without swapping its clock. Once item 1 lands the first half disappears by itself; the second half (a wall-clock manager) is beyond item 2's lint, so the guard is deleted only when the clock-shift test can replace it and has passed once.

Not covered by these rules:

- **The zero-value sentinel for "no instant decided yet".** At resolve time a zero value means "this config has no decided instant; use the instant passed to the read". It reads no clock and is not a zero-value fallback to the clock, so it stays; if the lint or a new rule calls for it, it can be renamed to keep it distinct from "no instant given".
- **Timestamps unrelated to `expires:`.** For example `da-parser` records when it parsed (`ParsedAt`) in its output, which takes part in no config decision.

### Example: what a time bomb looks like

A tree of two files: tenant `db-x` writes 10 for `mysql_replication_lag`, until 2027-01-01; the root default is 30:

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

Loading with `LoadDirAt` at different instants, then reading `db-x`'s `mysql_replication_lag` with `ResolveAt` at some instant (measured on head on 2026-12-05 with a throwaway test):

| Load instant | Read instant | Value | `ValidAt(read instant)` |
|---|---|---|---|
| 2026-12-31 | 2026-12-31 | 10 | true |
| 2026-12-31 | 2027-01-02 | 10 | false |
| 2027-01-02 | 2027-01-02 | 30 | true |

The second row shows that `expires:` is decided at load: reading later does not change the value, and `ValidAt` tells the reader that this config no longer stands for that instant and must be loaded again (which is what the exporter does). So a test that compares "the value is 10" at the fixed instant 2026-12-31 but loads at the wall clock gets 30 once the real date passes 2027-01-01, and is red on every run from then on.

After this decision a test can only be written like this, and a zero instant panics at run time:

```go
cfg, _, err := config.LoadDirAt(dir, nil, fixedNow) // LoadDir without an instant no longer exists
```

### Example: the clock-shift probe

After adding the line `sec += 398 * 86400` to `Now()` in the GOROOT copy, a small program that only prints `time.Now().UTC()`, run with that GOROOT (measured on 2026-12-05):

```text
$ date -u +%FT%TZ
2026-12-05T13:14:48Z
$ GOTOOLCHAIN=local GOROOT=<copy> <copy>/bin/go run .
2028-01-07T13:14:49Z
```

## Consequences and known limitations

- **A breaking change for callers of `pkg/config`.** The loaders without an instant are gone, and the per-tenant merge wrappers gain an instant parameter. The callers in this repository (da-guard, the exporter, tenant-api) change with it; code outside the repository that imports `pkg/config` directly has to follow.
- **The lint covers `pkg/config` only.** Code and tests outside the library (`package main`, da-guard, tenant-api) can still read the wall clock: composition roots have to. Time bombs there are caught by the clock-shift test, and until it first passes, partly blocked by the go/ast guard.
- **The clock-shift test finds bombs after the fact; it does not block them.** It runs weekly, not on PRs. The 398-day cell catches bombs that go off within 398 days — about a year before they actually do; the 2080 cell catches those that go off before 2080. So a bomb that goes off before 2080 is reported within a week of being merged into main at the latest; only one that expires within that week can turn CI red first, and one that expires after 2080 is not caught.
- **The shift tops out around 2083.** Go's built-in `httptest` test certificate expires on 2084-01-29; shifting past it fails every TLS test. Further out, by 2157 the wall-clock seconds no longer fit in the field that also holds the monotonic reading, and `time.Now()` drops the monotonic reading.
- **File mtimes cannot be tested.** The kernel writes mtimes in real time, more than a year away from the shifted `time.Now()`, so the directory scan's "re-read a file changed within the last few seconds" branch is never reached. Only unit tests with an injected clock cover it.
- **Only Go is shifted.** Tools and tests written in Python, and the Prometheus rule tests, are not affected by the shift and are out of scope.
- **`ConfigManager`'s default wall clock is left on purpose.** It lets `package main` tests still load at the wall clock; the trigger is in item 4 of the decision.

## Alternatives considered

- **A dedicated instant type instead of `time.Time`.** For example `type Instant struct{ t time.Time }`, produced only by a constructor, so the zero value cannot be passed. It blocks the zero value at compile time, earlier than a panic; the cost is converting between `time.Time` and the new type in the library and at every caller, while `time.Time{}` is already one of the few spellings in the code that is unmistakable, and a panic plus the lint catch it on the first run.
- **Keep the API, add only a lint.** Keep the loaders without an instant and forbid calling them in tests by lint. A lint's scope is written down by path or by rule, and a new caller outside it (another module, another wrapper) slips through; deleting the functions makes every caller fail to compile, leaving no scope to slip through.
- **libfaketime.** It intercepts libc's time functions with `LD_PRELOAD`. Go on Linux does not go through libc for the time (the runtime calls `clock_gettime` through the vDSO directly; the vDSO is a small piece of code the kernel maps into every process so that reading the time needs no system call), so it has no effect on Go.
- **Changing the CI runner's system time.** It needs root and affects the whole machine: TLS certificate validation, caches, git and GitHub's tokens all depend on a correct clock and break part-way through; nor can two shifts run in parallel on one machine.
- **A Linux time namespace.** It can offset only `CLOCK_MONOTONIC` and `CLOCK_BOOTTIME`, not `CLOCK_REALTIME`, which is what the wall-clock half of `time.Now()` reads.
- **`testing/synctest`.** It swaps the clock only inside tests wrapped in `synctest.Test`, starting at 2000-01-01; finding the existing time bombs would mean first rewriting every test into it, when what we are looking for is precisely "which test did not think about time".
- **Forbidding future dates in fixtures.** The bomb is not the date itself but loading and comparing at different instants; a test that loads at a fixed instant can write 2099 perfectly correctly, and testing the behaviour of an `expires:` that has not passed needs a future date anyway.
- **Keeping the go/ast guard as the long-term approach.** It guesses by syntax shape that "this function has a fixed instant and loads at the wall clock", and cannot see helpers more than one level deep, an instant computed elsewhere, a manager read through `GetConfig()` and then compared, or `pkg/config`'s own tests. The judgement belongs in the types and at run time, not in guesses over syntax.

## Implementation

- Loaders: `components/threshold-exporter/app/pkg/config/loaddir.go`; the zero-value-to-clock fallbacks: `expiry.go`, `merge_tenant.go` and `flat_build.go` in the same directory; the directory scan's clock reads: `tree_scan.go`.
- Lint config: `components/threshold-exporter/app/.golangci.yml` (forbidigo written as in `components/tenant-api/.golangci.yml`).
- Composition roots: `components/threshold-exporter/app/config.go` (`ConfigManager`), `components/threshold-exporter/app/cmd/*/`.
- The guard to retire: `components/threshold-exporter/app/loaddir_wallclock_guard_test.go`.

## Related

- [#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)
