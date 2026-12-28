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

Checks that tenants' own Prometheus rule files follow the platform policy. Run it in CI to stop non-compliant rules before they ship. For what the policy says and why, see [Custom Rule Governance](custom-rule-governance.en.md#41-deny-list-rules).

```bash
da-tools lint <path...> [options]
da-tools lint --rule-pack-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `[<PATH>...]` | Rule files or directories, one or more. In a directory, files go in &lt;directory&gt;/&lt;tenant&gt;/ |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-pack-dir <DIR>` | Check the Rule Packs in a rule-packs directory instead. Not with paths or `--exclude` | — |
| `--policy <FILE>` | Your own policy file; each key replaces the built-in one | the built-in policy |
| `--ci` | Exit 1 on an ERROR and 2 when no file is selected. Without it both exit 0 | — |
| `--exclude <GLOB>` | Skip matching files; repeatable. Without a / it matches file names, with a / the path relative to the directory given | — |
| `--migrated` | The files are output of migrate, whose alerts may carry `da_migrated`. Not with `--rule-pack-dir` | — |

<!-- DATOOLS_ARGS_END -->

Rule files go in `<directory>/<tenant>/`; the directory name is the tenant that owns the rules. Three kinds of file are accepted: Prometheus rule files, ConfigMaps that hold rules, and PrometheusRules.

**What it checks**

| Item | Requirement |
|------|-------------|
| Tenant isolation | Every selector says `tenant="<tenant>"`. For a metric without a `tenant` label (kube-state-metrics, for example), write `namespace="<tenant>", tenant=""` |
| Keeping `tenant` | The alert's result still carries `tenant`; `sum()`, `without(tenant)` and the like must not drop it |
| Required fields | The labels the policy asks for, and the `owner` and `expiry` annotations. `expiry` is written `YYYY-MM-DD` |
| Query cost | No function the policy forbids; the time range of a query and the interval of a rule group stay under their limits |
| `da_migrated` | Do not write this label yourself. It is reserved for alerts produced by `migrate` |

`--rule-pack-dir` checks the platform's Rule Packs, which belong to no tenant, so tenant isolation, `owner` and `expiry` are not checked there.

**Which files are read**

- For a directory, every `*.yaml` and `*.yml` under it. Files and directories whose name starts with `.` are not read, and symlinks to directories are not followed.
- A YAML file in the directory that holds no rules (`Chart.yaml`, a Helm template) is an `ERROR`; leave it out with `--exclude`.
- Rules in a ConfigMap that are not even valid YAML (indented with tabs, for example) are taken for plain text and skipped without an error.

**Examples**

