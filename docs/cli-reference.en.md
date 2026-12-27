---
title: "da-tools CLI Reference"
tags: [cli, reference, da-tools, tools]
audience: [platform-engineer, sre, devops, tenant]
version: v2.9.0
lang: en
---

# da-tools CLI Reference

> **Language / 語言：** **English (Current)** | [中文](./cli-reference.md)
>
> **Audience**: Platform Engineers, SREs, DevOps, Tenants
> **Container Image**: `ghcr.io/vencil/da-tools:v0.0.0-dev`
> **Version**: (synced with platform version)

da-tools is a portable CLI container that bundles validation, migration, configuration, and operational tools for the Dynamic Alerting platform. This document is a complete reference for all subcommands.

---

## Quick jump by your role

**You don't need to read it end to end**: start with the commands your role uses most. The rest are listed by stage in the [Command Reference](#command-reference).

<!-- DATOOLS_CORE_START -->
| Your role | Commands you use most |
|---|---|
| **Tenant** | [`validate-config`](#validate-config) · [`check-alert`](#check-alert) · [`explain-route`](#explain-route) · [`baseline`](#baseline) · [`backtest`](#backtest) · [`alert-quality`](#alert-quality) |
| **Platform** | [`init`](#init) · [`onboard`](#onboard) · [`scaffold`](#scaffold) · [`validate-config`](#validate-config) · [`guard`](#guard) · [`config-diff`](#config-diff) · [`generate-routes`](#generate-routes) · [`offboard`](#offboard) |
<!-- DATOOLS_CORE_END -->

> Most commands support `--help` and `--json` (for CI gates). See [Command Reference](#command-reference) below for full parameters.

---

## Table of Contents

1. [Quick Start](#quick-start)
2. [Global Options](#global-options)
3. [Command Reference](#command-reference) (grouped by customer-journey stage, in `da-tools --help --all` order)
4. [Environment Variables](#environment-variables)
5. [Docker Quick Reference](#docker-quick-reference)

---

## Quick Start

### Pull the Image

```bash
# Pull from OCI registry (requires CI/CD push)
docker pull ghcr.io/vencil/da-tools:v0.0.0-dev

# Local build (development)
cd components/da-tools/app && ./build.sh v1.11.0
```

### View Help

```bash
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --help
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --version
da-tools <command> --help
```

---

## Docker Usage Pattern

--8<-- "docs/includes/docker-usage-pattern.en.md"

---

## Global Options

All commands support the following global options:

| Option | Description |
|--------|-------------|
| `--help` | Show help message |
| `--version` | Show version information |
| `--prometheus <URL>` | Prometheus Query API endpoint (default: `http://localhost:9090`; can be set with the `PROMETHEUS_URL` env var, except for `operator-check` / `runtime-audit`) |
| `--config-dir <PATH>` | Path to tenant configuration directory (default: `./conf.d`; required by some commands) |

**Flags that take a URL** (`--prometheus`, `--alertmanager`, `--pushgateway`, `--endpoint`, `--opa-url`, `federation-check --edge-urls` and the rest) are all checked by one judgement while the arguments are parsed: the scheme must be `http` or `https`, there must be a host, the port (if any) must be a number, the value may contain no whitespace or control character (nothing is stripped), and its path and query no non-ASCII character that is not percent-encoded. A value that fails (e.g. `pushgateway:9091` with no scheme, `http://[::1`, `http://host:abc`, `ftp://host`, `http://host :80`, `http://host/métrics`, a trailing newline, an empty string) exits `2` with argparse's one line naming the flag, `argument --<flag>: …`, on stderr — before anything is done, and nothing is printed under `--json` ([#3528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3528)). When `--prometheus` is not given, the tool itself reads `$PROMETHEUS_URL` (unset or empty: `http://localhost:9090`; not `operator-check` or `runtime-audit` — for them, no `--prometheus` means Prometheus is not queried and the env is not read), the same run directly or through `da-tools` — `da-tools` no longer fills it in as `--prometheus`. `$PROMETHEUS_URL` is read only on a run that queries Prometheus, and checked by the same judgement where that run starts, before anything is done (refused first, like a bad `--prometheus`, even when the run turns out to send no query); a value that fails is exit `2` (the message names `$PROMETHEUS_URL`), and a path that queries nothing (e.g. the `--dry-run` of `threshold-recommend` / `batch-diagnose` / `cutover`) is not affected.

**Flags are always spelled in full** ([#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)): a prefix of a long flag is no longer taken as that flag — `--red` is not `--redact`, `--output` is not `--output-dir`. A prefix is an unrecognised argument: exit `2`, with argparse's one line naming it on stderr, before anything is done. ⚠️ This is a breaking change: a script or CI job that relied on an abbreviation must spell the flag out.

**Dispatcher-level exit codes (`da-tools` itself)** — a different layer from the per-command exit-code tables below:

| Situation | Exit code | Notes |
|-----------|-----------|-------|
| `--help` / `--version` / no arguments | `0` | Usage and version go to stdout; `2` when stdout cannot take them (`>&-` included), as in the "stdout cannot be written" row below ([#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)) |
| **Unknown subcommand** | `2` | Caller error (since [#1406](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1406); was `1`). All messages go to stderr, stdout is empty |
| **Tool script missing from the image** | `2` | Same; stderr names the missing script and the paths searched |
| The subcommand's own exit code | Passed through unchanged | The tool runs as `__main__` in the same process, no remapping — see each command's exit-code table and the SSOT [`_lib_exitcodes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/_lib_exitcodes.py) |
| The subcommand raises an uncaught exception (traceback) | `2` | Internal error (since [#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090); was the interpreter's default `1`, colliding with "findings"). stderr carries the `Traceback`, and its last line is `ERROR: unexpected internal error (<exception type>): <message>`; stdout the tool wrote before the crash is kept. **Nothing is added to stdout, `--json` or not** (since [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); between [#3094](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3094) and #3558 stdout carried an extra `"reason": "internal_error"` envelope, ⚠️ Breaking) — consumers decide by the exit code, see the next row. Where `config-diff` and `operator-generate` catch the exception themselves, the code is still `2` and stdout is empty. The dispatcher only catches `Exception`: a tool's own `sys.exit(N)` and Ctrl-C still pass through unchanged. `tenant-verify` is `2` too since [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) (its crash used to be `1`) |
| The subcommand exits `2` (caller error) with `--json` | `2` | The cause is on stderr only (the line starting with `ERROR:`); **stdout is empty**; the one exception is a **partial answer** — the run answered some parts and could not answer others (`operator-check` with one check kubectl did not answer, say): the document is printed, naming the parts left unanswered. Each command's exit-code table says which of its `2`s are partial answers. `_lib_exitcodes.Report` enforces it at run time: a document handed back with `2` must name what it left unanswered (`unanswered`), or the run is a crash ([#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617); before it a tool's early exit printed its own schema with the values emptied plus `status` / `reason`, ⚠️ Breaking). Between [#3115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3115) and [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) these paths printed a shared `"status": "caller_error"` envelope (with `reason` / `error`) on stdout; removed since #3558, ⚠️ Breaking. **Consumer contract** (as Terraform's `-json`): exit code first — a document is the run's answer only when the exit code is one the command carries a document with (normally `0` / `1`, plus a partial answer's `2`) **and** stdout parses; `jq '.status // "ok"'` prints nothing on an empty stdout, do not judge success by it |
| The reader closed the pipe (`… \| head -c1`, `… \| true`), stdout cannot be written (full disk, `/dev/full`), or stdout is closed (`>&-`, fd 1 closed during the run) | `2` | A failed write to stdout (mid-run or at the final flush) always ends at `2`, **never `0`**, with one stderr line `ERROR: cannot write to stdout: <reason>` ([#3124](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3124); was the interpreter's own `120`). An fd 0 / 1 / 2 the shell closed before the start is filled with a read-only `/dev/null` as the tool starts ([#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)): `>&-` is then an ordinary failed write, `2` when there is output (it used to be dropped with exit code `0`, ⚠️ exit-code change), `2>&-` no longer puts stderr messages on stdout, and `<&-` reads as empty input, as `< /dev/null` does ([#3602](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3602); a tool reading stdin used to crash under `<&-` with exit code `2` — `guard_defaults_scopes --null -`, for one, now ends at `0` as with empty input, ⚠️ exit-code change). The message `ERROR: stdout was closed before all output was written` is no longer used since #3558; it is always the line above. ⚠️ **A `2` from this row does not mean nothing was done**: a command with side effects (for example `deprecate-rule --execute` rewriting conf.d, `maintenance-scheduler` creating a silence) writes stdout after acting, so when this line appears the side effect may already have happened — check the actual state (the files, Alertmanager's silences) before deciding whether to re-run; a `2` in their own exit-code tables is not always a stop before any write either: `deprecate-rule --execute` failing partway through a rewrite also ends at `2`, with the files already written named on stderr ([#3561](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3561)). **Known limits** ([dev-rules §13](internal/dev-rules.md)): argparse's own `--help` / usage output swallows write errors; the partial write under `PYTHONUNBUFFERED=1` (CPython gh-85393, [#3554](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3554)); a write error the tool swallows itself; a child process writing the stdout it inherited; the stderr line may name the wrong cause (a write hitting ENOSPC / EBADF can read `unexpected internal error (OSError)`: a write of any size in unbuffered mode (`PYTHONUNBUFFERED=1` / `-u`), and in buffered mode a write larger than one buffer (`io.DEFAULT_BUFFER_SIZE`, 8 KiB on Python 3.13, 128 KiB on 3.14)) — the exit code does not change; Go pass-through commands such as `guard` return the child's own exit code |
| stderr cannot be written (its reader closed the pipe, `2>/dev/full`) | the tool's own code; `0` becomes `2` | A failed stderr write loses only that text: the tool keeps running and its stdout is delivered. At the end, a tool's `0` becomes `2` (a message did not arrive, so this "nothing wrong" is not the whole answer); a non-zero code (`1`, `2`, …) is kept as it is ([#3599](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3599); the first stderr write used to take the crash path: the run stopped, stdout was not delivered, always `2` — ⚠️ exit-code change). `2>&-` is not this row (see the row above: stderr is given a writable null device, so writes succeed). ⚠️ The error lines the `da-tools` dispatcher prints itself (unknown command, tool not found) are not covered |
| A declared input that changes after it was judged (the directory or file removed, a selected file under the directory gone — GitOps swapping a mounted `..data`, say) | `2` | One `ERROR:` line on stderr naming the flag and the path (when a later da-guard read saw it, with da-guard's own line); no answer is made from less input than the caller gave, and it is never downgraded to a notice, a row "not checked" or a da-guard fault. ⚠️ It used to differ per command: `generate-routes` and `explain-route` printed a result with no tenant at rc 0; `config-diff` lost inhibit changes; `lint --rule-pack-dir` counted one ERROR at rc 0; `drift-detect` and `migrate-credentials` crashed or handed back a degraded plan; `deprecate` skipped the carrier it could not read; `grafana-import --dashboard-dir` ended in a partial answer naming the wrong flag (`--dashboard`), the dashboards before it already applied; `state-reconcile` listed unresolvable drift at rc 1 ([#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)). A declared conf.d tree ([#3965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3965)): its judgement keeps the identity of da-guard's walk (`config_hash`, [cli-reference §guard](#guard)), and every later da-guard document of the tree is compared with it — one that read another tree (a file fewer or more, renamed, rewritten) is this refusal, whatever da-guard's exit code; the tool's own writes take the judged identity as a precondition (`da-guard write` refuses another tree before writing anything) and the identity they leave from then on; walks of one da-guard run that read different trees are exit `2` too. The fault-injection gate removes each declared input at every read after its judgement (and before every child process starts), and for a declared conf.d tree removes each of its files at the judgement itself and before every child process; ⚠️ not covered: the reads a Go reader makes inside its own process for inputs other than conf.d, and a symlink the flag names swapped after the judgement for another readable tree (that is the content changed, not the input gone) |
| A declared YAML / JSON input with a key given twice in one mapping (a name twice in one JSON object) | `2` | One stderr line naming the flag, the path and the key, for YAML with both lines (e.g. `ERROR: --policy p.yaml: not valid YAML: the key 'denied_functions' at line 2 is given again (first at line 1); a mapping takes a key once`). Keys are compared as yaml.v3 compares them (node kind and text); keys a `<<` merge brings in do not count, and an explicit key may override one, but a mapping takes one `<<`. A key written as an alias (`*a : 1`) has its anchor's position, so the message names the mapping's line instead. The other readings of the same kinds of file judge it alike: a dashboard as `grafana-import --dashboard-dir` and its ConfigMap check read it (a fail row for that file, its name given), and a state file of `state-reconcile --state-dir`. ⚠️ The last value used to be kept in silence: a lint policy's `denied_functions: [x]` followed by `denied_functions: []` no longer denied x, a deployment policy's second `allowed_domains: ['*']` allowed any domain ([#4064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4064), ⚠️ Breaking) |

The exit-code table in each command section lists the main triggers and is **not exhaustive**: when bad input makes a tool raise an uncaught exception, a Python tool ends at the `2` in the row above (`tenant-verify` too; `1` before [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393)), and a Go tool (`guard`, `parser`) panics at `2` too; tables do not list these one by one. The same holds when a script under `scripts/tools/` is run directly rather than through `da-tools`: as long as it loads `_lib_exitcodes` (most tools do, indirectly via `_lib_io`), a crash after that is `2`; an error while importing before it (e.g. PyYAML missing) is still `1`. An interactive session (`python -i`) is not affected.

> ⚠️ The first two rows used to return `1`, colliding with the per-subcommand "findings" `1` — `docker run … da-tools:<moving tag> <subcommand>` looked, in CI, exactly like "the tool ran fine and found something" (with an empty report on stdout) whenever a subcommand was renamed or the image did not ship it yet. For these two rows a `2` means "the tool did not run"; other `2`s need not (see the stdout-write row above). Consumers should never fold `2` into `1`.

#### conf.d refusal

**A path on the conf.d nothing can be read from: one refusal shared by the conf.d tools** ([#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206), [ADR-203](adr/203-conf-d-is-parsed-once.en.md) §7 step 9): a tool that reads `--config-dir` (or `--conf-d`, `--sources`, or an existing conf.d at `--output`) first takes the run's whole-tree index (`da-guard parse-tree`), before it reads content or writes anything. When any path is one `da-guard` validation names (`verdict` `unservable`: the exporter cannot read or decode it — a YAML syntax error, several documents in one file, a dangling or looping symlink, a FIFO, a directory that cannot be listed; or `tree_refused`: the route generator refuses the whole tree on it — a symlink to a directory, a directory with a config file's name such as `x.yaml/`), the tool prints one `ERROR: <path>: <reason>` line per path on stderr (**all of them, none elided**) and a last line naming the tree, then exits `2` and writes nothing; with `--json`, stdout is empty (since [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); it used to hold an envelope with `reason` `conf_d_not_servable` and `refused_paths`), the named paths are on stderr only. `backtest` is the exception: its not-run report still carries `refused_paths`. `tenant-verify` exits `2` too (`1` before [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393)). Several tools used to print a `WARN` / `NOTE` for such paths and exit `0` (`assemble_config_dir`, `init`, `offboard`, `deprecate`, `migrate_conf_d` on `x.yaml/`, …); they all refuse now. The exceptions are the tools whose verdict on the tree is their output: `validate-config` (exit `1`), `generate-routes`, `check_routing_profiles`, `check_confd_schema` and `config-diff` name such paths themselves and fail (see their sections); `da-tools guard` itself still exits `3` / `4`. `assemble_config_dir --validate` was removed: every file it called an ERROR (a top level that is not a mapping, a parse error) is now stopped by this refusal before assembly, and passing the flag is a usage error (exit 2). A tool that writes into an output directory that already exists — `scaffold`, `onboard` and `migrate` (`-o`, every mode that writes, onboard with `--scrape-config` alone included) and `da-assembler` (`--config-dir`) — takes the same refusal on that directory before its first write; a directory that does not exist yet, an empty one, or one holding only files no reader reads is written as before. ⛔ It judges the output directory AS the tree: a directory inside a larger conf.d (`-o conf.d/sub`) is judged as its own tree, and what lies beside it is not looked at — pass the conf.d root to have the whole conf.d judged. `da-assembler --once` judges the tree once per run, for all the CRs it lists (when it lists none it does not judge the tree and exits `0`), and, when refused, logs every path as `ERROR`, writes nothing and exits `2` (the watch mode was removed, [#3318](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3318)). ⚠️ Not on this refusal yet, moving in the next step (β2, #3206): `run_chaos_soak` (it still lists conf.d files itself); `migrate_to_operator` (it filters ConfigMap dump files by name).

**The conf.d input flag itself: judged once, by its declaration** ([#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751), [#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755)): a conf.d tool's `--config-dir` (`gitops-check local`'s `--dir`, `tenant-verify`'s `--conf-d`, each item of `drift-detect`'s `--dirs`) is judged once, before anything is read: a path that does not exist, is not a directory or sits under a parent the tool cannot enter, a root da-guard cannot list, or no config file at all where the tool does not take an empty tree — each exits `2` with one `ERROR: <flag> <path>: <reason>` line, stdout empty under `--json`, nothing written. Which tools take an empty tree is each flag's declaration (`empty` in `_lib_input.add_input`), keeping the behaviour measured before the migration: a tool that already exited `2` on an empty directory now names the flag (it relayed da-guard's `no .yaml files found in <path>`); a tool that ran to the end on an empty directory still does. A tree changed after that judgement is refused by a da-guard subcommand that walks it again (`effective`, `served-values`, `key-verdict`, `key-refs`) — exit `2`, one line naming the flag and the path with da-guard's own words ([#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724); see the dispatcher-level exit-code table above).

**Output paths: operator outputs and artifacts are written two ways** ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)): a tool writes a file through one of two entry points. ⚠️ The v2.9.0 image still has the old behaviour. <!-- image-caveat: v2.9.0 -->

- **Operator outputs**: `generate-routes --findings-json`, `generate-routes --secret-mounts-out`, `fed-key --jwks-out`, `assemble_config_dir --manifest`. The kernel opens the path, as the shell's `>` does. `-` is stdout; only one output per run may write to stdout, and a second one exits `2`. A path that is the regular file, pipe or socket fd 1 already writes to (e.g. `/dev/stdout` under `>` or `|`) counts as `-`; a terminal or `/dev/null` does not. A FIFO with no reader exits `2` instead of hanging. A regular file this euid owns, not reached through a symlink, gets the output's mode before the write, whether new or existing: `0600` for `--findings-json` and `--secret-mounts-out`, `0644` for the public `--jwks-out` and `--manifest`. Someone else's file, a device and a symlink's target keep their modes. When the write raises an error, a regular file is left empty rather than holding a prefix; a process killed mid-write can still leave one.
- **Artifacts (atomic replace)**: `state-reconcile --manifest-path`. The tool writes a temp file and renames it into place, so a failure leaves the old file. The target must be absent or a regular file: `-`, a device, a FIFO, a socket or this process's stdout exits `2`; a value ending in a path separator (`new.yml/`) names a directory and exits `2` too (it used to write the file `new.yml`). A failed write's message carries the real errno (e.g. `2` for a missing parent directory), not `1` for every failure ([#4047](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4047)). `configmap-assemble` is now written by `da-guard confd-split` ([`guard confd-split`](#guard)); its contract is in [GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init).
- **One file is written once per run** ([#3798](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3798), [#4057](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4057)): when two outputs of one run write the same regular file (by one name, or by two names hard-linked to it), the second ends with exit `2` before writing, naming the path, and the first one's content is left as it is; appending writes are not counted. A file the tool names under a directory flag (such as `--out`, `-o/--output-dir`) that is this run's stdout (`--out D > D/<file>`) is exit `2`, named, instead of being taken as `-` and mixed with what the tool prints to stdout; a single-file flag the operator points at stdout is still `-`. ⚠️ Both used to be exit `0` with a broken output.
- ⚠️ **Behaviour change**:
  - Owner-approved 2026-10-21 (item by item in [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)): a non-root write to someone else's device or writable regular file `2` → `0`; a read-only file, a dangling link, a socket or a FIFO with no reader `0` → `2`; a write that used to hang now exits `2`; `-` no longer creates a file named `-`.
  - Owner-approved 2026-10-24: `configmap-assemble --output` given `-`, a device or a FIFO `0` → `2`, and the manifest it writes is `0600`.
  - 2026-11-15 (the owner's ruling: these are operator outputs, and a directory flag refuses `-`; the other items follow from how an operator output is written, above): the files `validate`, `init`, `operator-generate`, `migrate-to-operator`, `rule-pack-split`, `scaffold`, `migrate` and `onboard` write into their output directory (the conf.d files excepted — those are `da-guard write`'s) are operator outputs now, always `0600`. Two exceptions: `validate`'s `cutover-readiness.json` (`--convergence-output`) has not moved yet, and a symlink's target is still set to `0600` there; without PyYAML (never the case in the shipped image) `rule-pack-split`'s `validation-report.json` is still `0644`. The directory flag given `-` `0` → `2` (it used to create a directory named `-`); `rule-pack-split`'s `validation-report.json` goes from `0644` to `0600`; in a non-root run, an existing output file that belongs to another user and is writable `2` → `0` (the content used to be written, the chmod then failed, and the files after it were not written); an existing output file that is a symlink, or belongs to another user, no longer has its target set to `0600`; an existing path that is a FIFO with no reader exits `2` instead of hanging; a write that fails part-way (a full disk, say) leaves an empty `0600` file where it used to leave a prefix.
  - 2026-11-20 ([#4085](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4085); the owner's 2026-11-18 class rule: an output the tool reads back is an artifact): the files `init` writes into `-o` (the conf.d files excepted) are artifacts now, not operator outputs: a file that can be replaced is replaced atomically, one that cannot is written in place (see the end of this item). A new file is always `0644`, whatever the umask (it was `0600`); rewriting an existing file keeps only the owner's execute bit (`0755` or `0644`), and so does a target written through a symlink; a file that belongs to another user keeps its mode. The replacement is per file, not a rollback of the whole re-run: when a `--force` re-run fails part-way (a full disk, say), a file that is replaced atomically holds either all of what the last run wrote or all of what this one wrote (the files before the failure are already new, `.da-init.yaml` is still the old one), never an empty file or a prefix (the file that failed used to be left empty); the in-place fallbacks listed below are the exception. An existing path that is a FIFO, a device (a symlink to `/dev/null` included), a directory, or this process's stdin, stdout or stderr (`init -o D … > D/<a file init writes>`) exits `2`, refused before any file is written (conf.d included), so the tree stays as it was (a device and a standard stream used to exit `0`; the stdout case mixed the summary and the file's content into one file). An existing file that has several hard links, or sits in a directory that cannot be written to, is written in place with one `WARN` line on stderr, still exit `0`; one that belongs to another user and is writable is written in place too, exit `0`, with two `WARN` lines (it cannot be replaced atomically, and its mode cannot be set); a file carrying extended attributes a replacement would not keep (ACLs, security labels, `user.*`) is also written in place with one `WARN` line. An in-place write that fails part-way leaves a prefix (as an operator output it left an empty file). A file that is replaced atomically keeps the old file's group; when the runner is not a member of it and so cannot set it, the group becomes a new file's (the runner's primary group, or a setgid directory's), with no `WARN`.

---

## Command Reference

### Discover — Survey the existing setup and scope the migration

#### blind-spot

Scan Prometheus cluster's active targets, cross-reference with tenant config to find blind spots (an exporter of some kind runs in the cluster, but no tenant declares that kind in `_expected_exporters`).

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Purpose**: Regular post-migration health check; ensure new exporters are managed.

**Syntax**

```bash
da-tools blind-spot --config-dir <path> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--config-dir <PATH>` | Tenant configuration directory |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--exclude-jobs <LIST>` | Exclude job list (comma-separated) | (none) |
| `--json-output` | Structured JSON output | false |
| `--prometheus <URL>` | Prometheus Query API URL. When the flag is not given, the tool reads (and checks) `$PROMETHEUS_URL` only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |

**Output**

Presented in four sections (`--json-output`'s `status` is `covered` / `blind_spot` / `unknown_declaration` / `unrecognized` respectively):
- **Covered**: an exporter kind a tenant declares (declared with no matching job in the cluster counts too — `nginx` and `jvm`, for instance, cannot be told from a job name)
- **Blind Spots**: exporters of a kind no tenant declares
- **Unknown Declarations**: a declaration da-guard serves that is not one of the kinds this tool knows (only with a tool and a da-guard of different versions — the exporter itself refuses a kind it does not know, [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)); not counted as covered
- **Unrecognized**: jobs whose kind cannot be told from the job name

⚠️ Limitation: the kind of an exporter running in the cluster is inferred from its job name, for the database-like kinds only. A live `nginx` or `jvm` exporter is always listed under **Unrecognized** and is never reported as a blind spot (even when no tenant declares it); a **declared** `nginx` / `jvm` still counts as covered. No `nginx` job keyword is added on purpose: it would match the platform's ingress-nginx jobs.

Each entry's kind is the `kind` field of `--json-output` (formerly `db_type`).

"A tenant declares" means the tenant's `_expected_exporters` (a list) names that kind, read as the exporter reads it through `da-guard served-values --config-facts` ([#4026](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4026)): written in the tenant file (one in a subdirectory too), in a root platform file's `tenants.<id>` or in a profile the tenant binds, the tenant file's declaration replacing the platform layer's whole; for an entry written `kind@cluster` (a per-cluster declaration) the declared kind is the part before `@`, one kind however many clusters it names; a value the exporter does not read (an unknown kind, a repeat, not a list, one kind written both alone and as `kind@cluster`) declares nothing; a subdirectory `_defaults.yaml`'s `tenants:` does not count (the exporter does not read it). It is the declaration the exporter emits `tenant_expected_exporter{tenant,pack}` from, the one `TenantExporterAbsent` pages per tenant on. ⚠️ The threshold keys a tenant is served (`mysql_`, `redis_`, …) do not count: every tenant is served the built-in layer's keys ([#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)), so when the verdict followed a key's prefix, one tenant in the tree was enough for those DB types never to be a blind spot. No instant is read: the time of the run, a scheduled `disable`, or a part of the day `/metrics` cannot be gathered in does not change the result. A file with no `tenants:` is not a tenant; stderr prints one `WARN` per such file. A file or sub-directory the exporter cannot read (e.g. no permission, a dangling symlink, a sub-directory it cannot list) ends the run with exit 2, the `ERROR` line naming the file (or directory) and the reason (`stat_error` / `read_error` / `walk_error` / `special_file`); the exception is a symlink to a directory, which the exporter never follows (a k8s ConfigMap's nested paths are mounted as such links): it is only skipped and does not change the exit code. Whatever da-guard prints on stderr is passed on to stderr line by line, each line behind the prefix `da-guard|` (two leading spaces, one trailing) and with control characters escaped (a newline inside a file name makes da-guard print two lines, which cannot be told apart here, but neither starts a line). Needs da-guard (shipped in the image; when running from the repo, via `$DA_GUARD_BINARY` or `$PATH`).

**Examples**

```bash
da-tools blind-spot --config-dir ./conf.d
da-tools blind-spot --config-dir ./conf.d --exclude-jobs node-exporter,kube-state-metrics
da-tools blind-spot --config-dir ./conf.d --json-output
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success (regardless of blind spots) |
| `1` | Only an uncaught exception (traceback) returns 1 |
| `2` | Caller error: Prometheus's targets could not be read (unreachable, errored or answered in the wrong shape; one `ERROR: Prometheus query failed: …` line on stderr — it used to be a WARN, every DB reported as a blind spot at rc 0, [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)); a file under `--config-dir` that the exporter fails to parse and skips whole (e.g. content not UTF-8 or not valid YAML), or a file or sub-directory the exporter cannot read (e.g. no permission, a dangling symlink; a symlink to a directory excepted) — the `ERROR` line names the file (or directory), and what da-guard prints on stderr (the exporter's reasons among it) follows line by line, each line behind a fixed prefix (see below); a tree the exporter rejects (e.g. one tenant declared in two files); da-guard not found / failing; or a `--config-dir` that does not exist, is not a directory or is a symlink loop (stdout empty under `--json-output`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); it used to be a WARN and every DB reported as a blind spot at rc 0, [#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)) |

On exit 2, every line below the `ERROR` line starts with the prefix `da-guard|` (two leading spaces, one trailing; the same prefix as the stderr passed on in a successful run); an `exit 3` among them is da-guard's own exit code, this tool exits 2.

`walk_error` does not depend on whether the directory holds config files: any sub-directory under `--config-dir` that the running user cannot list (e.g. a `docs/` without permission, or `lost+found` when conf.d is the root of an ext4 volume and the tool runs as non-root) makes this tool exit 2; a directory whose name starts with `.` (e.g. `.git`) does not, as the exporter's load never enters it. Point `--config-dir` at a sub-path that does not contain that directory, or change the permissions so the running user can list it.

---

#### onboard

Reverse-analyze an existing Alertmanager config, Prometheus rule files and scrape config, and write migration CSVs, suggested snippets and `onboard-hints.json`. Each of the three inputs drives one phase; at least one is required. No positional arguments are read.

Each value of `--rule-files` is judged once ([#3901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3901)): one that is not there, is an empty string, is a dangling symlink (whatever `--exclude` says), cannot be reached, holds an entry that cannot be chosen, or all of them together holding no YAML, is exit `2`, one line naming `--rule-files` and the path. ⚠️ **Behaviour change**: a selected file that is gone or unreadable when it is read is exit `2`, naming the file, and the run writes no file and prints no result (it used to write its output, Phase 2 made without that file); a `--rule-files` value that is a dangling symlink left out by `--exclude` used to be skipped (exit 0).

**Purpose**: Incorporate existing monitoring configs; reduce manual migration work.

**Syntax**

```bash
da-tools onboard [--alertmanager-config <FILE>] [--rule-files <PATH>...] \
  [--scrape-config <FILE>] [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--alertmanager-config <FILE>` | Phase 1: Alertmanager config — the config file itself, or a ConfigMap YAML. ⚠️ The ConfigMap key must be `alertmanager.yml`; any other key (e.g. `alertmanager.yaml`, common with prometheus-operator) and Secrets fail to parse, rc=2. The file is first read the Kubernetes way (`da-crdecode`) to tell whether it is a ConfigMap; the config itself is read with Alertmanager's own loader (`da-read alertmanager`): values are Alertmanager's reading (`match: {tenant: 010}` is tenant `010`), only the keys the text writes are taken, and a config Alertmanager refuses (for example one without `route`) is rc=2 with `da-read`'s fixed sentence, not the loader's reason (the reason quotes the config's values; to see it, run `da-read alertmanager --show-loader-reason <file>` on the config itself — for a ConfigMap that is the text under `data["alertmanager.yml"]`, not the ConfigMap file, [#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)) ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §12, [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)) | — |
| `--da-crdecode-binary <PATH>` | The `da-crdecode` Phases 1 and 3 use | `$DA_CRDECODE_BINARY`, else PATH (shipped in the image) |
| `--da-read-binary <PATH>` | The `da-read` Phases 1 and 3 use | `$DA_READ_BINARY`, else PATH (shipped in the image) |
| `--rule-files <PATH>...` | Phase 2: Prometheus rule files or directories, one or more; a directory is walked recursively for `*.yaml` / `*.yml`. Repeatable: the values add up. **Paths only, no glob is expanded**, as in [`lint`](#lint) and `silencer-drift-check`: `rules/b[1].yaml` is that file; for a wildcard let the shell expand it (unquoted) — a quoted `'rules/*.yaml'` is a path that is not there, exit code `2`; a Kubernetes Job's `args` do not go through a shell, so give a directory ([#3463](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3463)). Every file chosen (less `--exclude`) must read as a rule file or a manifest: a plain rule file, the data values a ConfigMap declares as rule files and a PrometheusRule's `spec` are read; a file that is neither (a `Chart.yaml`, `groups` misspelt, no `kind`) is named with the hint to use `--exclude`, exit `2`; walking, unreadable entries, an `--exclude` that leaves nothing and files with no object as [`lint`](#lint) ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)). Each value is judged as one path: not there, a symlink loop or under a directory that cannot be entered ⇒ stderr names the path and why (a dangling symlink is named by the #3426 reading above); directories given that select no file ⇒ `--rule-files <PATH>: selects nothing (…)`; the empty string `''` ⇒ `--rule-files '': an empty value names no file`; each is exit code `2`, other phases given or not, before any phase runs or any file is written, and so are the #3426 refusals above ([#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392); it used to be a WARN, an empty output directory and exit code 1; with another phase given, its output written and exit code 0; `''` taken for no `--rule-files`). ⚠️ The v2.9.0 image still takes the value as one glob and one value only, and a directory selects no file there (a WARN, exit code 1); on that image give a quoted glob (`'rules/*.yaml'`) or a single file <!-- image-caveat: v2.9.0 --> | — |
| `--exclude <GLOB>` | Phase 2: leave out the files `--rule-files` chose (repeatable; not read). The same meaning as [`lint`](#lint)'s `--exclude`: no `/` matches the file name, a `/` the path relative to the directory given; ⚠️ for a file given directly (one the shell expanded too) it is the **whole path as given**, so with `--rule-files rules/*.yaml rules/recipes/*.yaml` (expanded by the shell) the files under `rules/recipes/` are left out with `--exclude '*/recipes/*'` (`recipes/*` does not match `rules/recipes/a.yaml`); only for a directory given (`--rule-files rules/`) is the path relative to it, and `--exclude 'recipes/*'` does. `fnmatch.fnmatchcase` | — |
| `--scrape-config <FILE>` | Phase 3: Prometheus config (`prometheus.yml`) — the config file itself, or a ConfigMap YAML (the key must be `prometheus.yml`). Read as Phase 1 reads its file: the outer layer the Kubernetes way (`da-crdecode`) to tell whether it is a ConfigMap, the config itself with Prometheus' own loader (`da-read prometheus`, every service discovery registered); only the keys the text writes are taken, values are Prometheus' reading (a relabel `action: Keep` is `keep`), and a config Prometheus refuses (an unknown key, a duplicate `job_name`, a broken regex) is rc=2 with the reason printed ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §12, [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)) | — |
| `--tenant-label <NAME>` | Tenant label name | `tenant` |
| `-o, --output-dir <DIR>` | Output **directory** (a file name yields a directory of that name). `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | `onboard_output` |
| `--dry-run` | Analyze only, write nothing, print a per-phase summary | false |
| `--json` | Print one JSON report on stdout instead (for CI); phase files are still written, `onboard-hints.json` is not | false |

**Output**

Progress and the `Found N tenant route(s)` / `SKIP` lines go to stderr. Under `--output-dir`, depending on the inputs given:

| Path | Phase | Content |
|------|-------|---------|
| `phase1-routing/routing-summary.csv` | Phase 1 | Per tenant route: receiver type, `group_wait` / `group_interval` / `repeat_interval`, severity-dedup verdict |
| `.onboard/conf.d/<tenant>.yaml` | Phase 1 | Routing snippet to merge into `conf.d/<tenant>.yaml` |
| `phase2-rules/migration-plan.csv` | Phase 2 | Per alert rule: metric, threshold, operator, suggested aggregation, and whether it converts automatically (`perfect` / `complex` / `unparseable`); the `platform_alerts` column lists the platform rule-pack alerts reading the same metric with the threshold keys each compares (`Alert(key key); …`), `none` when no alert reads it, `unknown` when the rule packs cannot be read (the reason on stderr), empty for an `unparseable` rule, which has no metric to look up. ⚠️ It replaces the former `dict_match` column ([#4519](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4519)) |
| `.onboard/conf.d/_defaults.yaml` | Phase 2 | Defaults inferred from the rule thresholds, to merge into `conf.d/_defaults.yaml`. Values are written as numbers (the exporter reads each `defaults:` value as a number and refuses that key otherwise, #3250); a threshold that is not a number is left out of `defaults:` and listed in a comment. ⚠️ Thresholds of `complex` rules are included too — check them against `migration-plan.csv` before merging; not written when every rule is `unparseable` |
| `.onboard/scrape-analysis.yaml`, `.onboard/<job>-relabel-suggestion.yaml` | Phase 3 | Whether each job maps to a tenant, and suggested `relabel_configs`. The top-level `cluster_identity` in `scrape-analysis.yaml` is the cluster identity judgement (see below) |
| `onboard-hints.json` | Phase 1 (plus DB types inferred in Phase 2) | Tenant list, routing hints, and DB types — ⚠️ every DB type Phase 2 infers is attached to **every** tenant (one shared union), so `scaffold --from-onboard` enables the same packs for all tenants; not written when Phase 1 finds no tenant route, or under `--dry-run` / `--json` |

**Cluster identity** ([#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097), [ADR-401](adr/401-multi-cluster-deployment.en.md)): Phase 3 judges, from the same parsed document, whether `--scrape-config` sets `global.external_labels.da_cluster`. There are three outcomes, each printed on stderr and written to the top-level `cluster_identity` of `scrape-analysis.yaml` and of the `--json` report (`status`, `value`, `detail`), and to `cluster_identity` in `onboard-hints.json` when that file is written (see the table above for when): `set` (it has a value; `value` is the cluster id); `missing` (the file has a `global` section but no value for `da_cluster` — add it); `unknown` (the file has no `global` section, e.g. a fragment holding only `scrape_configs`, so this file cannot tell — check the running Prometheus with `da-tools byo-check prometheus --prometheus <url>`). Neither `missing` nor `unknown` changes the exit code; like a job without a tenant mapping, they are findings in the report. When the file has no `scrape_configs` at all, Phase 3 produces no result (the exit code is as before) and the judgement is still in each of those places; `scrape-analysis.yaml` then holds the `cluster_identity` key alone. The suggested `relabel_configs` do not write `da_cluster`: it comes from the external label, not from relabelling.

The YAML outputs are all in dot-directories ([#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)): `.onboard/conf.d/` is a draft conf.d (check it whole with `validate-config --config-dir <output-dir>/.onboard/conf.d`) and `.onboard/` holds the other YAML. No conf.d reader reads a dot-directory, so with `--output-dir` pointed at a served conf.d the draft tenants are not served. Exits `2`, writing nothing, when `.onboard/conf.d/` already holds a tenant file this run does not write (such as a tenant from an earlier run) and this run includes Phase 1; a run of Phase 2 / 3 alone writes no tenant and leaves the earlier tenants in place (running the phases one at a time into one output directory). It also exits `2` when a directory this run makes (`.onboard/`, `.onboard/conf.d/`, the CSV directory of a phase it runs) exists and is not a directory.

**Examples**

```bash
# Alertmanager only
da-tools onboard --alertmanager-config ./alertmanager.yaml -o onboard_output

# Alertmanager plus rule files (a directory: its *.yaml / *.yml, recursively)
da-tools onboard --alertmanager-config ./alertmanager.yaml \
  --rule-files ./rules/ -o onboard_output
```
<!-- image-caveat: v2.9.0 -->

On the v2.9.0 image the directory in this example selects no file; see the `--rule-files` row above. <!-- image-caveat: v2.9.0 -->

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | At least one phase produced results (Phase 1 with no tenant route counts; it just writes no `onboard-hints.json`) |
| `1` | No phase produced results, e.g. `--scrape-config` has no `scrape_configs`. (A `--rule-files` that selects no file is `2`, see the options table above.) |
| `2` | Caller error: none of the three inputs given, bad arguments, or the output path given to `-o/--output-dir` cannot be written (#1641); an input file cannot be read or parsed (content not UTF-8 or not valid YAML; the message names the file, #1654); a tenant label value in the Alertmanager config that is not a DNS-1123 label ([ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.en.md); `--dry-run` / `--json` too, nothing is written); `.onboard/conf.d/<tenant>.yaml` and `.onboard/conf.d/_defaults.yaml` go to `da-guard write` in one batch before any other file is written (Go writes the text and judges the whole tree once; a file already there is replaced whole), and if one is refused (for example a target that is a symlink) no file is written, every refused file named with its reason ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2, [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)); a value with no type in the write contract (for example `inf`), or a tenant id, metric key or threshold going into a comment that holds a character a comment cannot carry (a control character, U+2028 and the like), is named by its field and nothing is written; a write that stops part-way names the files written and the ones that may have been, not rolled back; when those files are to be written, no usable da-guard is also 2; so is an Alertmanager or Prometheus config that cannot be read (Alertmanager / Prometheus refuses it, the YAML embedded in a ConfigMap is broken, or `da-crdecode` / `da-read` is not found), with the reason on stderr. ⚠️ The v2.9.0 image does not check tenant ids <!-- image-caveat: v2.9.0 --> |

---

#### parser

MetricsQL-as-Superset PromRule parser (v2.8.0). The Python wrapper shells out to the `da-parser` Go binary, which parses customer `PrometheusRule` CRD YAML into a canonical `ParsedRule` JSON record per rule, annotated with dialect (`prom` / `metricsql` / `ambiguous`), the list of VM-only functions used, and `prom_compatible: bool` (computed via the upstream `prometheus/promql/parser`).

**Usage**

```bash
da-tools parser <subcommand> [flags]
```

**Subcommands**

| Subcommand | Description |
|---|---|
| `import` | Parse PrometheusRule YAML → JSON ParseResult; optional `--validate-strict-prom` (default on) plus `--fail-on-non-portable` / `--fail-on-ambiguous` portability gates |
| `allowlist` | Print the embedded VM-only function allowlist (text or json format); useful for independent audits and custom lints |

**Binary resolution order**

1. `--da-parser-binary <path>` (explicit override)
2. `$DA_PARSER_BINARY` environment variable
3. `da-parser` on `$PATH`

If none resolves, prints install hints (download from `tools/v*` release / `sh scripts/ops/go_build.sh components/threshold-exporter/app ./cmd/da-parser /usr/local/bin/da-parser`).

**`import` key flags**

| Flag | Default | Description |
|---|---|---|
| `--input <path>` | (required) | PrometheusRule YAML path; `-` reads from stdin |
| `--output <path>` | `-` (stdout) | JSON ParseResult output path |
| `--generated-by <stamp>` | `da-parser@<version>` | Stamped into `Provenance.GeneratedBy` (e.g. CI job ID) |
| `--validate-strict-prom` | true | Run `prometheus/promql/parser` per rule (v2.8.0 default — anti-vendor-lock-in) |
| `--fail-on-non-portable` | false | Exit 1 if any rule has `prom_compatible=false` (auto-implies `--validate-strict-prom`) |
| `--fail-on-ambiguous` | false | Exit 1 if any rule has `dialect=ambiguous` |

**`allowlist` key flags**

| Flag | Default | Description |
|---|---|---|
| `--format` | `text` | `text` (one fn per line) or `json` (includes `metricsql_version` + sorted functions array) |

**Exit codes**

| Code | Meaning |
|---|---|
| 0 | Parse OK; no portability gate failures |
| 1 | `--fail-on-non-portable` or `--fail-on-ambiguous` gate triggered |
| 2 | Caller error (bad flags, malformed YAML, missing path, binary missing) |

**Examples**

```bash
# 1. Basic import: customer PromRule CRD → JSON ParseResult
da-tools parser import --input prom-rules.yaml > parsed.json

# 2. "Pure-PromQL only" conservative path: any VM-only function fails the run
da-tools parser import --input prom-rules.yaml --fail-on-non-portable

# 3. Pipe-friendly stdin path (CI workflow + helm/kustomize render chain)
helm template ... | da-tools parser import --input -

# 4. Print the VM-only function allowlist for the pinned metricsql version
da-tools parser allowlist --format json
```

**ParsedRule schema highlights** (v2.8.0):

| Field | Type | Description |
|---|---|---|
| `dialect` | `prom` / `metricsql` / `ambiguous` | Inferred from metricsql AST + VM-only function set |
| `prom_portable` | bool | Convenience flag for dialect == prom (no VM-only functions) |
| `prom_compatible` | bool | Strict mode: `prometheus/promql/parser` also accepts the expression. Tighter than `prom_portable` |
| `vm_only_functions` | []string | Sorted list of VM-only functions used in this rule |
| `analyze_error` | string | metricsql parse error (populated when `dialect=ambiguous`) |
| `strict_prom_error` | string | `prometheus/promql/parser` error (populated when `PromCompatible=false`) |
| `source_rule_id` | string | `<source-file>#groups[i].rules[j]` — points back to where the rule sits in the source file |
| `provenance` | object | `generated_by` / `source_file` / `parsed_at` / `source_checksum` (shared across the rule batch) |

**Anti-vendor-lock-in promise**: when a customer corpus passes `--fail-on-non-portable` cleanly, every rule is also evaluable on a vanilla Prometheus server. Validity rests on `vm_only_functions.yaml`'s version pin matching the metricsql dep in go.mod — the **freshness CI gate** (`vm_only_functions_freshness_test.go`) ensures upstream version bumps don't silently miss new functions.

---

### Onboard — Create tenants and bootstrap CI/CD

#### migrate

Migrate one tenant's legacy Prometheus rules verbatim into migrated rules: tenant isolation is injected into every selector, the `tenant` label (and `da_migrated: "true"` on alerts) and `owner` / `expiry` annotations are added, and an expiry companion alert is appended ([#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)). The engine is described in [migration-engine.en.md](migration-engine.en.md).

⚠️ **Breaking**: it no longer converts rules into `custom_` threshold keys, a tenant conf.d file, a root `_defaults` snippet, platform recording / alert rules, a prefix mapping or a triage CSV; `--interactive`, `--triage`, `--prefix` and `--no-prefix` are removed, and `--owner` and `--expiry` are now required. ⚠️ The v2.9.0 image still ships the old conversion engine <!-- image-caveat: v2.9.0 -->

**Purpose**: keep existing alerts working as written, under tenant isolation; after the shadow comparison ([#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)) a human decides whether to promote them to platform rules or recipes.

**Syntax**

```bash
da-tools migrate <input_file> --tenant <ID> --owner <OWNER> --expiry <YYYY-MM-DD> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `<input_file>` | One tenant's legacy Prometheus rules YAML. Read once; Prometheus' rule loader reads that content ([#4040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4040)): a file that is not there, cannot be read, is not UTF-8 or is refused by the rule loader is exit `2`, one line naming the path |
| `--tenant <ID>` | Tenant id ([ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.en.md)): every selector is pinned to it, and the `tenant` label carries it |
| `--owner <OWNER>` | Owner: written to every alert's `owner` annotation; an empty string, or one holding `{{` (annotations are templates, expanded per alert), is exit `2` |
| `--expiry <YYYY-MM-DD>` | Expiry date, after today (UTC): written to the `expiry` annotation; `MigratedRulesExpiring` fires from 14 days before it |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `-o, --output-dir <DIR>` | Draft directory. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)); an existing directory first passes the shared conf.d refusal (a served conf.d gets no file, [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)) | `./migration_output/` |
| `--dry-run` | Print the report only, write no file; judging, refusals and the self-lint run as usual | false |
| `--policy <FILE>` | The `custom-rule-policy.yaml` for the self-lint; one that cannot be read or is not a usable policy is exit `2` | built-in policy |

**What happens to each rule**

The expr semantics, `for`, labels, annotations and alertname are kept as written. Three things are done:

1. **Tenant isolation**: a tenant matcher is injected into every selector on Prometheus' own parse tree (`da-read promql-pin`), the approach of prom-label-proxy and the Prometheus Operator's `enforcedNamespaceLabel`. The metric decides how:

    | Metric | Injected |
    |--------|----------|
    | A metric whose series carry `tenant` (including customer metrics whose source the platform does not know) | `tenant="<ID>"` |
    | kube-state-metrics series of a namespaced object (for example `kube_pod_*`), cAdvisor's and the kubelet's infrastructure series (`container_*`, `kubelet_*`) | `namespace="<ID>", tenant=""` |
    | kube-state-metrics series of a cluster-scoped object (for example `kube_node_*`), kube-state-metrics' own series (`kube_state_metrics_*`), Prometheus' / Alertmanager's own series, series every scrape target yields (for example `up`, `go_*`), `ALERTS` | refused: a platform-level rule, not migrated per tenant |

    A `tenant` / `namespace` matcher already in the expression that is not the equality above, or a selector that names no metric by equality, is refused as well.
2. **Marking**: the label `tenant: <ID>` is added, and `da_migrated: "true"` on alerts (a static value, the same before and after cutover; a recording rule gets `tenant` only); annotations `owner` and `expiry` are added (as labels, renewing the expiry would restart `for:`). The series' own `component` is kept. A rule that already writes a different `tenant` / `da_migrated` label, writes `owner` / `expiry` as a label, or has an annotation that differs from the flag, is refused. So is an alert whose expression keeps `da_migrated` (a `da_migrated` matcher, `by(da_migrated)`, `on(da_migrated)` / `group_left(da_migrated)`, or a `label_replace` / `label_join` / `count_values` writing it). ⚠️ Breaking ([#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)): it used to write `component: migrated`, overwriting the series' `component`; a rule that writes or keeps `component` used to be refused and is now migrated. To upgrade, rerun the new `migrate` over the **original legacy rule files** (not over a migrated rule file already written: it holds `MigratedRulesExpiring`, which is refused), then rerun `generate-routes`.
3. **Expiry companion alert**: `MigratedRulesExpiring` in group `migrated-expiry`, `vector(time()) > <Unix seconds of expiry − 14 days>`, which reads no metric. It carries no `da_migrated`, so it routes as the tenant's other alerts and arrives in the shadow period too ([#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)). A source file that already has an alert or group of that name is refused.

Recording rules of the same file that the migrated alerts read (transitively) are migrated too, renamed `migrated:<tenant>:<original name>` (the tenant's `-` written `_`, for example `migrated:db_a:job:redis_queue_length:max`), and every migrated rule reading them is rewritten with the new name: the migrated rule file is loaded on the same Prometheus as the legacy rules, and under the same name legacy alerts would read the migrated record's series. Reading a record the file does not define is refused; so is a record whose new name is another record of the file; a migrated record carries `tenant`, so a vector/vector operation (with no `on(…)` leaving tenant out) one side of which reads it while the other carries no tenant (for example `job:x:sum / sum(y)`) would no longer pair, and is refused naming that operation (two migrated records, or an `on()` without tenant, migrate as usual); a record no migrated alert reads is not migrated, only listed in the report. Every alert is migrated. Alerts of the platform rule packs (those the threshold registry declares) that read the same raw metric are listed in the report as facts: the threshold key each compares against and whether that key has a platform default (without one it never fires until the tenant sets it), or that it compares against no threshold; none is a reason not to migrate. ⚠️ Breaking ([#4481](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4481)): an alert reading a single metric for which `metric-dictionary.yaml` had a golden rule used to get no migrated rule; `--no-dictionary` is removed. A `by(...)` / `on(...)` in the original expression that names `tenant` / `instance` / `pod` / `namespace` / `node` without `da_cluster` (or a `without(...)` / `ignoring(...)` naming `da_cluster`) is only flagged in the report: "在持有多個叢集資料的 Prometheus 上" (on a Prometheus holding several clusters' data) it pairs or merges series of different clusters, for a human to confirm. It is never rewritten.

If any rule is refused, every problem is listed, exit `2`, and nothing is written. Before writing, the tool runs `lint_custom_rules` on its own output (tenant isolation, owner / expiry governance; `--policy` overrides the policy); any ERROR is likewise exit `2` with nothing written; WARNs go in the report.

**Output** (under `-o`)

- `.migration/migrated/<tenant>/rules.yml` — the migrated rule file; each expr is the injected expression as Prometheus prints it. ⛔ It is loaded by the customer's Prometheus that scrapes the raw metrics: a single Prometheus, or the edge in a federation setup (namespace-only kube-state-metrics series are not federated to central, so loaded centrally those rules never fire); `rule_files` must match `*.yml`. It is not mounted in the reference stack's projected volume (same as [ADR-403](adr/403-operator-native-integration-path.en.md)'s custom alerts)
- `.migration/mapping/<tenant>.yaml` — the migration mapping: per rule its `group`, `alert` or `record`, and `selectors` (the `legacy` and `pinned` instant selectors, before and after injection, ready to count series with); a record's entry also carries `migrated_record` (its new name), and the expiry alert is listed with `added: true`; `validate-migration` reads it ([#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227))
- `migration-report-<tenant>.txt` — the report (one per tenant): migrated alerts and recording rules, platform rule-pack alerts reading the same metric (facts), unmigrated records, multi-cluster items to confirm, lint WARNs

The YAML goes to the dot-prefixed `.migration/`, which every conf.d reader skips whole ([#3997](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3997)), so it is never read as config even when `-o` lies inside a conf.d. All three targets are checked writable before the first is written. With no alert in the file the report is printed and no file is written; if `-o` still holds that tenant's rule file or mapping from an earlier run, a `[WARN]` line names them (they are not this source's migration; remove them), and the exit code is still `0`.

**Cutover**: in Alertmanager, alerts with `da_migrated="true"` go to a name-only shadow receiver until the tenant sets `_routing_migrated: active` (see [generate-routes](#generate-routes), [#4277](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4277)).

**Examples**

```bash
da-tools migrate ./legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run
da-tools migrate ./legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o migration_output/
da-tools migrate ./legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --policy ./custom-rule-policy.yaml -o migration_output/
```

Actual output for `tests/fixtures/legacy-multidb.yml` (excerpt):

```text
[✓] 已遷移 8 條告警、0 條 recording rule（平台規則對照見報告）
```

```yaml
- alert: RedisQueueTooLong
  expr: redis_queue_length{queue="order-processing",tenant="db-a"} > 500
  for: 3m
  labels:
    severity: critical
    tenant: db-a
    da_migrated: 'true'
  annotations:
    summary: Redis queue {{ $labels.queue }} is too long
    owner: team-db
    expiry: '2099-12-31'
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success (including `--dry-run`, and a run with no rule to migrate, which writes nothing) |
| `2` | Caller error: bad arguments (missing `--tenant` / `--owner` / `--expiry`, an invalid tenant id, an empty `--owner` or one holding `{{`, an `--expiry` that is not a `YYYY-MM-DD` after today); an input file or `--policy` that cannot be read; no usable da-read; any refused rule (each one listed); an ERROR from the self-lint; an existing `-o` directory that fails the conf.d refusal, or no usable da-guard to judge it; an output path that cannot be written (#1641). In every case nothing is written. An uncaught exception is also `2` |

---

#### scaffold

Generate new tenant configuration (interactive or non-interactive).

**Purpose**: Quickly create tenant configs; supports multiple DB types and defaults.

**Syntax**

```bash
da-tools scaffold [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--non-interactive` | Non-interactive mode (requires --tenant, etc.) | false |
| `--tenant <NAME>` | Tenant ID | (interactive prompt) |
| `--db <LIST>` | Comma-separated DB type list | (interactive prompt) |
| `--namespaces <LIST>` | Comma-separated K8s namespace list | (interactive prompt) |
| `-o, --output-dir <DIR>` | Output directory. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | `scaffold_output` |
| `--catalog` | List the supported exporters and exit | false |
| `--from-onboard <FILE>` | Read `onboard-hints.json` and generate a config for each tenant from the onboard results | (none) |
| `--profile <NAME>` | The tenant YAML references this profile (`_profile`) and holds only explicit overrides. The draft `.scaffold/conf.d/` is judged as a tree of its own and a profile it does not define is refused ([#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)): copy the `_profiles.yaml` that defines it into `<output-dir>/.scaffold/conf.d/` first | (none) |
| `--topology <TOPOLOGY>` | Tenant mapping topology (ADR-402): `1:1`, `N:1` (needs `--namespaces`; a missing one only prints a WARN). Several tenants on one instance (`1:N`) are not supported: `1:N` is refused with exit code 2 | `1:1` |
| `--silent-mode <MODE>` | Write `_silent_mode`: alerts still fire (the TSDB records them) but no notification is sent; `warning` / `critical` / `all`, `disable` is the same as not writing it | (not written) |
| `--severity-dedup <MODE>` | `disable` writes `_severity_dedup: disable`; `enable` (suppress the warning notification while critical fires) is the default and is not written | `enable` |
| `--routing-receiver <ADDR>` | Alert routing receiver address (a URL or an email list, by `--routing-receiver-type`); `_routing` is written only when it is given | (none) |
| `--routing-receiver-type <TYPE>` | Receiver type: `webhook` / `email` / `slack` / `teams` / `rocketchat` / `pagerduty` | `webhook` |
| `--routing-smarthost <HOST:PORT>` | SMTP smarthost for an email receiver (e.g. `smtp.example.com:587`) | (none; `localhost:25` for an email receiver) |
| `--routing-group-by <LIST>` | Comma-separated `group_by` labels | (none; `alertname,tenant` when `_routing` is written) |
| `--routing-group-wait <DURATION>` | `group_wait` (range 5s–5m) | (none; `30s` when `_routing` is written) |
| `--routing-group-interval <DURATION>` | `group_interval` (range 5s–5m) | (none; `5m` when `_routing` is written) |
| `--routing-repeat-interval <DURATION>` | `repeat_interval` (range 1m–72h) | (none; `4h` when `_routing` is written) |
| `--routing-profile <NAME>` | Write a `_routing_profile` reference (ADR-104), e.g. `team-sre-apac` | (none) |

The tenant-setting flags from `--profile` through `--routing-profile` apply only in non-interactive mode (`--tenant` plus `--db`); interactive mode and `--from-onboard` do not read them.

**Supported DB Types**

- `mariadb` / `mysql`
- `postgresql`
- `redis`
- `mongodb`
- `elasticsearch`
- `kubernetes`
- `jvm`
- `nginx`

**Output**

- `.scaffold/conf.d/<tenant>.yaml` — Tenant configuration file
- `.scaffold/conf.d/_defaults.yaml` — A root template (`dimensions`, `state_filters`; no threshold, since the rule-pack thresholds are built into the readers, [#3924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3924))
- `scaffold-report.txt` — Summary report (with several tenants under `--from-onboard`, every tenant's report in it, in order, [#3798](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3798))

`.scaffold/conf.d/` is a draft conf.d: a dot-directory that no conf.d reader reads, so even with `--output-dir` pointed at a served conf.d the draft is not served and the `_defaults.yaml` there is not replaced ([#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)). To check it whole, run `validate-config --config-dir <output-dir>/.scaffold/conf.d`; once reviewed, copy the tenant file into conf.d and merge the content of `_defaults.yaml` into the root `_defaults.yaml`. Exits `2`, writing nothing, when `.scaffold/conf.d/` already holds a tenant file this run does not write (such as a tenant file an earlier run with another `--tenant` left).

**Examples**

```bash
da-tools scaffold                                     # interactive
da-tools scaffold --non-interactive --tenant db-c --db mariadb,redis
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success |
| `1` | Only an uncaught exception (traceback on stderr). A `--from-onboard` whose content cannot be read or whose top level is not an object is `2` since [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445), not here | <!-- datools-cmd-ignore: only a traceback gives 1, no exit to trace -->
| `2` | Caller error: bad arguments, an unsupported `--db` type, `--non-interactive` without `--tenant` or `--db`, or the output path given to `-o/--output-dir` cannot be written (#1641); a `--from-onboard` that does not exist, cannot be opened or whose content cannot be read (not UTF-8, not valid JSON, a top level that is not an object; one line naming the flag and the path — a top level that was not an object used to be a traceback, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)), or that holds no tenant; a tenant id that is not a DNS-1123 label (`--tenant`, the interactive prompt, or any id in the `--from-onboard` list; [ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.en.md)) — nothing is written; before `_defaults.yaml` and `<tenant>.yaml` are written, each is read back by `da-guard parse-tree` at its path in the `-o` directory, and unless it holds exactly what was generated no file is written (`--from-onboard` confirms every tenant's files first, and one refusal writes none of them) ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2, #2906); no usable da-guard is 2 as well. ⚠️ The v2.9.0 image does not check tenant ids <!-- image-caveat: v2.9.0 --> |

---

#### grafana-import

Grafana dashboard import tool (via ConfigMap sidecar auto-mount).

**Purpose**: Automates the full workflow of Grafana dashboard JSON → Kubernetes ConfigMap → sidecar discovery.

**Syntax**

```bash
da-tools grafana-import [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--dashboard <FILE>` | Dashboard JSON file path | (none) |
| `--dashboard-dir <DIR>` | Import all *.json files in directory | (none) |
| `--name <NAME>` | ConfigMap name (auto-generated if omitted) | (auto) |
| `--namespace <NS>` | Kubernetes namespace | `monitoring` |
| `--verify` | Verify existing dashboard ConfigMaps | false |
| `--dry-run` | Preview kubectl commands without executing | false |
| `--json` | JSON structured output | false |

**Modes**

| Mode | Description |
|------|-------------|
| Single import | `--dashboard <file>` imports one dashboard |
| Batch import | `--dashboard-dir <dir>` imports all JSON files in directory |
| Verify mode | `--verify` checks existing dashboard ConfigMaps |

**Examples**

```bash
da-tools grafana-import --dashboard k8s/03-monitoring/dynamic-alerting-overview.json --namespace monitoring
da-tools grafana-import --dashboard-dir k8s/03-monitoring/ --namespace monitoring
da-tools grafana-import --verify --namespace monitoring
da-tools grafana-import --dashboard overview.json --dry-run
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success |
| `1` | `--verify` found issues (a ConfigMap whose dashboard JSON is invalid). ⚠️ Import-mode failures are all 2, not 1 |
| `2` | Caller error: `--dashboard` file missing or its content unreadable (not UTF-8, not valid JSON, a top level that is not an object — one line naming the flag and the path before anything is imported, stdout empty under `--json`; a list or a scalar used to be reported as `Invalid JSON: 'int' object has no attribute 'get'`, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)), `--dashboard-dir` missing, unlistable or holding no `*.json` (one line naming the flag and the path; an unlistable one and an empty one both used to print only `No dashboard files found.`, [#3693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3693)); `kubectl create / apply / label` failed during import; `kubectl get` failed or its output unparsable under `--verify`; `kubectl` not on PATH, on PATH but not startable (no execute permission, `Exec format error`, a `#!` interpreter that does not exist) or not finished within 120 seconds — one line naming the `kubectl` command and why, not a traceback ([#3539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3539)). ⚠️ When the ConfigMap is applied and the `kubectl label` after it cannot be started or runs out of time, the report keeps the applied row and adds one saying "its label is NOT confirmed" (without `grafana_dashboard=1` the sidecar does not load it), exit code 2; an `apply` / `label` that ran out of time or was killed by a signal may have reached the cluster, and the message says which; when a `--dashboard-dir` import is part-way and one dashboard's `kubectl create` gives no exit status (not startable, out of time, killed by a signal), the rows of the dashboards already applied are still printed (under `--json` too), that dashboard gets a failed row naming how many after it were not attempted, exit code 2; none of the three mode flags given |

---

#### init

Initialize Dynamic Alerting integration skeleton in a customer repo. Generates CI/CD pipelines, conf.d/ directory, Kustomize overlays, and pre-commit configuration.

In `conf.d/`, init owns only two kinds of path: `_defaults.yaml` and `<tenant>.yaml` at the **root**. A requested tenant that **may** already be declared by **another file** of yours is **skipped, and that file is left untouched**; stderr and the summary name it (e.g. "db-c may already be declared by conf.d/team.yaml — conf.d/db-c.yaml was not generated") and the exit code stays 0. Likewise `_defaults.yaml` is not written when the root already has a defaults carrier in another spelling (e.g. `_defaults.yml`). "May declare" is judged by **content**, never by filename: the keys of a `tenants:` mapping are declarations. When the conf.d holds a path init cannot read (see the next paragraph for how it reads — a file that does not decode, a dangling symlink, a directory with a config file's name), init refuses before it writes any file, naming each one, rc 2 (the [shared refusal](#confd-refusal); `--dry-run` too); such a file used to count as possibly declaring every requested tenant. ⚠️ **init does not check whether the exporter can read that file** — to confirm the skipped tenant really is declared, run [`da-tools guard defaults-impact --config-dir <conf.d>`](#guard) (it scans the whole tree the way the exporter does and fails on a duplicate; the file should be listed under Scanned files in its report). A readable customer file that names no requested tenant draws no comment (init is not a validator). init **refuses with rc 1 and writes nothing** (`.da-init.yaml` included), under `--dry-run` too, when: its own `conf.d/<t>.yaml` already exists while another file it can read declares t as a `tenants:` key (e.g. `db-c.yaml` and `db-c.yml` — the exporter rejects a tree that declares a tenant twice, and which file to keep is your call); `_defaults.yaml` sits beside a defaults carrier in another spelling; the `conf.d/<t>.yaml` it would overwrite may also declare another tenant this run was asked for (after the overwrite that tenant would be declared nowhere); the `conf.d/<t>.yaml` it would overwrite also declares a tenant this run was **not** asked for (e.g. `db-a.yaml` declares db-a and db-z and you run `--tenants db-a`: the rewrite would make db-z's declaration disappear — move db-z into a file of its own such as `conf.d/db-z.yaml`, or add db-z to `--tenants` too) — `--force` is refused just the same; or any path it would write has, at **any level** below the output directory, an existing entry that differs only in case (e.g. `Conf.D/` for `conf.d/` — one path on a case-insensitive filesystem).

**Reading, and the confirmation before a write (ADR-203 §2, #2906)**: which tenants another file declares is `da-guard parse-tree`'s answer (the yaml.v3 reading, the exporter's own — no longer approximated by a text search); a file parse-tree cannot read (a syntax error, a duplicate key, a tag outside its allowed set, not UTF-8, ...) counts as possibly declaring every requested tenant. Before any file is written, the generated `conf.d/_defaults.yaml` and `conf.d/<tenant>.yaml` are read back by parse-tree at the paths they are written to and must hold exactly what was generated — otherwise exit `1` and no file is written. da-guard is needed whenever `conf.d/` exists or a conf.d file is written (`$DA_GUARD_BINARY`, then `$PATH`; the da-tools image ships it); without it, exit `2`.

With `--deploy helm`, tenant config lives in `conf.d/` only: the generated apply splits conf.d with `da-tools guard confd-split` into the immutable ConfigMap shards of [ADR-207](adr/207-configuration-split-into-immutable-configmaps.en.md), applies them server-side, then runs `helm upgrade` with `-f environments/prod/values.yaml -f <the shard list>`; `environments/prod/values.yaml` is generated as an empty mapping and holds only your other chart settings (BREAKING: it used to carry `thresholdConfig.tenants` while conf.d was validated but never deployed). Before `helm upgrade` it renders the chart with `helm template` to check the pinned chart mounts `thresholdConfig.configMaps`, and fails when it does not; when the da-guard in `DA_TOOLS_IMAGE` has no `confd-split`, the split step fails and names the image. The PR validation also runs `confd-split` once, applying nothing. GitLab runs it as four jobs, `split-config` and `check-chart` → `apply-shards` (manual) → `apply` (see [GitOps deployment](integration/gitops-deployment.en.md#3-deploy), [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)).

With `--deploy kustomize` (the default), init splits the `conf.d/` it wrote into the immutable ConfigMap shards of ADR-207 with `da-tools guard confd-split`, written into `kustomize/base/rendered/` (`configmaps.yaml`, the custom alerts' rules `custom-alert-rules.yaml` and the shard list `values.yaml`) for you to commit with conf.d. The shards' namespace and their name prefix are written in the `da-render.yaml` init generates (beside `conf.d/`; `--namespace` becomes its `namespace`; the output directory is no setting but da-guard's fixed convention `kustomize/base/rendered/`): the hook, both CI legs and the apply read it with `--render-config`, the kustomizations no longer carry `namespace:`, and neither the GitHub workflow nor the GitLab pipeline writes `MONITORING_NS` any more — the namespace travels as `DA_RENDER_NAMESPACE`, and a leftover `MONITORING_NS` that differs from the file fails the job before it applies; the apply passes that namespace as `-n` after a server-side dry run of every object, so an object whose namespace differs from `-n` fails it and nothing is applied (BREAKING, [#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)); the base's resources are `rendered/configmaps.yaml` and `rendered/custom-alert-rules.yaml` (the ConfigMap `prometheus-rules-custom-alerts`, which your Prometheus mounts; [#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097)) — no `configMapGenerator`, symlink or `--load-restrictor` any more. A file in a subdirectory (such as `conf.d/prod/db-c.yaml`) goes into the shards under its path-encoded key (`prod..db-c.yaml`), beside the `.da-confd-encoding` marker; a directory whose name starts with `.` is not read or shipped. Every later conf.d change is re-split (the command is printed in the summary and in `kustomize/base/README.md`; the generated pre-commit hook `da-render-shards` runs it), and the generated pipeline's validate job (GitLab: the `validate-config` job) splits a copy once more with `--render-config da-render.yaml` and compares the result with the committed `rendered/` file by file, failing with the difference and the command to run. The apply first reads the namespace and the output directory from `da-render.yaml` with `--print` (on GitLab the `render-config` job passes them to `check-chart`, `apply-shards` and `apply` as a dotenv report), checks with `helm template` that the pinned chart knows `thresholdConfig.configMaps`, then applies `kustomize/overlays/prod` server-side and runs `helm upgrade` with `-f environments/prod/values.yaml -f kustomize/base/rendered/values.yaml`; so the kustomize mode writes `environments/prod/values.yaml` too (BREAKING: the chart used to mount this tree's `threshold-config` through `existingConfigMap`). GitLab splits it into `render-config`, `check-chart` → `apply-shards` (manual) → `apply`. When an existing conf.d cannot be split into shards (a path that cannot be a ConfigMap key, one file over 512 KiB), init refuses before writing any file: exit code `1`, listing da-guard's reasons, `--dry-run` included (see [GitOps deployment](integration/gitops-deployment.en.md), [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)).

```bash
da-tools init [--ci <github|gitlab|both>] [--tenants <list>] [--rule-packs <list>] [--deploy <kustomize|helm>] [--custom-alert-rules <configmap|none>] [-o <dir>] [--non-interactive] [--dry-run] [--force]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--ci` | CI/CD platform | `both` |
| `--tenants` | Comma-separated tenant names. If `--ci` / `--rule-packs` / `--deploy` is given without `--tenants`: without `--non-interactive`, a terminal stdin is **asked for the tenant names only** (no default; every other flag is used as given; the answer is split like `--tenants`, so `a,,b` is refused either way); with `--non-interactive`, or off a terminal (CI, scripts) it is **rc 2 and nothing is written**, `--dry-run` included. A `--tenants` that names no tenant (`''`, `' , '`) counts as not given. init no longer fills in example tenants | none; the fully interactive mode (no flags) offers `db-a,db-b` as the prompt default |
| `--rule-packs` | Comma-separated Rule Packs | `mariadb,kubernetes` (interactive mode) |
| `--deploy` | Deployment method | `kustomize` |
| `--custom-alert-rules <configmap\|none>` | Whether the pipeline ships the Prometheus rules of `_custom_alerts` (the ConfigMap `prometheus-rules-custom-alerts`). `none` is for the Prometheus Operator, or for rules over what one ConfigMap holds; see [GitOps deployment](integration/gitops-deployment.en.md#make-custom-alerts-work) | `configmap` |
| `--non-interactive` | Skip interactive prompts (requires `--tenants`) | — |
| `--dry-run` | Show files that would be generated without writing, marking each existing one as written by init or not, and edited since or not (from the `.da-init.yaml` file ledger). Needs no `--force`, also in an initialised directory | — |
| `--force` | Re-run in an initialised directory: **rewrites every generated file**, including `conf.d/_defaults.yaml` and each `conf.d/<tenant>.yaml` (hand edits are lost). ⚠️ **Exception: it never rewrites an existing root `.gitlab-ci.yml`** — that may be the customer's own pipeline, so it is left alone on every run (and there is therefore no in-tool way to regenerate it); ⚠️ if an own file also declares a tenant this run was not asked for, `--force` is refused too (see above); ⚠️ **nor any conf.d carrier init did not write**: tenants your other files may declare, and defaults in another spelling, are still skipped and named, and a coexisting pair is still refused (see above); files edited since init wrote them are named in the summary. A file init wrote before that this configuration no longer generates (a dropped tenant, CI leg or deploy method) is removed if unchanged, and kept and named if edited; `--dry-run` lists them first. ⚠️ **With no `.da-init.yaml`** init owns no file: if a path it writes already holds one (a hand-written `conf.d/_defaults.yaml`, say), the run is refused, rc 1, nothing written, and overwriting needs `--force`; deleting `.da-init.yaml` does not get around this check | — |
| `-o, --output-dir <DIR>` | Output root directory. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | `.` (current directory) |
| `--namespace <NS>` | Kubernetes monitoring namespace | `monitoring` |
| `--da-tools-image <IMAGE>` | The da-tools image the generated CI pipelines and pre-commit config use; an empty value exits 2 | the image of the da-tools release running this init |
| `--config-source <SOURCE>` | Config source: only `configmap` is supported; `git` (GitOps Native Mode) is temporarily unsupported and exits 2 ([#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349)) | `configmap` |

**Examples**

```bash
# Interactive mode
da-tools init

# Non-interactive mode
da-tools init --ci github --tenants prod-db,staging-db --rule-packs mariadb,redis,kubernetes --non-interactive

# Dry-run
da-tools init --ci both --tenants db-a --dry-run
```

### Validate — Check schema, routing, cardinality and policy before a commit or PR

#### lint

Check tenant-authored Prometheus rule files against the platform governance policy (deny-list).

Each scan target (a positional) is judged once ([#3901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3901)): one that is not there, is an empty string (never the current directory), is a dangling symlink (whatever `--exclude` says), cannot be reached, or holds an entry that cannot be chosen (a dangling symlink, a directory that cannot be listed) is exit `2`, one line naming the path, the same with and without `--ci`. ⚠️ **Behaviour change**: a selected file that cannot be read or is gone after that judgement used to be one ERROR for that file (exit 0 without `--ci`); it is now exit `2`, naming the file. Content that is not UTF-8 or not valid YAML is still that file's ERROR.

**Purpose**: CI/CD lint check; the guard rail for Tier 3 custom rules before they reach the platform (see [Custom Rule Governance](custom-rule-governance.en.md) §4).

**Syntax**

```bash
da-tools lint <path...> [options]
da-tools lint --rule-pack-dir <DIR> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `<path...>` | One or more file or directory paths. The rule files under them are tenants': in `<dir>/<tenant>/`, the directory naming the tenant (a file given: its directory's name); see "Checks Performed" below |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--policy <FILE>` | Policy file (`custom-rule-policy.yaml`). Only the built-in policy's keys are taken (`denied_functions`, `preserved_labels`, `required_labels`, `isolated_label`, `max_range_duration`, `max_evaluation_interval`, `file_overrides`); any other key exits `2`, and a deployment policy key (`allowed_domains` …) is pointed to `--policy` of `generate-routes` / `validate-config` (⚠️ Breaking, [#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)). A malformed `file_overrides` entry exits `2` whether or not a file matches it (⚠️ Breaking, [#3977](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3977)); so does a top-level value of the wrong shape — a string where a list is, a duration Prometheus does not read (⚠️ Breaking, [#4061](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4061); the shape is in custom-rule-governance §4.1) | built-in policy |
| `--ci` | Exit 1 when there is any ERROR-level violation; exit 2 when no file is selected (see below) | false |
| `--migrated` | The scan paths hold `migrate`'s output (`.migration/migrated/`): its alerts may write `da_migrated="true"`. Without it, a rule that writes `da_migrated` is an `ERROR` ([#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)). Not with `--rule-pack-dir` | false |
| `--rule-pack-dir <DIR>` | Take the rule packs of a rule-packs directory as declared (`_lib_consumer_read.rule_pack_files`: the top-level `rule-pack-*.yaml` / `*.yml`; the `threshold-registry.yaml` and `pack-catalog.yaml` beside them are declared too; any other top-level YAML, suffix in any case, and a dangling symlink are named, exit 2). It is the one declaration of what in a rule-packs directory is a rule pack: `validate-config --rule-packs`, CI and the repo lints all go through it, with no hand-written `--exclude`. The declared platform packs (`_lib_consumer_read.PLATFORM_PACKS`, i.e. `rule-pack-platform.yaml`) are not linted: this policy governs tenant packs, and a platform alert has no tenant by design ([#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)). A selected pack that cannot be read (removed after the judgement, its mode) ⇒ exit 2, one line naming the flag and the file (⚠️ **behaviour change**: it used to be one ERROR, rc 0 without `--ci`; a file given as a positional path is still one ERROR, [#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)). Instead of `<path...>`; not with `--exclude` | — |
| `--exclude <GLOB>` | Leave out the files it matches (repeatable; an excluded file is not read). A pattern without `/` is matched against the file name, at any depth (`Chart.yaml`, `*-values.yaml`); a pattern with a `/` against the path relative to the directory given (`recipes/*`; for a file given as such, the path as given). Matched with Python's `fnmatch.fnmatchcase`: case-sensitive, and `*` also matches `/`. The same meaning in `lint`, `silencer-drift-check` and `onboard` (one function, `_lib_consumer_read.files_to_read`) | — |

WARNs are never escalated to ERRORs, and JSON output is not implemented yet; in CI use `--ci`, the output is one `ERROR:` / `WARN:` line per finding.

**Which files are read, and which rule files they hold** ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)): which files are read is decided by path — a file given is read as given (whatever its suffix), a directory given is walked recursively for `*.yaml` / `*.yml`, less the files `--exclude` matches. Every file chosen must read as a rule file or a Kubernetes manifest; nothing is judged "not a rule file, never mind" by its content: a plain rule file (a mapping with `groups`), the data values a ConfigMap (one in a `kind: List` included) declares as rule files, and a PrometheusRule's `spec` are all linted; a manifest kubectl reads that holds neither kind (a Deployment, say) holds no rule file. A file that is neither a manifest nor a rule file (a recipe, the registry, a `Chart.yaml`, a rule pack with `groups` misspelt, a manifest with no `kind`), a ConfigMap or PrometheusRule the API server would refuse (a `data` that is not a mapping, a `rules.yml:` one indent short under `data:` and so a top-level key, a PrometheusRule with a top-level `groups`), and a rule file the rule loader refuses are each a named `ERROR`; the first kind's message adds "if it is no rule file, leave it out with --exclude". A directory is walked with the suffix compared in any case (`.YAML`, `.Yml` count); a chosen entry that cannot be read (a dangling symlink, a non-regular file, a directory that cannot be listed; a dangling symlink given as a target or matched by a glob too) is named, exit 2, never skipped; no file or directory below the directory given whose name starts with `.` (judged on the path relative to that directory) is read, the rule the exporter reads conf.d by; the directory given and a file given as such are not judged by it (`.github/x.yaml` is read). So a Kubernetes ConfigMap mount (`..2024_01_01/r.yaml`, `..data -> ..2024_01_01`, `r.yaml -> ..data/r.yaml`) is read once and reported as `r.yaml`; a YAML file on a hidden path that no other path reads (a `.hidden/x.yaml`) is named and refused — give it as a target to read it, or leave it out with `--exclude`; two non-hidden symlinks to one file are each read. A symlink to a directory inside a walked directory is never followed (no loop, no walk out of the tree): one whose target is inside the tree with no hidden segment on its relative path (`current -> team-b`, a `loop -> .`) has its content read by the real path and is not named; one with a hidden name (`..data`) whose target is inside the tree is not named either, the files below it held to the hidden-path rule above; any other — a target outside the tree, one that does not resolve, or a non-hidden link whose target passes a hidden segment (a ConfigMap `items[].path` with a sub-directory, `team-a -> ..data/team-a`) — is named, asking for its target to be given instead, unless `--exclude` leaves it out; an `--exclude` that leaves none of the files found is exit 2 too, its message saying the exclusions removed them all; a file with no Kubernetes object and no `groups` (empty, comments only, `---` only, a List with no items) is refused as kubectl refuses it (`no objects passed to apply`). ⚠️ Breaking: YAML files on a hidden path below a directory given are no longer read, and one no other path reads is named and refused ([#3460](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3460)); a directory that also holds YAML that is no rule file needs `--exclude` (e.g. `da-tools lint my-rules/ --exclude 'templates/*'`); this repo's `rule-packs/` is linted with `--rule-pack-dir rule-packs/`. ⚠️ Known exception: a ConfigMap data value that neither reading reads (Kubernetes' YAML reading nor Prometheus' rule loader) is taken for a file that is no rule file (an Alertmanager markdown template, say), and is neither read nor reported; so a rule value broken so badly that neither reads it (a tab in its indentation, say) is not linted and not reported when it sits in a ConfigMap (a whole file that is a rule file is not judged this way: it is named).

**Checks Performed** (the built-in policy's values: [custom-rule-governance §4.1](custom-rule-governance.en.md#41-deny-list-rules); override with `--policy`)

- Denied functions (`denied_functions`; each name must be a function or aggregation Prometheus knows and has enabled, #4099)
- Results keep `tenant` (`preserved_labels`): whether each alert's result keeps tenant is judged on Prometheus' parse tree; `without(tenant)`, `sum by (a)`, an ungrouped `sum(…)` and other spellings that drop it are an `ERROR` ([#4098](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4098); the rules in [custom-rule-governance §4.1](custom-rule-governance.en.md#41-deny-list-rules))
- Required labels (`required_labels`)
- Tenant isolation (`isolated_label`): a rule file given as a path is the tenant's of its `<dir>/<tenant>/`; every selector matches `tenant="<tenant>"` by equality, tenant in `labels:` is only that tenant, and nothing writes tenant from elsewhere; `tenant="<tenant>"` on a metric whose series carry no tenant (kube-state-metrics' and the like) is an `ERROR` too, write `namespace="<tenant>", tenant=""` ([#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)); `--rule-pack-dir`'s platform packs are not judged (⚠️ Breaking, [#4136](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4136); the rules in [custom-rule-governance §4.1](custom-rule-governance.en.md#41-deny-list-rules))
- Range vector cap (`max_range_duration`); rule-group `interval` cap (`max_evaluation_interval`)
- Every alert of a tenant's rule file carries an `owner` and an `expiry` annotation, the expiry a `YYYY-MM-DD` date; missing, empty or written as a label is an `ERROR`, and the expiry is not compared with today (⚠️ Breaking: it used to be a WARN for a missing label, [#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275))
- No `da_migrated` label: every platform route (but the migrated shadow route) excludes it, and so does the source of every inhibit rule the generator writes or the repo's own base ships, so a rule writing it leaves the platform's routing; only `migrate`'s migrated alerts write it, as `"true"` (`--migrated`). Any other value, a recording rule writing it, or no `--migrated` is an `ERROR`; an expression writing it (`label_replace` / `label_join`, `count_values`, `group_left` / `group_right` with it) is an `ERROR` with or without `--migrated` (⚠️ Breaking, [#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355))

**Examples**

```bash
da-tools lint rule-packs/custom/          # rule-packs/custom/db-a/*.yaml are db-a's rules
# In CI always pass --ci: without it, even ERROR-level violations exit 0
da-tools lint --rule-pack-dir ./rule-packs --ci
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | No ERROR-level violations. ⚠️ **Without `--ci`, ERROR-level violations still exit `0`**; WARN level never affects the exit code |
| `1` | ERROR-level violations found, in `--ci` mode (an unreadable rule file or one with broken YAML is recorded as an ERROR too) |
| `2` | Caller error: `--policy` was supplied but is unusable (not a file / unreadable / not UTF-8 / not valid YAML / top level not a mapping; one line naming the flag and the path). ⚠️ **Behaviour change** ([#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)): a top level of `[]`, `0`, `""` or `false` used to read as "no override", linting against the built-in policy at rc 0; an empty file (or only `~`, or comments) is still no override; a scan target does not exist (the message names it, #1618); with `--ci`, no file selected (no `*.yaml` / `*.yml` in the directories, only platform packs under `--rule-pack-dir`, …; ⚠️ **behaviour change**: it printed `No YAML files found` at rc 0, [#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462); without `--ci` it is still 0). ⛔ Do not go green by dropping `--policy` or the path — that silently lints against the built-in policy, or treats an unscanned target as clean |

---

#### analyze-gaps

Compare custom rules with Rule Pack, find duplicates/gaps.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Purpose**: Evaluate Rule Pack coverage; decide if custom rule can be deleted.

**Syntax**

```bash
da-tools analyze-gaps (--tenant-config <FILE> | --config-dir <DIR>) [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--tenant-config <PATH>` | Single tenant config file (use `--config-dir <DIR>` for a whole directory). `--config` abbreviates no flag; it is an unrecognised argument (exit `2`, [#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)) |
| `--config-dir <DIR>` | Whole tenant config directory (either this or `--tenant-config`); reads the thresholds the exporter actually serves, see below |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `-o, --output <FILE>` | Also write the JSON report to a file. `-`, an empty value and the file this run's stdout already writes (e.g. `/dev/stdout`) are exit 2 (stdout already carries the report; for a file named `-`, pass `./-`); mode `0600`, set only on a regular file the caller owns ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | (none) |
| `--json` | Print only JSON on stdout | false |
| `--at <RFC3339>` | `--config-dir`: the instant an `expires:` is judged at; everything else is read over the whole UTC day. da-guard judges the value; one it refuses is exit 2, as is `--at` with `--tenant-config` or an empty value | now |

`--config-dir` reads the thresholds, and their values, that the exporter's `/metrics` actually serves for each tenant over the whole UTC day (through `da-guard served-values --schedules-only`, #2115, [#4027](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4027)), not at the instant it runs: the same tree gives the same result at any hour (only `expires:` follows `--at`). Which keys are listed is da-guard's answer: a key served in some part of the day, or time-boxed by `expires:` (served once it expires, perhaps); a scheduled key's day is listed segment by segment in `--json`'s `served` and marked `[scheduled: …]` in the text report; a key time-boxed by `expires:` also carries `expires` and `expired` (whether it has expired at `--at`); while it has not, the text report marks it `[until …]`, the answer holding until then. When `/metrics` cannot be gathered in part of the day (two rows giving one series, for instance), what is served then is not known: exit 2, an `ERROR` line naming the window, nothing judged. An inherited `custom_` threshold is listed; a key switched off with `disable` all day, or one with no default that is never served, is not. A file with no `tenants:` is not a tenant; stderr prints one `WARN` per such file; a file or sub-directory the exporter cannot read (no permission, a dangling symlink, a sub-directory it cannot list) ends the run with exit 2, the `ERROR` line naming the file (or directory) and the reason (`stat_error` / `read_error` / `walk_error` / `special_file`), except a symlink to a directory (the exporter never follows one; it is only skipped and does not change the exit code); whatever da-guard prints on stderr is passed on to stderr line by line, each line behind the prefix `da-guard|` (two leading spaces, one trailing); when the run ends because a file fails to parse or cannot be read, the `exit 3` in the da-guard lines below the `ERROR` line is da-guard's own exit code, this tool exits 2. Needs da-guard (shipped in the image; when running from the repo, via `$DA_GUARD_BINARY` or `$PATH`).

`--tenant-config` reads what the one file says, inheriting nothing from `defaults:` or any other file; with `tenants:` it lists each tenant under it, without one the file name (extension dropped) is the tenant id; a top level that is a list or a scalar exits 2 naming the flag and the path (an empty file is still a tenant with no keys, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)). It reads the way the exporter's yaml.v3 does (through `da-guard parse-tree`'s single-file mode, #2906): an unquoted `yes` is the string `"yes"`, a date is its source text in the `--json` `written`, and a tenant id `010` is `"010"`; a key written twice in one mapping (`123` and `"123"` are one key) or a file with more than one document exits 2 naming the file. It needs da-guard too.

Each `custom_` metric, with its prefix, any dimension selector (`{queue="tasks"}`) and the critical tier's `_critical` suffix taken off (`tier` in `--json` is `critical` or `warning`), is compared with the platform rule packs themselves (read through `da-read`; run in the repo, `$DA_READ_BINARY` or `$PATH`): which platform alerts read that metric and which threshold keys each compares against, with each key's unit and platform default from the threshold registry; the pack whose `metric_prefixes` the name falls under is the pack it belongs to. Names are not fuzzy-matched. When the rule packs cannot be read, or a pack the threshold registry declares is missing, the exit code is 2: "could not read" or "read only some" is never taken for "no alert reads it". ⚠️ **Behaviour change** ([#4519](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4519)): `metric-dictionary.yaml` and `--metric-dictionary` are removed, and the JSON fields changed (below).

**Output**

A text report: first the counts of three kinds (read by a platform alert, under a pack's `metric_prefixes` with no platform alert reading it, in no pack; falling under a prefix matches the name only and does not mean the pack scrapes that metric), then one entry each, e.g. `read by MariaDBHighConnections — mysql_connection_usage_percent (% of max_connections; platform default 80)`; a key without a platform default reads `no platform default: off until the tenant sets it`. A `custom_` value is in the raw metric's unit while a platform key may measure the same thing another way (a count vs a percentage), so the report ends by saying to compare before moving. With no `custom_` metrics in the tenant config it prints only `No custom_ metrics found in tenant configs.`. With `--json` it is an array with one entry per `custom_` metric, carrying `tenant`, `custom_metric`, `original_metric`, `tier`, `pack` (`null` in no pack), `coverage` (`read` / `pack-only` / `none`), `platform_alerts` (`[{alert, keys: [{key, unit, default}]}]`, a `null` `default` meaning no platform default); the value is named by its source: `served` from `--config-dir` (the day as a list of segments, each `{from, to, value, severity}`, one with no row `value: null` with da-guard's `reason` when it gives one, such as `disabled` or `value_unparsed`; `expires` and `expired` beside it for a time-boxed key), `written` from `--tenant-config` (as the file writes it). ⚠️ The former `current_value` is gone ([#4027](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4027)).

**Examples**

```bash
da-tools analyze-gaps --tenant-config ./conf.d/db-a.yaml
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success |
| `2` | Caller error: bad arguments; a `--config-dir` / `--tenant-config` path that does not exist (the message names the flag); the output path given to `-o/--output` cannot be written (#1641); an input file cannot be read (content not UTF-8 or not valid YAML; for `--tenant-config`, also a duplicate key or more than one document; the message names the file, #1654, #2906); a top level of the wrong type, one line naming the flag and the path (`--tenant-config` a list or a scalar — an empty file is still a tenant with no keys). ⚠️ **Behaviour change** ([#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)): it used to end at rc 0, as a tenant with no keys; the platform rule packs cannot be read (`da-read` not found, a rule pack refused, a pack the registry declares missing, #4519); under `--config-dir`, a file the exporter fails to parse and skips whole, or a file or sub-directory it cannot read (no permission, a dangling symlink; a symlink to a directory excepted; the `ERROR` line names the file and da-guard's stderr follows line by line, each line behind a fixed prefix, see the text above), a tree the exporter rejects, or da-guard not found / failing (#2115; `--tenant-config` too, #2906). ⚠️ The v2.9.0 image returns `0` for an input path that does not exist, treating it as having no `custom_` metrics <!-- image-caveat: v2.9.0 --> |

`walk_error` does not depend on whether the directory holds config files: any sub-directory under `--config-dir` that the running user cannot list (e.g. a `docs/` without permission, or `lost+found` when conf.d is the root of an ext4 volume and the tool runs as non-root) makes this tool exit 2; a directory whose name starts with `.` (e.g. `.git`) does not, as the exporter's load never enters it. Point `--config-dir` at a sub-path that does not contain that directory, or change the permissions so the running user can list it.

---

#### validate-config

One-stop configuration validation: YAML format, schema, routing, policy, version consistency.

**Purpose**: CI/CD gate check; verify config completeness before deployment.

**Syntax**

```bash
da-tools validate-config --config-dir <path> [options]
```

**Prerequisite: da-guard** ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115), [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)): every row reads conf.d through `da-guard parse-tree` (ADR-203 step 4); without a usable da-guard (none found, one that fails, one older than this tool) no row runs: the report is one `config_dir` FAIL row and the exit code is `2`, whatever the tree holds. The profiles row also reads the exporter's answer through `da-guard effective`; the `guard_errors` row also runs da-guard's own check (`da-guard --config-dir <dir> --format json`, [#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)); the policy_dsl row reads the tenants only when there are policy rules (`_policies` or `--policy-dsl`), and with no rules it PASSes as before (`No _policies defined — skipped`). The da-tools image ships it (`/usr/local/bin/da-guard`). To run `python3 scripts/tools/ops/validate_config.py` straight from the repo, first `make da-guard-build` (builds it from this checkout's Go source into `.build/da-guard`; needs Go) and set `DA_GUARD_BINARY=$PWD/.build/da-guard`, or put da-guard on `$PATH`; `make validate-config` knows two sources only: `DA_GUARD_BINARY` when set (used as is, nothing built), else a `.build/da-guard` it builds first (with no Go it prints an ERROR and exits non-zero).

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--config-dir <PATH>` | Tenant configuration directory |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--policy <FILE>` | **Path** to a policy YAML holding an `allowed_domains:` list (omit for no constraint). ⚠️ Breaking ([#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)): judged and read once before any row runs (the resolver `generate-routes --policy` uses) — a file that cannot be read, is not a mapping, is no usable policy, or asks for a newer `min_generator_version` exits `2` with stdout empty under `--json` (it was a caller-error routes row with the report kept); only the deployment policy's three keys are taken, and the lint policy goes to `--lint-policy`. ⚠️ A supplied value that cannot be used now exits 2 instead of being skipped — not a file, unreadable, not UTF-8, not valid YAML, or not a mapping at the top level (#1556); so does a file with no `allowed_domains` key (empty, comments only, misspelled key) or a list with a non-string entry — write `allowed_domains: []` to say "no constraint" explicitly (#1649). Its `min_generator_version` follows the same rule as `generate-routes`: when this tool is older, the run exits `2` ([#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)). Only the routes row judges by this policy: when every blocking error of that row is an allowlist refusal, the suggested fix is to add the receiver's host to `allowed_domains` in this file, or to correct the tenant's receiver URL ([#3208](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3208)). ⚠️ **Behaviour change ([#3303](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3303))**: the `policy` row is gone — it re-picked the routes row's warnings by substring (`domain` / `allowlist` / `blocked`), so any non-blocking routing warning whose text contains one of them (e.g. the clamp WARN of a tenant `domain-a` or `blocked-a`) was taken for a FAIL; such a tree with `--policy` now exits `0` instead of `1`, and `--json` has no `policy` row. A real allowlist refusal already fails the routes row, so its exit code does not change. ⚠️ The v2.9.0 image still has the old behaviour | (unrestricted) <!-- image-caveat: v2.9.0 --> |
| `--rule-packs <PATH>` | Path to the `rule-packs/` directory for the custom rule lint; its files are chosen by the declaration `lint --rule-pack-dir` uses (top-level `rule-pack-*.yaml` / `.yml`; any other YAML is named and the `custom_rules` row FAILs; [#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)). ⚠️ A supplied value that cannot be used exits 2; **omitting it removes the `custom_rules` row from the report entirely** (#1556) | (check not run) |
| `--lint-policy <FILE>` | The custom-rule lint policy file, handed as it is to lint's `--policy` (lint judges and reads it; this tool does not); read only with `--rule-packs` — alone it exits `2`. When lint refuses it (unreadable, not a mapping, a key the lint policy does not have) the `custom_rules` row is a caller error, exit `2` ([#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797); the lint policy used to share `--policy` with the deployment policy: one file, two readings) | the built-in lint policy |
| `--policy-dsl <FILE>` | Path to a standalone Policy-as-Code DSL file (top-level `policies:` key). ⚠️ A supplied value that cannot be used exits 2 (same five shapes as `--policy`); before the fix its output was byte-identical to passing no flag at all (#1556). The path and UTF-8 are judged before any row runs and the file is read once: unreadable or not UTF-8 exits `2` with stdout empty under `--json`; the content (YAML, top level, rules) stays the `policy_dsl` row's to judge ([#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797): the same file was read twice, and gone at the second read it read as "no rules" or a traceback) | (only `_policies` in `_defaults.yaml`) |
| `--version-check` | Also run the version consistency check | false |
| `--json` | Output results as JSON (for CI consumption) | false |
| `--strict` | Passed to the `routes` row: the row is judged as `generate-routes --validate --strict` (which violations go from WARN to FAIL: `--strict` under [generate-routes](#generate-routes)) | false |

**Checks Performed**

- YAML file usability (parses, decodes as UTF-8, mapping at top level). ⚠️ **The last two landed after v2.9.0**: on the image you have, a non-UTF-8 file or a non-mapping top level raises a traceback with zero bytes on stdout <!-- image-caveat: v2.9.0 -->
- **Quoting of string fields** (`yaml_quoting`): FAIL when yaml.v3 reads a value in a field the JSON Schema types as a string (enum included) as a boolean, number, timestamp or null — every reader of conf.d reads it that way, through `da-guard parse-tree` ([#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)), and the verdict is the tag parse-tree gives the value: `channel: 1e3` is the float 1000, `name: 2024-01-02` a timestamp; `channel: yes` is the string `"yes"` and is not reported (quoted or not, the value read is the same). Each finding names the file and the field path (parse-tree gives no line); the fix is to quote the value, with no tag (`channel: "1e3"`). Tenant thresholds are string fields too, so `mysql_connection_usage_percent: 70` is reported — write `"70"`. A YAML 1.1 boolean word (`yes` / `no` / `on` / `off`, quoted or not) in a field that takes a boolean is listed as WARN: it is a string, which the field refuses (the `json_schema` row FAILs too) — write `true` / `false`. A tag yaml.v3 cannot apply, such as an explicit `!!bool yes`, makes the whole file unreadable, which the `yaml_syntax` row reports. Tenant files are held to `tenant-config.schema.json`, `_defaults*` files to `platform-defaults.schema.json` (whose `_routing_defaults` / `_routing_enforced` follow the tenant schema's routing definitions); the `tenants:` block of a ROOT platform file (any `_` file at the conf.d root the exporter reads: `_defaults*`, `_profiles.yaml`, …) is held to `tenant-config.schema.json` as well ([#2743](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2743)), and each profile's `_custom_alerts` in its `profiles:` block to that schema's `customAlertList` ([#3647](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3647)); other `_*` files are not read. Which values are not strings is yaml.v3's tag and which fields are strings is the schema's (#2164). A field the schema types as numbers only (today `min_events`) must be written in plain decimal: `0x10`, `010`, `1e1`, `+5` are rewritten to `16`, `8`, `10`, `5` on the way to the exporter's readers, and that field is judged by its text, so the same row FAILs, the line giving the fix (`min_events: 16`); the verdict is again parse-tree's tag plus the schema's field type, with no list of spellings ([#3764](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3764)). ⚠️ **Not present in the v2.9.0 image** <!-- image-caveat: v2.9.0 -->
- **JSON Schema** (`json_schema`, [#2695](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2695)): tenant files against `tenant-config.schema.json`, `_defaults*` against `platform-defaults.schema.json` and `_routing_profiles.yaml` against `routing-profiles.schema.json`; each `tenants.<id>` entry of a ROOT platform file (any `_` file at the conf.d root the exporter reads: `_defaults*`, `_profiles.yaml`, …) is held to `tenant-config.schema.json`, the definition a tenant file is held to, because the exporter and the route generator merge it as that tenant's own values — named like `_defaults.yaml: … @ /tenants/<id>/_routing/group_by` ([#2743](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2743)); in the same files, each profile's `_custom_alerts` in the `profiles:` block is held to `tenant-config.schema.json`'s `customAlertList`, because it is the list a tenant bound to that profile is served — named like `_profiles.yaml: … @ /profiles/<name>/_custom_alerts/…` ([#3647](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3647); a nested platform file's blocks are read by no plane and are not judged). All of this by calling the verdict of `scripts/tools/lint/check_confd_schema.py` rather than a second copy of it. A violation is FAIL, exit code `1`; each finding names the file, the reason and the field path after `@` — e.g. `_routing.group_by: alertname` (a list is required) or a misspelt key under `_routing_defaults`. The values judged are the ones yaml.v3 reads (through `da-guard parse-tree`, [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)), so `yes` (a string) in a field that takes a boolean FAILs this row. A value already listed by `yaml_quoting` is judged here as if it were quoted, so it is not reported again as a type error and `mysql_connection_usage_percent: 70` appears under `yaml_quoting` only; a value that is wrong even quoted is still reported, e.g. `group_wait: 30` (`"30"` has no unit) or `_silent_mode: true` (`"true"` is not an allowed value). The da-tools image carries the Python package `jsonschema` and `check_confd_schema.py`, so in the image this row gives PASS or FAIL ([#2744](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2744)). Run straight from a repository checkout whose Python lacks `jsonschema`, the row is **WARN** (exit code unchanged) with the detail `Not checked against the JSON Schema: …`: the row gave no verdict. A schema file that cannot be found is FAIL, `caller_error: true`, exit code `2`, as for `yaml_quoting`. ⚠️ **Not present in the v2.9.0 image** <!-- image-caveat: v2.9.0 -->
- **Routing** (`routes`): this row is `generate-routes --validate`, run with the `--policy` and `--strict` you gave. When that command exits `0` the row is PASS (WARN when it printed a warning), `1` is FAIL, `2` is FAIL with `caller_error: true`; the details are what it printed. What it judges and what blocks: [generate-routes](#generate-routes); the shared key verdict it reports: "Keys no reader reads" below. The row's advice follows its details: routing advice for the routing lines, key advice for the `key verdict:` lines, both when it has both. The other rows are checks added beside it. ⚠️ The v2.9.0 image has one more row, `schema`, and reports WARN for a tree whose tenants generate no route and no inhibit rule <!-- image-caveat: v2.9.0 -->
- Custom rule lint (deny-list over `rule-packs/`) — **only when `--rule-packs` is given**
- Profile references (does a tenant's `_profile` bind a profile): the verdict is the exporter's own (`da-guard effective`'s `profile`, [#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)); tenants are read from the whole tree, a tenant in a subdirectory included, and a profile defined in the `profiles:` of any root platform file counts (not only `_profiles.yaml`). `_profile` is read as written plus inherited: one written in the tenant's own entry (its tenant file, or a root platform file's `tenants:`) that binds nothing is reported as an unknown profile; one inherited from a `_defaults.yaml` is reported as binding nothing (the exporter binds no profile from a defaults file), naming that file. A file with no `tenants:` is not a tenant: the row names it in its details (`not a tenant: <file>: …`, so `--json` carries it too) and its status does not change. A file the exporter drops or cannot read, or a tree it refuses, makes the row FAIL with da-guard's reasons; no da-guard, or da-guard failing itself makes it FAIL with exit code `2` (a `--config-dir` with no config file at all never reaches this row: it is refused with `2` before any check runs, named, with no report — see the exit codes below, [#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755)) (`1` when the `yaml_syntax` row names other unusable files (its `unusable_files`), as for a missing da-guard; [#2725](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2725)). da-guard failing itself means: it cannot be run (e.g. not executable), exits with a code the subcommand never uses, writes output that is not its JSON or lacks a field this tool reads (e.g. `skipped`), or does not accept the subcommand and flags this tool runs (e.g. a released v2.9.x has no `effective`) — the last judged by the exit code of the same arguments plus `-h`, with no file written and its stderr not read. For these the advice is to use a current or rebuilt da-guard (`make da-guard-build`), not to edit the config. ⚠️ Known limitation: a da-guard subcommand that itself times out or is killed by a signal (e.g. OOM) is not in this list; the row is still attributed to the config tree, exit code `1`. When the subcommand has already exited 2 and the version probe that follows (`-h`) times out or is killed, it is reported as too old (exit code `2`). A threshold profile that writes a routing-layer key fails the row, exit `1`, one line per (file, profile, key); the verdict is the route generator's own [`routing_in_unread_location`](#guard) (`_grar_parse._unread_routing`, the ones inside a profile; which keys and why are in that row; before [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) da-guard's finding of that name), so it covers the `profiles:` of every root platform file and profiles no tenant elects, in a tree with no tenant too ([#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914); it used to be a WARN for `_profiles.yaml` only). A generator that cannot read the tree fails the row, saying this was not checked (never read as "no finding"). Whether a reader reads a `_` key in a profile is not this row's to judge; the shared key verdict on the `routes` row reports it, from the registry's profile layer, whether or not a tenant binds the profile or its own value shadows the profile's (`_custom_alerts`, `_silent_mode` and `_metadata` are read in a profile and not reported; a `_profile` in a profile never takes effect and is reported; [#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)). ⚠️ The other profile STRUCTURE checks (a profile that is not a mapping, an empty profile: WARN) and the `N profiles defined in _profiles.yaml` count still read `_profiles.yaml` only. ⚠️ The v2.9.0 image reads each tenant file's own `_profile` only, and knows only `_profiles.yaml`; its row WARNs on any `_` key in a profile (`_custom_alerts` included), and it has no `unread_keys` row <!-- image-caveat: v2.9.0 -->
- Version consistency — **only when `--version-check` is given**
- Policy-as-Code DSL evaluation (`_policies` in `_defaults.yaml`, or `--policy-dsl`); rules the engine cannot read as written (see exit code `2` of `evaluate-policy`, #2961) evaluate nothing: from `_defaults.yaml` this row FAILs, exit 1; from the `--policy-dsl` file, top-level keys other than `policies:` included, it is a caller error, exit 2; a rule reads the same values as `evaluate-policy` (thresholds as `/metrics` serves them, see that section, #2115), and when the tenants cannot be read this row FAILs with da-guard's reason (exit code `2` for no da-guard, or da-guard failing itself — `1` when the `yaml_syntax` row names other unusable files (its `unusable_files`) — as for Profile references). When `/metrics` serves no threshold at all (e.g. no root `defaults:`), or a threshold value is configured but not served (served-values' `unserved`), the details say so on a line of their own; the verdict is unchanged, threshold rules compare only what `/metrics` serves ([#2725](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2725))
- **Tenant declaration uniqueness**: FAIL when one tenant id is declared by **two files**. ⚠️ The exporter answers that state by **rejecting the entire config dir** (`DuplicateTenantError`), so the consequence is not "that one tenant loses alerting" — **every tenant in the tree does**, at deploy or restart time, after CI has passed. The usual cause is an editor leaving a `db-a.yml` beside `db-a.yaml`, but the predicate is "one id, two files": `archive/db-a.yaml` is caught the same way (#1577). ⚠️ **Not present in the v2.9.0 image**: the same tree reports `Result: PASS` / exit 0 there <!-- image-caveat: v2.9.0 -->
- **Tenant file name** (`tenant_file_name`, [#3157](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3157)): a tenant file's name (without `.yaml`/`.yml`) must be the one tenant id it declares under `tenants:` — tenant-api takes a tenant's id from the file name, the exporter from `tenants:`, so `es.yaml` declaring `es-prod` is one tenant under two ids (RBAC, audit records and portal links do not match its metrics, and tenant-api refuses writes to it as `id_mismatch`). FAIL, exit 1, one line per file naming the declared id and the name to rename it to; a file that declares several tenants also FAILs, with advice to split it into one file per tenant. Files are selected as the exporter selects them: the whole tree (a file in a sub-directory is held to its own name), `_`- and `.`-prefixed files skipped; a file that declares no tenant is not compared; the comparison is case-sensitive. ⚠️ **Stricter**: a tree whose file names differ from their tenant ids passed before; rename each file to `<id>.yaml` (the declared id is what `/metrics` already uses). ⚠️ **Not present in the v2.9.0 image** <!-- image-caveat: v2.9.0 -->
- **Root defaults** (`root_defaults`): checks `defaults:` in the **root** `_defaults.yaml` the way the exporter decodes it, and judges two things itself. First, the structure: **a mapping or a list** as a value makes the exporter **drop the whole file** — every platform threshold, and the file's other top-level keys such as `state_filters:` (da-guard exits 3) — a FAIL; **an empty value** (`k:`, `~`, `null`) FAILs as having no value. Before [#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518) it was served as a 0 threshold; what it changes now depends on the rest of the tree (another spelling, `optional_overrides:`, a `<<:` merge), and this row does not judge it. The verdict on the structure is the one the `deprecate` carrier health check uses (#1414). Second, routing: a routing key under `defaults:` (`_routing` or one starting `_routing_`, the keys the route generator reads by name) FAILs whatever its value; a spelling with the `_routing` prefix that is no routing key, such as `_routingProfile`, is da-guard's (below). `defaults:` is for numeric thresholds; routing defaults go in the top-level `_routing_defaults:` block. ⚠️ A `_routing` mapping there costs more than routing: the exporter reads the root `defaults:` as numbers only, so it drops **the whole block — every platform threshold** — while the load still reports success; and the route generator never reads `defaults:` either. This row no longer judges any other `_` key under `defaults:` ([#4031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4031); it was a WARN, #3045): a key the registry does not list, and `_metadata`, which the merge drops, are the key verdict's error on the file in the `routes` row, with or without a tenant inheriting it (for example `unread … (merge_dropped) — no tenant`); a key the registry lists is below. A `_defaults.yaml` in a subdirectory is not judged by this row (#2291). Three more things da-guard reports as errors are the `guard_errors` row's, not repeated here ([#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)): a scalar the exporter does not read (`abc`, `false`, `0x10`, `.nan`, `NaN`, a boolean, a date, `70:critical` …; it refuses that key alone and the file loads — `root_default_refused`), a `_` key the registry lists under `defaults:` (`_expected_exporters`, `_silent_mode`, `_severity_dedup` and the like; the value reaches no tenant while `/effective` shows it as inherited — `root_defaults_reserved_key`; the fix depends on the key: one that is read goes in each tenant's own entry, while one no reader reads (such as `_routingProfile`) or a `_state_<f>` whose filter the root `state_filters:` does not declare is deleted, or the filter declared, [#4031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4031)), and a root carrier with no `defaults:` mapping whose top level holds keys the merge takes (`root_defaults_unwrapped`). ⚠️ **Not present in the v2.9.0 image** <!-- image-caveat: v2.9.0 -->
- **da-guard's errors** (`guard_errors`, [#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)): runs da-guard's own check (`da-guard --config-dir <dir> --format json`, its `report.findings`) and FAILs on every finding with `severity: error`, whatever its kind — da-guard is the one source of the severity, and an error kind da-guard adds later is one here too; warnings are not this row's. One line per finding names the kind, the field (the key; some kinds prefix it with `<file>:`), the tenants it affects and da-guard's message; findings that differ only in the tenant (the same kind, field and message — e.g. one key in a subtree `_defaults.yaml` that every tenant below it inherits) are one line listing the tenants (`(+N more)` past five). What each kind means and how to fix it: the finding tables under [`guard`](#guard). da-guard's exit code: `0` PASS; `1` FAIL; `3` (files the exporter's load drops or cannot read) FAIL, naming them with da-guard's stderr, the error findings in the rest of the tree listed as usual; `4` (routing or domain policy in the tree, which da-guard does not judge and the `routes` row does) is **not a FAIL**, the PASS says so; `2`, and a da-guard that cannot be used (missing, too old, output that is not its JSON), follow the `profiles` row: a FAIL, a caller error (exit `2`) for a missing, too old or broken binary. ⚠️ **Behaviour change ([#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387))**: this row replaces the rows that each copied one da-guard finding by hand — `values_not_served` (`value_not_served`, `custom_alert_duplicate_series`, `custom_alert_rejected`), `defaults_wrapper` (`defaults_toplevel_ignored`), `schedule_null` (`schedule_null_value`), `custom_alert_cap` (`custom_alert_over_cap`), and the part of `root_defaults` for `root_default_refused`, `root_defaults_reserved_key` and `root_defaults_unwrapped`; those rows are gone, and a `--json` consumer reads `guard_errors` instead. A da-guard error no row copied before FAILs now too, so the same tree goes from exit `0` to `1`: e.g. a threshold key a subtree `_defaults.yaml` writes that the root does not declare (`subtree_default_undeliverable`), a reserved key in a subtree `_defaults.yaml` (`subtree_default_reserved_key`), `cardinality_exceeded`, `metrics_not_gatherable`. ⚠️ **Not present in the v2.9.0 image** <!-- image-caveat: v2.9.0 -->
- **Keys no reader reads** (on the `routes` row, [ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md)): the `routes` row (`generate-routes --validate`) reports the shared verdict (`da-guard key-verdict`, the same verdict as `da-tools explain-keys`) on whether some reader reads each key of each tenant in any part of the day; the verdict does not depend on when the check runs, only whether an `expires:` has passed is read at the run's instant ([#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835), [#3883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3883)). One line per problem, after `key verdict:`, naming the file, the severity (`error` / `warning` / `notice`), the kind (`unread`, `disable_noop`, `disable_cascade`, `value_unread`, `dead_entry`: a schedule entry never served, #3502; `schedule_unread`: a reserved key written with a window or expiry its readers ignore, #3834; `series_collision`: two keys of one tenant giving one series, [#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198), which `validate-config` reports in `guard_errors` as `metrics_not_gatherable` instead, not on this row), the key, the reason and the tenants it reaches; a sibling (`_critical`, dimensional key) a base's `disable` switches off with it is read by the exporter, which switches it off; when the tenant's own file writes it, it is a `disable_cascade` warning naming the base, and an inherited one is no finding ([#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)); the same problem in a platform file or profile is one line. A key no reader reads is an `error` wherever it is written — a tenant file, a profile, a subdirectory `_defaults.yaml` or a root platform file's `tenants:` — except a key unread only because its `disable` switches nothing off (`disable_noop`, a `warning`) and a `_state_<filter>` naming a filter the platform does not declare (a `notice`) ([#3394](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3394)). A key some reader reads but whose value the exporter does not read is `value_unread`, with the reader's own reason (a fixed sentence that never carries the value, [#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)): a word `_silent_mode`, `_state_<filter>` or `_severity_dedup` does not know, a `_metadata` field the exporter does not know (Go's `TenantMetadata` decides) or a value that does not decode, a `_profile` naming no profile. It is judged in the file and layer that writes it, never on a merged value. In a tenant file it is an `error`; in a profile or a root platform file's `tenants:` it is a `notice`, a profile's naming the tenants that bind it without charging it to them ([#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)); the exceptions are an unreadable `_expected_exporters` and a `_metadata` still writing `db_type`, an `error` in every layer. A `_` key in a profile is also judged directly from the registry's profile layer, not through tenants: reason `unregistered` (the registry does not list it), `retired` (a retired key) or `not_read_in_profile` (listed, but not read in a profile, e.g. `_profile`), the same whether or not a tenant binds the profile, with the tenants that bind it, or `no tenant` when none does; a routing-layer key in a profile (such as `_severity_dedup` or `_routing_defaults`) FAILs the `profiles` row and is reported on the `routes` row too ([#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)). A key a bound profile writes that only `optional_overrides` declares, with no platform value (the exporter does not fill it in), is `unread` with reason `profile_not_filled` at error, on the profile file. A threshold key of a profile no tenant binds is not judged (whether it gets a row is measured on a tenant): each such key is one `notice` (kind `profile_not_judged`, reason `profile_unbound`) that blocks nothing and only tells "not judged" from "judged and fine" ([#3395](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3395)). A tenant file's (a name not starting with `_`) top-level key other than `tenants` (a flat threshold, `defaults:`, `optional_overrides:` …) is no tenant's and no reader reads it: one `unread` per key (error, reason `tenant_file_top_level`), on that file, with `no tenant` ([#3671](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3671)). A reserved key a sub-directory `_defaults.yaml` writes in its defaults, which the exporter does not apply (the schedule form included, e.g. `_silent_mode: all`): one `unread` per file and key (error, reason `subtree_default_reserved_key`), on that file, naming the tenants that inherit it; the same set as da-guard's main check's finding of that name ([#3881](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3881)). A `_` key the registry does not list, or `_metadata`, which the merge drops at every level, under the root `_defaults.yaml`'s `defaults:`: one `unread` per key (error, reason `unregistered` or `merge_dropped`), on that file, naming the tenants that take its value, or `no tenant` when none does — always so for `_metadata` (the merge drops it), and for a tree with no tenant or one whose every tenant overrides the key ([#4031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4031)). **It blocks** ([#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)): an `error` FAILs the `routes` row with exit 1; `warning`s alone make it a WARN, and a `notice` leaves its status as it is. A verdict that cannot be given FAILs too, as tenant-api refuses a write it has no verdict for: exit 2 when da-guard itself fails, exit 1 when the tree's content stops it (such as rules Policy-as-Code refuses). A tree with only routing settings has no threshold key and does not fail for lacking a root platform file. A sharded team's directory alone has no root platform file: validate the assembled directory. When the platform declares nothing (no `defaults:`, or `defaults: {}`, and no `optional_overrides:`), every threshold key is reported unread (except the thresholds the platform ships armed, built into the readers and judged read, and a dimensional key whose labels the root `dimensions:` declares, and its base: the dimensional key is served, and a `disable` of its base turns it off), and the `routes` row's advice becomes "add the platform declaration, do not delete the keys". It also prints the exporter's two checks on tenant keys (`key_checks`): a dimensional key's `version` label that fails the exporter's check, and a key written in a retired spelling (#1231 rename); each line names the metric and the key's stand-in, never the key as written (#3703). ⚠️ **The v2.9.0 image does not have this check** <!-- image-caveat: v2.9.0 -->
- **Platform default-armed thresholds** (`platform_defaults`, [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)): the readers of conf.d carry the thresholds the platform ships armed (the keys the threshold registry marks `arming: default`) and the platform's values built in, beneath the root `_defaults.yaml` ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11); this row says, key by key, what your tree does with them. The first line names the built-in table by its digest: the exporter, tenant-api and da-tools are released on lines of their own, and they hold the same table when the digests are equal. Then one line per key: `builtin` — the root `defaults:` gives it no value (not written, written as `null`, or written as a value the exporter cannot read), so the built-in layer gives the platform's value, with the number of tenants `/metrics` serves that value (those that write nothing, write `null`, or write a value that cannot be read and falls back; not those that set a number or `disable` in a sub-directory, a profile or their own file; the tenant value's default is read, not its time windows or `expires:`); `overridden` — the root gives it a number, shown with the platform's value; when the two are the same, noted as a copy that pins today's number and that, deleted, follows the platform's later recalibrations (see [`migrate-builtin-defaults`](#migrate-builtin-defaults)); `opted_out` — the root writes it `disable`, inherited by every tenant with the whole family off, except where a sub-directory, a profile or the tenant gives it a value. Then one line per rule pack for the keys the platform ships no value for, which the built-in layer declares valued off (`arming: operator`, [#4163](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4163)): each key with how many tenants set a threshold or `disable` for it, of all — `0/N` means its alerts never fire for any tenant (a rule pack that is not deployed reads that way too: which rule packs are deployed is decided where the rules are deployed, not judged here); a number or `disable` the root writes for one is shown. Every answer is da-guard's (`da-guard effective`'s `builtin_defaults`, `off` included); this tool reads no registry of its own. A tree that does not write a default-armed key is the normal state: the key follows the platform's later calibrations. To use your own number across the platform, write it under the root `defaults:` (which also pins it); to switch it off for the whole platform, write `disable` under the root `defaults:`; for a sub-directory or a tenant, write `disable` there. **An explanation only**: PASS, never changes the exit code. When the root platform file does not read, the row is a WARN saying the built-in layer is withheld and no tenant gets a default row — the root may hold your overrides and opt-outs, and serving the platform's values then would switch on alerts you switched off. When it cannot be judged the row is a WARN saying "not checked": da-guard gives no answer (a da-guard older than this tool, with no `builtin_defaults`, included), or the exporter's load drops another file whole (its tenants are not counted). ⚠️ The v2.9.0 image has no such row <!-- image-caveat: v2.9.0 -->
- **Tier inversion across files** (`tier_inversion`, [#3691](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3691)): a tenant whose served critical threshold is not stricter than its warning one. Judged on what `da-guard served-values --schedules-only` serves each tenant, part of the day by part of the day, never on one file and never at one instant, so the time of day it runs at cannot change the verdict — only an `expires:` passing between two runs can ([#3877](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3877)); a profile's `<base>_critical` against a platform file's `<base>`, or a window against another layer's default, is judged too. What is compared, per `metric_key`, is the largest warning and the largest critical value the tenant is served in each part of the day (dimensional keys included), since every shipped threshold recording rule is `max by(tenant)` and that pair is what the alert compares. Which way is stricter is the shipped alerts' comparison (`direction` in `metric_observed_map.yaml`): `>` needs critical above warning, `<` below; equal counts as inverted. Judged only when shipped alerts compare both tiers (the map holds `<base>` and `<base>_critical` as entries of their own, with the same direction): a pack that normalises only the warning tier (e.g. `kafka_broker_count`) has no critical alert, so nothing to invert; the version-aware `container_*` the map defers are not judged either. A profile no tenant binds is not in the reading and not judged. One line per inversion (tenant, key, window, both values), at most 5 and "+N more" for the rest. **An inversion is a FAIL**: the critical fires first or together, and severity dedup then keeps the warning muted. A reading that cannot be had is a WARN saying "not checked"; so is a tree whose files the exporter's load drops (their tenants are not in the reading), naming those files. A part of the day `/metrics` cannot be gathered in (no tenant is served anything then) is not judged, and the last detail line names those parts of the day — also when the check runs inside one; a day `/metrics` cannot be gathered in at all judges nothing and is a WARN "not checked", not a PASS ([#3991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3991)). ⚠️ The v2.9.0 image has no such row <!-- image-caveat: v2.9.0 -->
- **Served keys no alert compares** (`no_alert`, [#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)): threshold keys the exporter serves in any part of the day that no shipped alert rule compares (the severities served are the whole day's too, read from `served-values --schedules-only`, so the time the check runs at changes nothing, [#3883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3883); a part of the day `/metrics` cannot be gathered in serves nothing and gives no severity, and the last detail line names those parts; a day it cannot be gathered in at all is a WARN "not checked", [#3991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3991)), for example a typo in the root `defaults:` (`mysql_connectoins`), or a `<key>_critical` whose rule pack has no critical tier. Judged by `metric_observed_map.yaml` (kept equal to the rule packs by `check_threshold_observed_map.py`; a retired spelling is looked up in the exporter's canonical spelling, a dimension key by its base, and a value written at critical (`"95:critical"`) as `<key>_critical`, marked `(served as critical)`); the version-aware `container_*` the map defers are not listed. One line per key (canonical spelling, no dimension part; the critical tier on a line of its own), naming the files that write it and the tenants it reaches, at most 5 each and "+N more" for the rest; the lines are therefore bounded by the keys the platform declares. **Advisory only**: a finding is a WARN at exit 0; a run that cannot judge (the `routes` row gave no key verdict, the map cannot be read) is a WARN saying "not checked" too. Only the shipped rule packs are seen, so a key only your own Prometheus rules read is listed as well and can be left as it is.

⛔ **The report's own rows are authoritative** (the `Total: N checks` line). This list previously carried an item called "Tenant name consistency" and **no check does that** — measured: a file named `hotel.yaml` declaring tenant `totally-different` passes all six rows at exit 0 — while four checks that do run were missing from it. The conditional rows above do not silently pass when their flag is omitted: the row is absent.

**Output**

Validation result summary (pass/fail list).

**JSON output (`--json`)**: stdout is exactly one JSON document whose top level is an **array**; each element is one row of the report (one check). Required keys are on every row; an optional key appears only when its condition below holds, and **when it does not, the key is absent** (not an empty array or `null`) — read optional keys with `.get()` / `// empty`, never by direct indexing.

| Key | Required / optional | Type | When it appears, and what it means |
|-----|---------------------|------|------------------------------------|
| `check` | required | string | Check name (`yaml_syntax`, `json_schema`, `routes` …; the rows actually printed are authoritative) |
| `status` | required | string | `pass` / `warn` / `fail` (lower case) |
| `details` | required | string[] | The row's detail lines; may be empty |
| `caller_error` | required | bool | This FAIL comes from the caller (paths, environment, a prerequisite tool), not the config itself, or from a conf.d tree whose shape the routing plane cannot use as input ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §9); exit code `2` is derived from it (see the exit-code table below) |
| `unusable_files` | optional | string[] | **Only on the `yaml_syntax` row**, and only when some file could not be read: the files that row names |
| `skipped_unusable_files` | optional | string[] | When some file could not be read, on **every other row that reads `--config-dir`**: this row's answer excludes these files. Rows that do not read the config tree (e.g. `versions`, `custom_rules`) do not get it |
| `skipped_nested_files` | optional | string[] | When the row's flat reader actually skipped files in subdirectories (see [Hierarchical conf.d](#hierarchical-confd) below) |
| `suggested_action` | optional | string | When `status` is not `pass`: the suggested next step |
| `docs_link` | optional | string | Always paired with `suggested_action`: URL of the relevant page |

⚠️ "Which files could not be read" lives under two keys: `unusable_files` on the `yaml_syntax` row, `skipped_unusable_files` on the other rows; on a healthy tree neither exists. The key set is pinned by `tests/shared/test_json_stdout_contract.py` — a key not listed above turns it red (#1653).

When `--config-dir` is not a directory, or no usable da-guard is there, no row runs: exit code `2`, stdout empty under `--json`, `ERROR: …` on stderr (⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it was a document with a single `check: "config_dir"`, `caller_error: true` row). A run where other rows carry `caller_error: true` is a partial answer: the document is printed, exit code `2`. ⚠️ On the v2.9.0 image this path leaves stdout empty <!-- image-caveat: v2.9.0 -->

**Examples**

```bash
da-tools validate-config --config-dir ./conf.d
da-tools validate-config --config-dir ./conf.d --policy ./policy.yaml
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | No FAIL (there may be WARNs — including a row that did not cover files in subdirectories, see [Hierarchical conf.d](#hierarchical-confd) below; read the `Result:` line) |
| `1` | Validation failed (one or more checks), or a file or directory below `--config-dir` (in a subdirectory) could not be read. ⚠️ An unreadable path passed on the command line (`--policy` / `--rule-packs`) is `2`, not this code |
| `2` | Caller error (arguments, paths, environment) — not a problem with your config; a conf.d tree whose shape the routing plane cannot use as input is this code too ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §9; see [Hierarchical conf.d](#hierarchical-confd) below). A `--config-dir` that does not exist, whose root da-guard cannot list, or that holds no config file: one line naming `--config-dir`, no report. `--rule-packs` is judged by `lint`: when it does not exist, cannot be listed or is empty, the `custom_rules` row is a `caller_error` and the run exits `2`, the report still printed, the row carrying lint's line (lint calls it `--rule-pack-dir`). ⚠️ Breaking ([#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755)): a root it cannot list and an empty or unlistable `--rule-packs` used to be `1`; an empty `--config-dir` used to be `2` with a partial report. ⚠️ The v2.9.0 image does not distinguish this code <!-- image-caveat: v2.9.0 --> |

##### Hierarchical conf.d

**Hierarchical `conf.d/` (config files in subdirectories)**: since [#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326) the `routes` row reads the whole tree, as the exporter does (the routing plane's hierarchical semantics: "Hierarchical conf.d" under `generate-routes` above); a tree the routing plane refuses (e.g. `_routing_enforced` in a subdirectory) makes the `routes` row FAIL, naming the file, with `generate-routes`' exit code (`2`). The read that is still **flat** is the Policy-as-Code row's lookup of the root `_defaults.yaml`, while the exporter reads the whole tree. When a row's read **actually skipped** files in subdirectories, that row **does not report PASS**: a PASS becomes WARN, and whatever its status it gains a line naming the skipped files (the first 5, the rest as `(+N more)`; the full list is that row's `skipped_nested_files` in `--json`). The lookup of the root `_defaults.yaml` (where Policy-as-Code takes `_policies` from) skips only the `_defaults.yaml` files in subdirectories. So whenever a subdirectory holds a `_defaults.yaml` (the standard ADR-201 tree), the Policy-as-Code row is WARN naming that file even with no `_policies` anywhere — "no policies" was concluded without opening it. Which rows are affected is observed at run time, not a hard-coded list; a row that answers without reaching a reader keeps its PASS. ⚠️ Not observed: a root file opened by name — `profiles`' structure checks read only the root `_profiles.yaml` (the tenants' `_profile` references are judged from the whole tree). The Policy-as-Code row evaluates its tenants from the whole tree ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)); what its line names is only that `_policies` in those nested `_defaults.yaml` files are not read — put `_policies` in the root carrier (or pass `--policy-dsl`). Do not flatten the tree or point `--config-dir` at a subdirectory: that drops the root defaults the tenants inherit. ⛔ **The exit code does not carry this signal**: WARN is still `0` — read `Result:` or `--json`, not the exit code, to learn whether every row covered every file (#1652). ⚠️ Not in the v2.9.0 image: the same tree reports `[PASS] routes  0 routes` / `Result: PASS` there <!-- image-caveat: v2.9.0 -->

---

#### config-diff

Compare what two config directories (conf.d) each render to, and output a blast radius report: which tenants each change reaches.

**Purpose**: GitOps PR review; a change to a platform file (`_defaults.yaml`, `_profiles.yaml`, a root `_platform.yaml`, routing defaults) is reported for the tenants it reaches too.

**Syntax**

```bash
da-tools config-diff --old-dir <path> --new-dir <path> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--old-dir <PATH>` | Old config directory (the base). Nothing at the path, or no config file in it: a first import, every tenant counts as added. Anything else it cannot use is exit code `2`, one stderr line naming the flag and the path: a regular file; a symlink loop (`ls` lists the entry; it used to read exactly as missing — a first import at exit code 1, [#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)); a dangling symlink, a path under a regular file, a directory that stats but cannot be listed (mode 0311, say) — all three used to be read as a first import at exit code 1 ([#3693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3693)); a directory there when it was judged but removed before it is read is exit code `2` too (it used to be read as a first import, [#3721](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3721)) |
| `--new-dir <PATH>` | New config directory (the PR). Missing, unlistable, or holding no config file: exit code `2`, one stderr line naming the flag and the path, no report (an unlistable one and one with no config file both used to be reported as `has no config file`, [#3693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3693)) |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--at <RFC3339>` | Instant at which schedules, silences and maintenance windows are read, the same on both sides and printed on the report; in CI pass the base commit's time (`git show -s --format=%cI <base>`) | now |
| `--format {markdown,json}` | Output format | `markdown` |
| `--json-output` | Same as `--format json` | false |

**What it compares** ([ADR-204](adr/204-config-diff-compares-rendered-output.en.md)): config-diff does not read the YAML itself. It runs, on each side, the two programs that turn conf.d into what runs, and compares their output:

- `da-guard served-values --at <time> --schedules --disable-effects`: what the exporter serves for each tenant (thresholds, severities, settings, state filters, custom alerts), and whether each `disable` changes what is served.
- The route generator `generate_alertmanager_routes.py --output-configmap`: the whole Alertmanager configuration. A route node is identified by its path of matchers, and its receiver, `group_by`, `group_wait`, `group_interval`, `repeat_interval` and `continue` are compared; so are receiver definitions and inhibit rules.

Both need da-guard (bundled in the image; in a checkout run `make da-guard-build` first, or set `DA_GUARD_BINARY`).

**Report sections**: Not Computed / Not Compared (when a view has no result), Platform Settings, Tenants Added / Removed, Routing Changes, Custom Alert Changes, Tenant Setting Changes, Keys the Exporter Drops, Other Served Changes, and a threshold table (Threshold Changes). Each section lists a change once, followed by the tenants it reaches: the tenant when it is one, otherwise their count and the first 5 names (the rest as "(+N more)"), so a platform default that reaches 1000 tenants takes one line. Values come from the PR's files: outside the threshold table they are printed inside code spans, and in its cells `|` and line breaks are escaped; a receiver's credential fields are reported as changed with both values masked as `<redacted>`; the same value (a string or a number) in any other field (a YAML anchor / alias, or a copy) is masked too, and the report's head says in how many places. The whole value is matched, and a value of 8 characters or more is also masked inside a longer string; a partial copy, or one rewritten (case, URL encoding), is not.

**Change Classifications** (threshold table)

| Classification | Meaning | Impact |
|---|---|---|
| `tighter` | Threshold decreased | May increase alerts |
| `looser` | Threshold increased | May decrease alerts |
| `added` | New metric key | New alert coverage |
| `removed` | Metric key removed | Lost alert coverage |
| `toggled` | enable ↔ disable (whether the exporter switches the key off: served-values' `keys[].reason` `disabled`) | Enable or disable alert |
| `modified` | Complex value change | Manual review needed |

A threshold key the tenant writes but `/metrics` does not serve (served-values' `unserved`, e.g. its base is in no defaults carrier; a value switched off such as `disable` does not count) is printed in the table with `(not served)` after the value, and its JSON entry carries `not_served` (the sides it is not served on, `"old"` / `"new"`). A side the exporter switches off (served-values' `keys[].reason` `disabled`, however it is spelt, e.g. `OFF`; `disable:critical` on a threshold row is not a switch-off) is printed as `disabled`, and its JSON entry carries `disabled` (a list of sides too); the tool used to read the value itself ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)). A key served on one side and written but not served on the other is `added` when it starts being served and `removed` when it stops, even with the same number — that is the change that arms or disarms its alert ([#3022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3022)).

**Platform settings (top-level keys of `_`-prefixed files)**: the `_`-prefixed files on both sides (at any depth) are compared key by key, and each key whose value changed is listed under "Platform Settings". Which keys' effect can be compared, how the report groups them and which count towards the exit code are under [config-diff platform settings](#config-diff-platform-settings) below.

**The Custom Alert section is not a silencing verdict**: it reads the rows the exporter serves. `threshold` is `<value>:<severity>`, and an `op` / `window` / `for` change shows as a `recipe_id` change; a recipe no longer served is listed as removed, with a note read from served-values' `custom_alerts[]` ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)): no entry of that name is a deletion; every entry of that name with `status` `disabled` is marked **DISABLED (alert silenced)**; every one rejected for its threshold (`refused`: `non_finite` / `unparsed`) says so, and da-guard reports it as `value_not_served`; anything else (another field rejected, a da-guard too old to write `custom_alerts`, the tenant gone) still says a deleted, a disabled and a rejected recipe are not told apart.

**JSON output**: `schema` is `da-tools.config-diff/v1`, beside `at`, `exit_code`, `masked_by_value` (how many places outside a credential field held a credential's value and were masked), `views` (for `served` and `routes`, a `status` of `computed` / `not_computed` / `not_compared` and a `reason`), `tenants_added`, `tenants_removed`, `uncovered_files` (files with platform settings to review) and `platform_settings` (one entry per changed key, and one per file no reader reads or that cannot be read, with `key` null: `file`, `key`, `change`, `status`, `note`, `views`). `views` also has `platform` (parse-tree's reading), and `base_verdict` when the base side rendered (the base side's `da-guard key-verdict`; `not_computed` exits 2). `base_refused` lists the settings on the base side this version refuses (the verdicts that block the whole tree, such as a removed field; neither render reads them): `file`, `key`, `line`, `tenants`, `changed_tenants` (those of its tenants this report shows a change for); a whole file refused (one that does not decode, or root `_policies` that do not read) has empty `tenants`, and one that does not decode an empty `key`; the Markdown report's "Base Side Settings This Version Refuses" section shows up to 20. It only names them and does not change the exit code ([ADR-204](adr/204-config-diff-compares-rendered-output.en.md) §3, [#4600](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4600)). Every kind of change is one entry per distinct change with the tenants it reaches (`tenants`): `threshold_changes`, `setting_changes`, `custom_alert_changes`, `dropped_key_changes`, `other_served_changes`, `route_changes` (with `paths`), `receiver_changes` (with `receivers`) and `inhibit_changes`. A platform change that reaches many tenants is one entry. `disable_warnings` (also with `tenants`) lists each `disable` this change brings in that has no effect (`disable: noop`: taking it away changes nothing the exporter serves — often a misspelt key); one already in that state on the base side is not listed. The Markdown report has the matching section "`disable` With No Effect". A sibling switched off with its base's `disable` counts as switched off, not as "not served" ([#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)). It is a reminder: on its own it does not make the exit code 1 ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §8).

⚠️ The v2.9.0 image still behaves the old way: it compares the values each top-level tenant file writes itself, names platform files without comparing them, has no `--at`, and prints the old JSON without `schema` (`metric_diffs`, `profile_diffs`, ...). <!-- image-caveat: v2.9.0 -->

**Examples**

```bash
da-tools config-diff --old-dir ./conf.d-old --new-dir ./conf.d-new
da-tools config-diff --old-dir ./conf.d-old --new-dir ./conf.d-new --at 2026-10-10T03:00:00Z
da-tools config-diff --old-dir ./conf.d-old --new-dir ./conf.d-new --json-output
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | No configuration changes |
| `1` | Changes detected; or a platform setting to review (which ones count: [config-diff platform settings](#config-diff-platform-settings) below); or the base side's configuration is broken and does not render (that view is Not Compared, so the PR that fixes it is not blocked; see [exit codes when rendering fails](#config-diff-exit-codes-when-rendering-fails) below) |
| `2` | No result: a PR-side file cannot be read (stderr names the file and the exporter's or generator's own reason), either side's directory cannot be listed or the PR side has no config file (one line, named, no report), da-guard is missing or a tool failed, or bad arguments (for example `--at` that is not RFC3339, a file given as a directory). When a PR-side file cannot be read, da-guard is missing or a tool failed, the report is still printed and says which view was not computed (`da-guard parse-tree` failing is the Platform settings view not computed); an unexpected error in the tool prints one `ERROR:` line on stderr and no report |

> ⚠️ **`1` means "there are changes", not "it failed".** A CI step that calls
> this command bare will fail whenever the command is working correctly.
> In your own CI, handle it like this:
>
> ```bash
> rc=0
> da-tools config-diff --old-dir base/conf.d --new-dir conf.d > report.md || rc=$?
> [ "$rc" -le 1 ] || exit "$rc"
> ```

##### config-diff platform settings

Each top-level key of a `_`-prefixed file (`defaults`, `_routing_defaults` and so on) is called a "carrier". The two sides are compared key by key as `da-guard parse-tree` reads them; a change only to comments, indentation, quoting or key order is no change. Each is then looked up in this table (`RENDERED_CARRIERS` in `scripts/tools/ops/config_diff.py`); why it is split this way is [ADR-204](adr/204-config-diff-compares-rendered-output.en.md) §3.

| Carrier | Plane | Coverage | Why partial |
|---|---|---|---|
| `defaults`, `profiles` | exporter values | full | |
| `tenants` | exporter values, routing | full | |
| `_routing_enforced`, `routing_profiles` | routing | full | |
| `optional_overrides`, `dimensions` | exporter values | partial | the list or declaration itself is not served |
| `state_filters` | exporter values | partial | no renderer reads `reasons` |
| `_routing_defaults` | routing | partial | its `routes` is not applied |

Each changed carrier is one line (exit code 1 means at least 1; a view with no result still makes it 2):

| Situation | Listed as | Exit code |
|---|---|---|
| A plane that covers it shows a difference (see the report's other sections; which of them come from this key is not told apart) | `Rendered` | 1 |
| Fully covered, written where its reader reads it, no difference rendered: it really has no effect, for example a default every tenant overrides ([#2962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2962)) | `Changed, no effect on the renders that read it` | unaffected |
| Partly covered, no difference rendered: either it has no effect, or it lies in the part the comparison does not see | `Changed, but the renders show no difference` | 1 |
| Written where its reader does not read it: such as `defaults` outside a defaults file, or `tenants:` in a `_` file below the root; a `_` file no reader reads (one entry for the file, compared byte for byte) | `Not read where it is written` | 1 |
| Covered by no plane, including a new key not in the table: a platform `_custom_alerts` recipe, `max_metrics_per_tenant`, and keys such as `tenant_orgs` and `groups` in tenant-api's files (for these a value that is not a string is compared by its source text); a file that cannot be read (one entry for the file) | `Not compared` | 1 |
| Owned by a CI check and written where that check reads it: `_policies` in the root defaults file (`validate-config` checks it), `domain_policies` in `_domain_policy.yaml` (the generator's `--validate --strict` checks it) | `Checked by CI, not compared` | unaffected |

- Whether a key is read where it is written comes from the `rendered_by` parse-tree outputs for each key (which rendered result a change to it can alter). parse-tree itself failing, or its output lacking the field (a da-guard older than this tool), exits 2.
- `_policies` written anywhere else is listed as `Not read where it is written`; `domain_policies` written anywhere else makes the route generator refuse the whole tree, so the PR side has no routing result and the exit code is 2, with the reason naming the file.

Example one: add a root `_platform.yaml` holding `defaults: {cpu: 1}` (not a defaults file, so the exporter does not read its `defaults`). Exit code 1; the report lists:

```text
**:warning: Not read where it is written** (1)

- `_platform.yaml` `defaults` (added)
  - no render reads this key where it is written
```

Example two: the same file holding only `tenants: {}` (read here, but an empty block changes no rendered result). Exit code 0; the report lists:

```text
**Changed, no effect on the renders that read it** (1)

- `_platform.yaml` `tenants` (added)
  - read here by the renders that show it in full, which show no difference: the change has no effect on them
```

##### config-diff exit codes when rendering fails

Why it is split this way is [ADR-204](adr/204-config-diff-compares-rendered-output.en.md) §4.

| Situation | Exit code | Report |
|---|---|---|
| One plane fails to render on the PR side (whatever the base side does) | 2 | That plane says "not computed"; the other planes are compared as usual |
| The PR side has no conf.d, or no config file in it | 2 | No report; stderr names `--new-dir` |
| The base side's configuration is broken | 1 | That plane is listed as "not compared" **as a whole**, with the reason; a part that still renders is not compared either |
| The base side has no conf.d, or no config file in it (first import) | 1 | The base is taken as empty, and every tenant counts as added |
| Either side's directory exists but cannot be read (a symlink loop, for example) | 2 | No report; stderr names the path; not taken for a first import |
| The tool fails (on either side) | 2 | Says "not computed" |

Only three cases count as a broken configuration: served-values exits 3 (a file does not decode or cannot be read); served-values accepts the arguments but exits 2 (for example, one tenant declared in two files); the route generator refuses the tree. Anything else is treated as a tool failure (when in doubt, block): da-guard not found, output not in the expected format, a timeout, a crash.

---

#### drift-detect

Compare multiple config-dir directories (from different clusters or GitOps branches) and detect unexpected configuration drift. Uses SHA-256 manifests for directory-level comparison.

What is compared is the config files of each directory's whole tree (subdirectories included, [ADR-200](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)), listed from da-guard's index of that directory (the exporter's walk), keyed by the POSIX path relative to the directory: `eu/t.yaml` and `us/t.yaml` are two files, and a file moved between subdirectories is one removed and one added; `--ignore-prefix` matches the file name, at any depth; a suggested `cp` makes the target subdirectory first with `mkdir -p`. ⚠️ Before, only the top level was compared and files in subdirectories were only named on stderr, so two trees that differed only below the root reported no drift ([#4726](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4726)). Operator mode matches that path against a PrometheusRule's name plus `.yaml`, so a file in a subdirectory is only ever listed as missing from the cluster. Because the list is da-guard's, da-guard is required (`$DA_GUARD_BINARY`, then `$PATH`; the da-tools image ships one); without it the exit code is `2`. When any directory holds a path da-guard validation names, this tool refuses with `2` before comparing, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Usage**

```bash
da-tools drift-detect --dirs <DIR1>,<DIR2>[,<DIR3>...] [--labels <L1>,<L2>,...] [--ignore-prefix <PREFIX>] [--json] [--markdown] [--ci]
```

**Arguments**

| Argument | Description | Default |
|----------|-------------|---------|
| `--dirs <LIST>` | Comma-separated config directories (at least 2). Each item is judged on its own; an empty item (`a,,b`, a trailing `,`) is refused with `2`, and a space around an item is not stripped — it is part of the path (the rule of the URL list flags; ⚠️ Breaking, [#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751): an empty item used to be skipped and spaces stripped) | — |
| `--labels <LIST>` | Labels for each directory, paired with `--dirs` by position and under the same list rule (an empty item refused with `2`, spaces not stripped, [#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)) | `dir-1,dir-2,...` |
| `--ignore-prefix <PREFIX>` | File prefixes treated as expected drift | `_cluster_,_local_` |
| `--json` | JSON output | — |
| `--markdown` | Markdown report output | — |
| `--ci` | CI mode (exit 1 on unexpected drift) | — |
| `--mode <MODE>` | `configmap`: compare several directories (`--dirs` needs at least 2); `operator`: compare one local directory with the PrometheusRule CRDs in the cluster (`--dirs` takes exactly 1) | `configmap` |
| `--kubeconfig <FILE>` | kubeconfig path (operator mode only) | — |
| `--context <NAME>` | Kubernetes context name (operator mode only) | — |
| `--namespace <NS>` | Monitoring namespace (operator mode only) | `monitoring` |

**Examples**

```bash
# Compare two cluster configs
da-tools drift-detect --dirs cluster-a/conf.d,cluster-b/conf.d --labels prod-a,prod-b

# Three-cluster pairwise comparison, JSON output
da-tools drift-detect --dirs a/conf.d,b/conf.d,c/conf.d --json

# CI gate — fail on unexpected drift
da-tools drift-detect --dirs staging/conf.d,prod/conf.d --ci
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | No unexpected drift |
| `1` | CI mode: unexpected drift detected |
| `2` | Caller error: an empty `--dirs` item, any `--dirs` directory missing or one da-guard cannot list (`--dirs` and the directory named), a directory holding a path da-guard validation names, no usable da-guard, fewer than 2 directories in configmap mode, not exactly 1 directory in operator mode, `--labels` count not matching `--dirs`; in operator mode `kubectl` not on PATH, on PATH but not startable (no execute permission, `Exec format error`, a `#!` interpreter that does not exist; these used to be a traceback, [#3539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3539)), timed out (30s), was killed by a signal, exited non-zero (`kubectl`'s stderr is printed — its last 4000 characters when it is longer, which the output says — with control characters replaced by `?`), or returned output that is not JSON or not a list of objects (a `{"kind":"List"}` without `items` used to read as an empty cluster, exit code `0`); arguments argparse rejects |

---

#### evaluate-policy

Declarative policy engine — evaluate tenant configuration compliance using built-in DSL, zero external dependencies.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Usage**

```bash
da-tools evaluate-policy --config-dir <PATH> [--policy <FILE>] [--json] [--ci]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--config-dir` | Path to conf.d/ directory (required) | - |
| `--policy` | Path to standalone policy file (top-level `policies:` key) | `_policies` in `_defaults.yaml` |
| `--json` | JSON output | - |
| `--ci` | CI mode: exit 1 if any error-level violations found | - |

**Supported Operators**

`required`, `forbidden`, `equals`, `not_equals`, `gte`, `lte`, `gt`, `lt`, `matches`, `one_of`, `contains`

A list-valued field (`_expected_exporters`, `_metadata.tags`, `_metadata.groups`) is compared element by element. In a rule's **constraint** (the violation check), `equals` / `not_equals` / `matches` / `one_of` / `contains` must hold for **every** element, so a list cannot slip a value past the rule: `one_of: [mariadb, postgresql]` or `equals: mariadb` against `[mariadb, oracle]` is a violation; an empty list satisfies only `not_equals`. A **`when` condition** asks whether the rule applies: there `equals` / `matches` / `one_of` / `contains` hold when some element does (`when: {target: _expected_exporters, operator: one_of, value: [mariadb, postgresql]}` holds for `[mariadb, redis]`, so a multi-database tenant does not escape the rule), while `not_equals` still needs every element to differ. A one-element list reads as the scalar it stands for, so `equals: mariadb` holds for `_expected_exporters: [mariadb]`. An element of `_expected_exporters` is the **whole entry**: the per-cluster form `mariadb@east` is not `mariadb`, and `one_of: [mariadb]` does not accept it; there is no operator that compares by kind — write `matches: "^mariadb(@|$)"` for that. ⚠️ An existing rule whose `target` is `_metadata.db_type` must be rewritten to `_expected_exporters`: that field is removed ([#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)), and a rule that still names it as `target` or `when.target` is refused (see below). ⚠️ `tags` / `groups` used to be compared as the whole list rendered as one string (`['a', 'b']`), so `equals` / `not_equals` / `one_of` / `matches` / `contains` on them now give different results; a policy whose constraint uses `equals` / `contains` to ask "does it carry this tag" now requires every tag to equal / contain the value. Moving that test into a `when` condition, or switching to `one_of`, is not equivalent: a `when` only decides whether the rule applies and never produces a violation itself, and `one_of: [prod]` rejects `[prod, other]`. To require "the list holds `prod`, other values allowed", write `when: {target: _metadata.tags, operator: not_equals, value: prod}` with the constraint `{target: _metadata.tags, operator: equals, value: prod}`: the `when` holds when no element equals `prod`, and the constraint then always fails for that list; a tenant carrying `prod` fails the `when` and is skipped. A tenant with no `tags`, or with an empty list (read the same as none), is not evaluated, as before; to catch it too, add a `required` rule. The old `contains` searched the whole rendered string for a substring; "some tag contains this text" has no equivalent today.

**Which rules are refused** ([#2987](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2987); the rule and its `when` alike — any one of them exits `2` with nothing evaluated, and the message names the rule, the field and why):

- `required` / `forbidden` test presence only and take no `value` (with no `operator` the rule defaults to `required`, and the `value` would be ignored in silence).
- Every other operator needs a `value`: without one it was compared with null — `not_equals` always held, a `when` never held and skipped the rule, and a main-rule `gte` / `matches` / `contains` reported every tenant.
- The `one_of` `value` must be a non-empty list (a single value is still `[mariadb]`) of scalars; the `value` of `equals` / `not_equals` / `contains` / `matches` and of `gte` / `lte` / `gt` / `lt` is a scalar, and for the last four a finite number or a duration (`5m`); `inf` is not one.
- The `matches` `value` must compile as a regex, and must not be empty, longer than 200 characters, or carry a nested quantifier such as `(a+)+` (the guard refuses two shapes: a quantifier whose count can vary inside a group that can repeat more than once, such as `(a+)+`, `((a+))+`, `(a+){2,}`, `(a?)+`; and a group holding `+` / `*` that itself carries a quantifier, optional groups like `^(\d+)?$` included: rewrite it as `^\d*$` or use `one_of`. A fixed count such as `(a{2})+` is not refused; the engine's ReDoS guard will not run those, so the rule would never match); the `contains` `value` must not be empty.
- A wildcard `target` (with `*`) matches top-level keys only: a dotted one (such as `_metadata.*`) was looked up as a literal path and skipped when not found, and is now refused — name the field (`_metadata.owner`). A wildcard `when` takes only `required` / `forbidden`.
- A non-finite number compared with a threshold ([#4765](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4765)): when `target` (or `when.target`) can name a threshold key (no `_` prefix; a wildcard counts too unless it starts with a literal `_`, since `*`, `?` and `[...]` match a leading `_`), the value of `equals` / `not_equals` / `one_of` cannot be NaN / ±Inf (`.nan`, `.inf`, `"Infinity"` and an overflow such as `1e999` included). A threshold the exporter serves is always finite, so such a rule's `equals` never holds and its `not_equals` always does. ⚠️ Breaking: such a rule used to be evaluated; it is now exit `2`.
- A removed field: `_metadata.db_type` as `target` or `when.target` is refused, and the message names the replacement, `_expected_exporters` ([#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)). The path no longer finds a value, so without the refusal a `when` on it would never hold and the rule would silently stop applying.

**Which value a rule reads** ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)): `--config-dir` reads effective values, not the literal tenant files; `target` and `when` read by kind of key:

- **Thresholds** (no `_` prefix): the number the exporter actually serves on `/metrics` over the whole UTC day (via `da-guard served-values --schedules-only`), not at the instant of the run: one tree gives the same verdicts whatever time it runs, and only whether an `expires:` has passed depends on when. When `/metrics` cannot be gathered in some part of the day, nothing is known there, so nothing is evaluated: exit 2, naming those parts ([#4073](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4073)). A value written in root `defaults:`, a platform file's `tenants:`, the tenant file or a subdirectory `_defaults.yaml` counts the same, and tenants in subdirectories are evaluated. A scheduled threshold is checked per window and any failing window is a violation (the message names the UTC window); in a window where it is `disable`, only `required` is violated. A key served at no time of day (`disable`, no default) counts as absent: `required` on a key that is written but not served reports "configured (value: …) but the exporter does not serve it", `when` treats it as missing whether its target is exact or a wildcard, and other operators skip it. A `when` with a wildcard target supports only `required` / `forbidden` (a value operator has no meaning over a set of keys). Numbers compare as numbers (`equals: 80` matches a served `80.0`). A `target` in a retired spelling (e.g. `mysql_cpu`) is mapped to the current one by the exporter's rule (`da-guard key-spellings`); a critical row written as a `<key>_critical` key is compared as `<key>_critical`, while a value written as `"95:critical"` is still compared as `<key>` (that row's severity is critical). `when` on a scheduled threshold holds if it holds in any window.
- **Reserved keys** (`_` prefix, except `_routing`): as written plus inherited (via `da-guard effective`), only the reserved keys a tenant may carry (root-only keys such as `_policies` or `_routing_defaults` are not the tenant's); defaults the exporter fills in itself (`_severity_dedup: enable`, ...) do not count as written. `_metadata` is the exception: `/effective` drops it, so it is taken from `/metrics` (the platform files' `tenants:` and the tenant file merged key by key, [#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370)), and only the fields left after removing the exporter's empty fill (empty strings, empty lists) count as written — so an explicit `owner: ""` counts as not written (`forbidden` / `not_equals: ""` no longer report it); fields the exporter does not know (e.g. `cost_center`) are not there; when the whole `_metadata` fails to parse (e.g. `tags: foo`) the exporter sends no field and `required _metadata.owner` still reports "not configured or empty" (da-guard gives no structured signal to tell them apart; the reason is only in the da-guard WARN passed on to stderr). Only the tenant reserved keys the exporter knows are evaluated; any other `_` key (e.g. `_foo`) is outside policy's view, so `forbidden: _foo` does not fire.
- **`_routing`**: as the route generator resolves it (`_routing_defaults` level by level, routing profile, tenant `_routing`, merged; `{{tenant}}` substituted).

A file without `tenants:` is not a tenant (one `WARN` per file on stderr); da-guard's stderr is passed on line by line (prefix `da-guard|`). Needs da-guard (shipped in the image; in the repo use `$DA_GUARD_BINARY` or `$PATH`). ⚠️ Known limitation: a tree where root `defaults:` and a tenant both write `X_critical` is refused by da-guard (exit 2) and no rule is evaluated.

**Examples**

```bash
# Evaluate default policies
da-tools evaluate-policy --config-dir conf.d/

# Use standalone policy file
da-tools evaluate-policy --config-dir conf.d/ --policy policies/production.yaml

# CI gate
da-tools evaluate-policy --config-dir conf.d/ --ci
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | No error-level violations |
| `1` | CI mode: error-level violations found |
| `2` | Caller error: bad arguments (including no `--config-dir`) / **rules the engine cannot read as written** ([#2961](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2961); any rule in `_policies` or the `--policy` file with an unknown key (such as `check:`), an unknown `operator` / `severity`, no `target`, an `exclude_tenants` that is not a list of ids (a single string became a substring test), a `when` that is not a mapping or has an unknown key / no `target` / an unknown operator, a rule that is not a mapping, `policies` that is not a list, or an operator whose `value` / `target` does not fit it (see "Which rules are refused" above, #2987) — nothing is evaluated, each rule is named on stderr, and the `--json` `reason` is `policy_rule_invalid`; such rules used to be skipped or read as `required`, and the run passed) / a `--policy` file with a top-level key other than `policies:` (or `_policies:`), such as a misspelt `polices:`, or with both of them (`reason` `policy_file_invalid`; it used to read as "no rules" or read only one, exit 0). ⚠️ The v2.9.0 image skips or coerces these rules <!-- image-caveat: v2.9.0 --> / `--policy` supplied but not a file (including the empty string) / `--config-dir` does not exist / a `--policy` file or `_defaults.yaml` whose content cannot be read (not UTF-8, not valid YAML; the message names the file, #1654) / (tenants are read only when there are policy rules; with none the result is 0) a directory with no config file at all (e.g. an empty directory with `--policy`; was 0), a file the exporter drops as unparseable, a file or subdirectory it cannot read (the `ERROR` line names it, da-guard's stderr below), a tree da-guard refuses, a tree the route generator refuses when a rule reads `_routing`, no da-guard (#2115; stdout empty under `--json`, the cause on stderr only, ⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): a `reason` used to tell them apart). ⛔ Do not go green by dropping `--policy` — that evaluates without your policy file (#1651) |

#### opa-evaluate

OPA (Open Policy Agent) policy evaluation bridge — converts tenant configs to OPA input JSON, evaluates via OPA REST API or local binary, and returns results compatible with evaluate-policy format.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Usage**

```bash
da-tools opa-evaluate --config-dir <PATH> [options]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--config-dir` | Path to conf.d/ directory (required) | - |
| `--opa-url` | OPA REST API endpoint | - |
| `--opa-binary` | Local OPA binary path (the da-tools image has no `opa`; inside the container use `--opa-url`) | `opa` |
| `--policy-path` | Path to .rego policy file(s) | - |
| `--policy-package` | The rego package; `<package>.violations` is queried, `.` or `/` as separator | `dynamic_alerting.policy` |
| `--ci` | Exit 1 on error-level violations | - |
| `--dry-run` | Show input JSON without calling OPA | - |
| `--at <RFC3339>` | The instant an `expires:` is judged at; `input.served` is read over the whole UTC day. da-guard judges the value; one it refuses, or an empty one, is exit 2 | now |
| `--json` | JSON format output | - |

**Exit 2 when OPA did not evaluate** ([#2724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2724)): an unreachable OPA server, an HTTP error or redirect from it (redirects are not followed; point `--opa-url` at OPA's final address), a broken HTTP response, a missing `opa` or one that fails or times out (10 s), an answer that is not JSON, or an undefined `<package>.violations` (no `violations` rule under that package, e.g. a mistyped package or a policy not loaded) all exit 2 with one `ERROR:` line on stderr naming the cause and nothing on stdout (`--json` included). Each item of `violations` must be an object `{"msg", "severity", "tenant", "field"}` whose `severity` is a string (`warning`, compared case-insensitively (ASCII only), is warning-level; every other string, and an absent `severity`, is error-level); an item that is not an object (e.g. the set of strings from `violations contains msg if {...}`) or a `severity` that is not a string (e.g. `null`) exits 2 as well. Each used to print `✓ All policies passed.` and exit 0 (`--ci` included). When OPA did evaluate, every item is reported and the run passes when none is error-level — with only warning-level items `--ci` still exits 0 (by design); an empty set is a pass.

**Examples**

```bash
# Evaluate via OPA REST API
da-tools opa-evaluate --config-dir conf.d/ --opa-url http://localhost:8181

# Dry-run: show OPA input JSON only
da-tools opa-evaluate --config-dir conf.d/ --dry-run
```

**OPA input** ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)): `input.tenants` keeps its shape (one "key → value as written" map per tenant); its content is as written plus inherited (via `da-guard effective`: `defaults:`, platform `tenants:`, profile, subdirectory `_defaults.yaml`; reserved keys and `_metadata` taken as `evaluate-policy` takes them), and tenants in subdirectories are included; keys stay as written (a retired spelling is not mapped). ⚠️ When one threshold is written in both its retired and its current spelling on different layers, `input.tenants` keeps only the winning layer's value and spelling (the per-threshold view since [#2720](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/2720)), so reading the current spelling can come up empty; judge thresholds from `input.served`. `input.served`: per tenant, the thresholds `/metrics` serves over the whole UTC day, keyed by the current spelling (aliases resolved; a critical row written as a `<key>_critical` key is under `<key>_critical`, a value written as `"95:critical"` stays under `<key>`). ⚠️ Each key is always a list of segments ([#4025](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4025); it was one number, read now): `[{"from": "00:00", "to": "24:00", "value": 70, "severity": "warning"}]`, a single segment when the value does not change; a segment with no row has `value: null` and, when da-guard gives one, a `reason` (such as `disabled`). The same tree gives the same `served` at any hour; only an `expires:` is judged at `--at` (default now), and a time-boxed key not yet expired gets a `NOTE` line on stderr naming the instant. When `/metrics` cannot be gathered in part of the day, exit 2, naming the window. A rego rule judging a threshold's value should read `input.served`, every segment, ruling out `null` before comparing (see the examples below; `some … in` needs `import rego.v1` on OPA 0.x). `input.unserved` ([#4108](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4108)): per tenant, the threshold keys it writes or inherits that are served in no part of the day (da-guard's `unserved_thresholds`: root `defaults:` dimensional defaults and keys the build cannot deliver included), keyed by the current spelling as in `input.served` (a retired spelling is mapped by `da-guard key-spellings`), with no `_` key; a key some segment of `served` gives a value is not in it, so a key is exactly one of: served (a value in `input.served`), configured but never served (in `input.unserved`), or neither. A value is da-guard's rendering of what is written: a scalar's text (`"9"`, `"disable"`), a scheduled key as `{default, overrides or expires, reason}` — not the typed value of `input.tenants`; a value that is no threshold (such as `true`) is in neither. An `expires:` is judged at `--at` here too. Read it to tell "configured but the exporter never serves it" from "not written" instead of taking `tenants` minus `served` yourself. `_metadata` in `input.tenants` comes from served-values' facts (read at no instant). ⚠️ Known limitation: `_routing` in `opa-evaluate`'s `input.tenants` is as written plus inherited, not the route generator's resolution — `_routing_defaults` is not applied and `{{tenant}}` is not substituted, so a tenant relying on `_routing_defaults` alone has no `_routing`; to read the resolved routing use `evaluate-policy` ([#2724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2724)). `input.defaults` is the root defaults carrier's top-level keys (minus `_`-prefixed ones) as written, not unwrapped: the usual `_defaults.yaml` writes thresholds under `defaults:`, so a rego reads `input.defaults.defaults.<key>`. A file without `tenants:` is not a tenant (stderr `WARN`); a file the exporter drops or cannot read, a tree da-guard refuses, or no da-guard exits 2 (the `ERROR` line names it), as does a directory with no config file at all.

**Rego examples** ([#4110](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4110)): CI evaluates each one below on a real OPA (version in `toolchain/opa.env`) against the `--dry-run` input of the tree in `tests/fixtures/opa/<name>/`, and the `tenant`, `field` and `severity` of each result must equal that directory's `expected.json` (`msg` is not compared); the examples must be the same, character for character, in both language versions of this page. They report: an error when a value served in any part of the day is over 90; an error when one is under 50 ([#4807](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4807)) — there the `!= null` guard matters, since Rego orders `null` below every number, so a segment with no row would otherwise read as under the floor; a warning for a key configured but served at no minute of the day.

<!-- rego-example: served-over-threshold -->
```rego
package vibe.examples.served_over_threshold

import rego.v1

violations contains v if {
	some t, keys in input.served
	some seg in keys.mysql_connection_usage_percent
	seg.value != null
	seg.value > 90
	v := {
		"msg": sprintf("mysql_connection_usage_percent is over 90 in %s-%s UTC", [seg.from, seg.to]),
		"severity": "error",
		"tenant": t,
		"field": "mysql_connection_usage_percent",
	}
}
```

<!-- rego-example: served-under-floor -->
```rego
package vibe.examples.served_under_floor

import rego.v1

violations contains v if {
	some t, keys in input.served
	some seg in keys.mysql_connection_usage_percent
	seg.value != null
	seg.value < 50
	v := {
		"msg": sprintf("mysql_connection_usage_percent is under 50 in %s-%s UTC", [seg.from, seg.to]),
		"severity": "error",
		"tenant": t,
		"field": "mysql_connection_usage_percent",
	}
}
```

<!-- rego-example: configured-never-served -->
```rego
package vibe.examples.configured_never_served

import rego.v1

violations contains v if {
	some t, keys in input.unserved
	some k, _ in keys
	v := {
		"msg": sprintf("%s is configured but never served", [k]),
		"severity": "warning",
		"tenant": t,
		"field": k,
	}
}
```

---

#### guard

Dangling Defaults Guard (v2.8.0). Python wrapper that shells out to the `da-guard` Go binary to validate a `conf.d/` tree across schema / cardinality. ⚠️ Since [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) ([ADR-203](adr/203-conf-d-is-parsed-once.md) §9) `defaults-impact` **no longer judges routing or domain policy**; the route generator does: wherever you ran `da-tools guard defaults-impact`, add a `da-tools generate-routes --config-dir <conf.d> --validate --strict` step (`--config-dir` is required; da-guard's hint carries the run's own value). When the tree holds what only the generator can judge, the report lists it as "undetermined" and exits 4 (see Exit codes below).

**Usage**

```bash
da-tools guard <subcommand> [flags]
```

**Walk identity `config_hash`** ([#3965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3965)): every JSON document computed from a walk of `--config-dir` (the default check, `parse-tree` tree mode, `served-values`, `effective`, `key-verdict`, `key-refs`, `compile-custom-alerts`) carries `config_hash`: the identity of the tree that walk read, for the same bytes the same value as the exporter's `da_config_info{config_hash}`, so comparing the two tells whether a Pod has loaded this tree. There is one definition (`treeIdentity` in `pkg/config`): every file the walk reads (relative path and the SHA-256 of its bytes), every entry it cannot read (path), and every entry with a config file's name that is not a file (path and kind), one record each, SHA-256'd in order; file names are in it, so a rename or a move is another value. ⚠️ When a Pod mounts the shards `confd-split` makes, with CRLF normalized to LF, a checkout whose conf.d has CRLF files gives another value than the Pod; for equal values, compare a directory written from the shards' content, or a conf.d with LF line endings. Documents of an unchanged tree carry the same value, on exit 3 too; `effective --overlay` reads a tree that is not the one on disk and gives `null`.

**Subcommands**

| Subcommand | Description |
|---|---|
| `defaults-impact` | Merge every defaults layer → guard checks against every tenant under conf.d/ (or the `--scope` subdirectory); emit Markdown / JSON report; judges no routing or domain policy ([#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904), exit 4) |
| `served-values` | Print, as JSON, the values the exporter's `/metrics` serves per tenant ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)); Python readers call it through `scripts/tools/_lib_tenant_values.py`. Each tenant's `series` lists, for every threshold key of `severities`, the series it is on `/metrics` ([#2750](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2750)): `name` and the full `labels` taken from the `/metrics` Gather, `metric_key` the key the resolver parsed the `component` / `metric` labels from (`X` for both `X_critical` and `X{db="a"}`), `dimensions` / `dimensions_regex` the dimensional labels the key writes. Every key derived from a retired alias's target (the target itself, its `_critical`, its dimensional keys) has two: its own row first (`legacy_twin: false`), then the same value served under the retired metric identity (`legacy_twin: true`, the resolver's own mark). A key `/metrics` serves no row for (`unserved`, or only in `dropped`) and `_custom_alerts` have no entry. With `--schedules` each served segment also carries that segment's `series` (a window overridden to `N:critical` is another series); a segment whose value is `null` or that carries `error` has none |
| `effective` | Print, as JSON, every tenant's effective config as tenant-api's `/effective` resolves it, plus the bound profile and each key's source ([#2564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2564)); Python readers call it through `load_effective()` in `scripts/tools/_lib_tenant_values.py` |
| `confd-split` | Write the whole conf.d as [ADR-207](adr/207-configuration-split-into-immutable-configmaps.en.md)'s immutable ConfigMap shards (`<out-dir>/configmaps.yaml`) and the helm values listing them (`<out-dir>/values.yaml`, `thresholdConfig.configMaps`), printing one JSON line on stdout (`configmaps`, `files`, `manifest`, `values`); `--custom-alert-rules configmap` also writes the same tree's custom-alert rules to `<out-dir>/custom-alert-rules.yaml` (the ConfigMap `prometheus-rules-custom-alerts`; stdout then has a `rules` field too), and the default `none` writes none. Each file is read with each CRLF as LF (a CR not followed by LF is kept; a file with a line that ends in more than one CR before its LF is refused, exit 1, naming it, nothing written: YAML reads every CR as a line break, git drops one CR before an LF when it commits a text file so the working tree and the commit already say different things, and normalizing to one LF would change it too, e.g. make two distinct tenant IDs one), and a shard's content, size and name are those of the normalized bytes, so a tree splits the same whether its checkout has CRLF or LF line endings ([#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)). `--config-dir` and `--out-dir` are required; `--name` (default `threshold-config`), `--namespace` (default `monitoring`). Or `--render-config FILE` takes the namespace, the name prefix and the rules option from one YAML file (the string keys `namespace` and `name`, and the optional `custom_alert_rules`; an unknown, missing or repeated key or a value of the wrong type is exit `2`, naming the file and the key, `out_dir` being an unknown key) while the output directory is always `kustomize/base/rendered` under the file's directory (a fixed convention, not a setting), and then `--out-dir`, `--namespace`, `--name` and `--custom-alert-rules` may not be given (exit `2`). `--render-config FILE --print KEY` (`namespace`, `out_dir`, `name`, `custom_alert_rules`) prints that one value on a line, writes nothing and needs no `--config-dir`; `out_dir` prints that fixed location resolved against the working directory ([#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)). Exit `0` written (or printed); `1` the tree cannot ship (a duplicate tenant, a path that cannot be a key, a file over 512 KiB once normalized — the message says it is the size after line endings are normalized, and gives the size as read too when that differs, no config file), nothing written; `2` caller error or a tree not read whole. `make configmap-assemble` runs it; full contract in [GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init) ([#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)) |
| `key-verdict` | **Not forwarded by `da-tools guard`** (`da-guard key-verdict --config-dir <dir> [--at <RFC3339>] [--tenant <id> ...]`): prints the shared key verdict (ADR-205) as JSON: `{"schema": "da-guard.key-verdict/v7", at, blocks, tenants: {<tenant>: [{key, layer, file, read_by, verdict, severity, reason, disable, hint, switched_off_with, dead_entries, value, gate_kind}]}, findings: [{severity, kind, key, file, tenants, reason, hint, base, dead_entries, same_series_as, blocks, gate_kind}], key_checks: {<tenant>: [{kind, key, head, replacement_head, reason}]}, parse_failed: [<file>], unreadable: [{file, reason}]}`. `gate_kind` ([#3996](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3996)) is the kind of da-guard's own main-gate finding that reports the same fact (`subtree_default_reserved_key`, `subtree_default_undeliverable`, `root_defaults_reserved_key`, `metrics_not_gatherable`), decided in Go where the verdict reads the gate's set, never by matching names; `null` for none. validate-config's `routes` row leaves such verdicts out, and the `guard_errors` row reports them once, with the fix; `generate-routes --validate` run on its own still lists them. `verdict` is `read` or `unread` (a tree with no root platform file is judged as usual: the thresholds the platform ships armed are built into the readers, [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)); `findings` are the lines a report prints (a platform file's or profile's key is one finding per file and key). **Each tenant is judged over the whole day** ([#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)): measured part by part at the tenant's own schedule cuts, a key some reader reads in any part of the day is `read`, and only one no reader reads all day is `unread`; `--at` decides only whether an `expires:` has passed (the top-level `at` is it), and the time of day changes nothing in the document. When no part reads a key, `reason` is the part's closest to being read (`no_row` and the other reasons before `disabled`), so `disable_noop` is given only to a key that writes `disable` in every part it is not read in. A part of the day `/metrics` cannot be gathered in (two keys giving one series, say) is judged on the rows made before the registry: the keys of one series are all read, and are reported as `series_collision` (level `error`, [#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198)): on the key nearest the tenant (its own file first), `same_series_as` naming the others (`null` on any other kind); the verdict does not exit 2 for it. Threshold values are not judged: a value the exporter refuses (`value_unparsed` / `value_non_finite`) still reads the key, and the main gate's `value_not_served` judges the value. ⚠️ Breaking (v3): v2's per-row `served` (the value served at `--at`) is gone; use `served-values --at` for the value at an instant. A retired threshold key the threshold registry's `retired_keys:` lists is `unread` with `reason` `retired` at level `error`, whichever layer writes it and whatever reads it, and `hint` names the key that replaces it ([#3829](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3829)); a retired reserved key (the reserved-key registry's `retired`) is `retired` too, and `hint` gives the registry's hint (what replaces it, or to delete the key). `hint` is `null` on every other key. A key read in some part of the day, written as a schedule with an entry served at no minute of the day (a window the windows written before it cover entirely, a `default` the windows together cover), is a `dead_entry` (level `error`, [#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)): on the file its value comes from (the tenant file, a root platform file's `tenants:`, a profile or a subtree `_defaults.yaml`), `dead_entries` listing the entries (in `da-guard effective`'s shape), `reason` the first one's; `dead_entries` is `null` on any other kind, and `[]` on a row with none. `da-guard write` and tenant-api refuse only a dead entry newly written or changed (compared as written); one left on disk as it is does not block. Whether to block is decided here only ([#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)): a finding's `blocks` is true when its level is `error`; the top-level `blocks` says some finding blocks, and whole-tree CI reads it. `--tenant` (repeatable) judges only those tenants, every platform file still read; the document then carries `tenants_requested` and `tenants_absent`. The verdict lives in `pkg/keyverdict` ([#3489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3489)) and is the only one: validate-config, `generate-routes --validate`, `explain-keys` and the generator container read this document through `scripts/tools/_lib_key_verdict.py`; `da-guard write` refuses a write that adds a finding whose `blocks` is true to a file it writes. Exit codes: 0, 2 (caller error, or a tree it cannot judge, e.g. a tenant declared in two files; a `/metrics` that cannot be gathered is not one), 3 (files the exporter cannot decode or read; the JSON is still written) |
| `key-refs` | **Not forwarded by `da-tools guard`**; only `deprecate_rule` calls the da-guard binary with it directly (`da-guard key-refs --config-dir <dir> --metric <key> [--metric …]`, [#1822](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1822)): prints, as JSON, the keys the exporter assigns to each `--metric` (the classification ValidateTenantKeys uses: retired alias spellings, `_critical`, dimensional keys in any spelling), each `{file, section, owner, key, nested}` with `key` as written and `nested` marking a `_`-prefixed file below the root, beside `parse_failed` / `unreadable` read off the same load as `served-values`. Exit codes as for `served-values` (0 / 2 / 3) |
| `parse-tree` | **Not forwarded by `da-tools guard`**; the Python tools that read conf.d read it through `scripts/tools/_lib_parse_tree.py` and take whether each path is a config file from its `role`, a tool that already holds the whole-tree document reading that document's `entries` instead of listing again; the Python side keeps no name rule of its own — a name that is not in a tree (a ConfigMap key, a file name not yet written) is asked of names mode, and `tests/shared/test_confd_tools_no_python_judgement.py` keeps the name predicates out of `_lib_confd` ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2, [#2897](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2897), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)). Five modes write one document shape, one line of JSON (batch file mode one line per item, each a file-mode document) with `schema: "da-guard.parse-tree/v2"` (a reader refuses any other value, and an entry missing a field, as a da-guard older than the tool): `{schema, da_guard_version, mode, defaults_carriers, entries}`, plus `files` and `rendered_by` in tree and file mode. `da-guard parse-tree --config-dir <dir>` (`mode: "tree"`) prints the conf.d parse result — `defaults_carriers`: the one `_defaults` file each directory uses; `entries`: one per path the exporter's walk records, sorted by path, each carrying every field (`null` where it has no value): `path`; `depth` (directories between the root and the path); `class` (what the name makes it: `tenant`, `defaults`, `platform` = any other `_`-prefixed config name, `directory` = a directory the walk goes into, a symlink to a directory, or a directory that cannot be listed); `tenant_named` (class `tenant` only: the tenant id the file name carries, minus `.yaml` / `.yml`, case kept — the tenants the exporter serves come from the `tenants:` keys inside the file, not from this value); `defaults_document` (the name starts with `_defaults`, any case: a platform-defaults document held to the platform-defaults schema — wider than class `defaults`, e.g. `_defaults-multidb.yaml` is `platform` with this `true`; `false` whenever `role` is not `config`); `config_extension` (the name carries a `.yaml` / `.yml` extension, any case — by the name alone, so a hidden name and a directory with a config-file name answer too; `false` for the root `.`); `readers` (`exporter` / `generator`; a `_` file below the root other than its directory's selected `_defaults`, e.g. `team/_domain_policy.yaml`, is read by the generator only; `[]` when no reader does; a `role` `dir` or `unlistable_dir` entry is `[]` too, with `not_read` `null` — a directory is no file anyone reads, and nothing is passed over); `not_read` (why no reader does: `unselected_defaults_carrier`, a `_defaults` its directory does not select, at the root or below it); `role`, Go's verdict on what the path is — `config` (a config file, readable or not; its readers fail loudly on a `problem`), `dir` (a directory the walk goes into, each with an entry; a config-named one too, with a `not_regular_file` `problem`; the files below it are read as usual; file mode gives an existing directory `--path` the same entry), `not_a_file` (the exporter's walk cannot reach a regular file there and does not go into it: a symlink to a directory, a FIFO, socket or device or a link to one, a stat that finds nothing — a dangling link, a looping link, a chain of more than 40 links), `unlistable_dir` (a directory whose contents cannot be listed, `.` for the root: nothing under it was seen, so the document is incomplete); only those make a path `not_a_file`, and every other failure (permission denied at stat or open, EIO, a name too long) is `config`; `problem` (why a read fails, `{kind, message}`, `kind` from a closed list — anything else is read as yaml.v3 reads it, even where today's generator refuses the file, e.g. a TAB after a colon: `read_failure`, `not_regular_file` (a FIFO or another non-regular file is never read), `invalid_utf8`, `bom_not_at_start`, `syntax_error`, `multiple_documents`, `non_specific_tag` (a node tagged `!`, however yaml.v3 reads it), `tag_not_allowed`, `non_scalar_key`, `null_key`, `duplicate_key`, `decode_error`, `top_level_not_mapping`); `verdict`, what the path makes `da-guard --config-dir <dir>` (no `--scope`) do — always the whole tree's judgement, a superset of what a `--scope`d run lists under `parse_failed` / `unreadable`, so compare it with unscoped validation — computed in Go from validation's own lists — `unservable` (named under exit 3, in `parse_failed` or `unreadable`: the exporter cannot serve it; a file the exporter's decode refuses can have no `problem` at all), `tree_refused` (named under exit 4 as `unreadable_outside_run`: the route generator refuses the whole tree on it), or `null`; file mode gives the full verdict for `--path` alone, once its text is written (`null` for a path no walk records: hidden, `not_config_name`, `parent_not_walked`), and judges no other path — read tree mode for the rest. A broken `_defaults` carrier below the root that its directory does not select is both `not_read: unselected_defaults_carrier` and `unservable` (the exporter still probes and drops it). `verdict` answers per path only: `null` on every entry does not mean validation passes — a tenant declared twice (exit 2) or routing content (exit 4) falls on no path; a reader that needs the whole verdict runs validation. `files`: the content of every config file a reader reads that has no `problem` (the structure yaml.v3 decodes, aliases and unquoted `<<` merges expanded, keys always as written, scalars as `{text, tag, value}`: integers and floats have a decimal-string value, booleans and null a JSON value, timestamps and `.inf` / `.nan` no `value`); `rendered_by` ([#2962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2962), [#2825](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2825)): for each readable config file (`_` files and tenant files), the platform carriers it holds (`defaults`, `state_filters`, `optional_overrides`, `profiles`, `tenants`, `_routing_defaults`, `_routing_enforced`, `routing_profiles`) → the rendered results a change to that key, written there, can alter (`exporter` / `generator`; an empty list means nothing reads it there — `defaults`, for example, is read by the exporter only in the selected defaults file, and `tenants:` in a `_` file below the root by nothing); a key outside that list is left out, meaning "not answered", not "read by nothing". File mode, `--path <relative path> --input <file or ->` (`mode: "file"`), reads the input as that path's text and prints one entry for the path (`class` may also be `hidden` or `not_config_name`; with no reader, `readers` is `[]` and `not_read` says why; the path is also judged against the disk: a directory on it that exists but is not a real directory, such as a symlink or a file, is `parent_not_walked`; an existing path that is not a regular file gets exactly the entry tree mode gives the same path, and the text is not read). **Batch file mode**, `--config-dir <dir> --inputs <file or ->`: the input is a JSON array `[{"path": <relative path>, "input": <content in base64>}, …]`; the tree is walked once, and one line is printed per item in the order given, each byte for byte the line file mode prints for that path and that content (a path may appear more than once); if any item is one file mode would refuse (exit 2), the whole batch exits 2 and the lines already printed are not a result. The generator container parses the files its cache misses with it, in batches ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §3). One file's content, aliases expanded, may encode to at most 8 MiB of JSON; past that the file is a `decode_error` (yaml.v3's own alias ratio limit still applies). A file nested close to yaml.v3's limit (10,000 levels) nests the JSON as deep, which a JSON decoder may refuse (measured: Python 3.13's json raises RecursionError at 10,000 nested arrays); a reader that cannot decode the document must treat the whole document as unusable. **List-only mode** ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §7 step 9): `da-guard parse-tree --list-only --config-dir <dir>` (`mode: "list"`) makes the same walk and neither reads nor parses any file (each file is only opened and closed), and prints the same `defaults_carriers` and the same `entries` as tree mode — built by the same code — without `files` and `rendered_by`; its `problem` holds only the two kinds decided without reading, `read_failure` and `not_regular_file`, so content kinds (e.g. `syntax_error`) never appear and a file that opens but fails mid-read has none. Its `verdict` likewise knows only the walk's half of exit 3: a file whose content the exporter refuses is `null` here and `unservable` in tree mode, so a reader that must name every path validation names reads tree mode. Hidden entries and files without a config name are not read by the walk, so they are not listed; every directory the walk goes into is (`role: "dir"`). `--list-only --names <file|->` (`mode: "names"`) walks no directory and classifies a JSON array of strings (each a name with no separator) by name alone, in the order given (`depth` 0; `readers`, `role`, `problem` and `verdict` `null`; `class` may also be `hidden` or `not_config_name`; the names are taken as one directory and its defaults carrier is selected by the walk's rule: the chosen one is `defaults_carriers["."]`, every other carrier has `not_read` `unselected_defaults_carrier`, any other name `null`) — for names that are not on a disk, e.g. the keys of a ConfigMap built from a conf.d. Known limit: a lone UTF-16 surrogate escape in a string (e.g. `"\ud800"`) is read as U+FFFD, as Go's encoding/json reads it, so the entry answers for another name and the exit code is still 0 (no ConfigMap key or file name can hold such a character; the Python reader refuses it before asking). `--list-only` does not go with `--path` / `--input`, `--names` does not go with `--config-dir`, `--names` requires `--list-only`, and `--inputs` does not go with `--path` / `--input` / `--list-only`. The full shape is in `da-guard parse-tree -h`. Exit codes: 0 (an unreadable file is data in the output, not a verdict), 2 (caller error, including a file name that is not valid UTF-8, or `--names` that is not a JSON array of strings, holds a non-name, or gives one name twice, or `--inputs` that is not a JSON array of `{path, input}`) |
| `compile-custom-alerts` | **Not forwarded by `da-tools guard`**; only `compile_custom_alerts.py` (`make custom-alerts-compile`, and [`da-tools compile-custom-alerts`](#compile-custom-alerts) for a customer's tree) and recipe-preview call the da-guard binary with it (`da-guard compile-custom-alerts --config-dir <dir>`, [#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229)): prints, as JSON, the custom-alert rule pack (ADR-105 §3) — one vectorised rule set per shape (`recipe_id`) over every `_custom_alerts` entry the exporter serves or has switched off (the judgment `served-values` lists); entries it does not serve are in `not_compiled` (`unsupported: true` when the recipe contract does not have its recipe or one of its fields, with `recipe` and `metric`), a value that is no list in `block_errors`, tenants using a non-active recipe in `lifecycle`; plus `parse_failed` / `skipped` / `unreadable` from the same load as `served-values`. A tree whose `/metrics` cannot be gathered, or two shapes on one `recipe_id`, is exit 2; otherwise the exit codes are `served-values`' (0 / 2 / 3) |
| `write` | **Not forwarded by `da-tools guard`**; the one way Python tools change conf.d ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2: only Go writes conf.d, and tenant-api shares `pkg/confedit` with this command; [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)): `da-guard write --config-dir <dir> --input <file or -> [--dry-run] [--json]` takes a batch of files in one call, judged once and written only when all pass. The input is `{"files": [<entry>, …]}` (paths relative to `--config-dir`), each entry exactly one of six: `{"path", "ops": [<op>, …]}` rewrites an existing file; `{"path", "create": <value>, "head_comment"?: <text>, "foot_comment"?: <text>}` writes a new file from the `map` value given (its top level, keys in the order given), `head_comment` at the top of the file and `foot_comment` after its last node (each set off by a blank line, a file that is `{}` alone too); `{"path", "from": <rel>}` moves an existing file, byte for byte, to a new path, the source gone after; `{"path", "create": <value>, "replace": true, "head_comment"?, "foot_comment"?}` replaces a file whole: its text is exactly the value and the comments, as a create's, and nothing of the old file is kept (no node, no comment; LF and no BOM whatever the old file had) nor read as a base — so the old file need not be one `parse-tree` reads (replacing it repairs it), but it must be a regular file a reader reads (a symlink is `symlink`; a directory, a FIFO, a name no reader reads is `not_read`) and one this process can read; it keeps the old file's owner and group as an edit does, a text equal to the old bytes is `unchanged` (still judged where it stays), and with no file there it is a create; `{"path", "delete": true}` removes an existing file, judged as a move's source (a regular file a reader reads that `parse-tree` reads), the tree without it judged as after a move (deleting the selected `_defaults` carrier so that another spelling is selected and cannot be read is `worsens_tree`); no file there is `unchanged`; an optional `"tenants": [<id>, ...]` is its precondition: the file as read for this judgement must be a tenant file whose `tenants:` declares exactly those ids, else the batch is refused (`declares_mismatch`, the message naming what it declares), and a file changed after that read is `changed_during_write` (its bytes and inode are compared before the unlink; no lock is taken, so a rewrite of the same inode between the last comparison and the unlink is not seen); `{"path", "copy": <abs>, "replace"?: true}` puts the bytes of another tree's file `<abs>` (an absolute path in its clean form, outside `--config-dir` — a file of the tree is a move's) at `path` as they are, comments and layout too (nothing is decoded and re-encoded): the source is opened without following a symlink and must be a regular file (a symlink, a directory, a FIFO is a caller error `bad_source`, a missing one `source_missing`, a relative path, one not in its clean form or one inside `--config-dir` `bad_path`, each exit 2 and naming the source), and the target must read back as those bytes' parse result at that path; without `replace` the target is a create's (never the source's mode), with it an existing target is replaced as a replace's (its owner kept, the same bytes `unchanged`) and a missing one is a create. Each path once, a move's source and a deleted path included (a path given twice is a caller error, `bad_input`); one file is a batch of one. Every written file is mode `0644` — a new, replaced, edited or copied one alike, whatever the original's (conf.d is a repo artifact: committed, read by another uid; the same value tenant-api and Python's repo-artifact writer use, [#3535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3535); a directory made for a file is `0755`; a text equal to the file's (`unchanged`) writes nothing and leaves the mode, so a file an earlier version wrote `0600` becomes `0644` only when its text changes). A create's or a move's target must not exist: an existing regular file is a caller error (`path_exists`, exit 2); an existing path that is no regular file (a FIFO, a device, a directory, a symlink to one) is never read and is refused `not_read` (exit 1); missing directories are created, and removed again when the write does not complete. A move's source is judged by the same rule as an edit's original: a regular file the walk reads, with readers (a path through a symlinked directory — into the tree or out of it — under a hidden directory, with a hidden or non-config name is refused `not_read`; a symlink itself is refused `symlink`; a missing one is `source_missing`, exit 2) that `parse-tree` reads (else `original_unreadable`), and the target must read back as the source's own parse result; the moved file is the same file (its mode and owner too). Ops are applied in order: `{"op": "set", "path": [<key>, …], "value": <value>}` (sets the key; the mapping holding it must exist; with `path` `[]` the `value`, a `map`, replaces the whole top level and nothing of the old one is kept — for a file generated in full), `{"op": "unset", "path": […]}` (removes the key; absent is a no-op), `{"op": "ensure-map", "path": […]}` (the path is a mapping; each missing one is created). `<value>` names its type and the caller gives a mapping's order (a JSON object has none): `{"str": "80"}` (always double-quoted; under `_custom_alerts` a multi-line string that reads back the same is a literal block), `{"int": "80"}` / `{"float": "0.5"}` (canonical decimal text only; a float may also be in the exponent form `1.0e+22` / `1.5e-25`, a `.` in the mantissa and a signed exponent, which YAML 1.1 and 1.2 both read as the same float ([#3866](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3866)); send other text as `str`), `{"bool": true}`, `{"null": null}`, `{"map": [["key", <value>], ["key", <value>, {"head": <text>, "line": <text>}], …]}` (keys unique, never `<<`; a new key is written plain only when it matches `[A-Za-z_][A-Za-z0-9_-]*` and is not a YAML 1.1 bool / null word (`y`, `n`, `yes`, `no`, `on`, `off`, `true`, `false`, `null`, any case), every other key double-quoted, e.g. `"010"`, `"on"`; the optional third element is the key's comments: `head` above the key, several lines, `line` after `key:`, one line), `{"seq": [<value>, [<value>, {"head": <text>, "line": <text>}], …]}` (an item given as the pair `[<value>, {comments}]` carries them: `head` above its `- `, several lines, `line` after it, one line; a value is always a JSON object, so an item that is an array can only be this pair). A comment (`head`, `line`, `head_comment`, `foot_comment`) is layout, not content: never read back, compared or judged; each of its lines is written `# <line>`, so whatever it holds it never becomes YAML; a carriage return, another control character but a tab, DEL, U+0085 / U+2028 / U+2029, U+FEFF, or a line break in `line` is a caller error (`bad_input`); a key whose value is an empty mapping or sequence (written `{}` / `[]`) takes no `line` (`bad_input`, naming the key; give it a `head` instead); nor does a sequence item that is a non-empty mapping or sequence (yaml.v3 would write it on another item's line or drop it; `bad_input`, give it a `head`); in such an item the `head` of the first key or item is written after the outer `- `, just above it (`- # …`). The input must be UTF-8 JSON: invalid UTF-8, an unpaired `\uD800`–`\uDFFF` escape, a member given twice in one object or a member name in another case is a caller error (`bad_input`). An edit is made on the yaml.v3 node tree; nodes and comments outside it are written back as they were, while a comment on an edited node itself may be dropped (a scalar replaced by a scalar keeps its trailing comment, one replaced by a mapping or sequence does not). The re-encode changes layout, never content: indentation becomes 2 spaces, a trailing comment sits one space after its value, an explicit key (`? a`) is written `a:`, blank lines may go; the line ending (CRLF or LF, from the first line) and a leading UTF-8 BOM are kept. When an edit's resulting node tree is the original's, the status is `unchanged` and nothing is written — but the text left in place after the call must read back clean whether or not it changed: on an original validation names, an edit that changes nothing is refused `read_back_mismatch` as well, never `unchanged`. A file holding only comments is edited as an empty one (as a blank file is): the ops apply to an empty mapping and the comments are written back, verbatim, first. Before writing, for every file, in order — and no file is written unless every check holds for every file; each refused file is named with its reason: a reader reads the target path (its `parse-tree` file-mode entry has `readers` and `role` `config`); `parse-tree` reads an edit's original (no `problem`; validation naming the original is no refusal: an edit may repair a file the exporter cannot serve, never worsen one — the text to be written is what is judged); every op applies on the node tree and on the parse result; the re-encode changes no node outside the edit (ADR-203 §4's invariant); the batch is judged once: the tree is walked once with every file's text in place at its path and every move's source gone (in memory, no copy of the tree) and judged by `parse-tree`'s tree mode, and each file's entry there has readers, no `problem` and no `verdict`, and its content equals the original's parse result with the ops applied (a create: the value given; a move: the source's own) (files of one batch bear on each other: two spellings of `_defaults` written into one directory together have one selected, and the other is refused `not_read`; a file the call leaves as it is is judged in that tree too); and every edited original and move's source still holds the bytes it was read from. A call may repair the tree, never worsen it: the tree before the call (the disk) and after it (the batch written) are compared, and the whole call is refused (the call's `reason` `worsens_tree`, `worsened` naming each path and what got worse) when the after-tree has anything the before-tree did not — a path outside the batch losing readers (e.g. creating `_defaults.yaml` beside the selected `_defaults.yml` deselects the latter), a new `verdict` or `problem` on any entry (a file or a directory, one the call creates included: `x.yaml/a.yaml` makes the directory `x.yaml` `tree_refused`; or moving the selected carrier away, so that the other spelling is selected and cannot be read), or a new error of da-guard's own validation (the same path as `da-guard --config-dir`: a tenant declared in two files, …), or a tenant key the shared key verdict newly reads as unread at severity ERROR in a tenant file the batch writes (`key-verdict`: a misspelt `mysql_conections`, a dimensional key whose labels the root `dimensions:` does not declare; [#3489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3489)); each item of `worsened` has `kind` `readers_lost`, `verdict`, `problem`, `duplicate_tenant`, `finding`, `unread`, `value_unread`, `dead_entry`, `schedule_unread` or `series_collision` (the last compared by tenant and keys, whichever file is written, and only when `/metrics` already could not be gathered before the call; otherwise the `finding` `metrics_not_gatherable` reports it). Unread keys are compared by tenant and key: one there before the call does not block it, fixing one passes, and a tenant moved into a batch file keeps its baseline; a tenant declared in two files is set aside with its files' tenants and the rest is judged (one set aside before the call has no baseline, so removing a copy adds nothing new), an empty tree is a baseline of no error, and a tree the check still cannot judge (e.g. a file the merge cannot decode) gets one `note:` line on stderr saying the keys were not checked; the scope is [ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §6 — for example, a batch that writes only platform files (e.g. dropping a root `defaults:` value or a `dimensions:` declaration) and so leaves a key in another tenant's file read by nothing is not refused here — validate-config and CI report it. Validation errors are compared by kind, path and tenant, so an error already there elsewhere does not block an unrelated write, and a batch that moves a tenant from one file to another passes; a tenant declared in two files does not stop the validation — it is set aside and the rest is validated — and a tenant declared twice before the call has no baseline, so its errors after the call are not new (removing a copy is a repair); validation warnings and what only the route generator judges are not compared. The write has three steps: every file to edit or create goes to a hidden temporary file in its own directory; then every edited original and move's source is compared with the bytes it was read from and every target checked absent (one that fails is refused `changed_during_write`, and no file is written); then each goes in place, creates first, then moves, then edits: a create is hard-linked into place, a move hard-links its source at its target and then removes the source name (neither replaces a path created after the judgement; on a file system without hard links, a rename after checking once more that the path is absent), an edit is renamed into place (compared once more right before; a comparison, not a lock: what another writer writes between that check and the rename is overwritten). A replace of an existing file goes with the edits (its bytes compared, then renamed over it), one of a missing path with the creates; a delete goes with the moves: its file is hard-linked at a hidden name beside it, then the path's name is removed while it is still that file, and the hidden link is removed once the call is done. A failure in the last step removes the creates already in place, moves the moved files back and links the deleted files back at their paths from the hidden link (each `not_written`; only while the path is still the file this call put there, compared by inode — one replaced meanwhile is left as it is, and that or one that cannot be undone is `maybe_written`; a deleted file not linked back stays at its hidden name); an edit's or a replace's rename cannot be undone, so those files stay written (the call's `reason` `partial_write`, their `status` `written`). A written file keeps the original's owner and group where they can be set (otherwise a warning on stderr and in `warnings`, never silently); a symlink is not rewritten; a path that exists but is no regular file (a FIFO, a device, a directory) is never read: `parse-tree` judges it and it is refused `not_read`. `--dry-run` writes nothing and gives each file's text that would be written (without `--json` on stdout, each after a `==> <path> <==` line). `--json`: stdout is exactly one `{"schema": "da-guard.write/v3", da_guard_version, command, status, reason, message, files, worsened}`, `files` holding one `{path, kind, from, status, reason, message, entry, problem, difference, content, warnings}` per input file, in the input's order (`kind` is `edit`, `create`, `replace`, `move`, `copy` or `delete`, `from` a move's source (`null` for a copy, whose source is named in its messages); once the input is read, one per input file even when the call then stops, e.g. on a `--config-dir` that is no directory; `[]` when the input itself is not usable), `worsened` a list of `{kind, path, tenant, finding, message}` (`kind`: `readers_lost`, `verdict`, `problem`, `duplicate_tenant`, `finding`, `unread`, `value_unread`, `dead_entry`, `schedule_unread`, `series_collision`; `finding` is the validation finding's kind, or for `unread` the key verdict's reason such as `no_row` / `unregistered`, or for `value_unread` (a key that is read whose value its reader does not read: the value is to fix) the reader's reason, or for `dead_entry` (a key that is read whose schedule has an entry never served, #3502) the first dead entry's reason; replacing one unread value with another, or changing a dead entry as written, is new too), `null` where there is no value (`warnings` and `worsened` are `[]`). The call's `status` is `written`, `unchanged` (every file's text is its own; nothing written), `dry_run`, `refused` or `caller_error`; its `reason` is set only when the call itself fails: `bad_flags`, `bad_input`, `bad_path`, `write_failed` (a write failed and no file is left written), `partial_write` (the write stopped part-way and some files are written); on a refusal `worsens_tree` (the batch would worsen the tree, above); and is `null` when the status comes from the files. A file's `status` may also be `not_written` (fine, or not reached, but not written by this call — one written and undone again included) or `maybe_written` (whether it is in place is not known); `content` is the dry run's text (`null` for a delete); refusal `reason`s: `not_read`, `symlink`, `original_unreadable`, `edit_not_applicable`, `not_round_trippable`, `read_back_mismatch`, `changed_during_write`, `declares_mismatch`; `entry` is the `parse-tree` entry the refusal rests on (file mode for the original or the path, or the entry in the tree with the batch written), `problem` is `{kind, message}`, `difference` is `{path, want, got}` (`want` / `got` in parse-tree's form). Exit codes: 0 (every file written or unchanged, or a dry run), 1 (refused; nothing written; every refused file named), 2 (caller error: flags, input that is not the JSON above, a path given twice, absolute, outside `--config-dir` or not in its clean form (`path` / `from` are used as sent: `a//b.yaml`, `a/./b.yaml`, `a/../b.yaml`, `./a.yaml` or a trailing `/` is `bad_path`, the message naming the string and the path it cleans to — never cleaned in silence and written elsewhere), the file to edit or the source to move missing, a copy's source that cannot be copied (`bad_source`, `source_missing`, `bad_path`), a create, a move or a copy without `replace` onto an existing regular file, a failed write; with `partial_write` some files are written). The Python tools use it through `scripts/tools/_lib_confedit.py` (`write_all`; `edit_all` / `emit_all` are its edit-only and create-only forms): `patch-config`, `deprecate` for existing files (#3206 step 10b), and `patch-config` for the new `<tenant>.yaml` of a tenant no key declares; `scripts/tools/dx/generate_tenant_fixture.py` hands it every file of a synthetic fixture to create at once (one batch, the whole tree judged once, one refusal writes none; `write` exits 1 on the refusal and `generate_tenant_fixture.py` turns it into its own exit 2); `onboard_platform.py` (Phase 1's `<tenant>.yaml`, Phase 2's `_defaults.yaml`) likewise hands it a run's conf.d files in one batch, written into its draft tree under `-o` (`.onboard/conf.d/`; [#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)) (a file already there replaced whole with `replace`, the comments as `head` / `head_comment` / `foot_comment`; a refusal always becomes the tool's own exit 2); `ops/da_assembler.py` hands it the `<metadata.name>.yaml` it renders from a CR (replaced whole with `replace`, the header a `head_comment`; the `<metadata.name>.yaml` of the earlier layout deleted with `delete` in the same batch): a refusal is exit 2 under `--render-cr`, while `--once` records it on that CR's status (`Error`) and in its log and goes on to the next CR; `ops/offboard_tenant.py` deletes every config file that declares the tenant with `delete` entries (one batch; each path the `parse-tree` entry path), its pre-check alone asks the same batch with `--dry-run`, a refusal (a symlink, an unreadable file, a tree its removal worsens: `worsens_tree`) exit 2, named, nothing deleted; so do `scaffold` (`scaffold_tenant.py`: `_defaults.yaml`, `<tenant>.yaml` in the draft tree `.scaffold/conf.d/` under `-o`) and `init` (`conf.d/`'s `_defaults.yaml` and `<tenant>.yaml`); `scripts/tools/dx/migrate_conf_d.py` hands it its whole plan as one batch of moves (`{"path", "from"}`), its `--dry-run` asks the same batch with `--dry-run` (a refusal named file by file and exit 2 there too, nothing moved), and after the move, when the conf.d is in a git working tree, moves each source's index entry to its target as it is (as `git mv` does: `git status` shows a rename, unstaged changes stay unstaged; a source git does not track is refused with exit 2 before anything is moved); `scripts/tools/ops/assemble_config_dir.py` hands it the files it assembles from its source conf.d trees as one batch of copies (`{"path", "copy", "replace": true}`, a file of the same name already in `--output` replaced whole; a refusal named file by file and exit 2, nothing written; an `--output` this run created is removed again), its `--check` asks the same batch with `--dry-run` and creates nothing (an `--output` that is no directory is judged as an empty temporary directory) |
| `threshold-values` | **Not forwarded by `da-tools guard`**; only `check_threshold_unit_sanity.py` calls the da-guard binary with it (`da-guard threshold-values < values.json`, [#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267)): reads no tree; reads a JSON array `[{key, text}, …]` on stdin and prints, in the same order, how the exporter reads each threshold value text: `number` (the finite number the `value[:severity]` grammar reads, else `null`), `non_finite` (`"NaN"` / `"+Inf"` / `"-Inf"`, an overflow such as `1e999` included, else `""`), `severity` (`""` when the suffix is refused), `refused` (why the exporter refuses the value for that key, `non_finite` / `unparsed`, else `""`; the one field that depends on the key — a `<key>_critical` value is read whole). All of it is `pkg/config`'s `ReadThresholdText`. Exit 0; an argument, unreadable stdin or stdin that is not such an array is 2 |
| `key-spellings` | **Not forwarded by `da-tools guard`**; only the Python tools (Policy-as-Code, `diagnose`, `backtest-threshold`, `threshold-recommend`) call the da-guard binary with it (`da-guard key-spellings < keys.json`, [#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)): reads no tree; reads a JSON array of tenant-config keys (strings) on stdin and prints, in the same order, `{key, canonical, spellings}`: `canonical` is the exporter's canonical spelling (a retired alias applied to the key's head, exactly or with `_critical`, a `{…}` part kept as written), `spellings` every spelling of the same threshold, canonical first. All of it is `pkg/config`'s `SpellingsOf`. Exit 0; an argument, unreadable stdin or stdin that is not an array of strings is 2 |

**Binary resolution order**

1. `--da-guard-binary <path>` (explicit override)
2. `$DA_GUARD_BINARY` env var
3. `da-guard` on `$PATH`

If none resolves, prints install hints (download from `tools/v*` release / `sh scripts/ops/go_build.sh components/threshold-exporter/app ./cmd/da-guard /usr/local/bin/da-guard`).

**`defaults-impact` key flags**

| Flag | Default | Description |
|---|---|---|
| `--config-dir <path>` | (required) | conf.d/ root |
| `--scope <path>` | whole tree | Limit to a directory at or below `--config-dir` (CI passes the directory of the changed `_`-prefixed YAML file (e.g. `_defaults.yaml`, `_profiles.yaml`), relative to `--config-dir`; `.` when several directories under one root changed). A relative path is **relative to `--config-dir`**, whatever the working directory: `--config-dir conf.d/ --scope db/` (`.` = the whole tree); an absolute path is used as is. A scope that resolves outside `--config-dir` is exit 2 ([#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)) |
| `--required-fields <a,b,c>` | empty | CSV of dotted-path fields every tenant must have, judged against the effective config. A path whose first segment is a routing-layer key (`_routing`, any `_routing`-prefixed key, `_severity_dedup`) is refused with exit 2 and the reason ([#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904); it used to be judged against the resolved routing) — never a check that silently passes |
| `--cardinality-limit <n>` | the root `_defaults.yaml`'s `max_metrics_per_tenant` (unset = 500; negative = no check) | Per-tenant row ceiling: compared with the `user_threshold` rows the exporter would actually produce for the tenant (at the busiest time of the day, before the exporter's own truncation; a `_critical` key, a dimensional key, a #1231 legacy-spelling twin row and a custom alert count the rows the exporter gives them, `disable` and keys the exporter does not serve count none, [#3380](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3380)); over it is `cardinality_exceeded` (error), over the warn tier `cardinality_warning`. The value is da-guard's budget: the exporter truncates only the rows over its own `max_metrics_per_tenant`, and the finding says whether that cap truncates them (over an explicit value below it, nothing is truncated); rows over the exporter's cap are `cardinality_exceeded` whatever the budget (an explicit value above the cap too; the message names the cut and the budget); an explicit value overrides, `0` disables |
| `--cardinality-warn-ratio <r>` | 0.8 | Warn-tier ratio (0 < r < 1) |
| `--baseline-config-dir <path>` | empty | The same conf.d before the change (CI passes the PR's merge-base); when the root `_defaults.yaml`'s `max_metrics_per_tenant` is raised or disabled, the report opens with a notice. Never affects the exit code |
| `--format md\|json` | md | Output format |
| `--output <path>` | stdout | Write report to file (parent dir must exist) |
| `--warn-as-error` | false | Treat warnings as errors for exit code |

**Exit codes**

| Code | Meaning |
|---|---|
| 0 | clean — no error-tier findings (warnings don't block unless `--warn-as-error`), and nothing in the tree only the route generator can judge (see 4). A `--scope` with no tenant still runs every check: when those that need no tenant (the defaults files' shape, `/metrics` not being gatherable) yield findings, the report comes out as usual and the findings decide the exit code; only a run with no finding and nothing undetermined prints "vacuously safe" and exits 0 ([#2991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2991)) |
| 1 | guard found errors, or warnings under `--warn-as-error` — block merge / commit |
| 2 | caller error (bad flags, a wrong path — a `--config-dir` or `--scope` that does not exist, a component on the way that is not a directory, or a symlink loop —, scope outside root (through a symlink included), binary missing), and a conf.d path name that is not valid UTF-8 (no output can carry it; `served-values`, `effective`, `key-refs`, `key-verdict`, `parse-tree` and `compile-custom-alerts` share the one check, and the message names the bytes escaped, e.g. `"bad-\xff.yaml"`; validation used to exit 0, [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)). Exception: a `--baseline-config-dir` that does not exist is not an error; the run is judged as usual |
| 3 | files the exporter drops whole when it loads the tree, plus files da-guard itself cannot decode, plus the files the exporter's load cannot stat or read and the sub-directories it cannot list (the same list as `served-values`' `unreadable`; the report lists them under "Files the exporter cannot read", the JSON report as `unreadable`; a symlink to a directory is not one, [#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)), limited to those that bear on this run (files in `--scope`, and `_`-prefixed files in the directories above it; a directory that cannot be listed counts only when it is `--scope`, lies below it, or contains it), plus a `--scope` that cannot be read (its stat fails for a reason other than a wrong path, e.g. no permission, under a directory the running user may not enter; listed as `stat_error`, beside the `walk_error` of the directory that hides it) and a `--config-dir` that cannot be read (listed as `.`: `walk_error` when it cannot be listed, `stat_error` when it cannot be stat'ed; the reason on stderr; exit 2 before, [#2627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2627)); independent of `--cardinality-limit`. The report and stderr list them (relative to `--config-dir`); a run may list only the first file that does not decode, so re-run after fixing. Takes precedence over 1 and replaces the "vacuously safe" 0. Since [ADR-203](adr/203-conf-d-is-parsed-once.en.md) step 6 ([#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)) the exporter asks `parse-tree` before it reads each file, and drops whole every file `parse-tree` names unreadable (several documents in one file or a trailing `---` alone, a tag outside its allowed set such as `!!binary` / `!!set`, the non-specific tag `!`, a byte order mark past the start, a null key, a repeated key, a non-scalar key, …; the closed list is in the `parse-tree` section), so those files are here too (`parse_failed`); the exporter's log and `da_config_parse_refused_total` carry the `parse-tree` `kind`. The contract test `TestExitThree_NamesExactlyTheFilesTheExporterDrops` is authoritative (#2123, #2179; its corpus holds the `parse-tree` refusals above, and `TestExitThree_ParseTreeRowsAreDropped` pins which file each of those rows drops) |
| 4 | **undetermined** ([#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904), [ADR-203](adr/203-conf-d-is-parsed-once.md) §9): the tree holds what only the route generator can judge, and da-guard no longer judges routing or domain policy (it reports no routing finding at all). Judged over the **whole** `--config-dir`, whatever `--scope` says (the generator judges the whole tree), with the files and their content taken from the same result `parse-tree` prints (the files the generator reads). Each piece of evidence is `{file, field, reason}`, `reason` a closed list: `routing_key` (a mapping key at any depth that is a routing-layer key — `_routing`, any `_routing`-prefixed key misspellings included, `_severity_dedup` — or a key named `routing_profiles`; `field` is the dotted path, a list element written `[i]`), `domain_policy` (`_domain_policy.yaml` / `.yml`, any level, `field` empty; or a top-level `domain_policies` key in any other file the generator reads, `field` `domain_policies`, on which the generator refuses the whole tree in every mode, [#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)), `routing_profiles_file` (`_routing_profiles.yaml` / `.yml`, any level; `field` empty), `unreadable_outside_run` (a path `parse-tree` names unreadable that this run's exit 3 does not name: such a file outside `--scope`, and a config-named directory or a symlink to a directory (`not_regular_file`; the exporter does not read it as a file); the generator judges the whole tree and still refuses it. `field` is the `parse-tree` kind; a tree the walk cannot scan at all is `.` with `read_failure`. Replaces `generator_unreadable` since ADR-203 step 6 ([#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)): the exporter refuses every file `parse-tree` names unreadable, so such a file a run reads is exit 3 and no longer evidence too), `invalid_tenant_id` (an id under `tenants:` the tenant-id rule refuses: the exporter serves it, the generator refuses the whole tree; `field` is `tenants.<id>`), `duplicate_tenant` (one tenant id declared by two tenant files, the later file in name order named; a whole-tree run is already refused by the exporter with exit 2, a `--scope` run that does not see it reports it here; `field` is `tenants.<id>`). Fails toward 4: a misspelled key the generator would ignore counts too. Every JSON report carries `undetermined` beside `parse_failed` / `unreadable` (`[]` when there is none): the report, the report of a `--scope` with no tenant, and the report of a run that stopped while resolving (exit 3, still listing the evidence it can compute). The Markdown report adds a "Routing and domain policy: not judged" section (up to 20 items, the rest counted) with the remedy, and stderr carries one line saying the same. Remedy: run `da-tools generate-routes --config-dir <conf.d> --validate --strict` (the hint carries this run's `--config-dir`; a path holding a line break or other characters it cannot show is printed as the placeholder `<dir>`). Precedence **3 > 1 > 4 > 0**: 3 and 1 win as before; `--warn-as-error` affects 1 only. No tenant in `--scope`, no finding, but such content in the tree is 4, not the "vacuously safe" 0; a tree without it exits 0 as before. |

**`unregistered_finding_kind` ([#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904))**: every finding's `kind` comes from a closed list (the tables below, except the routing one). If a finding carries no kind from that list (a da-guard bug), the report is still written whole (both `--format json` and `md`, and to `--output`): that finding's `kind` is written as `unregistered_finding_kind` and its severity forced to `error` (the summary is recomputed), stderr carries one line saying how many findings were affected, and the exit code is 1. The value is part of the JSON contract; please report it when you see it.

**Required fields, redundant overrides and cardinality**

| Finding kind | Severity | Trigger |
|---|---|---|
| `missing_required` | error | a dotted path listed in `--required-fields` is absent from the tenant's effective config, or present with a null value (a null on a threshold key is not an opt-out; write `disable` to stop alerting); one finding per tenant and field, Field naming the path |
| `redundant_override` | warn | deleting the tenant's line changes nothing; remove it and rely on inheritance. A threshold key: the threshold rows the exporter serves stay the same from now on without the line, and no other finding owns the line. A reserved key: only one the reserved-key registry names the exporter as the one reader of (in the tenant file, the platform entry and the profile) with a shape that is no mapping or list, written as a scalar equal to the inherited one, with no other finding owning the line (today `_silent_mode` and `_state_*`). A value inherited from a refused subtree defaults key is not reported |
| `cardinality_exceeded` | error | the tenant's predicted row count (see `--cardinality-limit`) exceeds the per-tenant limit; or, within the limit, exceeds the exporter's own `max_metrics_per_tenant` (the exporter would silently truncate) |
| `cardinality_warning` | warn | the tenant's predicted row count is within the limit but above the warn tier (limit × `--cardinality-warn-ratio`); the message gives the share of the limit and the rows left |

**Routing checks ([#2280](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2280))**

⚠️ Since [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) `defaults-impact` **does not run the checks of this section**, and since [#2905](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2905) (ADR-203 §7 step 3) da-guard has no code for them: none of the findings below appear in its report (a tree carrying such content exits 4). The route generator (`generate-routes --validate --strict`) reports findings of the same names; this section stays as each kind's definition, written as da-guard reported them until then.

The routing checks look at each tenant's **resolved** routing, merged from the same three layers the route generator (`generate-routes`) uses: the root `_routing_defaults` → the routing profile named by `_routing_profile` → the tenant's own `_routing`, a shallow merge per top-level key, then `{{tenant}}` replaced with the tenant id. `_routing_enforced` takes no part, except that its `group_by` is judged for `routing_group_by_invalid` and the shape of its `match` for `routing_enforced_match_invalid`. Platform files are read from the whole `--config-dir` tree (as the generator does, [#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)): `_routing_defaults` merged shallowly level by level down the tenant's directory chain, a subdirectory's routing profiles and domain policies applying to that subtree only; never from `--scope`, so a tree-shape error outside the scope is reported by a scoped run too (the generator refuses the whole tree). The tenant layer is what the generator reads ([#2291](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2291)): the tenant file's own `_routing` / `_routing_profile` over the same keys of the root platform files' `tenants.<id>` entry (a key the tenant file writes replaces the platform's whole). The merged effective config is **not** read, so a `_routing` in a defaults block or a threshold profile is never judged as the tenant's routing; it is reported as `routing_in_unread_location`. A `--required-fields` entry that is `_routing` or starts with `_routing.` is judged against the resolved routing too; every other field still reads the effective config. The main receiver, every `overrides` entry and every ADR-104 `routes` entry get the same shape checks, and their receiver types are judged against `_domain_policy.yaml`: `forbidden_receiver_types` and `allowed_receiver_types` are separate tests, so one receiver can break both.

| Finding kind | Severity | Trigger |
|---|---|---|
| `invalid_route_entry` | error | `routes` is not a list, or an entry the generator skips (not a mapping, an unsupported key such as `continue` / `match_re`, a missing or empty `match`, an invalid label, a value that is not a non-empty string); Field is `routes` or `routes[i]` |
| `routing_value_not_string` | error | a `routes[i].match` value or `overrides[i].alertname` / `metric_group` that the route generator (through `da-guard parse-tree`, yaml.v3) reads as a non-string (`true` a boolean, `8` an integer, `2001-12-15` a timestamp, `~` null, `!!int 5`; `yes` / `on` / `1:30` are strings, #2906); Field is `routes[i].match.<label>` or `overrides[i].alertname` / `metric_group`. Same judgement as the `generate-routes --strict` ERROR (#2431). Fix: quote it, e.g. `team: "yes"` |
| `routing_group_by_invalid` | error | a `group_by` element (main route, `overrides[i]`, `routes[i]`) that, as the route generator reads it (yaml.v3), is not a string (an unquoted `8`, `true`), is empty, repeats a label listed earlier, or is `...` alongside other labels; Field is `group_by[i]`, `overrides[i].group_by[j]` or `routes[i].group_by[j]`. The root `_routing_enforced.group_by` is judged too, only when the generator renders that route; there the tenant is empty and Field is `<file>:_routing_enforced.group_by[i]`, or `<file>:_routing_enforced (<tenant>).group_by[i]` when it uses `{{tenant}}` — once per tenant, tenants without routing included, but not a tenant whose tenant-file body is null (or not a mapping) with no root platform `tenants.<id>` entry making it one — the generator does not load it (#2519). Alertmanager refuses the whole config for the last three, and groups by a label named after the text for a non-string. Same judgement as the `generate-routes --strict` ERROR (#2503). Fix: quote it (`"8"`) or remove it |
| `domain_policy_violation` | error | the main receiver / `overrides[i]` / `routes[i]` type breaks a domain policy; the message names the domain, the constraint and the layer the value came from |
| `critical_escalation_missing` | error | a domain policy sets `require_critical_escalation: true`, yet severity=critical alerts reach no pagerduty receiver: the main receiver is not pagerduty, and no rendered `routes` entry whose match has `severity: critical` sends to one ([#2325](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2325)); Field is `receiver.type`, one finding per requiring domain. A non-boolean value is reported as `domain_policy_unusable` instead (Field `<file>:domain_policies.<domain>.constraints.require_critical_escalation`) |
| `critical_escalation_leak` | warn | the tenant escalates, but this non-pagerduty destination (`overrides[i]` / `routes[i]`, the main receiver last) still receives some severity=critical alerts before any pagerduty receiver does; the message names the label set it catches. Same judgement as the generator's `--validate` WARN (not listed when an earlier sub-route's match is a subset of it, or when its match names another tenant or a non-critical severity); Field is `<ref>.receiver.type`. Never blocks |
| `unknown_routing_profile` | error | `_routing_profile` names a profile nothing defines (whitespace-only counts). `--validate` exits 1; tenant-api judges the whole tree, so every tenant's writes are refused; the output modes such as `--output-configmap` still write, and the tenant falls back to its inherited routing |
| `domain_policy_unusable` | error | a `_domain_policy.yaml` structure that cannot be used (e.g. `tenants` is not a list), or a `domain_policies:` block in a file other than `_domain_policy.yaml` / `.yml` (Field `domain_policies`, [#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)); empty tenant. The table describes da-guard as it was (only the checks that depend on it were skipped); since [#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116) / [#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126) the route generator refuses the whole tree on every one of these in every mode |
| `routing_profiles_unusable` | warn | `routing_profiles:` is not a mapping; empty tenant. `generate-routes` applies the same test, as a WARN line that does not block (#2904) |
| `routing_defaults_routes_ignored` | error | `_routing_defaults` carries `routes` (they belong in a profile or the tenant); both readers drop them before the merge, and the generator's `--validate` fails on it too |
| `routing_key_ignored` | error | A key the route generator does not read in a tenant `_routing`, a routing profile, `_routing_defaults` or `_routing_enforced` (including their receivers, `overrides` entries and `routes` entries' receivers), such as `continue`, `mute_time_intervals` or a typo; the output is as if it were absent, and the generator's `--validate` fails on it too (#2960). For a tenant's `_routing` the tenant column is that tenant and Field the path relative to `_routing` (e.g. `overrides[0].matchers`); otherwise the tenant column is empty and Field is `<file>:<key path>` (e.g. `_routing_profiles.yaml:routing_profiles.p1.continue`). Keys are judged as written (`1:` counts); null keys and anything under `http_config` are not looked at. ⚠️ A boolean, number or date key is printed as da-guard decodes it (`True:` as `true`, `1.0:` as `1`); the verdict is the same. Also reported: a `_routing*` key the generator does not read (#2983) — in a tenant's config, anything but `_routing` / `_routing_profile` (the tenant column is that tenant, Field the key, e.g. `_routing_profle`; the tenant file and the root platform files' `tenants.<id>` entries are both read); at the top level of a `_` file, anything but `_routing_defaults` / `_routing_enforced` (Field is `<file>:<key>`, e.g. `_defaults.yaml:_routing_defualts`; a top-level `_routing` in a defaults file without `defaults:` is now reported here rather than as `routing_in_unread_location`) |
| `routing_not_mapping` | error | the tenant's `_routing` (the tenant file's over the root platform files' `tenants.<id>`), as the route generator reads it (yaml.v3), is neither a mapping nor a disabling string (`disable` / `disabled` / `off` / `false`, as a YAML string; an unquoted `off` is a string too, #2906): e.g. `"slack"`, `no`, a list, null, an unquoted `false` (a YAML boolean). The generator renders no route at all for the tenant (it does not fall back to `_routing_defaults`); `--validate` and `--strict` both fail on it (#2341). Field is `_routing`. To turn routing off, write `_routing: off` or `disable` |
| `severity_dedup_invalid` | error | a `_severity_dedup` the exporter does not read (`da-guard served-values --config-facts`'s `severity_dedup_problems`, the Go check key verdict's value_unread reads): for example a quoted `"no"` or `"yes"`, an empty string, a number; or one written with a schedule (`severity_dedup_schedules`: a time window or `expires:`; the exporter reads the `default` alone). In a tenant file or a platform `tenants:` entry alike (a profile's `_severity_dedup` is not applied by the exporter at all, not even its `default`: the `profiles` row and the existing WARN name it, not this check); the generator refuses the whole tree in every mode (exit 1, [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906), [#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621)). The message names the file; the value is shown as written only when it is a plain name (else by its length). Such a value used to be read as enable in silence. The tenant column is the tenant (empty for a profile), Field is `_severity_dedup` |
| `routing_profile_invalid` | error | a tenant's `_routing_profile` is neither a profile name (a string) nor null: for example a mapping (a time-window schedule `{default: p1, overrides: [...]}` included), a number, a boolean, a list; the generator refuses the whole tree in every mode (exit 1, [#3269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3269)). Such a value used to be skipped in silence, leaving the tenant on the default route. `check_routing_profiles.py` reports it as an ERROR with the same judgement and message (with or without `--strict`, exit 1). The tenant column is the tenant, Field is `_routing_profile` |
| `invalid_tenant_id` | error | a declared tenant id that is not a DNS-1123 label (1-63 lowercase letters, digits and `-`, starting and ending with a letter or digit; [ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.en.md)): empty, upper case, `_`, `.`, a space, or longer than 63 characters; the generator refuses the whole tree in every mode (exit 1; #2341, ADR-202). The message cites the schema's description of the rule. An empty id used to render a `tenant=""` matcher, which caught platform alerts that carry no tenant label. The tenant is the id (empty for an empty id) and Field is `<tenant file>:tenants.<id>` |
| `routing_defaults_not_mapping` | error | a `_routing_defaults` (a root `_` file, or a subdirectory's defaults carrier) that is neither a mapping nor null; the level contributes nothing, and the generator's `--validate` and `--strict` both fail on it (#2341). The tenant is empty and Field is `<file>:_routing_defaults` |
| `routing_enforced_match_invalid` | error | an enabled root `_routing_enforced` whose `match` is not a list of non-empty strings (the `routes[i].match` mapping `{severity: critical}`, a single string, `[1]`, `[~]`, ...); the generator renders no enforced route from that block and `--validate` fails on it (#2989). Before, the generator dropped such a `match` without a word and the NOC route received every alert. The tenant is empty and Field is `<file>:_routing_enforced.match` |
| `routing_enforced_match_migrated` | warn | the `match` of the `_routing_enforced` in force holds a matcher on `da_migrated` (any operator or value, one of several matchers in an element included; the name only in a value, such as `alertname="da_migrated"`, is not one). Only migrate-rule's alerts carry that label, and the shadow route takes a shadow tenant's migrated alerts before the enforced route, so such a matcher leaves the NOC route only a cut-over tenant's migrated alerts, or none of them. The route is rendered as written and nothing blocks, `--strict` included ([#4368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4368)). The tenant is empty and Field is `<file>:_routing_enforced.match[i]` |
| `routing_enforced_match_alert_source` | warn | the `match` of the `_routing_enforced` in force holds a matcher on `alert_source` still written for tenant alerts without that label, as before [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273): `alert_source=""` (or any matcher that matches the empty value and not `tenant`, such as `!~".+"`) leaves the NOC route **no tenant alert at all**; `alert_source!=""` or `=~".+"` (matching `platform` and `tenant`, not the empty value) takes the tenant alerts too, so they are **sent twice**, here and on their own route. A matcher whose value names `tenant` (`="tenant"`, `!="tenant"`), `!="platform"` and `="platform"` are not judged. The route is rendered as written and nothing blocks, `--strict` included ([#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927)). Fix: `alert_source="tenant"` for tenant alerts only; `alert_source!="platform"` for every alert but the platform's (custom rules without the label included). The tenant is empty and Field is `<file>:_routing_enforced.match[i]` |
| `routing_in_unread_location` | error | a `_routing` or `_routing_*` key where the generator never reads it: inside the `defaults:` block of any `_defaults.yaml` (root or nested), or inside a threshold profile of a root platform file's `profiles:` (a `_routing*` key the generator does not read at the top level of a `_` file is reported as `routing_key_ignored` since #2983, not as this finding). The exporter merges one in a defaults block into the effective config, but no route is rendered from it. **Threshold profiles** ([#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)): every routing-layer key is reported — `_severity_dedup` and any key starting with `_routing`, the same predicate as the keys the exporter does not fill into a tenant — whether or not a tenant elects the profile and whatever `--scope`. The generator reads these keys from the tenant's own entry only (its tenant file, or its entry in a root platform file's `tenants:`), and the exporter does not fill a profile's copies into the tenant either (it logs one ERROR per load and counts them on `da_config_profile_routing_keys`), so they have no effect on any tenant and the routes and inhibit rules rendered do not change. Migration: rewrite `_routing` as a routing profile in `_routing_profiles.yaml` and set `_routing_profile` in the tenant's entry (or write it into the tenant's own `_routing`); write `_severity_dedup` and `_routing_profile` into the tenant's own entry; then delete them from the profile. Empty tenant; Field is `<file>:<key path>` (e.g. `_profiles.yaml:profiles.p1._routing`); the message points to the root's `_routing_defaults`, `_routing_profiles.yaml`, or the tenant's own file. ⚠️ In the **root** `_defaults.yaml`, a `defaults:` block carrying `_routing*` fails the exporter's decode and the file is dropped whole, so that spelling shows up as exit 3 (`parse_failed`), not as this finding; only a nested `defaults:` block produces it. A top-level `_routing_defaults` in a nested `_defaults.yaml` is read since #2326 and not reported; one at the top level of any **other** `_` file below the root (e.g. `team/_routing.yaml`) is not read (the same file at the root would be), is reported as this finding, and fails the generator's `--validate` too. Since #2904 the generator reports this kind for every place above and fails `--validate` on it (the root `defaults:` case, exit 3 in da-guard, it reports as well). A non-string key in `profiles:` or in a profile no longer hides the `_routing` beside it (#2904). Separately, a tenant with `_routing: disable` is still reported `missing_required` under `--required-fields _routing*`, and the message says the routing is explicitly disabled |
| `routing_enforced_below_root` | error | a file below the root carries `_routing_enforced` (read at the root only; #2326). The generator refuses the whole tree (exit 2) |
| `routing_defaults_null_below_root` | error | `receiver` or `overrides` written as null in a subdirectory level's `_routing_defaults`; the generator refuses the tree (exit 2) |
| `routing_profile_duplicate` | error | one routing-profile name defined in two files (root `.yaml` beside `.yml` included); the first definition in name order (root first) is kept and Field names the later one; the generator refuses the tree (exit 2) |
| `domain_policy_out_of_scope` | error | a subdirectory's `_domain_policy.yaml` names a tenant outside that subtree; the entry is not enforced |

One tenant id declared by two tenant files is rejected by the exporter's own resolution (`duplicate tenant ID`): da-guard exits 2 before any check runs.

None of these puts a file on the exit-3 list; a platform file whose syntax the exporter cannot read is still named once, by exit 3.

**The `defaults:` wrapper of `_defaults.yaml` ([#2386](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2386))**

| Finding kind | Severity | Trigger |
|---|---|---|
| `root_defaults_unwrapped` | error | the conf.d root defaults file (`_defaults.yaml` / `.yml`) has a `defaults:` that is not a mapping (the key is absent, or present with no value), and its top level holds thresholds (keys with no `_` prefix) and reserved keys other than `_routing*` ones (e.g. `_severity_dedup`, `_silent_mode`, `_state_*`). Not listed: fields of the exporter's root config struct (e.g. `state_filters`, `max_metrics_per_tenant`); `_routing_defaults` / `_routing_enforced`, which other tools read at the top level; `_metadata`, which the defaults merge drops at every level; `_routing*` keys (the route generator does not read routing from a defaults file; a misplaced one is `routing_in_unread_location`); any other `_` key (e.g. `_x: &x`, a key that only carries a YAML anchor). The defaults merge then reads the whole document, so the merged config behind `/effective` and the other checks shows those keys; the exporter's root decode reads thresholds only from a `defaults:` mapping, so `/metrics` does not carry them from this file, and the load logs nothing. Measured: a top-level threshold was absent from `/metrics`; a top-level `_severity_dedup: disable` showed `disable` on `/effective` while `/metrics` served `enable`. Empty tenant; Field is the file name; the message names the keys and says the root `defaults:` holds numbers only; when `_custom_alerts` is among them it also says that no reader takes it from a `_defaults.yaml` and the list goes in a tenant's entry, a root platform file's `tenants:` or a profile ([#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042); `defaults_toplevel_ignored`'s root message says the same). Root only: below the root, the merged config of an unwrapped file is what is served |
| `defaults_toplevel_ignored` | error | a defaults file at any level whose `defaults:` is a mapping (`{}` included, and a YAML `!!set`) while its top level also holds the keys listed above. The defaults merge then reads only that mapping (the exporter's `ExtractDefaultsBlock`), and those keys appear in no tenant's `/effective`; with `defaults:` and no value the merge reads the whole document, and nothing is reported. Measured on a subtree: wrapped this way, a top-level threshold and `_severity_dedup` were no longer served on `/metrics`; `_silent_mode` and `_state_*` changed `/effective` only (they were not on `/metrics` in any shape). Empty tenant; Field is the file path; the message names the keys. Below the root it suggests moving them under `defaults:` or leaving `defaults:` with no value — except the keys subtree defaults do not support (those `subtree_default_reserved_key` reports, such as `_silent_mode`, `_severity_dedup`, `_state_*`): moving them would only trade this finding for that one, so they get that finding's per-key fix instead (today they have no effect at the top level — they are in neither `/effective` nor what the exporter serves — so deleting them from the file keeps things as they are; and "leave `defaults:` with no value" is then not suggested either) ([#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)); at the root it says the root `defaults:` holds numbers only |
| `root_defaults_critical_key` | warn | the conf.d root defaults file's `defaults:` mapping holds a `<key>_critical` (either spelling; `_state_` / `_silent_` keys excluded) while `<key>` has no value at the root or from the built-in layer ([#4173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4173)). A root `<key>_critical` is every tenant's critical default (used when the tenant writes none, overridden by the tenant's own), but the exporter serves a critical row only over a valued base, so this line serves nothing. Fix: give `<key>` a value at the root, or delete the line. Not reported over a valued base: that is the platform's critical value, and a tenant writing the same value is reported `redundant_override`. Empty tenant; Field is `<file>:defaults.<key>` |

All three skip a file the exporter drops (still named only by exit 3).

**Subtree defaults keys the exporter cannot deliver ([#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976))**

| Finding kind | Severity | Trigger |
|---|---|---|
| `subtree_default_undeliverable` | error | a tenant inherits a threshold key from a subtree `_defaults.yaml` that neither the conf.d root `_defaults.yaml` nor `optional_overrides:` declares (a threshold-registry key is built into the readers and counts as declared, so it is not reported here). The tenant's effective config (`/effective`) shows a value for it, but the exporter serves no series for it, so that alert can never fire; at load time the exporter logs an ERROR and counts the tenant on `da_config_subtree_undeliverable_tenants`. The verdict is taken from the exporter's own load of the tree; da-guard judges nothing itself, and reports tenants under `--scope` only. Fix: declare that threshold key in the root `_defaults.yaml` or in `optional_overrides:`. A `<base>_critical` also needs its base to hold a value in the root `defaults:` or from the built-in layer (a registry base always counts as valued, off included; the exporter serves a critical row only for such a base; neither `optional_overrides:`, a root null, nor the tenant writing the base counts), otherwise it is reported here too (a root `defaults:` value for the same `_critical` key changes nothing: it is only the critical default, which needs a valued base as well), the fix being a value for the base in the root `defaults:` ([#3378](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3378); before it, such a value was written into the tenant's config and neither served nor reported). Tenant is the tenant; Field is the key. `served-values` lists the key in `unserved` too. Three kinds of key are not reported: reserved keys (such as `_metadata`, `_profile`, `_state_*`) and keys the exporter never serves as a threshold row (`_silent_*`, `_state_*`, `_severity_dedup`, `_routing*`) — declaring either kind at the root is not a fix (no `_` key makes a threshold row in any layer); they are reported as `subtree_default_reserved_key` below ([#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)) — and keys the subtree switches off in every window (a `disable` value and the like), which are simply not reported. The exporter's ERROR and `da_config_subtree_undeliverable_tenants` read this same verdict and count none of the three kinds; for the last one the exporter logs one WARN instead, in case the key is misspelled ([#3379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3379)). No `_` key is a threshold: the exporter makes no threshold row of one in any layer (one the registry does not list, such as `_myth`, included), so none is reported here but as `subtree_default_reserved_key` ([#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045); before it, a `_` key the registry does not list was served as a threshold and reported here). Exits 1 without `--warn-as-error` |
| `root_default_refused` | error | a threshold under the root `_defaults.yaml`'s `defaults:` whose value the exporter does not read ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140), [#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)): its text through `parseThresholdNumber`, the way a tenant's value is read — `NaN`, `-Inf` (non-finite), `.nan`, `abc`, `false`, `off`, `0x10`, `1e999`, `70:critical` (a root default takes no `:severity`) and the like. The exporter serves no default row for it, and the key is read like an `optional_overrides:` declared key: a tenant's own value (its `<key>_critical` too) is served, a tenant that writes none has no series. A key the platform ships armed (`arming: default` in the threshold registry) is the exception: it falls to the platform's value built into the readers and is served for every tenant ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §11); the message names that value. The verdict is the exporter's decode itself (`pkg/config` `RootDefaultRefusals`), and the message quotes the text written; a `_` key is not reported. Tenant is empty, Field is `<file>:defaults.<key>`; reported for a tree with no tenant too. ⚠️ **Behavior change**: before #3250 it was `root_default_non_finite` and named `.nan` / `.inf` only; any other scalar it does not read made the whole file dropped (exit 3) and exits 1 now; a value such as `0x10`, served before as yaml.v3 read it, goes exit 0 → 1. `disable` is a valid root value only for a key of the readers' built-in layer — one the platform ships armed, or one it ships no value for (`arming: operator`), a retired key name included (the whole tree opts out, [ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §11); for any other key it is still reported here, and the root takes none of the aliases `false`, `off`, `disabled` — the message says to write `disable`. Fix: write a finite number; for a key the platform ships armed, delete the line to keep the platform's value or write it `disable` to switch it off for the whole tree, and list any other key under `optional_overrides:` instead (listing a default-armed key there does not switch its alert off; see `root_optional_builtin`) |
| `root_defaults_reserved_key` | error | a registered `_` key under the root `_defaults.yaml`'s `defaults:` (`_silent_mode`, `_severity_dedup`, `_state_*`, `_profile` and the like; not `_metadata`, and not a routing key — `_routing` or one starting `_routing_` — which `routing_in_unread_location` reports; a key under the `_routing` prefix that is no routing key, such as `_routingfoo`, is reported) ([#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)). The exporter reads the root `defaults:` for thresholds only, so the value reaches no tenant, while `/effective` shows it as inherited (`not_served`: `root_defaults_reserved`); a tenant writing the same value is not reported `redundant_override` either (dropping its line changes `/metrics`). The fix depends on the key's readers and is worded from the registry (the same sentence as `subtree_default_reserved_key`'s): most go in the tenant's own entry; `_state_<filter>` may instead set `state_filters.<filter>.default_state` in the root; one read at the top level alone (`_policies`) moves to the file's top level. **Behavior change**: before #3250 a non-numeric value dropped the whole file (exit 3) and a number was not reported; both are reported now (error, exit 1) |
| `root_dimensions_critical_base` | error | a `<key>_critical` (either spelling) declared as a base under the root `_defaults.yaml`'s `dimensions:` ([#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)). `<key>_critical` is the name of `<key>`'s critical tier, not a base, so the declaration declares nothing: no `<key>_critical{…}` key is served, and the verdict reads it `unread` (`no_row` or `undeliverable` by where it is written; a `disable` value is reported `disable_noop`; a key a Policy-as-Code rule names reads `read`, `policy_engine` reading it). A per-dimension critical threshold is `<key>{label="v"}: "N:critical"`, its labels declared under `<key>`. The field is `<file>:dimensions.<base>`; the exporter also logs a WARN at load. **Behaviour change**: with such a base declared, `<key>_critical{…}` used to be served as a metric of its own (`metric="<key without its component>_critical"`, severity=warning), which no rule pack reads while the key verdict read it as `read`; it is now not served and da-guard exits 1 |
| `root_optional_builtin` | error | the root `_defaults.yaml` lists a threshold the platform ships armed (`arming: default` in the threshold registry) under `optional_overrides:` while its `defaults:` gives it no number (absent or `null`) ([#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)). The readers build the platform's value in, so every tenant still gets it, and the list does not switch the alert off ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §11). To switch it off for the whole tree, write `<key>: disable` under the root `defaults:` (for part of it, in a subdirectory `_defaults.yaml` or the tenant files); to serve your own number, give it one under `defaults:`; then delete the entry. Field is `<file>:optional_overrides.<key>`. |
| `root_disable_family_value` | error | the root `_defaults.yaml`'s `defaults:` writes a key of the readers' built-in layer as `disable` and also gives a value to the same family's `<key>_critical` or dimensional `<key>{…}` ([#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)). A root `<key>{…}` and a root `<key>_critical` (the critical default, [#4173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4173)) go off with the base and reach no tenant that gives the base no value of its own. Either way it contradicts the `disable` ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §11). Fix: delete one of the two lines — the `disable` to serve the family, the family value to keep it off. Field is `<file>:defaults.<family key>`. |
| `root_default_null_undeclared` | warn | the tenant side (the tenant file, a root platform file's `tenants:` entry or a profile) sets a threshold key that the root `_defaults.yaml` writes as null (`k:`, `~`, `null`) under either spelling. A null is no write ([#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518)), so the root does not declare the key and the exporter serves no series for it: that alert can never fire. Before the upgrade the null decoded to a threshold of 0 and the tenant's own value was served, so this is where behavior changes on upgrade. The verdict is taken from the exporter's own load of the tree, for tenants under `--scope` only; `served-values` lists the key in `unserved` too. Fix: give it a number in the root `_defaults.yaml`, or list it under `optional_overrides:` (declared without a platform value; the null line may stay or go). No `_` key is a threshold or makes a threshold row in any layer, so a number is no fix and it is not reported ([#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)). A tenant-side `<key>_critical` whose `<key>` the root writes as null (either spelling) is reported here too: the critical row is served only when the root `defaults:` holds `<key>`, so the only fix is a number for `<key>` at the root (which also serves `<key>` at warning severity to tenants that do not set it); listing it under `optional_overrides:` does not serve the critical row. A `<key>_critical` whose `<key>` the root never wrote is not caused by a null and is not reported here. A value a subtree `_defaults.yaml` hands down is reported by `subtree_default_undeliverable`, not here as well; a key the tenant switches off (`disable` and the like) is not reported |
| `schedule_null_value` | error | a threshold is written as a **schedule with override windows** and holds a null: a null window entry, a window's `window:` or `value:` written as null, or a null `default:` beside windows ([#2708](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2708)). The shape has no defined meaning and is refused at validation time. Checked in: the `tenants:` entries of tenants in `--scope` (tenant files and root platform files), each level's selected `_defaults.yaml` defaults block, and root platform files' `profiles:`; a file the exporter drops is skipped (still named only by exit 3). Field is `<file>:<section>.[<tenant or profile>.]<key>`; the tenant column is the tenant for a `tenants:` entry. Fix: give the default and every window a value; to leave that layer without a value, remove the key or write `null` |
| `value_not_served` | error | a threshold value the tenant's effective config shows is not served as written by `/metrics` ([#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065)). The verdict is the tenant's `not_served` (the same function as `da-guard effective`), five reasons only; the message starts with the reason, then names the file, the consequence and the fix: `value_unparsed` (not a finite number the exporter reads — `NaN`, `Inf`, `-Inf` included ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)); so is `disable:critical` on a threshold row, whose message names `disable` and `<key>_critical: disable` ([#3141](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3141)) — or a severity suffix other than `warning` / `critical` in any letter case, e.g. `70:high`, `70:`, [#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071); the platform default is served instead), `value_unparsed_dropped` (a `_critical`, dimensional or `optional_overrides:`-declared key whose value does not parse and has no default to fall back to; that alert can never fire), `window_invalid` (a schedule override whose `window:` is not accepted — not a UTC `HH:MM-HH:MM`, missing, or starting where it ends — so that window never applies), `value_rejected` (a subtree `_defaults.yaml` value that is not threshold-shaped; the tenant keeps a shallower level's value), `spelling_duplicate` (the winning layer's mapping writes the threshold under another spelling too; [#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)). One per (tenant, key), Field is the key; threshold keys only (not `_`-prefixed) — the other reasons and reserved keys in subtree defaults have findings of their own. ⚠️ **Behaviour change**: a tree with such a value that used to pass (exit 0) now exits 1; since [#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071) so does a tree writing a severity suffix such as `70:high` or `70:` (it exited 0 while the exporter served a severity no rule selects, silencing the alert); since [#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140) so does a tree whose tenant side or subtree `_defaults.yaml` writes a non-finite number such as `"NaN"` or `"-Inf"` (it exited 0 while the exporter served it, so the alert never or always fired); since [#3209](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3209) a `_custom_alerts` entry whose `threshold:` the exporter rejects (`abc`, `NaN`, `70:high`, …; the entry serves no series) is the same finding, Field `_custom_alerts[<index>]`, the message starting with `value_unparsed_dropped` and naming the entry, the value and the exporter's reason (it exited 0, only served-values marking it `rejected`). Fix: rewrite the value or the window as the message says |
| `custom_alert_duplicate_series` | error | an entry of the tenant's `_custom_alerts` has the shape and severity of an earlier entry of the list, whatever its name or mode (two `slo_burn_rate` alerts of one shape too: they share one `user_slo_objective{tenant, recipe_id}`). With the same name too, the whole `/metrics` answered 500 ([#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)); with another name or mode, the shape's shared rule failed to evaluate and **no tenant** got an alert of that shape and severity ([#3112](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3112)). The exporter keeps the first entry, drops this one and counts it on `da_custom_alert_parse_errors`. The verdict is the exporter's own load of the tree: the tenant-api preflight's stricter "one name" rule is not reported here. Field is `_custom_alerts[i]`. ⚠️ **Behaviour change**: such a tree now exits 1 instead of 0. Fix: delete one of the two entries |
| `custom_alert_rejected` | error | the exporter rejects an entry of the tenant's `_custom_alerts` for a field other than `threshold:` (a `window:` that is not a positive Prometheus duration, a `for:` outside its enum, a `quantile:` or `objective:` out of range, a recipe or a field the recipe contract does not have, a list where a field takes a single value, a missing `name` …; a refused `threshold:` itself is `value_not_served`): the entry serves no series, the alert can never fire, and it counts on `da_custom_alert_parse_errors`. An entry switched off (`threshold: disable` …) whose threshold alone would be refused is not reported (an opt-out the exporter accepts); one with an unknown field or an invalid `window:` is, switched off or not. The verdict is the exporter's own (`config.CustomAlertEntries`); which kind an entry gets is `guard.CustomAlertFindingKind`, which `da-guard served-values` prints per entry as `custom_alerts[].finding`. Field is `_custom_alerts[i]`. Entries are judged one by one: a wrong one does not stop the tenant's others from being served. Only a `_custom_alerts` that is not a list is unread as a whole, one finding on Field `_custom_alerts`. ⚠️ **Behaviour change ([#3235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3235))**: such a tree now exits 1 instead of 0; a `da-guard write` call that adds such a finding is refused (worsened). A `_custom_alerts[i]` finding is matched by its ordinal among the tenant's findings of that kind, not by its index: deleting an entry before one already rejected only shifts its index and is not a worsening (#3209's `value_not_served` and duplicates were misjudged that way too, and are fixed with it). Fix: correct the field the reason names, or delete the entry |
| `custom_alert_over_cap` | error | a tenant's own `_custom_alerts` (its tenant file, or its entry under a root platform file's `tenants:`) asks the exporter to serve more rows than the per-tenant cap of 20 ([#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)). Counted as the exporter serves them, before the per-tenant metric limit truncates them: a switched-off recipe serves none and is not counted, an `slo_burn_rate` counts 2, an entry dropped as a duplicate is not counted (tenant-api's write check refuses a duplicate outright); a list a profile fills in is a shape the tenants using it share and is not counted. `validate-config` reports it on its `guard_errors` row. Field is `_custom_alerts`. Fix: remove recipes, or move ones several tenants share into a profile |
| `metrics_not_gatherable` | error | the exporter's `/metrics` cannot be gathered for this tree: two keys give one series (e.g. `X: "70:critical"` beside `X_critical`, a regex label `q=~` beside an exact label `q_re=`), so the whole scrape answers 500 for every tenant ([#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)). It Gathers the production collectors at every schedule segment of the day; the message names the tenant and keys where it can. It covers the whole tree, whatever `--scope` says; the tenant column is empty. ⚠️ **Behaviour change**: such a tree now exits 1 instead of 0. Fix: keep one of the keys |

**Reserved keys in subtree defaults ([#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388))**

| Finding kind | Severity | Trigger |
|---|---|---|
| `subtree_default_reserved_key` | error | a subtree `_defaults.yaml` in a tenant's defaults chain (not the conf.d root's) writes, in its defaults, a reserved key (such as `_state_*`, `_silent_mode`, `_severity_dedup`, `_metadata`, `_profile`) or a key the exporter never serves as a threshold row (`_silent_*`, a `_` key the registry does not list — see [#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045) — and the like). Subtree defaults do not carry these keys: the exporter applies none of them, whatever the value. Reported only for a non-null value (a null means the level does not write the key), whatever the tenant side writes; what `/effective`, `not_served` and `/metrics` show depends on the tenant side — see [the table in the inheritance and merge specification §4](design/conf-d-inheritance.en.md#4-a-threshold-written-as-null-is-the-same-as-not-writing-it-at-that-level) ([#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341)). The message names each subtree file writing the key, with the value where it renders as one line of YAML (e.g. `` `a/_defaults.yaml`: `_silent_mode: disable` ``; otherwise the file alone). The fix depends on the key, and the message gives the one that applies: a recognised reserved key (a `_state_<filter>` whose filter the root declares included) — delete it from every listed subtree file, which leaves what the exporter serves unchanged; to have a value take effect, write it in each tenant's own `tenants:` entry (for `_state_<filter>`, or change `state_filters.<filter>.default_state` in the root `_defaults.yaml` — ⚠️ that affects every tenant in the tree); `_custom_alerts` gets a message of its own: no reader takes it from a `_defaults.yaml`; write it in each tenant's entry, a root platform file's `tenants:`, or a profile its tenants select; `_state_<filter>` whose filter is not declared — nothing reads it anywhere, a tenant's entry included: declare the filter under the root `state_filters:` (again tree-wide) or delete it from the file; a key that is not recognised (such as `_silent_x`: never served as a threshold row, and not a reserved key; or `_routingProfile` / `_routings`: they only start with a reserved prefix, and no reader looks them up by name) — the exporter does not read it, the message does not call it reserved, delete it from the file; an empty filter name is written `""` in the message (e.g. `state_filters."".default_state`). When `defaults:` has no value or is absent, the merge reads the whole document and such top-level keys are reported too, `_custom_alerts` included: at the top level or under `defaults:`, the exporter does not serve it and the custom-alert compiler builds no rule for it (see [ADR-105 §3](adr/105-custom-alert-engine.en.md)). Routing keys (`_routing` and `_routing_*`, by the route generator's own test) are not reported here; the route generator judges them (`routing_in_unread_location` and the others; da-guard only lists them as undetermined evidence). A key that merely starts with `_routing`, such as `_routingProfile`, is not a routing key: it is reported, as a key that is not recognised (delete it). The verdict reads the defaults chain of the exporter's own load of the tree, for tenants under `--scope` only; the root `_defaults.yaml` is out of scope. Tenant is the tenant; Field is the key. A tenant entry setting the same value as such a subtree key is not reported as `redundant_override`: the subtree's value is not applied, so the tenant's own key is the one in effect. ⚠️ **Behaviour change ([#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341))**: this was a warning (exit 0; 1 only under `--warn-as-error`) while the exporter still applied a `disable` or a number; it is now an error — a tree carrying such a key exits `1` instead of `0`, and a `disable` that used to work no longer does |

**`served-values`**

| Flag | Default | Description |
|---|---|---|
| `--config-dir <path>` | (required) | conf.d/ root |
| `--at <RFC3339>` | now | Instant to resolve at (schedule windows, `expires`, silence / maintenance end times all follow it) |
| `--schedules` | off | Also print each tenant's `schedules` (per-segment thresholds, below); resolves the whole tree once more per part of the day in which some schedule changes, and is not computed without it |
| `--schedules-only` | off | Print each tenant's `schedules` and none of the tenant fields read at the `--at` instant alone, such as `values` (the document's top-level `at` stays): each tenant's entry is `{"schedules", "unserved_thresholds"}` only, and an `--at` inside a part of the day where `Gather` fails does not exit 2 — that part is a segment carrying `error` as any other — so the time of day of `--at` (default: now) cannot change the result; `--at` still decides whether an `expires:` has passed, so two `--at`s with an expiry between them differ ([#3877](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3877)). `unserved_thresholds` ([#4073](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4073)) holds the threshold keys (no `_` prefix) the default mode's `unserved` lists at every minute of the day: keys of the tenant's merged config, written or inherited, root `defaults:` dimensional defaults, and keys the build cannot deliver, keyed and valued as in `unserved`, judged as having no value in any segment of `schedules` (an `expires:` judged at `--at` there too). It is `null` for every tenant when `ungathered` is not empty: nothing is served in such a part, so whether a key would have been is not known (a key served only then has no `schedules` entry at all). No `_` key is listed; see the default mode's `keys` or `--config-facts`. For readers that judge the whole day and read no instant (`validate-config`'s `tier_inversion`). Not with `--schedules` (the two documents differ in shape) or `--disable-effects` (there are no `keys` to fill): exit 2 |
| `--config-facts` | off | Print, for each tenant, only the fields the exporter reads at no instant: `custom_alerts`, `custom_alerts_error`, `custom_alerts_finding` (as in the default mode), `metadata` (`_metadata` as the exporter's resolver reads it, the default mode's `values._metadata`), `expected_exporters` (`_expected_exporters` as the exporter reads it: the entries the tenant declares, as written — a kind, or the per-cluster `kind@cluster` — the default mode's `values._expected_exporters`, still a list of strings; `[]` when it declares none or the value is not read, [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)) `routing` (the default mode's `routing`; its resolver takes no instant; absent when no `_routing` is usable, [#4109](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4109)) and `severity_dedup` (`enable` / `disable`, `ResolveSeverityDedupLogf`'s reading, the default mode's `values._severity_dedup`; a value it does not read is enable, as the exporter serves it). The document adds `severity_dedup_problems` (the load report's `ValueProblems` for `_severity_dedup`, judged in the file and layer that write it: `{file, layer, owner, problem, value}`, `layer` being `tenant` / `platform_tenants` / `profile`) and `severity_dedup_schedules` (the `tenants:` entries written with a time window or `expires:`, `{file, section, owner}`; a profile's is not listed, as the exporter does not apply that key in a profile): the tree's verdict, not narrowed by `--tenant`. The route generator reads this once per load, for its static severity-dedup inhibit rule and the custom-alert delivery check alike ([#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621), [#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)). Nothing is resolved or gathered, so neither the time the run starts at nor a part of the day `/metrics` cannot be gathered in changes the result, and it costs one load. `custom_alerts[].status` is the exporter's walk of the entry: whether `/metrics` can be gathered, and the per-scrape `max_metrics_per_tenant` truncation, are not in it. For readers whose verdict must not change with the time they run at and that read no value ([#3918](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3918)); the document carries no top-level `at`. Not with `--at`, `--schedules`, `--schedules-only` or `--disable-effects` (they have nothing to read here): exit 2 |
| `--disable-effects` | off | Also give each key in `keys` that reads `disable` in some part of the day its `disable` (`noop` / `effective`, below), and each family key a base's `disable` turns off in some part of the day its `switched_off_with` (that base, [#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)); takes as many rounds as one tenant has `disable`s at most, and is not computed without it |
| `--tenant <id>` | (every tenant) | Compute only this tenant; repeatable. The whole tree is still read: the platform files, `parse_failed` / `unreadable` / `skipped` and the refusal of a tenant declared twice are the whole tree's. Each requested tenant's entry is its entry in the whole-tree output; the document also carries `tenants_requested` (sorted, deduplicated) and `tenants_absent` (the ones the tree has none for, e.g. deleted or written where the exporter does not read; `[]` when none), not an exit 2. Whether `/metrics` can be gathered is judged over the requested tenants only: every series carries its tenant label, so another tenant's whole-scrape 500 and its error segments under `--schedules` are not seen here — a caller judging a write names every tenant the written file declares before and after it ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §5) |

The values come from the exporter's own load and resolvers; the subcommand judges nothing itself. JSON output: `schema` (today `da-guard.served-values/v7`; the Python readers refuse any other value: an earlier version, or no field at all, is taken as coming from a da-guard older than the tool and asks for an upgrade, while a value they do not know (perhaps a newer one) is named only as a schema mismatch, never as older — exit code 2 either way, [ADR-204](adr/204-config-diff-compares-rendered-output.en.md)), `parse_failed` (files the exporter's load skips whole; `[]` when none), `skipped` (files the load reads but serves no tenant from: a name not starting with `_` and no `tenants:`, or an empty one; each a `file` and a `reason`; `[]` when none), `unreadable` (files the load skips because their stat or read fails, e.g. no permission or a dangling symlink, and sub-directories it cannot list, everything under them skipped; each a `file` and a `reason`, which is only ever `stat_error`, `read_error`, `walk_error` (then `file` is the directory) or `special_file` (not a regular file: a FIFO, a socket, a device, or a symlink to one; never opened, #2939); a symlink to a directory is not listed; `[]` when none) and `tenants`, each with `values` (every threshold key `/metrics` emits a row for, canonical name → value, plus the reserved keys as the exporter's resolvers read them at `--at`), `severities` (each threshold key's severity label) , `unserved` (keys of the tenant's merged config absent from `values`, switched-off ones included; also the keys of the root `defaults:` the tenant does not write that serve it no row — a dimensional key and a `_` key the registry does not list ([#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)) — with the root's value; also the threshold keys the tenant inherits from a subtree `_defaults.yaml` that the exporter cannot deliver — neither the root `_defaults.yaml` nor `optional_overrides:` declares them; reserved keys, keys the exporter never serves as a threshold row and switched-off keys are not included — the same set as da-guard's `subtree_default_undeliverable`. For those keys the value is that of the deepest level that writes the key in a threshold shape (a deeper level writing another shape, such as a YAML bool, is skipped), in the exporter's normalised form (`1e6` becomes `"1e+06"`), [#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976)), `dropped` (keys whose row `/metrics` drops because the exporter cannot build its series; the reason for each dropped row) and `state_filters` (every state filter on for the tenant at `--at` → `{"severity": …}`, the severity label of its `user_state_filter` row on `/metrics`; a filter that is off has no entry; `{}` when none. `_state_<filter>` in `values` stays true/false, [ADR-204](adr/204-config-diff-compares-rendered-output.en.md)) and `time_boxes` (the time-boxes the exporter honours on an operational mode: one entry per silenced severity for `_silent_mode`, one for a structured `_state_maintenance` (when the maintenance filter is declared; without it maintenance is not in force), each `{"target"` (`_silent_mode` only)`, "expires", "expired"}` — `expires` as the exporter parsed it (RFC3339, sub-second digits kept), `expired` its verdict at `--at`; a mode with no time-box, or one the exporter ignores, has no entry; `{}` when none. `values` only says whether a mode is in force at `--at`; extending it or making it open-ended shows only here), `custom_alert_rows` (the rows the tenant's `_custom_alerts` asks `/metrics` to serve, counted before the per-tenant metric limit `max_metrics_per_tenant` truncates them: a switched-off recipe is not counted, an `slo_burn_rate` counts 2, an entry dropped as a duplicate is not counted; the `_custom_alerts` of `values` is what survives the truncation. It is what the per-tenant cap on custom alerts is judged on, [#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042); `0` when none), `custom_alerts` (every element of the tenant's `_custom_alerts`, in declaration order, as the exporter's resolver judges it: `index`, `spec` (the entry as decoded), `status` (`served`; `disabled` — switched off, and served given a value, else it is `rejected`; `rejected`; `duplicate` — dropped because an earlier entry already serves its shape and severity), `reason` (why, for `rejected` and `duplicate`), `recipe_id` and `severities` (for `served` and `disabled` only: the rows it serves, or would serve switched back on). Not truncated by the per-tenant metric limit. It is what the custom-alert compiler compiles, [#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042); `[]` when none, and when the list does not decode; a `rejected` entry rejected for its `threshold:` — not a finite number the exporter reads, the threshold rows' own verdict — also carries `refused`, `non_finite` or `unparsed`, [#3209](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3209); `finding`: the kind of the finding da-guard reports for the entry — `value_not_served`, `custom_alert_duplicate_series` or `custom_alert_rejected` — `null` for a served, disabled or switched-off one, always present (Go's `guard.CustomAlertFindingKind`, [#3234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3234), [#3235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3235))), `custom_alerts_error` (why the tenant's `_custom_alerts` does not decode, the exporter then serving none of it; absent when it decodes), `custom_alerts_finding` (the kind of the finding da-guard reports for a block that does not decode, `custom_alert_rejected`; `null` when it decodes, always present; [#3235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3235)), then `routing`, `keys` and `key_checks`. `key_checks` ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §11) is the exporter's two checks on the tenant's keys, one record `{kind, key, head, replacement_head, reason}` each, sorted by key then kind, `[]` when none, always present ([#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)): `kind` is a closed set — `version_label_regex` / `version_label_empty` / `version_label_default` / `version_label_charset` (a dimensional key whose `version` label fails the exporter's check) and `renamed` / `renamed_shadowed` / `renamed_critical_dimensional` / `renamed_over_refused` (a key in a retired spelling, #1231; the last when the new spelling beside it writes a value the layer does not take, so the retired one is served, #4253); `key` is the whole key as the config writes it and `head` its metric name (before `{`), the only two fields carrying the author's text; `replacement_head` is a renamed key's new metric name (`null` otherwise); `reason` is the kind's fixed sentence. `generate-routes --validate` (validate-config's `routes` row) words its line from these fields and judges nothing. An older da-guard wrote them as `{version_labels, renames}` sentences: that is a `v1` document, named by its `schema` as an older da-guard to upgrade; the same shape in a document of a later version is broken output. `routing` is the tenant's `_routing` as the exporter module's routing resolver reads it (`receiver_type`, `receiver`, `group_by`, `group_wait`, `group_interval`, `repeat_interval`); the collector does not read `_routing` (the route generator does), so it is not in `values`; a `_routing` the resolver rejects stays in `unserved` as written, with no `routing`. `keys` ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §5) lists every key of the tenant's merged config and of `unserved` (spelt as there), plus each threshold key the tenant does not write whose root `defaults:` value the exporter refuses (canonical spelling, `reason` `root_default_refused` below): `exporter` (whether the exporter reads it — for a threshold key and `_custom_alerts`, whether it has a `/metrics` row, kept or dropped; always false for a `_` key the registry does not list, which the exporter reads in no layer ([#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)); any other registered `_` key as the registry declares, whether or not the resolver accepts its value, except that a `_state_<filter>` whose filter the root does not declare is false), `reason` (why not, only ever `disabled` (its value at `--at` switches it off; whether that changed what is served is judged only with `--disable-effects`), `no_row` (the resolver produced no row for this threshold key or `_custom_alerts` — a misspelt key and one the platform does not declare alike), `value_non_finite` / `value_unparsed` (the resolver met the key's value at `--at` and refused it — NaN or ±Inf, or a value it cannot read — so no row is served: not a switch-off, the alert the value was written for can never fire; [#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)), `root_default_refused` (a key the tenant does not write whose root `_defaults.yaml` `defaults:` value the exporter refuses, so there is no default row; `refused` says why, in the tenant values' own words: `non_finite` or `unparsed`, [#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)), `undeliverable` (a subtree key the exporter cannot deliver, as above), `shadowed` (a retired spelling the same tenant also writes canonically), `not_exporter_key` (a registered `_` key the exporter does not read), `state_filter_undeclared`, `dimension_undeclared` (a dimensional key of a base the platform declares, whose selector carries a label the root `_defaults.yaml` `dimensions:` does not declare for that base: declare it there (a `=~` matcher's label as `<label>_re`), or fix a misspelt label in the key; once declared the key can still have no row for another reason (its base switched off, a value not read), so run again; a misspelt base or a `_critical` tier stays `no_row`), `unregistered` (a `_` key the registry does not list: the exporter reads it in no layer, even when the root `defaults:` declares it, and a `disable` on it switches nothing off), `retired` (a retired key; `hint` names what replaced it) or `base_disabled` (a `<key>_critical` or dimensional `<key>{…}` key, a root `defaults:` dimensional default included, not served because the tenant switches its base `<key>` off at `--at`, [#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046))), `registered` (for a `_` key only: whether the registry lists it or a prefix of it) and `declared` (the registry's other readers → the layers they read it in; join with `da-guard effective`'s `key_sources` for the actual layer). Facts, not a verdict: the route generator judges its own keys. `{}` when none. With `--disable-effects`, every key that reads `disable` in some part of the day (registered `_` keys aside: their readers judge them) also has `disable`: the tree is resolved again without that `disable` (only in the parts of the day it reads `disable`), through the same collectors, at each of the tenant's own schedule cuts — `noop` when its `user_threshold` rows do not change at all, `effective` when they do. A base's `disable` switches its family (`<key>_critical`, `<key>{…}`) off with it, so no family row is served in a part of the day it switches off; should one be, da-guard exits with an internal error (exit 2), never a verdict ([#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)); a part of the day in which `/metrics` cannot be gathered either way (HTTP 500) is no evidence, and the other parts decide. It takes as many rounds as one tenant has `disable`s at most, whatever the number of tenants (each round holds only that round's tenants); the `disable` is taken out of the merged config, so where a lower layer writes `disable` too, it is compared with the platform default. Which rows are kept is decided by `Gather` over a private registry holding the same collectors the exporter's `/metrics` serves. A threshold key written as a schedule also has `dead_entries` ([#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)): the entries of the schedule served at no minute of the day, in the shape of `da-guard effective`'s `dead_entries`; absent when none. A threshold key also has `refused` ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)): `non_finite` (NaN, ±Inf) or `unparsed` (any other value it cannot read) when the resolver refused its value at `--at`, whether it then serves the platform default (a base key, `exporter` true) or nothing (`reason` `value_non_finite` / `value_unparsed`); written only when the resolver itself recorded the refusal, so a key the platform does not declare stays `no_row` whatever it holds. With `--schedules`, a segment whose value is null also carries `reason`: `disabled` (a `disable` written for that part of the day), `value_non_finite` or `value_unparsed` (the value there was refused), `base_disabled` (the base is switched off there, so its family is not served, [#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)); absent when there is nothing to serve. A reader tells a switch-off from a refused value (an alert that can no longer fire) from these, without re-reading the value. Exit codes: 0 ok; 2 caller error, the exporter rejects the whole tree (e.g. a tenant declared in two files, a tree with no config file at all, a `--config-dir` that does not exist), or `Gather` fails (e.g. two keys produce one series; the exporter's `/metrics` then answers 500 as a whole), with the reason — and the keys where they can be named — on stderr; 3 a file was skipped whole or could not be read — the JSON is still written and names it in `parse_failed` / `unreadable`; when all config files are unreadable (`_defaults.yaml` included, if there is one), or `--config-dir` itself cannot be read (`unreadable` then lists `.`: `walk_error` when it cannot be listed, `stat_error` when it cannot be stat'ed), it is 3 too, with `tenants` empty, not exit 2 ([#2627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2627)). Any string in the output that is not valid UTF-8 is exit 2 too (JSON cannot carry it), even where the exporter only drops that row and `/metrics` still answers 200. Exit 2 follows `Gather` over the same collectors production `/metrics` serves. Served means served to a UTF-8-negotiated scrape (the Prometheus 3 default); a scrape with legacy or underscores escaping may see labels such as `{a-b}` and `{a.b}` collide in the text output. `dropped` is keyed by the canonical spelling, `unserved` by the spelling as written. The `{…}` part of a dimensional key in `values`, `severities`, `unserved`, `dropped` and `schedules` is always the one the layer that supplied the value wrote, as in `da-guard effective`, so a reader can join the two documents by key ([#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)). A top-level `unread_keys` ([#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296)) lists keys the exporter's load does not read, each with `file`, `key` and `reason`; today there is one `reason`, `root_defaults_unwrapped`: when the root `_defaults.yaml` has no `defaults:` mapping, its top-level keys da-guard's finding of the same name reports (the same predicate as that finding; `/effective` shows them, `/metrics` does not serve them, and `effective`'s `not_served` names them too). No effect on the exit code; `[]` when none. A top-level `root_defaults_refused` ([#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)) lists the root `defaults:` thresholds whose value the exporter refuses (`_` keys not listed), each with `key`, `text` (the value as written) and `refused`, sorted by key: the tree's verdict, which `keys` also carries for a tenant that does not write the key. No effect on the exit code; `[]` when none, `null` when the exporter drops the root `_defaults.yaml` itself (no verdict, as in `effective`); a Python reader that meets output without it names the da-guard as older than the tool.

Per-segment thresholds ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115) (c)): with `--schedules`, each tenant also carries `schedules` (without it the field is absent and the rest of the output is unchanged), keyed by canonical name, covering every threshold key `/metrics` serves at some minute of the day (every threshold key of `values` included; `_custom_alerts` is not listed), plus the keys whose `expires:` the exporter honours (base keys only). Each key's `segments` cover UTC `00:00`–`24:00` in order with no gap; each segment has `from`, `to` (`"HH:MM"`, the last ending at `"24:00"`), `value` (written as in `values`; `null` when the key has no row in that segment, e.g. a `disable` window) and `severity` (always written when `value` is a number, an empty one included — `"70:"` gives `""`, as `severities` does; omitted when `value` is `null`); neighbouring segments with the same value and severity are merged. The segments are not inferred from the config as written: da-guard cuts the day at the minutes where any key's schedule may change, fixes the whole tree at each segment's time and resolves it at `--at` with the exporter's own resolver and `user_threshold` builder, then `Gather`s; the segment holding `--at` must match `values` exactly. `expires` (as written) and `expired` (the exporter's verdict at `--at`) appear only when the exporter honours the key's `expires:`; the segments already follow that verdict (when expired, the platform default all day) and do not follow an expiry after `--at`: with `expires` at 10:00 and `--at` at 03:00 the same day, every segment carries the value before expiry, and nothing turns into the platform default at 10:00. When `Gather` fails in a part of the day other than `--at`'s (e.g. two keys produce one series only inside a window; the exporter's `/metrics` then answers 500 as a whole and serves no key), the exit code is unaffected: every key of every tenant carries that part as `{"from","to","error"}`, `error` describing that `Gather` failure, with no `value` / `severity`; when `--at` falls inside that part, `--schedules` exits 2 as before (`values` and the other fields of the `--at` instant cannot be read), while `--schedules-only` writes the document with that part carrying `error`. With `--schedules` or `--schedules-only` the document also carries a top-level `ungathered` ([#3991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3991)): every part of the day in which `/metrics` cannot be gathered at all, in order, adjacent parts with the same `error` merged, each `{"from","to","error"}` with the same `error` text as every key's segment there; `[]` when there is none, and absent without either flag. A segment hangs only on a key its tenant serves, so a tenant serving no key in that part, or a tree that cannot be gathered all day (every tenant's `schedules` then `{}`), is read from here alone; with `--tenant`, over the requested tenants only. The keys of `values` / `severities` / `schedules` / `dropped` are in the canonical spelling; the document carries no alias table ([#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)). A reader holding a key in a #1231 retired spelling gets its canonical one from `da-guard key-spellings`, which applies the exporter's one rule (`CanonicalKeyFor`): a retired key's head (the part before `{`, or the whole key), exactly or once its trailing `_critical` is removed, becomes the canonical one, `_critical` and the `{…}` label part carried as written. A key that merely starts with a retired key (followed by other characters) is not converted.

**`effective`** ([#2564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2564); `da-tools guard effective` forwards to `da-guard effective`)

| Flag | Default | Description |
|---|---|---|
| `--config-dir <path>` | (required) | conf.d/ root |
| `--overlay <rel-path>=<file>` | (none) | Resolve the tree as if `<rel-path>` (relative to `--config-dir`) held `<file>`'s bytes; the tree on disk is not touched ([#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)). When `<rel-path>` is a file the scan lists, `<file>`'s bytes are read in its place; when nothing is there, a regular file holding them is taken as present, in its place in the scan's walk order — its parent must exist, be a real directory (not a symlink) and be listable by the scan. Each of these is exit 2 with nothing on stdout: a path that leaves the tree, is absolute or holds `..`; a name the scan does not read (hidden, or not `.yaml` / `.yml`); something at the path that is not a file the scan lists (a directory, a symlink to one, a special or unreadable file); a create whose parent does not qualify; a `<file>` that cannot be read; a value not of the form `<rel-path>=<file>`; a second `--overlay` (one per run). Bytes the exporter rejects are listed in `parse_failed` with exit 3, as a file on disk would be. `describe_tenant.py --what-if` simulates a draft with it |
| `--tenant <id>` | (every tenant) | Resolve only this tenant; repeatable. The tree is still walked whole and every platform file read; a tenant declared twice is still refused. The document also carries `tenants_requested` and `tenants_absent`, as `served-values --tenant` |

Prints, as JSON, the effective config of every tenant of the tree through the same code path as tenant-api's `/effective` (the same `pkg/config` resolver); the subcommand judges nothing itself. Python readers call it through `load_effective()` in `scripts/tools/_lib_tenant_values.py`. JSON output: `schema` (currently `da-guard.effective/v1`; a reader refuses any other value), `parse_failed` (files the exporter's load skips whole; `[]` when none), `unreadable` (files the exporter's load cannot stat or read and sub-directories it cannot list; the same list and shape as `served-values`' `unreadable`, `[]` when none, [#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)), `skipped` (files whose name does not start with `_` that declare no tenant, e.g. a flat file with no `tenants:`; on exit 0 it matches `served-values`' `skipped` (tested); when a file does not decode (exit 3) it can be empty where `served-values` still lists files, so it is not a complete list there; no effect on the exit code, `[]` when none, [#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)) `root_defaults_refused` (the root `defaults:` thresholds the exporter does not read, each `{key, text, refused}`: the same list from the same build as `served-values`'; `[]` when none), `root_defaults_reserved` (the registered `_` keys of the root `defaults:`, sorted; `[]` when none) — both `null` when the resolve stopped on a file it cannot decode, or the exporter drops the root `_defaults.yaml` itself (no verdict to give, not "none", [#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)) — `builtin_defaults` (the built-in table this binary was compiled with and what the exporter does with it in this tree, [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832): `digest` names the table, `keys` maps every key of it to `{value, state, root_value, tenants}` — `value` the platform's, `state` one of `builtin` (the root `defaults:` gives it no value, so the built-in layer gives `value`), `overridden` (the root gives the number in `root_value`, carried in this state only), `opted_out` (the root writes it `disable`, inherited by every tenant with the whole family off) or `withheld` (the root `_defaults.yaml` does not read, so the layer is withheld and there is no value), and `tenants`, on `builtin` only, the number of tenants of the tree `/metrics` serves the platform's value (writing nothing, `null`, or a value that cannot be read and falls back; the tenant value's default is read, not its time windows or `expires:`); `off` is every key the built-in layer declares valued off (the platform ships no value, [#4163](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4163)) → `{pack, state, root_value, configured}`, `state` one of `off` (the root gives it no value), `overridden`, `opted_out` or `withheld`, `configured` how many tenants serve it a threshold (its base, `_critical` or a dimensional key) at some part of the run's day or write `disable` for it themselves; written on exit 3 too; `null` when the resolve stopped on a file it cannot decode or `--config-dir` itself cannot be read; added without a schema bump, so a reader that needs it names a document without it as a da-guard older than itself), and `tenants`. Each tenant carries the fields of the `/effective` response (`effective_config`, `merged_hash`, `source_file`, `source_hash`, `defaults_chain`, `platform_overlay`, `profile_overlay`) plus two: `profile` (the profile the tenant is bound to; `null` with no `_profile`, or a name the root platform files do not define) and `key_sources` (for every top-level key of `effective_config`, where it came from: `layer` is `builtin` / `defaults` / `platform` / `profile` / `tenant`, `file` the file that wrote the value (`builtin` is the platform's default-armed value built into the readers and has no `file`, [ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §11), and the `defaults` layer adds `level`, the position in `defaults_chain`, 0 being the root). For a key whose mapping value is merged leaf by leaf across layers, the source is the highest layer that wrote any part of it; lower layers may have supplied other leaves. Every tenant also always carries `not_served` and `chain_parse_failed` ([#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296); the `/effective` response carries them only when non-empty), `dead_entries` ([#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502); the `/effective` response carries it only when non-empty): for each threshold key written as a schedule, the entries of it that are served at no minute of the day, key → `[{entry, window, value, reason}]`, `entry` being `default` or `overrides[<i>]` (0-based, in the order written), `window` and `value` as written (no `window` on the `default`), `reason` `default_covered` (the windows together cover the whole day) or `window_covered` (the windows written before it cover every minute of it); the key itself is served, so it is not in `not_served`; a window that does not parse is `not_served`'s `window_invalid`, not listed here; a key none of whose value is served (`not_served` `undeliverable`, `unconsumed`, …) has no dead entry and is not listed either; `{}` when none. ⚠️ The `maintenance_recurring` field is gone ([#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)): the exporter evaluates recurring maintenance windows itself and no tool reads it any more. `effective_config` is the verbatim view of what was written and keeps every value as written — a threshold YAML would type as another number than its text (`017`, `0x1F`, `0o17`, `.nan`, `true` …) is shown as that text, which is what the exporter reads ([#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)); a value `/metrics` does not serve from these sources is named key by key in `not_served` — the defaults chain, a root `_defaults.yaml` without its `defaults:` wrapper, a value in a platform `tenants:` entry, a profile or the tenant file that does not parse, and a key a profile writes but may not fill in. ⚠️ An expired (`expires:`) override is **not** named today, so an empty `not_served` does not mean `/metrics` serves what `effective_config` shows (keyed as `effective_config` spells the key, except `profile_not_filled`, keyed by the canonical name; each value is `reason` and `file`, the file of the value `effective_config` shows — with two exceptions: a `_` key a subdirectory `_defaults.yaml` writes, where the key is not in `effective_config` and `file` is that subdirectory file, see [the table in the inheritance and merge specification §4](design/conf-d-inheritance.en.md#4-a-threshold-written-as-null-is-the-same-as-not-writing-it-at-that-level); and `profile_not_filled`, where the key is not in `effective_config` and `file` is the profile file that writes the value). `reason` is a closed set, always taken from the exporter's own verdict while loading and resolving — never inferred by comparing the two outputs: `parse_failed` (the exporter drops the file whole), `root_defaults_unwrapped` (the root `_defaults.yaml` has no `defaults:` wrapper, so that top-level key is not read), `value_rejected` (a subtree `_defaults.yaml` value is not threshold-shaped; the exporter uses a shallower level's value or serves none; or a subdirectory writes a `_` key the registry lists and `effective_config` does not show it — the exception above), `value_unparsed` (the exporter cannot parse the tenant side's value and serves the platform default instead; not marked when the value shown is that root default), `value_unparsed_dropped` (the value of a `_critical`, dimensional or `optional_overrides`-declared key does not parse, so that row is not served), `window_invalid` (a schedule override's `window:` is not accepted: not a UTC `HH:MM-HH:MM`, an hour or minute out of range, missing, or starting where it ends, so that window never applies, [#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065); a value that also does not parse is named `value_unparsed` / `value_unparsed_dropped` instead), `undeliverable` (inherited from a subtree, not declared at the root, [#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976)), `root_null_undeclared` (the root writes it as null, [#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518)), `root_default_refused` (the root `defaults:` value is one the exporter does not read as a number; no default row is served, [#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)), `root_defaults_reserved` (a registered `_` key in the root `defaults:`: the exporter reads the root `defaults:` for thresholds only, so the value reaches no tenant, [#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)), `spelling_duplicate` (the winning layer's mapping also writes the threshold under another spelling; the key is the other spelling as written and is not in `effective_config`, [#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)), `unregistered` (a `_` key the registry does not list, which `/metrics` serves in no layer, [#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)), `unconsumed` (no row on the output plane reads the threshold key: a tenant file, a platform `tenants:` entry or a profile writes a key the root declares neither under `defaults:` nor under `optional_overrides:`, or a `_critical` whose base the root `defaults:` holds no value for; not marked when written `disable` in every window, nor for a dimensional key, which is served whether the root declares it or not; a key the root writes as null is marked `root_null_undeclared`. Named in `not_served` only, not a `value_not_served` reason: how severe a key nobody reads is, is ADR-205's shared verdict, [#3378](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3378)), `profile_not_filled` (the tenant's profile writes a key the root declares only under `optional_overrides:`, with no value under `defaults:`; the exporter does not let a profile fill it in ([#1189](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1189), with a WARN line at load), no layer applies the value, so the key is not in `effective_config`; not marked when the tenant side — the tenant file or a platform `tenants:` entry — writes the key itself. Like `unconsumed`, named in `not_served` only and not a `value_not_served` reason: its severity is ADR-205's shared verdict. The key is the canonical name (the one the WARN line at load names), not the profile's spelling: a profile writing `mysql_cpu` is named `mysql_threads_running`, and a dimensional key is named in its canonical label form, so the as-written and #1231 spelling rules below do not apply to this reason. Not marked when a subdirectory `_defaults.yaml` gives the key a value: `effective_config` shows and `/metrics` serves the chain's value, and the profile's value is discarded with only the exporter's WARN at load to show for it, [#3395](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3395)), `base_disabled` (a `<key>_critical` or dimensional `<key>{…}` key of the tenant's, not served in a part of the day in which its base `<key>` is switched off — a `disable` from any layer; its value is readable, and one refused in any part of the day is `value_unparsed_dropped` / `window_invalid` instead. Not a `value_not_served` reason: not serving it is what the `disable` asks, [#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)). A dimensional key is one threshold whatever its label order, quoting or spacing: the exporter rewrites every layer's keys to the canonical spelling before the merge, while `effective_config`, `key_sources`, `not_served` and both overlays' keys spell each key as the layer that supplied its value wrote it (except `profile_not_filled`, [#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)). The unparsed verdicts do not depend on the time of day: a value that fails to parse in any part of the day is marked. A #1231 retired spelling is not `not_served` (`profile_not_filled` names the canonical one; `/metrics` serves it under the canonical name; map the two with `da-guard key-spellings`). `chain_parse_failed` lists the files on this tenant's `defaults_chain` whose syntax is broken, which the exporter does not read at all: the resolve reads such a file as empty (`merged_hash` is computed over the chain without it) and the tenant is still written — the file no longer stops the whole resolve; it is in `parse_failed` too (exit 3). A A threshold's `.inf` / `.nan` is written as its text; a YAML `.inf` / `.nan` elsewhere (a `_` key, say) is written as the string `"Infinity"` / `"NaN"`, as `/effective` does. Exit codes: 0 ok; 2 caller error, the resolver rejects the whole tree (e.g. a tenant declared in two files, or no `.yaml` file in the tree), or a string in the output is not valid UTF-8, with the reason on stderr; 3 a file does not decode or cannot be read (a `--config-dir` that cannot be read too, listed as `.` with `walk_error` (cannot be listed) or `stat_error` (cannot be stat'ed), [#2627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2627)) — the JSON is still written and names it in `parse_failed` / `unreadable` (a file the exporter reads but the resolve's merge cannot decode — a tenant file, or a root `_defaults.yaml` with a bad tag on a top-level key the exporter skips — still stops the resolve: `tenants` is empty, `parse_failed` lists that file only and `unreadable` is still filled). The tenants of an unreadable tenant file are absent from `tenants`; the values of an unreadable `_defaults.yaml` are absent from every tenant's `effective_config`. `parse_failed` is the same verdict as `served-values`' (the exporter's load): for example, when the exporter drops a root `_defaults.yaml` whole for a value of the wrong type, `/effective` still reads its values, while this subcommand lists it in `parse_failed` and exits 3, and the keys that file supplies are marked `parse_failed` in `not_served`.

**Examples**

```bash
# Validate the whole conf.d/ tree against a required-fields list
da-tools guard defaults-impact --config-dir conf.d/ --required-fields cpu,memory

# CI hook: limit to the changed _defaults.yaml's directory, relative to --config-dir (ceiling read from the root _defaults.yaml)
da-tools guard defaults-impact --config-dir conf.d/ \
    --scope db/

# JSON output for downstream PR comment poster
da-tools guard defaults-impact --config-dir conf.d/ \
    --format json --output guard-report.json

# What /metrics serves per tenant, at a given instant
da-tools guard served-values --config-dir conf.d/ --at 2026-07-01T03:00:00Z

# Each tenant's effective config on /effective, with profile binding and per-key sources
da-tools guard effective --config-dir conf.d/
```

**Scope simplification**: `da-guard` ships a *current-working-tree* validator (reads conf.d/ from disk as-is). Equivalent to a "delta-aware" model in CI / pre-commit flows because by the time the tool runs, the proposed change is already on disk. Speculative simulation is out of scope (handled per-tenant by the `/simulate` endpoint). The full design rationale and three-layer check explainer live in `components/threshold-exporter/README.md` (outside the MkDocs site — open from GitHub).

---

### Cutover — Shadow Monitoring, then the cutover

#### validate

Shadow Monitoring validation: compares the alert sets of the legacy rules and the migrated rules (the rules `migrate-rule` keeps as they were, each selector pinned to the tenant), and detects convergence.

**Purpose**: confirm through the shadow period that the migrated rules behave as the legacy ones; decide when it is safe to cut over (`cutover` reads the readiness it writes).

**Syntax**

```bash
da-tools validate --mapping <file> [options]
```

**Required Arguments**

`--mapping <file>`: the migration mapping `migrate-rule` writes, `.migration/mapping/<tenant>.yaml`. It looks like this:

```yaml
tenant: tenant-x
rules_file: .migration/migrated/tenant-x/rules.yml
rules:
- group: mysql
  alert: MySQLTooManyConnections
  selectors:
  - legacy: mysql_global_status_threads_connected
    pinned: mysql_global_status_threads_connected{tenant="tenant-x"}
- group: migrated-expiry
  alert: MigratedRulesExpiring
  added: true
  selectors: []
```

⛔ The numeric comparison (`--old` / `--new`, `prefix-mapping.yaml`, `--tolerance`) is removed ([#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)). A prefix-mapping is exit code `2`, one stderr line saying to regenerate the mapping with the current `migrate-rule`. Every place of the mapping that is not what `migrate-rule` writes (a field's type, a `tenant` that is not a valid tenant id, an alert both compared and `added`, `added` on an alert other than `MigratedRulesExpiring`; an alert two groups define is compared once) is named, exit code `2`, nothing compared; a mapping with no alert that has a legacy twin is `2` too.

**What each round does**

1. **Rules**: the legacy side must load an alerting rule of that name without `da_migrated`, the migrated side the tenant's migrated rule (`/api/v1/rules`). Not loaded on either side, or loaded in a group evaluated less often than `--interval` (the window may hold no evaluation): exit code `2`; loaded but failing to evaluate (a non-empty `lastError`: it writes no ALERTS) → unverifiable.
2. **Count precheck**: each selector pair of the mapping is counted, `legacy` on the legacy side and `pinned` on the migrated side. Series on the legacy side and none pinned → the pin selects nothing (the tenant assumption is wrong, or `job=` / `instance=` differ from the platform's scrape config): exit code `2`, named. None on either side → unverifiable.
3. **Alert sets**: both sides are asked `max_over_time(ALERTS{…}[<interval>])` — the series that fired during this round's window — firing and pending compared apart. The key is (tenant, `da_cluster`, alertname, state) plus the series' other labels, without `tenant`, `da_migrated` and `alertstate`. The tenant: on the migrated side the static `tenant` the rule writes; on the legacy side the alert's `tenant`, else its `namespace`, else unverifiable. A legacy alert of another tenant is what the pin narrows away by design: listed as `other_tenant`, not a mismatch. Alerts marked `added: true` are not compared.

What is unverifiable never passes (exit code `1`, the readiness not ready); cutting over then takes `cutover --force`. A window is used, not an instant value, because two Prometheus servers evaluating out of phase make instant values report false mismatches; the cost is that a difference shorter than a round is not seen. Known limit: the legacy side is queried by alertname, so another legacy rule of the same name that was not migrated stays a mismatch.

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--mapping <FILE>` | The migration mapping (above) | (required) |
| `--prometheus <URL>` | Prometheus Query API URL of the migrated rules. Without the flag, the tool reads `$PROMETHEUS_URL` (and checks it) when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--legacy-prometheus <URL>` | The Prometheus of the legacy rules (when they still run on the customer's original Prometheus) | the same as `--prometheus` |
| `--watch` | Continuous monitoring mode (compare every N seconds) | false |
| `--interval <SEC>` | The interval of a round, and the alert sampling window (seconds, > 0, fractions allowed; `0`, a negative number, `nan` or `inf` is `2`) | `60` |
| `--rounds <N>` | Number of monitoring rounds (≥ 1) | `10` |
| `--auto-detect-convergence` | Write the readiness JSON and stop after `--stability-window` clean rounds in a row | false |
| `-o, --output-dir <DIR>` | Output directory; `validation-report.csv` (and, in watch mode, `cutover-readiness.json`) is written here. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | `validation_output` |
| `--stability-window <N>` | Clean rounds in a row required for convergence (≥ 1): every rule loaded, the precheck clean, no mismatch, nothing unverifiable, every query answered | `5` |
| `--convergence-output <FILE>` | Write path of the readiness JSON (`--watch --auto-detect-convergence`). `-`, an empty value, and a file this run's stdout is already writing (e.g. `/dev/stdout`) are exit code `2` (stdout holds the progress and summary; for a file named `-`, pass `./-`); mode `0600`, set only on a regular file the caller owns ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | `cutover-readiness.json` under `-o/--output-dir` |

**Output**

`<output-dir>/validation-report.csv`, with the fixed columns `Kind,Rule,Tenant,State,Labels,Legacy,Migrated,Status,Timestamp` (`shadow-verify --report-csv` reads it by the same definition, [#3662](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3662)). `Kind` is `rule` (the rule check; only a problem is listed), `selector` (the precheck; `Legacy` / `Migrated` are the two sides' series counts) or `alert` (one alert series; `Legacy` / `Migrated` are 1 / 0); `Status` is one of `match`, `mismatch`, `other_tenant`, `unverifiable`, `ok`, `pin_selects_nothing`, `rule_not_loaded`, `window_too_short`. A query not answered leaves an `unverifiable` row too (`Labels` starting with 查詢失敗, "query failed"), so the report read alone never takes a round missing an answer for a clean one. For a row that carries `da_cluster`, `Tenant` is `<tenant> (da_cluster=<cluster>)` (`\`, `(`, `)` and line ends in the cluster's name escaped with `\`). `Timestamp` is UTC; the summary is also printed to stdout. There is no single-file output flag; `--output` is not an abbreviation of `--output-dir` but an unrecognised argument (exit `2`, [#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)).

With `--watch --auto-detect-convergence`, `cutover-readiness.json` is additionally written into the same directory for `cutover` (`--convergence-output <FILE>` overrides the path), with the fields `ready`, `timestamp`, `tenant`, `round_count`, `stability_window`, `clean_rounds`, `last_round`, `recommendation`; `cutover` takes the readiness of its own tenant only. Single-shot mode (no `--watch`) never writes this file.

**Examples**

```bash
da-tools validate --mapping migration_output/.migration/mapping/tenant-x.yaml
da-tools validate --mapping migration_output/.migration/mapping/tenant-x.yaml --prometheus http://edge:9090 --legacy-prometheus http://legacy:9090
da-tools validate --mapping migration_output/.migration/mapping/tenant-x.yaml --watch --interval 60 --rounds 1440 --auto-detect-convergence -o ./validation_output
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | The round is clean (every rule loaded, the precheck clean, the alert sets equal); with `--watch --auto-detect-convergence`, converged |
| `1` | A mismatch, or something unverifiable; with `--watch --auto-detect-convergence`, not converged after `--rounds` (even when the last round happens to be clean) |
| `2` | Caller error: bad arguments; a `--mapping` that cannot be read, is a prefix-mapping, or is not what `migrate-rule` writes; a Prometheus connection or query failure, or a malformed answer; a rule not loaded, a group evaluated less often than the window, a pin that selects nothing (setup problems no waiting clears; `--watch` stops at once); or an output path given to `-o/--output-dir` / `--convergence-output` that cannot be written (#1641). A `--mapping` that does not exist, is not a regular file, cannot be opened, or whose content is not UTF-8, not valid YAML or not a mapping at the top is one stderr line naming the flag and the path ([#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)) |

⚠️ The v2.9.0 image still has the numeric-comparison validate, without this behaviour or these exit codes. <!-- image-caveat: v2.9.0 -->

---

#### backtest

Execute historical backtest of PR threshold changes.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)); both trees (`--config-dir` and `--baseline`). This path still writes `-o` and `--markdown-output`: a not-run report with `status` `caller_error`, `reason` `conf_d_not_servable`, and `refused_paths` listing the named paths (the same document on stdout under `--json`; the markdown says why and lists each path). This path's `reason` used to be `served_values_unavailable`.

`--config-dir` and `--baseline` are each judged once ([#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)): one that is no usable directory (not there, not a directory, not reachable, not listable), holds no config file, or changed after it was judged is exit `2`, one stderr line naming the flag and the path. `-o` and `--markdown-output` still get the not-run report, its `reason` `dir_not_found` / `dir_not_accessible`, `input_empty` and `input_changed` respectively. ⚠️ Breaking: the `reason` of these used to be `served_values_unavailable`, and the message da-guard's own words with no flag named.

**Purpose**: Validate threshold adjustment impacts; estimate expected alert changes from PR.

**Syntax**

```bash
da-tools backtest [--config-dir <dir> --baseline <dir> | --tenant <id> --metric <key> [--old-value <v>] [--new-value <v>]] [options]
```

**Required Parameters**

Choose one mode:

1. **Directory Comparison Mode**: `--config-dir <dir> --baseline <dir>`
   (Compare two config versions)
   Both trees are read by the exporter (`da-guard served-values`, da-guard required; #2119), and the values `/metrics` actually serves are compared per tenant and per `/metrics` series (its name and full label set), not per threshold key ([#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)): a change in the platform file, a `_defaults.yaml`, a profile or a sub-directory counts; tenants come from each file's `tenants:`, and a file without `tenants:` serves nothing, so editing it is no change. A series or tenant served on one side only (switched off, added, removed, moved to another severity) has no value on the other. Values are compared over the whole UTC day: each old/new pair a series takes is one row; one that does not hold all day carries `window`, the list of every part of the day it holds in (UTC `HH:MM-HH:MM`). The Prometheus backtest is not restricted to those windows: it always covers the whole `--lookback`. The severity is a label of the series and decides which alert compares a row ([#3060](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3060)): the same value moved to another severity (`70` → `70:critical`) is two rows — the warning series is no longer served (`70` → no value: that alert is silenced) and the critical one starts being served (no value → `70`: newly enabled). The same series served by another key (e.g. `90:critical` rewritten as `disable` plus `<base>_critical: "90"`) is no change. A row's `metric` is the key of the alert comparing it (`<metric_key>_critical` for a critical row; a dimensioned row adds its dimensions, e.g. `mysql_connection_usage_percent_critical{db="a"}`, `--tenant` too), and `keys` lists the threshold keys serving it on either side in the parts of the day the row holds in; when `keys` is not just `metric` itself, the text and Markdown reports add `(served by: ...)` to the row. The severity suffix may only be `warning` or `critical`, in any letter case (`70:Critical` is critical); any other suffix (`70:high`, the empty `70:`) makes the whole value unreadable, and the exporter serves the platform default with severity warning ([#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071)): `70` → `70:high` is a value change from 70 to the default, and two unreadable values (`70:high` → `60:high`) are no change. `--tenant` does not backtest such a value the exporter cannot read (`value '...': this backtest cannot read it the way the exporter does`). Which alert compares a row is read from the row's `/metrics` series ([#2750](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2750)), not from a key's name: a row with severity critical (a `<base>_critical` whose `<base>` is declared in the root `defaults:` — even when the tenant switches `<base>` itself off with `disable` — and a key a window overrides to `N:critical`) is compared by the `<metric_key>_critical` alert, a row with severity warning by the `<metric_key>` alert; a row of any other severity (the rules select `severity="warning"` / `"critical"` only; an exporter since #3071 serves no such row, and one appears only when `DA_GUARD_BINARY` names an older da-guard, which served `60:high` as written, as `severity="high"`) is compared by no alert and is not backtested (`severity '...' is selected by no threshold rule`) — and a `<base>_critical` whose `<base>` the root `defaults:` does not declare is served as a warning row of metric `<x>_critical`, which no alert selects, so it is not backtested; a retired alias's twin (`legacy_twin: true`) is not a series of its own, since data under the retired name is not this threshold's data. A row whose alert key has no observed-map entry and is not KNOWN_DEFERRED (e.g. mongodb's critical row: it has no `_critical` alert) is compared by no shipped alert, and is listed but not backtested. The alert's threshold is the `max by(tenant)` of every row of one metric and severity, dimensioned rows included: when the tenant also serves (in either tree, at any time of the day) a dimensioned row of the same metric and severity, the changed base value is not what the alert compares, and the change is not backtested (`dimensioned rows share this alert's threshold (max by tenant)`). Dimensioned keys (a series with `dimensions` / `dimensions_regex` in served-values, e.g. `metric{db="a"}`) are listed but not queried in Prometheus, marked `not_backtested` (`backtest: skipped: dimensioned key`). The text and Markdown reports say how many were not backtested, and why. Custom-alert recipes (`_custom_alerts`) are not part of this backtest: each tree's custom-alert rows per tenant as the exporter serves them are read with `da-guard served-values` (`_custom_alerts`; `_platform.yaml` and files in sub-directories included; a recipe's shape, window, `for:`, name, mode, severity and value are all in its rows), together with the number of rows the recipes ask for before `max_metrics_per_tenant` cuts them (`custom_alert_rows`) and a non-empty `_custom_alerts` list the exporter refuses whole (`unserved`; an empty list counts as none written), and the tenants where they differ (a recipe added, changed or removed, or a change to a list refused whole) are listed in a `NOTE:` on stderr and in the Markdown recipe block; a tenant only moved to another file with the same recipes is not ([#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)). Three cases are not named. First, an entry the exporter refuses while it serves the rest of the list (an unknown recipe, or one with the shape and severity of an earlier entry): neither side serves it and `unserved` does not hold it; da-guard prints only a `custom alert "…" rejected` line on stderr (relayed line by line to the tool's stderr), its JSON has no field to compare, and the tool does not parse stderr. Second, a top-level `_custom_alerts` in a `_defaults.yaml` (root or sub-directory): the custom-alert compiler reads it and every tenant below it inherits it, the exporter does not serve it, and `served-values` does not hold it. Third, a changed value inside a recipe that `max_metrics_per_tenant` cuts: `custom_alert_rows` counts the rows before the cut but does not show the ones cut (adding or removing a cut recipe changes the count and is still named). For these three see `config-diff` (top-level keys of `_`-prefixed files compared key by key) and the `custom_alert_*` rows of `da-guard check`.

2. **Single-change Mode**: `--tenant <id> --metric <key> [--old-value <v>] [--new-value <v>]`
   (Reads no config file; backtests the one change given on the command line, each value read by the exporter — `da-guard served-values` over the shipped platform defaults, da-guard required, [#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140))
   `--tenant` requires `--metric` and at least one of `--old-value` / `--new-value`, otherwise exit 2; the tenant id must be a valid DNS-1123 label. How values are read: see "What the backtest queries" below. `--tenant` and `--config-dir` are mutually exclusive: giving both is refused by argument parsing (exit code 2).

**What the backtest queries** ([#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017), [#3002](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3002))

- One Prometheus query per change: the recording rule the key's alert compares against the threshold (`observed_series` in [`metric_observed_map.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/ops/metric_observed_map.yaml)), with `{tenant="<tenant>"}`. Breaches are counted the way the alert compares: a `>` alert counts points above the threshold, a `<` alert (a lower bound, e.g. `db2_bufferpool_hit_ratio`, `kafka_broker_count`) counts points below it. It used to count every breach as `>` and try three guessed names in turn — `<key>`, `tenant:<key>:max`, `<key>{namespace=...}` — none of which is what the alert compares for nearly half of the keys.
- `--tenant` gives the key and values as written: a retired spelling is put in the canonical one by the exporter's rule (`da-guard key-spellings`) first (e.g. `mysql_cpu` → `mysql_threads_running`). A key containing `{` is not backtested (`dimensioned key`). Values are read by the exporter ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140): the tool writes a tree with only this tenant and this key, rooted at the shipped platform defaults — the threshold registry's `defaults` tier and its `optional_overrides:` tier, a key the registry does not know declared without a default — runs `da-guard served-values`, and reads the value, severity and `keys[]` `reason` / `refused` it gives, with no judgement of its own in Python): the number before the last `:`, the severity after it (`70:critical`; none means warning), and a `<base>_critical` key's whole value is the number. The edit becomes `/metrics` rows by the rule directory comparison applies ([#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)): each side is the row of its severity (a critical row is compared by the `<key>_critical` alert), so `70` → `95:critical` is two rows (the warning row `70` → no value, the critical row no value → `95`), and `70` → `70` is no change; a row's `metric` is its alert key, its values the numbers alone, and `keys` the key given. A row no shipped alert compares (its alert key has no observed-map entry and is not KNOWN_DEFERRED, e.g. mongodb has no `_critical` alert) is listed but not backtested, so mongodb's `70` → `70:critical` is the warning alert silenced (MEDIUM) plus a critical row not backtested. A value the exporter cannot read (served-values' `refused: unparsed`, e.g. `7O`, `70:high`, `disable:critical`) is one row as written, not backtested. The exporter's is the only reading of the number ([#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267), [#3457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3457)), and the tool has no spelling table of its own: a decimal spelling such as `1e3` or `+.5` is backtested at the number the exporter serves, and one the exporter refuses (`1_000`, `0x1p4`, `0x10`, a number whose mantissa has more than 20 digits) is not backtested (UNKNOWN, exit 0). A non-finite number (`NaN`, `Inf`, `-Inf`, `infinity`, with or without `:critical`) is refused by the exporter ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)), and is read here as what the exporter serves instead: for a base key the shipped platform default (at severity warning; a deployment whose root `_defaults.yaml` writes another value shows only when two trees are compared with `--config-dir`), for a `<key>_critical`, dimensional or `optional_overrides:` key no row — which is not a switch-off: a new side with no row because its value is refused is judged `HIGH` (message `Value refused by the exporter (non_finite): no row is served — all alerts silenced`, exit 1), while `disable` is the "Metric disabled" `MEDIUM`; a key the registry does not know is one row as written, not backtested. A `NOTE:` line on stderr says what was used. Directory comparison follows the same rule: a row gone from the PR tree while a key serving it is refused there as non-finite in those parts of the day (served-values' `--schedules` segment `reason: value_non_finite`, or `keys[].reason` when it is served in no part of the day) is `HIGH`; a value refused as unreadable (`value_unparsed`, unquoted `.nan` / `.inf` included, which the exporter reads as a string) and `disable` stay `MEDIUM`. ⚠️ **Behaviour change**: such a value used to be backtested as NaN / ±Inf (NaN never breaches, often HIGH, exit 1); a base key is now judged at the default, so with the same data the exit code can go from 1 to 0; `--tenant` now needs da-guard (exit 2, `served_values_unavailable`, when it is not found).
- These changes are `not_backtested` (risk `UNKNOWN`, no effect on the exit code, Prometheus not queried), with `backtest: skipped: <reason>` and message `Not backtested: <reason>`: the observed-map has no entry for the key (no shipped alert compares it; KNOWN_DEFERRED keys such as `container_cpu`, whose alerts compare a version-aware recording rule the observed-map does not record, get their own reason); the entry cannot be replayed (needs review, a composite alert with no single series, an unresolved direction, not a per-tenant series); a tenant id holding a character a PromQL selector cannot take as written (`"`, `\`, a control character, or bytes that are not UTF-8 — in directory comparison the tenant is the exporter's `tenants:` key, which the exporter does not hold to the tenant id rule; it used to build invalid PromQL and end as `query_error`, exit code 2).
- ⚠️ Known approximation: what is replayed is the alert's comparison operand, not the alert — `for:`, maintenance filters and the other conditions of a composite AND alert are not modeled, so the count is "points at which the comparison holds", not how many times the alert would actually fire. `--tenant` sees only the one key it is given: not whether the same series is also served by another key, not whether the tenant serves dimensioned rows of the same metric (the threshold's `max by(tenant)` is not modeled), and not whether `<base>` is declared in the root `defaults:`.

**`--git-diff` was removed ([#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111))**

`--git-diff` used to take `HEAD~1`'s `conf.d/` out itself and compare it; now the caller checks the PR's base out and compares the two trees in directory comparison mode. A call that still passes `--git-diff` ends with exit code 2 (under `--json` the envelope's `reason` is `git_diff_removed`), and the message names the commands to use instead.

```bash
# Old (removed)
python3 scripts/tools/ops/backtest_threshold.py --git-diff --prometheus <url>

# Local: check the previous commit out at another path, then compare the two conf.d/
git worktree add /tmp/backtest-base HEAD~1
python3 scripts/tools/ops/backtest_threshold.py --config-dir conf.d \
  --baseline /tmp/backtest-base/<repo-path>/conf.d --prometheus <url>
git worktree remove /tmp/backtest-base   # if the directory was deleted directly: git worktree prune

# CI (GitHub Actions): check the PR base out into its own path
#   - uses: actions/checkout@v7
#     with:
#       ref: ${{ github.event.pull_request.base.sha }}
#       path: .backtest-base
#       persist-credentials: false
python3 scripts/tools/ops/backtest_threshold.py --config-dir conf.d \
  --baseline "$GITHUB_WORKSPACE/.backtest-base/<repo-path>/conf.d" --prometheus <url>
```

`<repo-path>` is the path from the repository root to the directory holding `conf.d/` (`.` under the customer layout, where `conf.d/` is at the repository root). The base tree must hold at least one config file the exporter reads (`.yaml` / `.yml`, not hidden); otherwise the exit code is 2 (`input_empty`, naming `--baseline`). A PR that adds the first `conf.d/` has no base to compare against: this repo's `backtest.yaml` checks whether the base checkout has a `conf.d/` and, when it has none, skips the backtest and says so in the PR comment.

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <DIR>` | Directory Comparison mode: the config directory after the change (with `--baseline`) | (none) |
| `--baseline <DIR>` | Directory Comparison mode: the config directory before the change (with `--config-dir`) | (none) |
| `--tenant <ID>` | Single-change mode: the tenant id (requires `--metric` and at least one of `--old-value` / `--new-value`) | (none) |
| `--metric <KEY>` | Single-change mode: the threshold key (with `--tenant`) | (none) |
| `--old-value <VALUE>` | Single-change mode: the old threshold value, read the way conf.d is (e.g. `70`, `70:critical`; with `--tenant`) | (none) |
| `--new-value <VALUE>` | Single-change mode: the new threshold value (with `--tenant`) | (none) |
| `--prometheus <URL>` | Prometheus Query API URL. When the flag is not given, the tool reads (and checks) `$PROMETHEUS_URL` only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--lookback <DURATION>` | Historical lookback window, `<number><d\|h\|m>` (e.g. `7d` / `24h`). A value that does not match that shape (including a bare `7` or the empty string) ⇒ exit code 2 listing the accepted shape (#1625; it used to be silently treated as `7d`) | `7d` |
| `-o, --output <FILE>` | Also write the JSON report to a file, the same document `--json` would print on this run (when it is written: see Output below); the text report still goes to stdout. `-`, an empty value and the file this run's stdout already writes (e.g. `/dev/stdout`) are exit 2 (stdout already carries the report; for a file named `-`, pass `./-`); mode `0600`, set only on a regular file the caller owns ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | (none) |
| `--json` | Print only JSON on stdout, no text report | false |
| `--markdown-output <FILE>` | Also write the Markdown report to a file (for PR comments). `-`, an empty value and the file this run's stdout already writes (e.g. `/dev/stdout`) are exit 2 (stdout already carries the report; for a file named `-`, pass `./-`); mode `0600`, set only on a regular file the caller owns ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | (none) |
| `--skip-if-unavailable` | Only "Prometheus unreachable" becomes exit 0; every other caller error (see the exit-code table below) still exits 2 | false |

**Output**

Comparison report showing impact of threshold changes on historical data (potential alerts increased/decreased).

**JSON fields `impact_pct` / `impact_kind`** ([#3159](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3159)): every `analyzed` result carries both (`not_backtested` / `no_data` / `query_error` carry neither). `impact_pct` is the change in firing points under the new threshold relative to the old threshold's, in percent, always a float (rounded to one decimal place); it is `null` when there is nothing to be relative to — the old threshold never fired, or the old side has no threshold. `impact_kind` says which case the row is:

| `impact_kind` | Old / new side | `impact_pct` |
|------|------|------|
| `relative` | Both sides have a threshold, and the old one fires | The percentage; `-100.0` when the new one no longer fires |
| `no_firing` | Both sides have a threshold, and neither fires | `null` |
| `starts_firing` | Both sides have a threshold, and only the new one fires | `null` |
| `newly_enabled` | The old side has no threshold (no value → value) | `null` |
| `disabled` | The new side has no threshold (`disable`, or a value the exporter refuses) | `-100.0` when the old threshold fires, else `null` |

⚠️ **Breaking**: a newly enabled row that fires used to carry a bare `Infinity` (not valid JSON: a strict parser refuses the whole document), a row that starts firing the string `"Inf"`, and every other row `0` / `0.0` / `-100.0` — three types in one field, with `-100` meaning both "disabled" and "no longer fires". There was no `impact_kind`. `-o` and `--json` are written by the same encoder, byte for byte the same.

The firing percentage is over every sample in the lookback, NaN included: the alert is silent at a NaN step, so the percentage is the share of the whole lookback. Every `analyzed` / `no_data` result carries `query`, the exact PromQL sent; the text report prints `query: ...` under the message, and the Markdown table has a `Query` column (`—` for a `not_backtested` change, which sends none).

**Several clusters: each is replayed on its own, and the change is its worst cluster** ([#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200), [ADR-401](adr/401-multi-cluster-deployment.en.md)): the rule packs record `tenant:*` per (tenant, `da_cluster`) and the alert fires per cluster. On a Prometheus that holds one tenant's data from several clusters, `<series>{tenant="…"}` answers one row per cluster; each row is replayed on its own and the samples of different rows are never added up:

- The result gains a `clusters` array, one entry per cluster (sorted by cluster name): `da_cluster`, `status`, and for an `analyzed` one `risk`, `data_points`, `old_breach_count`, `new_breach_count`, `impact_pct`, `impact_kind`, `message`; a cluster whose samples are all NaN is `status: no_data`, `risk: UNKNOWN`, with `message` only. A row with no `da_cluster` label (or an empty one) is a group of its own, its `da_cluster` the empty string, shown as `no da_cluster`.
- The result's own `risk`, `data_points`, `old_breach_count`, `new_breach_count`, `impact_pct` and `impact_kind` are those of **one cluster** — the worst, named in `worst_cluster`, and the `message` ends with `[da_cluster="…", the worst of N clusters]`. So `data_points` and the firing counts are time steps of one series, not a sum over clusters. Worst means: the highest risk (HIGH > MEDIUM > LOW); between equal risks the largest difference between the old and the new firing count **as a share of that cluster's own steps** (a share, so a longer series does not win by length); then the first by name. The exit code and `risk_summary` follow that top-level risk. When no cluster has usable data the result is `no_data`, still with `clusters`.
- The text report prints one line per cluster under the change (`da_cluster="west": HIGH (0 -> 15 of 100 points fire)`); the Markdown appends `per cluster: …` to the Impact cell. A cluster's name is a label value from Prometheus: every Markdown text that carries one (the message itself and the per-cluster part) is escaped — control characters and line breaks become `?`, and `|`, a backtick, `<`, `>`, `*`, `_`, `[`, `]`, `~`, `&`, `#`, `\` get a backslash, so the raw Markdown reads `da\_cluster="west"` and renders as the original text.
- With exactly one row (with or without a `da_cluster` label) there is no `clusters` and no `worst_cluster`, and the text, Markdown, JSON and exit code are what they were. A row with no float sample (native histogram only) is not a row, and is skipped as before.

**More than one row for the same cluster**: with two or more rows of the same `da_cluster` (or all without the label), what matters is their time ranges (each row's first to last sample):

- **Not overlapping = one series, one part after the other**: a label changed once inside the lookback (the pod evaluating the rule was replaced, say — `prometheus=old-pod`, then `new-pod`), and the new row starts after the old one ends. The tool joins them in time order and replays the result; with that one cluster only, the text, Markdown, JSON and exit code are what they are for a single row (no `clusters`).
- **Overlapping (sharing one timestamp counts) = not measured (exit `2`)**: two series at the same time that `da_cluster` does not tell apart; the tool neither adds them up nor picks one. The usual cause is not several clusters but **an HA pair read without deduplication** (each replica answers a row, differing in a label such as `replica`). That is "queried, could not measure", the same class as a failed query: the change's `status` is `query_error`, risk `UNKNOWN`, its `message` reads `Not measured: da_cluster="west": 2 series at the same time that differ only in replica — not one series, and never added up; query a deduplicated endpoint (one series per cluster)` (naming the cluster and the labels the rows differ in; `with identical labels` when none does), the exit code is `2` and the JSON's top-level `status` is `partial`. Point the tool at an endpoint that deduplicates (Thanos Query, say, or a single replica). Clusters of the same change that could be measured are still listed in `clusters` (and in the per-cluster lines of the text and Markdown reports); the unmeasured cluster's `status` is `query_error`. The exit code follows the existing precedence: not measured (`2`) outranks HIGH (`1`). Such a change is not in `analyzed` or `risk_summary`, so the report states the risk of the clusters it did measure apart: the JSON gains a top-level `partly_measured_risk` (`{HIGH, MEDIUM, LOW}`, present only when there is such a cluster), the text report prints `Clusters measured in those: 1 HIGH, 0 MEDIUM, 0 LOW (not in the Risk line above)` under `Query error`, and the Markdown has the matching line. `--json`: as long as any part was measured (a change counts as many parts as it has clusters) the JSON is printed as usual (the exit code is still `2`); stdout is empty by the existing rule ([#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)) only when the run measured nothing at all.

The not-measured count is worded so that it is true of both causes: the text report says `Query error: N (not measured: the query failed, or rows the da_cluster label does not tell apart)`, and the Markdown and stderr `N change(s) not measured: …` lines say the same (they used to say only `the Prometheus query failed`).

⚠️ **Numbers and exit codes change**: (1) on a Prometheus that gathers several clusters, the rows used to be concatenated into one series — the denominator was the sum of every cluster's steps, steps breaching in two clusters were counted twice, and a change only one cluster fires on was diluted by the others (e.g. 100 steps, 15 breaching in west and none in east: `15/200`, MEDIUM, exit `0` before; `15/100`, HIGH, exit `1` now). (2) **A single cluster queried through an HA endpoint that does not deduplicate** is affected too: both replicas' samples used to be concatenated and judged (exit `0` or `1`); it is now not measured, exit `2`. A query that answers one row, and rows of one cluster that follow one another (no overlap in time), are not affected.

A change with no data at all, or with only NaN samples, is `no_data` (risk `UNKNOWN`, no effect on the exit code); the message is `No historical data found in Prometheus` for the former and `Only NaN samples in lookback window` for the latter ([#2963](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2963); all-NaN used to be reported as analyzed). There is one query, so no other query to fall back to. `+Inf` / `-Inf` are real samples and compare as usual.

When Prometheus is reachable but the query itself fails (HTTP 400 / 503, a timeout, an `error` status), or answers HTTP 200 with `success` in a shape that is not a matrix (no `data`, `resultType` other than `matrix`, `result` not a list, a row that is not an object or has neither `values` nor `histograms`, a sample that is not `[time, value]`, a sample value it cannot read (for example `"abc"`; before, that point was skipped silently at exit code 0, [#3213](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3213)); a native-histogram-only row is still skipped; [#3074](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3074) — no `data` / a row without `values` or `histograms` used to be reported as `no_data` or the row skipped, exit code 0, and the other shapes ended as an internal error without writing `-o`), the change is `query_error` (risk `UNKNOWN`), with message `Prometheus query failed: <error>` (for an HTTP error, the status line such as `HTTP Error 400: Bad Request`, not the `error` in Prometheus's response body; for a wrong shape, `malformed Prometheus response: <what is wrong>`) (control characters replaced with `?`, truncated when long), and the other changes still run ([#3059](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3059); it used to be reported as `no_data` with exit code 0). The report carries a `query_error` count; the text report prints `Query error: N` and the Markdown says how many changes were not measured. When any change is `query_error`, the `--json` top level carries `status: "partial"` and `reason: "query_error"` (a run that measured every change carries no `status`, as before), and the exit code is 2.

`-o/--output` and `--markdown-output` are written on every terminal path ([#3089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3089)), except for: an argument error that ends the run before the output paths are checked (`--lookback` unusable, `--tenant` missing its arguments or not valid, no change source, the removed `--git-diff` given), and an output path that itself cannot be written; an uncaught exception (rc 2, [#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090)) and a write that fails after the check passed are not guaranteed to write them either. Do not read the output files when the exit code is 2: they may hold a previous run's content. When `-o` and `--markdown-output` name the same file, the Markdown, written last, replaces the JSON. `-o` holds the full report, or the `skipped` / `no_changes` / `caller_error` not-run report; with an exit code other than 2 it is the same JSON `--json` prints on that run (with exit code 2 `--json` leaves stdout empty, `query_error` aside, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)). When no backtest ran, `--markdown-output` holds a short note under the same heading as the full report, reading `Backtest not run: <reason>`, where the reason is Prometheus being unavailable, no threshold changes, or ``caller error `<reason>` ``; when a tenant's custom-alert recipes changed, the recipe block follows it as before. Before this, only the full-report path wrote `-o`, and the `--skip-if-unavailable` and no-changes paths wrote the markdown only when a tenant declared recipes. CI decides whether to update the PR comment by whether the file is non-empty, so the comment stayed at the previous run's result.

**Examples**

```bash
# Directory comparison mode
da-tools backtest --config-dir ./conf.d-new --baseline ./conf.d-old --lookback 7d
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success |
| `1` | At least one threshold change was rated HIGH risk (review before merging), and no change is `query_error`; an unreachable Prometheus or a failed query is not 1, see below |
| `2` | Caller error: Prometheus unreachable without `--skip-if-unavailable`; `--lookback` supplied but unusable (not `<number><d\|h\|m>`, #1625); the removed `--git-diff` given, with any other valid flag (the message names the commands to use instead, [#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)); the output path given to `-o/--output` / `--markdown-output` cannot be written (#1641) — checked after the argument checks and before conf.d, the observed-map or Prometheus are read (parent missing, not a directory or not writable, or the path itself a directory or a file that cannot be written), with `--skip-if-unavailable` and with no threshold changes too ([#3089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3089); those two cases used to exit 0 and write nothing); a conf.d file whose content cannot be read (not UTF-8 or not valid YAML; the message names the file, #1654); `--config-dir` without `--baseline` (`reason` `baseline_missing`); in directory comparison mode, da-guard missing, failing or stale, or either tree holding a file the exporter cannot read (with `--skip-if-unavailable` too, `reason` `served_values_unavailable`, #2119; a `--config-dir` / `--baseline` that is no usable directory, holds no config file or changed after it was judged, `reason` as at the top of this section, [#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902); an unreadable file under `--config-dir` used to be `conf_file_unreadable` — since #3111 da-guard names it on either side); the observed-map (`metric_observed_map.yaml`) missing, unreadable, without keys or with a mistyped entry (with `--skip-if-unavailable` too; the `reason` in `-o` is `observed_map_unavailable`, #3017); `--tenant` without `--metric` or without either value, or no change source given (with `--skip-if-unavailable` too, #3059); `--tenant` not a valid tenant id (ADR-202's DNS-1123 label: lowercase letters, digits and `-`, 1–63 characters, starting and ending with a letter or digit; with `--skip-if-unavailable` too, [#3066](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3066) — `a"b` used to build an invalid PromQL query and exit 0); any change that is `query_error` — this outranks HIGH's 1, and holds with `--skip-if-unavailable` too, since Prometheus is reachable (#3059). With exit code 2, `--json` leaves stdout empty and the cause is on stderr only (⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it used to print a `caller_error` envelope); the one exception is `query_error` with something measured — at least one change measured, or a cluster measured inside a change that is itself `query_error` (several clusters, #1200): a partial answer, printed as the full report (`status: "partial"`) with the changes and clusters that were measured; when every change is `query_error` and no cluster of any was measured nothing was answered, so stdout is empty here too and stderr reads `nothing was answered: <each tenant and metric>`, while `-o` still gets the report |

---

#### cutover

Cuts over the rules brought over for one tenant with `da-tools migrate`: stops the comparison Job, writes `_routing_migrated: active` into the tenant's conf.d file, prints in order what is left for you to do, then confirms the tenant's threshold metrics exist.

**Purpose**: The cutover once both sides agree; for the whole flow see [Shadow Comparison and Cutover](shadow-monitoring-sop.en.md). ⚠️ The v2.9.0 image still behaves the old way: it has no `--config-dir`, it deletes the `prometheus-rules-old` ConfigMap (with any other tenant's old rules in it), and it does not switch the routes <!-- image-caveat: v2.9.0 -->

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before any step, each path named (the [shared refusal](#confd-refusal)).

**Syntax**

```bash
da-tools cutover --readiness-json <FILE> --tenant <name> --config-dir <DIR> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--readiness-json <FILE>` | `cutover-readiness.json` from `validate_migration --auto-detect-convergence` |
| `--tenant <NAME>` | The tenant ID cut over (the conf.d write and the post-cutover health check) |
| `--config-dir <DIR>` | conf.d root (read and written through da-guard): step 2 writes `_routing_migrated: active` into this tenant's own file. The root `generate-routes` reads, not a directory below it. Not there, not a directory, not listable by da-guard, or holding no config file: exit code 2 naming the flag, before any step |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--dry-run` | Print the `kubectl` commands and the file step 2 would write, without executing anything or writing | false |
| `--force` | Cut over even when the readiness JSON says `ready: false`; `--readiness-json` is still required | false |
| `--namespace <NS>` | K8s namespace; also named in the `generate-routes` command step 3 prints | `monitoring` |
| `--json-output` | Also print a JSON report on stdout | false |
| `--prometheus <URL>` | Prometheus Query API URL. Without the flag, the tool reads `$PROMETHEUS_URL` (and checks it) only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |

**Automated Steps**

0. Read the readiness JSON: stop when a field is missing, its tenant is not `--tenant`, or it cannot be read; stop when `ready` is false (unless `--force`). Then choose the file step 2 writes and judge that write once with `da-guard write --dry-run`: no such file, more than one, or a refusal stops the run with exit code 2 before any step (see below)
1. `kubectl delete job shadow-monitor`; when there is no such Job it says there is nothing to stop and goes on
2. Write `tenants.<tenant>._routing_migrated: active` into the tenant file that declares the tenant (through `da-guard write`, [ADR-203](adr/203-conf-d-is-parsed-once.md) §2: only Go writes conf.d; the rest of the file and its comments are left as they are). Already `active`: nothing is written, and the step succeeds — once the tree is confirmed to be the one judged (the file may have been changed while step 1 ran). The tree changed after its judgement: nothing is written, the step fails with exit code 2, and the steps already run are still reported (`steps_completed` in `--json-output`)
3. No cluster call: print on stderr the three things left for you to do, in order; this step always succeeds. The path and namespace in the commands are shell-quoted, so they paste as they are
   - a. Re-run `da-tools generate-routes --config-dir <DIR> --apply --namespace <NS>` (GitOps: `--output-configmap … -o <file>`, then commit it). Until then the tenant's migrated alerts still go to `migrated-alerts-shadow`
   - b. Confirm that a migrated alert reaches the tenant's receiver
   - c. Only then remove this tenant's old rules. If you remove them earlier, nobody is notified until a takes effect
4. Query `count(user_threshold{tenant="<tenant>"})` to confirm the tenant's threshold metrics exist

**Which file is written**: the generator merges a root platform file's (`_`-prefixed) `tenants:` first and the tenant's own file over it key by key, so a write to the tenant's own file always takes effect; the platform file is not changed. Each of these is exit code 2, the reason named, nothing written and no `kubectl` run: no tenant file declares the tenant (appearing only under a platform file's `tenants:` counts — a platform file cannot declare a tenant); two or more files declare it (the exporter refuses such a tree); a path parse-tree cannot read may declare it; `da-guard write` refuses the write (for example, `tenants.<tenant>` is not a mapping). The first three fail at step `locate_tenant_file`, the last at `judge_confd_write`; the message starts with `--config-dir <DIR>: <file>`.

The tool does not remove the old rules, and it has no rollback option. For the full order and the rollback, see [Shadow Comparison and Cutover](shadow-monitoring-sop.en.md#4-cut-over).

**Examples**

```bash
da-tools cutover --readiness-json cutover-readiness.json --tenant db-a --config-dir conf.d --dry-run
da-tools cutover --readiness-json cutover-readiness.json --tenant db-a --config-dir conf.d
da-tools cutover --readiness-json cutover-readiness.json --tenant db-a --config-dir conf.d --force
# The command step 3 prints: re-generate the routes so db-a's migrated alerts leave migrated-alerts-shadow
da-tools generate-routes --config-dir conf.d --apply --namespace monitoring
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Cutover successful |
| `1` | Readiness says not ready (without `--force`), or a cutover step failed: the cluster answered and refused it (`kubectl` prints `Error from server …`: an admission webhook or a ValidatingAdmissionPolicy — even with a 403 (except a VAP that denies with `reason: Unauthorized`: `kubectl` prints it as `You must be logged in`, which cannot be told from a rejected credential, so it is `2`) — or a 5xx, a load balancer's 5xx page included; a group-version whose discovery failed, which `kubectl` prints as `the server doesn't have a resource type …`, is the cluster's answer too; `Reason:` is `kubectl`'s whole stderr, every line of a multi-line list of violations, lines a credential plugin printed included), or step 4 found no threshold metrics for the tenant |
| `2` | Caller error: a required argument is missing, the readiness JSON does not exist, cannot be read (not UTF-8, not valid JSON, a top level that is not an object — one line naming `--readiness-json` and the path before any step runs, stdout empty under `--json-output`, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)) or is missing fields; `--config-dir` cannot be used, or the file step 2 writes cannot be chosen or its write is refused (see "Which file is written" above, before any step; refused only when step 2 really writes is 2 too, the steps already done stay listed); no usable da-guard; Prometheus is unreachable or its answer is malformed, or `kubectl` is not on PATH, is on PATH but cannot be started (no execute permission, `Exec format error`, a `#!` interpreter that does not exist; these used to be a traceback) or does not finish within 30 seconds — the failure names the `kubectl` command, the steps already done stay listed (`steps_completed`), and a step that ran out of time or was killed by a signal may have reached the cluster (a `kubectl` killed by a signal used to be exit code `1`, now `2`) ([#3539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3539)); a `kubectl` that failed without printing an answer from the cluster (`Error from server …`) — the cluster could not be connected to (DNS, TLS and timeouts included; a connection that broke after the request was sent may have left the step applied), its credentials were not accepted or a credential plugin failed or is not installed, the kubeconfig could not be used (a context that does not exist, a file that does not parse, a bad certificate, URL or token file, a removed `auth-provider`) — or one whose answer is RBAC refusing the identity (the authorizer's `… is forbidden: User "…" cannot …`), used to be `1`; `Reason:` names which, and when it is the first step stdout is empty under `--json-output` ([#4621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4621)). A malformed answer used to read by its shape: `status` other than `success` as "no threshold metrics", exit 1; a `NaN` count or no `resultType` as a pass, exit 0; `data: null` crashed ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)) |

---

#### shadow-verify

Shadow Monitoring readiness and convergence three-phase verification.

**Purpose**: Pre-flight checks before starting shadow monitoring, runtime health checks during shadow monitoring, convergence assessment before cutover decision.

**Syntax**

```bash
da-tools shadow-verify <phase> [options]
```

**Required Parameters**

| Parameter | Description | Values |
|-----------|-------------|--------|
| `<phase>` | Verification phase | `preflight` / `runtime` / `convergence` / `all` |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--mapping <FILE>` | The migration mapping `migrate-rule` writes, `.migration/mapping/<tenant>.yaml` (for preflight). A prefix-mapping, a document that is not what `migrate-rule` writes, or one with no alert to compare FAILs that check at exit code 2 ([#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227); zero comparison pairs used to pass) | (none) |
| `--report-csv <FILE>` | Path to the validation-report.csv `validate` writes (for runtime/convergence). Its header must be exactly the 9 columns `validate` writes (`Kind,Rule,Tenant,State,Labels,Legacy,Migrated,Status,Timestamp`, one definition; the header of the numeric comparison is refused too, #4227), with at least one data row, every row as many fields, and `Timestamp` as `YYYY-MM-DD HH:MM:SS` (UTC); otherwise exit code 2, naming the flag and the path. ⚠️ An empty file, a header only, another tool's CSV, a row with too many fields or a malformed timestamp used to be read as "no mismatch": `runtime` PASS, `convergence`'s 7-day check a warn only, exit code 0; a row with too few fields was a traceback (exit code 2) ([#3662](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3662)) | (none) |
| `--readiness-json <FILE>` | Path to cutover-readiness.json (for convergence) | (none) |
| `--prometheus <URL>` | Prometheus Query API URL | `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager API URL. Given and not read (unreachable, errored or answered in the wrong shape), the shadow-route check FAILs and the exit code is 2; not given, the default is read and not answering stays a skip ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)). The wrong shape includes a missing `config` or `config.original` (required by the AM v2 API): such an answer used to read as an empty config, a warn, exit code 0. A config without the receiver `migrated-alerts-shadow` (the shadow route `generate-routes` adds, #4277) is a warn for that check | `http://localhost:9093` |
| `--json` | JSON structured output (for CI) | false |

**Three-Phase Checks**

| Phase | Checks |
|-------|--------|
| `preflight` | The mapping readable with alerts to compare, its alerts loaded as migrated rules of the tenant, the shadow receiver in the AM config |
| `runtime` | Mismatch count (a pin selecting nothing and a rule not loaded included), unverifiable rows (FAIL), tenant coverage, three-state mode consistency |
| `convergence` | cutover-readiness assessment (missing fields are exit code 2), no mismatch or unverifiable row in the last 7 days |

**Examples**

```bash
da-tools shadow-verify preflight --mapping migration_output/.migration/mapping/tenant-x.yaml
da-tools shadow-verify runtime --report-csv validation_output/validation-report.csv
da-tools shadow-verify convergence --report-csv validation_output/validation-report.csv --readiness-json validation_output/cutover-readiness.json
da-tools shadow-verify all --mapping mapping.yaml --report-csv report.csv --json
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | All checks passed |
| `1` | One or more checks failed |
| `2` | Caller error: Prometheus unreachable, a query failed, answered in the wrong shape, or answered a count that is not a finite number in `preflight` or `runtime` (each including `all`; the check is still listed as FAIL, but the exit code is 2, not 1), or arguments argparse rejects. A `--mapping` (`preflight`), `--report-csv` (`runtime`, `convergence`) or `--readiness-json` (`convergence`) that a chosen phase reads and that does not exist, is not a regular file, is a symlink loop, cannot be opened, or whose content cannot be read is 2 as well: every one is named before any phase runs — content that cannot be read is not UTF-8 (any of the three; `--report-csv` used to be a traceback), not valid YAML / JSON / CSV, a top level that is not a mapping / object, or a `--report-csv` that is not a `validate` report (see the options table) (an empty `--mapping` too: ⚠️ `preflight` used to read it as 0 pairs, PASS, exit code 0, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)) (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)). ⚠️ **Behaviour change** ([#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)): a `--mapping` that did not exist used to be listed as FAIL at exit code 1; a missing `--report-csv` / `--readiness-json` skipped that analysis, still `Overall: PASS` at exit code 0. A flag not given (`''` included) still skips its check; a flag no chosen phase reads is not judged. A failed maintenance / silent mode query in `runtime` used to produce no check, so the result was `Overall: PASS` and exit code 0 ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)). An `--alertmanager` given and not read (unreachable, errored or answered in the wrong shape) is 2 as well; not given, the default is read and not answering stays a skip |

---

### Operate — Day-2 health checks, alert noise, capacity forecasts

#### check-alert

Query the state of a specific alert for a tenant.

**Purpose**: BYOP integration validation, debugging alert state.

**Syntax**

```bash
da-tools check-alert <alert_name> <tenant> [options]
```

**Required Parameters**

| Parameter | Description | Example |
|-----------|-------------|---------|
| `<alert_name>` | Alert name | `MariaDBHighConnections` |
| `<tenant>` | Tenant ID | `db-a` |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--prometheus <URL>` | Prometheus Query API URL. When the flag is not given, the tool reads (and checks) `$PROMETHEUS_URL` only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--json` | JSON output. Output is always JSON; the flag is accepted for compatibility | true |

**Output**

JSON format containing alert state (firing / pending / inactive). When Prometheus cannot be read: exit code `2`, stdout empty, the cause on stderr only (⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it was `{"error": …}`).

```json
{
  "alert": "MariaDBHighConnections",
  "tenant": "db-a",
  "state": "firing",
  "details": [
    {
      "state": "firing",
      "activeAt": "2026-03-12T10:30:00Z"
    }
  ]
}
```

**Examples**

```bash
da-tools check-alert MariaDBHighConnections db-a
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success (any state) |
| `1` | Only an uncaught exception (traceback) returns 1 — the command has no violation exit (inactive / pending / firing are all 0) | <!-- datools-cmd-ignore: only a traceback gives 1, no exit to trace -->
| `2` | Caller error: Prometheus API unreachable, errored or answered in the wrong shape (stdout carries an `{"error": ...}` JSON), or arguments argparse rejects. A wrong shape is no `data`, `alerts` not an array, or a label value that is not a string; no `data` used to be reported as `inactive` at rc 0 ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)) |

---

#### diagnose

Health check for a single tenant: the MariaDB Pod's status, the exporter's `mysql_up`, the operational mode (maintenance / silent), and, when `--config-dir` is given, the profile and inheritance chain.

When `--config-dir` is given and that conf.d holds a path da-guard validation names, this tool refuses with `2` before any check, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Purpose**: Quick single-tenant check after cutover or while troubleshooting. ⚠️ The Pod and exporter checks are written for MariaDB. The Pod check looks for `app=mariadb` Pods in the namespaces the tenant's exporters were scraped from (see "Which namespace the Pods are in" below); it needs `kubectl` and cluster access, and the da-tools image does not ship `kubectl`. The exporter check queries `min by(tenant, namespace, pod, da_cluster) (mysql_up{job="tenant-exporters",tenant="<tenant>"})`, judged per cluster (see "Tenants in several clusters" below). The tool first reads the exporter kinds the tenant declares from Prometheus via `tenant_expected_exporter{tenant="<tenant>"}` (its `pack` label); that series exists only when the tenant declares `_expected_exporters`. Both checks run only when the declared kinds include `mariadb`. For any other kind, or a tenant that declares none, they are listed under `skipped` with a reason and `status` is `unchecked`: neither `healthy` nor `error`. A MariaDB tenant that declares nothing therefore skips them too; declare `mariadb` in `_expected_exporters` to have them checked. ⚠️ The v2.9.0 image still has the old behavior: it ignores what the tenant declares, and every non-MariaDB tenant comes back `status: error` (`Pod not found`). <!-- image-caveat: v2.9.0 -->

**Syntax**

```bash
da-tools diagnose <tenant> [options]
```

**Required Parameters**

| Parameter | Description | Example |
|-----------|-------------|---------|
| `<tenant>` | Tenant ID | `db-a` |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <PATH>` | Tenant config directory; profile and inheritance chain are looked up only when given. When given it must be a directory whose tree has the tenant, else exit `2` (see the exit codes) | (none) |
| `--show-inheritance` | Print only the full inheritance-chain resolution (requires `--config-dir`) | false |
| `--cluster <DA_CLUSTER>` | The cluster (`da_cluster` value) the current kubectl context is. A tenant in several clusters gets a Pod check only with it; for a `mariadb` tenant the value must be a cluster of its series or declaration, else exit code `2` (see "Tenants in several clusters" below) | (none) |
| `--json` | JSON output. Output is always JSON; the flag is accepted for compatibility | true |
| `--prometheus <URL>` | Prometheus Query API URL. When the flag is not given, the tool reads (and checks) `$PROMETHEUS_URL` only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |

**Which namespace the Pods are in** ([#4763](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4763)): there is no option to choose a namespace. It comes from the `namespace` label on the rows of the exporter check's query; the `tenant-exporters` job must write the target's namespace into `namespace` (scrape contract `TENANT-NAMESPACE`). So every namespace of an N:1 tenant is checked. When the exporter is a sidecar, the Pods its `pod` label names are the MariaDB Pods looked at, and other tenants' Pods in the same namespace are left out; when `pod` matches no `app=mariadb` Pod (the exporter is its own Deployment) or there is no `pod` label, every `app=mariadb` Pod is looked at only in the namespace named after the tenant, where they are all the tenant's; in any other namespace (which may be shared) another tenant's Pod never stands in, that namespace counts as having no Pod, and no log is read from its `deploy/mariadb` (so the scrape contract requires `pod` too: `TENANT-POD`). With several Pods, one that is not Running is reported by its phase, whatever another namespace lacks; when all are Running, every namespace the exporters were scraped from must have Pods: one with Pods does not hide another without (`Pod not found`); only the namespace named after the tenant, when merely assumed (below), may have none. For a tenant in several clusters see "Tenants in several clusters" below: with `--cluster`, only the namespaces and Pods that cluster's series name are looked at, and another cluster's are neither checked nor matched by name; without it, no Pod check is made ([#4884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4884), [#4891](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4891)). When the query returns no series (no exporter scraped right now, or the query got no answer), the namespace named after the tenant is checked, as before; when a series has no `namespace` label (a scrape config written before the contract), that namespace is checked too. Only these two cases add it: a `pod` that matches nothing does not, so with series labelled `namespace=shared` only `shared` is looked in. When the namespaces are anything other than the one named after the tenant, or a series had no `namespace`, an output with issues gains `pod_namespaces`: `{"namespaces": [...], "from": "scrape"}`; in the second case `from` is `tenant name (no namespace label on the exporter's series)`. ⚠️ The v2.9.0 image still has the old behavior: it always looks in the namespace named after the tenant. <!-- image-caveat: v2.9.0 -->

**Output**

One JSON document (two-space indent; one line before [#3216](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3216), and the examples below are still written on one line for brevity). When healthy it has just two fields:

```json
{"status": "healthy", "tenant": "db-a"}
```

When something is wrong it lists `issues` and recent error logs:

```json
{"status": "error", "tenant": "db-a", "issues": ["Pod not found", "Prometheus query failed (http://localhost:9090)"], "recent_logs": []}
```

When an issue was found but the `kubectl logs` call that fetches the logs does not answer in time, `recent_logs` is empty and an extra `recent_logs_error` says why; the exit code follows the issue itself ([#2968](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2968)). A tenant in maintenance or silent mode gets an extra `operational_mode`, which is `unknown` when a mode query was not answered ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)); with `--config-dir` you also get `profile` (when set) and `inheritance_chain`. When the Pod and exporter checks are skipped there is an extra `skipped`:

```json
{"status": "unchecked", "tenant": "db-b", "skipped": [{"check": "pod", "reason": "expected exporters=postgresql; the Pod and exporter checks are written for MariaDB (app=mariadb, mysql_up)"}, {"check": "exporter", "reason": "expected exporters=postgresql; the Pod and exporter checks are written for MariaDB (app=mariadb, mysql_up)"}]}
```

**Tenants in several clusters** ([ADR-401](adr/401-multi-cluster-deployment.en.md), [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)): the exporter check is judged per cluster, the cluster being the `da_cluster` of each `mysql_up` series. It covers the `mariadb` kind only, by the rule the `TenantExporterAbsent` alert applies to `mysql_up`:

- A series whose value is not 1: `issues` lists `Exporter reports DOWN in <cluster>, … (mysql_up!=1)`, naming the clusters; a series without `da_cluster` (the Prometheus that scrapes the exporters, queried directly) still reads `Exporter reports DOWN (mysql_up!=1)`.
- When the tenant declares per cluster (`mariadb@<cluster>`), a declared cluster with no series carrying that `da_cluster` is listed as `Exporter absent in <cluster>`, exit code `1`. A series without `da_cluster` counts as present for every declared cluster. With `mariadb` alone (no cluster declared) nothing changes: a series from any one cluster is presence.
- With a per-cluster declaration, or series from more than one cluster, the output has an extra `exporter_clusters` with one `{"cluster", "declared", "state"}` entry per cluster: `state` is `up`, `down`, `absent`, or `unlabelled` (a declared cluster with no series of its own, counted as present by the series without `da_cluster`); that series' own entry has `cluster: null`.
- The Pod check sees only the cluster of `kubectl`'s current context, and which cluster that is the tool does not guess from the context's name (each kubeconfig names its contexts as it likes; nothing ties them to `da_cluster`): `--cluster <da_cluster>` tells it. When the tenant is demonstrably in several clusters — two or more distinct clusters declared, or series carrying `da_cluster` from two or more clusters — no Pod check is made and no log is read without `--cluster`: the output has an extra `pod_check`: `{"scope": "current kubectl context only", "cluster": null, "phase": null, "clusters": [...], "note": …}`, not listed in `issues` and not changing the exit code. With `--cluster`, only the series carrying that `da_cluster` (or none) decide which namespaces and Pods are looked at; `pod_check` is `{"scope": …, "cluster": "<value>", "phase": …}`, and where the other clusters have exporters is listed in `not_looked_at` (`[{"da_cluster": …, "namespace": …}]`); a missing Pod is `Pod not found` and one not Running `Pod status is …`, as in one cluster. The value of `--cluster` must be a cluster the tenant's series carry or its declaration names, else exit code `2` with stdout empty (one line on stderr), so a typo never reads as "no Pod here". The value is checked only for a `mariadb` tenant (the one kind with a Pod check), and only when the tenant's clusters can be read: with the exporter query failed and no cluster declared there is nothing to check it against, and it is taken as given (the exit code is `2` anyway, for the failed query). With one declared cluster, series from one cluster only, or series without `da_cluster`, the check runs as before without `--cluster`, and there is no `pod_check`. ⚠️ Before (from [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) to #4884) a tenant in several clusters still got a Pod check whose missing Pod was not reported, and Pods were matched by name across clusters, so a same-named Pod in the current context could be taken as the tenant's. `batch-diagnose` has no `--cluster`: its text report adds a line under such a tenant: `` note: tenant in several clusters: Pod check not made (run `diagnose --cluster <da_cluster>` against that cluster's kubectl context) ``; and its suggestion for an exporter issue that names clusters (`Exporter absent in …`, `Exporter reports DOWN in …`) says to run the command against that cluster's kubectl context, one suggestion per cluster.

```json
{"status": "error", "tenant": "db-a", "issues": ["Exporter absent in edge-a"], "recent_logs": [], "pod_check": {"scope": "current kubectl context only", "cluster": "edge-b", "phase": "Running"}, "exporter_clusters": [{"cluster": "edge-a", "declared": true, "state": "absent"}, {"cluster": "edge-b", "declared": true, "state": "up"}]}
```

Maintenance and silent mode are one per tenant; several federated copies of those series do not change the verdict. ⚠️ The v2.9.0 image still has the old behavior: it queries `mysql_up{instance="<tenant>"}`, not per cluster, and does not read per-cluster declarations. <!-- image-caveat: v2.9.0 -->

**Inheritance chain (`--config-dir`)**: whether the tenant exists, the profile it is bound to and the layer each key comes from are `da-guard effective`'s answer (tenant-api's `/effective`), and every value is what the exporter serves (`da-guard served-values`, i.e. `/metrics`), no longer a Python re-reading of the YAML ([#2526](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2526), [#2547](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2547)). The whole tree is read (tenants in sub-directories and every level's `_defaults.yaml` count). `--show-inheritance`'s `resolved` holds the values `/metrics` serves (a key it serves no row for, e.g. switched off or not declared at the root, shows its `/effective` value); `chain` is where each value was written and what was written. When the two differ (e.g. an unparseable `2024-02-30` served as the default, an expired `expires:`) the output does not say why; `da-guard served-values`' stderr does. Each `chain` layer lists only the keys it wins with (an overridden default is not listed), and a root platform file's `tenants:` entry is a layer of its own, `platform`. `profile_name` is the profile the exporter actually binds: `null` for a reference to a profile that does not exist, said on stderr. `declared` is still the root `_defaults.yaml`'s `optional_overrides:` (names as written). A tenant not in the tree exits 2 (one stderr line `ERROR: no tenant …`, stdout empty under `--json`), as tenant-api's `/effective` answers 404 for an unknown tenant ([#1524](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1524); it used to print `{"error": ...}` at exit 0). ⚠️ The v2.9.0 image still has the old behaviour: a `--config-dir` that does not exist, is not a directory, or has no such tenant exits 0. <!-- image-caveat: v2.9.0 --> Needs da-guard (shipped in the image; `make da-guard-build` in a checkout); when it is missing, a file the exporter drops or cannot read, or da-guard fails (served-values refusing the tree, or the two outputs disagreeing on the tenants, included), no partial answer is given: exit 2 with da-guard's stderr. ⚠️ The v2.9.0 image still reads conf.d in Python and needs no da-guard. <!-- image-caveat: v2.9.0 -->

**Examples**

```bash
da-tools diagnose db-a --config-dir ./conf.d
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | `status: healthy`, or `status: unchecked` (the Pod and exporter checks were skipped and nothing else was wrong) |
| `1` | `status: error`: the Pod is missing or not Running, `mysql_up` is not 1, or a declared cluster has no exporter reporting (`Exporter absent in <cluster>`) |
| `2` | Caller error: bad arguments (missing tenant, or `--show-inheritance` without `--config-dir`); a failed Prometheus query, the maintenance / silent mode queries included (those used to read as `normal` at exit code `0`; `operational_mode` is then `unknown`, [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)) (the output is still the `status: error` JSON, `issues` contains `Prometheus query failed`, and the code is 2 even alongside other issues); the Pod check needs to run but `kubectl` is not in the environment, or `kubectl` does not answer in time (120s limit per call; either way one line on stderr, [#2968](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2968)); a `--config-dir` that does not exist, is not a directory (`''` included) or cannot be entered, refused before any query ([#1524](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1524); it used to exit 0, the check output identical to no `--config-dir`); a tree without the tenant; or, with `--config-dir`, da-guard is missing, a file the exporter drops or cannot read, or da-guard fails (one `ERROR:` line plus da-guard's stderr). What stdout carries depends on the case: a missing tenant is rejected by argparse and leaves stdout empty; a failed Prometheus query prints the `status: error` JSON above; the rest (`--show-inheritance` without `--config-dir`, an unusable `--config-dir`, a tree without the tenant, `kubectl` missing or not answering, the da-guard ones) leave stdout empty, the cause on stderr only ([#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); between [#3115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3115) and #3558 they printed one `"status": "caller_error"` envelope) |

⚠️ The v2.9.0 image does not have these exit codes yet: it returns `0` whether `status` is `healthy` or `error`, and ends with a Python traceback (rc=1) when `kubectl` is missing. On v2.9.0, read the output's `status`. <!-- image-caveat: v2.9.0 -->

---

#### batch-diagnose

Run parallel health checks on all tenants.

**Purpose**: Post-migration regular health checks; quick platform-wide status scan.

**Where the tenants and their chains come from** ([#1525](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1525)): both modes read the ConfigMaps that threshold-exporter's Deployment (`--deployment`) in `--namespace` mounts as conf.d through its `config` volume — one ConfigMap, or the immutable shards of [ADR-207](adr/207-configuration-split-into-immutable-configmaps.en.md) (`data` and `binaryData` alike). The list is the one the pod template mounts, not a label: old shards waiting for garbage collection carry the same label, and reading by label would read their old values too ([#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)). It needs `get` on that Deployment and on those ConfigMaps; a key two of them carry, or a volume that is not a ConfigMap or projected ConfigMaps (`items:` remapping, `optional`), is exit 2, named. They are written out as one temporary tree (a path-encoded mount — the chart's default `thresholdConfig.pathEncoded` — is decoded into the tree the exporter serves by the decoder the exporter runs, `da-guard confd-decode`; when the Deployment passes no `-config-decode-dir` (`thresholdConfig.pathEncoded=false`) yet the mount carries the marker, the exporter refuses it and so does this tool, named, rc 2) and read it once with da-guard: the tenants are the ones the exporter serves (the ids the files' `tenants:` declare, not the ConfigMap key names), and every tenant whose check ran to the end carries `inheritance_chain` (as `diagnose --config-dir` does; a tenant that timed out or whose check raised does not). A key with a hidden name, which the exporter does not read, is skipped and named on stderr. A tree the exporter cannot load (a broken file, one tenant declared in two files, …) ends the batch with exit 2 before any tenant is checked. Needs da-guard (shipped in the image). The report follows what the Deployment mounts now, not what the exporter has loaded: after an update to a single ConfigMap the exporter reloads only once the kubelet syncs it (about a minute); when the shard list changes, only once the rollout has replaced the pods. ⚠️ The v2.9.0 image still derives tenants from key names, attaches no chain, and does not read the ConfigMap with `--tenants`. <!-- image-caveat: v2.9.0 -->

**Syntax**

```bash
da-tools batch-diagnose [options]
```

**Required Parameters**

None (auto-discover tenants).

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--tenants <LIST>` | Comma-separated tenant list; each must be a tenant the ConfigMap declares, else exit 2 (each one named on stderr, stdout empty under `--json`); if omitted, every tenant the ConfigMap declares | (all) |
| `--workers <N>` | Number of parallel diagnosis threads | `5` |
| `--timeout <SEC>` | Deadline in seconds for one tenant's check: a tenant still being checked then is recorded as `error` (`timed out after …s`) and the batch stops waiting for it. Must be above 0, fractions allowed. The default outlasts diagnose's up to four Prometheus queries (10s limit each), so a stuck Prometheus is still reported as such ([#2954](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2954)). The deadline reaches every call inside the check: `kubectl` is stopped slightly before it (`min(0.5s, --timeout/4)`), so no process is left behind after the batch ends (not guaranteed with a very short `--timeout`, below about 0.5s, or on a heavily loaded machine), and past the deadline no `kubectl` is started and no Prometheus query is sent ([#2968](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2968)) | `60` |
| `-o, --output <FILE>` | Also write the JSON report to a file; the report still goes to stdout. `-`, an empty value and the file this run's stdout already writes (e.g. `/dev/stdout`) are exit 2 (stdout already carries the report; for a file named `-`, pass `./-`); mode `0600`, set only on a regular file the caller owns ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | (none) |
| `--json` | Print only JSON on stdout, no text report | false |
| `--dry-run` | Only list tenants, don't run checks | false |
| `--namespace <NS>` | Namespace of threshold-exporter and its conf.d ConfigMaps | `monitoring` |
| `--deployment <NAME>` | threshold-exporter's Deployment: the ConfigMaps its `config` volume mounts are read | `threshold-exporter` |
| `--prometheus <URL>` | Prometheus Query API URL. When the flag is not given, the tool reads (and checks) `$PROMETHEUS_URL` only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |

**Output**

Unified JSON report with summary of all tenant checks. `unchecked` tenants are counted in `unchecked_count`, in neither `healthy_count` nor `issue_count`; `health_score` is computed over checked tenants only and is `null` when every tenant is `unchecked`. The text report lists them in a separate `Unchecked Tenants` section with the skip reason. ⚠️ The v2.9.0 image has no `unchecked` status or field. <!-- image-caveat: v2.9.0 -->

**Examples**

```bash
da-tools batch-diagnose --workers 10
da-tools batch-diagnose --tenants db-a,db-b,db-c --output report.json
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Every tenant is `healthy` or `unchecked` (including `--dry-run`) |
| `1` | One or more tenant checks failed (see each tenant's `status` and `issues` in the output) |
| `2` | Caller error: bad arguments (including `--workers` below 1 and `--timeout` not above 0), a failed Prometheus query, a missing `kubectl`, a `kubectl` that does not answer in time, or a check not finished within `--timeout` for any tenant (takes precedence over `1`, as `diagnose` alone does), or the output path given to `-o/--output` cannot be written (#1641); the ConfigMap cannot be read (kubectl gives no answer or the ConfigMap does not exist), has a key that is not a mountable file name or `binaryData` that is not base64, holds a tree the exporter cannot load (the shared refusal or a failed da-guard served-values), or `--tenants` names a tenant it does not declare — each stops before any tenant is checked, the cause only in the stderr `ERROR:` line, stdout empty under `--json` ([#1525](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1525)) |

⚠️ The v2.9.0 image does not have these exit codes yet: a failed tenant check and a failed Prometheus query both return `0`. On v2.9.0, read each tenant's `status` in the output. <!-- image-caveat: v2.9.0 -->

---

#### alert-quality

Analyze the Prometheus `ALERTS` history to identify problem alerts. Quality metrics Noise / Stale / Latency, 3 grades (GOOD / WARN / BAD), per-tenant weighted scoring. ⚠️ **Behaviour change ([#3212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3212))**: the Suppression dimension and the `--alertmanager` flag are gone — it was never measured right (Alertmanager v2's `filter` matches labels, so `alertstate=suppressed` always answered empty; the numerator was a count of current alerts, the denominator the number of samples over `--period`), and no source answers a per-tenant suppression ratio over a period. A call with `--alertmanager` now exits `2` instead of `0` (an unknown flag to argparse); each alert in the JSON loses `suppressed_count`, `suppression_ratio` and `suppression_grade`; scores do not change (against a real Alertmanager the dimension was always GOOD).

**Usage**

```bash
da-tools alert-quality --prometheus <URL> [--period <DURATION>] [--tenant <NAME>] [--json] [--markdown] [--ci] [--min-score <N>]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--prometheus` | Prometheus URL. When not given, `$PROMETHEUS_URL`, else `http://localhost:9090` (it used to be required, ⚠️ Breaking, [#3528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3528)) | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--period` | Analysis period | `30d` |
| `--tenant` | Filter to specific tenant | all |
| `--json` | JSON output | - |
| `--markdown` | Markdown output | - |
| `--ci` | CI mode: exit 1 if any BAD alert | - |
| `--min-score` | CI minimum score threshold | `0` |

**Examples**

```bash
# Basic quality report
da-tools alert-quality --prometheus http://prometheus:9090

# Specific tenant, Markdown output
da-tools alert-quality --prometheus http://prometheus:9090 --tenant db-a --markdown

# CI gate (fail below score 60)
da-tools alert-quality --prometheus http://prometheus:9090 --ci --min-score 60
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success (CI mode: all alerts meet quality threshold) |
| `1` | CI mode: BAD alerts found or score below threshold |
| `2` | Caller error: `--period` unparsable, `--tenant` containing characters other than alphanumerics / underscore / hyphen, or arguments argparse rejects (an unusable `--prometheus` included); and a failed Prometheus `ALERTS` query (unreachable, non-2xx HTTP, `status` other than success, or an unparsable response — HTTP 200 but not JSON or not an object, e.g. a proxy returning HTML; with or without `--ci`, #3065 — it used to count as no data, rc 0; or `success` in a shape that is not a matrix, e.g. no `data` or a row without `values` or `histograms`, [#3074](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3074) — no `data` / a row without `values` or `histograms` used to be rc 0). No report is printed then and stderr carries `Error: Prometheus query failed: <raw>`; With `--json` stdout is empty and the raw text is on stderr only (⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it printed `{"status": "caller_error", "reason": "prometheus_query_error", ...}` with the other keys zeroed). Tell them apart with `da-tools alert-quality --prometheus <URL> --json \| jq '.status // "ok"'` |

**Sample values** ([#3213](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3213)): every `ALERTS` sample is read once, by the lib. A value it cannot read (for example `"abc"`, or not a string) is a malformed answer, exit code `2` (`prometheus_query_error`). `+Inf` / `-Inf` / `NaN` are no state and are left out of the grades; how many were dropped is in `summary.non_finite_samples_dropped` of `--json` (and the same field on each alert) and on one line of the text report.

---

#### alert-correlate

Analyze Alertmanager alerts using time-window clustering, compute correlation scores, and infer root causes. Supports both online (Prometheus API) and offline (JSON file) modes.

**Usage**

```bash
da-tools alert-correlate --prometheus <URL> [--alertmanager <URL>] [--window <DURATION>] [--lookback <DURATION>] [--min-score <FLOAT>] [--json] [--markdown] [--ci]
da-tools alert-correlate --input <FILE> [--window <DURATION>] [--min-score <FLOAT>] [--json]
```

**Arguments**

| Argument | Description | Default |
|----------|-------------|---------|
| `--prometheus <URL>` | Prometheus endpoint (online mode) | `$PROMETHEUS_URL` |
| `--alertmanager <URL>` | Alertmanager endpoint. When given it is read, and not reading it is exit 2; when omitted, port `9093` on the same host is guessed only if `--prometheus` uses port `9090` exactly (only the port changes); with no guess Prometheus's `/api/v1/alerts` is read directly, with one `NOTICE` line on stderr | — |
| `-i, --input <FILE>` | Alert JSON file (offline mode): an array of alerts, `{"data": [...]}`, or a Prometheus `/api/v1/alerts` answer saved as is (`{"data": {"alerts": [...]}}`) | — |
| `--window <DURATION>` | Time window size (Prometheus duration, e.g. `5m`). ⚠️ A bare number does **not** parse (`10` → `None`); the unit is required | `5m` |
| `--lookback <DURATION>` | Only analyze alerts that started within this period (online mode only; not applied to `--input`). Unparsable or ≤ 0 ⇒ exit 2 | `24h` |
| `--min-score <FLOAT>` | Minimum correlation score threshold | `0.3` |
| `--json` | JSON output | — |
| `--markdown` | Markdown report output | — |
| `--ci` | CI mode (exit 1 if critical clusters found) | — |

**Examples**

```bash
# Basic usage — query current Prometheus alerts
da-tools alert-correlate --prometheus http://prometheus:9090

# Offline analysis from JSON file
da-tools alert-correlate --input alerts.json --window 15

# CI gate — fail if critical alert clusters found
da-tools alert-correlate --prometheus http://prometheus:9090 --ci
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success (CI mode: no critical alert clusters) |
| `1` | CI mode: a cluster containing a critical alert found (a cluster needs at least 2 alerts; a single critical alert gives 0) |
| `2` | Caller error: `--window` / `--lookback` unparsable or ≤ 0, or arguments argparse rejects. Prometheus's alerts not read (unreachable, errored or answered in the wrong shape) is 2 as well — it used to print a WARN and go on with zero alerts at rc 0 ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)). An `--alertmanager` that does not answer is 2 as well. Without it, the Alertmanager URL is guessed as port `9093` on the same host only when `--prometheus` uses port `9090`; when the guess does not answer, one `NOTICE` line goes to stderr and Prometheus is read instead (it used to replace `:9090` with `:9093` anywhere in the URL string, so a URL without `:9090` took Prometheus itself for Alertmanager). An `--input` that does not exist, is not a regular file, cannot be opened, or whose content cannot be read (not UTF-8, not valid JSON, a top level that is neither a list of alerts nor an Alertmanager answer object; a `data` that is neither an array of alerts nor an object with an `alerts` array, or an entry that is not an object — it used to crash with `AttributeError`) is one stderr line naming the flag and the path (e.g. `ERROR: --input /x/a.json: the top level is not a list or a mapping (got a number)`), stdout empty under `--json`. ⚠️ **Behaviour change** ([#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)): a scalar top level used to print `WARN: No alerts found` at rc 0 |

---

#### cardinality-forecast

Analyze per-tenant time series cardinality growth and predict limit breach. Uses pure Python linear regression (no numpy dependency).

**Usage**

```bash
da-tools cardinality-forecast --prometheus <URL> [--lookback <DURATION>] [--limit <N>] [--warn-days <N>] [--tenant <NAME>] [--json] [--markdown] [--ci]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--prometheus` | Prometheus URL. When not given, `$PROMETHEUS_URL`, else `http://localhost:9090` (it used to be required, ⚠️ Breaking, [#3528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3528)) | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--lookback` | Lookback period, `<number><d\|h\|m\|s>` (e.g. `30d` / `4h`). A value that does not match that shape or is not positive (including a bare `30`, the empty string, `0s`) ⇒ exit code 2 listing the accepted shape (#1625; it used to be silently treated as `30d`) | `30d` |
| `--limit` | Cardinality limit | `500` |
| `--warn-days` | Warning days before limit | `7` |
| `--tenant` | Filter to specific tenant | all |
| `--json` | JSON output | - |
| `--markdown` | Markdown output | - |
| `--ci` | CI mode: exit 1 if any critical risk found | - |

**Examples**

```bash
# Basic forecast report
da-tools cardinality-forecast --prometheus http://prometheus:9090

# Custom limit and warning days
da-tools cardinality-forecast --prometheus http://prometheus:9090 --limit 1000 --warn-days 14

# CI gate
da-tools cardinality-forecast --prometheus http://prometheus:9090 --ci
```

**Risk Levels**

| Level | Condition |
|-------|-----------|
| `critical` | Predicted to hit limit within `--warn-days` |
| `warning` | Growing trend but not yet reaching warning threshold |
| `safe` | Stable or declining trend |

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success (CI mode: no critical risk) |
| `1` | CI mode: critical risk found |
| `2` | Caller error: bad arguments, or no cardinality data obtained. The stderr tells the two cases apart (with `--json` stdout is empty for both, ⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): a `reason` used to): a failed Prometheus query (unreachable, non-2xx HTTP, `status` other than success, or an unparsable response — HTTP 200 but not JSON or not an object, e.g. a proxy returning HTML; or `success` in a shape that is not a matrix, e.g. no `data` or a row without `values` or `histograms`, [#3074](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3074) — no `data` used to be reported as `no_cardinality_data` (rc 2) and a row without `values` or `histograms` skipped (rc 0)) ⇒ one stderr line `Error: Prometheus query failed: <raw>` (#3065); a successful query with no `user_threshold` series ⇒ one stderr line saying no cardinality data was retrieved. `da-tools cardinality-forecast --prometheus <URL> --json \| jq -r '.reason // "ok"'` |

**Sample values** ([#3213](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3213)): every sample is read once, by the lib. A value it cannot read is a malformed answer, exit code `2` (`prometheus_query_error`). `+Inf` / `-Inf` / `NaN` are left out of the regression, and so is a sample whose timestamp is not finite (a server writing `Infinity` / `NaN` there; [#3159](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3159), it used to make the slope, R² and days to the limit NaN); how many were dropped is in `summary.non_finite_samples_dropped` of `--json` and in the text report. A tenant whose sample values are all non-finite is not listed; when that holds for every tenant the run is `no_cardinality_data` (`2`). A tenant with finite values whose timestamps are all non-finite is still listed, with `data_points` `0`. Finite values or timestamps so large that the regression itself overflows still give NaN results: the text report prints them, and `--json` exits `2` with stdout empty and one stderr line naming the value it cannot encode (`ERROR: the --json document cannot be written as JSON: <key>: nan is not a JSON number`).

### Tune — Observe baselines, recommend thresholds, edit conf.d

#### baseline

Observe metric time series, calculate statistics (p50/p90/p95/p99/max), produce threshold recommendations.

**Purpose**: Get reasonable initial thresholds when adding DB instances; decide threshold adjustments after load testing.

**Syntax**

```bash
da-tools baseline --tenant <name> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--tenant <NAME>` | Tenant ID |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--duration <SEC>` | Observation duration in whole seconds above 0 (`0`, a negative value or a fraction exits `2`; less than `--interval` takes no sample at all and exits `2` too, `--dry-run` included) | `600` |
| `--interval <SEC>` | Sampling interval in whole seconds above 0 (`0`, a negative value or a fraction exits `2`) | `15` |
| `--metrics <LIST>` | Comma-separated metric list (empty=all) | (all) |
| `-o, --output-dir <DIR>` | Output directory; both CSVs are written there (see Output below), created if missing | `baseline_output` |
| `--dry-run` | Only show metrics to observe, don't sample | false |
| `--prometheus <URL>` | Prometheus Query API URL. When the flag is not given, the tool reads (and checks) `$PROMETHEUS_URL` only when it queries Prometheus | `$PROMETHEUS_URL`, else `http://localhost:9090` |

**Output**

The statistical summary is printed to stdout; two CSVs are also written under `--output-dir`: `baseline-<tenant>-timeseries.csv` (raw samples) and `baseline-<tenant>-summary.csv` (one line per metric: min / max / avg / p50 / p90 / p95 / p99 and the recommended thresholds; when a sampling query was not answered, that line's `note` reads 「查詢失敗 N/M 次，本列不完整」 (queries failed N of M times, the line is incomplete), [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133); a point that was answered with a NaN / ±Inf value is left out of the statistics, and the `note` and stdout read 「N/M 個採樣點的值是 NaN／±Inf（序列有回應、但值不是數字），未計入統計」 (N of M points were NaN / ±Inf — the series answered, but not with a number — left out); when every point is, it no longer reads 「無有效資料」 (no valid data), [#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)). There is no single-file output flag; `--output` is not an abbreviation of `--output-dir` but an unrecognised argument (exit `2`, [#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)).

Metrics observed and the tenant key each suggestion goes to:

| Metric | Unit | Suggested key |
|--------|------|---------------|
| `connections` | % of max_connections (the tenant's busiest instance) | Compared with the `mysql_connection_usage_percent` platform default; no threshold value (see below) |
| `cpu` | % of limit (the tenant's highest container) | Compared with the `container_cpu` platform default; no threshold value (see below) |
| `memory` | % of limit (the tenant's highest container) | Compared with the `container_memory` platform default; no threshold value (see below) |
| `slow_queries` | per second (summed per cluster, highest cluster) | `mysql_slow_queries_rate` (warning only) |
| `disk_io` | KiB/s | No tenant key: no rule pack alert reads this measurement |

`cpu` / `memory` divide cAdvisor usage by the kube-state-metrics limit directly, the same arithmetic as the rule pack's `tenant:container_{cpu,memory}_percent:by_container`, so kube-state-metrics is required. A container without a limit (or with a limit of 0) gives no value (for CPU the rule pack falls back to node share there; baseline does not); the limits of init containers (native sidecars included) count. `connections` is connection usage (threads_connected ÷ max_connections, the same arithmetic as the rule pack's `tenant:mysql_connection_usage:percent`, #3778). `connections` / `cpu` / `memory` are bounded (100% means new connections are refused, OOMKill or throttling), so they are not given a p95×1.2 / p99×1.5 threshold: once p99 passes about 67% that formula yields a >100 threshold that can never fire. Instead they are compared with the platform default (read from scaffold; today `mysql_connection_usage_percent` 80, `container_cpu` 80, `container_memory` 85). If p99 is below the default, the report says the default fits and needs no override. If p99 has reached the default, it says the default would fire routinely, with the multiplier on the ceiling that would put p99 at 90% of the default (for `connections` raise max_connections or shrink the application's connection pool; for `cpu` / `memory` raise the limit). Other metrics print suggestions as `patch-config <tenant> <key> <value> --config-dir conf.d/`; a measurement with no tenant key prints only the observed value and the reason. ⚠️ The v2.9.0 image still has the old behavior: `cpu` is % of one core, `memory` is MiB, and every suggestion is spelled `mysql_<metric>` (`mysql_connections` is the retired absolute-count key, #3778). No alert reads `mysql_memory` / `mysql_disk_io` / `mysql_slow_queries`, and `mysql_cpu` is really the threads_running threshold (later renamed `mysql_threads_running`). Do not copy its patch-config lines on v2.9.0. <!-- image-caveat: v2.9.0 --> <!-- retired-key-mention: mysql_connections -->

**Examples**

```bash
da-tools baseline --tenant db-a --duration 1800 --interval 30 -o baseline_out
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success: every sampling query was answered |
| `1` | Only an uncaught exception (traceback) returns 1 — this command has no violation exit. ⛔ `--interval 0` (formerly `duration // interval` raising `ZeroDivisionError`) has exited `2` at parse time since #2966, and an unwritable output path has been `2` since #1789; neither lands here any more | <!-- datools-cmd-ignore: only a traceback gives 1, no exit to trace -->
| `2` | Caller error: a Prometheus query of any sample was not answered (unreachable, an HTTP error, an `error` status, a malformed answer) — the failed points are recorded as empty, the report and CSVs are still written, and stderr carries one `ERROR: Prometheus query failed for N sample(s)` line (it used to be `0`, [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)); none of the `--metrics` names is one the tool knows (the error lists the accepted ones), the required `--tenant` missing, arguments argparse rejects, or `-o/--output-dir` cannot be written (measured: the parent is a file; a CSV the tool must create inside it is already a directory) — one `ERROR: cannot …` line naming `-o/--output-dir`, no traceback (#1789) |

---

#### patch-config

Edits one threshold in a local conf.d, with a preview (`--diff`) or a direct write.

**Purpose**: change one key of one tenant in a conf.d checkout without editing the YAML by hand; the change then reaches the cluster the way every conf.d change does (review, commit, deploy). ⚠️ **It does not touch the cluster** ([#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477), [ADR-207](adr/207-configuration-split-into-immutable-configmaps.en.md)): deployed as shards there is no one ConfigMap to patch, and the shards are `immutable: true`; a cluster-side edit is also overwritten by the next deployment. The earlier direct cluster write, per-pod verification and rollback, `--namespace` / `--configmap` / `--exporter-*` / `--reload-timeout` / `--poll-interval`, and exit codes `3`–`7` are gone.

**Syntax**

```bash
python3 scripts/tools/ops/patch_config.py --config-dir <conf.d> [--diff] [--json] <tenant> <metric> <value>
```

`<value>` is a concrete value, `default` (delete the tenant's key) or `disable`. No kubectl and no cluster permissions are needed.

**Options**

| Parameter | Description |
|-----------|-------------|
| `--config-dir` | Required. The conf.d root (subdirectories included), read and written through da-guard; missing or not a directory is exit `2` |
| `--diff` | Preview only; nothing is written |
| `--json` | stdout carries exactly one JSON document; everything else goes to stderr |

**Which file**: the **one** tenant file whose `tenants:` declares the tenant (subdirectories included; whatever its name). When no file declares it, a concrete value creates `<tenant>.yaml` at the root (the tenant name must be a valid tenant id — [ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.en.md)'s DNS-1123 label — or it is refused, so a typo does not create a broken file); `default` then changes nothing (exit `0`). A cell whose text already equals the new value is not written either (it stays as written, type and spelling kept: typing `50` over `'50'` leaves a string), though the change still goes through `da-guard write`'s judgement. A tenant block left empty is kept.

**Reading**: scalars are taken as written, with no type conversion (`010` is `010`).

**Refusals (exit `2`, nothing written)**: two files declare the tenant (`reason: tenant_declared_twice`); a file that cannot be read may declare it too (`reason: tree_unreadable`, naming those files); `--config-dir` holds no config file at all (an empty directory; create `_defaults.yaml` or the first tenant with `da-tools scaffold` first); `--config-dir` holds a file that cannot be read or is not a conf.d (da-guard's verdict); the tenant file's `tenants:` or the tenant block is not a mapping; a change `da-guard write` refuses (`reason: write_refused`, next paragraph). A write that stopped half-way (`reason: partial_write`) also exits `2` but is not one of these: files may have changed, so check `git diff` first. A value the exporter cannot read and validation names can still be changed — changing it to a valid one fixes it — but a change that still cannot be read, or that worsens the tree (writing a retired key, say), is refused. The change touches only the one value: the file's other nodes, comments, flow style (`{k: v}`) and the spelling of every scalar (`010`, `12:30`, `!!float 1`, `~`) stay as written; only the layout is redone (2-space indentation, one space before a trailing comment, blank lines may go). Written values: a threshold is always a double-quoted string (`"50"`, `"70:critical"`, `"disable"`), which `validate-config` requires; only a reserved key (starting with `_`) keeps a canonical decimal (`50`, `0.5`) as a number. Writing the same number over an unquoted value counts as no change; add the quotes yourself.

**Reading and writing ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2)**: who declares a tenant, what its block holds and whether to write all come from `da-guard parse-tree`; the new text is Go's too: the file is changed by an edit (a new `<tenant>.yaml` by a create) through `da-guard write`, judged with the whole tree. No usable da-guard (`$DA_GUARD_BINARY` → `$PATH`) is exit `2`.

**`--diff`**: tells the file (`file`), what would be written (`after`) and whether anything would be written (`changed`, the same judgement as a write), judged by `da-guard write --dry-run`; nothing is written. **It does not show the value in effect now**: that is the exporter's to tell ([#1950](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1950)). For `default`, `after.state` is `key removed`; the value in effect after the deletion is not inferred.

**`--json`**: on success stdout is one `{tenant, metric_key, file, after, changed, status, written, affected_alerts}`: `file` is the path relative to `--config-dir` (`null` when nothing is written and there is no file), `status` is `dry_run` / `applied` / `no-op`, `written` says whether this run wrote the file, `affected_alerts` lists the alerts that read the key (`null` when that cannot be determined). On exit `2` stdout is empty and the reason is on stderr only ([#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)).

**Examples**

```bash
python3 scripts/tools/ops/patch_config.py --config-dir conf.d --diff db-a mysql_connection_usage_percent 100
python3 scripts/tools/ops/patch_config.py --config-dir conf.d --diff --json db-a mysql_connection_usage_percent 100 | jq .changed
python3 scripts/tools/ops/patch_config.py --config-dir conf.d db-a mysql_connection_usage_percent 100
git diff conf.d/   # review, then commit and deploy the tree
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Written, nothing to write (including `default` and a no-op where the text already matches), or the `--diff` preview |
| `2` | Caller error, **nothing written**: any refusal above, arguments argparse rejects, no usable da-guard. Exceptions: a write that stopped half-way (`partial_write`, the message says which file), or stdout failing after the write — in both a file may have changed, so check `git diff` |

#### threshold-recommend

Threshold recommendation engine — recommends optimal thresholds based on historical Prometheus P50/P95/P99 percentiles.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Usage**

```bash
da-tools threshold-recommend --config-dir <PATH> [--prometheus <URL>] [--tenant <NAME>] [--lookback <DURATION>] [--min-samples <N>] [--dry-run] [--json] [--markdown] [--export-patch]
da-tools threshold-recommend --generate-observed-map
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--config-dir` | Path to conf.d/ directory (required except with `--generate-observed-map`) | - |
| `--prometheus` | Prometheus Query API URL | `$PROMETHEUS_URL` or `http://localhost:9090` |
| `--tenant` | Analyze only this tenant (omit for all) | all |
| `--lookback` | Historical data lookback period | `7d` |
| `--min-samples` | Minimum sample count: both MEDIUM and HIGH need at least this many samples (see Confidence Levels below). May not be below `100`, else exit code `2` ([#2941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2941)) | `100` |
| `--dry-run` | Show PromQL queries without executing | - |
| `--json` | JSON output | - |
| `--markdown` | Markdown table output | - |
| `--export-patch` | Output an applyable conf.d override fragment (#720 STAGE-1); only keys with \|delta\|≥5%, HIGH/MEDIUM confidence and a mapping | - |
| `--generate-observed-map` | Regenerate the observed-map from rule-packs (#719); does not need `--config-dir` | - |

> **#720 STAGE-1 (`--export-patch`)**: emits a `tenants:`-rooted conf.d override (only keys with an actionable recommendation; within-margin / skipped keys are listed as comments). The operator reviews it, merges it into the matching `conf.d/<tenant>.yaml`, and opens a PR → the existing `backtest.yaml` CI posts the old-vs-new firing-count risk report (the STAGE-1 value basis). The tool does **not** edit conf.d in place (the heavier in-place ruamel round-trip is deferred — #721).
>
> **#2116 where values come from**: the tenants, their current values and which file each key belongs to come from `da-guard effective` (the same resolution as tenant-api's `/effective`, covering `_defaults.yaml`, platform-file `tenants:`, profiles and tenants in sub-directories). Keys the tenant's own file writes get the usual recommendation; keys inherited from a defaults / platform / profile file are listed separately as "Inherited, reference only", with their current value and source file only — not queried, no recommended value. `--export-patch` names the source file of each current value (`# was 60 (from tenant-a.yaml)`); an inherited key appears only as a comment with its current value and the file that owns it — writing it into the tenant's file would pin the tenant to that value. A tenant name or key that is not a plain name (outside `[A-Za-z0-9][A-Za-z0-9._-]*`, or `null`, which the exporter reads as no key; ids such as `010`, `true` or `2024`, which the exporter reads as written, keep their value line) gets no value line: its recommended and current values appear as a `(not written)` comment, and the tenant's file has to be edited by hand. A tenant file using a retired spelling (e.g. `mysql_cpu`) is looked up in the observed-map by its canonical spelling, from the exporter's rule (`da-guard key-spellings`), and the output keeps the spelling the file uses. Needs da-guard (shipped in the da-tools image; or set `$DA_GUARD_BINARY`); on failure the exit code is 2 and da-guard's stderr is passed on. The load warnings (da-guard's stderr, files taken as no tenant) come from the same `da-guard effective` run. A tenant-own key is compared not at the text its file writes but at the value the exporter serves for it over the whole day (`da-guard served-values --schedules-only`, [#3990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3990)): a value the exporter cannot read (e.g. `"abc"`) is compared at the value it serves instead, and a `<key>_critical` whose base is switched off for a while at the value it serves the rest of the day. These are not compared or queried and go to manual review (`force_manual`, the cause in `guardrail_reason`): a value written as a schedule (a recommendation can only be written back as one flat value, dropping its windows), one with `expires:` (the served value changes at the expiry instant, and a flat value written back would never expire), more than one value or severity served over the day, a severity other than the key's own tier (e.g. `"70:critical"` on a warning key), and a key served at no minute (its cause from `da-guard effective`'s `not_served`, and the parts of the day `/metrics` cannot be gathered in). The time of day the tool runs at changes nothing (only an `expires:` passing between two runs does: the config itself changes then); on a tree whose `/metrics` cannot be gathered this tool and `threshold-govern` run as usual, and the main gate refuses it (`da-guard`'s `metrics_not_gatherable`, validate-config's `guard_errors`). A `--config-dir` with no config file at all (an empty directory) exits 2 as well (da-guard refuses it).
>
> **#719 data source**: recommendations come from the observed recording rule each threshold key is actually compared against in its rule-pack alert (via `scripts/tools/ops/metric_observed_map.yaml`), NOT the configured `user_threshold`. Keys that are unmapped / version-aware / pending manual resolution are fail-loud skipped with a reason. The map records facts — the series each key's alert compares and the direction it compares in (lower-bound keys too, since [#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017)); whether to recommend is decided by `recommendation_mode`. A key compared with `<` must be classified in `_observed_map_lib.py` (`NOT_APPLICABLE_KEYS` or `LOWER_BOUND_RESOLVED`), or the drift-guard fails. The observed-map is produced by `--generate-observed-map` and guarded by a CI drift-check; a key an alert compares but the map lacks (a coverage gap) fails that check in CI. When the map is missing, unreadable or has no `keys`, `threshold-recommend` and `threshold-govern` exit 2 naming the file ([#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017); a missing or key-less map used to skip every key silently at exit 0, a broken YAML one gave a traceback). `--generate-observed-map` rebuilds a missing or key-less map; it never overwrites a map whose YAML is broken — fix or delete it first. Regeneration is **merge-preserve** (#916): a still-valid human-resolved `observed_series` survives rule-pack edits (an invalidated pick falls back to needs_review; a removed key is dropped), and the summary reports preserved/demoted/dropped counts with details on stderr WARN.
>
> **Every sample NaN / ±Inf, either direction** ([#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)): the series answered, but the window holds no finite value (a ratio is NaN while it is 0/0, say; `NaN > t` is false in PromQL, so the alert does not fire there). The key is `force_manual`, its reason `only non-finite samples (NaN / ±Inf) in the lookback window — the series exists but no threshold can be learned from it; manual review`, and `threshold-govern` lists it in the manual-review section. No series at all is still `no data points found` and is not routed to manual review — that is most often an observed-map or recording-rule problem. Both exit `0`.
>
> **How an upper-bound (`>`) recommendation is computed ([#2964](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2964))**: the direction is judged on the unrounded P95 (the P50/P95/P99 the report shows are rounded to 2 dp).
> - **P95 ≤ 0**: no recommendation (`recommended` is empty, nothing goes into `--export-patch` or into `threshold-govern`'s plan); the reason reads `P95 is non-positive (max in window X) — no recommendation`. A P95 of 0 is not necessarily idle — the current alert may have fired — so check the window max.
> - **P95 below current (tighten)**: the recommendation is `max(P95, half of current rounded up, the highest in-window point at or below current rounded up)`, capped at current. One round tightens at most 50%, and no point the current value did not fire on starts firing (one spike above current does not hold the tighten up), so backtest rates it LOW. When this floor holds the value, the reason starts with `tighten floored at …` and names which part held it. Rounding follows how current is written: a whole number for a whole-number current (including scientific notation such as `1e3`), otherwise current's own decimal places, at least 2 (`0.8` → 2, `0.001` and `1e-3` → 3); a current already at the smallest step of its precision (e.g. `0.001`) cannot be tightened and comes out as no change. A large tighten takes several rounds (a metric that is 94% zeros goes 30 → 15 → 8 → 4 → 2).
> - **P95 above current (relax)**: P99 instead, rounded **up** at that precision (relaxing to P95 still leaves ~5% of points over; rounding up keeps the recommendation from landing below current). The 5% change margin then measures the gap between P99 and current.
> - **Current value 0** ([#2997](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2997)): a 0 threshold means "alert on any positive value" and is often deliberate (e.g. `kafka_under_replicated_partitions`); a change relative to 0 has no defined percentage, so no value is recommended. With activity (P95 > 0) the key is `force_manual`, `recommended` and `delta_pct` are both empty, and the reason is `current threshold is 0 (fires on any positive value) — manual review; observed P99 X (rounded up to current's precision: Z), max Y` (Z is P99 rounded up to the precision above and can exceed the window max Y; the parenthesis is left out when it equals X); `--export-patch` lists it as a `(manual)` comment and `threshold-govern` lists it in the manual-review section, outside its plan. All-zero data falls under P95 ≤ 0 above.
> - A change under 5% is still no change.
>
> ⚠️ With `threshold-govern --min-delta-pct` at 50 or more, a -50% recommendation held by the "half" floor is filtered out by govern (not reported), while `--export-patch` still lists it.
>
> **#916 lower-bound (`<`) three states**: a lower-bound threshold (a hit-ratio / availability **floor**, where rot means LOWERING the floor) is no longer blanket-skipped but classified by code-level allowlists into three states:
> - **`percentile-lower`** (recommendable): an opted-in floor key (e.g. `db2_bufferpool_hit_ratio`) runs a dedicated **P5 floor engine** — bucket by complete UTC day, take the daily-P5, and `min(daily-median, pooled)` to resist contamination; 4-dp `ROUND_FLOOR` (floor so rounding never loosens); rot is measured in **miss-rate (complement space `1-value`)**. Guardrails in order: **relaxation (lowering the floor) is always `force_manual` — no magnitude exemption** → clamp (never tighten tolerated miss-rate below 25% of current) → a tighten within a 10%-miss margin is no-change. Thin samples or a current/candidate outside (0,1) are `force_manual` too.
> - **`not-applicable`** (by-design skip): expected-value invariants / topology floors (e.g. `kafka_broker_count`) — a percentile recommendation is meaningless, so governance treats it as complete and reports an INFO count.
> - **`needs_review`** (unclassified): a `<` key in neither allowlist, fail-loud pending manual classification.
>
> The mode is authority-guarded by the drift-check: a hand-edited map that stamps `percentile-lower` / `not-applicable` onto a non-allowlisted key is a hard CI error. **Lower-bound deltas are miss-rate** — the export-patch / governance tables tag them `+X% miss` so the direction is never misread. An estimator-divergence gate (pooled-P5's miss-rate ≥ 1.5× the daily-median-P5's) blocks the false auto-tighten when a recurring trough sits ABOVE current (otherwise a weekly false page) and defers it to a human.
>
> **Several clusters: computed per cluster, the most conservative value wins, and it must start no firing in a cluster the engine gave no value for** ([#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200), [ADR-401](adr/401-multi-cluster-deployment.en.md)): a threshold is one value per tenant while its alert fires per cluster. When the query answers more than one row, the percentiles and the recommendation are computed once per cluster (samples of different rows are never pooled), and the key is, in order:
> 1. **A cluster not measured → the key is not measured**: two or more rows with the same `da_cluster` (or all without the label) that **overlap in time** (usually an HA pair read without deduplication) are never added up. The key's `query_error` names the cluster and the labels the rows differ in (`da_cluster="east": 2 series at the same time that differ only in replica — …; query a deduplicated endpoint (one series per cluster)`), and its reason starts with `not measured:` — the same class as an unanswered query: the report is partial, the exit code `2`, and `threshold-govern` lists it under not measured. Point the tool at an endpoint that deduplicates. Rows of one cluster that **do not overlap in time** (a label changed once inside the lookback) are one series, one part after the other: joined in time order and computed as usual; with that one cluster only the output is what it is for a single row.
> 2. **A cluster routed to `force_manual` → the key goes to manual review** (the reason of the first such cluster by name). A lower-bound key with too thin a sample (fewer than 5 full UTC days, …) is in this class. A cluster whose lower-bound series is a constant `0` (an idle standby) is manual review too, with the reason `every sample is 0 (an idle cluster?) — no floor can be learned from it` rather than `check units`.
> 3. **No cluster recommends a value → none is recommended** (the reason of the first cluster that has samples). When no cluster has a finite sample and at least one has only NaN / ±Inf samples, the key goes to manual review as a single series does ([#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)), its reason ending `no cluster has a finite sample`.
> 4. **Otherwise** the candidate comes from the clusters that do recommend a value — the **highest** for an upper-bound (`>`) key, the **lowest** floor for a lower-bound (`<`) key. That already covers every cluster with a recommendation of its own: the engine's tolerance stands for each of them (a lower-bound P5 floor has about 5% of its own samples under it, exactly as for a single cluster) and nothing more is checked there. The candidate is then replayed only on the samples of **the clusters the engine recommended no value for** (it had no say on those) against the current threshold: it is adopted when it starts not one more firing step in them. **A cluster with no recommendation of its own does not block the key** (an idle cluster with P95 ≤ 0, a cluster whose samples are all NaN, a lower-bound cluster within margin); only its samples can:
>    - upper-bound key: when the candidate would start firing in a cluster (it has samples above the candidate and at or below current), the recommendation is **raised** to the highest such sample at or below current, rounded up in current's precision and capped at current (the engine's own no-new-firing floor). Example: current 100, prod recommends 50, a DR drill reached 80 → 80 (−20%); the reason is the candidate's own reason followed by `— held at 80 instead of 50: da_cluster="dr" has values up to 80 at or below current — no new firing (decrease 20.0%)` (what it already said is kept — why it is LOW for covering fewer than 24 hours, say). Raised to within 5% of current it is no change (the reason starts with `within 5% margin, no change needed —` and names the cluster).
>    - lower-bound key: when the candidate floor would start firing in a cluster (it has samples at or above current and below the candidate), **no value is recommended**; the reason is the candidate's own reason followed by `— not recommended: a floor of 0.97 would start firing in da_cluster="…" (N of its samples are at or above current and below it)`.
>
>    That is the direction both engines already treat as safe (the upper-bound one tightens no further than its no-new-firing floor and rounds a relax up; the lower-bound one takes the lower estimate, rounds down and never relaxes on its own). An upper-bound cluster within margin, or with a thin sample (LOW), **does** have a value and takes part in the highest-value pick; `confidence` is the weakest among the clusters that have samples (the reason names the cluster it came from when it was lowered), so one thin cluster makes the key LOW and keeps it out of the patch.
>
> The key's `p50` / `p95` / `p99` / `sample_count` are those of the cluster the candidate came from, and the reason ends with `[da_cluster="…" of N clusters: highest value]` (or `lowest floor` / `no cluster has a value to recommend` / `needs manual review`). The JSON gains four fields: `conservative_cluster` (the cluster the candidate came from), `held_by_cluster` (the cluster that raised or withheld the recommendation — always one with no recommendation of its own — else the empty string), `direction` (`>` or `<`) and `clusters` — one entry for **every** cluster, one whose samples are all NaN / ±Inf included (`sample_count: 0`, reason `only non-finite samples (NaN / ±Inf) in the lookback window`, [#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)): `da_cluster`, `measured`, `sample_count`, `p50`, `p95`, `p99`, `recommended`, `delta_pct`, `confidence`, `force_manual`, `reason`. The text report adds one line per cluster, reading `P95 …, delta …%` for an upper-bound key and `P5 floor …, delta …% miss` for a lower-bound one (whose numbers are a P5 and a miss-rate); the Markdown appends `per cluster: …` to the Reason cell, and every text carrying a cluster name (the main reason too) is escaped (the same rule as `backtest`). A key that was held back does not vanish from the governance loop: `--export-patch` writes its reason as a `(skipped)` comment and `threshold-govern` lists it in a "held back by one cluster" section (`held_by_cluster` in its JSON, present only when there is such a key); one raised and still past the gate is in the plan as usual. With exactly one row (with or without a `da_cluster` label) none of these fields exist and the output is what it was. ⚠️ **Numbers and exit codes change**: on a Prometheus that gathers several clusters the percentiles used to be computed over every cluster's samples together; **a single cluster queried through an HA endpoint that does not deduplicate** used to have both replicas' samples pooled (exit `0`) and is now not measured, exit `2`; the stderr line now reads `ERROR: N key(s) not measured (the query failed or was not asked once Prometheus stopped answering, or rows the da_cluster label does not tell apart); the report is partial` (it used to read `Prometheus query failed for N key(s)`). ⚠️ `--json`: a key not measured counts as unanswered as a whole (even when some of its clusters were measured — those are only listed in `clusters`); stdout is empty when every queried key went unmeasured.
>
> **Lower-bound lookback guidance**: a percentile-lower key needs **≥5 full UTC days**; the default `--lookback 7d` leaves only ~6 full days after dropping the two partial boundaries — marginal and fragile to scrape gaps, so **use `--lookback 14d` for lower-bound keys** (with fewer than 5 full days the engine `force_manual`s fail-loud rather than emitting garbage).

**Confidence Levels**

| Level | Sample Count |
|-------|-------------|
| HIGH | ≥ 1000 and ≥ `--min-samples` |
| MEDIUM | ≥ `--min-samples` (default and floor: 100) |
| LOW | otherwise |

Only finite samples count; NaN / Inf are dropped ([#2956](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2956)). Upper-bound keys also have a coverage floor: when their samples fall in fewer than 24 distinct UTC hours the key is LOW whatever its count (the reason says `data in N distinct hour(s) < 24`), and `threshold-govern` does not list it ([#2941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2941)). It counts hours covered, not the first-to-last span, so one stray early sample or two short stretches far apart do not pass for a day. Lower-bound keys are gated by "at least 5 full UTC days" instead. A LOW recommendation is still listed in the report, but it is not counted in `recommended_changes` and is never a `--export-patch` value line: it is written as a whole-line comment `# [tenant] (low confidence) key: recommended X, was Y, -Z% — <reason>`, to be judged and copied by hand if wanted ([#2969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2969)). The text report's heading reads `0/1 changes recommended, 1 low-confidence`, and `--json` gains a `low_confidence_changes` field in the summary and in each tenant. When a patch holds only LOW recommendations, the first line after its fixed header says how many low-confidence recommendations are listed below and that there is no value line to apply, instead of `no actionable recommendations`. This is the same confidence floor `threshold-govern` applies.

**Examples**

```bash
# Recommend thresholds for all tenants
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090

# Specific tenant, 14-day lookback
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --tenant db-a --lookback 14d

# Dry-run: show PromQL only
da-tools threshold-recommend --config-dir conf.d/ --dry-run

# JSON output
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --json
```

---

**A query not answered** ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)): when a key's Prometheus query is not answered (unreachable, an HTTP error, an `error` status, an answer that is not a readable matrix), that key carries `query_error` (the reason in `reason`) and no recommendation, and the other keys are recommended as usual; the report is still printed, `--json` gains top-level `status: "partial"` and `reason: "prometheus_query_error"`, `summary.query_errors` counts the keys not measured, stderr carries one `ERROR: N key(s) not measured (the query failed or was not asked once Prometheus stopped answering, or rows the da_cluster label does not tell apart); the report is partial` line (since [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200); it used to read `ERROR: Prometheus query failed for N key(s)` — rows of one cluster overlapping in time are not measured either, see "Several clusters" above), and the exit code is `2` (it used to be only `reason: query error: …` at exit code `0`). ⚠️ Once a query gets no reply (a timeout, unreachable) or an HTTP 5xx, no further key is queried: each gets `query_error` `not asked: Prometheus stopped answering earlier in this run (…)` and is not measured, instead of every key waiting out its own timeout; an answered error (a 4xx, an unreadable answer) affects that query only ([#4764](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4764)). Each `--json` key carries `queried`: `true` when its query was sent (answered or not), `false` for an inherited, unmapped, skipped or `--dry-run` key (a key not asked for the reason above is `true`). When no query that was sent got an answer, nothing was answered (a key never queried does not count as answered): `--json` leaves stdout empty, stderr reads `nothing was answered: <each tenant/key>`, and the exit code is still `2` ([#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)).

#### threshold-govern

Threshold governance report (#656) — runs `threshold-recommend`'s recommendations through a governance gate and lists the **rotten thresholds worth retuning**: tenant, key, current value, recommended value, delta and confidence, and the tenant file to change. **Read-only**: it never calls tenant-api, opens no PR and writes no file; the operator puts a recommended value into the tenant's file by hand.

> ⚠️ **Breaking** ([#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040), [ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) §4): the former write path (`--apply` opening per-tenant PRs through tenant-api), its CronJob and the `ThresholdGovernanceStale` alert are removed. `--apply`, `--tenant-api-url`, `--identity-email`, `--identity-groups`, `--auth-token`, `--auth-token-file`, `--throttle-seconds`, `--max-prs` and `--timeout` are no longer accepted (exit `2`); the `--json` document drops `applied`, `outcomes` and the write counts in `summary`.

When conf.d holds a path that da-guard's validation names, this tool refuses with `2` before reading anything, naming each one ([the shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Usage**

```bash
da-tools threshold-govern --config-dir <PATH> [--prometheus <URL>] [--min-delta-pct <N>] [--json]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--config-dir` | conf.d/ directory path (required) | - |
| `--prometheus` | Prometheus Query API URL | `$PROMETHEUS_URL` or `http://localhost:9090` |
| `--tenant` | Analyze only this tenant | all |
| `--lookback` | Historical lookback period | `7d` |
| `--min-samples` | Minimum sample count, same meaning as in `threshold-recommend`. May not be below `100` (exit `2`) | `100` |
| `--min-delta-pct` | Governance gate: a key is reported only when \|delta%\| >= this. Below `5` is exit `2` | `25` |
| `--json` | JSON output | - |

> **Gate**: only recommendations with \|delta\| >= `--min-delta-pct` AND confidence ∈ {HIGH, MEDIUM} are reported (never on a thin sample — anti-noise), and **`force_manual` is excluded** (a floor recommendation that would relax / is out-of-domain / has too thin a sample, an upper-bound key whose current value is 0, a key whose samples are all NaN / ±Inf, and a key whose recommendation raised are listed in the manual-review section instead). Recommendation logic and data source are reused verbatim from `threshold-recommend` (Day-N observed recording rule, #719).
>
> **Output**: one block per tenant with rotten thresholds, its heading naming the tenant file (relative to `--config-dir`, a sub-directory one included), then a `Key` / `Current` / `Recommend` / `Delta` / `Conf` table; the last line is `Summary: N tenant(s) / M change(s) need retuning. Nothing was written: set the values in each tenant's file by hand.`, with the manual-review and ungoverned counts appended to it. In `--json`, each `plans[]` entry has `tenant`, `source_file` and `changes[]` (`key`, `current_value`, `recommended`, `new_value` — the double-quoted string to put in the tenant file — `delta_pct`, `confidence`, `p95`, `reason`); `summary` has `tenants_actionable`, `changes` and a count for each category below.
>
> **#2116 only the tenant's own keys are governed**: only keys the tenant's file itself writes are listed (`source_file` is the file to change, the spelling is the file's). Keys inherited from a defaults / platform / profile file stay out of the plan and are not queried — they are listed as INFO only (the JSON `inherited` array and count).
>
> **#916 lower-bound integration**: a `percentile-lower` tighten recommendation (raising the floor) enters the plan through the gate as usual; `force_manual` (relax / domain / sample / estimator divergence) gets its own **manual-review section** (with `guardrail_reason` + miss delta), and `not-applicable` is listed as **INFO** (governance complete) — all counted in the summary, with `force_manual` / `not_applicable` arrays and counts in the JSON output. The governance table tags lower-bound changes with `+X% miss`. An upper-bound key whose current value is 0 (#2997) is listed in the manual-review section too, with its reason and no delta (`delta_pct` is `null` in the JSON).
>
> **`--min-delta-pct` space asymmetry**: this knob compares a **value-space** delta for upper-bound keys but a **miss-rate-space** delta for lower-bound keys — the same number is far more sensitive in one than the other (25% miss on a 0.95 floor ≈ 1.3% value). The `5.0` floor on `--min-delta-pct` is the upper-bound 5% value margin (the lower-bound no-change margin is 10% miss), so it is necessary but not sufficient for lower-bound keys. Use `--lookback 14d` for lower-bound keys.
>
> **Exit code**: `0` = a complete report, whether or not it lists rotten thresholds; `2` = a caller error (arguments, paths, no usable da-guard, an unusable observed-map) or a threshold not measured (next paragraph). This tool never exits `1`.

> **A threshold not measured** ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)): when the Prometheus query of any threshold went unanswered (unreachable, an error, or a response it cannot read), the report is partial: the text report gets a "not measured" section and a count in the Summary; `--json` gains a `not_measured` array and `summary.not_measured`, with top-level `status: "partial"` and `reason: "prometheus_query_error"`; stderr gets one line `ERROR: N threshold(s) not measured (the query failed or was not asked once Prometheus stopped answering, or rows the da_cluster label does not tell apart); the report is partial (first: …)` (since [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200); it used to read `ERROR: Prometheus query failed for N threshold(s)`), and the exit code is `2`. Not measured has two causes: the query went unanswered (including one not asked once Prometheus stopped answering, see `threshold-recommend`, [#4764](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4764)), or one `da_cluster` answered rows that overlap in time (an HA pair read without deduplication, see "Several clusters" under `threshold-recommend`); the text report gives each threshold's reason on its line, up to 300 characters (it used to cut at 80, which dropped the part saying which endpoint to query). Besides, a threshold measured in several clusters that one of them held back, and that is therefore not in the plan, is listed in a "held back by one cluster" section with `threshold-recommend`'s reason; `--json` gains a `held_by_cluster` array (`tenant`, `key`, `cluster`, `reason`) and `summary.held_by_cluster`, present only when there is such a threshold. The thresholds that were measured still enter the plan; when no threshold whose query was sent was measured, nothing was answered (one never queried does not count as answered): `--json` leaves stdout empty and stderr reads `nothing was answered: <each tenant/key>` ([#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)). Before, these thresholds were dropped silently, and an unreachable Prometheus printed "No thresholds need governance" with exit `0`.

#### explain-route

Routing merge pipeline debugger — shows the four-layer routing merge expansion per tenant (ADR-104): `_routing_defaults` → `routing_profiles` → tenant `_routing` → `_routing_enforced`.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

`overrides` and `routes` are not listed in the final merged result but under "Effective sub-routes" after it: every sub-route and receiver the generator actually renders, in match order (`overrides` → `routes`), plus the entries the generator skipped, each with its reason ([#2245](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2245)). Both lists come from the generator's verdict on each slot, the same source `test-notification` reads; when a tenant's main receiver is missing or refused, the generator renders no sub-route, and each `overrides` / `routes` entry is listed with a "main receiver not rendered" reason of its own ([#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076); before, nothing was listed when the main receiver was missing or refused). In `--json`, each tenant gains `sub_routes` and `skipped_sub_routes`; `final` is still the raw merged config. A duration Alertmanager does not accept is rendered as the platform default (and `--validate` fails); those lines are listed in a "Replaced by the generator" section (main route and sub-routes alike), under `replaced_values` in `--json`, apart from `skipped_sub_routes` — those entries are still rendered, with another value ([#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490)). `_routing_enforced` is listed as layer 4 only and is not merged into `final`: in the rendered config it is a **separate** `continue: true` route beside the tenant's, and does not replace the tenant's own receiver or timing ([#2293](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2293)).

**Usage**

```bash
da-tools explain-route --config-dir <PATH> [--tenant <NAME>...] [--show-profile-expansion] [--policy <FILE>] [--json]
da-tools explain-route --config-dir <PATH> --tenant <NAME> --trace [--alertname <NAME>] [--severity <LEVEL>] [--label <KEY=VALUE>...] [--base-config <PATH>] [--policy <FILE>] [--json]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--config-dir` | Config directory path | (required) |
| `--tenant` | Show only specified tenant(s) (repeatable). Any one the tree does not declare exits `2` (each one named on stderr, stdout empty under `--json`, no partial result; [#3431](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3431); it used to print a WARN, an empty list and exit `0`). A tenant that is declared (a key under `tenants:`, whatever its value) but that the generator renders no route for, such as an invalid id or a null body, is not absent: it is skipped with a line on stderr. `--show-profile-expansion` alone (without `--trace`) does not read this flag | (all) |
| `--show-profile-expansion` | Show all routing profile expansions and references | `false` |
| `--trace` | Trace mode: one alert's routing path as Alertmanager (`amtool`) decides it (requires `--tenant`; needs `amtool` on PATH) | `false` |
| `--alertname` | Alert name to trace (read only with `--trace`) | `GenericAlert` |
| `--severity` | Alert severity to trace (read only with `--trace`) | `warning` |
| `--label` | Extra alert label for the trace, as `KEY=VALUE` (repeatable; read only with `--trace`) | (none) |
| `--base-config` | Base Alertmanager YAML for the trace: the generated routing is put in by the same merge as `generate-routes`' output modes (the base is your own config, not a `generate-routes` output; its own routes are kept; read only with `--trace`) | built-in base (same as `generate_alertmanager_routes --validate`) |
| `--policy <FILE>` | Deployment policy file (the one `generate-routes --policy` takes, read by the same resolver, [#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)): what is listed and traced is what the generator renders under its `allowed_domains`; a refused receiver is listed under "Refused by the --policy allowed_domains" (`policy_refused` in `--json`, each with `source` / `status: POLICY_REFUSED` / `detail` / `remedy`), and a refused main receiver takes the tenant's whole route out. An unusable file or a `min_generator_version` newer than this tool exits `2` (the cause only on stderr, stdout empty under `--json`). A refused platform-enforced (`_routing_enforced`) receiver is listed there too (`source: _routing_enforced.receiver`). Without it nothing is applied and one `NOTICE` line goes to stderr; the exit code is unchanged, and `policy_applied` on each `--json` entry says which. `--show-profile-expansion` lists profiles, not receivers: it does not apply the allowlist and prints no NOTICE (an unusable file is still `2`) | (not applied) |
| `--json` | Output in JSON format | `false` |

The `--trace` alert labels are built from `--alertname`, `--severity`, `--tenant` and `--label`; an `overrides` `metric_group`, or a `routes` `match` key other than `alertname` / `severity` / `tenant`, can only be supplied through `--label`, otherwise the trace does not reach that sub-route. `--label` splits on the first `=` (the value may contain `=` and may be empty); a missing `=`, a key that is not a valid label name, a key of `alertname` / `severity` / `tenant` (use the matching flag instead), a repeated key, or `--label` without `--trace` are all rejected with exit code `2` ([#2264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2264)). `--alertname` / `--severity` without `--trace` are rejected with exit code `2` as well, even when the value given is the default ([#2926](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2926)).

Step 4 of `--trace` lists the effective inhibit rules (the assembled config as Alertmanager's loader reads it, matchers in its order, including the `--base-config`'s own rules) and does not evaluate whether the alert would be inhibited — that depends on which alerts are firing at the same time.

`--trace` needs `amtool`; the da-tools image bundles it since [#2294](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2294) (the v2.9.0 image does not). <!-- image-caveat: v2.9.0 -->

**Examples**

```bash
# Show routing merge expansion for all tenants
da-tools explain-route --config-dir conf.d/

# Show only specific tenant
da-tools explain-route --config-dir conf.d/ --tenant db-a

# Show profile reference map (which profiles are used by whom)
da-tools explain-route --config-dir conf.d/ --show-profile-expansion

# JSON output (for pipeline integration)
da-tools explain-route --config-dir conf.d/ --json

# Trace which receiver an alert carrying metric_group lands on (pass an overrides metric_group or a routes match key via --label)
da-tools explain-route --config-dir conf.d/ --tenant demo-tenant --trace --alertname HighConnectionCount --label metric_group=mysql_connection_usage_percent

# Use your own base Alertmanager config as the root (routes without timings inherit the root's)
da-tools explain-route --config-dir conf.d/ --tenant demo-tenant --trace --severity critical --base-config base-alertmanager.yaml
```

#### explain-keys

Explain a tenant's keys ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §9). For each tenant it lists every key of its config: the layer and file it comes from (`da-guard effective`), which readers read it (the exporter as measured by `da-guard served-values`; the route generator, the custom-alert compiler and Policy-as-Code as the reserved-key registry declares for that layer; a key a `_policies` rule that applies to the tenant names as `target` (or `when.target`) counts as read by Policy-as-Code: either #1231 spelling matches, a wildcard names no key, and a `_` key must be one the registry lists), the verdict and its severity, what a `disable` does (judged by resolving again without it) and the value as written. The verdict is the shared one every gate uses, judged over each tenant's whole day: a key some reader reads in any part of the day is read, only whether an `expires:` has passed is read at `--at`, and the time of day changes nothing ([#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)). What `/metrics` serves at one instant is `da-guard served-values --at`'s. The tools report what they can; whether a value is what you meant is yours to check with this output, and to pin in your own CI with `--assert`.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

```bash
da-tools explain-keys --config-dir <dir> [--tenant <name>...] [--at <RFC3339>] [--assert <file>] [--json]
```

**Main parameters**

| Parameter | Purpose |
|------|------|
| `--config-dir <dir>` | conf.d root (required) |
| `--tenant <name>` | Only this tenant (repeatable); default every tenant |
| `--at <RFC3339>` | Instant to read time-boxes (`expires:`) at; default now. The result does not change with the time of day: an `--assert` needs it fixed only when the expected file pins a value that expires |
| `--assert <file>` | Expected document (same shape as `--json`); any difference is exit 1, each printed on stderr (and in `assert_differences` with `--json`) |
| `--json` | Print one JSON document (schema `da-tools.explain-keys/v3`) on stdout |
| `--da-guard-binary <path>` | Path to da-guard; without it `$DA_GUARD_BINARY`, then `da-guard` on `$PATH` (shipped in the da-tools image) |
| `--timeout <seconds>` | Limit for each da-guard run (default 600) |

**Fields of each key** (`--json`: `tenants.<tenant>[]`) and of each `findings` entry: those of `da-guard key-verdict`'s per-key rows and findings (the `key-verdict` row of [§guard](#guard)); records such as schedule entries (`dead_entries`) are always objects ([#4077](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4077)). ⚠️ Breaking (v2, [#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)): v1's `served` (what `/metrics` served at `--at`) is gone; the verdict carries no field that holds for one instant only. `findings` is the deduplicated list of problems: one entry for the same problem in a platform file or profile, with the tenants it reaches. A `_` key in a profile that no reader reads in the profile layer is judged directly from the registry, not through tenants: one finding on that profile file, its reason the same whether or not a tenant binds the profile; with no tenant binding it, `tenants` is `[]` and the table prints `no tenant`; with `--tenant`, only findings reaching a named tenant are listed, so an unbound one is not ([#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)).

**The `--assert` file**: every tenant it lists under `tenants` lists all of its keys (one more or one fewer is a difference); each key is compared on the fields the file gives, so `key` and `verdict` alone pin only the verdict. Tenants it does not list are not compared. A field the document does not have (top level or in a key entry, e.g. a misspelt `verdcit`) or a key listed twice for one tenant is exit 2 — it would otherwise pass without comparing anything. A v1 expected file that pins `served` is exit 2 as well, saying the field is gone: delete it from the file; to pin the value served at an instant, use `da-guard served-values --at`. An expected file saved from v2 output carries the top-level `undecidable` (gone in v3, [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)): it is exit 2 as well, naming the field; delete that top-level field and the pins under `tenants` are compared as before, with no need to export again.

**Exit codes**

| Code | Meaning |
|------|------|
| 0 | Done; with `--assert`, the result matches |
| 1 | `--assert`: the result differs from the expected document |
| 2 | Caller error (`--config-dir` missing, one da-guard cannot list or holding no config file (`--config-dir` named, [#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)), no da-guard or da-guard failed, unreadable `--assert` file, unknown `--tenant`). stdout is left empty, the cause on stderr only (⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it carried `status: "caller_error"` and a `reason`) |

```bash
da-tools explain-keys --config-dir conf.d/ --tenant db-a
da-tools explain-keys --config-dir conf.d/ --tenant db-a --json > expected.json
da-tools explain-keys --config-dir conf.d/ --assert expected.json
```

---

### GitOps — Generate the merged Alertmanager config, snapshot and compare

#### generate-routes

Generate Alertmanager route + receiver + inhibit_rules from tenant YAML, merge them into a base config and emit the complete `alertmanager.yml` (or wrap it in a ConfigMap, or apply it to the cluster). The base is your own config (the source); the output is a separate product and is never written back over the source.

**Purpose**: GitOps configuration management; auto-generate alert routing and notification receivers.

**Migrated alerts: shadow and cutover (`_routing_migrated`, [#4277](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4277))**: the legacy alerts migrate-rule writes back carry `da_migrated="true"` (⚠️ Breaking: it was `component="migrated"`, [#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)). Every other platform route (Watchdog, custom isolation, synthetic probe, sentinel sink) carries `da_migrated=""`, so a migrated alert named `Watchdog`, or whose series carry `component=custom` / `sentinel` / `synthetic-probe`, is not taken by them; the inhibit rules the generator writes and those of the repo's own base carry `da_migrated=""` on the source too, so a migrated alert mutes nothing through them; an inhibit rule you wrote in your base whose source does not exclude it is refused under `--strict` (exit code 1), while without `--strict` it is kept after a WARN and a migrated alert can still trigger it. The generator puts a route at the fifth platform position (after the sentinel sink, ahead of the enforced NOC route) that takes them to the name-only `migrated-alerts-shadow`, which notifies no one: in the shadow period old and new rules run side by side, and one event must not page twice; the alerts stay visible (Alertmanager UI, the ALERTS series) for the shadow comparison. A tenant that sets `_routing_migrated: active` (in its file or in a root platform file's `tenants:`) is excluded from that route by `tenant!~`, so its migrated alerts route like its other alerts (its own route, the enforced NOC route, the root). Absent or null is `shadow`; any value but `shadow` or `active` (`yes`, `Active`, a boolean, a mapping) refuses the whole tree with exit code 1, finding kind `routing_migrated_invalid`. Cutover changes conf.d and a regeneration, never the rules, so an alert's label set is the same before and after. Do not write `da_migrated` in `_routing_enforced.match`: the route is still rendered, with a WARN (`routing_enforced_match_migrated`, never blocking, [#4368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4368)).

**Modes (exactly one, [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211))**

| Parameter | Description |
|-----------|-------------|
| `--validate` | Judges the tree and writes nothing (CI runs `--validate --strict`). Base: the built-in base (for the Alertmanager check only, see "Alertmanager validation" below) |
| `--output-configmap` | The merged config wrapped in a Kubernetes ConfigMap (GitOps PR flow). Base: `--base-config`, else the built-in placeholder base |
| `--output-alertmanager` | The merged config as a plain `alertmanager.yml` (BYO Alertmanager, or the Prometheus Operator's configSecret). Base: `--base-config`, else the built-in placeholder base |
| `--apply` | Merges into the cluster's Alertmanager ConfigMap and reloads (requires kubectl). Base: the ConfigMap's `alertmanager.base.yml` (on the first run its existing `alertmanager.yml`; see "`--apply`'s source" below) |

A run without a mode flag (only `-o`, only `--dry-run`, or nothing) is a caller error: exit 2, nothing produced. The former fragment (render) mode is gone: pasting the fragment after your own routes, as its header said, put the Watchdog heartbeat into your default channel and let custom and sentinel alerts page your NOC — the platform's four routes must come first, and a fragment cannot place them. ⚠️ The v2.9.0 image still has the old behaviour: without a mode flag it prints the fragment at exit 0, it has no `--output-alertmanager`, and `--apply` replaces `route.routes` whole <!-- image-caveat: v2.9.0 -->

**The merge (shared by the three output modes: `--output-configmap`, `--output-alertmanager`, `--apply`)**: output = merge(source base, conf.d). The base is **your own** Alertmanager config — the source, not an earlier output of this tool; the output is a separate product and cannot be used as a base again. Prometheus Operator works the same way: it reads the user's Secret and writes the merged result to another Secret, `<name>-generated`, never back. So the merge never has to tell the generator's part of a base from yours: the base's content is kept and this run's is added. After the merge `route.routes` is, in this order:

1. the four platform routes (Watchdog, custom-alert isolation, synthetic probe, sentinel sink) and the enforced NOC route(s) (`continue: true`) — first, so none of your routes can take their alerts;
2. the base's own top-level routes, in the base's order (except those to the four platform receivers, see the next paragraph);
3. the tenant routes.

With `{{tenant}}` enforced routing (one `platform-enforced-<tenant>` route per tenant), items 2 and 3 go under **one** matcher-less route to the base's root receiver, right after the enforced routes. Why: Alertmanager delivers to the root only when no child route matched, and an enforced route (`continue: true`) that matched counts — without this level a tenant with no tenant route would lose its root delivery. This level stands in for the root: it delivers only when nothing below matched, so an alert one of your own `continue: true` routes already delivered does not reach the root a second time. With the single `platform-enforced` route (its receiver without `{{tenant}}`) the level is not added and the tree is as before: an alert it matches has never gone on to the root. ⚠️ With the level, your routes and the tenant routes sit one level deeper in Alertmanager's route tree, so their group keys change: when this config is first loaded, alert groups that are firing are notified once more.

The base may define the five platform receivers (`watchdog-heartbeat`, `custom-alerts-firehose`, `synthetic-receiver`, `sentinel-sinkhole`, `migrated-alerts-shadow`); a definition fuller than the name alone wins (say, `watchdog-heartbeat` wired to your dead-man's switch through `url_file`), except `migrated-alerts-shadow`: it must stay name-only, and a base giving it an integration is exit 1 with nothing written (each event would page twice in the shadow period; cutover is conf.d's `_routing_migrated: active`). A top-level route of the base to one of those five receivers is taken to be the platform's and emitted once, in its canonical form, first (item 1 above). The receivers are the base's plus this run's; the inhibit rules are the base's plus this run's too, with no de-duplication. Only this tool writes the severity-dedup rules (**two** rules for every tenant: alerts carrying `da_cluster` pair within one tenant, `metric_group` and cluster, alerts without it within one tenant and `metric_group` ([#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)); the `_severity_dedup: disable` tenants are in both rules' `tenant!~` exclusion list; none when no tenant has dedup on): a base holding a severity dedup rule the route generator itself writes (either of today's two rules, the single global rule written between #3899 and #4097 with no matcher on `da_cluster`, or the per-tenant shape before #3899; compared as the generator's rebuilt matcher sets: a matcher's spacing, order, quoting, several matchers in one element and legacy `*_match` do not matter, but the `tenant!~` exclusion list must be written as the generator writes it (sorted, deduplicated)) ⇒ exit 1, nothing written or applied — it would reach the output as written and override conf.d's `_severity_dedup` (`disable` included); this is usually an older output passed back as the source (no output v2.9.0 wrote, `--apply`'s included, has the marker line) or a hand copy of the generator's rule. An inhibit rule the operator writes in the base is operator policy: the dedup guard does not judge it, even where it overrides `_severity_dedup` (`disable` included); the other invariants still apply (the Watchdog must not be inhibited, a tenant-triggered rule must not silence platform alerts, every `equal` label must be presence-gated). On `--apply` the message names the ConfigMap and its `alertmanager.base.yml` key: delete those rules from the cluster's source and run again ([#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899)). ⚠️ **Breaking**: the repo's own base (`k8s/03-monitoring/configmap-alertmanager.yaml`) used to carry two hand-written per-tenant dedup rules; an older copy of it used as the source (`--apply`'s cluster `alertmanager.base.yml` included) is refused — delete those two rules and run again.

**Source and output kept apart**: every output starts with a `# GENERATED by da-tools generate-routes …` comment line (Alertmanager ignores it). A base carrying that line ⇒ exit 1, nothing written or applied, and the message says it is this tool's output and asks for the source; `--apply` does the same with the cluster's source (either key). A base with a receiver named `tenant-*` or `platform-enforced*` (namespaces only the generator writes) is exit 1 too; why is under "Receiver names must be unique" below. An output with that line deleted and from a conf.d without any `_routing` / `_routing_enforced` (no generated receiver in it) is stopped by the dedup-rule check of the previous paragraph too (exit 1). ⚠️ Not closed: such an output without even a dedup rule (every tenant set to `disable`) is still accepted as a source — it holds nothing generated, so merging it again adds nothing. `-o`, `--findings-json` or `--secret-mounts-out` naming the `--base-config` file itself ⇒ exit 2, nothing written: written there, the source would be gone. The same holds between the files one run writes: any two naming one file ⇒ exit 2. "One file" is judged by the symlink-resolved path and by inode, so a symlink or a hard link to it counts; a path that is not a regular file (e.g. `/dev/null`) replaces nothing when written and is never one file with another. A destination that clashes is not written at all. `--findings-json` is otherwise written on every exit, but never onto a file that `-o`, `--secret-mounts-out`, `--base-config` or `--policy` on the command line names — whatever the mode, and also when the command line does not parse; stderr names the flag it clashed with; more than one output writing stdout (the config with no `-o`, an operator output given `-` or the file fd 1 already writes) is exit 2 as well. All of this is decided before anything is written ([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)). ⚠️ `-o` is always a regular file, never stdout: `-o -` and `-o /dev/stdout` are both exit 2 (see the `-o` row above, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)).

**Re-runnable**: when conf.d changes, run it again on **the same source**. Every run renders from the source, so a removed tenant leaves nothing behind. With no tenant left in conf.d, `--output-configmap` / `--output-alertmanager` still write (the source plus the platform routes), while `--apply` keeps "No tenants found" and applies nothing, so a wrong `--config-dir` cannot strip the cluster's routing.

**`--apply`'s source**: the cluster's ConfigMap gains a key, `alertmanager.base.yml`, holding the source; a ConfigMap `--output-configmap` writes carries the same key (the source it rendered from), so one deployed through GitOps can be `--apply`-ed later as it is. `--apply` renders from it and writes back `alertmanager.yml` (the output) and `alertmanager.base.yml` (the source); Alertmanager ignores the extra file. The first `--apply` (no such key yet) adopts the existing `alertmanager.yml` as the source; if that is already generated (its first line is the `# GENERATED by da-tools generate-routes` marker, or it holds `tenant-*` receivers), exit 1 and nothing is applied — put your source into `alertmanager.base.yml` first. ⚠️ Upgrading: an `alertmanager.yml` an older `--apply` wrote has no marker; from a conf.d without any `_routing` / `_routing_enforced` it holds no `tenant-*` receiver either, but it holds the dedup rules the older version generated, so the first `--apply` is exit 1 and applies nothing — put your own config (without dedup rules) into `alertmanager.base.yml` before that first run. To change the config, edit `alertmanager.base.yml` (or the source in git), not `alertmanager.yml`: the next `--apply` renders that one afresh from the source. **How `--apply` writes ([#3900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3900))**: it reads the cluster's ConfigMap back, replaces only its `alertmanager.yml` and `alertmanager.base.yml` keys, and sends it on stdin to `kubectl replace --field-manager=da-generate-routes` — the config is in no command-line argument (no argument-length limit); a `last-applied-configuration` annotation an earlier `--apply` or a client-side `kubectl apply` left is removed (`kubectl replace` would rewrite the whole object into it, and a large config would meet the annotation limit again; a later client-side `kubectl apply` then deletes nothing on its account, it only warns that the annotation is missing); the object's other labels, annotations and keys (a template Alertmanager loads through `templates:`, say) stay as they are; an object changed since it was read (another `resourceVersion`) is refused by the API server, not overwritten. When those two keys are managed by a tool other than kubectl (Argo CD, Flux, Helm, an operator, a kubectl plugin, …, read from the `managedFields` of `kubectl get --show-managed-fields`; no `managedFields` at all is refused too), it exits 2 naming that tool and applies nothing — change the source that tool reads, or suspend its sync of this object first. ⚠️ An object a CI job deploys by running `kubectl apply` itself is owned by kubectl, so it cannot be told apart. Values that would total over Kubernetes' ConfigMap limit (the object's other keys included, `binaryData` counted decoded) exit 1 and are not applied; an `immutable: true` ConfigMap exits 2 and is not applied.

**Migrating from the fragment mode (once)**: a config you pasted the fragment into holds `tenant-*` receivers and is refused. Delete what you pasted (the fragment's receivers, routes and inhibit rules) and keep your own original config as the source.

**How it reads conf.d** (ADR-203 step 4, [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)): always through `da-guard parse-tree` (yaml.v3), the exporter's own reading; an unquoted `yes` / `no` / `on` / `off` is a string. It needs da-guard: `$DA_GUARD_BINARY`, else `da-guard` on `$PATH` (the da-tools image ships one; in the repo, `make da-guard-build`); without one, or when it fails, the exit code is 2 and nothing is read — and the same when a file is nested so close to yaml.v3's limit (10,000 levels) that this tool cannot decode `parse-tree`'s JSON (measured: arrays nested 9,999 deep; 9,990 deep are read, and past the limit the file is a `syntax_error`). A file `parse-tree` cannot read (its `kind`: [ADR-203](adr/203-conf-d-is-parsed-once.md) §2) is skipped whole and the refusal names the `kind`. `validate-config`, `policy-engine`, `explain-route` and `notification-tester` read conf.d through the generator and need da-guard too.

**Syntax**

```bash
da-tools generate-routes --config-dir <path> {--validate | --output-configmap | --output-alertmanager | --apply} [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `--config-dir <PATH>` | Tenant configuration directory |
| A mode flag | Exactly one, see "Modes" above; none is exit 2 |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `-o, --output <FILE>` | Output to file. **Read only by `--output-configmap` and `--output-alertmanager`, and not together with `--dry-run`**; with `--validate` / `--apply` / `--dry-run` it is a caller error (exit 2), never a silent no-write (#1650). `-o` with no mode flag is exit 2 too. The file is replaced whole (a temporary file in the same directory renamed over it, so a reader sees the old file or the new one), mode `0600`; `-`, devices such as `/dev/stdout` and `/dev/null`, a FIFO, a directory, or the file this run's stdin / stdout / stderr is redirected to are refused before the run with exit 2, and an empty value (`-o ""`, typically an unset variable) at parse time (to print to stdout, leave `-o` out; for a file named `-`, pass `./-`). ⚠️ A file that cannot be replaced — its directory is not writable (non-root), someone else's file in a sticky directory, a single-file bind mount (`docker run -v file:file`, a k8s `subPath`) — is exit 2 and left as it was (mount the directory instead); another hard link to it keeps the old content; the existing file's xattrs are not kept ([#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | stdout |
| `--output-configmap` | Mode: the merged config as complete Kubernetes ConfigMap YAML | false |
| `--output-alertmanager` | Mode: the merged config as a plain `alertmanager.yml` (BYO Alertmanager, or the Prometheus Operator's configSecret). The same merge and the same checks as `--output-configmap`, without the ConfigMap wrapper; `--namespace` / `--configmap` with it are exit 2. ⚠️ The v2.9.0 image has no such flag <!-- image-caveat: v2.9.0 --> | false |
| `--base-config <FILE>` | Your own Alertmanager config (the source), which the generated routing is merged into; see "The merge" above. Not an output of this tool: a `tenant-*` / `platform-enforced*` receiver, or a severity dedup rule the generator itself writes, in it is exit 1, and `-o` naming the same file is exit 2. **Only `--output-configmap` and `--output-alertmanager` read it**; supplying it in any other mode is a caller error (exit 2), not a silent no-op. Read by Alertmanager's own loader (`da-read alertmanager`, [ADR-203](adr/203-conf-d-is-parsed-once.en.md) §12): it must be a complete config Alertmanager accepts, at least `route:` and the `receivers:` it names; `global:` / `inhibit_rules:` may be left out and fall back to the built-in ones; values are Alertmanager's reading (a duration in its spelling, `300s` is `5m`) | built-in default (**only when the flag is omitted**; a supplied value that is unreadable, refused by the loader (a missing `route:` included), or read with no `da-read` exits 2 rather than falling back). ⚠️ **Breaking**: a file without `route:` used to get the built-in route |
| `--dry-run` | Show preview without writing. **Read only by `--output-configmap` / `--output-alertmanager`**; not read by `--validate` / `--apply` (exit 2), and without a mode flag it is exit 2 too | false |
| `--validate` | Validate only, don't output. Any tenant file in conf.d that cannot be parsed → exit 1, with or without `--strict` (#1460). Once every other check passes, it also assembles the complete config on the **built-in default base** and hands it to Alertmanager's config loader (see "Alertmanager validation" below; #2260). It also reports the keys no reader reads: the shared verdict ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md); validate-config's `routes` row is this run), each line on stderr after `key verdict:`; in `--findings-json` they are `key_unread`, `key_disable_noop`, `key_disable_cascade`, `key_profile_not_judged`, `key_value_unread` (a reserved value its reader does not read, #3591), `key_dead_entry` (a schedule entry never served, #3502), `key_schedule_unread` (a reserved key written with a window or expiry its readers ignore, #3834), `key_series_collision` (two keys of one tenant giving one series, [#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198)) or `key_verdict_incomplete`. What the verdict says blocks (an error finding) and the line saying no verdict was given start with `ERROR:`, are `blocks: validate`, and make `--validate` exit 1; a fault of the da-guard binary itself (missing, stale, broken) exits 2, as validate-config does; warnings and notices are `blocks: never` ([#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)). It also prints the exporter's two checks on tenant keys (da-guard served-values' `key_checks`): a dimensional key whose `version` label fails the exporter's check (`key_version_label`) and a key in a retired spelling (`key_renamed`, #1231), also `blocks: never`. The generator words that line in a fixed form: the tenant, the check's kind, the metric name, the key (a key with labels always prints as its `<key:xxxxxx>` stand-in), for a renamed key the replacing metric name, then the exporter's fixed sentence for the kind; the key and label values as written never appear ([#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)). The generator itself no longer judges key names, so the output modes do not warn about an unknown key ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §11). A refused tree is not judged; the generator container does not judge inside the generator (it judges after the generator passes, see "Key verdict" below) | false |
| `--strict` | Report these as ERROR with exit code 1 (CI runs `--strict`): domain-policy (ADR-104) violations (WARN without it); a `routes[i].match` value or `overrides[i].alertname` / `metric_group` that yaml.v3 reads as a non-string (an unquoted `8`, `true`, `2001-12-15`, `~`, ...; #2431, #2906; `yes` / `on` / `1:30` are strings; fix: quote it. Without it a routes entry is skipped with a WARN and an override is rendered via `str()`, e.g. `alertname="True"`; a falsy one — `0`, `false` — counts as no matcher: the override is skipped and `--validate` fails on it too); a `group_by` element that is not a non-empty string (an unquoted `8`, `true`, ...), repeats a label, or is `...` alongside other labels (#2503; without it the element is dropped with a `WARN … skipping` and the rest rendered, no `group_by` at all when nothing is left); a tenant `_routing` that is neither a mapping nor a disabling string, or a `_routing_defaults` that is not a mapping (#2341; without it a `WARN … skipping`: the tenant renders no route / the level contributes nothing, and `--validate` fails too); on the `--apply` / `--output-configmap` / `--output-alertmanager` merge, an inhibit rule whose `equal:` label is not presence-gated (#1132, WARN without it); in the same three modes, a tenant without `_routing` whose page-mode custom alerts fall to a `custom-alerts-firehose` with no integration (#1211, see below; WARN without it, an explicit `_routing: disable` is not escalated); in the same three modes, a `watchdog-heartbeat` with no integration in your own base (`--base-config`, or the cluster's config under `--apply`; `watchdog_undelivered`, see below; WARN without it, never escalated on the built-in base) ⚠️ `--strict` does **not** include the credential refusal (`credential_plaintext` / `credential_unjudged`, [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)): only `--validate` (or validate-config) refuses it; `--output-*` and `--apply` print it and go on, `--strict` or not, so gate CI and BYO on `--validate`. | false |
| `--apply` | Mode: render from the cluster ConfigMap's `alertmanager.base.yml` (on the first run, without that key, from the existing `alertmanager.yml` — exit 1 and nothing applied if that is already generated), write back `alertmanager.yml` (the output) and `alertmanager.base.yml` (the source) and reload (requires kubectl); see "`--apply`'s source" above. Your own routes, receivers and inhibit rules in the source are kept. ⚠️ **Behaviour change**: it used to replace `route.routes` whole, so your own child routes in the cluster vanished; the v2.9.0 image still does <!-- image-caveat: v2.9.0 --> | false |
| `--namespace <NS>` | Namespace of the ConfigMap. **Read only by `--apply` / `--output-configmap`**; exit 2 in any other mode (`--output-alertmanager` included) | `monitoring` |
| `--configmap <NAME>` | ConfigMap name. **Read only by `--apply` / `--output-configmap`**; exit 2 in any other mode (`--output-alertmanager` included) | `alertmanager-config` |
| `--yes` | Skip confirmation prompt with --apply. **Read only by `--apply`**; exit 2 in any other mode | false |
| `--policy <FILE>` | **Path** to a policy YAML holding an `allowed_domains:` list (omit for no constraint). ⚠️ This takes a file path, not a comma-separated domain list; a value that cannot be read exits 2 (#1556); so does a file with no `allowed_domains` key (empty, comments only, misspelled key) or a list with a non-string entry — write `allowed_domains: []` to say "no constraint" explicitly (#1649). Optional `min_generator_version: "X.Y.Z"`: exit 2 when the da-tools that runs is older (or cannot read its own version) — raise the da-tools version; a value not of the form `X.Y.Z` is exit 2 too (#2901). The file may hold `allowed_domains`, `min_generator_version` and `shared_secrets` only; any other key exits 2, and a custom-rule lint key (`denied_functions` …) is pointed to `validate-config --lint-policy` / `lint --policy` — the lint policy is another file (⚠️ Breaking, [#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)). ⚠️ The v2.9.0 image still has the old behaviour | (unrestricted) <!-- image-caveat: v2.9.0 --> |
| `--secret-mount-root <PATH>` | When a receiver credential field is a `secretRef` ([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)) it is rendered as Alertmanager's `<field>_file: <PATH>/<secret-name>/<key>`: the tenant's own Secret is `da-<tenant>`, a shared one the `secret` of the `--policy` file's `shared_secrets` entry. It must be the absolute path where the Alertmanager container mounts the Secrets; a path that is not absolute, has a newline or a `..` segment exits `2`. It changes the rendered path only, never the verdict. The `--policy` file may add `shared_secrets: {<alias>: {secret: <name>, fields: [<full field path>, ...]}}` to list the Secrets that may be shared: `fields` holds full paths (`api_url`, `auth_password`, `http_config.basic_auth.password`; the header row is `http_config.http_headers.*.secrets[]`). ⚠️ BREAKING: a bare `http_config` makes the whole policy unusable (it used to open eight rows at once); a malformed one makes the whole policy unusable (exit `2`). On `auth_password` and the fields under `http_config` only the platform-wide `_routing_enforced` without `{{tenant}}` may use a shared Secret (its destination still passes `allowed_domains`, `follow_redirects: false`, no `proxy_url`; what may not be set is a proxy the config itself names, `proxy_url`; `proxy_from_environment: true` is allowed: it reads the Alertmanager pod's `HTTPS_PROXY` and related environment variables, which the platform deployer sets, and upstream refuses it together with `proxy_url` or `no_proxy`). Rules and the mount contract: [Notification routing](integration/notification-routing.en.md#keep-credentials-in-a-secret) | `/etc/alertmanager/secrets` |
| `--secret-mounts-out <PATH>` | Also write, as JSON to PATH (`schema: da-tools.secret-mounts/v1`, [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)), the Secret mounts the emitted config **actually reads**: `mount_root`, `mounts` (each Secret's `name` with the `keys` read from it, sorted by name) and `other_files`. The list is walked from the config written (read back the way Alertmanager reads it) — every `*_file` field, every `http_headers` `files` list and the top-level `templates` (a glob in the name segment ⇒ `other_files`; one only in the key segment ⇒ the name with no key) — so the `--base-config`'s own paths (e.g. `watchdog-heartbeat`'s `url_file`) are in it; a `<mount_root>/<name>/<key>` path goes to `mounts`, any other path (outside the root, or under it in another shape) to `other_files`, for the deployment to provide some other way. Names and keys only, never values. Read only by `--output-alertmanager` / `--output-configmap`, and not together with `--dry-run`; with `--validate` / `--apply` / `--dry-run` it exits 2. The same file as `-o`, `--findings-json` or `--base-config` (a symlink or hard link to it included) exits 2 (see "Source and output kept apart" below). Written after the config; written as an operator output (see "Output paths" above), and `-` exits 2 when the config itself goes to stdout (no `-o`); with `-o`, `-` moves the run's own messages to stderr so stdout carries the list alone (as `--findings-json -` does); both written to `-` is a second stdout output in one run, exit 2 with nothing written. On the Operator path, hand it to `operator-check --secret-mounts` to compare with the Alertmanager CR's `spec.secrets` (see [§operator-check](#operator-check)) | (not written) |
| `--findings-json <PATH>` | Also write the findings this run **prints** (each warning-stream and refusal line) as JSON to PATH; the shape is under "Structured findings" below. Read in every mode; written on every exit (refusals, caller errors, usage errors and exceptions included), as an operator output (see "Output paths" above: `-` is stdout, a failed write leaves the file empty), so PATH never keeps a previous run's document. stdout, stderr and the exit code are unchanged; a PATH that cannot be written exits 2 (#2766). ⚠️ The v2.9.0 image has no such flag <!-- image-caveat: v2.9.0 --> | (not written) |
| `--show-loader-reason` | When Alertmanager's config loader refuses (the gate of `--validate`, `--output-*` and `--apply`, and `--base-config` or the cluster's config on `--apply`), also print the loader's own reason. Off by default: that reason is Alertmanager's own text and quotes values written in conf.d (a proxy URL, a label name, a TLS version, …) as written, so by default a refusal only says the loader refused and names this flag ([#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)). For a person debugging locally; do not turn it on where the output is passed on to others (CI logs others read, a service). The generator container (`generator-service`) never passes it | false |

**Output**

Every mode first prints one stdout line, `Config files: N read, M skipped (<names>)` (#1460) — N / M come from the structured record, not from the stderr WARN lines; when M > 0 and a skipped file is a tenant file, the run produces nothing further.

**Hierarchical conf.d ([#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326))**: the whole tree is read (the exporter's walk rules: hidden directories skipped, a directory holding only a README contributes nothing), and a tenant at any depth gets a route. Semantics in [ADR-201 §9](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#9-routing-settings-are-inherited-level-by-level-along-directories): `_routing_defaults` comes from any root `_` file, then from the top level of the defaults carrier (`_defaults.yaml` / `.yml`) of every subdirectory on the tenant's path, a shallow merge per top-level key, deeper wins; `_routing_profiles.yaml` and `_domain_policy.yaml` may sit in a subdirectory and apply to that subtree only, with policies at every level judged additively. In **every mode** these exit 2 and produce and write nothing: `_routing_enforced` in any file below the root (an unselected defaults carrier excepted, see "One defaults carrier per directory" below); `receiver` or `overrides` written as null in a subdirectory level's `_routing_defaults`; one routing-profile name defined in two files (root `.yaml` beside `.yml` included). One tenant id declared by two tenant files exits 1 in every mode (`FAIL: N tenant(s) declared in more than one file`). A subtree policy whose `tenants:` names a tenant outside the subtree is an ERROR under `--strict` (exit 1) and a WARN otherwise; that entry is not enforced. The `tenants:` block of a platform file below the root is still read by no plane and only WARNs. `_routing_defaults` in a `_` file below the root that is not the defaults carrier is not read, and `--validate` exits 1 naming the file; a tenant entry with a null body (`t:` with nothing under it) counts as a declaration too. ⚠️ The v2.9.0 image reads the top level only: a tenant in a subdirectory gets no route, at exit 0 <!-- image-caveat: v2.9.0 -->

**One defaults carrier per directory ([#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906))**: when one directory (the root or any subdirectory) holds more than one defaults carrier spelling (`_defaults.yaml` beside `_defaults.yml`, or spellings differing in case), every plane reads one of them (`.yaml` first, the exporter's rule; [#1674](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1674)) and ignores the other whole. The generator prints, for each file not selected, `WARN: <file> is not read: … only <the file read> is read, on every plane (#1674); merge them into one file, skipping`; `--validate` (with or without `--strict`) exits 1 on it, so `validate-config`'s `routes` row is FAIL; `--output-configmap`, `--output-alertmanager` (`--dry-run` included) and `--apply` produce output as before, exit code unchanged; a write through tenant-api is therefore a 422 `GENERATOR_FINDINGS` until the two are merged. The generator does not open that file: whatever it holds (`_routing_enforced`, broken YAML) the result is the same, and no other finding is reported for it. The finding kind is `unselected_defaults_carrier`, the name of `da-guard parse-tree`'s `not_read` reason. Which file is not read is always parse-tree's `not_read`: a tool that walks the directory itself skips that file and names it — `check_routing_profiles` prints `skipped <N> file(s) no reader reads (da-guard parse-tree's not_read): …` on stdout. Fix: merge the two into one file. ⚠️ **Stricter**: such a tree used to print one multi-carrier WARN on stderr with `--validate` at exit 0; an unselected subdirectory spelling carrying `_routing_enforced` exited 2 in every mode, now only `--validate` exits 1. ⚠️ The v2.9.0 image does not report this, `--validate` exits 0: it reads both root spellings and no subdirectory at all <!-- image-caveat: v2.9.0 -->

**Tenant ids ([ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.en.md))**: a tenant id must be a DNS-1123 label — 1-63 lowercase letters, digits and `-`, starting and ending with a letter or digit (the rule is written once, as `definitions.tenantId` of `tenant-config.schema.json`). If conf.d declares even one invalid id (empty, upper case, `_`, `.`, a space, or longer than 63 characters), **every mode** (`--output-configmap`, `--output-alertmanager`, `--dry-run`, `--apply`, `--validate`, with or without `--strict`) exits 1 and writes or applies nothing; the message starts `FAIL: N invalid tenant id(s)`, names each id and cites the rule. The tenant is not merely skipped: skipping it would deploy a config without it, and its alerts would fall through to the root receiver, which in the shipped base is the empty `default`. Fix: rename the tenant; quote an all-digit id. ⚠️ The v2.9.0 image does not check tenant ids and renders them <!-- image-caveat: v2.9.0 -->

**Boolean and enum fields are judged by type and value only ([#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906))**: when one of the fields below has the wrong type or a value the generator does not know, **every mode** (`--output-configmap`, `--output-alertmanager`, `--dry-run`, `--apply`, `--validate`, with or without `--strict`) exits 1 and writes or applies nothing; the message starts `FAIL: N config problem(s) — nothing was generated, written or applied:` and prints one `ERROR (field type): …` line each, and `validate-config`'s `routes` row FAILs too. A boolean field takes a boolean only: `_routing_enforced.enabled` (null is refused too; leaving the key out still means not enabled), a domain policy's `constraints.require_critical_escalation`, a receiver's `send_resolved`, email `require_tls` and webhook `http_config.proxy_from_environment` (for the last four null means unset; a receiver is judged wherever it is written — a tenant's `_routing`, an `overrides` / `routes` entry, `_routing_defaults`, a routing profile, `_routing_enforced` — and a profile no tenant references is judged too). A quoted `"true"`, `"yes"` or `"off"` is a type error and is no longer turned into the boolean it spells. A tenant's `_severity_dedup` is read by the exporter ([#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621)): once the whole tree is read, the generator asks `da-guard served-values --config-facts` once (the custom-alert delivery check reads the same answer, [#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)), and each tenant's mode is the exporter's own merge (a platform file's `tenants:` entry is the default, the tenant file overrides it, `~` deletes the platform's value) and words (`enable` / `enabled` / `on` / `true`, `disable` / `disabled` / `off` / `false`, trimmed, any case; a boolean; null is the default, enable) — the generator keeps no word list of its own; a subtree `_defaults.yaml` and a profile do not carry the key, so they change no mode. A value the exporter does not read (`"no"`, `"yes"`, `""`, a number; in a tenant file or a platform `tenants:` entry alike) used to be read as enable and is now refused; so is a value written with a schedule (`{default: …, overrides: […]}` or with `expires:`) — a reserved key has no schedule and the exporter reads the `default` alone. Every run compares the tenants the generator and the exporter load (less the invalid ids the generator refuses itself and the entries that are not mappings, which it does not load); when they differ, exit 2, the message naming the tenants only one side has and the files the exporter drops, if any; a `da-guard` that is missing, older than this tool (no `severity_dedup` fields) or failing is exit 2 too. ⚠️ The v2.9.0 image still reads it with the generator's own word list and compares no tenant sets <!-- image-caveat: v2.9.0 -->. An unquoted `enabled: yes`, `send_resolved: off` or `_severity_dedup: no` is refused too: the generator reads yaml.v3 through `da-guard parse-tree`, where they are strings. `group_by` takes a list or null only ([#3284](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3284)): a string (`group_by: alertname`), a number, a boolean or a mapping is refused and is never read as a one-label list — the generator used to treat it as not written, so the route had no `group_by` and inherited its parent's grouping, at exit 0 even under `--strict`. Every place the generator reads `group_by` is judged: a tenant's `_routing` (tenant file and a root platform file's `tenants:` block) — main route and `overrides` / `routes` entries —, every level's `_routing_defaults` — main route and `overrides` entries —, a routing profile (with its `overrides` / `routes` entries, judged even when no tenant references it), and `_routing_enforced`. null still means not written (the parent's applies) and `[]` still renders no `group_by`; for the list's elements see the `--strict` row (#2503). Fix: write `group_by: [alertname]`. The finding kind is `routing_enforced_enabled_invalid`, `domain_policy_unusable`, `invalid_receiver_field`, `severity_dedup_invalid` or `routing_group_by_invalid` (`group_by`), by field. A domain policy that cannot be enforced as written refuses the whole tree by the same rule ([#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)): every case reported as `domain_policy_unusable`, judged in one place — the policy or its `constraints` is not a mapping; `tenants` is not a list or holds an entry that is not a tenant id; `forbidden_receiver_types` / `allowed_receiver_types` / `enforce_group_by` is not a list, or `enforce_group_by` holds an entry that is not a non-empty string (the rule for a `group_by` entry; a mapping entry used to stop the generator at rc 2); a receiver-type list holds an entry that is not a receiver type the generator renders (`email`, `pagerduty`, `rocketchat`, `slack`, `teams`, `webhook`; a misspelt `webhok`, `opsgenie`, an unquoted `yes`, `1`, `~`, a mapping all count); `max_repeat_interval` / `min_group_wait` does not read as a duration (`banana`, `-1h`); `require_critical_escalation` is not a boolean; the whole `_domain_policy.yaml` cannot be used (a syntax error, not UTF-8, a top level or `domain_policies:` that is not a mapping); a `domain_policies:` block in a file other than `_domain_policy.yaml` / `.yml` (`_defaults.yaml`, a tenant file, any other `_` file, at any depth; [#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)) — that block is never read whatever it holds; the message names the file and says to move the block into the `_domain_policy.yaml` of the same directory (one in a subdirectory applies to that subtree only), and it used to be blocked under `--strict` only, a single WARN line otherwise. The message names each cause and its fix. Except for `require_critical_escalation`, these used to block under `--strict` only: without it the constraint, the policy, or every policy of the file was silently off at exit 0; a misspelt allowed type made every receiver a violation without saying the list itself was wrong. Null takes effect as nothing and is accepted, as the schema allows: a null policy, `constraints` or constraint value is no constraint, `tenants: null` applies the policy to no tenant, and a `domain_policies:` with no value is no policy (those two used to be judged unusable). Fix: write a boolean as an unquoted `true` / `false`, `_severity_dedup` as `enable` or `disable`, and correct a domain policy as each message says. ⚠️ The v2.9.0 image still accepts these forms <!-- image-caveat: v2.9.0 -->

**Routing blocks take no file-reference key ([#3257](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3257))**: when a tenant `_routing`, a routing profile, `_routing_defaults` (its dropped `routes` included), `_routing_enforced`, or routing written where no reader reads it (under `defaults:`, a threshold profile's `_routing`) has, anywhere in the block (receivers, every level under `http_config` and header names included; only the label names under `match` are not judged), a key ending in `_file` or `_ref` or a key named `files` (`bearer_token_file`, `basic_auth.password_file`, `tls_config.key_file`, `oauth2.client_secret_ref`, the `files` list of `http_headers`, …), **every mode** exits 1 and writes or applies nothing — the same refusal as the paragraph above (`ERROR (field type): … sets '<path>': a key ending in _file or _ref, or a 'files' list, …`): such a key makes Alertmanager read a file inside its own container or look for a secret manager it does not have. The check is a rule on the key name, not a list of fields; the schema states the same rule as `definitions.fileReferenceKey`. Write the credential's value itself; the platform's own credentials go on the platform's own receivers in `--base-config`, which this rule does not read. Separately, when the `global` section of `--base-config` sets a credential a receiver inherits — any `smtp_auth_*` (an email receiver without auth inherits it and sends it to the smarthost the tenant names) or `basic_auth` / `authorization` / `bearer_token` / `bearer_token_file` / `oauth2` under `global.http_config`, or an `http_headers` header there with a non-empty `secrets` / `files` list (a receiver without `http_config` inherits it and sends it to the tenant's URL) — `--output-configmap` exits 1 before reading conf.d and writes nothing, and `--apply` exits 1 on the cluster's config and applies nothing. To migrate, move the credential onto the platform's own receivers in the base config (for example the platform's email receiver carries its own `auth_password`) and keep no inheritable credential in `global`. A TLS client certificate and key (`tls_config`, `smtp_tls_config`) are not refused: the private key only proves the certificate's identity in the mTLS handshake and is never sent. ⚠️ The v2.9.0 image checks neither and renders as before <!-- image-caveat: v2.9.0 -->

**An override group no shipped rule pack carries ([#3692](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3692))**: when `overrides[i].metric_group` is the `metric_group` of no shipped rule pack alert, `WARN: <tenant>: override[i] metric_group str '<value>' is the group of no shipped rule pack alert …` is printed (finding kind `unknown_override_metric_group`); the route is still rendered, and neither `--validate`, `--strict` nor `validate-config` exits 1 on it: the value may come from your own rules (`migrate_rule` output, a pack of your own). A value starting `slo_` is a custom alert's SLO alert and is not reported. When a shipped group is renamed (such as `liveness` to `mariadb_liveness` / `mongodb_liveness`), an old value left in an override is this line.

**Keys the generator does not read ([#2960](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2960))**: a tenant `_routing`, a routing profile, `_routing_defaults` (root and directory carriers), `_routing_enforced`, and the receivers, `overrides` entries and `routes` entries' receivers under them are read for a fixed set of keys (`receiver`, `group_by`, `group_wait` / `group_interval` / `repeat_interval`, `overrides`, `routes`; an override also `alertname` / `metric_group`; `_routing_enforced` also `enabled` and `match`, but not `overrides` / `routes`; a receiver the fields of its type). Any other key — an Alertmanager field such as `continue`, `mute_time_intervals`, `active_time_intervals` or `matchers`, or a typo such as `recevier` or `enabeld` — leaves the output exactly as if it were absent, so each one is named in a `WARN: <where>: '<key>' is not read by the route generator (…)` line with what kind of field it is or a "did you mean" hint; `--validate` and `validate-config` exit 1 on that line, while `--output-configmap`, `--output-alertmanager` (`--dry-run` included) and `--apply` still write and keep their exit code. Keys are read as written (`1:` and `on:` count), a null key does not; nothing under `http_config` is looked at — it is passed to Alertmanager as written. The key sets are what the generator reads, and the JSON schema is pinned to the same sets; the finding kind is `routing_key_ignored`. da-guard does not judge these keys: a tree with routing content is only listed as undetermined evidence (exit 4). A write through tenant-api is judged by the generator and answered with 422 `GENERATOR_FINDINGS`; a `_routing*` key the generator does not read, written directly, is refused by the key verdict (400). A `routes` entry's own keys are still that entry's check (the entry is skipped). Keys starting with `_routing` are judged by exact name too ([#2983](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2983)): a tenant's config is read for `_routing`, `_routing_profile` and `_routing_migrated` only, the top level of a `_` file for `_routing_defaults` and `_routing_enforced` only; any other `_routing*` key — a misspelt `_routing_profle` or `_routing_defualts`, a `_routing_defaults` in the wrong place (in a tenant), or the flat `_routing_receiver_type` that is no longer read — prints `WARN: <tenant or top level in <file>>: '<key>' is not a key the route generator reads (…)`, with the same verdict as above. A spelling that does not start with `_routing` (`_routng`) is reported by the shared verdict (the `key verdict:` line, reason `unregistered`) at level error, which blocks: `--validate` exits 1. ⚠️ The v2.9.0 image names none of these keys and `--validate` exits 0 <!-- image-caveat: v2.9.0 -->

**`_routing_enforced.match` takes a list only ([#2989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2989))**: `match` is a list of Alertmanager matcher strings (`['severity="critical"']`). Written as the `routes[i].match` mapping (`{severity: critical}`), a single string, a number or a boolean, or as a list with an element that is not a non-empty string (as yaml.v3 reads it: `[1]`, `[~]`, `[true]`, `['']`, `[{severity: critical}]`), the `_routing_enforced` block is not enabled: no enforced route is rendered (none is expanded for the `{{tenant}}` shape either), the generator prints `WARN: _routing_enforced in <file>: 'match' must be a list of Alertmanager matcher strings … skipping`, and `--validate` and `validate-config` exit 1; `--output-configmap`, `--output-alertmanager` (`--dry-run` included) and `--apply` still write and keep their exit code, and this block then produces no NOC route (rather than one that receives everything), so always run `--validate` before deploying. A disabled block (`enabled: false`) is not judged. An enabled `_routing_enforced` in an earlier root `_` file (name order) stays in force. Omitting `match` or writing null still means no matcher. Before, such a `match` was dropped without a word and the NOC route received every alert. ⚠️ The v2.9.0 image still drops it silently and `--validate` exits 0 <!-- image-caveat: v2.9.0 -->

**Duration syntax ([#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490))**: `group_wait` / `group_interval` / `repeat_interval` (tenant `_routing`, overrides, `routes` entries, `_routing_defaults`, `_routing_enforced`, routing profiles) are read the way Alertmanager reads them — whole numbers with units, largest unit first, each unit at most once (`y`, `w`, `d`, `h`, `m`, `s`, `ms`), or a bare `0`; the rule is written once, as `definitions.duration` of `tenant-config.schema.json`. `1h30m`, `90m` and `1d` are used (then clamped by the guardrails); a fraction (`1.5h`), units out of order (`30m1h`) or repeated (`1h1h`), `ns` / `us`, a sign, surrounding spaces or a value past about 292 years makes Alertmanager refuse the whole config, so the generator renders the platform default in its place and prints `WARN: … invalid <param> '<value>' …`, and `--validate` and `validate-config` exit 1 on that line; the output modes and `--dry-run` still write (with the default) and keep their exit code. ⚠️ The v2.9.0 image turns `1h30m` into the platform default and hands `1.5h` to Alertmanager verbatim, `--validate` exiting 0 either way <!-- image-caveat: v2.9.0 -->

**Credentials are not taken written out (BREAKING, [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) ⑤-b)**: wherever **the value a file writes** (not the merged one) is a credential written out — a value in a field that takes only a reference (slack `api_url`, pagerduty `service_key`, email `auth_password`, the webhook `http_config` credentials, …), userinfo in a webhook `url` or a proxy `proxy_url`, a `proxy_connect_header` at all — one line `ERROR (credential): <file>: <place> …` is printed per place (kind `credential_plaintext`, with the category `needs_reference` / `userinfo` / `proxy_credential`, never the value). A receiver the judgement cannot read (a `type` that is no receiver type, a receiver that is not a mapping, an `overrides` / `routes` that is not a list or an item of one that is not a mapping, any receiver-shaped value in a routing block at a place the walk does not read, reason `not_walked`) is one line too (kind `credential_unjudged`); in a tenant's own `_routing` the render reports these shapes too (`unknown_receiver_type`, …), so one place may get two lines. A `_routing` at a file's top level (no plane reads it) is judged too. A profile no tenant binds, an overridden `_routing_defaults` and a place no plane reads are judged the same. Under `--validate` the exit code is `1`; the render-only modes write their output and keep their exit code. The table and the replacements (proxy authentication through Alertmanager's `HTTPS_PROXY`, the tenant writing `proxy_from_environment: true`): [Notification routing](integration/notification-routing.en.md#keep-credentials-in-a-secret); to migrate: [`migrate-credentials`](#migrate-credentials).

**Structured findings (`--findings-json`, [#2766](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2766))**: the top level holds `schema` (`da-tools.findings/v1`), `generator_version` (the da-tools version, null when unreadable), `config_dir`, `exit_code` (the exit code the run actually ends with), `validate` / `strict` (whether the run had that flag; some `blocks: strict` findings are produced only under `--strict` (`domain_policies:` written in a file the generator reads no policy from, for one — [#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)), so their absence without the flag is no evidence; a domain policy violation is listed as a WARN either way) and `findings`. Each finding carries `kind` (a stable snake_case id, spelled as the kind of the same meaning in the [§guard](#guard) table — that table keeps the routing kinds as definitions only, da-guard no longer emits them; a `_routing_profile` naming an undefined profile is still `unclassified`, not the table's `unknown_routing_profile`; `unclassified` means not classified yet, so only its text can be relied on), `severity` (the SARIF level: `error` / `warning` / `note`), `blocks` (when it fails the generator: `always` in every mode, `strict` under `--strict`, `validate` under `--validate`, `never`), `tenant` / `policy` / `file` (relative to `--config-dir`) / `field` (null when not known) and `message` (the printed line, leading indentation stripped). A blocking finding whose `tenant` is null affects the whole config, not "no tenant". Only warning-stream and refusal lines this run printed are listed (a few WARN lines the loader prints directly are not): a refused run lists its refusal, and the errors `--validate` prints a second time are not repeated. The one exception is `run_failed`: when the exit code is non-zero but no finding blocks in this run's mode (an Alertmanager rejection, a refused assembly, a caller error), the document adds that one finding itself (`error`, `always`) and the reason is in stderr, so a reader of the findings alone never takes a failed run for a pass. ⚠️ The v2.9.0 image has no such output <!-- image-caveat: v2.9.0 -->

**Alertmanager Mode** (`--output-alertmanager`):
The complete merged `alertmanager.yml` (global, route, receivers, inhibit_rules), ready for your Alertmanager to load.

**ConfigMap Mode** (`--output-configmap`):
The same merged config as complete Kubernetes ConfigMap YAML, applied with `kubectl apply --server-side` (a client-side `kubectl apply -f` stores the whole object in the `last-applied-configuration` annotation, so a large ConfigMap hits Kubernetes' annotation limit; the generator WARNs when it is over. In Argo CD, turn on the `ServerSideApply=true` sync option). Values that total over Kubernetes' ConfigMap limit exit 1 with nothing written ([#3900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3900)).

**Alertmanager validation (#2219, #2260, #3689, #3793)**: `--output-configmap`, `--output-alertmanager`, `--apply` and `--validate` go through **one** gate: Alertmanager's own config loader (`da-read alertmanager`: Alertmanager's `config.Load`, at the version the deployment manifest's Alertmanager pins). Its refusal exits 1 and nothing is written or applied; no verdict (no `da-read`, or one that cannot run) exits 2; on acceptance one `Alertmanager's config loader (da-read) accepted …` line goes to stderr. Whether `amtool` is on PATH does not change the verdict: this tool does not run `amtool check-config`. The template files the config's `templates:` globs match are read by the Alertmanager container from its own filesystem; this tool does not parse them. ⚠️ By default a refusal by the loader prints one fixed sentence (`refused by Alertmanager's config loader (its reason is not printed: …)`) and names `--show-loader-reason`, not the loader's reason: that reason is Alertmanager's own text and quotes the values you wrote (e.g. `http_config.proxy_url`, a `group_by` label name), and that field may be a credential in the wrong place; to see the reason, re-run locally with `--show-loader-reason` ([#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)). ⚠️ **Breaking**: before, the loader's reason was printed by default (with only the value a yaml.v2 type error quotes left out). `--validate`, once every other check passes and before it prints `OK`, puts the generated config, assembled on the **built-in default base** (not your `--base-config` — `--validate` never reads it), through this gate, so `--validate` and `--output-*` reach the same verdict on the same config (e.g. `http_config.follow_redirects` written as a string, or `oauth2` without `client_id`, exits 1 in both). A passing `--validate` says nothing about your own base — run `--output-alertmanager --base-config` (or `--output-configmap --base-config`) for that. ⚠️ The v2.9.0 image has no `da-read`, and its `--validate` does not go through this gate <!-- image-caveat: v2.9.0 -->

**WARN when the root receiver has no integration (#2660)**: when the `alertmanager.yml` that `--output-configmap` / `--output-alertmanager` / `--apply` is about to write / apply has a root route whose receiver has no non-empty `*_configs` (or names no defined receiver), stderr gets one line `WARN: the root route's receiver '<name>' has no integration …` — alerts no child route claims (platform self-monitoring alerts included) end there and notify no one; see [The platform's own alerts](integration/alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts) for wiring them. What is judged is the `--base-config` root receiver (without it, the built-in base's empty `default`, so the default run always prints it), or the cluster's under `--apply`. Advisory only: not an error, not escalated by `--strict`, exit code unchanged; `--validate` never prints it. ⚠️ The v2.9.0 image does not print it <!-- image-caveat: v2.9.0 -->

**Reported when page-mode custom alerts cannot be delivered (#1211)**: a custom alert's `mode` defaults to `page`, but only a tenant with a child under the `component="custom"` isolation route (one with an effective `_routing`) gets delivery; every other tenant's custom alerts fall to `custom-alerts-firehose`. The generator reads, through da-guard served-values, the page-mode custom alerts the exporter **actually serves** for each tenant (rejected, duplicate and switched-off entries do not count, nor does `mode: silent`), and for each tenant that has such alerts but no child prints one line `… page-mode custom alert(s) (…) get no delivery route under the component="custom" route …`; in `--findings-json` it is `custom_alert_undelivered` (with `tenant`). `--output-configmap` / `--output-alertmanager` / `--apply` also look at whether the firehose in the config about to be written / applied has an integration (judged as in the paragraph above: a non-empty `*_configs`; the `--base-config` one, without it the built-in base's name-only one, the cluster's under `--apply`): if it has, nothing is reported; if not, a WARN, escalated by `--strict` to ERROR with exit code 1 and nothing written / applied (`blocks: strict`). A tenant's own `_routing: disable` is a deliberate opt-out: still a WARN, never escalated by `--strict` (`blocks: never`). `--validate` assembles no config and cannot see the firehose: still a WARN that says it was not checked, never escalated by `--strict`. Fix it by adding a `_routing` for the tenant, or `mode: silent` on the alert; to have the firehose itself deliver, see [custom-rule-governance §2.1](custom-rule-governance.en.md). The custom alerts are read from `served-values --config-facts`, which resolves and gathers nothing, so a `/metrics` that cannot be gathered at the instant of the run changes nothing and the verdict does not depend on when the run starts ([#3918](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3918)); when they cannot be read (da-guard failing) it is one NOTICE line (`custom_alert_delivery_unchecked`) and the exit code does not change. ⚠️ The v2.9.0 image does not report it <!-- image-caveat: v2.9.0 -->

**Reported when the Watchdog heartbeat cannot be delivered (`watchdog_undelivered`, #1211)**: `--output-configmap`, `--output-alertmanager` and `--apply` check whether the `watchdog-heartbeat` receiver in the config about to be written / applied has an integration (a non-empty `*_configs`). If not, the always-firing Watchdog heartbeat reaches no external dead-man's switch and a dead alerting pipeline goes unnoticed: one line `… 'watchdog-heartbeat' receiver has no integration …`, `watchdog_undelivered` in `--findings-json`. Assembled on your own base (`--base-config`, or the cluster's config under `--apply`) it is a WARN, escalated by `--strict` to ERROR with exit code 1 and nothing written / applied (`blocks: strict`); assembled on the built-in base (no `--base-config`), where that receiver is unwired by design, it is always a WARN that `--strict` does not escalate (`blocks: never`). `--validate` does not report it. Fix: wire `watchdog-heartbeat` to a dead-man's switch in your base (the merge keeps the base's definition); see [The platform's own alerts](integration/alerting-plane-self-liveness.en.md). ⚠️ The v2.9.0 image does not report it <!-- image-caveat: v2.9.0 -->

**Reported when a matcher on `alert_source` is still written as before #1273 (`alert_source_matcher_stale`, [#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927))**: `--output-configmap`, `--output-alertmanager` and `--apply` check every route of the config about to be written / applied (nested `routes` included; `matchers` and the legacy `match` / `match_re`) and both sides of every inhibit rule. Since [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273) every shipped tenant alert carries `alert_source="tenant"`, where before it carried no such label; so a matcher that matches the empty value and not `tenant`, such as `alert_source=""`, now matches no tenant alert (a route receives none, an inhibit suppresses none), and one that matches `platform` and `tenant` but not the empty value, such as `alert_source!=""` or `=~".+"`, takes the tenant alerts too (a route with `continue: true` delivers them twice, one without takes them ahead of the routes after it; an inhibit rule suppresses them, or is triggered by them, as well). Each such matcher is one WARN line whose Field is its place in the config written out (such as `route.routes[0].matchers[0]` or `inhibit_rules[2].target_matchers[1]`; a route also names its receiver), `alert_source_matcher_stale` in `--findings-json`. The config is written as it is and nothing blocks, `--strict` included (`blocks: never`). The generator itself writes a matcher on `alert_source` only on the enforced NOC route (from `_routing_enforced.match`, judged as `routing_enforced_match_alert_source`), which is not judged again here, so every one reported is your base's own (`--base-config`, or the cluster's source under `--apply`). `--validate` does not report it. Fix as above: `alert_source="tenant"` for tenant alerts only, `alert_source!="platform"` for every alert but the platform's; see [The platform's own alerts](integration/alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts). ⚠️ The v2.9.0 image does not report it <!-- image-caveat: v2.9.0 -->

**When the platform alert probe set is degraded (#1533)**: the check that a tenant-triggered inhibit rule cannot silence a platform self-monitoring alert probes every alert in `configmap-rules-platform.yaml` (beside the tool in the image, under `k8s/03-monitoring/` in a checkout). When that file is not found, cannot be read, or yields no platform alert, the probe set falls back to a built-in 6 entries and stderr gets one `WARN: platform alert identity probe set degraded …` line. When the file is only partly read (a malformed group / rule was skipped, or one of the built-in 6 names is missing from it), the probe set is what was read plus whichever of the built-in 6 entries it lacks, stderr gets `WARN: platform alert identity probe set is INCOMPLETE …`, and it counts as degraded too (`--validate` then prints `Probe set: DEGRADED, shipped platform alert identities only partly read …`). If, in that state, the inhibit rules supplied by you — the `--base-config` of `--output-configmap` / `--output-alertmanager`, or the cluster's existing config under `--apply` — include a tenant-triggered rule (its source matchers require `tenant`), the run exits 2 and writes / applies nothing: the invariant could not be verified, so it is not a verdict on your config. The message names the cause and the offending `inhibit_rules[<i>]`. Without such a rule the run continues as before with only the WARN; generated rules do not count, nor does any rule whose target likewise requires `metric_group` (e.g. a copy of them in the base) — no platform alert carries that label — and neither does a rule whose target already excludes platform alerts (e.g. `alert_source!="platform"`, the fix the violation message recommends). `--validate` keeps its exit code and adds one stdout line `Probe set: DEGRADED to the 6-entry built-in fallback …`. Not tied to `--strict`. ⚠️ The v2.9.0 image only prints the WARN, exits 0 and writes / applies <!-- image-caveat: v2.9.0 -->

**Routing checks moved from da-guard ([#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904))**: [ADR-203](adr/203-conf-d-is-parsed-once.md) takes routing and policy judgements away from da-guard, so the checks only da-guard had are reported here, under the kind names da-guard used (defined in the [§guard](#guard) table): `routing_in_unread_location` — a `_routing` or `_routing_*` key where this tool never reads it (inside the `defaults:` block of any level's selected `_defaults.yaml`, or inside a threshold profile of a root `_` file's `profiles:` — there `_severity_dedup` and any key starting with `_routing` count ([#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)); a `_routing*` key the generator does not read at the top level of a `_` file is `routing_key_ignored` instead, see "Keys the generator does not read" above): a `WARN: <file>: <key path> is not rendered … skipping` line, and `--validate` exits 1 — `--validate` only: `--strict` without it (an output mode such as `--output-configmap --strict`) prints the WARN and still writes. A `defaults:` mapping is the wrapper whatever its keys (`defaults: {1: 5}` too), as the exporter reads it; `routing_profiles_unusable` — `routing_profiles:` in `_routing_profiles.yaml` is not a mapping: a WARN that does not block; `duplicate_override_matcher` — `overrides[i]` has the same matcher as an earlier override, which catches those alerts first, so it never takes effect; `redundant_override_receiver` — `overrides[i].receiver` is identical to the main receiver. The last two judge the resolved routing and are WARN lines that never block, in any mode. For a receiver, `conflicting_receiver_field` (both fields of an `exactly one of` group set) now names the extra field in `field` (e.g. `receiver.routing_key`). Whether `http_config.proxy_url` parses as a URL is left to Alertmanager's config loader (`da-read`): one that does not parse exits 1. ⚠️ For this tool `routing_in_unread_location` is **stricter**: the same tree used to pass `--validate` with 0. ⚠️ The v2.9.0 image has none of these <!-- image-caveat: v2.9.0 -->

**Receiver names must be unique (#2279)**: a tenant id may contain `-`, so tenant `<t>`'s `routes[0]` receiver (`tenant-<t>-route-0`) can have the same name as the main receiver of a tenant called `<t>-route-0` (likewise `-override-<n>`). When two sources generate a receiver of the same name, every mode exits 1, writes nothing and applies nothing, with or without `--strict`, and the message names both sources. ⚠️ The v2.9.0 image exits 0 <!-- image-caveat: v2.9.0 -->

A base receiver named `tenant-*` or `platform-enforced*` is refused too, with exit code 1, in all three output modes (`--apply` checks its source). For two reasons: one of your own `tenant-*` receivers would shadow the generated receiver of that name; and only the generator writes those namespaces, so one in the base most likely means this tool's output was taken as the base, and merging it would add the tenant routing a second time. The fix is to pass the source (your own config, kept next to the output and never overwritten with it), or to rename your own receivers. The platform's fixed `custom-alerts-firehose` / `watchdog-heartbeat` / `synthetic-receiver` / `sentinel-sinkhole` may be defined in the base, and the base's definition is kept (see "The merge" above).

**Examples**

```bash
da-tools generate-routes --config-dir ./conf.d --validate --strict
da-tools generate-routes --config-dir ./conf.d --output-alertmanager --base-config my-alertmanager.yml --dry-run
da-tools generate-routes --config-dir ./conf.d --output-alertmanager --base-config my-alertmanager.yml -o alertmanager.yml
da-tools generate-routes --config-dir ./conf.d --output-configmap --base-config my-alertmanager.yml -o alertmanager-configmap.yaml
da-tools generate-routes --config-dir ./conf.d --apply --yes
```

The third line can be run again and again: when conf.d changes, run it once more on the same `my-alertmanager.yml` (the source). The `alertmanager.yml` it writes is the output; do not pass it as `--base-config` — its `tenant-*` receivers are refused (exit 1).

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success |
| `1` | Config validation failed; **or conf.d holds a tenant file that could not be parsed / read** (bad YAML, not UTF-8, top level not a mapping, a directory named `x.yaml`) — refused in every mode, with or without `--strict`, and the file is named on stdout (#1460). ⚠️ These are the files the generator itself cannot read; a file the exporter's load drops whole while the generator still loads a tenant from it (e.g. one tenant's body is a list and another tenant in the same file is fine) leaves the two tenant sets unequal and exits `2` instead, naming the file (#3621, see `2` below); **or Alertmanager's config loader (`da-read`) rejected the config `--output-configmap` / `--output-alertmanager` / `--apply` was about to write / apply** — nothing written, nothing applied (#2219); **or it rejected the config `--validate` assembled on the built-in base** (#2260); **or two sources generate a receiver of the same name** (every mode, with or without `--strict`; #2279); **or the base defines a `tenant-*` / `platform-enforced*` receiver** (it looks like this tool's output, not a source; the three output modes, `--apply` checking its source; #2279, #1211) — nothing written or applied; **or an output mode under `--strict` reports a blocking finding** (e.g. `custom_alert_undelivered`, or `watchdog_undelivered` on your own base) — nothing written, nothing applied (#1211); **or the assembly violates a platform invariant** (e.g. a base inhibit rule that would let a tenant silence a platform alert) — `--output-configmap` / `--output-alertmanager` / `--validate` report it as `FAIL:` (#2260), and so does `--apply` when the cluster's existing config violates one, applying nothing (#2506); **or one tenant id is declared by two tenant files** (every mode, see "Hierarchical conf.d" above); **or conf.d declares an invalid tenant id** (every mode, with or without `--strict`; see "Tenant ids" above; ADR-202); **or `--validate` meets a duration Alertmanager does not accept** (see "Duration syntax" above; #2490); **or a routing key the generator does not read** (see "Keys the generator does not read" above; #2960, #2983) |
| `2` | Caller error: **the tool could not do its job because of how it was invoked or its environment** — not because your config violates something. Reaching it today (non-exhaustive): **`da-guard served-values --config-facts` cannot answer** (missing, older than this tool, broken), **or the generator and the exporter load different tenants** — the one exception is a file the generator reads but the exporter's load drops whole, which lands here too and is named (#3621); **no mode flag** (exactly one of `--validate`, `--output-configmap`, `--output-alertmanager`, `--apply`; only `-o` or `--dry-run` counts as none, #1211); `--policy` / `--base-config` supplied but unusable (not a file, unreadable, not valid YAML, top level not a mapping; for `--base-config`, refused by Alertmanager's loader); no `da-read` / `da-crdecode` (the output modes, `--validate` and `--apply` read the assembled ConfigMap and config back through them); `--base-config` used in a mode other than `--output-configmap` / `--output-alertmanager`; **`-o` / `--dry-run` / `--namespace` / `--configmap` / `--yes` used in a mode that never reads them** (`--output-alertmanager` reads neither `--namespace` nor `--configmap`) (the message names the flag and the mode and gives a remedy argparse accepts; #1650); the `-o` output path cannot be written; `-o` naming the `--base-config` file itself (#1211); `--apply` without `--yes` where stdin cannot be read; and kubectl / cluster operations failing (#1556, #1616, #1617); `da-read` not runnable, or failing without a rejection verdict; Alertmanager's `/-/reload` failing after `--apply` (before v2.10.0 a WARN at exit 0; #2219); a conf.d tree whose shape the routing plane refuses (the three exit-2 cases under "Hierarchical conf.d" above, message starting `ERROR: N routing-tree error(s)`; #2326); the platform alert probe set is degraded while a tenant-triggered inhibit rule you supplied (base config or cluster config) could not be verified — nothing written, nothing applied (see "When the platform alert probe set is degraded" above; #1533). ⚠️ **This row is the v2.10.0 contract**; the `v2.9.0` image pinned at the top of this page returns 0 or 1 for most of them <!-- image-caveat: v2.9.0 --> |

---

#### config-history

Config snapshot & history tracking — records each change to conf.d/ in `.da-history/`, providing git-independent lightweight version control.

`snapshot` records the config files of the conf.d's whole tree (subdirectories included, [ADR-200](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)), listed from da-guard's index of the tree (the exporter's walk). Each file in a snapshot is named by its POSIX path relative to `--config-dir` (`eu/t.yaml`); its copy is kept under `.da-history/snap-<id>/` at that same relative path (`snap-<id>/eu/t.yaml`), so a top-level file keeps its place, earlier snapshots read as they are, and `diff` compares across old and new ones. ⚠️ Breaking ([#4726](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4726)): only the top level used to be recorded, files in subdirectories only named on stderr, so a change below the root was "No changes detected, snapshot skipped"; the first snapshot after upgrading lists a tree's subdirectory files as added; after upgrading, take snapshots with the new tool only: `snapshot` up to v2.9.0 records the top level only, so a snapshot it takes into the same history lists the subdirectory files as removed. `snapshot` requires da-guard (`$DA_GUARD_BINARY`, then `$PATH`; the da-tools image ships one); without it the exit code is `2`. When the conf.d holds a path da-guard validation names, `snapshot` refuses with `2` before it writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)). `log` / `show` / `diff` read `.da-history/` only — they do not create it, and do not read `--config-dir` itself: the snapshot history of a conf.d deleted since is still read. When neither `.da-history/` nor `--config-dir` is there, they refuse with `2`, both named (⚠️ Breaking, [#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751): it printed "No snapshots yet", exit code `0`, and created `.da-history/` beside the path given); a `--config-dir` of `''` or one there but no directory, and a `.da-history/` there but no usable directory (a dangling symlink included), are refused with `2` too. ⚠️ The history belongs to the parent directory, not to the `--config-dir` name: a `--config-dir` that is not there (a sibling's name mistyped, say) reads the history beside it, both named in one `WARN:` line on stderr. A `snapshot` `--config-dir` that does not exist, is not a directory or that da-guard cannot list is refused with `2` before anything is written, `--config-dir` named; an empty directory is still snapshotted (every file removed). When the `.da-history/snap-<id>/` this snapshot would use already exists and holds a file this snapshot does not write (an earlier `snapshot` failed half way, before its index entry was written), it is refused with `2`, the directory and those files named, and nothing is written; move or remove it and run again ([#4072](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4072); it used to be reused, the earlier run's files mixed into the new snapshot, exit `0`).

```bash
da-tools config-history --config-dir <PATH> <action>
```

**Subcommands**

| Subcommand | Purpose | Parameters |
|------------|---------|------------|
| `snapshot` | Create config snapshot | `-m <message>` (optional) |
| `log` | Show snapshot history | `--limit N` (optional) |
| `show` | Show snapshot details | `<id>` |
| `diff` | Compare two snapshots | `<id_a> <id_b>` |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <PATH>` | The conf.d directory (required; goes before the subcommand) | (none) |
| `-m, --message <TEXT>` | `snapshot`: the snapshot message | (empty) |
| `--limit <N>` | `log`: show only the last N entries (`0` shows all) | (all) |

**Examples**

```bash
# Create snapshot
da-tools config-history --config-dir conf.d/ snapshot -m "Adjust MariaDB thresholds"

# View history
da-tools config-history --config-dir conf.d/ log --limit 5

# Compare snapshots 1 and 2
da-tools config-history --config-dir conf.d/ diff 1 2
```

---

#### gitops-check

Local conf.d structure check: whether the root defaults carrier is there, whether every file reads through `da-guard parse-tree`, and the threshold and tenant-file counts.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

```bash
da-tools gitops-check local --dir <path> [--json]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--dir <PATH>` | Local config directory (required) | (none) |
| `--json` | JSON output | false |

**How `local` reads** (ADR-203 step 4, [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)): which files there are, and what each holds, always come from `da-guard parse-tree` (yaml.v3, the exporter's file selection). The root defaults carrier is the one the exporter reads (any case, `.yaml` first); tenant files are counted over the **whole tree** (subdirectories too), and when a file the exporter reads (`_` platform files included) cannot be read, the whole tree is refused with `2`, each such file named (the shared refusal above, stdout empty under `--json`). It needs da-guard (`$DA_GUARD_BINARY`, else `$PATH`); without one, or when it fails, the exit code is 2 and there is no verdict. ⚠️ **Breaking**: it used to look at the root only — tenant files in subdirectories were neither counted nor checked, and an unreadable `_` platform file did not fail it.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Passed |
| `1` | A failure: the root defaults carrier is missing |
| `2` | No verdict: no subcommand given (help is printed), arguments argparse rejects (unknown subcommand, missing `--dir`, unknown flag); a file in the conf.d that cannot be read; `--dir` naming no directory, or whether it is one cannot be told, e.g. a parent directory the caller cannot enter (these three only on stderr, stdout empty under `--json`); no usable `da-guard parse-tree` (`$DA_GUARD_BINARY`, else `$PATH`) or it failed; an unexpected exception in the tool |

⚠️ **Behaviour change ([#3376](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3376), [#3348](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3348))**: the `repo` and `sidecar` subcommands and `--ci` are removed. They checked GitOps Native Mode, unsupported since [#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349): the chart deploys no git-sync container, so `sidecar` could only fail, and `repo` cannot verify `--path` on GitHub (no `git archive --remote` there). A call with them exits `0` / `1` → `2`.

⚠️ **Behaviour change ([#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477))**: `--kustomize-base` is removed. It checked that the `configMapGenerator.files` of `init --deploy kustomize` left out no conf.d file; once the kustomize base commits conf.d's shards instead, there is no list to leave a file out of, and whether the committed shards match conf.d is the generated pipeline's re-split comparison (see [`init`](#init)). A call with it exits `2` (argparse's unknown flag).

**Examples**

```bash
da-tools gitops-check local --dir conf.d
da-tools gitops-check local --dir conf.d --json
```

---

#### state-reconcile

Declarative reconciliation of the migration state directory — scans `.da/state/*.json`, validates `schema_version`, and rebuilds `.da/manifest.json` from the filesystem.

```bash
da-tools state-reconcile [options]
```

**Main Parameters**

| Parameter | Purpose | Default |
|-----------|---------|---------|
| `--state-dir <dir>` | Directory with per-cluster state files | `.da/state` |
| `--manifest-path <path>` | Manifest file path | `.da/manifest.json` |
| `--dry-run` | Report needed changes without writing | (off) |
| `--ci` | **Pair with `--dry-run`** for a check-only CI gate (exit 1 when changes would be needed). Unresolvable drift always exits 1 regardless of `--ci`. Using `--ci` alone (no `--dry-run`) still applies changes | (off) |
| `--json` | Emit JSON structured report | text mode |

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | State directory consistent (or changes applied successfully) |
| `1` | Unresolvable schema drift (including a state file that is not valid JSON or lacks `schema_version`; ⚠️ a state file that cannot be read is now `2`, see below); or `--ci` with `--dry-run` detecting pending changes |
| `2` | Caller error, **nothing written**: arguments argparse rejects (unknown flags etc.); a `--state-dir` given that does not exist, is not a directory or is a symlink loop (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)); a `--state-dir`, given or the default, that exists but cannot be listed (mode `0311`, say, stdout empty under `--json` — ⚠️ it used to be read as empty and the manifest overwritten with 0 states at rc 0, [#3446](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3446)); a file at `--manifest-path` that cannot be read as a manifest (not valid JSON, top level not an object, `states` not a list, unreadable, stdout empty under `--json`) — it is left as it was. ⚠️ **Behaviour change** ([#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)): a `--state-dir` given that did not exist (or was a regular file) used to be read as empty, a manifest with 0 states written at rc 0; an old manifest that could not be read was taken for none and overwritten at rc 0. With no `--state-dir` given, a default `.da/state` where something is but no directory (a regular file, a dangling symlink, a regular file or dangling symlink at `.da`) is `2` too, nothing written (⚠️ it used to be read as no state and the manifest overwritten at rc 0, [#3548](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3548)); a missing default `.da/state` is still treated as empty (text mode prints a warning, `--json` sets `state_dir_missing: true`; manifest rebuilt with 0 states, rc 0; 1 under `--ci --dry-run` because a rebuild is pending); a missing `--manifest-path` is still a first build; a 0-byte `--manifest-path` is taken for a missing one (stderr warning; rebuilt unless `--dry-run`, rc 0). A state file `--state-dir` selects that cannot be read (removed after the judgement, its mode, a symlink loop) ⇒ `2`, one line naming the flag and the file, nothing written (⚠️ **behaviour change**: it used to be listed as unresolvable drift at rc 1, [#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)) |

**Why a single declarative command, not micro-commands**

Schema migration (upgrade state files) and manifest rebuild (regenerate from filesystem) are the same kind of problem — repairing the state directory to a consistent state. Splitting them into two commands forces users to remember the execution order. This tool's one-liner ("make .da/ consistent") covers both. Schema migrations are registered in `MIGRATIONS` (empty for v1.0; add an entry when v1.1 ships).

**Examples**

```bash
# Basic: detect and repair
da-tools state-reconcile

# Custom location
da-tools state-reconcile --state-dir custom/states/ --manifest-path custom/manifest.json

# Dry-run to preview changes
da-tools state-reconcile --dry-run

# CI gate: exit 1 on drift
da-tools state-reconcile --ci --dry-run

# Automation-friendly JSON
da-tools state-reconcile --json
```

---

#### generator-service

The generator container's service ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §3, §5, §6, [#2901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2901)). It runs continuously, and tenant-api asks it before every write whether the whole conf.d, with those writes applied to that base commit, passes `generate-routes --validate --strict`. HTTP/1.1 over a Unix socket only, no network port. The tenant-api chart deploys it as a required sidecar, and tenant-api asks it before committing every write that changes conf.d; how its answers map to tenant-api responses is in [Tenant API hardening §3.9](api/tenant-api-hardening.en.md#39-every-write-asks-the-generator-container-first-2903) ([#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)).

```bash
da-tools generator-service --socket <path> --repo <git repo> --config-subdir conf.d --work-dir <dir> [--policy <FILE>]
```

**Main parameters**

| Parameter | Purpose |
|------|------|
| `--socket <path>` | Unix socket to listen on (created with mode 0600; a peer whose uid differs from the service's is closed unanswered; the threat model is in the `generator_service.py` module docstring). An old socket file at the path is replaced; any other kind of file refuses the start (exit 2) |
| `--repo <dir>` | The git repository's root (a read-only mount is enough; a bare repository or a worktree whose `.git` is a `gitdir:` file works too). Files always come from git objects (`git ls-tree` plus `git cat-file`), never from the working tree and never through `git archive`. No repository, or a directory inside a work tree ⇒ it does not start (a directory inside a bare repository resolves to that same repository and reads the same conf.d, so it is not refused), exit code `2`, stderr naming `--repo <path>` (a subdirectory used to be served as the enclosing repository with an empty conf.d; no repository printed only git's own message). Every git this service runs drops the variables `git rev-parse --local-env-vars` lists (`GIT_DIR`, `GIT_WORK_TREE`, …; the `GIT_CONFIG*` carriers, which only carry configuration — `safe.directory` through `GIT_CONFIG_COUNT`, say — are kept): an inherited `GIT_DIR` used to override `--repo` ([#3739](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3739)) |
| `--config-subdir <path>` | conf.d's path inside the repository (`.` is the root; an absolute path or a `..` segment refuses to start, exit 2). At start `HEAD` is read with the same `git ls-tree` every judgement reads its tree with: a path that is in `HEAD`'s tree but is no directory (a file, a symlink, a submodule) refuses to start, exit 2 ([#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392); the service used to start and every judgement read an empty conf.d, a duplicate tenant included judged `pass`). A path with no entry at all is said on stderr and the service starts: git keeps no empty directory, so a conf.d whose last tenant was removed reads like one not yet created, and the first write into it is still judged by this service. A `HEAD` that is no commit yet (a repository nothing was committed to) cannot be judged: stderr says so and the service starts |
| `--work-dir <dir>` | Scratch directory for the tree of each judgement (under its `jobs/`); removed when the judgement ends (also when it is killed). At start `<dir>/jobs` is emptied (what a previous run left); nothing else in the directory is touched. It must be a private directory ([#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)): created 0700 when missing; one already there must be owned by the effective uid, give no permission bit to group or others, and not be a symlink, or the service refuses to start. Directories under it are 0700, files 0600 |
| `--policy <FILE>` | Deployment policy file (`allowed_domains`, `min_generator_version`, `shared_secrets`), read again for every judgement; any other key (a custom-rule lint key such as `denied_functions`) makes that reading fail, and every write is answered 503 `POLICY_UNAVAILABLE`. ⚠️ Breaking ([#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)): lint keys mixed into the same file were silently ignored — split the lint policy into another file before upgrading |
| `--warm-ref <ref>` | The commit warmed at start (default `HEAD`; an empty value turns it off). One that does not resolve is logged and counted, and the service stays usable |

**Other parameters**

| Parameter | Purpose | Default |
|------|------|------|
| `--max-judgement-seconds <SEC>` | Upper bound of one request's time, queue included | `20.0` |
| `--deadline-reserve-seconds <SEC>` | Time kept back for the caller out of its `deadline_ms` | `5.0` |
| `--memory-limit-bytes <BYTES>` | `RLIMIT_DATA` of each judgement process | `201326592` |
| `--cache-max-bytes <BYTES>` | Parse-cache bytes kept for content not in the latest base tree, least recently used dropped first | `33554432` |
| `--max-cache-transfer-bytes <BYTES>` | New parse-cache bytes one judgement may hand back; the rest are dropped | `67108864` |
| `--max-queue <N>` | Requests that may wait; more are rejected as `busy` | `32` |
| `--max-connections <N>` | Open client connections served at once; past it a new connection is answered `busy` and closed | `40` |
| `--max-body-bytes <BYTES>` | Largest request body; larger is 413 | `4194304` |
| `--max-inflight-body-bytes <BYTES>` | Request body bytes being read or queued at once (reserved from `Content-Length` before the body is read); past it a request is answered `busy`. Below `--max-body-bytes` the service refuses to start | `4194304` |
| `--read-timeout-seconds <SEC>` | Time to receive a request's header, and again its body | `10.0` |
| `--max-result-bytes <BYTES>` | Largest result a judgement process may send, 1024 to 16777216 (outside it the service refuses to start, exit 2: tenant-api reads no larger answer, and a smaller limit cannot carry even the `too_large` answer); the judgement process measures its result before sending it, and one over this is `rejected` / `too_large` with its size in the service's log (see "conf.d split" below) | `16777216` |
| `--max-writes <N>` | Writes in one request; more is a 400 | `10000` |
| `--warm-seconds <SEC>` | Time limit of one warming run; a request arriving ends it at once | `300.0` |
| `--self-check-seconds <SEC>` | After a failed self-check of the three programs, the wait before the next (a new tool fault runs one at once); only a passing one makes the service ready again | `30.0` |
| `--self-check-timeout-seconds <SEC>` | Time limit of one program's self-check, or of one git run of the `--repo` probe; the moment it is past, the round fails (`timed_out` for a program, `repo_unreadable` for the probe) and `ready` is false at once | `60.0` |
| `--git <PATH>` | git executable | `git` |
| `--da-guard-binary <PATH>` | da-guard used for the reported version | `$DA_GUARD_BINARY`, else `da-guard` on `$PATH` |

**Endpoints**

| Endpoint | Response |
|------|------|
| `POST /v1/validate` | Body: `base_commit` (a full hex commit id), `writes` (`{path, content_b64}` or `{path, delete: true}`, paths relative to conf.d), `deadline_ms` (the caller's remaining time), and the optional `render` (a boolean, default false; see "conf.d split" below) and `explain` (a tenant id; see "What a routing is made of" below). Always 200 when there is a verdict: `result` is `pass` (generator exit 0), `findings` (non-zero) or `rejected` (this request only; `reason` is `deadline`, `memory`, `incomplete`, `git_read`, `busy`, `too_large`, `render_config` or `unshippable`; `busy` is also the answer when the open connections or the body bytes being read or queued are at their limit, and the body is then not read; `too_large` is a result of the judgement (a split, findings) over `--max-result-bytes`; `render_config` and `unshippable` come only with `render`; none of these three is retryable), with `rc`, `findings` (the generator's `--findings-json` document), `validated` (`base_commit`, the sha256 of each written file, the sha256 of the deployment policy file) and `rendered` (the conf.d split, or null); a `pass` also carries `key_verdict` (see "Key verdict" below). A malformed request is 400, and so is a write path that conflicts with the base tree (a parent that is a file or symlink there, a path that is a directory). When the container cannot judge, 503: `VALIDATOR_UNAVAILABLE` (`reason`: `tool_fault` — an external program the judgement runs, da-guard, da-read or da-crdecode, did not run: not found, not executable, timed out, ended by a signal (except the Go runtime's own end under the memory limit — one of its crash signals, or exit 2 with its own out-of-memory line when it cannot get memory as it starts — which is `rejected` / `memory`), an exit code or output outside its contract, older than this tool; the answer also carries the structured `tool_fault` (program, subcommand, reason), never a path or the program's stderr — `generator_too_old`, `internal_error`) or `POLICY_UNAVAILABLE` (the deployment policy file is unusable). The answer carries no free text (no `message`, no `stderr_tail`, [#3961](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3961)): the detail goes to the service's own log only; a 400, 404 and the like carry `error` alone. |
| `GET /v1/status` | Whether the deployment policy file is usable (with its sha256, error and `min_generator_version`), the generator and da-guard versions, the `--repo` probe and the three programs' self-check (`self_check`: `state` is `pending`, `passed` or `failed`, `failures` a list of `{binary, reason}`, `running` whether a round is running), the tool faults a judgement or warming run left (`tool_fault`: null, or a list of `{binary, subcommand, reason}`; only a passing self-check clears it; a judgement that runs through, a `rejected` or a 400 does not), `ready` (the policy is usable, the generator is not too old, the latest self-check passed (git reading `--repo` included), and `tool_fault` is null), `capabilities` (the optional request fields the service takes, now `["render", "explain"]`; an older service refuses a field it does not know with 400, so a caller looks here before sending one) |
| `GET /metrics` | Prometheus text format: cache size (`pinned` marks files in the latest base tree), the latest judgement's peak memory and the judgement process's memory limit, counts by result and by rejection reason, queue depth, versions |

Each judgement runs in a forked process (its own process group, `RLIMIT_DATA` set, the whole group ended when the deadline passes), one at a time; the others queue, and queue time counts against the deadline. Parse results of conf.d files are cached across requests by (SHA-256 of the file's content, parse mode), so when one file of a tree changes only that file is parsed again. The judgement process hands back each parse the moment it finishes, so a judgement ended by its deadline still leaves its completed parses in the cache, and the next request carries on from there.

**Self-check and readiness**: as soon as it has bound its socket (until the first round ends `state` is `pending` and `ready` false), the service runs a self-check round. Each round first probes `--repo` ([#4035](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4035)) with the git steps start-up judges `--repo` with, to see that git still reads it: the object format it had at start, and a `HEAD` that is a commit git reads or a branch with no commit yet. The repository gone, its `.git` broken, the commit object `HEAD` names missing, another object format, a git program that is not found or cannot run, or a git that does not answer within `--self-check-timeout-seconds` is `{"binary": "git", "reason": "repo_unreadable"}`; a failure of the service's own (no descriptors left, no work directory, …) is `{"binary": "git", "reason": "internal_error"}`. Then it finds da-guard, da-read and da-crdecode the way a judgement does and runs the self-check built into each once (`da-guard self-check`, `da-read self-check`, `da-crdecode --self-check`: each runs every subcommand or reading of its dispatch table on samples packed into it and compares the expected output). Only exit 0 with exactly `{"self_check":"passed"}` on stdout passes; a `failures` entry's `reason` is `not_found`, `not_executable`, `exec_failed`, `timed_out`, `signalled`, `unexpected_exit`, `bad_output`, `failed` (the program printed `{"self_check":"failed"}`: a sample's answer differs), `repo_unreadable` (with `git` only) or `internal_error`, and the stderr of the programs and of git goes to the service's log only. A step past its time limit fails the round that moment — `ready` is false at once, not once the killed process has been collected. A tool fault of a judgement or a warming run makes the service not ready at once and runs a round at once; after a failed round the next comes every `--self-check-seconds` (at once when a new fault comes during the wait), until one passes and clears the fault. A judgement refused `git_read` asks for a round too, without changing `ready` itself (a request whose base commit is not in the repository is `git_read` as well): it runs no sooner than `--self-check-seconds` after the latest round ended, the asks meanwhile are one round, and the wait after a failed round is not cut short by them. Each file a self-check writes is limited to 1 MiB. The self-checks run one after another under the judgements' memory limit (`--memory-limit-bytes`), never alongside a judgement or warming run: a request that comes meanwhile waits in the queue, at most one round. The self-check affects `ready` only, never a judgement's result. `/metrics`' `da_generator_self_checks_total{result}` (`passed`, `failed`) counts the self-check rounds.

**Warming**: at start (`--warm-ref`), and after a request whose `base_commit` differs from the current base, the service reads that commit's whole tree in the same kind of process outside any request, only to fill the cache — no verdict, no Alertmanager reading — with its own time limit (`--warm-seconds`). A request arriving ends the warming run at once and goes first; what it already read is kept. `da_generator_warm_runs_total{outcome}` (`completed`, `preempted`, `deadline`, `failed`) and `da_generator_cache_base_coverage_ratio` (the share of the latest base tree's files already cached; also on the status endpoint) in `/metrics` show how warming goes.

**Credentials written out refuse only the files written** ([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) ⑤-b): the service hands the generator the files the write changes (not the deleted ones), and `credential_plaintext` / `credential_unjudged` refuse only in those files (tenant-api answers 422 `GENERATOR_FINDINGS`, including one already in such a file that the write did not touch); one in another file is a `NOTICE`, `blocks: never`, and does not refuse this write — the whole-tree CI refuses it.

**Key verdict** ([ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §5): after a write the generator passes, the service runs the shared verdict (`judge_tree`, served-values and effective both with `--tenant`) for the tenants the written files declare before and after the write, and puts it in `key_verdict`: `status` is `complete` (with `findings`, `truncated`, `tenants`, `seconds`) or `not_completed` (with `reason`; `reason` is `no_time`, `deadline`, `memory`, `error` or `platform_file`). The verdict shares the generator's judgement deadline: it has no deadline of its own and does not yield to a waiting write. So that the result is sent in time it stops two seconds before the judgement deadline, and reports `not_completed` when time or memory runs out, or da-guard answers but cannot judge the tree (`error`). Every finding carries the shared verdict's `blocks` ([#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)); every one whose `blocks` is true is sent, and `truncated` counts only the others left out (sent up to 1000 findings in all). The counterfactual of `disable` is computed for the written tenants only. When da-guard does not run during the verdict (not found, not executable, timed out, ended by a signal, an exit code or output outside its contract, older than this tool), the whole judgement is answered 503 `tool_fault` (as in the table above), with no `key_verdict`; the Go runtime's own end under the memory limit is not one of those: the verdict is `not_completed` with `reason` `memory`. A write to a defaults file, or to a root platform file with `profiles:` before or after, is `platform_file`: such a file's keys reach tenants it does not name, so the whole-tree verdict (the PR's CI) judges it. Its cost grows with the tree (on one CPU about 1.2 s at 1000 tenants, 3 s at 2500, 6 s at 5000). `da_generator_key_verdicts_total{outcome}` (`complete`, or one of the reasons listed above) and `da_generator_key_verdict_seconds` (the latest one's duration) in `/metrics` show how many verdicts complete; `da_generator_judgement_deadline_ratio` is the time the latest judgement took from its request's arrival (queue included) over its time budget — above 0.5 the `GeneratorJudgementNearDeadline` alert fires (the first judgement after the container starts has no cache and does not count; it resolves after an hour without judgements; `da_generator_judgement_runs_total` counts them, leaving out requests rejected before a judgement ran); near 1 verdicts run out of time. The verdict does not change `result`; tenant-api is what refuses on it: a finding whose `blocks` is true about a tenant the write is for, a verdict that did not complete, no verdict at all, or findings without `blocks` (an older image, 503 `generator_too_old`), and tenant-api does not take the write (see [tenant-api hardening](api/tenant-api-hardening.en.md) §3.9). tenant-api turns it into lines starting `key verdict:` in the write response's `warnings`; tenant-api's log keeps the reason code only ([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560); who sees what: [tenant-api hardening](api/tenant-api-hardening.en.md)).

**What a routing is made of** ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §10): a request carrying `explain: <tenant id>` judges no write (`writes` must be empty, and `render` cannot be asked with it); the service only reads the tree of `base_commit` and answers `result: explained` with `explained`: `final` is the merged config the generator renders the tenant's route from (null when it has none), `inherited` the merge with neither `_routing_profile` nor `_routing`, and `profiles` every routing profile the tenant can reference, with the merge that referencing it gives. Credentials are always masked. `explained` is null when the tree cannot be read or has no such tenant. It shares the judgements' queue and deadline and is not counted as one. tenant-api's `GET /tenants/{id}/routing` is answered from it.

**conf.d split** ([#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)): when a request carries `render: true`, the judgement is `pass` and the key verdict completed (`key_verdict.status` is `complete`; which findings refuse the write is tenant-api's call, by the write's tenants), the service also splits the tree it judged (the base plus this write) into ConfigMap shards with `da-guard confd-split --render-config` — the command the pre-commit hook and the CI check of a repository made by `da-tools init --deploy kustomize` run — so tenant-api can commit the split in the same commit as the write and the CI's re-split finds no difference. The render config is `da-render.yaml` in the **parent directory** of `--config-subdir` (with `--config-subdir conf.d`, `da-render.yaml` at the repository root), always read from the base commit's git objects, never a working tree; where the split goes is da-guard's answer (`--print out_dir`), never kept by the service. The answer's `rendered` is `{render_config, out_dir, files}`: `files` is every file of the output directory, each with `path`, `content_b64` and `sha256`, sorted by `path`; every path is relative to `--repo` (the frame `--config-subdir` is in). `rendered` is null when `render` was not asked, the judgement is not `pass`, the key verdict did not complete, the base commit has no render config (tenant-api does not refuse the write for it; its commit holds the conf.d change alone), or `--config-subdir` is the repository root (no parent directory to hold a render config). A render config that is no regular file (a symlink, …) or that da-guard refuses (a key too many, a name it does not take, …) is `rejected` / `render_config`; a tree that cannot be split into shards (`confd-split` exit 1, e.g. one file over 512 KiB, or custom-alert rules over 1 MiB) is `rejected` / `unshippable`; da-guard's words for either go to the service's log only. `confd-split` reads each file's CRLF as LF before it splits, so the git objects the service splits, the checkout the CI splits (a Windows clone with `core.autocrlf=true` included) and the working tree the hook splits give the same split, with no git attribute needed. Result size: the judgement process measures its result before sending it; one over `--max-result-bytes` is `rejected` / `too_large` (not retryable), its size and the limit in the service's log, never a dropped frame answered `incomplete` (the smallest limit the service starts with, 1024, holds that answer). A da-guard that does not run for the split is 503 `tool_fault`, as for every other program of the judgement. The split counts against the same judgement deadline and memory limit (past them, `rejected` / `deadline` or `memory` as always), is not in the parse cache, and is always made from this judgement's tree, so no other base's or write's split can come back. Measured (a 4-CPU development machine, default `--memory-limit-bytes`): on a 2500-tenant conf.d, a one-write judgement with `render: true` takes about 2.6 s (2.3 s without render, 3.3 s with no cache) with the judgement process peaking at about 105 MiB; `confd-split` itself, under `RLIMIT_DATA` 192 MiB, about 0.3 s and 28 MiB. That tree's split is about 3.1 MB in the answer (`content_b64`; the split itself about 2.4 MB), about a fifth of the `--max-result-bytes` ceiling, 16 MiB (16777216, also the default). The ceiling cannot be raised: tenant-api reads at most 32 MiB of an answer and the service keeps an answer within its result plus a 4 KiB envelope, so the service refuses to start with a `--max-result-bytes` above 16 MiB (exit 2); a split grows about linearly with the tenant files' total size, and a judgement over the limit is `rejected` / `too_large`.

**Supported size** ([#3354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3354)): the generator container's default limits (the judgement memory limit `--memory-limit-bytes`, the judgement deadline, the chart's CPU limit) are supported for a conf.d of **2500 tenants** (`generator_service.SUPPORTED_TENANTS`; `make sync-counts` keeps this sentence's number in step with it, `make version-check` checks it). All three criteria must hold: (1) memory — under the container's own memory limit no judgement is cut short, so every write gets an answer and none is a 422 for memory; (2) warm — with the service's parse cache full (only the written file read again), a judgement needs at most half the judgement deadline; (3) cold — with no cache (the service just started), at most the judgement deadline. What a judgement needs is its time plus the key verdict's reserve: the container keeps that much of the deadline for the verdict to end in, and starts no verdict without it. What gives out first is the warm judgement's time: the key verdict reads the whole tree on every write, which the parse cache does not help. On one CPU the worst warm write needs 7.3 s at 2500 tenants and 8.4 s at 3000 (half the deadline is 10 s); under the default memory limit no judgement is cut short up to 3500 tenants (one that is makes a tenant-file write a 422 `key_verdict_memory`). 2500's 7.3 s leaves room for a machine a third slower (about 9.8 s). These are readings of the shipped static binaries: a cgo build counts each thread's stack against the memory limit, so its memory is not the shipped binary's, and `measure_judgement_budget.py` refuses to measure one (exit 2). `da_generator_tree_tenants` (the tenants in the tree the latest judgement read) over `da_generator_supported_tenants` (the number above) in `/metrics` above 0.8 for 5 minutes raises `GeneratorTreeNearSupportedSize` (the rule selects `job="tenant-api"` only: a custom scrape config's job name must match). Before the tree grows past that size, raise `--memory-limit-bytes` together with the container's memory (`generator.resources`) and measure it with `measure_judgement_budget.py --criteria support --tree <conf.d> --values <the deployment's values file>`: the limits are read from the chart rendered with those values (add `--chart` when the deployment uses another chart); without `--values` it measures the chart's default limits, and without `--tree` a generated tree of `--count` tenants. The weekly `Generator Supported Scale` workflow re-measures the declared size with the same command and turns red when it no longer holds. This is the write path's size, not the alert path's (threshold-exporter, see [benchmarks](benchmarks.en.md), measured to 5000 tenants).

**Exit codes**

| Code | Meaning |
|------|------|
| 0 | Stopped normally after SIGTERM / SIGINT |
| 2 | Caller error: `--repo` is not a git repository, or its `HEAD` names no commit git can read — the repository gone or unreadable, a `HEAD` whose commit object is missing; only a branch nothing was committed to yet starts ([#3903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3903): all of these used to start as "no HEAD commit", answer ready, and reject every request `git_read`), the `--socket` path holds a file that is not a socket or cannot be listened on, `--work-dir` cannot be created or is not a private directory (a symlink, another uid's, any group/other permission bit), the `RLIMIT_NOFILE` hard limit cannot hold `--max-connections` plus the reserved descriptors, `--max-inflight-body-bytes` below `--max-body-bytes` |

---

#### compile-custom-alerts

Compiles the tenants' `_custom_alerts` in a conf.d tree ([ADR-105](adr/105-custom-alert-engine.md) §3) into a rule pack: one vectorised rule set per shape, so the rule count is the shape count and does not grow with the tenant count. Judging and compiling are done by `da-guard compile-custom-alerts`, which reads the tree the way the exporter serves it, so da-guard is required (`$DA_GUARD_BINARY` or `da-guard` on PATH; the da-tools image ships it). A ConfigMap deployment does not need it: `da-guard confd-split --custom-alert-rules configmap` writes the rules with the config shards ([GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init)).

```bash
# Compile: write the rule pack
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

# CI: is the rule pack in sync with conf.d (writes nothing)
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml --check
```

Prometheus loads the pack like any other rule pack: name it `rule-pack-*.yaml` and put it in the directory `operator-generate --rule-packs-dir` reads (for a PrometheusRule), or in your rule pack ConfigMap. Compile again after changing `_custom_alerts`; with `--check` in CI, a pack that falls behind conf.d is caught.

An entry the exporter does not serve gets no rule; each one is named on stderr and the exit code is unchanged. Refusing such an entry is the exporter's own judgment (`da-tools validate-config`, tenant-api's write check).

The exception: this da-tools does not know an entry's recipe, one of its fields or an enum value, and the write would delete rules of the same recipe and metric from the pack at `--out`. Usually a newer da-tools compiled the pack, so the write is refused with those rules listed, and `--check` says not to regenerate with this version. A rule does not record its tenant, so retiring another alert of the same recipe and metric in the same change is refused too. Use the newer da-tools, or correct the entry; to retire the rules listed, delete the entry first.

**Flags**

| Flag | Default | Description |
|---|---|---|
| `--config-dir <DIR>` | — | The conf.d to compile. Required outside this repository |
| `--out <FILE>` | — | The rule pack to write; required to write. With `--check` it is what is compared; outside this repository `--check` needs it too. `-` and an empty string are refused |
| `--check` | false | Recompile in memory and compare with the pack at `--out`; writes nothing. Besides the semantic comparison it compares byte for byte, so a pack a formatter (yamlfmt, prettier, …) has rewritten is always reported as drift — keep formatters off this file |
| `--allow-empty` | false | Allow a pack with no rules to replace one that has rules (refused by default; only when removing the last recipe is intended) |

**Exit codes**

| Code | Meaning |
|---|---|
| 0 | Written; or `--check` in sync |
| 1 | `--check` drift; or the write would delete rules of an entry this da-tools does not know, refused; or the write would empty a pack that has rules, refused (see `--allow-empty`); or `--allow-empty` is given while declarations the exporter does not serve remain, also refused |
| 2 | Outside this repository, either `--config-dir` or `--out` missing (inside it, a write without `--out`), an unusable path, no da-guard, a tree the exporter rejects as a whole or whose `/metrics` cannot be gathered, two shapes on one `recipe_id`, … |

---

#### tenant-verify

Print a tenant's effective config + `merged_hash` (v2.8.0). Supports the verification checklist in `docs/scenarios/incremental-migration-playbook.md` §Emergency Rollback Procedures item 6: after a rollback wave, every tenant's `merged_hash` must return to the pre-Base-PR snapshot. Reuses `describe_tenant.py`'s `ConfDScanner`, whose inheritance chain, `source_hash` and `merged_hash` are all read from `da-guard effective` (the values tenant-api `/effective` and the exporter have, never computed in Python, [#1549](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1549), [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)), so da-guard is required (`$DA_GUARD_BINARY` or `da-guard` on PATH; the da-tools image ships it). This tool is a thin CLI ergonomics layer (terse output + exit code). ⚠️ A snapshot only compares against a version with the same `merged_hash` rules: after upgrading da-tools / the exporter to the version that counts one value per threshold ([ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §7), a tenant that writes one threshold under its new and old names on different levels, or a schedule over a lower level's mapping, gets a new `merged_hash`; retake a snapshot taken before the upgrade after upgrading, before the next config change. When a directory holds more than one defaults carrier, the one not selected, which no plane reads, is named on stderr in one `WARN: <file> is ignored on every plane (#1674)` line, the same line as `describe_tenant.py`'s; the exit code is unchanged ([#3230](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3230)).

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads any value, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206); nothing was verified, so it is not a verification mismatch).

> ⚠️ **Since [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) the exit codes follow the same 0/1/2 contract as every other tool (breaking)**: `1` = verification failed (mismatch, tenant not found, duplicate declaration), `2` = caller or environment error, or a crash (nothing verified). They used to be swapped. A script or runbook written to the old Emergency Rollback checklist item 6 ("exit 2 = mismatch") must be updated, or it reads the new `1` (mismatch) as "not 2" and skips the rollback decision.

```bash
# Print effective config + merged_hash for one tenant
da-tools tenant-verify db-fin-a --conf-d conf.d/

# Snapshot pre-Base-PR state (save before the rollback wave)
da-tools tenant-verify --all --conf-d conf.d/ --json > pre-base.json

# Compare after rollback: exit 0 = pass, exit 1 = mismatch, exit 2 = not verified (fix the command or environment, re-run)
da-tools tenant-verify db-fin-a --conf-d conf.d/ \
    --expect-merged-hash 0123456789abcdef
```

**Flags**

| Flag | Default | Description |
|---|---|---|
| `<tenant-id>` | — | Required unless `--all` is given |
| `--all` | false | Verify every tenant under conf.d/ |
| `--conf-d <PATH>` | `conf.d` | Path to the conf.d/ directory. `''` (an unset shell variable, say) ⇒ exit 2, no longer the current directory ([#3406](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3406)). No file da-guard lists as a config file (an empty directory), or a directory da-guard cannot list ⇒ exit 2, `--conf-d` named ([#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751); it relayed da-guard's `no .yaml files found`, the flag unnamed) |
| `--expect-merged-hash <H>` | empty | Compare actual `merged_hash` against this value; exits 1 on mismatch |
| `--json` | false | Emit JSON (for piping to jq diff) |

**Exit codes**

| Code | Meaning |
|---|---|
| 0 | Tenant exists and is declared by exactly one file; if `--expect-merged-hash` supplied, it matched. `--all`: no tenant is declared more than once |
| 1 | Verification failed: tenant not found, `--expect-merged-hash` mismatch, OR **duplicate declaration** (the same tenant in two or more files) (the incremental migration playbook checklist item 6 rollback-decision signal). `--all`: any tenant is declared more than once |
| 2 | Nothing was verified (fix and re-run; never roll back on it): missing tenant_id, conf-d not found or not a directory, `--all` combined with `--expect-merged-hash`, argument errors argparse rejects (unknown flag, extra argument), or da-guard missing, failing or refusing the whole tree (reason on stderr), or no `merged_hash` to compare: the exporter rejecting the whole tree because another tenant is declared twice (entry `"error": "merged_hash_unavailable"`, reason in `detail`, [#1549](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1549), [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)), or a file in the tree the exporter cannot decode or read (the [shared refusal](#confd-refusal)). An uncaught exception (a `Traceback` plus one `ERROR: unexpected internal error` line, [#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090)) and a stdout that cannot be written are also 2. With `--json`, only a partial answer of `--all` (some tenants with a `merged_hash`, some listed as `merged_hash_unavailable`) puts one document on stdout; any other `2` (a single tenant's `merged_hash_unavailable` included, ⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)) leaves stdout empty, the cause on stderr (since [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); it used to be the shared `caller_error` envelope, see the dispatcher exit-code table in [§Global Options](#global-options)) |

Before [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393), `1` and `2` were swapped (`2` = verification failed, `1` = caller error and crash), and a caller error under `--json` left stdout empty.

**Duplicate declaration** ([#2093](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2093)): when one tenant is declared by several files, the tool computes no hash — the scanner keeps just one of them, chosen by filename order, so hashing it would let item 6 pass falsely whenever the stray file sorts first. Single-tenant mode (with or without `--expect-merged-hash`) exits 1 with JSON `{"tenant_id": ..., "error": "duplicate", "files": [...], "detail": ...}` (`files` sorted, conf.d-relative paths); the human output lists each file as `declared in: <file>`. `--all` reports that tenant as an error entry of the same shape (no `merged_hash`), still lists every other tenant, and exits 1; the human `# total:` line counts verified, duplicate-declared (not verified) and without-`merged_hash` (not verified) tenants separately. ⚠️ da-guard refuses a tree with a duplicate declaration as a whole, so the other tenants carry no `merged_hash` either (listed as `merged_hash_unavailable` entries, not counted as verified). Fix: delete the extra declaration so the tenant lives in exactly one file, then re-run (`validate-config`'s `tenant_uniqueness` reports the same state).

---

### Migrate — ConfigMap to Operator CRDs, edge/central split

#### rule-pack-diff

Mechanical diff between two Rule Pack versions — walks `groups[*].rules[*]` `alert` / `record` entries and classifies into added / removed / modified / breaking-label-schema.

```bash
da-tools rule-pack-diff --from <v1.yaml> --to <v2.yaml> [options]
```

**Main Parameters**

| Parameter | Purpose |
|-----------|---------|
| `--from <path>` | Older Rule Pack YAML path |
| `--to <path>` | Newer Rule Pack YAML path |
| `--json` | Emit JSON structured report |
| `--ci` | Exit 1 on breaking changes (CI gate). Breaking = alert removed, label key added/removed, label value change, alert↔record kind swap |

Each file is read once and Prometheus' rule loader reads that content ([#4040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4040)): a file that is not there, cannot be read or is not UTF-8 is exit `2`, one line naming the flag and the path — both at once when both are; a file the loader refuses is named by its flag too.

**Breaking vs informational changes**

| Change | Breaking? |
|---|---|
| Alert removed / renamed | ⚠️ breaking (silencer matchers on alertname silently miss) |
| Label key added / removed | ⚠️ breaking (matcher key absent / extra) |
| Label value change (e.g. `severity: warning → critical`) | ⚠️ breaking (equality matchers miss) |
| Alert ↔ record kind swap | ⚠️ breaking (silencers don't apply to recording rules) |
| PromQL `expr` change | 📝 informational (semantic equivalence undecidable) |
| Annotation change | 📝 informational |
| Any other rule field change (`for:`, `keep_firing_for:`, …; old and new value shown) | 📝 informational |

**Examples**

```bash
# Compare two versions extracted from git
git show v1.0.0:rule-packs/rule-pack-mariadb.yaml > v1.yaml
git show v2.0.0:rule-packs/rule-pack-mariadb.yaml > v2.yaml
da-tools rule-pack-diff --from v1.yaml --to v2.yaml

# CI gate: block merge on breaking changes
da-tools rule-pack-diff --from v1.yaml --to v2.yaml --ci

# Automation-friendly JSON
da-tools rule-pack-diff --from v1.yaml --to v2.yaml --json
```

**Exit codes**

| Code | Meaning |
|------|---------|
| 0 | Diff completed (no breaking changes; or no `--ci` so breaking still exits 0) |
| 1 | `--ci` mode detected breaking changes |
| 2 | Caller error (file missing / parse failure / bad arg) |

---

#### silencer-drift-check

Alertmanager silence drift audit against the v2 rule pack — consumes an `amtool silence query -o json` dump + a rule pack source, lists silences whose matchers no longer match **any** alert in the rule source. If silences are not updated after a rule pack upgrade, the alerts they covered notify again.

`--rule-source` is judged once, as given ([#3901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3901)): one that is not there, cannot be reached, holds an entry that cannot be chosen, or holds no YAML, is exit `2`, one line naming `--rule-source` and the path. ⚠️ **Behaviour change**: `--rule-source ''` used to be read as the current directory (exit 0) and is now exit `2`; a file given with a trailing slash (`rules.yaml/`) used to be read and is now exit `2`; a directory with no YAML says `--rule-source <path>: selects nothing (…)` instead of `no YAML files found at <path>`; a selected file that is gone or unreadable when it is read is exit `2`, naming the file, with no report (it used to print the report without that file) — under `--rule-pack-dir` too.

**Offline-first design**: the tool does NOT connect to AM directly — avoiding VPN / Ingress / Auth-proxy boundary pitfalls. It runs in CI / GitHub Action environments without any AM network connectivity.

```bash
da-tools silencer-drift-check --silences-file <silences.json> --rule-source <path> [options]
da-tools silencer-drift-check --silences-file <silences.json> --rule-pack-dir <DIR> [options]
```

**Main Parameters**

| Parameter | Purpose |
|-----------|---------|
| `--silences-file <path>` | Path to `amtool silence query -o json` output (required) |
| `--rule-source <path>` | Rule pack YAML file or directory (recursive `*.yaml`/`*.yml`, less what `--exclude` matches). Which rule files each file holds is its readers' answer ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)): a plain rule file, a ConfigMap's data values, a PrometheusRule's `spec`, a `kind: List` (what `kubectl get … -o yaml` prints) read as its items. A manifest kubectl reads that holds no ConfigMap or PrometheusRule (a Deployment, say) holds no rule file. Every file chosen (less `--exclude`) must read as a rule file or a manifest: a file that is neither (`_defaults.yaml`, a `Chart.yaml`, a rule pack with `groups` misspelt, a manifest with no `kind`), a ConfigMap or PrometheusRule the API server would refuse (a PrometheusRule with a top-level `groups`, a ConfigMap whose `data` is not a mapping or whose data key lost an indent and became a top-level key), and a rule file the rule loader refuses, are each named as an error (the first kind with the hint to leave it out with `--exclude`); the report is still printed, and the exit code is `2`. Walking, unreadable entries, an `--exclude` that leaves nothing and files with no object: as [`lint`](#lint). ⚠️ Known exception: a ConfigMap data value that neither reading reads (Kubernetes' YAML reading nor Prometheus' rule loader) is taken for a file that is no rule file (an Alertmanager markdown template, say), and is neither read nor reported; so a rule value broken so badly that neither reads it (a tab in its indentation, say) is not read and not reported when it sits in a ConfigMap (a whole file that is a rule file is not judged this way: it is named). |
| `--rule-pack-dir <DIR>` | Instead of `--rule-source`: Take the rule packs of a rule-packs directory as declared (`_lib_consumer_read.rule_pack_files`: the top-level `rule-pack-*.yaml` / `*.yml`; the `threshold-registry.yaml` and `pack-catalog.yaml` beside them are declared too; any other top-level YAML, suffix in any case, and a dangling symlink are named, exit 2). It is the one declaration of what in a rule-packs directory is a rule pack: `validate-config --rule-packs`, CI and the repo lints all go through it, with no hand-written `--exclude`. Not with `--exclude` |
| `--exclude <GLOB>` | Leave out the files of `--rule-source` it matches (repeatable; not read). The same meaning as [`lint`](#lint)'s `--exclude`: no `/` matches the file name, a `/` the path relative to `--rule-source`; `fnmatch.fnmatchcase` |
| `--include-inactive` | Include expired / pending silences. Default: only active silences are checked |
| `--json` | Emit machine-readable JSON instead of human-readable text |
| `--ci` | Exit 1 on orphan silences (CI gate) |

**Full matcher semantics**

The tool implements all four AM matcher combinations (not just `alertname=`):

| `isEqual` | `isRegex` | Semantics |
|---|---|---|
| true | false | `label == value` |
| false | false | `label != value` |
| true | true | `label =~ value` (Go regex, **fullmatch**) |
| false | true | `label !~ value` |

A silence matches an alert iff **all matchers** match the alert's label set. Label set includes the implicit `alertname=<name>` plus the rule's `labels:` block. **Absent labels are treated as empty strings** (AM convention).

**Match coverage reporting**

A silence fails in two opposite directions: an orphan matches nothing and suppresses nothing; an over-broad matcher (a dropped label, a `.*` left in) matches far more than intended and suppresses alerts nobody meant to silence. Orphan detection only sees the first, so the report also lists what each silence actually matches:

| Output | Content |
|--------|---------|
| Text "Match coverage" section | Rules matched per in-scope silence, widest first; the name preview shows at most 3 and spells out `+N more` |
| `coverage[]` under `--json` | One entry per in-scope silence, four fields: `silence_id`; `matchers`, echoed verbatim so a consumer can see what produced the count without re-reading the input file; `matched_rules` (rule definitions); and the deduped `matched_alertnames` (**not truncated**) |
| Summary line / `counts.widest_match` | The largest match count across in-scope silences |

⚠️ `matched_rules` counts rule definitions in the rule source, NOT alerts currently firing — the latter needs live Prometheus / Alertmanager state, which this tool deliberately does not reach for.

Every file-sourced string in the text output (alertname, silence id, matcher value, comment, author) has its control characters escaped to `\x1b` / `\u202e` form before printing. The rule pack comes from whatever path `--rule-source` names (tenant self-service Custom Alerts included) and the silence dump from anyone with Alertmanager write access; a raw ESC or CR in either rewrites the line on a terminal or in a CI log, making one name *display* as a different one. The escaping happens in the text renderer only — `--json` keeps the original strings, since `json.dumps` already escapes control characters losslessly and the machine-readable copy must stay faithful.

**Exit codes**

| Code | Meaning |
|------|---------|
| 0 | No orphan silences (or orphans present but no `--ci`) |
| 1 | `--ci` mode detected orphans or malformed silences |
| 2 | Caller error (`--silences-file` missing or its content unreadable — not UTF-8 (it used to be `unexpected internal error`, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)), not valid JSON, a top level that is not an array — one line naming the flag and the path / `--rule-source` an empty directory / a `--rule-source` file that cannot be read, etc.) |

**Examples**

```bash
# Step 1: grab silences in a network-accessible environment
amtool silence query -o json --alertmanager.url=http://<am>:9093 > silences.json

# Step 2: offline comparison (no AM access needed)
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/

# CI gate: block merge on orphan silences
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/ --ci

# Automation-friendly JSON
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/ --json
```

⛔ **Do not wire `--ci` over a live silence dump** (the CI-gate example above targets a dump captured by hand at cutover). Measured 2026-08-27: all 122 alerts in `rule-packs/` carry a templated `tenant:` label (122 templated / 0 literal), while a silence opened for one tenant usually carries a literal `tenant=<id>` matcher ⇒ such silences all land in the existing templated-label false positive (see the tool's Known limitations), and the gate would fail on **every tenant-level silence**.

---

#### operator-generate

Generate Kubernetes Operator CRDs (PrometheusRule, ServiceMonitor) from Rule Packs. It reads no conf.d.

**No Alertmanager routing** ([#3572](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3572)): routing is rendered only by [`generate-routes`](#generate-routes). AlertmanagerConfig CRDs cannot carry it — the Prometheus Operator prepends a CR's routes before the global routes, forces `continue: true` and by default adds a `namespace` matcher, so the platform routes cannot come first. On the Operator path, `generate-routes --output-alertmanager` produces `alertmanager.yaml`, which goes into a Secret the Alertmanager CR loads through `spec.configSecret`; see [Prometheus Operator integration](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes). `--components alertmanager` and the flags that only fed AlertmanagerConfig (`--config-dir`, `--api-version`, `--receiver-template`, `--secret-name`, `--secret-key`) exit 2 when given, whatever the value: stdout is empty, nothing is written, and the error names the flag with that procedure. The `--json` `summary` has no `alertmanager_configs` key. ⚠️ The v2.9.0 image still has the old behaviour: it accepts these flags, and `all` includes `alertmanager`, reads conf.d and emits one AlertmanagerConfig per tenant <!-- image-caveat: v2.9.0 -->

**Purpose**: Dynamic alert rule deployment in Prometheus Operator clusters; GitOps-friendly CRD YAML generation.

**Syntax**

```bash
da-tools operator-generate [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--rule-packs-dir <DIR>` | Rule Pack directory; the packs are taken from the one declaration, `rule_pack_files` (top-level `rule-pack-*.yaml` / `.yml`; the `threshold-registry.yaml` and `pack-catalog.yaml` beside them are declared too); any other top-level YAML (suffix in any case) or a dangling symlink there is named, exit 2 ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)). Given and not there, not a directory or a symlink loop ⇒ exit `2`, named before anything is generated (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); it used to be a WARNING and the CRDs generated anyway at rc 0, [#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)). A directory with no rule pack in it (empty, or only `threshold-registry.yaml`), or one that cannot be listed ⇒ exit `2` too; with the flag not given the default `rule-packs` is judged the same way (⚠️ **behaviour change**: it used to make 0 PrometheusRules at rc 0, [#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)). Judged only when the chosen `--components` read it. The declared platform packs (`_lib_consumer_read.PLATFORM_PACKS`, i.e. `rule-pack-platform.yaml`) are emitted too, without the rules whose metric source a kube-prometheus-stack install lacks: `_lib_metric_sources.operator_split` derives them from the scrape gate's metric-family table, and each one left out gets a `NOTE:` line on stderr and is listed in that PrometheusRule's `dynamic-alerting.io/operator-excluded-rules` annotation ([#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595); which ones today: [Prometheus Operator integration](integration/prometheus-operator-integration.en.md)). | `rule-packs` |
| `--config-dir <DIR>` | ⛔ No longer used: this tool reads no conf.d. Exit 2 when given (see above); routing uses `generate-routes --config-dir` | — |
| `--output-dir <DIR>` | Write CRDs into this directory. ⚠️ **Writing requires both: this flag set _and_ no `--dry-run`**; if either fails, everything goes to **stdout** and no file is written. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | none |
| `--namespace <NS>` | Target K8s namespace | `monitoring` |
| `--api-version <VER>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given | — |
| `--components <COMP>` | Components to generate: `all` (= `rules` + `servicemonitor`) / `rules` / `servicemonitor`. `alertmanager` exits 2 (see above) | `all` |
| `--receiver-template <TYPE>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given. Receivers are declared in the tenants' `_routing` and rendered by `generate-routes` | — |
| `--secret-name <NAME>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given. Credentials use `secretRef` in the tenants' `_routing` | — |
| `--secret-key <KEY>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given | — |
| `--selector-label <KEY=VALUE>` | Label added to the PrometheusRule and ServiceMonitor (repeatable; overrides a default of the same key) so Prometheus's `ruleSelector` / `serviceMonitorSelector` matches. Use `release=<name>` when your Helm release is not named `kube-prometheus-stack` | PrometheusRule: `prometheus=kube-prometheus`, `release=kube-prometheus-stack`; ServiceMonitor: `release=kube-prometheus-stack` |
| `--gitops` | GitOps mode (sorted keys, no timestamps) | false |
| `--dry-run` | Print output instead of writing files | false |
| `--json` | Output the result report as JSON | false |
| `--kustomize` | Also generate `kustomization.yaml`. ⚠️ Without `--output-dir` it is **mixed into the stdout stream**, and a `Kustomization` is not accepted by `kubectl apply -f -` | false |

**Examples**

```bash
# Basic: CRDs go to stdout (no files written) and can be applied directly
da-tools operator-generate --rule-packs-dir rule-packs/ | kubectl apply -f -

# To write files, name the directory explicitly (#1582: writing is opt-in)
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir ./operator-crds

# GitOps mode
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir ./operator-crds --gitops

# PrometheusRule only
da-tools operator-generate --components rules --output-dir ./operator-crds

# Routing is not this tool: render alertmanager.yaml with generate-routes, then give it to the Alertmanager CR's configSecret
da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager.base.yaml -o alertmanager.yaml

# Dry-run JSON report — stdout is a single JSON document:
#   {"crds": [...], "kustomization": {...}|null, "summary": {...}}
# (progress/summary messages go to stderr, so it pipes cleanly into jq)
da-tools operator-generate --dry-run --json | jq '.crds | length'
da-tools operator-generate --dry-run --json | jq -r '.crds[].metadata.name'
```

---

#### operator-check

Verify Operator CRD deployment status in a Prometheus Operator cluster, checking 6 indicators and generating a diagnostic report.

**Purpose**: Operator integration health check; deployment integrity verification; fault diagnosis.

**Syntax**

```bash
da-tools operator-check [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--namespace <NS>` | The namespace the PrometheusRule / ServiceMonitor / AlertmanagerConfig checks list (no auto-discovery) | `monitoring` |
| `--json` | JSON format output | false |
| `--rule-packs-dir <DIR>` | Rule Pack directory; the packs are taken from the one declaration, `rule_pack_files` (top-level `rule-pack-*.yaml` / `.yml`; the `threshold-registry.yaml` and `pack-catalog.yaml` beside them are declared too); any other top-level YAML (suffix in any case) or a dangling symlink there is named, exit 2 ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)); the PrometheusRule check compares the number loaded in the cluster with the packs here; a declaration that does not cover the directory is exit code `2`, named before the cluster is asked. Given and not there, not a directory or a symlink loop ⇒ exit code `2`, named before the cluster is asked (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); it used to count as 0, reported only as `⚠ WARN PrometheusRule` with no word of the path, rc 0, [#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)). A directory with no rule pack in it, or one that cannot be listed (given or the default) ⇒ exit code `2` too (⚠️ **behaviour change**: an empty directory used to count as 0 at rc 0, [#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)); with the flag not given and the default `rule-packs` not there, the count is not compared and the row says the default is not there (there but no directory is `2`). The declared platform packs (`_lib_consumer_read.PLATFORM_PACKS`, i.e. `rule-pack-platform.yaml`) count too: `operator-generate` emits one PrometheusRule for each ([#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)). | `rule-packs` |
| `--prometheus <URL>` | Prometheus API URL; the exporter target health check runs only when it is given, and is skipped otherwise. Given and its targets not read (unreachable, errored or answered in the wrong shape), that check FAILs and the exit code is 2 — it used to be a warn ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)) | (none) |
| `--secret-mounts <FILE>` | The Secret mount list `generate-routes --secret-mounts-out` wrote for the `configSecret`'s config; check 5 runs only when it is given, and is SKIP otherwise (not judged, never a pass), printing the command that writes the list. Not there, not a regular file, or not that list (unreadable JSON, a `schema` other than `da-tools.secret-mounts/v1`, fields of the wrong shape) ⇒ exit code `2`, named before the cluster is asked ([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)) | (none) |
| `--alertmanager <NAME>` | With `--secret-mounts`: compare with this Alertmanager CR only (default: every one in `--namespace`). Given without `--secret-mounts` ⇒ exit code `2` | (all) |
| `--kubeconfig <FILE>` | kubeconfig path | (none) |
| `--ci` | Exit 1 when any check fails (without it a failure exits 0; kubectl not answering, or `--prometheus` given and its targets not read, is always 2 — see below and [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)) | false |

**Checks Performed**

1. Operator detection: `get` the CRD `prometheusrules.monitoring.coreos.com` by name; fail if the cluster has no such CRD.
2. PrometheusRule: how many in `--namespace` carry `app.kubernetes.io/part-of=dynamic-alerting`, against the number of packs (`rule-pack-*.yaml` / `.yml`, the same declaration) in `--rule-packs-dir` (equal passes, fewer but more than 0 warns, 0 fails); with the default `rule-packs` not there it is not compared (more than 0 warns, 0 fails, saying so); with the CRD not installed it is 0, a fail saying so.
3. ServiceMonitor: at least one in that namespace with that label (else fail; says so when the CRD is not installed).
4. AlertmanagerConfig leftovers: the platform no longer generates AlertmanagerConfigs, so any in that namespace with that label are left from an older version — present warns (delete them: `kubectl delete alertmanagerconfig -n <ns> -l app.kubernetes.io/part-of=dynamic-alerting`; the Operator still prepends their routes before the `configSecret`'s routes), none passes, CRD not installed passes. ⚠️ The v2.9.0 image has it the other way round: 0 warns, CRD not installed warns <!-- image-caveat: v2.9.0 -->
5. Secret mounts (only with `--secret-mounts`, [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)): the list against the Alertmanager CR's `spec.secrets`. In the list and not in `spec.secrets` ⇒ fail: every notification through a receiver reading that Secret fails when it is sent (Alertmanager cannot open the `*_file`) and is lost. In `spec.secrets`, not in the list, and named with the `da-` prefix (the tenant-own Secrets) ⇒ warn: nothing reads it, and if that Secret does not exist the Pod cannot start (the Operator's Secret volumes are not optional); any other name may be the deployment's own (TLS, a sidecar) and is not reported. A list that names any Secret and was written with a non-default `--secret-mount-root` ⇒ fail (the Operator always mounts at `/etc/alertmanager/secrets/<name>/`; the root goes through `posixpath.normpath` first, so a spelling like `/etc/alertmanager//secrets` is the default); an empty list is not judged, as nothing has to be mounted. No Alertmanager CR in `--namespace` (or the CRD not installed) with a non-empty list ⇒ fail; the CR `--alertmanager` names not found ⇒ fail, whether the list is empty or not (nothing was compared). Each CR is judged on its own and named in the detail; with several CRs, no `--alertmanager` and something missing, the detail also suggests `--alertmanager <name>` to compare only the one that uses this `configSecret`; `other_files` (paths outside the root) are counted, not judged. Only the CR is read, never a Secret (no permission on secrets is needed), so whether a key exists inside its Secret is not judged.
6. Target health (only with `--prometheus`): whether every target whose job contains `threshold` or `exporter` is `up`.

**Cluster reads** ([#3207](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3207)): every read goes through `_lib_kubectl` (`kubectl_get` / `kubectl_list`, `kubectl get … -o json`). kubectl not answering — the cluster unreachable, the list forbidden, kubectl not on PATH or timed out — marks the row `caller_error` with exit 2, never "not found". Whether a CRD is installed is a `get` of that CRD by name (`--ignore-not-found`: absent is an answer, a finding, not a failed read). Permissions needed: `get` on `customresourcedefinitions` (cluster scope), and `list` on PrometheusRule / ServiceMonitor / AlertmanagerConfig in `--namespace`; with `--secret-mounts`, also `list` on Alertmanager (`get` when `--alertmanager` is given). ⚠️ **Behaviour change**: an unreachable or forbidden cluster used to make three rows `fail` / "not found" with exit 0 (`--ci` 1) and now exits 2; a failed AlertmanagerConfig read used to warn with exit 0 and is 2 now too.

**Examples**

```bash
# Check monitoring namespace
da-tools operator-check --namespace monitoring

# JSON output (for CI gate)
da-tools operator-check --json
```

---

#### runtime-audit

A **read-only** hard comparison between the rules DECLARED in Git
(`rule-packs/rule-pack-*.yaml` / `.yml`, from the `rule_pack_files` declaration) and the rules Prometheus has actually LOADED
(`GET /api/v1/rules`). Covers the **runtime leg** that the #711/#714 PR-time
drift gates do not.

**Use cases**: incident-time reconciliation button (run after `kubectl
port-forward` — zero new infra); scheduled / CI gate (`--ci`); reload-fail /
hand-edited-configmap / orphan-rule detection.

> **Boundary**: read-only, **no self-healing** — detect → report (exit code) →
> a human decides. Self-healing / a standing reconciliation Operator is
> explicitly rejected (avoids machine-writes-human-plane + the observer-paradox
> recursed one level up). Aligns with the #631/#643/#652 idiom. See
> [custom-rule-governance.md §7.1](custom-rule-governance.en.md).

**Syntax**

```bash
da-tools runtime-audit (--prometheus <url> | --runtime-json <file>) [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--prometheus <URL>` | Prometheus API URL, e.g. `http://localhost:9090` | (none) |
| `--runtime-json <FILE>` | Saved `/api/v1/rules` JSON (offline / fixture) | (none) |
| `--rule-packs-dir <DIR>` | Rule Pack directory; the packs are taken from the one declaration, `rule_pack_files` (top-level `rule-pack-*.yaml` / `.yml`; the `threshold-registry.yaml` and `pack-catalog.yaml` beside them are declared too); any other top-level YAML (suffix in any case) or a dangling symlink there is named, exit 2 ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)). Given or the default, not there, not a directory, not listable, or holding no rule pack is exit `2`, and the message says which (it was "rule-packs dir not found or empty" for all of them, [#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)) | `rule-packs` |
| `--strict-orphan` | Promote ORPHAN (stale loaded rule) to a `--ci` gate failure too | false |
| `--json` | JSON output | false |
| `--ci` | Exit 1 on drift (MISSING/UNHEALTHY; ORPHAN with `--strict-orphan`) | false |

**Exit codes**: `0` no drift, or no `--ci`; `1` drift with `--ci`; `2` caller error: `--rule-packs-dir` is unusable (see the table), a rule pack fails to parse, no runtime source is given, or the `/api/v1/rules` answer cannot be read (unreachable, an error, or `data` / `data.groups` / a group / a rule of the wrong type; a `--runtime-json` file is checked the same way). A `--runtime-json` that does not exist, cannot be opened or whose content cannot be read (not UTF-8 — it used to be a traceback, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445) —, not valid JSON, a top level that is not an object) is named by flag and path. `data: null` used to read as "no rule loaded", reporting every declared rule MISSING ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)). With exit code `2`, `--json` leaves stdout empty, the cause on stderr only (⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it was `{"error": …}`).

**Finding categories**

1. **MISSING** — declared in Git but not loaded (reload fail / projected-volume lag / hand-deleted configmap)
2. **UNHEALTHY** — loaded but `health != ok` (carries `lastError`; series-observation cannot tell this apart from "metric legitimately absent")
3. **ORPHAN** — still loaded but no longer declared in Git (stale; scoped to DECLARED groups so unrelated infra rules are not flagged)

> **⚠️ Limitation (avoiding false positives)**: `declared` = **every** `rule-pack-*.yaml` / `.yml` in `--rule-packs-dir` (any other YAML is named, exit 2). Platform packs can be selectively enabled (projected-volume `optional`); if a deployment loads only a subset, **the disabled packs are reported as MISSING**. Lever: point `--rule-packs-dir` at a directory holding only the enabled packs (the ORPHAN direction is unaffected — it is scoped to declared groups). `declared` also includes the platform pack (`rule-pack-platform.yaml`, [#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)): under the Prometheus Operator, `operator-generate` emits it without the rules whose metric source a kube-prometheus-stack install lacks (named by the stderr `NOTE:` lines and the PrometheusRule's `dynamic-alerting.io/operator-excluded-rules` annotation), so exactly those rules are reported MISSING — they really are not running. Also: `unknown` health (the transient post-reload, not-yet-evaluated state) is **not** flagged UNHEALTHY — only a confirmed `err` is.

**Examples**

```bash
# Incident diagnosis (port-forward to 9090 first)
da-tools runtime-audit --prometheus http://localhost:9090

# CI / scheduled gate
da-tools runtime-audit --prometheus http://localhost:9090 --ci

# Offline fixture (no live cluster)
da-tools runtime-audit --runtime-json rules.json --json
```

---

#### migrate-to-operator

Read existing ConfigMap-based Prometheus rules and produce equivalent PrometheusRule CRD YAML files with a migration checklist. It reads no conf.d and emits no AlertmanagerConfig: the checklist's routing steps point to `generate-routes --output-alertmanager` → Secret → the Alertmanager CR's `spec.configSecret` (see [Prometheus Operator integration](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes)). `--config-dir`, `--receiver-template`, `--secret-name` and `--secret-key` exit 2 when given (the same refusal as [`operator-generate`](#operator-generate)). ⚠️ The v2.9.0 image still reads conf.d and emits one AlertmanagerConfig per tenant <!-- image-caveat: v2.9.0 -->

**Purpose**: Migrate from ConfigMap native format to Operator native CRD; GitOps-friendly conversion; pre-migration validation and preview.

**Syntax**

```bash
da-tools migrate-to-operator [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--source-dir <DIR>` | Directory containing ConfigMap YAML files. Its top-level YAML files are read, listed by da-guard's list-only walk of the directory (`parse-tree --list-only`), so da-guard is required (exit `2` without it); files in subdirectories are not read, and stderr names them; top-level entries that are not read (a dot-prefixed hidden file or directory, a dangling symlink, a FIFO, ...) are each named, with the reason, on one `WARNING:` line. This directory is not a conf.d, so the conf.d refusal does not apply; what each file is, its readers decide ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)): it is first read as the manifest kubectl reads (`da-crdecode`), and the data values of its ConfigMaps that are rule files are migrated; an object that is already a PrometheusRule is not converted and is no error (the exit code is untouched): it is named in a `NOTE:` line on stderr and in the checklist's "Already PrometheusRule CRDs (nothing to migrate)" section (`already_crd` under `--json`); a `kind: List` (what `kubectl get cm -o yaml` prints) is expanded into its items as kubectl expands it, each item an object with an `apiVersion` and a `kind`, and not itself a list; a file that reading refuses is migrated as a rule file when its any-YAML reading (`da-crdecode --any-shape`) is a plain rule file — one mapping that declares `groups`; a file neither reading reads (an annotation value `.inf`, say) goes to Prometheus' rule loader (`da-read prometheus-rules`), and is a rule file when the loader reads `groups` from it; any other file (broken YAML, a top-level list or scalar, a document with no `kind`, a List item kubectl would not apply) stops the whole run at exit `2` with nothing written, every such file named on stderr with the reader's reason (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)). ⚠️ Known exception: a ConfigMap data value that neither reading reads (Kubernetes' YAML reading nor Prometheus' rule loader) is taken for a file that is no rule file (an Alertmanager markdown template, say), and is neither read nor reported; so a rule value broken so badly that neither reads it (a tab in its indentation, say) is not read and not reported when it sits in a ConfigMap (a whole file that is a rule file is not judged this way: it is named). A rule file Prometheus' rule loader refuses, or no `da-crdecode` / `da-read`, stops the run the same way at exit `2` before anything is written, the reason on stderr (stdout empty under `--json`). ⚠️ Before, these got a WARNING (or an `issues` / `errors` entry) and the other CRDs were written, at exit 0. Not there, not a directory or a symlink loop ⇒ exit `2`, named before anything is analysed or written (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); it used to go into `issues` and the checklist and CRDs were written anyway at rc 0, [#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)). There but not listable (da-guard's walk marks the root `unlistable_dir`; mode `0311`, say) ⇒ exit `2` (stdout empty under `--json`; ⚠️ it used to print one `WARNING:` line and make a migration from no source file at rc 0, [#3446](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3446)). There when it was judged but removed before it is read ⇒ exit `2`, nothing written (it used to go into `issues` and write the checklist at rc 0, [#3721](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3721)). No file at the top level that da-guard lists as a config file (an empty directory, only `notes.txt`, every file in a subdirectory) ⇒ exit `2`, nothing written (⚠️ **behaviour change**: it used to write a checklist and CRDs from no source at rc 0, [#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)) | (required) |
| `--config-dir <DIR>` | ⛔ No longer used: this tool reads no conf.d. Exit 2 when given (see above) | — |
| `--output-dir <DIR>` | Write CRDs and the checklist into this directory. ⚠️ **Writing requires all three: this flag set, no `--dry-run`, and no `--checklist-only`** (the same discriminators as the `--json` envelope below); if any fails, everything goes to **stdout** and no file is written. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | none |
| `--namespace <NS>` | Target K8s namespace | `monitoring` |
| `--receiver-template <TYPE>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given | — |
| `--secret-name <NAME>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given | — |
| `--secret-key <KEY>` | ⛔ Only fed the removed AlertmanagerConfig output; exit 2 when given | — |
| `--dry-run` | Preview without writing files | false |
| `--checklist-only` | Generate migration checklist only | false |
| `--json` | JSON output mode | false |

> ⚠️ **There are three top-level `--json` shapes. They are selected in this order** (#1582, all 8 combinations measured):
> 1. `--checklist-only` — **outranks every other flag** (including `--dry-run` and `--output-dir`) ⇒ **checklist envelope** (adds `checklist` / `status`; `prometheus_rules` is a **count**);
> 2. otherwise `--dry-run` **or** no `--output-dir` ⇒ **preview envelope** (`metadata` / `errors`; `prometheus_rules` is a **list of CRDs**);
> 3. otherwise (`--output-dir` set, no `--dry-run`, no `--checklist-only`) ⇒ **write report** (`configmap_files` / `rule_groups` / `tenants` / `total_crds`; `prometheus_rules` is a **count**; `already_crd` lists the source objects that are already PrometheusRules, `{file, name}`, not converted).
>
> ⛔ The key names overlap but the types differ. Consumers must branch in that order — **not on `--output-dir` alone**: `--output-dir DIR --dry-run` yields the preview envelope, not the report.

**One source object gives one PrometheusRule** ([#4041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4041))

- A ConfigMap becomes **one** PrometheusRule whatever number of rule-file keys it has, its groups in the order the manifest gives the keys (those of `data` first, then those of `binaryData`; a manifest exported from a cluster lists keys alphabetically, so the group order may differ from the file in a repository; the rules are the same); a plain rule file is one. `configmap_files` and the summary line count these source objects.
- Object names: a ConfigMap named `prometheus-rules-<pack>` (this platform's rule-pack ConfigMaps) and a `rule-pack-<pack>.yaml` file give `da-rule-pack-<pack>`, the name `operator-generate` gives its object for the same pack; any other source gives `da-rule-pack-<its name, lower-cased>` (a leading `rule-pack-` is not repeated).
- Exit code `2`, with nothing written and no preview printed (`--dry-run`, `--json` and `--checklist-only` alike), each case named: two sources would give one object name; a resulting name is not a valid Kubernetes object name, or is too long for its output file name; a resulting name is the name of a PrometheusRule already in the source directory; two keys of one ConfigMap hold a group of the same name (Prometheus takes that, since they are different rule files; one PrometheusRule cannot hold it).
- Exit code `2`, nothing written (`--dry-run` alike; `--checklist-only` writes no CRD and does not look in the directory), when `--output-dir` already holds a PrometheusRule file of this tool's naming (`da-rule-pack-*.yaml`) that this run does not write: the checklist's steps on the whole directory (the dry-run check, the rollback) would take it too. Files this run writes are replaced as before.
- ⚠️ Earlier versions named a rule pack's object `da-rule-pack-prometheus-rules-<pack>`, and cut a `rule-pack-` out of the middle of a name (`my-rule-pack-foo` was `da-rule-pack-my-foo`; it is `da-rule-pack-my-rule-pack-foo` now). A cluster that applied that output has the old and the new objects after applying the new one, and the same rules load twice; Phase 5 of the checklist lists each object of this plan that was renamed (old name → new name) with the command that finds the old one; one old name may be in more than one namespace, so act only on the one in the namespace the earlier output was applied to; back it up, and delete it once the new one is loaded and every group of the old one is in the new one (a group that is not means it did not come from these sources: do not delete it). Other objects carrying the same label belong to other migrations: leave them.

**Examples**

```bash
# Basic: the checklist and the CRDs go to stdout (nothing is written)
da-tools migrate-to-operator --source-dir configmaps/

# To write files, name the directory explicitly (#1582: writing is opt-in)
da-tools migrate-to-operator --source-dir configmaps/ --output-dir ./migration-output

# Preview migration plan
da-tools migrate-to-operator --source-dir configmaps/ --dry-run

# Checklist only
da-tools migrate-to-operator --source-dir configmaps/ --checklist-only

# JSON report mode
da-tools migrate-to-operator --source-dir configmaps/ --json
```

#### Rollback Procedures

To revert from Operator deployment back to ConfigMap mode:

**Step 1: Stop the Operator path**
```bash
# Delete PrometheusRule CRDs
kubectl delete prometheusrules -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting

# Delete AlertmanagerConfig CRDs left by older versions (if present)
kubectl delete alertmanagerconfigs -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
```

**Step 2: Restore ConfigMap path**
```bash
# Switch Helm values
helm upgrade threshold-exporter ./charts/threshold-exporter \
  --set rules.mode=configmap

# Verify ConfigMap rules have been reloaded
kubectl logs -n monitoring deployment/threshold-exporter | grep "SHA256"
```

**Step 3: Verify**
```bash
# Confirm alerts are firing normally
da-tools drift-detect --dirs conf.d --mode configmap
promtool query instant 'count(ALERTS{alertstate="firing"})'
```

> ⚠️ Rollback does not delete the CRD files you wrote earlier with `--output-dir`; they can be re-applied at any time. If you kept none, re-run the command that produced them (the repo commits no generated copy): `da-tools migrate-to-operator` with the original `--source-dir` plus `--output-dir <dir>` for migration output, `da-tools operator-generate --output-dir <dir>` for CRDs it generated from the rule packs.

---

#### migrate-credentials

Finds receiver credentials **written out** in conf.d, rewrites the ones a tenant owns as Secret references, and lists every place to rotate ([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)). ⚠️ BREAKING (⑤-b): the generator refuses these by the same judgement (`_lib_validation.plaintext_credential_findings`; `generate-routes --validate`'s `credential_plaintext`, [rules](integration/notification-routing.en.md#keep-credentials-in-a-secret)); this tool is the way to migrate. ⚠️ The v2.9.0 image does not have this subcommand yet; the examples below need the next image. <!-- image-caveat: v2.9.0 -->

**Judgement** (owner decision; the tables are the `plaintext` column of `_lib_validation.CREDENTIAL_REF_SITES` and `CREDENTIAL_PLAINTEXT_SITES`):

| Place | Written out |
|-------|-------------|
| slack `api_url`, teams `webhook_url`, rocketchat `url`, pagerduty `routing_key` / `service_key`, email `auth_password`, every reference place under webhook `http_config` | refused: a reference only |
| webhook `url` | taken, unless it carries userinfo (`user:pass@`, or just `user@`) |
| `http_config.proxy_connect_header`, `http_config.oauth2.proxy_connect_header` | refused when present, whatever the value: the platform sets `HTTPS_PROXY` on Alertmanager from a Secret and the tenant writes `proxy_from_environment: true` |
| `http_config.proxy_url`, `http_config.oauth2.proxy_url` | refused with userinfo (same alternative) |
| email `headers`, `http_headers.*.values`, `oauth2.endpoint_params`, `oauth2.claims` | allowed |

It reads each receiver **as its file writes it** (not merged): the tenant's `_routing` (receiver, `overrides[i]`, `routes[i]`) and `tenants.<t>._routing_enforced`, and the platform's `_routing_defaults`, routing profiles and top-level `_routing_enforced` — places no plane reads included (a value written there is in the repository all the same). A file that cannot be read ⇒ exit `2`.

**Output**

1. **Rewrite plan**: each refused value in a tenant's `_routing` becomes `{secret: {key: <key>}}`. The key is derived from the place and the field path (`receiver.api_url`, `overrides.0.receiver.http_config.basic_auth.password`); it must be a valid Secret data key and unique in the tenant, otherwise the value is left and listed for a person. By default the plan is printed as rows (`plan`: file, line, place, tenant, the data key it becomes as `ref_key`), as text or `--json`; nothing taken from a file's text is printed, so there is no diff — run `git diff` after `--write` to see the change. `--write` applies it through `da-guard write`. ⚠️ A value inside a list (`overrides` / `routes` / `http_headers.*.secrets`) rewrites the whole list: comments inside it are not kept.
2. **Secret manifests**: `--manifests-out DIR` with `--write` writes one `da-<tenant>.yaml` per tenant (`kind: Secret`, `stringData`), created 0600, together with the conf.d rewrite or not at all: anything held back (`blocked_after_rewrite`, `rewrite_not_effective`, `rewrite_refused`) writes neither. Without `--write` DIR is only checked, and `manifests[].path` says where they would go (`written: false`).
3. **Rotation list**: file, line, field path and tenant of every written-out credential, never the value; what to do is in [secret-leak-remediation-sop](internal/secret-leak-remediation-sop.md). For a value inside a list the line is the list key's (`line_is_field: false` in `--json`).

Left for a person (`decisions`, with the reason): values in platform places (a URL with userinfo there has its own advice), in places no plane reads (a tenant's `_routing_enforced`, a top-level `_routing_enforced` in a file not named `_…`, a `_routing_defaults` outside its carrier, …: delete it, but it is still on the rotation list), an invalid tenant id (`tenant_id_invalid`: no rewrite, no manifest), a webhook url with userinfo, the four proxy credentials, a key that cannot be derived or is taken, a list holding a value that cannot be written back (only that list is left), and a place that, read back after the rewrite, is still written out (`rewrite_not_effective`: nothing is written). A file no plane reads (a second defaults carrier in a directory, say) is listed under `unread`: the exit code is at least 1, and "No credential is written out" is not printed.

The rewritten tree, on a temporary copy, is judged by the generator (under `--policy`; the generator reads a whole tree from disk, so the copy is the whole conf.d, in a 0700 temporary directory removed when the judgement ends — the written-out values of the other places are in it meanwhile): a reference it would still refuse (say `auth_password` without the policy's `allowed_domains`, an `http_config` reference without `follow_redirects: false`), and a tenant with routing before the rewrite and none after, is listed under `blocked_after_rewrite` (kind / field from a closed vocabulary, `other` otherwise). The run does not count as done, and **`--write` writes nothing** (no manifest, no conf.d file), exit 1: fix the policy or the `http_config` first, then run again.

⛔ Credential values are written only into the `--manifests-out` files. Every string of the report comes from the tool's own constants, file paths, valid tenant ids, derived keys and place paths; a key the user chose in a place path (a header name, a profile name) is printed only as an HTTP token of at most 64 characters, `<key>` otherwise; a derived key must pass the same rule, else it is `key_invalid`.

⛔ **What the tool promises, and what it does not** (owner decision): only that **the credential places it rewrites** are no longer written out — the dry-run rewrite is read back by parse-tree (anchors, aliases and merge keys resolved) and judged again by the same judgement; a place still written out is `rewrite_not_effective` and nothing is written; after the real write the files are read back and judged once more, and a place still written out is exit `2`, saying that conf.d was written but these places are still written out, naming them (never their values) and the manifests written. It does **not** promise to find other copies: another field of the file, a merge source (anchor), a comment, another file, the old value in git history. So every value on the rotation list must be rotated as [secret-leak-remediation-sop](internal/secret-leak-remediation-sop.md) says; rotation is what makes those copies dead. Also: `da-guard write` drops the comment at the end of a line it rewrites.

**Syntax**

```bash
da-tools migrate-credentials --config-dir <DIR> [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <DIR>` | conf.d root; read through da-guard (none usable: exit `2`) | (required) |
| `--write` | Write the rewrite back into conf.d (through `da-guard write`, one batch, all or nothing). Needs `--manifests-out`, else exit `2` and nothing is written — the values need somewhere to go once they leave conf.d; the manifests are written first, conf.d after. With `blocked_after_rewrite` non-empty, or a file that cannot be rewritten (`rewrite_not_effective`, `rewrite_refused`), nothing is written (above). A manifest write failing part-way is exit `2`, naming the manifests written and that conf.d was not changed; a failed `da-guard write` is exit `2`, naming that the manifests were written and conf.d was not changed (or which files a part-way write changed), with the manifest paths; a place still written out when read back after the write is exit `2` (above) | false |
| `--manifests-out <DIR>` | With `--write`, one `da-<tenant>.yaml` per tenant (0600, opened `O_NOFOLLOW`), directly in DIR, for a valid tenant id only. DIR not a directory, the conf.d or inside it, inside a git worktree; a manifest whose real path is inside a git worktree; or a manifest path already there as a symlink, a file that is not regular, a file with another hard link, or a conf.d file ⇒ exit `2`, before anything is written | none |
| `--policy <PATH>` | The deployment policy (`allowed_domains`, `shared_secrets`) the rewritten binding is judged under; as `generate-routes --policy` | none |
| `--json` | The report as one JSON document on stdout (`schema: da-tools.migrate-credentials/v1`; `plan`, `manifests`, `decisions`, `rotate`, `blocked_after_rewrite`, `unread`, `unjudged`, `notes`) | false |

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | nothing written out, no receiver that cannot be judged, and every config file read |
| `1` | found, a receiver that cannot be judged (`unjudged`: a `type` that is no receiver type, a receiver that is not a mapping, an `overrides` / `routes` that is not a list or an item of one that is not a mapping — listed with file, place and reason; fix it as the schema says and run again, the generator refuses it too), or a file no plane reads (`unread`) (the report is the answer; also after `--write`: the rotation list stands; also when the rewrite would be refused and `--write` wrote nothing) |
| `2` | usage / I/O error, no usable da-guard, a file that cannot be read, `--manifests-out` refused, a failed manifest or `da-guard write`, a place still written out when read back after the write |

**Examples**

```bash
# Look only: the rewrite plan, the Secrets to create, the places to rotate
da-tools migrate-credentials --config-dir conf.d

# Apply: the manifests and conf.d together; the manifest directory is outside
# the repository, mounted on its own (da-tools mounts only the current
# directory, and manifests may not be written into a git worktree). Then git diff.
# ⚠️ The container cannot see the host's .git, so inside it the tool cannot tell
# whether /secrets lies in a git repository on the host: make sure $HOME/da-secrets
# is in none (for example when $HOME itself is a dotfiles repository)
mkdir -m 700 -p "$HOME/da-secrets"
docker run --rm --network=host --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace -v "$HOME/da-secrets:/secrets" \
  ghcr.io/vencil/da-tools:v0.0.0-dev migrate-credentials --config-dir conf.d \
  --manifests-out /secrets --write --policy policy.yaml

# Machine-readable rotation list
da-tools migrate-credentials --config-dir conf.d --json | jq -r '.rotate[] | "\(.file):\(.line) \(.location)"'
```

---

#### rule-pack-split

Split Rule Packs into edge (Part 1) and central (Parts 2+3) layers for Federation Scenario B.

**Purpose**: Multi-cluster Federation scenarios; separate edge and central deployment.

**Syntax**

```bash
da-tools rule-pack-split [--rule-packs-dir <dir>] [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--rule-packs-dir <DIR>` | Rule Pack directory; the packs are taken from the one declaration, `rule_pack_files` (top-level `rule-pack-*.yaml` / `.yml`; the `threshold-registry.yaml` and `pack-catalog.yaml` beside them are declared too); any other top-level YAML (suffix in any case) or a dangling symlink there is named, exit 2 ([#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)). The declared platform packs (`_lib_consumer_read.PLATFORM_PACKS`, i.e. `rule-pack-platform.yaml`) are left out: they are platform self-monitoring, not part of the tenant rules' edge / central split ([#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)). | `rule-packs/` |
| `--output-dir <DIR>` | Output directory. `-` is not a directory and is refused (exit code `2`, [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)) | `split-output/` |
| `--operator` | Output PrometheusRule CRD YAML instead | false |
| `--namespace <NS>` | Namespace for the CRDs | `monitoring` |
| `--gitops` | GitOps mode (sorted keys, reproducible output) | false |
| `--dry-run` | Write no files | false |
| `--json` | Print the report as JSON | false |

The tool only performs the Scenario B edge / central split; an option to choose the Federation scenario is not implemented yet. The output format is chosen with `--operator` / `--gitops`.

**Output Structure**

```
split-output/
├── edge-rules/       (Part 1: normalization recording rules)
│   └── rule-pack-<db>.yaml
└── central-rules/    (Parts 2+3: threshold normalization and alerts)
    └── rule-pack-<db>.yaml
```

When a group name lacks a `-normalization` / `-threshold-normalization` / `-alerts` suffix, the tool routes its rules one by one by data locality (recording rules to edge, alerts to central) and prints a WARN line.

When edge rules read a threshold-exporter series that exists only on central (for example the kubernetes pack's tenant set reads `tenant_metadata_info`), the tool prints one `NOTE: edge must federate from central (<file>): <series>` line per file, and the `--json` report lists the same in `validation.edge_central_inputs`; a last line prints a `match[]` that covers all of them; add these series to the edge's federation job ([multi-cluster integration guide](integration/federation-integration.en.md#series-the-edges-pull-from-central)).

**Examples**

```bash
# Scenario B hierarchical split
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir federation-split/
```

---

### Decommission — Offboard tenants, retire metrics

#### offboard

Offboard tenant configuration and related resources.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

**Purpose**: Cleanup when tenant lifecycle ends.

**Syntax**

```bash
da-tools offboard <tenant> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `<tenant>` | Tenant ID |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <PATH>` | Tenant config directory. ⚠️ The default points at a repo-internal path that does not exist in the image — pass it explicitly | `components/threshold-exporter/config/conf.d` |
| `--execute` | **Actually perform the change** (default is pre-check / preview only, nothing is written) | false |
| `--state <PATH>` | The JSON `tenant-api state show` prints (`-` reads stdin): every state record as tenant-api's own parse function read it ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §12). Used to list the group memberships, view `filters` and federation subset that reference this tenant ([#2883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2883)). The old input (a saved ConfigMap) is refused with the commands that produce the JSON. The file is read once: the path must be a regular file (a directory, or a FIFO such as `<(...)`, exits `2` — pipe into `-` instead), its content UTF-8; `--state ''` exits `2` instead of reading as not given (⚠️ Breaking, [#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)) | — |
| `--skip-state-check` | Allow `--execute` when the state store references cannot be determined: no `--state`, or a record it uses (groups, views, the tenant's subset) tenant-api cannot use (a `problem` in the JSON) | false |

Without `--execute` it is already a preview; there is no separate dry-run flag.

**Output**

A pre-check report: where the tenant file is, whether any other file references the tenant, and the metrics it has set. A config file that cannot be parsed is named and fails the pre-check (the cross-reference check cannot see inside it). With `--execute` it deletes every tenant file that declares the tenant, at any depth (the exporter reads the whole tree: `<config-dir>/<tenant>.yaml` and `team-eu/<tenant>.yaml` alike; when `<tenant>.yml` or another tenant file declares it too, that one as well, or the exporter keeps serving it from there; a `_` platform file, a subdirectory's `_defaults.yaml` and a file named for the tenant that does not declare it are not deleted, only cross-file references) — not by itself: it hands [`da-guard write`](#guard) one batch of `delete` entries ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2: only Go writes conf.d, #3206), which judges each file as a move's source (a regular file, not a symlink, read by a reader, read by parse-tree) and the whole tree once with them gone (the tree must not get worse); a refusal is named line by line, exit `2`, nothing deleted. The pre-check (with or without `--execute`) includes the same batch asked with `--dry-run`: a refusal is `2` there too, and "✅ Pre-check 通過" is printed only once it passes. It deletes **without a backup** (back it up yourself or rely on git), and does **not** touch Recording / Alert rules (an option to clean up rules is not implemented yet); at the end it reminds you to also remove the `tenant=<tenant>` routing from Alertmanager.

Groups, views and federation subsets live in tenant-api's state store, not in conf.d; a `_groups.yaml` or similar left in conf.d only gets a ⚠️ saying it is no longer read, and is not used as the answer. With `--state` the report lists the state store references and the tenant-api call that removes each; a legacy file left in conf.d whose record the state store lacks is imported by tenant-api at its next start, so its references are listed too (e.g. `DELETE /api/v1/groups/{id}/members/{tenant}` to remove the member; when the tenant is the group's only member, deleting the whole group, [#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)); the tool itself never writes the state store. The AccountID allocation is listed for information only (it is never reused). Without `--state`, or when a record it uses (groups, views, the tenant's subset) carries a `problem` (tenant-api cannot use it; the record and the reason are named, and it is never read as empty), this item reads "undetermined", and `--execute` runs only with `--skip-state-check` added. The federation whitelist and the AccountID registry are not part of the judgement; a `problem` on them does not block offboarding.

**Examples**

```bash
# Pre-check only by default (writes nothing)
da-tools offboard db-old --config-dir ./conf.d
# Actually offboard (get the state as tenant-api reads it for --state first)
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
# From a backup: docker run -i --rm <the deployed tenant-api image> state show --from - < backup.yaml > state.json
da-tools offboard db-old --config-dir ./conf.d --state state.json --execute
```

**Reading (ADR-203 §2, #2906)**: which files there are and what each holds (the cross-file reference search included) are `da-guard parse-tree`'s, the yaml.v3 reading. The files deleted are every tenant file, at any depth, whose `tenants:`, as parse-tree reads it, declares the tenant, each declaring this tenant and no other; any one that also declares another tenant fails the pre-check (deleting it would offboard someone else) and none is deleted. A file parse-tree cannot read is named and blocks `--execute`. No usable da-guard is exit `2`.

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success: the pre-check passed or only warned (e.g. a cross-file reference), either way with `da-guard write --dry-run` passing the same batch; with `--execute` the tenant file was deleted (no file there when `da-guard write` judges it, nothing deleted, is `2`) |
| `1` | The pre-check failed (no tenant file declares the tenant — a file named for it that does not declare it is named as "`<path>` 檔名是 `<tenant>` 但沒宣告它（宣告了 …）", with none at all it is "找不到設定檔案"; or a file to delete also declares another tenant, named in the report), with or without `--execute`; or I/O failed (#2179). A conf.d holding a path parse-tree cannot read never gets this far: it is refused with `2` before the pre-check (the [shared refusal](#confd-refusal), #3206) |
| `2` | Caller error: arguments argparse rejects (missing tenant positional, unknown flag); a `--config-dir` (given, or the default) that is no usable directory — not there, not a directory, not reachable, not listable, or changed after it was judged — one line naming `--config-dir`, nothing read or deleted ([#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902); an empty value used to be read as the current directory); a `<tenant>` the ADR-202 tenant-id rule refuses (the rule named, nothing read or deleted); a `--state` that cannot be read, is not `tenant-api state show` JSON (an unknown `schema`, the old ConfigMap / state directory inputs), holds no records, or holds keys that are not tenant-api state records; `--execute` without `--skip-state-check` while there is no `--state` or a record it uses carries a `problem`; `da-guard write` refusing the delete, with or without `--execute` (the config file is a symlink, its removal worsens the tree, …: each named on stderr, nothing deleted; the pre-check report is printed, without its pass line); no usable da-guard |

---

#### deprecate

Deprecate metrics: remove `<m>`, `<m>_critical`, `custom_<m>`, `custom_<m>_critical` from `defaults:` / `optional_overrides:` / tenant files; on the tenant plane also the dimensional keys `<name>{…}` of those four names.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)). That includes a carrier the exporter drops only because of a key this round would delete (for example `old_metric: disable` under `defaults:`): this tool no longer repairs such a tree; fix that file by hand first, then run it again. `--subtree` too: it judges by the index of the whole `--config-dir` tree, so a path outside the subtree refuses it as well; a subtree carrier's valid string values are not affected.

**Purpose**: Gradually retire old metrics; maintain version compatibility.

**Syntax**

```bash
da-tools deprecate <metric_keys...> [options]
```

**Required Parameters**

| Parameter | Description |
|-----------|-------------|
| `<metric_keys...>` | One or more metric keys (space-separated) |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <PATH>` | Tenant config directory. ⚠️ The default points at a repo-internal path that does not exist in the image — pass it explicitly | `components/threshold-exporter/config/conf.d` |
| `--execute` | **Actually perform the change** (default is pre-check / preview only, nothing is written) | false |
| `--subtree <DIR>` | Work on this subtree of `--config-dir` only: a path relative to `--config-dir` (e.g. `team`, `team/db`) that must be a directory the exporter's walk enters; an absolute path, one holding `..`, one that is not there or is no directory is exit 2. A name starting with `-` is written `--subtree=<name>`. Without it the run is the conf.d root level: the carrier health check runs on every `_`-prefixed file at this level (whether the exporter can read the values under `defaults:`, judged the way yaml.v3 does); with it the check is skipped (string values are legal on the subtree plane and take effect). The tool cannot infer which it is, so the default is fail-closed. The run's index is always the whole `--config-dir` tree, and the shared refusal is taken on the whole tree; the writes stay in the subtree. ⚠️ Breaking ([#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)): it replaces `--plane subtree --root-dir <root>` — `--config-dir` used to be the subtree and `--root-dir` the root; `--config-dir` is now always the root (the exporter's `-config-dir`) | (none) |

**Output**

Deletes those keys from `defaults:` and `optional_overrides:` (the declared tier, names only) in `_defaults.yaml` / `.yml`, and from the non-`_`-prefixed tenant files in the flat directory, naming each removed key and its old value; an emptied `defaults:` / `optional_overrides:` is dropped entirely; a carrier holding none of them is named and left untouched. It does **not** write `disable`: `defaults:` is `map[string]float64`, so a string there makes the exporter drop the whole root carrier ([#1787](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1787)). When the carrier health check (see `--subtree`) finds a file the exporter cannot read, the whole run degrades to a preview: nothing is written, rc 1; an empty value under `defaults:` only warns. Reading, and the confirmation before a write ([ADR-203](adr/203-conf-d-is-parsed-once.en.md) §2, #2906): which files there are, what each holds and which keys to delete are all `da-guard parse-tree`'s (the carrier health check judges by the tag yaml.v3 reads: `!!int` / `!!float` is read, `!!null` only warns, anything else drops the file; a file parse-tree cannot read is refused whole); `--execute` writes through `da-guard write` ([#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)): every file it rewrites (all metrics merged, one write per file) goes to one `da-guard write` call, judged as a batch, and one refusal (e.g. a symlinked file, a re-encode that would change a node other than the deleted ones) writes not a byte, rc 1, each refusal named at the end; only when all pass are the files written, and a failure part-way (a write error, another writer changing a file meanwhile) is rc 2, the message naming the files already written, which are not rolled back. With `--subtree` the edit judges the subtree's paths in the `--config-dir` tree (a subtree carrier's legal string value is written as usual). Where the directory selects another carrier, a defaults spelling no reader reads (a `_defaults.yml` beside `_defaults.yaml`) is not written: if it still holds a key of the metric, that is a residue, rc 1. Before anything is written (preview and `--execute` alike) the tool asks the exporter through `da-guard key-refs` ([#1822](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1822)): a root-level `_`-prefixed file in the `parse_failed` (judged on the root-level `_` files alone, with this run's writes applied, in an otherwise empty temporary directory; when that check cannot answer, the current verdict stands — never a pass) or `unreadable` of the exporter's own load degrades the run the same way (rc 1); keys the exporter normalises onto the metric (legacy spellings from its alias table, `_critical`, dimensional keys in any spelling) are listed and removed exactly like the canonical key, and such spellings in a `_`-prefixed file below the root count as residue; da-guard's stderr is passed on whole (behind a `  da-guard| ` prefix). When `key-refs` cannot answer (any exit 2 from it included), the tool prints 未體檢 ("not checked") with the reason and otherwise behaves, and exits, as before; with no usable da-guard (`$DA_GUARD_BINARY`, then `$PATH`) parse-tree cannot read the tree either: exit 2; Step 3 then also reminds to check the alias table's old spellings. The tool does not write into subdirectories, but the completeness rescan looks down into them: residue in a subtree's own `_defaults.yaml` or a tenant file's `tenants:` block clears by running `--subtree` on that subtree as the printed guidance says; the `tenants:` / `profiles:` blocks of root-level `_`-prefixed files are out of reach and any residue there has to be removed by hand; blocks the exporter does not read or drops only warn. The write-back removes only the deprecated nodes: every other node, comment and scalar spelling stays as it was; only the layout is redone (2-space indentation, one space before a trailing comment, blank lines may go); ⚠️ removing items from `optional_overrides:` rewrites the whole list, dropping comments inside it and writing the items as double-quoted strings. ⚠️ NOT GUARDED: which plane a directory is still comes from `--subtree` (given, da-guard's verdict on `_`-prefixed files is not used); a file parse-tree cannot read is still refused even where the exporter accepts it.

**Examples**

```bash
# Deprecate several metrics
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/etc/config:rw \
  ghcr.io/vencil/da-tools:v0.0.0-dev \
  deprecate old_metric_1 old_metric_2 \
    --config-dir /etc/config \
    --execute
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Success |
| `1` | Deprecation incomplete; every cause is printed in the output. ⚠️ Preview mode reaches the same verdict on the same tree |
| `2` | Invalid config directory, a write-back failed (part-way: the files already written are named), a caller error from da-guard write, or no usable da-guard |

---

#### migrate-builtin-defaults

Remove copies of the platform's built-in thresholds ([#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)). Once the readers (exporter, da-guard, tenant-api) build in the thresholds the platform ships armed, a tree that writes the same number as the built-in value holds a copy: it pins the day's number, and the platform's later recalibrations never reach it. This command finds those values in the root `defaults:` and in tenant files and, with `--apply`, removes them through `da-guard write`. It also rewrites built-in keys switched off with a root `null` or an `optional_overrides:` listing to `"disable"` (since the built-in layer neither switches them off).

Every judgement is a reader's: the built-in table and each key's state in the tree come from `da-guard effective`; whether a value is a copy is decided by applying the deletions to a scratch copy of the tree and comparing what `da-guard served-values` serves before and after — a value whose removal would change anything served to any tenant (for example a tenant value overriding a subdirectory's) is kept and named.

Both writes need the exporters to carry the built-in table: once its copies are removed, an exporter without the table serves nothing for those keys; a released exporter without it that reads a root `"disable"` drops the whole root `_defaults.yaml`, and every tenant's root rows go with it. So `--apply` needs `--exporter-digest`, the built-in table digest of every exporter that reads the tree (its `da_config_builtin_defaults_info{digest}`), and writes nothing when it is missing or any differs from this command's. Do the rewrites in the same change that upgrades the exporters, and the deletions only once all of them are upgraded (see the incremental migration playbook's [Checks before upgrading the platform](scenarios/incremental-migration-playbook.en.md#checks-before-upgrading-the-platform)).

The files written are re-laid out by `da-guard write` (indentation, the space before an end-of-line comment, blank lines); values and comments stay. Review the diff in version control before applying.

**Syntax**

```bash
da-tools migrate-builtin-defaults --config-dir <PATH> [--apply] [--exporter-digest <DIGEST> ...] [--keep <KEY> ...]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--config-dir <PATH>` | The conf.d directory (required) | — |
| `--apply` | Write (default: preview, nothing written) | false |
| `--exporter-digest <DIGEST>` | The built-in table digest of an exporter that reads this tree; once per cluster the conf.d feeds. Required when `--apply` has anything to write | — |
| `--keep <KEY>` | Leave this key's values alone (a number pinned on purpose); repeatable | — |

**Examples**

```bash
# Preview
da-tools migrate-builtin-defaults --config-dir conf.d
# Delete only after every cluster's exporter is upgraded
da-tools migrate-builtin-defaults --config-dir conf.d --apply --exporter-digest <DIGEST>
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Previewed or written. A value equal to the built-in one whose removal would change what is served (it overrides another layer) is no copy: named, not deleted, and no failure |
| `1` | An exporter digest differs from this command's built-in table: neither the deletions nor the rewrites are written |
| `2` | Invalid config directory, unreadable tree, unusable da-guard, `da-guard write` refused, or `--apply` with something to write and no `--exporter-digest` |

---

### Bridge — Integrate an external Alertmanager, federation, notifications

#### test-notification

Multi-channel notification connectivity testing — verify reachability of all configured receivers and report status.

When the conf.d holds a path da-guard validation names, this tool refuses with `2` before it reads or writes anything, each path named (the [shared refusal](#confd-refusal), [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)).

The receivers tested are taken from each tenant's `_routing` as the route generator (`generate-routes`) resolves it — `_routing_defaults` (subdirectory levels included), routing profiles, the platform file's `tenants:` overlay and tenant files in subdirectories all count, matching the per-tenant receivers the generator renders; only per-tenant receivers are tested — the platform-enforced (`_routing_enforced`, NOC) receiver the generator also renders is not ([#2752](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2752)). A tree the route generator refuses while reading it (an unreadable file, a tenant declared in two files, a routing-tree error, an invalid tenant id) has no receiver tested and exits 2. ⚠️ What the generator refuses only when it renders the receivers (for example, two receivers rendered with the same name) is not checked here and is tested as usual. The list tested is the generator's own verdict on each slot (the main receiver, `overrides[i]`, `routes[i]`); this tool does not walk `_routing` itself ([#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076)). Only receivers the generator renders are sent; a slot it does not render is still listed, never sent, and counts as failed — `INVALID_URL` / `INVALID_CONFIG` when the generator (`build_receiver_config`) refuses the receiver's **own config**, `NOT_RENDERED` with the generator's reason when it skips the slot at the routing level (for example an override with no `alertname` / `metric_group`, `routes[i]` with an unsupported key, and every `overrides` / `routes` entry of a tenant whose main receiver is refused or missing). With `--policy` the verdict is the generator's under the same `--policy`: a slot its `allowed_domains` refuse is `POLICY_REFUSED` ([#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)). To check whether the generator accepts the whole config, run `generate-routes --validate`.

**Usage**

```bash
da-tools test-notification --config-dir <PATH> [--tenant <NAME>] [--dry-run] [--json] [--ci] [--timeout <SEC>] [--rate-limit <SEC>] [--policy <FILE>]
```

**Parameters**

| Parameter | Description | Default |
|-----------|-------------|---------|
| `--config-dir` | Path to conf.d/ directory (required) | - |
| `--tenant` | Test only this tenant (omit to test all) | all |
| `--dry-run` | Check receiver config and URL format by the route generator's verdict and the port range 1-65535, do not send (hostname encoding is checked only when a request is sent) | - |
| `--json` | JSON output. A receiver URL is a credential field (a Slack / Teams webhook's path is its token): `url_tested` keeps only the scheme, host and port, the rest printed as `<redacted>` (e.g. `https://hooks.slack.com/<redacted>`); a receiver credential value quoted in `detail` is masked too (in text output as well) | - |
| `--ci` | CI mode: exit 1 if any receiver fails | - |
| `--timeout` | Timeout per receiver in seconds, applied to both connecting and waiting for the response; a timeout in either phase is reported as `TIMEOUT` ([#2965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2965)). Must be above 0, fractions allowed; `0`, negatives, `nan`, `inf` and values above `9223372036` (`threading.TIMEOUT_MAX`) are refused with exit code `2` ([#2957](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2957)) | `10` |
| `--rate-limit` | Seconds to wait between each test (>= 0, fractions allowed; `0` = no wait; a negative value, `nan` or `inf` exits `2`) | `0.5` |
| `--policy <FILE>` | Deployment policy file (the one `generate-routes --policy` takes, read by the same resolver, [#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)): a receiver its `allowed_domains` refuse is not sent, is marked `POLICY_REFUSED` and counts as failed; an unusable file or a `min_generator_version` newer than this tool exits `2` (stdout empty under `--json`, [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)). Without it the allowlist is not applied and one `NOTICE` line goes to stderr; the exit code is unchanged, and `policy_applied` in `--json` says which | (not applied) |

**Supported Receiver Types**

`webhook`, `slack`, `teams`, `pagerduty`, `rocketchat`, `email` (SMTP connectivity check)

**Statuses**

Each receiver's result is one of the following (the status column of the text output, `status` in `--json`). Only `OK` and `DRY_RUN` count as passed, `SKIPPED` is counted apart, and everything else counts as failed. Connection-phase errors are classified by exception type, not by matching the error message ([#2995](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2995)).

| Status | Meaning |
|--------|---------|
| `OK` | The receiver returned a successful HTTP response |
| `DRY_RUN` | `--dry-run`: the route generator renders this receiver and the port is 1-65535; nothing was sent. Whether the hostname can be encoded (IDNA) is checked only when a request is sent, so a dry run does not cover it |
| `SKIPPED` | No testable URL (for example `email`) |
| `TIMEOUT` | Connecting or waiting for the response took longer than `--timeout` |
| `CONNECTION_REFUSED` | The peer refused the connection (nothing listening on the port, or a firewall rejecting with RST) |
| `CONNECTION_ERROR` | Any other connection error: DNS resolution failure, connection reset, connection closed after the request without a response, network unreachable. When an HTTPS proxy's CONNECT fails, the detail is prefixed with `via proxy: `: the proxy hop failed |
| `TLS_ERROR` | TLS error: certificate verification failed, https to a plain-http port, handshake failure |
| `AUTH_ERROR` | HTTP `401` / `403` |
| `HTTP_ERROR` | Any other HTTP error status, or a malformed or truncated response (detail starts with `malformed response:`) |
| `INVALID_URL` | The route generator (`build_receiver_config`) refuses the receiver's own config because its URL field (`smarthost` for email) is given but malformed or not a string, the port is not 1-65535, or at send time the hostname cannot be encoded or the URL is refused (no request was sent) |
| `INVALID_CONFIG` | The route generator (`build_receiver_config`) refuses the receiver's own config for another reason (for example a missing required field — a URL field that is missing, empty or null included, an unknown `type`, an optional field of the wrong type; an entry or tenant with no `receiver`, or a `receiver` that is not a mapping, too), matching the generator's verdict |
| `POLICY_REFUSED` | The `--policy` `allowed_domains` refuse this receiver (its host is not listed), so the generator does not render it; no request was sent. The detail is the generator's reason plus the fix (add the host to `allowed_domains` in the `--policy` file, or correct the tenant's receiver URL). When the main receiver is refused, the tenant's child slots are `NOT_RENDERED` ([#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)) |
| `NOT_RENDERED` | The route generator skips this slot at the routing level, so Alertmanager never gets it (no request was sent): `overrides[i]` / `routes[i]` itself is unusable (for example no matcher, an unsupported key, not a mapping), or the tenant's main receiver is not rendered, so none of its children is. The detail is the generator's own reason; under a main receiver that is not rendered, a child with a defect of its own is also reported with that reason (`NOT_RENDERED`) until the main receiver is fixed; when `overrides` / `routes` is not a list, the row is `<tenant>-overrides` / `<tenant>-routes` ([#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076)) |

For `TIMEOUT`, `CONNECTION_REFUSED`, `CONNECTION_ERROR` and `TLS_ERROR` the detail is cut at 80 characters (the `via proxy: ` prefix included); longer error messages are truncated. With `https_proxy` / `http_proxy` set, these statuses may describe the hop to the proxy: a closed proxy port is `CONNECTION_REFUSED`, an unresolvable proxy host is `CONNECTION_ERROR`, and an `HTTP 502` an http receiver gets through the proxy is `HTTP_ERROR`. Only a failed HTTPS CONNECT carries the `via proxy: ` prefix (including a proxy answering `504 Connection Timed Out`, which is then not `TIMEOUT`).

**Examples**

```bash
# Test all tenant receivers
da-tools test-notification --config-dir conf.d/

# Test a specific tenant
da-tools test-notification --config-dir conf.d/ --tenant db-a

# Dry-run (URL validation only)
da-tools test-notification --config-dir conf.d/ --dry-run

# CI gate
da-tools test-notification --config-dir conf.d/ --ci
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | All receivers reachable (or non-CI mode) |
| `1` | CI mode: one or more receivers failed (unreachable, an invalid receiver config or URL, a slot the generator does not render, `NOT_RENDERED`, or one the `--policy` refuses, `POLICY_REFUSED`; even under `--dry-run`, which connects to nothing). Without `--ci` the code is always `0`, but `status` in `--json` and `Overall` in the text report still read `fail` / `FAIL` |
| `2` | Caller error: a file under `--config-dir` cannot be read (content not UTF-8 or not valid YAML; the message names the file, #1654), or the route generator refuses the tree while reading it (stderr carries the generator's own refusal; #2752; stdout empty under `--json`, ⚠️ Breaking, [#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617): it printed `status: caller_error`, `reason: routing_tree_refused`); `--policy` unusable or its `min_generator_version` newer than this tool (the cause only on stderr, stdout empty under `--json`, #3142) |

#### byo-check

Automated BYO Prometheus & Alertmanager integration verification (replaces manual curl + jq steps).

**Purpose**: Verify BYO environment tenant label injection, threshold-exporter scrape, Rule Pack loading, and Alertmanager routing configuration.

**Syntax**

```bash
da-tools byo-check <target> [options]
```

**Required Parameters**

| Parameter | Description | Values |
|-----------|-------------|--------|
| `<target>` | Verification target | `prometheus` / `alertmanager` / `all` |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--prometheus <URL>` | Prometheus Query API URL | `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager API URL | `http://localhost:9093` |
| `--json` | JSON structured output (for CI) | false |

**Checks**

| Target | Checks |
|--------|--------|
| `prometheus` | Connection health, cluster identity (`cluster_identity`: `global.external_labels.da_cluster` has a value in the configuration this Prometheus loaded, [ADR-401](adr/401-multi-cluster-deployment.en.md); no value fails, a configuration that cannot be read is a caller error; an endpoint that answers HTTP 404 — a query layer such as Thanos Querier — is a skip: check each Prometheus behind it with `federation-check edge`; not measured against a real Thanos. VictoriaMetrics has no such configuration, so every `up` series is checked for `da_cluster` instead: one without it fails; no `up` series at all, or more than one cluster, is a warning. ⚠️ The v2.9.0 image treats VictoriaMetrics as a configuration that cannot be read <!-- image-caveat: v2.9.0 -->), no `tenant` among the external labels (`external_labels_tenant`, [#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434): a value fails; not listed when the configuration cannot be read), the jobs scraping tenant exporters drop the series names only the platform serves (`reserved_series`, [#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140): fails when one does not; judged: a job named `tenant-exporters` or whose configuration writes `tenant`, except one whose `metrics_path` ends in `/federate` or `/probe` (with no relabel step writing `__metrics_path__`) or that discovers nodes; check yourself the ones whose `tenant` comes from `labelmap`, `file_sd` or the exporter), tenant label injection (Step 1), threshold-exporter scrape (Step 2), Rule Pack loading (Step 3), recording rules output, vector matching, every tenant with a threshold has `tenant_metadata_info` (`step7_tenant_metadata`: fails when one is missing; no Kubernetes alert of that tenant fires) |
| `alertmanager` | Connection ready, tenant routing, inhibit_rules, active alerts, silences |

Only a `✗` makes the result fail. A `⚠` does not, so go through those lines yourself. What these `prometheus` checks mean:

| Check | Meaning |
|---|---|
| `step1_tenant_label` | The tenants in the `tenant-exporters` job. `warn` when it has no targets, or when a target lacks the `tenant` label |
| `step3c_mysql_max_connections` | Whether mysqld_exporter sends `max_connections`; if not it is a `warn`, and the connection usage alerts never fire |
| `step4_disk_recipe_prereq`, `step5_disk_iops_recipe_prereq` | Whether data arrives for the tenants that declared a disk or disk I/O alert. Only tenants with a running Pod in a namespace named like the tenant ID are judged; the others are left out. `skip` when nobody declared one; `warn` when no tenant can be judged, or only some of those have data; `fail` when none has data |
| `step6_infra_tenant_label` | `warn` when cAdvisor or kubelet series carry a scrape-written `tenant`. Samples only `container_cpu_usage_seconds_total` and `kubelet_volume_stats_capacity_bytes` |
| `step8_tenant_namespace` | Whether each declared tenant has a Pod in the namespace of the same name. If not, `warn` with the tenants listed: CPU, memory, disk and Pod state alerts never fire for them. Ignore it for a tenant whose workload runs outside the cluster. `skip` when there is no Pod data. With several clusters, the central one can only tell "matches in at least one cluster": run it on each edge |

**Examples**

```bash
da-tools byo-check prometheus --prometheus http://prometheus:9090
da-tools byo-check alertmanager --alertmanager http://alertmanager:9093
da-tools byo-check all --json
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | All checks passed |
| `1` | One or more checks failed. ⚠️ **Behaviour change** ([#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)): `prometheus` has a new item, `cluster_identity`; a Prometheus without `global.external_labels.da_cluster` used to pass and is now `1` |
| `2` | Caller error: Prometheus or Alertmanager unreachable, or a query / rules / status API call failed, answered in the wrong shape, or answered a count that is not a finite number (the check is still listed as FAIL, but the exit code is 2, not 1); or arguments argparse rejects. Every step's query counts: a failed Step 3b or E2E query used to produce no check; a failed Step 4 / 5 follow-up query used to be a warn; Alertmanager alerts / silences that could not be read used to be a warn, and an alerts answer that is not an array passed; a Step 3 rules answer with `status: error` or no `groups` used to read as "no rule groups", exit code 1; an Alertmanager status answer missing `config` or `config.original` (required by the AM v2 API), whose `config` is null or not an object, whose `original` is not a string, or whose body is not an object used to read as "no tenant routing" (warn, exit code 0) ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)) |

---

#### federation-check

Multi-cluster federation integration verification (the checks of the [multi-cluster integration guide](integration/federation-integration.en.md#verify)).

**Purpose**: Verify edge cluster external_labels and federate endpoint, central cluster edge metrics reception and recording rules, end-to-end cross-cluster alert state.

**Syntax**

```bash
da-tools federation-check <target> [options]
```

**Required Parameters**

| Parameter | Description | Values |
|-----------|-------------|--------|
| `<target>` | Verification mode | `edge` / `central` / `e2e` |

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--prometheus <URL>` | Prometheus URL (central for e2e, or target for edge/central) | `http://localhost:9090` |
| `--edge-urls <URLS>` | Comma-separated edge Prometheus URLs (required for e2e mode) | (none) |
| `--edge-rules <DIR>` | The `edge-rules/` directory `rule-pack-split` wrote without `--operator` (e2e mode only): every edge must have all its recording rules loaded and evaluating without error, and no `absence` verdict of an older pack, else `edge_rules_loaded` fails. Rules are compared by name, not by expression | (none) |
| `--json` | JSON structured output (for CI) | false |

**Three-Mode Checks**

| Mode | Checks |
|------|--------|
| `edge` | Prometheus health, external_labels (with cluster label), the jobs scraping tenant exporters drop the series names only the platform serves (`edge_reserved_series`; judged: a job named `tenant-exporters` or whose configuration writes `tenant`, except one whose `metrics_path` ends in `/federate` or `/probe` (with no relabel step writing `__metrics_path__`) or that discovers nodes; check yourself the ones whose `tenant` comes from `labelmap`, `file_sd` or the exporter), tenant label, federate endpoint |
| `central` | Prometheus health, edge metrics reception, threshold-exporter, recording rules, alert rules |
| `e2e` | All edge checks + `edge_central_inputs` per edge (which series that exist only on central the recording rules loaded on that edge read, and whether every tenant central has for them is on the edge; [multi-cluster integration guide](integration/federation-integration.en.md#series-the-edges-pull-from-central)) + central checks + cross-cluster vector matching |

**Examples**

```bash
da-tools federation-check edge --prometheus http://edge-prometheus:9090
da-tools federation-check central --prometheus http://central-prometheus:9090
da-tools federation-check e2e --prometheus http://central:9090 --edge-urls http://edge-1:9090,http://edge-2:9090
da-tools federation-check central --prometheus http://central:9090 --json
```

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | No check failed; a `warn` (a rule not evaluated yet, or one that could not be judged) does not change the exit code, so automation that switches central should require every `checks[].status` in `--json` to be `pass` |
| `1` | One or more checks failed |
| `2` | Caller error: `e2e` without `--edge-urls`, a target other than edge / central / e2e; edge / central Prometheus unreachable, a config / query / rules API call failed, a query answered in the wrong shape, or a count that is not a finite number (the check is still listed as FAIL, but the exit code is 2, not 1). Every query counts: the central fallback query (no cluster label) used to read a failure as "none found", exit code 1; a failed recording-rules or e2e cross-cluster query used to produce no check; an edge config API answer with `status: error` or no `data.yaml` used to read as "no external_labels", exit code 1; a central alert-rules answer with `status: error` or no `groups` used to read as "0 alert rules" (warn, exit code 0) ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)). `/federate` is a probe: not reaching it stays a warn and does not change the exit code |

---

#### fed-key

Generate / rotate the federation JWT signing keypair (ADR-404 §Token).

**Purpose**: tenant-api signs federation tokens with an RS256 private key; federation-gateway verifies them against the matching public key's JWKS. This tool generates an RSA keypair and emits the two downstream artifacts: the private key → a Kubernetes Secret manifest (stdout, never written to disk); the public key → a JWKS file. Each public key's `kid` is its RFC 7638 JWK thumbprint, which matches the `kid` header tenant-api computes by construction.

**Syntax**

```bash
da-tools fed-key [options]
```

**Options**

| Option | Description | Default |
|--------|-------------|---------|
| `--rotate` | Rotation mode: merge the new public key into `--existing-jwks` (old + new coexist) | false |
| `--existing-jwks <PATH>` | Current JWKS file to merge into (required with `--rotate`) | (none) |
| `--jwks-out <PATH>` | JWKS output path | `./federation-jwks.json` |
| `--namespace <NS>` | Namespace for the Secret manifest; must be the one tenant-api runs in (a pod mounts only its own namespace's Secrets) | `tenant-api` |
| `--secret-name <NAME>` | Secret name | `tenant-federation-signing-key` |
| `--secret-key <KEY>` | Data key inside the Secret | `federation-signing-key.pem` |
| `--key-bits <N>` | RSA modulus size (tenant-api rejects < 2048) | `2048` |

**Examples**

```bash
# First bootstrap: private key applied directly, JWKS written to ./federation-jwks.json
da-tools fed-key | kubectl apply -f -

# Planned rotation: new public key merged into the existing JWKS (rotation order: see runbook)
da-tools fed-key --rotate --existing-jwks federation-jwks.json \
  --jwks-out federation-jwks.json > new-signing-key.secret.yaml
```

> Full rotation / emergency-replacement procedure: [`federation-key-rotation-runbook.md`](internal/federation-key-rotation-runbook.md).

**Exit Codes**

| Code | Description |
|------|-------------|
| `0` | Key generated |
| `1` | Only an uncaught exception (traceback) returns 1 — this command has no violation exit. ⛔ An unwritable output path has been `2` since #1789, and an `--existing-jwks` whose top level is not an object (a JSON array, say) `2` since [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445); neither lands here | <!-- datools-cmd-ignore: only a traceback gives 1, no exit to trace -->
| `2` | Caller error: `--jwks-out` cannot be written (measured: its directory does not exist) — one `ERROR: cannot …` line naming `--jwks-out`, no traceback (#1789); `openssl` not on PATH, timed out or failed; `--existing-jwks` unreadable, its content unreadable (not UTF-8, not valid JSON, a top level that is not an object — one line naming the flag and the path before a keypair is made; the first or the last used to be `unexpected internal error`, [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)), not a JWKS document (no `keys` array) or already holding the same kid; `--rotate` without `--existing-jwks`, `--key-bits` < 2048; stdout is a terminal (refuses to print the private-key Secret to a tty — pipe it to `\| kubectl apply -f -`) |

---

## Environment Variables

| Variable | Purpose | Default | Description |
|----------|---------|---------|-------------|
| `PROMETHEUS_URL` | Prometheus endpoint URL | `http://localhost:9090` | Fallback for `--prometheus`; localhost inside container refers to the container itself, use correct network config. A value that is not a usable http(s) URL is exit 2, named, where a run that queries Prometheus starts (see [Global Options](#global-options)) |

| Environment | URL |
|-------------|-----|
| A Pod in the cluster | `http://prometheus.monitoring.svc.cluster.local:9090` (use your own Service name and namespace) |
| Docker Desktop | `http://host.docker.internal:9090` |
| Docker on Linux (`--network=host`) | `http://localhost:9090` |

If Prometheus is reachable from outside the cluster, use HTTPS with authentication.

---

## Docker Quick Reference

### As Kubernetes Job

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: da-tools-check
  namespace: monitoring
spec:
  template:
    spec:
      containers:
        - name: da-tools
          image: ghcr.io/vencil/da-tools:v0.0.0-dev
          env:
            - name: PROMETHEUS_URL
              value: "http://prometheus.monitoring.svc.cluster.local:9090"
          args: ["check-alert", "MariaDBHighConnections", "db-a"]
      restartPolicy: Never
  backoffLimit: 0
```

---

## FAQ

### Q: How to use da-tools in CI/CD?

**A**: Use `--ci` flag; exit code 0 = success, non-zero = fail. See each command's `--help`.

### Q: How to specify multiple metrics for validate?

**A**: No metric is named: `validate` reads, with `--mapping`, the `.migration/mapping/<tenant>.yaml` that `migrate-rule` writes, and compares every alert and every selector pair in it (the numeric comparison and `prefix-mapping.yaml` are removed, #4227). See [validate](#validate) command documentation.

### Q: What's the difference between blind-spot and analyze-gaps?

**A**:
- **blind-spot**: Cross-reference "cluster infrastructure vs the exporter kinds tenants declare in `_expected_exporters`", find exporters of a kind no tenant declares (blind spots).
- **analyze-gaps**: Cross-reference "custom rules vs Rule Pack", evaluate Rule Pack coverage.

They're complementary; run both after migration.

### Q: How to safely execute cutover?

**A**: `cutover` applies only to the migrate / shadow flow (see [Shadow Comparison and Cutover](shadow-monitoring-sop.en.md)):
1. Run `validate_migration --watch --auto-detect-convergence`, which writes `cutover-readiness.json` once the values converge
2. Run `da-tools shadow-verify convergence --readiness-json <file>` to confirm convergence
3. Run `da-tools cutover --readiness-json <file> --tenant <tenant> --dry-run` to preview what it would do
4. Drop `--dry-run` to run it, then do the a, b and c it prints, in order: apply the routes, confirm an alert arrives, remove the old rules
5. Run `da-tools batch-diagnose` for each tenant's health (`diagnose` only checks MariaDB Pods; confirm other tenant types with `check-alert`)

There is no rollback option; to roll back, see [Shadow Comparison and Cutover](shadow-monitoring-sop.en.md#5-roll-back).

---

## Version Compatibility

| da-tools Version | Platform Version | Notes |
|---|---|---|
| v1.13.0 | v1.13.0 | DX Automation tools (shadow-verify + byo-check + federation-check + grafana-import) |
| v1.12.0 | v1.12.0 | Rule Pack expansion (JVM + Nginx) |
| v1.11.0 | v1.11.0 | Cutover + Blind-spot + Config-diff + Maintenance-scheduler |
| v1.10.0 | v1.10.0 | Generate-routes --output-configmap |

---

## Further Resources

| Document | Content |
|----------|---------|
| [getting-started/for-platform-engineers.en.md](getting-started/for-platform-engineers.en.md) | Platform Engineer Quick Start |
| [migration-guide.en.md](migration-guide.en.md) | Migration Steps Explained |
| [troubleshooting.en.md](troubleshooting.en.md) | Troubleshooting |
| [architecture-and-design.en.md](architecture-and-design.en.md) | Architecture & Design Principles |