```bash
# In CI, always pass --ci
da-tools lint rule-packs/custom/ --ci

# The directory also holds Helm templates
da-tools lint my-rules/ --exclude 'templates/*' --ci
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No `ERROR`. ⚠️ Without `--ci`, also `0` when there are `ERROR`s |
| `1` | `--ci` was given and there is an `ERROR` |
| `2` | Nothing was checked: bad arguments, an unusable path or policy file, or `--ci` with no file selected |

⚠️ The v2.9.0 image has no `--exclude`, `--rule-pack-dir` or `--migrated`, and does not check tenant isolation. <!-- image-caveat: v2.9.0 -->

---

#### analyze-gaps

Lists each `custom_` metric of the tenants and the platform alerts that read the same original metric. Use it to decide whether a custom threshold can move to a platform alert.

```bash
da-tools analyze-gaps (--config-dir <DIR> | --tenant-config <FILE>) [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root. Either this or `--tenant-config` | — |
| `--tenant-config <FILE>` | One tenant file. Reads only what the file says, without inheritance | — |
| `-o, --output <FILE>` | Also write the JSON report to this file | — |
| `--json` | Print only JSON on stdout | — |
| `--at <RFC3339>` | Judge whether an expires has passed at this time, RFC 3339. Only with `--config-dir` | `now` |

<!-- DATOOLS_ARGS_END -->

**Two ways to read**

| Parameter | Description |
|------|----------|
| `--config-dir` | The thresholds the exporter actually serves over a whole day, inherited ones included. Keys that are never served are not listed, such as one that is `disable` all day or one the platform does not declare |
| `--tenant-config` | What this one file says, without inheritance |

**Reading the result**

| `coverage` | Meaning | What to do next |
|------------|------|------------|
| `read` | Platform alerts read this metric; the report lists the alerts, the platform's keys, their units and defaults | Compare units and values, and move to the platform's key if it fits |
| `pack-only` | The name has a Rule Pack's prefix, but no platform alert reads it | Keep the custom rule |
| `none` | In no Rule Pack | Keep the custom rule |

⚠️ Check the unit before you copy a number: a custom value may be a count where the platform's key is a percentage.

**Examples**

```bash
da-tools analyze-gaps --config-dir conf.d/
da-tools analyze-gaps --tenant-config conf.d/db-a.yaml --json
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Listed, also when there is no `custom_` metric |
| `2` | No result: bad arguments, unusable input (for conf.d problems see the [shared refusal](#confd-refusal)), a report that cannot be written, or unreadable platform Rule Packs |

⚠️ The v2.9.0 image matches by name similarity and has no `--at`; it exits `0` when the input path does not exist. <!-- image-caveat: v2.9.0 -->

---

#### validate-config

Checks a whole conf.d in one run: whether the files can be read, whether the fields follow the rules, whether the routing works, and whether each setting is read by a component. Suited to CI, to stop a faulty config before it is merged.

```bash
da-tools validate-config --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | conf.d root directory | required |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |
| `--lint-policy <FILE>` | Policy file for custom rules, used with `--rule-packs` | the built-in policy |
| `--rule-packs <DIR>` | Also check the Rule Packs in this directory | — |
| `--version-check` | Also check that the version numbers in the docs agree (repo only) | — |
| `--json` | Print JSON | — |
| `--policy-dsl <FILE>` | Also apply the rules of this file, written under a top-level policies | only `_policies` in `_defaults.yaml` |
| `--strict` | Check routing with `--strict`, where some warnings become failures; see generate-routes | — |

<!-- DATOOLS_ARGS_END -->

Point `--config-dir` at the root of conf.d. With only a subdirectory, tenants do not inherit the root defaults and the result is wrong.

It needs da-guard and da-read, both built into the da-tools image. When running from source, run `make da-guard-build da-read-build` first, then point `$DA_GUARD_BINARY` and `$DA_READ_BINARY` at the binaries under `.build/`.

**What it checks**

Each check in the report is `PASS`, `WARN` or `FAIL`. One that is not `PASS` comes with a suggested action.

| Check | What stops it from passing |
|------|------|
| `yaml_syntax` | A file is not valid YAML, is not UTF-8, or does not have `key: value` pairs at the top level |
| `yaml_quoting` | A value that should be a string has no quotes and is read as a number, boolean or date. Thresholds are strings too: write `"70"`. `yes` or `no` in a boolean field is a `WARN`; write `true` or `false` |
| `json_schema` | A field name, type or value does not match the [JSON Schema](schemas/README.md) |
| `routes` | `generate-routes --validate` does not pass, see [`generate-routes`](#generate-routes); or a setting has no effect, see "Settings that have no effect" below |
| `custom_rules` | A custom rule breaks the platform policy, see [`lint`](#lint). Checked only with `--rule-packs` |
| `profiles` | A profile holds routing settings. A `_profile` that names a missing profile, or one written in `_defaults.yaml`, is a `WARN` |
| `versions` | Version numbers in the docs disagree. Checked only with `--version-check`, and only in the repo; in the image it is a `WARN`, meaning skipped |
| `policy_dsl` | A rule in `_policies` or `--policy-dsl` is broken. For how to write rules, see [`evaluate-policy`](#evaluate-policy) |
| `tenant_uniqueness` | One tenant is written in two files. The exporter refuses to load the whole conf.d, and **every tenant** loses its alerts |
| `tenant_file_name` | A tenant file is not named `<tenant ID>.yaml`, or one file holds several tenants |
| `root_defaults` | `defaults:` in the root `_defaults.yaml` holds a nested value, an empty value or a routing setting. `defaults:` is for thresholds only; routing defaults go in `_routing_defaults:` |
| `guard_errors` | da-guard reports an `error`, for example a threshold the exporter cannot read. For what each one means, see [`guard`](#guard) |
| `no_alert` | A threshold is served but no platform alert uses it, usually a misspelt name. `WARN` at most; ignore it when only your own rules use the threshold |
| `platform_defaults` | Information only: how this conf.d treats each threshold the platform enables by default, see "Platform default thresholds" below |
| `tier_inversion` | The critical threshold a tenant actually gets is not stricter than its warning one, so the warning is always silenced |

- **Not checked is not the same as passed**: when `no_alert`, `platform_defaults` or `tier_inversion` cannot decide, it is a `WARN` that says `not checked`.
- When a file cannot be read, fix it first. The other checks do not cover it, and their results may change.

**Settings that have no effect**

In `routes`, each line that starts with `key verdict:` points at one key in one file. An `error` fails the check, a `warning` makes it `WARN`, and a `notice` is for information. To see who reads each key of a tenant, use [`explain-keys`](#explain-keys).

| Kind | Meaning | What to do |
|------|------|------|
| `unread` | No component reads this key | Fix the spelling. If the platform should provide the threshold, declare it at the root under `defaults:` or `optional_overrides:`. Delete it only if neither applies |
| `value_unread` | The key is read, but its value is not understood | Change the value, not the key |
| `schedule_unread` | This key cannot vary by time of day | Remove the time windows and the expiry |
| `dead_entry` | Part of a schedule never applies | Delete that part, or change the order |
| `series_collision` | Two keys of one tenant produce the same metric, which breaks `/metrics` for every tenant. Here it is reported by `guard_errors` instead, as `metrics_not_gatherable` | Keep only one |
| `disable_noop` | `disable` turned nothing off | The key is usually misspelt |
| `disable_cascade` | The main threshold of the group is already off, so this line has no effect | Delete the line, or turn the main threshold back on |
| `profile_not_judged` | No tenant uses this profile, so it cannot be judged | Nothing |

⚠️ When conf.d is spread over several repos, validate the assembled conf.d. One team's directory alone lacks the platform settings at the root, and its thresholds are reported as `unread`.

**Platform default thresholds**

`platform_defaults` lists each threshold the platform enables by default. The digest on the first line identifies the version of the defaults in this da-tools; the defaults are the same as the exporter's only when the digests match.

| State | Meaning |
|------|------|
| `builtin` | Not set at the root, so the platform's value is used. The count is the tenants that actually get it |
| `overridden` | The root sets its own number. When it equals the platform's value it is marked as a copy, which [`migrate-builtin-defaults`](#migrate-builtin-defaults) can delete |
| `opted_out` | The root says `disable`, so it is off by default for the whole platform |

Lines that start with `pack` list the thresholds the platform has no default for. `0/N` means no tenant sets it, and its alerts do not fire.

**Settings in subdirectories**

Every check reads subdirectories, with one exception: `_policies` is read only from the root `_defaults.yaml`. So when a subdirectory holds a `_defaults.yaml`, `policy_dsl` is a `WARN` that lists the files it did not read. This is expected.

**Examples**

```bash
da-tools validate-config --config-dir conf.d

# CI: check against the deployment policy too, and print JSON
da-tools validate-config --config-dir conf.d --policy policy.yaml --strict --json
```

**JSON output**

`--json` prints one array, with one element per check.

| Key | Type | Present | Meaning |
|----|------|------|------|
| `check` | string | Always | The check |
| `status` | string | Always | `pass`, `warn` or `fail` |
| `details` | string[] | Always | The details, possibly empty |
| `caller_error` | bool | Always | The problem is in the arguments, the environment or the directory layout, not in the settings |
| `unusable_files` | string[] | `yaml_syntax`, when files cannot be read | The files that cannot be read |
| `skipped_unusable_files` | string[] | Other checks, when files cannot be read | The files this check does not cover |
| `skipped_nested_files` | string[] | When files in subdirectories were not read | The files that were not read |
| `suggested_action` | string | When `status` is not `pass` | What to do next |
| `docs_link` | string | With `suggested_action` | URL of the page that explains it |

A key that is not always present is absent when its condition does not hold, so check that it exists before reading it.

**Exit codes**

| Code | Description |
|------|------|
| `0` | No `FAIL`. There may be a `WARN`; see the `Result:` line |
| `1` | A `FAIL`, or a file in conf.d that cannot be read |
| `2` | Not a problem in the settings: an argument, a path or a policy file cannot be used, conf.d holds no config file, da-guard or da-read is missing, or the route generator does not accept this directory layout |

When it cannot start at all (a path that does not exist, no da-guard), there is no report: `--json` leaves stdout empty and the reason is on stderr. Any other exit code `2` still prints the report, and the checks whose `caller_error` is `true` are the reason.

⚠️ The v2.9.0 image has no `--strict` or `--lint-policy`, and reads the custom rule policy from `--policy` too. It has only `yaml_syntax`, `schema`, `routes`, `policy`, `custom_rules`, `profiles`, `policy_dsl` and `versions`, and does none of the other checks above. <!-- image-caveat: v2.9.0 -->

---

#### config-diff

Compares what two conf.d trees produce and lists the tenants each change reaches. Run it on pull requests so that reviewers see who a one-line change of a platform default affects.

```bash
da-tools config-diff --old-dir <DIR> --new-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--old-dir <DIR>` | The conf.d before the change. Missing or without config files: a first import | required |
| `--new-dir <DIR>` | The conf.d after the change | required |
| `--at <TIME>` | Read schedules, silences and maintenance windows at this time, RFC 3339, on both sides | `now` |
| `--json-output` | Print JSON | — |
| `--format {markdown\|json}` | Output format | `markdown` |

<!-- DATOOLS_ARGS_END -->

It compares results, not file text: the thresholds and settings the exporter would serve, and the whole Alertmanager configuration. A change in a platform file such as `_defaults.yaml` therefore lists the tenants it reaches, and a change in comments or layout is no change.

In CI, give `--at` the time of the base commit (`git show -s --format=%cI <base>`) so that a re-run gives the same result.

**Reading the threshold table**

| Category | Meaning | Effect |
|------|------|------|
| `tighter` | The threshold went down | Possibly more alerts |
| `looser` | The threshold went up | Possibly fewer alerts |
| `added` | The threshold starts being served | The alert starts working |
| `removed` | The threshold is no longer served | The alert stops working |
| `toggled` | Switched between enabled and `disable` | The alert is turned on or off |
| `modified` | Another change, such as a schedule | Review it yourself |

- `(not served)` after a value means the file says it but the exporter does not serve it.
- "`disable` With No Effect" lists each `disable` that turned nothing off, usually because the key is misspelled.
- In "Custom Alert Changes", **DISABLED (alert silenced)** marks a custom alert turned off by `disable`.
- For a receiver's credentials the report says only that they changed; the content is always masked. A rewritten copy (URL-encoded, for example) cannot be masked, so keep credentials out of other fields.

The top level of `--format json` has `schema` (currently `da-tools.config-diff/v1`), `exit_code` and a list for each kind of change. Every change carries the `tenants` it reaches.

**Example**

```bash
da-tools config-diff --old-dir base/conf.d --new-dir conf.d --at 2026-10-10T03:00:00Z
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No change |
| `1` | A change, a platform setting that needs a human look, or a broken base that cannot be compared |
| `2` | No result: the PR's conf.d is unusable, the tool itself failed, or bad arguments |

⚠️ `1` means "there is a change", not a failure. Wire the CI step like this, or every PR with a change fails:

```bash
rc=0
da-tools config-diff --old-dir base/conf.d --new-dir conf.d > report.md || rc=$?
[ "$rc" -le 1 ] || exit "$rc"
```

⚠️ The v2.9.0 image compares only what each tenant file itself says and lists platform files by name; it has no `--at`, and its JSON has another structure. <!-- image-caveat: v2.9.0 -->

##### config-diff platform settings

Every top-level key that changed in a file whose name starts with `_` is listed under "Platform Settings", grouped by whether its effect can be seen:

| Group in the report | Meaning | Exit code |
|---|---|---|
| `Rendered` | It has an effect, shown elsewhere in the report | `1` |
| `Changed, no effect on the renders that read it` | Certainly no effect, for example a default that every tenant overrides | unaffected |
| `Changed, but the renders show no difference` | No effect visible; look at it yourself. Part of this key is outside the comparison | `1` |
| `Not read where it is written` | Written where no component reads it, for example `defaults` in `_platform.yaml` | `1` |
| `Not compared` | Outside the comparison; look at it yourself. For example `max_metrics_per_tenant`, or tenant-api's `groups` | `1` |
| `Checked by CI, not compared` | Another check covers it: `validate-config` for `_policies`, `generate-routes --validate --strict` for `domain_policies` | unaffected |

Keys only partly inside the comparison: `optional_overrides`, `dimensions`, `state_filters` (its `reasons`) and `_routing_defaults` (its `routes`). For the reasoning behind the groups, see [ADR-204](adr/204-config-diff-compares-rendered-output.en.md).

##### config-diff exit codes when rendering fails

| Situation | Exit code | Report |
|---|---|---|
| The PR's settings are broken | `2` | The broken part says "not computed"; the rest is compared as usual |
| The PR has no conf.d, or no config file in it | `2` | None |
| The base's settings are broken | `1` | That whole part says "not compared"; the PR that repairs it is not blocked |
| The base has no conf.d, or no config file in it | `1` | A first import: every tenant counts as added |
| A directory on either side exists but cannot be read | `2` | None |
| The tool failed, for example no da-guard | `2` | Says "not computed" |

---

#### drift-detect

Compares several conf.d directories and finds the files that differ. Use it to check that clusters or branches that should be the same still are. It can also compare one directory with the PrometheusRules in a cluster.

```bash
da-tools drift-detect --dirs <DIR1>,<DIR2>[,...] [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--dirs <LIST>` | Directories to compare, comma-separated. At least 2 in configmap mode, exactly 1 in operator mode | required |
| `--mode {configmap\|operator}` | configmap: compare directories; operator: compare one directory with the PrometheusRules in a cluster | `configmap` |
| `--labels <LIST>` | Name of each directory in the report, comma-separated, in the order and number of `--dirs` | dir-1,dir-2,… |
| `--ignore-prefix <LIST>` | Files whose name starts with one of these are expected to differ, comma-separated | `_cluster_,_local_` |
| `--kubeconfig <FILE>` | Path to the kubeconfig. Only in operator mode | — |
| `--context <NAME>` | Name of the Kubernetes context. Only in operator mode | — |
| `--namespace <NAME>` | Namespace of the PrometheusRules. Only in operator mode | `monitoring` |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | Exit 1 when files differ unexpectedly | — |

<!-- DATOOLS_ARGS_END -->

- File contents are compared, so even a different comment counts. For the effect on alerts, use [`config-diff`](#config-diff).
- Subdirectories are compared too, and files are matched by relative path. A file moved to another subdirectory is one removed and one added.
- Put settings that are meant to differ between clusters in files whose name starts with `_cluster_` or `_local_`; their differences count as expected.
- Separate the directories with commas only, no spaces.

**Examples**

```bash
# Compare two clusters in CI
da-tools drift-detect --dirs cluster-a/conf.d,cluster-b/conf.d --labels prod-a,prod-b --ci

# Compare a local directory with the PrometheusRules in a cluster
da-tools drift-detect --mode operator --dirs rules/ --namespace monitoring
```

Operator mode matches files to PrometheusRules by name: `foo.yaml` is the PrometheusRule named `foo`.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | The same, or only expected differences. ⚠️ Without `--ci`, also `0` on unexpected differences |
| `1` | `--ci` was given and there is an unexpected difference |
| `2` | Nothing was compared: bad arguments, an unusable directory (see the [shared refusal](#confd-refusal)), no da-guard, or a failing `kubectl` in operator mode |

⚠️ The v2.9.0 image compares top-level files only; differences in subdirectories are not reported. <!-- image-caveat: v2.9.0 -->

---

#### evaluate-policy

Checks the tenants' settings against rules you write, such as "no connection threshold above 90" or "every tenant names an owner". Nothing else to install; if you already use OPA, see [`opa-evaluate`](#opa-evaluate).

```bash
da-tools evaluate-policy --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--policy <FILE>` | Also apply the rules of this file, written under a top-level policies | only `_policies` in `_defaults.yaml` |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 on an error-level violation | — |

<!-- DATOOLS_ARGS_END -->

**Writing rules**

Put them under `_policies` in the root `_defaults.yaml` of the conf.d, or under `policies` in a file of their own, given with `--policy`. With both, all of them are checked:

```yaml
policies:
  - name: connection-cap
    target: mysql_connection_usage_percent
    operator: lte
    value: 90
    severity: error
  - name: owner-required
    target: _metadata.owner
    operator: required
    severity: warning
```

| Field | Description |
|------|------|
| `target` | The key to check. Use `.` for nested fields, such as `_metadata.owner`; top-level keys may use `*`, such as `mysql_*` |
| `operator` | See the next table. `required` when left out |
| `value` | The value to compare with. Not allowed with `required` and `forbidden`, mandatory with all others |
| `severity` | `error` or `warning`. `error` when left out |
| `when` | Check only when this condition holds; it has its own `target`, `operator` and `value` |
| `exclude_tenants` | Tenants not to check, as a list |

| Operator | Requires |
|--------|------|
| `required`, `forbidden` | A value, no value |
| `equals`, `not_equals` | Equal, not equal |
| `gte`, `lte`, `gt`, `lt` | A comparison, of numbers or durations (`5m`) |
| `one_of` | One of the list |
| `matches` | Matches the regular expression |
| `contains` | Contains this text |

If any rule is written wrongly, none is evaluated, and each mistake is listed.

**Which value a rule reads**

- **Thresholds**: the numbers the exporter actually serves over a whole day, with inheritance and schedules. A violation at any time of day is a violation, so the result does not depend on when you run it. A key that is never served counts as absent.
- **`_routing`**: the result after the platform defaults and the routing profile are merged in.
- **Other keys starting with `_`**: what the tenant wrote, plus inheritance. Defaults that the exporter fills in do not count as written, and keys it does not know are not checked.

**When the value is a list** (`_metadata.tags`, `_expected_exporters`)

- The rule itself requires every element to comply. `one_of: [prod]` is violated by `[prod, other]`.
- `when` holds if any one element matches, except `not_equals`, which needs all of them to differ.
- To require "at least `prod` in the list", use both together:

```yaml
policies:
  - name: need-prod-tag
    target: _metadata.tags
    operator: equals
    value: prod
    when: {target: _metadata.tags, operator: not_equals, value: prod}
```

A tenant without `tags` is not checked by this rule; add a `required` rule to catch it too.

**Examples**

```bash
da-tools evaluate-policy --config-dir conf.d/ --ci
da-tools evaluate-policy --config-dir conf.d/ --policy policies/production.yaml --ci
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No `error`-level violation, or no rules at all. ⚠️ Without `--ci`, also `0` on violations |
| `1` | `--ci` was given and there is an `error`-level violation |
| `2` | Nothing was evaluated: bad arguments, a wrongly written rule, an unusable rule file or conf.d (see the [shared refusal](#confd-refusal)), or no da-guard |

⚠️ The v2.9.0 image skips rules that are written wrongly and still reports a pass. <!-- image-caveat: v2.9.0 -->

---

#### opa-evaluate

Turns the tenants' settings into OPA input and has your OPA policy judge them. For teams that already manage policy with OPA; for simple rules, use [`evaluate-policy`](#evaluate-policy).

```bash
da-tools opa-evaluate --config-dir <conf.d> (--opa-url <URL> | --policy-path <FILE>) [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--opa-url <URL>` | URL of the OPA server, e.g. `http://localhost:8181.` When given, the local opa is not used | — |
| `--opa-binary <PATH>` | Path to the local opa binary | `opa` |
| `--policy-package <NAME>` | Package of the policy; its violations are read | `dynamic_alerting.policy` |
| `--policy-path <FILE>` | Path to the .rego file, for the local opa | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 on an error-level violation | — |
| `--dry-run` | Print the OPA input without calling OPA | — |
| `--at <RFC3339>` | Judge whether an expires has passed at this time, RFC 3339 | `now` |

<!-- DATOOLS_ARGS_END -->

The da-tools image has no `opa`; in a container, use `--opa-url`. The URL must point at OPA itself, as redirects are not followed.

**What the policy returns**

The tool reads `<package>.violations`. Each item is an object with `msg`, `severity`, `tenant` and `field`. A `severity` of `warning` is a warning; any other value, or none, is an `error`.

**The input OPA receives**

| Field | Contents | Use it to |
|------|------|------|
| `input.served` | The thresholds each tenant actually serves over a whole day; each key is a list of time segments: `{"from", "to", "value", "severity"}` | Judge threshold numbers |
| `input.unserved` | Thresholds that are configured but never served that day | Find settings without effect |
| `input.tenants` | What the tenant wrote, plus inheritance | Judge other settings such as `_metadata` |
| `input.defaults` | The contents of the root `_defaults.yaml`; its thresholds are in `input.defaults.defaults` | Judge the platform defaults |

- In a segment where nothing is served, `value` is `null`. Exclude it before you compare: Rego sorts `null` before every number.
- `_routing` in `input.tenants` does not have the platform defaults applied. To check the final routing, use `evaluate-policy`.
- To see the whole input, use `--dry-run`.

**Example policies**

A threshold above 90 at any time of day:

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

A threshold below 50 at any time of day:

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

Configured but never served:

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

**Examples**

```bash
da-tools opa-evaluate --config-dir conf.d/ --opa-url http://localhost:8181 --ci

# See what OPA would receive first
da-tools opa-evaluate --config-dir conf.d/ --dry-run
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | No `error`-level violation. ⚠️ Without `--ci`, also `0` on violations |
| `1` | `--ci` was given and there is an `error`-level violation |
| `2` | Nothing was evaluated: bad arguments, an unusable conf.d (see the [shared refusal](#confd-refusal)), OPA unreachable or failing, no `<package>.violations`, or a result in the wrong form |

⚠️ The v2.9.0 image still reports a pass when OPA is unreachable or `violations` does not exist, even with `--ci`; it also has no `--at`. <!-- image-caveat: v2.9.0 -->

---

#### guard

Checks whether the threshold settings of a whole `conf.d/` tree really take effect, and can list the values each tenant actually gets. Results come from the exporter's own loading code, so they match what runs in production.

It does not check routing or domain policy; [`generate-routes`](#generate-routes) does. Run both:

```bash
da-tools guard defaults-impact --config-dir conf.d/
da-tools generate-routes --config-dir conf.d/ --validate --strict
```

**Subcommands**

| Subcommand | Purpose |
|---|---|
| `defaults-impact` | Checks threshold settings and prints a Markdown or JSON report |
| `served-values` | Lists the values the exporter serves for each tenant on `/metrics` (JSON) |
| `effective` | Lists each tenant's merged settings and the file each value comes from (JSON) |
| `confd-split` | Splits `conf.d/` into immutable ConfigMaps; see [GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init) |

To find out whether one key has any effect, [`explain-keys`](#explain-keys) is quicker.

The command needs the `da-guard` binary. It looks at `--da-guard-binary <path>`, then the `$DA_GUARD_BINARY` environment variable, then `$PATH`. The da-tools image includes it.

**`defaults-impact`**

| Parameter | Description | Default |
|---|---|---|
| `--config-dir <path>` | Root of `conf.d/` | (required) |
| `--scope <path>` | Check only the tenants in this subdirectory. A relative path starts at `--config-dir`, not at the working directory | whole tree |
| `--required-fields <a,b,c>` | Fields every tenant must have a value for, comma-separated; use dots for nesting. Routing keys are not accepted | empty |
| `--cardinality-limit <n>` | How many threshold rows a tenant may produce; `0` means no check | `max_metrics_per_tenant` in the root `_defaults.yaml` (500 if not set) |
| `--cardinality-warn-ratio <r>` | The share of the limit at which to warn | 0.8 |
| `--baseline-config-dir <path>` | The same tree before the change. If `max_metrics_per_tenant` was raised or turned off, the report opens with a notice; the exit code is not affected | empty |
| `--format md\|json` | Report format | md |
| `--output <path>` | Write the report to a file; its parent directory must exist | stdout |
| `--warn-as-error` | Warnings also count as failures | off |

| Code | Description |
|---|---|
| 0 | No errors (there may be warnings) |
| 1 | Errors, or warnings with `--warn-as-error`. Fix what the report lists |
| 2 | Bad parameter or path, `da-guard` not found, one tenant declared in two files, or a file name that is not valid UTF-8. See stderr for the reason |
| 3 | The exporter cannot read some config files and skips them whole. Fix the files the report names and run again; the other results are incomplete |
| 4 | No threshold errors, but the tree has routing or domain policy, which this command does not judge. Check it with the `generate-routes` command above |

When several apply, the order is 3, 1, 4. Most trees have routing, so CI usually treats 4 as "now run `generate-routes`", not as a failure.

`undetermined` in the JSON report lists the files and keys behind exit code 4; `reason` is one of `routing_key`, `domain_policy`, `routing_profiles_file`, `unreadable_outside_run`, `invalid_tenant_id`, `duplicate_tenant`.

**Checks: tenant settings**

| Finding kind | Severity | Meaning and fix |
|---|---|---|
| `missing_required` | error | The tenant lacks a field `--required-fields` asks for, or its value is null |
| `redundant_override` | warn | The tenant's value equals the inherited one; it can be deleted |
| `cardinality_exceeded` | error | The tenant has more threshold rows than the limit. The exporter does not serve rows beyond `max_metrics_per_tenant` |
| `cardinality_warning` | warn | The number of threshold rows is close to the limit |
| `value_not_served` | error | The exporter does not serve the value as written. The message starts with a reason code (see the reason table under `effective`), for example the value is not a number, the severity suffix is not `warning`/`critical`, or a time window is malformed |
| `schedule_null_value` | error | A schedule with time windows contains a null |
| `custom_alert_duplicate_series` | error | Two `_custom_alerts` entries have the same shape and severity and conflict; delete one |
| `custom_alert_rejected` | error | A `_custom_alerts` entry has an invalid field; the alert never fires |
| `custom_alert_over_cap` | error | The tenant's own `_custom_alerts` exceed 20 rows per tenant |
| `metrics_not_gatherable` | error | Two keys produce the same metric, which makes `/metrics` return 500 for **every tenant** |

**Checks: `_defaults.yaml`**

| Finding kind | Severity | Meaning and fix |
|---|---|---|
| `root_defaults_unwrapped` | error | The root file has no `defaults:`, so thresholds at its top level have no effect. Move them under `defaults:` |
| `defaults_toplevel_ignored` | error | The file has `defaults:`, but thresholds or similar keys sit outside it and have no effect. Move them under `defaults:` (keys that belong at the top level, such as `_routing_defaults` and `max_metrics_per_tenant`, are not affected) |
| `root_default_refused` | error | A value in the root `defaults:` is not a number, so the line counts as absent: a threshold with a built-in platform value uses that value, any other is not served |
| `root_defaults_reserved_key` | error | The root `defaults:` may only hold thresholds; keys starting with `_` have no effect there. Write them in the tenant's own file |
| `root_defaults_critical_key` | warn | The root sets `<key>_critical` but `<key>` has no value, so it is not served |
| `root_default_null_undeclared` | warn | The tenant sets a threshold that the root writes as null. Null means not declared, so it is not served |
| `root_optional_builtin` | error | Listing a platform default under `optional_overrides:` does not turn it off. To turn it off for every tenant, write `disable` under `defaults:` |
| `root_disable_family_value` | error | `<key>` is `disable`, yet `<key>_critical` or `<key>{…}` has a value; the two contradict each other |
| `root_dimensions_critical_base` | error | `dimensions:` may declare `<key>`, not `<key>_critical` |
| `subtree_default_undeliverable` | error | A subdirectory sets a threshold the root does not declare, so it is not served. Declare it in the root `defaults:` or `optional_overrides:`; `<key>_critical` needs `<key>` to have a value at the root |
| `subtree_default_reserved_key` | error | A subdirectory's `_defaults.yaml` has a key starting with `_`, which has no effect. Write it in the tenant's own file |

`unregistered_finding_kind` means `da-guard` itself has a bug; please report it.

**Routing checks (reported by `generate-routes`)**

`guard` does not report these; they are listed here so you can look up a name:

| Finding kind | Severity | Meaning and fix |
|---|---|---|
| `invalid_route_entry` | error | A `routes` entry is malformed; no route is produced for it |
| `routing_value_not_string` | error | YAML reads a matcher value as a number or boolean; quote it |
| `routing_group_by_invalid` | error | `group_by` has an empty string, a repeated label or a non-string, or mixes `...` with other labels |
| `domain_policy_violation` | error | A receiver breaks a domain policy |
| `critical_escalation_missing` | error | The domain policy requires critical alerts to escalate, but none reach an escalation receiver |
| `critical_escalation_leak` | warn | An escalation path exists, but another receiver takes some critical alerts first |
| `unknown_routing_profile` | error | `_routing_profile` names a profile that does not exist |
| `domain_policy_unusable` | error | The domain policy is malformed, or written in a file other than `_domain_policy.yaml` |
| `routing_profiles_unusable` | warn | `routing_profiles:` is malformed; none of its profiles are applied |
| `routing_defaults_routes_ignored` | error | `_routing_defaults` cannot hold `routes`; write them in a profile or the tenant file |
| `routing_key_ignored` | error | The routing config has an unknown key, usually a typo |
| `routing_not_mapping` | error | The tenant's `_routing` is malformed; the tenant gets no route |
| `severity_dedup_invalid` | error | `_severity_dedup` has an unreadable value, or is written as a schedule |
| `routing_profile_invalid` | error | `_routing_profile` must be one profile name |
| `invalid_tenant_id` | error | A tenant ID may only use lowercase letters, digits and `-`, 1–63 characters, starting and ending with a letter or digit |
| `routing_defaults_not_mapping` | error | `_routing_defaults` is malformed; this level is not applied |
| `routing_enforced_match_invalid` | error | `match` in `_routing_enforced` must be a list of strings; otherwise the route is not produced |
| `routing_enforced_match_migrated` | warn | `match` uses `da_migrated`, which only migrated alerts carry, so other alerts are missed |
| `routing_enforced_match_alert_source` | warn | `match` tells tenant alerts apart by an empty `alert_source`, but tenant alerts now carry `alert_source="tenant"` |
| `routing_in_unread_location` | error | A routing key is in a place nothing reads, such as `defaults:` or a threshold profile. Put shared settings in a profile in `_routing_profiles.yaml` and select it with the tenant's `_routing_profile`; write `_severity_dedup` in the tenant's own file |
| `routing_enforced_below_root` | error | `_routing_enforced` may only be written at the root |
| `routing_defaults_null_below_root` | error | A subdirectory's `_routing_defaults` cannot set `receiver` or `overrides` to null |
| `routing_profile_duplicate` | error | Two files define a routing profile with the same name |
| `domain_policy_out_of_scope` | error | A subdirectory's domain policy names a tenant outside that subdirectory; it is not applied |

**`served-values`**

| Parameter | Description | Default |
|---|---|---|
| `--config-dir <path>` | Root of `conf.d/` | (required) |
| `--at <RFC3339>` | The instant at which schedules, `expires` and silences are evaluated | now |
| `--tenant <id>` | List only this tenant; repeatable | all tenants |
| `--schedules` | Also list each threshold's value for every part of the day (UTC) | off |
| `--schedules-only` | List only the values by part of the day; not with `--schedules` or `--disable-effects` | off |
| `--disable-effects` | Also mark whether each `disable` really changes the result | off |
| `--config-facts` | List only settings that do not depend on time (custom alerts, `_metadata`, routing and so on); goes only with `--config-dir` and `--tenant` | off |

The most useful fields of each tenant:

| Field | Content |
|---|---|
| `values` | The thresholds served, and how settings starting with `_` are read |
| `severities` | The severity of each threshold |
| `series` | The name and labels of each threshold on `/metrics` |
| `unserved` | Keys that are written or inherited but not served |
| `dropped` | Keys dropped because of invalid labels, and why |
| `keys` | Whether the exporter reads each key, and why not |
| `schedules` | Values by part of the day (only with `--schedules`) |

Thresholds are always listed under their current name; if the config uses an old name, look for the current one.

**`effective`**

| Parameter | Description | Default |
|---|---|---|
| `--config-dir <path>` | Root of `conf.d/` | (required) |
| `--tenant <id>` | List only this tenant; repeatable | all tenants |
| `--overlay <rel-path>=<file>` | Pretend `<rel-path>` holds the content of `<file>`, to try a change before writing it. Nothing on disk changes; one per run. `config_hash` in the output is then `null` | none |

The most useful fields of each tenant:

| Field | Content |
|---|---|
| `effective_config` | The merged settings, values as written |
| `key_sources` | The layer (`builtin`, `defaults`, `platform`, `profile`, `tenant`) and file each key comes from |
| `profile` | The name of the profile applied |
| `defaults_chain` | The `_defaults.yaml` files applied, in order |
| `not_served` | Keys listed above that `/metrics` does not serve as written, with `reason` and file |
| `dead_entries` | Schedule entries fully covered by other windows, so never used |

⚠️ `not_served` does not include settings that have expired (`expires`). To see what is really served at a given moment, use `served-values`.

`reason` is a closed set:

| Reason | Meaning |
|---|---|
| `parse_failed` | The whole file cannot be read |
| `root_defaults_unwrapped` | The root `_defaults.yaml` has no `defaults:` |
| `root_default_refused` | The root default is not a number |
| `root_defaults_reserved` | A key starting with `_` is in the root `defaults:` |
| `root_null_undeclared` | The root writes this key as null |
| `undeliverable` | A subdirectory sets a key the root does not declare |
| `value_rejected` | A subdirectory's value is malformed, or its key starts with `_` |
| `value_unparsed` | The tenant's value cannot be read; the platform default is served instead |
| `value_unparsed_dropped` | The value cannot be read and there is no default, so nothing is served |
| `window_invalid` | A schedule's `window` is not a valid UTC `HH:MM-HH:MM`, so it never applies |
| `spelling_duplicate` | One layer writes the same threshold twice under two spellings |
| `unregistered` | An unknown key starting with `_` |
| `unconsumed` | Nothing reads this threshold; usually a typo, or the root does not declare it |
| `profile_not_filled` | A profile sets a key the root declares only in `optional_overrides:`; write it in the tenant's own file |
| `base_disabled` | `<key>` is disabled for part of the day, so `<key>_critical` or `<key>{…}` is not served then either |

`value_not_served` reports only five of them: `value_unparsed`, `value_unparsed_dropped`, `window_invalid`, `value_rejected`, `spelling_duplicate`.

**Exit codes of `served-values` and `effective`**

| Code | Description |
|---|---|
| 0 | Success |
| 2 | Bad parameter, or the tree cannot be loaded (for example one tenant declared in two files); for `served-values`, also when `/metrics` would return 500 |
| 3 | Some files cannot be read. The JSON is still printed, with the file names in `parse_failed` or `unreadable` |

**Confirming that the Pod has loaded this config**

The JSON report of `defaults-impact`, `served-values` and `effective` all carry `config_hash`, which stands for the whole tree just read. When it equals `config_hash` on the exporter metric `da_config_info`, the Pod has loaded exactly this config. Any difference in file name, location or content gives a different value.

If files in `conf.d/` use CRLF line endings, the value differs after deployment through `confd-split`, which converts them to LF.

**Examples**

```bash
# Every tenant must have mysql_connection_usage_percent
da-tools guard defaults-impact --config-dir conf.d/ --required-fields mysql_connection_usage_percent

# CI: check only the changed subdirectory, as JSON
da-tools guard defaults-impact --config-dir conf.d/ --scope db/ --format json --output guard-report.json

# What one tenant actually gets at a given moment
da-tools guard served-values --config-dir conf.d/ --tenant <TENANT> --at 2026-07-01T03:00:00Z

# Try a draft before writing it
da-tools guard effective --config-dir conf.d/ --tenant <TENANT> --overlay <TENANT>.yaml=draft.yaml
```

⚠️ The v2.9.0 image only has `defaults-impact`, has no exit codes 3 and 4, and checks some routing itself; `--scope` starts at the working directory and `--cardinality-limit` defaults to no check. <!-- image-caveat: v2.9.0 -->

**Internal subcommands**

`da-guard` has more subcommands that only platform tools call. `da-tools guard` does not forward them, and their formats may change between versions:

| Subcommand | Used by |
|---|---|
| `write` | Every tool that changes `conf.d/`; it writes only when the whole batch passes its checks |
| `parse-tree` | Tools that read `conf.d/` |
| `key-verdict` | `explain-keys`, `validate-config`, `generate-routes` |
| `key-refs` | `deprecate` |
| `key-spellings`, `threshold-values` | Checks that compare key names and thresholds |
| `compile-custom-alerts` | [`compile-custom-alerts`](#compile-custom-alerts) |

For usage run `da-guard <subcommand> -h`; the formats are defined in the source under [`cmd/da-guard`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/threshold-exporter/app/cmd/da-guard).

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

Shows whether one alert is `firing`, `pending` or `inactive` for one tenant. Useful for confirming that an alert fires after connecting your own Prometheus.

```bash
da-tools check-alert <alert_name> <tenant> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<alert_name>` | Alert name, e.g. MariaDBHighConnections |
| `<tenant>` | Tenant ID |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--json` | Print JSON. The output is JSON either way; the flag is kept for compatibility | always on |

<!-- DATOOLS_ARGS_END -->

**Output**

```json
{
  "alert": "MariaDBHighConnections",
  "tenant": "db-a",
  "state": "firing",
  "details": [{"state": "firing", "activeAt": "2026-03-12T10:30:00Z"}]
}
```

**Example**

```bash
da-tools check-alert MariaDBHighConnections db-a
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The state was read, whichever it is |
| `2` | Bad argument, or Prometheus is unreachable or answered in an unexpected format; the reason is on stderr and stdout is empty |

---

#### diagnose

A quick check of one tenant: whether its MariaDB Pods are running, whether its exporter reports up, and whether it is in maintenance or silent mode. With `--config-dir` it also lists the profile the tenant is bound to and which layer each value comes from.

```bash
da-tools diagnose <tenant> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<tenant>` | Tenant ID |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--config-dir <PATH>` | Tenant config directory. Only with it does the output show the profile the tenant is bound to and where each value comes from | — |
| `--show-inheritance` | Print only where each value comes from, without the health check (requires `--config-dir`) | — |
| `--cluster <DA_CLUSTER>` | Which cluster the current kubectl context is (its `da_cluster` value). For a tenant in several clusters, Pods are checked only when it is given; the value must be a cluster the tenant uses | — |
| `--json` | Print JSON. The output is JSON either way; the flag is kept for compatibility | always on |

<!-- DATOOLS_ARGS_END -->

**Which tenants get the Pod and exporter checks**

Both checks are written for MariaDB and run only when the tenant's `_expected_exporters` declares `mariadb`. Any other tenant gets `status: unchecked`, with the skipped checks and the reason listed in `skipped`.

| Check | What it looks at | What it needs |
|-------|------------------|---------------|
| Pod | Whether every `app=mariadb` Pod is running in the namespaces the tenant's exporters are in | `kubectl` and cluster access; the da-tools image does not include `kubectl` |
| exporter | Whether `mysql_up` of the `tenant-exporters` job is 1, judged per cluster | Prometheus |

⚠️ The v2.9.0 image ignores what the tenant declares and always returns `status: error` for a non-MariaDB tenant; it also looks only in the namespace named after the tenant and does not tell clusters apart. <!-- image-caveat: v2.9.0 -->

**A tenant in several clusters**

The Pod check only sees the cluster of the current kubectl context, so use `--cluster` to say which one that is. Without it the Pod check is skipped and `pod_check` says so. The exporter check is unaffected; each cluster's result is in `exporter_clusters`.

**Output**

With nothing wrong:

```json
{"status": "healthy", "tenant": "db-a"}
```

With a problem, `issues` lists the reasons and `recent_logs` holds recent error logs:

```json
{"status": "error", "tenant": "db-a", "issues": ["Exporter absent in edge-a"], "recent_logs": [], "exporter_clusters": [{"cluster": "edge-a", "declared": true, "state": "absent"}, {"cluster": "edge-b", "declared": true, "state": "up"}]}
```

Other fields appear only when they apply:

| Field | When it appears |
|-------|-----------------|
| `operational_mode` | The tenant is in maintenance or silent mode; `unknown` when that could not be read |
| `profile`, `inheritance_chain` | `--config-dir` was given; `profile` only when the tenant sets one |
| `skipped` | The Pod and exporter checks were skipped |
| `pod_namespaces` | Pods were not looked for only in the namespace named after the tenant |
| `recent_logs_error` | Reading the logs timed out |

**Where each value comes from**: in `inheritance_chain`, `resolved` is the value the exporter actually serves and `chain` is the layer each value is written in. When they differ, go by `resolved`.

**Examples**

```bash
# Health check, plus where the settings come from
da-tools diagnose db-a --config-dir ./conf.d

# Only where the settings come from
da-tools diagnose db-a --config-dir ./conf.d --show-inheritance

# A tenant in several clusters; the current kubectl context is edge-b
da-tools diagnose db-a --cluster edge-b
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | `status` is `healthy` or `unchecked` |
| `1` | `status` is `error`: a Pod is missing or not running, the exporter reports a problem, or a declared cluster has no exporter |
| `2` | The check could not be completed: bad argument, a failed Prometheus query, `kubectl` missing or not answering, a `--cluster` the tenant is not in, or a `--config-dir` that cannot be read or does not contain the tenant (see the [shared refusal](#confd-refusal)) |

When a Prometheus query fails, stdout still holds a `status: error` JSON document. For every other exit code `2` stdout is empty and the reason is on stderr.

⚠️ The v2.9.0 image does not use these exit codes: it returns `0` even with a problem. Read `status` in the output. <!-- image-caveat: v2.9.0 -->

---

#### batch-diagnose

Runs [`diagnose`](#diagnose) for every tenant and produces one report. Useful as a regular health check after a migration.

```bash
da-tools batch-diagnose [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--tenants <LIST>` | Check only these tenants, comma-separated; each must be in the ConfigMap | every tenant |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--workers <N>` | How many tenants to check at once | `5` |
| `--timeout <SEC>` | Seconds allowed per tenant, fractions allowed; a tenant that runs out of time is reported as an error | `60` |
| `--namespace <NS>` | Namespace threshold-exporter runs in | `monitoring` |
| `--deployment <NAME>` | Name of threshold-exporter's Deployment; the ConfigMaps it mounts are what is read | `threshold-exporter` |
| `-o, --output <FILE>` | Also write the JSON report to this file; the report is still printed, and `-` is refused | — |
| `--dry-run` | List the tenants that would be checked, without checking them | — |
| `--json` | Print JSON only, no text report | — |

<!-- DATOOLS_ARGS_END -->

**Where the tenants come from**: the ConfigMaps that threshold-exporter's Deployment currently mounts, so the report reflects the cluster, not the files you have locally. You need permission to `get` that Deployment and the ConfigMaps it mounts. Right after a ConfigMap change, the exporter can take about a minute to load it.

**Output**: each tenant's result plus a summary. `unchecked` tenants are counted separately and do not affect `health_score`; when every tenant is `unchecked`, `health_score` is `null`.

**Examples**

```bash
# See which tenants would be checked
da-tools batch-diagnose --dry-run

# Check three tenants and save the JSON as well
da-tools batch-diagnose --tenants db-a,db-b,db-c --output report.json
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Every tenant is `healthy` or `unchecked`; also `--dry-run` |
| `1` | At least one tenant has a problem |
| `2` | The check could not be completed: bad argument, ConfigMaps that cannot be read or hold settings that cannot be loaded, a tenant in `--tenants` that does not exist, a failed Prometheus query, no `kubectl`, a tenant that timed out, or a report file that cannot be written. It takes precedence over `1` |

For a tenant in several clusters this command skips the Pod check; run `diagnose --cluster` for that tenant instead.

⚠️ The v2.9.0 image does not use these exit codes (it returns `0` even with a problem) and has no `unchecked` status. Read each tenant's `status`. <!-- image-caveat: v2.9.0 -->

---

#### alert-quality

Finds poor-quality alerts in Prometheus's alert history: too noisy, silent for too long, or resolving almost at once. Each alert is graded GOOD, WARN or BAD, and the grades make up a score per tenant.

```bash
da-tools alert-quality [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--period <DURATION>` | How far back to read alert history | `30d` |
| `--tenant <TENANT>` | Only this tenant | — |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | CI mode: exit 1 on any BAD alert, or a score below `--min-score` | — |
| `--min-score <SCORE>` | Lowest score `--ci` accepts | `0` |

<!-- DATOOLS_ARGS_END -->

**How alerts are graded**

| Measure | WARN | BAD |
|---------|------|-----|
| Times fired (scaled to 30 days) | 10 or more | 20 or more |
| Time since it last fired | 14 days or more | — |
| Average time to resolve | More than 24 hours | Less than 5 minutes |

One BAD, or two or more WARN, makes the alert BAD. A tenant's score is the average over its alerts: GOOD is 100, WARN 50, BAD 0.

**Examples**

```bash
# One tenant, as Markdown
da-tools alert-quality --prometheus http://prometheus:9090 --tenant db-a --markdown

# CI: fail on any BAD alert or a score below 60
da-tools alert-quality --prometheus http://prometheus:9090 --ci --min-score 60
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The report was produced; with `--ci`, the bar was met |
| `1` | With `--ci`: there is a BAD alert, or the score is below `--min-score` |
| `2` | Bad argument or a failed Prometheus query; no report is printed and the reason is on stderr |

---

#### alert-correlate

Groups alerts that are close in time, scores how related they are, and suggests which one is the root cause. It can query live alerts or analyze a saved JSON file.

```bash
da-tools alert-correlate [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `-i, --input <FILE>` | Read alerts from a JSON file instead of querying: a list of alerts, or a saved Prometheus `/api/v1/alerts` response | — |
| `--window <DURATION>` | How close in time alerts must be to form one group, e.g. 5m; a unit is required | `5m` |
| `--lookback <DURATION>` | Only look at alerts that started within this period; not applied with `--input` | `24h` |
| `--alertmanager <URL>` | Alertmanager URL. Without it, port 9093 on the same host is tried when `--prometheus` uses port 9090; otherwise the alerts are read from Prometheus | — |
| `--min-score <SCORE>` | Alerts scoring below this are not listed as related | `0.3` |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | CI mode: exit 1 when a group contains a critical alert | — |

<!-- DATOOLS_ARGS_END -->

**How the score is made up**: overlap in time 40%, same namespace 30%, same alert name prefix 20%, same severity 10%.

**Examples**

```bash
# Analyze the current alerts
da-tools alert-correlate --prometheus http://prometheus:9090

# Analyze a saved file; alerts within 15 minutes form one group
da-tools alert-correlate --input alerts.json --window 15m
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The analysis finished; with `--ci`, no group contains a critical alert |
| `1` | With `--ci`: a group contains a critical alert. A group has at least two alerts, so a critical alert on its own does not count |
| `2` | Bad argument, Prometheus or the given `--alertmanager` cannot be read, or the `--input` file cannot be read |

---

#### cardinality-forecast

Uses past growth to predict when each tenant's number of time series will reach the limit.

```bash
da-tools cardinality-forecast [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--lookback <DURATION>` | How far back to read when estimating growth, e.g. 4h, 30d; a unit is required | `30d` |
| `--limit <N>` | Time series limit per tenant | `500` |
| `--warn-days <N>` | Predicted to reach the limit within this many days is critical | `7` |
| `--tenant <TENANT>` | Only this tenant | — |
| `--json` | Print JSON | — |
| `--markdown` | Print Markdown | — |
| `--ci` | CI mode: exit 1 on any critical risk | — |

<!-- DATOOLS_ARGS_END -->

**Risk levels**

| Level | Condition |
|-------|-----------|
| `critical` | At the limit already, or predicted to reach it within `--warn-days` days |
| `warning` | Predicted to reach it within three times `--warn-days`, or already at 80% of the limit |
| `safe` | Anything else |

**Examples**

```bash
# Your own limit and warning period
da-tools cardinality-forecast --prometheus http://prometheus:9090 --limit 1000 --warn-days 14

# CI: fail on any critical risk
da-tools cardinality-forecast --prometheus http://prometheus:9090 --ci
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The report was produced; with `--ci`, there is no critical risk |
| `1` | With `--ci`: there is a critical risk |
| `2` | Bad argument, a failed Prometheus query, or no cardinality data at all; the reason is on stderr |

### Tune — Observe baselines, recommend thresholds, edit conf.d

#### baseline

Watches one tenant for a while, then prints statistics such as p50, p90, p95 and p99 and suggests thresholds. Useful when a MariaDB has just been connected and has no history yet; once there are a few days of data, use [`threshold-recommend`](#threshold-recommend).

```bash
da-tools baseline --tenant <name> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--tenant <NAME>` | Tenant ID | required |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--duration <SECONDS>` | How long to watch, in whole seconds; not below `--interval` | `600` |
| `--interval <SECONDS>` | Seconds between samples, a whole number | `15` |
| `--metrics <LIST>` | Watch only these metrics, comma-separated | `all` |
| `-o, --output-dir <DIR>` | Directory the CSV files go to, created if missing | `baseline_output` |
| `--dry-run` | Only list the metrics and their queries, without sampling | — |

<!-- DATOOLS_ARGS_END -->

**What it watches**

| Metric | Unit | How to use it |
|--------|------|---------------|
| `connections` | % of `max_connections`, the fullest instance | Compared with the platform default of `mysql_connection_usage_percent` |
| `cpu` | % of the limit, the highest container | Compared with the platform default of `container_cpu` |
| `memory` | % of the limit, the highest container | Compared with the platform default of `container_memory` |
| `slow_queries` | Per second, the highest cluster | Suggests a value for `mysql_slow_queries_rate` |
| `disk_io` | KiB/s | For reference only; no alert uses it |

- The first three never produce a new threshold; they only tell you whether the platform default fits. When p99 already reaches the default, raise the resource limit instead; the output says by what factor.
- `cpu`, `memory` and `disk_io` look at the **namespace with the same name as the tenant ID**. If the tenant's Pods are in another namespace, these three have no data.
- `cpu` and `memory` need kube-state-metrics; a container without a limit cannot be measured.

**Output**: the summary goes to stdout, and `--output-dir` gets two CSV files: `baseline-<tenant>-timeseries.csv` with every sample, and `baseline-<tenant>-summary.csv` with each metric's statistics and suggestion. Failed samples and values that are not numbers are noted in the `note` column.

**Example**

```bash
# Watch for 30 minutes, one sample every 30 seconds
da-tools baseline --tenant db-a --duration 1800 --interval 30 -o baseline_out
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Every sample was read |
| `2` | Bad argument, an output directory that cannot be written, or a sample query that failed. After a failed query the summary and CSV files are still produced, but incomplete |

⚠️ The `patch-config` suggestions printed by the v2.9.0 image have wrong key names and units; do not copy them. <!-- image-caveat: v2.9.0 -->

---

#### patch-config

Changes one key of one tenant in a local conf.d, without editing YAML by hand. It does not connect to a cluster: review, commit and deploy the change as usual.

```bash
da-tools patch-config --config-dir <conf.d> <tenant> <metric_key> <value> [--diff] [--json]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<tenant>` | Tenant ID |
| `<metric_key>` | The key to change, e.g. `mysql_connection_usage_percent` |
| `<value>` | The new value; `default` removes the tenant's own value, `disable` turns the alert off |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root, subdirectories included | required |
| `--diff` | Only preview which file would change and what would be written | — |
| `--json` | Print one JSON document on stdout; everything else goes to stderr | — |

<!-- DATOOLS_ARGS_END -->

**Which file it changes**

- The file that declares the tenant, in a subdirectory too.
- When no file declares the tenant, it creates `<tenant>.yaml` in the root. With the value `default` it does nothing.
- Only the given value changes. Comments and other values stay as they are; indentation and blank lines may be reformatted.

**When it refuses**: two files declare the same tenant, a file cannot be read, `--config-dir` is empty, or the result could not be loaded. Nothing is written when it refuses.

**Output**: in `--json`, `changed` says whether anything would change, `written` whether a file was written, and `affected_alerts` lists the alerts that use the key. `--diff` does not show the value in effect now; use [`diagnose --config-dir`](#diagnose) for that.

**Examples**

```bash
# Preview first, then write
da-tools patch-config --config-dir conf.d --diff db-a mysql_connection_usage_percent 90
da-tools patch-config --config-dir conf.d db-a mysql_connection_usage_percent 90
git diff conf.d/
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Written, already at that value, or only a preview |
| `2` | Bad argument or a refusal; nothing was written. The exception is a message saying it stopped partway: check `git diff` first |

⚠️ `patch-config` in the v2.9.0 image edits the ConfigMap in the cluster directly and has no `--config-dir`. <!-- image-caveat: v2.9.0 -->

---

#### threshold-recommend

Suggests a value for each threshold a tenant sets itself, from Prometheus history. It changes no file; to see only the ones furthest off, use [`threshold-govern`](#threshold-govern).

```bash
da-tools threshold-recommend --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root. Needed except with `--generate-observed-map` | — |
| `--generate-observed-map` | For platform maintainers: after a rule pack change, regenerate the map from keys to observed metrics | — |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--tenant <NAME>` | Analyze only this tenant | `all` |
| `--lookback <DURATION>` | Lookback period. Use 14d for lower-bound keys (the alert compares with `<`) | `7d` |
| `--min-samples <N>` | Samples needed for MEDIUM or HIGH confidence, not below 100 | `100` |
| `--dry-run` | Only list the keys to analyze, without querying Prometheus; add `--json` to see the queries | — |
| `--json` | Print JSON | — |
| `--markdown` | Print a Markdown table | — |
| `--export-patch` | Print a YAML fragment to merge into the tenant's file, with only the keys worth changing | — |

<!-- DATOOLS_ARGS_END -->

**Which keys get a suggestion**

Only keys written in the tenant's own file are analyzed. An inherited value is listed with its current value and the file it comes from; change it in that file.

Some keys get no suggestion and are left for you to judge, with the reason in the output. Common cases:

- The current value is `0`, which alerts on anything above 0.
- The value is a schedule, or has an `expires:`.
- The period holds no usable number.

**How a suggestion is calculated**

| Alert condition | Method |
|-----------------|--------|
| Alerts above the threshold (`>`) | P95 decides whether to tighten or loosen. Tightening goes down to half at most in one round and never makes a period fire that did not fire before; loosening uses P99. A change under 5% counts as no change |
| Alerts below the threshold (`<`), such as a hit ratio | Calculated from each day's P5. It needs at least 5 full UTC days, so use `--lookback 14d`. Only tightening is suggested automatically; loosening is always your decision. The change is measured on the share that misses the target and shown as `% miss` |

When a `>` key needs a lot of tightening, do it in rounds and run the command again after each.

**Confidence**

| Level | Condition |
|-------|-----------|
| HIGH | At least 1000 samples, and no fewer than `--min-samples` |
| MEDIUM | No fewer than `--min-samples` |
| LOW | Fewer samples; or, for a `>` key, data in fewer than 24 distinct hours |

A LOW suggestion is for reference only and is never written as a value by `--export-patch`.

**A tenant in several clusters**

One threshold applies to all of a tenant's clusters, so the tool calculates each cluster separately and takes the most conservative value: the highest for `>`, the lowest for `<`. If that value would make another cluster start alerting, it is adjusted or withheld, and the cluster is named.

Clusters are told apart by the `da_cluster` label. When one cluster returns two sets of data for the same time (usually two Prometheus replicas that are not deduplicated), the key counts as not read; query a deduplicated endpoint instead.

**Applying a suggestion**

1. Use `--export-patch` to print a YAML fragment; each line notes the old value and its file.
2. Review it and merge the values you want into the tenant's file.
3. Before deploying, compare how often the old and new thresholds fire with [`backtest`](#backtest).

**Examples**

```bash
# Every tenant
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090

# One tenant over 14 days, as a fragment to merge into its file
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --tenant db-a --lookback 14d --export-patch
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The analysis finished, with or without suggestions |
| `2` | Bad argument, a problem in the conf.d (see the [shared refusal](#confd-refusal)), or a key that could not be read. When only some could not be read, the report is still printed and `status` in `--json` is `partial`; when none could, `--json` prints nothing |

⚠️ The v2.9.0 image does not calculate per cluster, and exits `0` even when a query failed. <!-- image-caveat: v2.9.0 -->

---

#### threshold-govern

Lists thresholds that have drifted from the real load and are worth retuning: the tenant, the key, the current and suggested values, and the file to change. It takes the suggestions of [`threshold-recommend`](#threshold-recommend) and keeps those with a large enough change and enough confidence. It changes no file, so it suits a regular run.

```bash
da-tools threshold-govern --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--tenant <NAME>` | Analyze only this tenant | `all` |
| `--lookback <DURATION>` | Lookback period. Use 14d for lower-bound keys (the alert compares with `<`) | `7d` |
| `--min-samples <N>` | Samples needed for MEDIUM or HIGH confidence, not below 100 | `100` |
| `--min-delta-pct <PCT>` | List only changes of at least this many percent, not below 5 | `25.0` |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

**Sections of the report**

| Section | Content |
|---------|---------|
| A table per tenant | Keys whose change reaches `--min-delta-pct` with HIGH or MEDIUM confidence |
| Manual review | Keys the tool gives no suggestion for and leaves to you, with the reason |
| Held back by one cluster | Keys whose suggested value would make one of the clusters start alerting |
| Not measured | Keys whose query failed. The report is incomplete when this section is present |

Inherited keys are not in the tables; they are listed separately.

In `--json` the first section is `plans`, and `new_value` in each of its `changes` is the value to write in the tenant's file.

**`--min-delta-pct` means different things for the two kinds of key**: for a `>` alert it compares the threshold itself, for a `<` alert the share that misses the target. For a floor of 0.95, 25% moves the threshold by only about 1.3%.

**Example**

```bash
da-tools threshold-govern --config-dir conf.d/ --prometheus http://prometheus:9090 --lookback 14d
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | The report is complete, whether or not it lists any threshold |
| `2` | Bad argument, a problem in the conf.d (see the [shared refusal](#confd-refusal)), or a key that could not be read |

---

#### explain-route

Shows where one tenant's notifications end up and which layer each setting comes from. Useful when a notification did not arrive where you expected.

```bash
da-tools explain-route --config-dir <conf.d> [--tenant <name>] [options]
da-tools explain-route --config-dir <conf.d> --tenant <name> --trace [--alertname <name>] [--severity <level>] [--label <key=value>]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--tenant <NAME>` | Only this tenant, repeatable | `all` |
| `--show-profile-expansion` | List each routing profile and the tenants that use it instead | — |
| `--trace` | Trace which receiver one alert reaches. Needs `--tenant`, and amtool on PATH | — |
| `--alertname <NAME>` | Name of the alert to trace (only with `--trace`) | `GenericAlert` |
| `--severity <LEVEL>` | Severity of the alert to trace (only with `--trace`) | `warning` |
| `--label <KEY=VALUE>` | Another label of the alert to trace, repeatable (only with `--trace`) | — |
| `--base-config <PATH>` | Trace on top of your own Alertmanager config, whose routes are kept (only with `--trace`) | a minimal built-in config |
| `--json` | Print JSON | — |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |

<!-- DATOOLS_ARGS_END -->

**Two views**

- **The merged result** (default): lists the platform defaults, the routing profile and the tenant's own `_routing` in order, then the merged result and the sub-routes actually generated. A sub-route that was not generated comes with the reason. The platform-enforced route (`_routing_enforced`) sends an extra copy and does not replace the tenant's receiver, so it is listed but not merged in.
- **Tracing one alert** (`--trace`): `amtool` decides which receiver the alert reaches.

**When tracing**

- If a sub-route matches a label other than `alertname`, `severity` or `tenant`, pass it with `--label`, for example `--label metric_group=...`; otherwise the trace does not reach that sub-route.
- The inhibit rules in effect are listed, but whether the alert would be inhibited is not decided, because that depends on which other alerts are firing at the time.
- If your deployment has a policy file, add `--policy`; otherwise a receiver it refuses still looks usable here.

**Examples**

```bash
# The merged result of one tenant
da-tools explain-route --config-dir conf.d/ --tenant db-a

# Which tenants use each routing profile
da-tools explain-route --config-dir conf.d/ --show-profile-expansion

# Trace one alert whose sub-route matches on metric_group
da-tools explain-route --config-dir conf.d/ --tenant db-a --trace --alertname HighConnectionCount --label metric_group=mysql_connection_usage_percent
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Listed or traced |
| `2` | Bad argument, a tenant that does not exist, a problem in the conf.d (see the [shared refusal](#confd-refusal)), a policy file that cannot be used, or no `amtool` with `--trace` |

⚠️ The v2.9.0 image has no `amtool`, and no `--label`, `--base-config` or `--policy`. <!-- image-caveat: v2.9.0 -->

---

#### explain-keys

Lists every key of a tenant: which file it comes from and whether any component uses it. Useful when you suspect a setting has no effect; the result can also be saved and compared in your own CI.

```bash
da-tools explain-keys --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `--tenant <NAME>` | Only this tenant, repeatable | `all` |
| `--at <TIME>` | Judge whether an `expires:` has passed at this time, in RFC 3339 | `now` |
| `--assert <FILE>` | Compare with this expected result, in the `--json` format; exit 1 on a difference | — |
| `--json` | Print JSON | — |
| `--da-guard-binary <PATH>` | Path to the da-guard binary | `$DA_GUARD_BINARY`, then `$PATH` |
| `--timeout <SECONDS>` | Seconds each da-guard run may take | `600` |

<!-- DATOOLS_ARGS_END -->

**Output columns**

| Column | Description |
|--------|-------------|
| `key` | The setting's key |
| `source` | The file the value is written in; `—` means the built-in default |
| `read_by` | The components that use it |
| `verdict` | `read` means a component uses it, `unread` means none does, so the setting has no effect |
| `severity` | How serious the problem is |
| `disable` | When the value is `disable`, what it actually turns off |

`Findings` after the tables is the list of problems. The same problem from the same file is listed once, with the tenants it affects. `--json` has the same format as `da-guard key-verdict`; run `da-guard key-verdict -h` for every field.

The verdict covers a whole day: a key used at any time of day counts as used. For the values served at one moment, use [`da-guard served-values --at`](#guard).

**Comparing in CI**

1. Save an expected result with `--json`.
2. Remove the tenants and fields you do not want compared. Only the fields written in the file are compared for each key, but a tenant you keep must list all of its keys.
3. Run `--assert <file>` in CI. If the expected result holds a setting that expires, fix the time with `--at`.

**Examples**

```bash
da-tools explain-keys --config-dir conf.d/ --tenant db-a

# Save an expected result, then compare in CI
da-tools explain-keys --config-dir conf.d/ --tenant db-a --json > expected.json
da-tools explain-keys --config-dir conf.d/ --assert expected.json
```

**Exit codes**

| Code | Description |
|------|-------------|
| `0` | Listed; with `--assert`, the result matches |
| `1` | The result differs from the `--assert` file; the differences are on stderr |
| `2` | Bad argument, a tenant that does not exist, a problem in the conf.d (see the [shared refusal](#confd-refusal)), an expected file that cannot be used, or no da-guard |

---

### GitOps — Generate the merged Alertmanager config, snapshot and compare

#### generate-routes

Reads each tenant's notification settings in a conf.d, merges them with your own Alertmanager config, and produces a complete `alertmanager.yml`. For how tenants write their notifications, see [Notification routing and receivers](integration/notification-routing.en.md); for the whole process, see [Connect your own Alertmanager](integration/byo-alertmanager-integration.en.md).

```bash
da-tools generate-routes --config-dir <conf.d> --validate|--output-alertmanager|--output-configmap|--apply [options]
```

**Pick one mode first (exactly one)**

| What it does | Mode | Where your config comes from |
|--------------|------|------------------------------|
| Only checks the conf.d. Run it in CI, together with `--strict` | `--validate` | Your config is not read; a built-in template is used |
| Produces `alertmanager.yml` | `--output-alertmanager` | `--base-config` |
| Produces a Kubernetes ConfigMap, for deploying through Git | `--output-configmap` | `--base-config` |
| Changes the ConfigMap in the cluster and reloads Alertmanager | `--apply` | `alertmanager.base.yml` in the ConfigMap |

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root | required |
| `-o, --output <FILE>` | File to write, replaced whole. Only with `--output-alertmanager` and `--output-configmap` | `stdout` |
| `--dry-run` | Print the result without writing a file. Only with `--output-alertmanager` and `--output-configmap` | — |
| `--validate` | Mode: only check the conf.d, produce nothing | — |
| `--strict` | Also fail (exit 1) on warnings such as a domain policy violation or alerts that notify nobody. Always use it in CI; plain-text credentials are refused by `--validate` only | — |
| `--apply` | Mode: update the ConfigMap in the cluster and reload Alertmanager | — |
| `--output-configmap` | Mode: produce a Kubernetes ConfigMap | — |
| `--output-alertmanager` | Mode: produce an `alertmanager.yml` | — |
| `--base-config <FILE>` | Your own Alertmanager config, never an output of this tool. Only with `--output-alertmanager` and `--output-configmap` | a built-in template |
| `--namespace <NAME>` | Namespace of the ConfigMap. Only with `--output-configmap` and `--apply` | `monitoring` |
| `--configmap <NAME>` | Name of the ConfigMap. Only with `--output-configmap` and `--apply` | `alertmanager-config` |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |
| `--secret-mount-root <PATH>` | Directory where the Alertmanager container mounts Secrets; a receiver's secretRef becomes a file path under it | `/etc/alertmanager/secrets` |
| `--secret-mounts-out <PATH>` | Also list the Secrets the product reads, as JSON with names only. Only with `--output-alertmanager` and `--output-configmap` | not written |
| `--yes` | Skip the confirmation. Only with `--apply` | — |
| `--show-loader-reason` | When Alertmanager's loader refuses the config, print its reason. The reason can quote config values: only for debugging on your own machine, never where others see the output, such as CI | — |
| `--findings-json <PATH>` | Also write the problems printed as JSON | not written |

<!-- DATOOLS_ARGS_END -->

Options such as `-o`, `--dry-run`, `--base-config`, `--namespace` and `--yes` are read by some modes only. In another mode they end the run with `2`; they are never silently ignored.

**How the merge works**

- `--base-config` is the **source**, and you maintain it; the output is a **product**. To change something, change the source or the conf.d and run again. Do not edit the product or use it as a source (it is refused).
- The route order is: platform routes → your routes → tenant routes. If one of your routes catches a tenant alert without `continue: true`, the tenant does not get it.
- You may define platform receivers such as `watchdog-heartbeat` and `custom-alerts-firehose` in the source; your definition is used. Receiver names that start with `tenant-` or `platform-enforced` are reserved for the tool.
- The tool adds the inhibit rules for "when critical fires, do not send the warning of the same thing". Do not write your own copy.
- When a receiver of the platform-enforced notifications (`_routing_enforced`) uses `{{tenant}}`, your routes and the tenant routes are nested one level deeper and the identity of alert groups changes. Alerts that are firing are notified once more on the first load.

**How `--apply` writes**

- It changes only the keys `alertmanager.yml` and `alertmanager.base.yml`; everything else stays.
- On the first run it takes the existing `alertmanager.yml` as the source. If that is already a product, it refuses: put your own config in `alertmanager.base.yml` first.
- It refuses when Argo CD, Flux, Helm or the like manage those two keys. Change the source they read instead.
- With no tenant in the conf.d it applies nothing, so a wrong `--config-dir` does not wipe your routes.
- When the reload fails it ends with `2`, but the ConfigMap **has already changed**.

**What gets refused**

| Problem | Which modes refuse |
|---------|--------------------|
| An unreadable file, an invalid or duplicate tenant ID, a field of the wrong type (such as `send_resolved: "yes"`), a `*_file` field in routing, a malformed domain policy | All. Nothing is produced |
| Alertmanager's own config loader refuses the result | All |
| A routing key the tool does not read or a misspelled one, a malformed duration, a wrong receiver, a credential in plain text | `--validate` only |
| A domain policy violation, a heartbeat receiver left unconnected in your config, a custom alert that should page but has no route | Only with `--strict` |

⛔ In the other modes the third row only prints `WARN` or `ERROR` and the output is usually still produced: a tenant with a wrong receiver is skipped, and a plain-text credential is copied into the product. Only when nothing is left after skipping does it exit `1`. Always run `--validate --strict` before you produce anything.

**Common `WARN` lines**

| Text | Meaning and fix |
|------|-----------------|
| `the root route's receiver … has no integration` | Alerts no route picks up notify nobody. Give the top-level receiver a way to notify |
| `'watchdog-heartbeat' receiver has no integration` | Nobody would know if monitoring itself went down, see [Set up the external heartbeat](integration/alerting-plane-self-liveness.en.md#1-set-up-the-external-heartbeat) |
| `page-mode custom alert(s) … get no delivery route` | The tenant has custom alerts but no `_routing`, so they are not delivered |
| `… is ignored`, `is not read …` | It has no effect; usually a wrong place or a misspelling |
| a matcher on `alert_source` | Your config still has the old `alert_source=""`, which no longer matches tenant alerts. For the fix, see [Receive the platform's other alerts](integration/alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts) |

**Results for programs**: `--findings-json` writes the problems this run printed as JSON, however the run ends. Each has `kind` (a fixed code), `severity`, `blocks` (`always`, `strict`, `validate` or `never`: when it stops the run), `tenant`, `file`, `field` and `message`.

**Examples**

```bash
# CI: check the whole conf.d
da-tools generate-routes --config-dir conf.d --validate --strict

# Preview first, then produce
da-tools generate-routes --config-dir conf.d --output-alertmanager --base-config alertmanager.base.yml --dry-run
da-tools generate-routes --config-dir conf.d --output-alertmanager --base-config alertmanager.base.yml -o alertmanager.yml
```

Apply the ConfigMap with `kubectl apply --server-side`; with a large config, a plain `kubectl apply` goes over the size limit for annotations.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Success |
| `1` | The config has a problem, see the table above. Nothing was written or applied |
| `2` | It could not run: no mode given, an option in a mode that does not read it, an unusable `--policy` or `--base-config`, no da-guard or da-read, an output that cannot be written, or a failed cluster operation. Two config problems also give `2`: `_routing_enforced` in a subdirectory, and one routing profile name defined in two files |

⚠️ The v2.9.0 image differs a lot: it has no `--output-alertmanager`, `--findings-json` or `--secret-mounts-out`, does not read subdirectories, lets most problems through, and `--apply` wipes your own routes. Use a newer image. <!-- image-caveat: v2.9.0 -->

---

#### config-history

Takes snapshots of a conf.d and shows what changed between two of them, without Git. Snapshots go in `.da-history/`, **next to** the conf.d.

```bash
da-tools config-history --config-dir <conf.d> snapshot|log|show|diff
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The conf.d root; goes before the subcommand | required |

**Options: `snapshot`**

| Option | Description | Default |
|------|------|--------|
| `-m, --message <TEXT>` | A note for this snapshot | — |

**Options: `log`**

| Option | Description | Default |
|------|------|--------|
| `--limit <N>` | List only the last N | `all` |

**Arguments: `show`**

| Parameter | Description |
|------|------|
| `<id>` | Snapshot number, see log |

**Arguments: `diff`**

| Parameter | Description |
|------|------|
| `<id_a>` | The older snapshot number |
| `<id_b>` | The newer snapshot number |

<!-- DATOOLS_ARGS_END -->

**Behavior**

- A snapshot covers every config file in the conf.d, subdirectories included. If nothing changed, no snapshot is created.
- `log`, `show` and `diff` read only `.da-history/`, so the history outlives a deleted conf.d.
- The history belongs to the parent directory, whatever the conf.d is called. A mistyped `--config-dir` that names a missing sibling reads the same history, and stderr says so with `WARN:`.
- `.da-history/` holds full copies of your config files. Decide whether it belongs in `.gitignore`.

**Examples**

```bash
da-tools config-history --config-dir conf.d/ snapshot -m "Tune MariaDB thresholds"
da-tools config-history --config-dir conf.d/ log --limit 5
da-tools config-history --config-dir conf.d/ diff 1 2
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Done, including "no change, no snapshot" |
| `2` | Bad arguments, no such snapshot, an unusable directory, no da-guard, or a conf.d file that cannot be read ([each one named](#confd-refusal)). Nothing is written |

When the message says `.da-history/snap-<id>/` holds files `left by a snapshot that did not finish`, an earlier snapshot failed halfway: move that directory away and run again. Any other message that names this path (not a directory, cannot be listed) is a different problem; look at what is there first and do not simply delete it.

⚠️ The v2.9.0 image records only the top level of the conf.d; changes in subdirectories are missed. Do not mix it with a newer version on one history. <!-- image-caveat: v2.9.0 -->

---

#### gitops-check

Checks that a local conf.d is usable: the root has a `_defaults.yaml` and every file can be read. It also counts the tenant files and thresholds. Read-only; it does not contact a cluster.

```bash
da-tools gitops-check local --dir <conf.d> [--json]
```

<!-- DATOOLS_ARGS_START -->

**Options: `local`**

| Option | Description | Default |
|------|------|--------|
| `--dir <DIR>` | The conf.d root | required |
| `--json` | Print the result as JSON | — |

<!-- DATOOLS_ARGS_END -->

It looks at structure only. For wrong values or misspelled keys, use [`validate-config`](#validate-config).

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Passed |
| `1` | The root has no `_defaults.yaml` |
| `2` | No verdict: bad arguments, an unusable directory, no da-guard, or a conf.d file that cannot be read ([each one named](#confd-refusal)). stdout is empty; the reason is on stderr |

⚠️ The v2.9.0 image looks only at the top level of the conf.d. It also has `repo` and `sidecar` subcommands, since removed; do not use them. <!-- image-caveat: v2.9.0 -->

---

#### state-reconcile

Tidies the `.da/` directory: checks the `schema_version` of `.da/state/*.json`, then rebuilds `.da/manifest.json` from those files.

```bash
da-tools state-reconcile [--dry-run [--ci]] [--json]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--state-dir <DIR>` | Directory of the state files, one per cluster | `.da/state` |
| `--manifest-path <FILE>` | The manifest file to rebuild | `.da/manifest.json` |
| `--dry-run` | List what would change, without writing | — |
| `--ci` | With `--dry-run`: exit 1 when a change is needed. On its own it still writes | — |
| `--json` | Print the result as JSON | — |

<!-- DATOOLS_ARGS_END -->

- Use `--ci` together with `--dry-run`. `--ci` on its own still writes.
- When `--state-dir` is not given and `.da/state` does not exist, it counts as having no state files: an empty manifest is written, with a warning.

**Examples**

```bash
# See what would change
da-tools state-reconcile --dry-run

# CI: fail when a change is needed
da-tools state-reconcile --dry-run --ci
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Already consistent, or updated |
| `1` | A state file is not valid JSON, lacks `schema_version` or has a version that cannot be upgraded; or `--dry-run --ci` found a change to make |
| `2` | Bad arguments, a directory or file that cannot be read, or an existing manifest that makes no sense. Nothing is written |

---

#### generator-service

The service that runs next to tenant-api. Before each conf.d write, tenant-api asks it: with this write applied, does the whole conf.d still produce valid alert routes? The tenant-api chart deploys it for you, so **you normally never run it yourself**. This section is for tuning its resources and reading its status and metrics.

```bash
da-tools generator-service --socket <path> --repo <git repo> --config-subdir conf.d --work-dir <dir> [--policy <FILE>]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--socket <FILE>` | Unix socket to listen on; an old socket there is replaced | required |
| `--repo <DIR>` | Root of the git repository; read-only is enough | required |
| `--config-subdir <PATH>` | Relative path of the conf.d in the repository; . is the root | required |
| `--work-dir <DIR>` | Scratch directory; must be private, created if missing | required |
| `--policy <FILE>` | Deployment policy file, read again for every judgement | — |
| `--git <PATH>` | The git executable | `git` |
| `--da-guard-binary <PATH>` | The da-guard executable | `$DA_GUARD_BINARY`, else da-guard on PATH |
| `--max-judgement-seconds <SECONDS>` | Time limit of one request, queue included | `20.0` |
| `--deadline-reserve-seconds <SECONDS>` | Time left to the caller out of its own deadline | `5.0` |
| `--memory-limit-bytes <BYTES>` | Memory limit of each judgement process | `201326592` |
| `--cache-max-bytes <BYTES>` | Parse cache kept for content outside the latest tree | `33554432` |
| `--max-queue <N>` | Requests that may queue; more are answered busy | `32` |
| `--max-body-bytes <BYTES>` | Largest request body; a larger one gets 413 | `4194304` |
| `--read-timeout-seconds <SECONDS>` | Time limit to receive the request header, and again for the body | `10.0` |
| `--max-result-bytes <BYTES>` | Largest result of one judgement, 1024 to 16777216 | `16777216` |
| `--max-cache-transfer-bytes <BYTES>` | Parse cache one judgement may add | `67108864` |
| `--max-connections <N>` | Connections served at once; more are answered busy | `40` |
| `--max-inflight-body-bytes <BYTES>` | Total body size being read or queued; not below `--max-body-bytes` | `4194304` |
| `--max-writes <N>` | Writes in one request; more get 400 | `10000` |
| `--warm-ref <REF>` | Commit read into the cache at start; an empty value skips it | `HEAD` |
| `--warm-seconds <SECONDS>` | Time limit of one read into the cache | `300.0` |
| `--self-check-seconds <SECONDS>` | Wait before the next try after a failed self-check | `30.0` |
| `--self-check-timeout-seconds <SECONDS>` | Time limit of each program in a self-check | `60.0` |

<!-- DATOOLS_ARGS_END -->

**How it works**

- It listens on a Unix socket only, with no network port. The connecting process must run as the same user (uid).
- Config files are read from git objects, not the working tree, so a read-only mount of `--repo` is enough.
- One write is judged at a time and the rest queue; time in the queue counts toward the deadline. Each judgement runs in its own process under a memory limit.
- Parsed files are cached, so unchanged files are not parsed again; each judgement still reads and writes out the whole tree, which takes longer the more tenants there are. At start it reads the tree of `--warm-ref` once.
- `--work-dir` must be private: only the running user has access, and it is not a symlink. Its `jobs/` is emptied at start.

For what an API user sees when a write is refused, see [Tenant API hardening §3.9](api/tenant-api-hardening.en.md#39-every-write-asks-the-generator-container-first-2903).

**Endpoints**

| Endpoint | Purpose |
|----------|---------|
| `POST /v1/validate` | tenant-api sends a write; the answer is `pass`, `findings` (the config has problems) or `rejected` (this write could not be judged; `reason` says why). 503 when the service itself cannot judge |
| `GET /v1/status` | Whether it is ready (`ready`), whether the policy file is usable, program versions, and the latest self-check |
| `GET /metrics` | Prometheus metrics |

**When it is not ready**

At start, and after a tool failure, the service runs a self-check: git must be able to read `--repo`, then da-guard, da-read and da-crdecode each run their built-in check. It is ready only once all of them pass; otherwise it tries again every `--self-check-seconds`.

In `self_check` of `/v1/status`, a `failures` entry's `reason` is `not_found`, `not_executable`, `exec_failed`, `timed_out`, `signalled`, `unexpected_exit`, `bad_output`, `failed`, `internal_error` or `repo_unreadable` (git cannot read `--repo`), and the stderr of the program or git goes only to the container log.

**Supported size**

The chart's default resources and deadline are supported for a conf.d of **2500 tenants**. A larger tree needs more container resources (the chart's `generator.resources`) and a higher `--memory-limit-bytes`. The chart has no value for the latter: patch the container arguments yourself.

| Alert | Meaning | What to do |
|-------|---------|------------|
| `GeneratorTreeNearSupportedSize` | The tenant count is over 80% of the supported size | Raise the resources and `--memory-limit-bytes` as above before you pass it |
| `GeneratorJudgementNearDeadline` | The latest judgement used over half of its time | Give it more CPU; `da_generator_queue_depth` shows whether writes are queueing |
| `GeneratorJudgementMemoryNearLimit` | A judgement's memory is close to the limit | Raise `--memory-limit-bytes` as above, with the container memory |

**Other useful metrics**

| Metric | Content |
|--------|---------|
| `da_generator_judgements_total`, `da_generator_rejections_total` | Counts per result and per reason for rejection |
| `da_generator_key_verdicts_total` | Whether the check of the keys was completed; when it was not, tenant-api refuses the write |
| `da_generator_self_checks_total` | Self-check rounds passed and failed |
| `da_generator_cache_base_coverage_ratio` | How much of the latest tree is already cached |

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Ended normally on SIGTERM or SIGINT |
| `2` | Could not start; the reason is on stderr. Common ones: `--repo` is not the root of a git repository, `--config-subdir` names a file, `--work-dir` is not private, `--socket` names an existing file of another kind, or limits that contradict each other |

⚠️ The v2.9.0 image does not have this command. <!-- image-caveat: v2.9.0 -->

---

#### compile-custom-alerts

Compiles the `_custom_alerts` that tenants write in a conf.d into one Prometheus rule pack. For how to write them, see [Custom alerts](design/custom-alerts.en.md).

⚠️ You do not need it when you deploy with ConfigMaps: `da-guard confd-split --custom-alert-rules configmap` produces the rules along with the config, see [GitOps deployment](integration/gitops-deployment.en.md#split-the-configuration-without-init).

```bash
da-tools compile-custom-alerts --config-dir <conf.d> --out <FILE> [--check]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--check` | Write nothing; check that the rule pack at `--out` is up to date with the conf.d, exit 1 when it is not | — |
| `--config-dir <DIR>` | The conf.d to compile. Required when run from the image; in the repo it defaults to the conf.d shipped there | — |
| `--out <FILE>` | The rule pack file to write, or to compare with under `--check`. Required when run from the image; in the repo it defaults to the one shipped there | — |
| `--allow-empty` | Allow a pack without rules to replace one that has some; only for removing the last alert on purpose | — |

<!-- DATOOLS_ARGS_END -->

**How to use it**

1. Compile `rule-pack-custom-alerts.yaml`.
2. Give it to Prometheus like any other rule pack: put it in the directory `operator-generate --rule-packs-dir` reads, or in your rule pack ConfigMap.
3. Compile again after every change to `_custom_alerts`. Run `--check` in CI to catch a forgotten compile.

**Keep in mind**

- `--check` compares byte for byte. Keep yamlfmt, prettier and the like away from this file.
- An entry the exporter does not serve gets no rule; it is named on stderr and the exit code does not change. To make such an entry fail, use [`validate-config`](#validate-config).
- If writing would remove the existing rules of an entry this version does not understand, the tool refuses and lists them. The rule pack was most likely compiled by a newer da-tools; use that one.

**Examples**

```bash
# Write the rule pack
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

# CI: is the rule pack up to date with the conf.d?
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml --check
```

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | Written; or `--check` found them in step |
| `1` | `--check` found a difference; or the write was refused because it would drop rules by mistake or empty the rule pack |
| `2` | Bad arguments, an unusable path, no da-guard, or a conf.d that cannot be read as a whole |

⚠️ The v2.9.0 image does not have this command. <!-- image-caveat: v2.9.0 -->

---

#### tenant-verify

Prints `merged_hash`, the hash of a tenant's effective config. Its main use is after you [roll back a batch of config changes](integration/upgrade-and-rollback.en.md#roll-back-a-batch-of-config-changes), to confirm that the tenant is really back to its earlier state.

```bash
da-tools tenant-verify <tenant-id>|--all --conf-d <conf.d> [--expect-merged-hash <H>] [--json]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `[<tenant_id>]` | Tenant ID. Required without `--all` |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--all` | List every tenant in the conf.d | — |
| `--conf-d <DIR>` | The conf.d root | `conf.d` |
| `--expect-merged-hash <HASH>` | The `merged_hash` to expect; exit 1 when it differs. Not with `--all` | — |
| `--json` | Print the result as JSON | — |

<!-- DATOOLS_ARGS_END -->

**Examples**

```bash
# Before the change: keep every tenant's hash
da-tools tenant-verify --all --conf-d conf.d/ --json > pre-base.json

# After rolling back: compare one tenant
da-tools tenant-verify db-a --conf-d conf.d/ --expect-merged-hash 0123456789abcdef
```

**Keep in mind**

- After a da-tools upgrade, the same config can have a different `merged_hash`. Compare before and after with the same version; after an upgrade, take a new snapshot before you change the config.
- No hash is computed for a tenant that is written in two files; the output lists the files. The exporter refuses the whole conf.d in that state, so the other tenants have no `merged_hash` either. Keep it in one file and run again.

**Exit codes**

| Code | Meaning |
|------|---------|
| `0` | The tenant exists and, with `--expect-merged-hash`, matches |
| `1` | Verification failed: the hash differs, the tenant does not exist, or it is declared twice |
| `2` | **Nothing was verified**: bad arguments, an unusable directory, no da-guard, or a conf.d file that cannot be read ([each one named](#confd-refusal)). Fix it and run again; do not decide on a rollback from this |

⚠️ In the v2.9.0 image `1` and `2` mean the opposite: `2` is a failed verification, `1` is a bad argument or environment. <!-- image-caveat: v2.9.0 -->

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

Both writes need the exporters to carry the built-in table: once its copies are removed, an exporter without the table serves nothing for those keys; a released exporter without it that reads a root `"disable"` drops the whole root `_defaults.yaml`, and every tenant's root rows go with it. So `--apply` needs `--exporter-digest`, the built-in table digest of every exporter that reads the tree (its `da_config_builtin_defaults_info{digest}`), and writes nothing when it is missing or any differs from this command's. Do the rewrites in the same change that upgrades the exporters, and the deletions only once all of them are upgraded (see [Upgrade order for the built-in thresholds](integration/upgrade-and-rollback.en.md#upgrade-order-for-the-built-in-thresholds)).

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
