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

Compares the exporters Prometheus is scraping with the tenant configuration and finds exporter kinds that run in the cluster but that no tenant declares. Run it regularly after a migration.

```bash
da-tools blind-spot --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--config-dir <DIR>` | The conf.d directory to check | required |
| `--json-output` | Print JSON | — |
| `--exclude-jobs <LIST>` | Job names to leave out, comma-separated | — |

<!-- DATOOLS_ARGS_END -->

A tenant declares its exporters with `_expected_exporters`; see [Declaring exporters](design/tenant-reserved-keys.en.md#declaring-exporters). Setting thresholds alone does not count as a declaration.

The result has four groups:

| Group | Meaning | What to do |
|---|---|---|
| Covered | At least one tenant declares this kind | |
| Blind Spots | Runs in the cluster, but no tenant declares it | Find out which tenant owns it and add the declaration |
| Unrecognized | The job name does not tell the kind | Check by hand; exclude jobs that need no monitoring with `--exclude-jobs` |
| Unknown Declarations | A tenant declares a kind the tool does not know | The tool and `da-guard` have different versions; use the same version |

⚠️ The kind is inferred from the job name, and only database kinds are known. Running `nginx` and `jvm` exporters are always listed as Unrecognized and never reported as blind spots.

```bash
da-tools blind-spot --prometheus http://prometheus:9090 --config-dir ./conf.d
da-tools blind-spot --config-dir ./conf.d --exclude-jobs node-exporter,kube-state-metrics
```

In `--json-output`, `kind` is the exporter kind and `status` is `covered`, `blind_spot`, `unknown_declaration` or `unrecognized`.

| Code | Description |
|---|---|
| `0` | Done, with or without blind spots |
| `2` | Bad parameter, Prometheus cannot be reached, or `--config-dir` has [a file or directory that cannot be read](#confd-refusal) |

A directory under `--config-dir` that cannot be listed (for example `lost+found`) also ends the run with `2`. Point `--config-dir` at a directory without it; directories starting with `.` do not matter.

---

#### onboard

Analyzes your existing Alertmanager config, alerting rules and scrape config, and writes suggested files for moving to this platform. The input files are never changed.

```bash
da-tools onboard [--alertmanager-config <FILE>] [--rule-files <PATH>...] [--scrape-config <FILE>] [options]
```

Give at least one of the three inputs:

| Input | What is analyzed |
|---|---|
| Alertmanager config | Each tenant's notification routes |
| Alerting rules | Which rules convert automatically, and suggested default thresholds |
| Scrape config | Which jobs are not mapped to a tenant yet, and suggested `relabel_configs` |

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--alertmanager-config <FILE>` | The Alertmanager config, or a ConfigMap holding it | — |
| `--rule-files <PATH>...` | Rule files or directories; several values, repeatable | — |
| `--exclude <GLOB>` | Skip matching rule files; repeatable. A pattern without / matches the file name; one with / matches the path relative to the given directory, or the path as given for a file | — |
| `--scrape-config <FILE>` | The Prometheus config, or a ConfigMap holding it | — |
| `--da-crdecode-binary <PATH>` | The da-crdecode binary | `$DA_CRDECODE_BINARY`, else PATH |
| `--da-read-binary <PATH>` | The da-read binary | `$DA_READ_BINARY`, else PATH |
| `--tenant-label <NAME>` | The label your configs use to tell tenants apart | `tenant` |
| `-o, --output-dir <DIR>` | Output directory | `onboard_output` |
| `--dry-run` | Print the summary only, write no files | — |
| `--json` | Print the report as JSON on standard output; other files are still written, except `onboard-hints.json` | — |

<!-- DATOOLS_ARGS_END -->

**Input files**

- The Alertmanager and Prometheus configs may be the original file or a ConfigMap. In a ConfigMap the key must be `alertmanager.yml` and `prometheus.yml` respectively.
- Both are read with the original loaders. A config that Alertmanager or Prometheus rejects is rejected here too.
- For a directory, `--rule-files` looks for every `*.yaml` and `*.yml` below it, and each file must be a rule file or a Kubernetes resource. Leave out other files with `--exclude`.
- `--rule-files` does not expand wildcards; give a directory, or let the shell expand them.

**Output files**

All are under `--output-dir`, and only those for the inputs you gave are written:

| Path | Content |
|---|---|
| `phase1-routing/routing-summary.csv` | The receiver type and timing of each tenant route |
| `phase2-rules/migration-plan.csv` | Each rule's metric and threshold, and whether it converts automatically |
| `.onboard/conf.d/<tenant>.yaml` | Routing settings to merge into the tenant file |
| `.onboard/conf.d/_defaults.yaml` | Default thresholds derived from the rules |
| `.onboard/scrape-analysis.yaml` | Whether each job is mapped to a tenant, and whether a cluster name is set |
| `.onboard/<job>-relabel-suggestion.yaml` | Suggested `relabel_configs` |
| `onboard-hints.json` | The tenant list for [`scaffold --from-onboard`](#scaffold) |

`.onboard/conf.d/` is a draft the platform does not read. Check it before merging it into the real `conf.d/`:

```bash
da-tools validate-config --config-dir onboard_output/.onboard/conf.d
```

Before merging, check that:

- Thresholds of rules marked `complex` in `migration-plan.csv` are also written to `_defaults.yaml`; verify each one. Rules marked `unparseable` need manual work.
- The `platform_alerts` column lists alerts the platform already has for the same metric. See first whether one of them will do.
- `onboard-hints.json` attaches every database kind it found to every tenant; delete the ones a tenant does not use.

**Cluster name**

With several clusters, every Prometheus must set `global.external_labels.da_cluster` (see [ADR-401](adr/401-multi-cluster-deployment.en.md)). The scrape analysis reports the state; it does not affect the exit code:

| `cluster_identity.status` | Meaning |
|---|---|
| `set` | Set |
| `missing` | The file has `global` but does not set it; add it |
| `unknown` | The file has no `global`, so there is no telling. Check the running Prometheus with [`byo-check`](#byo-check) |

**Examples**

```bash
# Analyze Alertmanager only
da-tools onboard --alertmanager-config ./alertmanager.yml -o onboard_output

# Add a whole directory of rule files, and look at the result without writing files
da-tools onboard --alertmanager-config ./alertmanager.yml --rule-files ./rules/ --dry-run
```

| Code | Description |
|---|---|
| `0` | At least one analysis produced a result |
| `1` | No result at all, for example the scrape config has no `scrape_configs` |
| `2` | No input or a bad parameter, an input file that cannot be read, an invalid tenant name, or an output directory that cannot be written |

If `.onboard/conf.d/` in the output directory still holds a tenant file this run did not find, the run also ends with `2`, so old and new do not mix. Use another output directory, or remove the old files first.

⚠️ In the v2.9.0 image `--rule-files` takes one value only, and it must be a quoted wildcard (for example `'rules/*.yaml'`), not a directory; it does not check tenant names either. <!-- image-caveat: v2.9.0 -->

---

#### parser

Reads `PrometheusRule` YAML and tells whether each rule runs on plain Prometheus or uses functions only VictoriaMetrics has. The result is JSON.

```bash
da-tools parser <subcommand> [options]
```

| Subcommand | Purpose |
|---|---|
| `import` | Analyze a rule file |
| `allowlist` | List the functions only VictoriaMetrics has |

The command needs the `da-parser` binary. It looks at `--da-parser-binary <path>`, then the `$DA_PARSER_BINARY` environment variable, then `$PATH`. The da-tools image includes it.

**`import`**

| Parameter | Description | Default |
|---|---|---|
| `--input <path>` | The rule file; `-` means standard input | (required) |
| `--output <path>` | Where to write the result | `-` (standard output) |
| `--validate-strict-prom` | Check again with Prometheus' own parser | on |
| `--fail-on-non-portable` | Exit 1 when a rule cannot run on Prometheus | off |
| `--fail-on-ambiguous` | Exit 1 when a rule cannot be parsed | off |
| `--generated-by <text>` | The producer name written into the result, such as a CI job ID | `da-parser@<version>` |

**`allowlist`**

| Parameter | Description | Default |
|---|---|---|
| `--format text\|json` | Output format | `text` |

The most useful fields of each rule:

| Field | Content |
|---|---|
| `dialect` | `prom` (standard PromQL), `metricsql` (uses VictoriaMetrics-only syntax) or `ambiguous` (cannot be parsed) |
| `prom_compatible` | Whether Prometheus' parser accepts it |
| `vm_only_functions` | The VictoriaMetrics-only functions it uses |
| `analyze_error`, `strict_prom_error` | Why parsing failed |
| `source_rule_id` | Where the rule is in the source file |

```bash
# Require every rule to run on plain Prometheus
da-tools parser import --input prom-rules.yaml --fail-on-non-portable

# Check rules rendered by Helm
helm template <CHART> | da-tools parser import --input -
```

| Code | Description |
|---|---|
| `0` | Analysis done, no failure condition met |
| `1` | `--fail-on-non-portable` or `--fail-on-ambiguous` was met |
| `2` | Bad parameter, a file that cannot be read or is malformed, or `da-parser` not found |

---

### Onboard — Create tenants and bootstrap CI/CD

#### migrate

Brings one tenant's existing Prometheus rules into the platform. What each rule checks stays the same; it only gains a tenant condition, labels and an expiry date. The migrated alerts don't notify anyone until you have compared them and cut over.

```bash
da-tools migrate <input_file> --tenant <ID> --owner <OWNER> --expiry <YYYY-MM-DD> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `<input_file>` | The tenant's existing Prometheus rule file |

**Options**

| Option | Description | Default |
|------|------|--------|
| `-o, --output-dir <DIR>` | Output directory | `migration_output` |
| `--tenant <ID>` | The tenant the rules belong to | required |
| `--owner <OWNER>` | Who is responsible, written into every alert. Must not contain {{ | required |
| `--expiry <YYYY-MM-DD>` | Expiry date, later than today. A reminder alert starts 14 days before it | required |
| `--dry-run` | Print the report only; write nothing | — |
| `--policy <FILE>` | Policy file the output is checked against | the built-in policy |

<!-- DATOOLS_ARGS_END -->

For what it changes, when it refuses and how to read the report, see [Migration engine](migration-engine.en.md); for the full procedure, see the [migration guide](migration-guide.en.md#bring-rules-over-as-they-are).

Everything is written under `-o`:

| File | Purpose |
|---|---|
| `.migration/migrated/<tenant>/rules.yml` | The rule file, loaded by the Prometheus that scrapes the original metrics |
| `.migration/mapping/<tenant>.yaml` | Old and new rules side by side, for [`validate`](#validate) to compare |
| `migration-report-<tenant>.txt` | The report |

- If any rule is refused, no file is written.
- If the input has no alerts, the report is printed, no file is written and the exit code is `0`.
- Pointing `-o` at a conf.d in use does not affect it: the platform does not read directories whose name starts with `.`.

```bash
da-tools migrate ./legacy-rules.yml --tenant shop --owner team-db --expiry 2027-03-31 --dry-run
da-tools migrate ./legacy-rules.yml --tenant shop --owner team-db --expiry 2027-03-31 -o migration_output/
```

| Code | Description |
|---|---|
| `0` | Done |
| `2` | A problem with the arguments or the input file, a refused rule, output that fails its own check, or an output directory that cannot be written |

⚠️ `migrate` in the v2.9.0 image works the old way: it rewrites rules into platform threshold keys, and its options differ. <!-- image-caveat: v2.9.0 -->

---

#### scaffold

Generates a draft config file for a new tenant. Run without arguments, it asks step by step.

```bash
da-tools scaffold
da-tools scaffold --tenant <ID> --db <LIST> [options]
da-tools scaffold --from-onboard <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--tenant <ID>` | Tenant ID; asked for when omitted | — |
| `--db <LIST>` | What to monitor, comma-separated, e.g. mariadb,redis. Asked for when omitted | — |
| `-o, --output-dir <DIR>` | Output directory | `scaffold_output` |
| `--catalog` | List the supported exporters and exit | — |
| `--non-interactive` | Do not ask; exit when `--tenant` or `--db` is missing | — |
| `--namespaces <LIST>` | The namespaces this tenant uses, comma-separated, for the suggested scrape config | — |
| `--routing-profile <NAME>` | Reference this routing profile | — |
| `--topology {1:1\|N:1}` | One namespace per tenant (1:1) or several (N:1, with `--namespaces`) | `1:1` |
| `--silent-mode {warning\|critical\|all\|disable}` | Which severities are recorded but not notified. disable is the same as not setting it | — |
| `--severity-dedup {enable\|disable}` | Whether a firing critical suppresses the matching warning notification | `enable` |
| `--routing-receiver <ADDR>` | Where notifications go: a URL, or email addresses separated by commas | — |
| `--routing-receiver-type {webhook\|email\|slack\|teams\|rocketchat\|pagerduty}` | How to notify | `webhook` |
| `--routing-smarthost <HOST:PORT>` | SMTP server for email, e.g. smtp.example.com:587 | — |
| `--routing-group-by <LIST>` | Labels to group notifications by, comma-separated | — |
| `--routing-group-wait <DURATION>` | How long to wait before the first notification, 5s to 5m | — |
| `--routing-group-interval <DURATION>` | How long before notifying about new alerts in a group, 5s to 5m | — |
| `--routing-repeat-interval <DURATION>` | How often to repeat while an alert is still firing, 1m to 72h | — |
| `--profile <NAME>` | Reference this profile and write only the values that differ from it | — |
| `--from-onboard <FILE>` | Read the `onboard-hints.json` that onboard writes and generate every tenant at once | — |

<!-- DATOOLS_ARGS_END -->

- `da-tools scaffold --catalog` lists the names `--db` accepts. `kubernetes` is added automatically; you don't need to write it.
- `--profile`, `--topology`, `--silent-mode`, `--severity-dedup` and `--routing-*` take effect only when both `--tenant` and `--db` are given.

Everything is written under `-o`:

| File | Purpose |
|---|---|
| `.scaffold/conf.d/<tenant>.yaml` | The tenant's config |
| `.scaffold/conf.d/_defaults.yaml` | A template for the root defaults |
| `relabel_configs-<tenant>.txt` | Suggested scrape config, only with `--namespaces` |
| `scaffold-report.txt` | A summary |

The draft sits in a directory whose name starts with `.`, which the platform does not read. To check and use it:

1. Run `da-tools validate-config --config-dir <output dir>/.scaffold/conf.d`.
2. Copy the tenant file into your own conf.d.
3. Merge the content of `_defaults.yaml` into your root `_defaults.yaml`.

With `--profile`, first copy the `_profiles.yaml` that defines the profile into `<output dir>/.scaffold/conf.d/`; otherwise the run is refused because the profile cannot be found.

The run is also refused when the draft directory still holds another tenant's file. Remove it, or use another `-o`.

```bash
da-tools scaffold --tenant shop --db mariadb,redis
da-tools scaffold --tenant shop --db redis --topology N:1 --namespaces shop-web,shop-api
```

| Code | Description |
|---|---|
| `0` | Done |
| `2` | A problem with the arguments, an unsupported `--db`, an invalid tenant ID, a generated config that fails its check, or an output directory that cannot be written. Nothing is written |

⚠️ The v2.9.0 image does not check the tenant ID, and writes straight under `-o` instead of a draft directory. <!-- image-caveat: v2.9.0 -->

---

#### grafana-import

Puts Grafana dashboard JSON files into the cluster: it creates a ConfigMap and labels it `grafana_dashboard=1`, and Grafana's sidecar loads it. Needs `kubectl`.

```bash
da-tools grafana-import (--dashboard <FILE> | --dashboard-dir <DIR> | --verify) [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--dashboard <FILE>` | Import one dashboard JSON file | — |
| `--dashboard-dir <DIR>` | Import every .json file in this directory, not its subdirectories | — |
| `--name <NAME>` | ConfigMap name, for `--dashboard` only. Made from the file name when omitted | — |
| `--namespace <NS>` | The namespace Grafana runs in | `monitoring` |
| `--dry-run` | Print the kubectl commands without running them | — |
| `--verify` | Check the dashboards already in the cluster | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

- Every file is read first. If any of them is not valid JSON, none is imported.
- If `kubectl` stops responding part-way, the run stops; the report lists what was applied and what was not attempted.
- When the report says `its label is NOT confirmed`, the ConfigMap exists but may lack the label, and the sidecar will not load it. Run the command again.

```bash
da-tools grafana-import --dashboard overview.json --dry-run
da-tools grafana-import --dashboard-dir ./dashboards --namespace monitoring
da-tools grafana-import --verify --namespace monitoring
```

| Code | Description |
|---|---|
| `0` | Done |
| `1` | `--verify` found a dashboard whose content is not valid JSON |
| `2` | A problem with the arguments, a file that cannot be read, or a failed `kubectl` call |

---

#### init

Generates what your Git repo needs to work with the platform: conf.d, a CI pipeline, deployment config and pre-commit checks. Run without arguments, it asks step by step.

```bash
da-tools init [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--ci {github\|gitlab\|both}` | CI platform | `both` |
| `--tenants <LIST>` | Tenant IDs, comma-separated. When other options are given without it, a terminal is asked; otherwise the run fails | — |
| `--rule-packs <LIST>` | Rule packs to use, comma-separated | `mariadb,kubernetes` |
| `--deploy {kustomize\|helm}` | Deployment method | `kustomize` |
| `--custom-alert-rules {configmap\|none}` | Whether to generate the ConfigMap of custom alert rules. Choose none with the Prometheus Operator, or when the rules do not fit in one ConfigMap | `configmap` |
| `-o, --output-dir <DIR>` | Output directory | `.` |
| `--non-interactive` | Do not ask; exit when `--tenants` is missing | — |
| `--force` | Overwrite existing files, hand-edited tenant config included, with no backup | — |
| `--dry-run` | List the files that would be created, overwritten and removed; write nothing | — |
| `--namespace <NS>` | The namespace the monitoring components run in | `monitoring` |
| `--da-tools-image <IMAGE>` | The da-tools image the generated CI uses, the same release as the one running init | `ghcr.io/vencil/da-tools:v0.0.0-dev` |
| `--config-source {configmap\|git}` | Where config comes from; only configmap is supported for now | `configmap` |

<!-- DATOOLS_ARGS_END -->

For the files it generates, how to choose a deployment method and how to deploy, see [Manage configuration in Git and deploy it automatically](integration/gitops-deployment.en.md).

**When the directory already has files**

| Situation | Result |
|---|---|
| init has run here before (there is a `.da-init.yaml`) | Refused, unless you add `--force` |
| A file init did not write sits at a path it would write | Refused, unless you add `--force` |
| Another file in conf.d may already declare the tenant | That tenant's file is not generated and is listed; the rest goes ahead |
| The root defaults use another file name, such as `_defaults.yml` | `_defaults.yaml` is not generated and is listed; the rest goes ahead |
| A tenant would be declared twice, or root defaults exist under two names | Refused, even with `--force`. Merge them into one first |
| A tenant file to be rewritten also declares a tenant not in `--tenants` | Refused, even with `--force`. Move that tenant to its own file, or add it to `--tenants` |
| A path differs only in case, such as `Conf.D/` | Refused, even with `--force`. Rename it first |
| conf.d cannot be split into ConfigMaps (`--deploy kustomize` only) | Refused, with the reasons |

A refused run writes nothing.

⛔ `--force` overwrites every generated file, each tenant's config included, **with no backup**. Old files this run no longer generates are deleted if unchanged and kept if edited. Use `--dry-run` first to see which files are affected. The one file it never overwrites is the root `.gitlab-ci.yml`.

```bash
da-tools init --ci github --tenants shop,payments --rule-packs mariadb,redis,kubernetes --non-interactive
da-tools init --ci both --tenants shop --dry-run
```

| Code | Description |
|---|---|
| `0` | Done, including when some files were skipped |
| `1` | Refused per the table above; nothing was written |
| `2` | A problem with the arguments, options given without `--tenants`, or conf.d has [a file or directory that cannot be read](#confd-refusal) |

⚠️ `init` in the v2.9.0 image generates the old way of deploying and has no `--custom-alert-rules`; see [the note at the top of the deployment page](integration/gitops-deployment.en.md). <!-- image-caveat: v2.9.0 -->

---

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
| `defaults_toplevel_ignored` | error | The file has `defaults:`, but thresholds or similar keys sit outside it and have no effect. Move thresholds under `defaults:`; for any other key, follow the fix in the message (keys that belong at the top level, such as `_routing_defaults` and `max_metrics_per_tenant`, are not affected) |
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

The JSON report of `defaults-impact`, `served-values` and `effective` all carry `config_hash`, which stands for the whole tree just read. When it equals `config_hash` on the exporter metric `da_config_info`, the Pod has loaded exactly this config. Any difference in file name, location or content gives a different value. With `--overlay` it is `null` and cannot be compared.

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

Compares one tenant's alerts before and after the move: do the old rules and the ones [`migrate`](#migrate) wrote fire at the same times? Use it to decide whether you can cut over.

```bash
da-tools validate --mapping <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--mapping <FILE>` | The mapping migrate wrote, .migration/mapping/&lt;tenant&gt;.yaml | required |
| `--prometheus <URL>` | The Prometheus that loads the new rules | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--legacy-prometheus <URL>` | The Prometheus that loads the old rules | the same as `--prometheus` |
| `-o, --output-dir <DIR>` | Output directory | `validation_output` |
| `--watch` | Keep comparing until `--rounds` is reached | — |
| `--interval <SEC>` | Seconds between rounds; not shorter than the rules' evaluation interval | `60` |
| `--rounds <N>` | How many rounds to compare at most | `10` |
| `--auto-detect-convergence` | Stop once enough rounds in a row agree, and write the result file cutover needs | — |
| `--stability-window <N>` | How many rounds in a row must agree | `5` |
| `--convergence-output <FILE>` | Path of that result file | `cutover-readiness.json` in the output directory |

<!-- DATOOLS_ARGS_END -->

For how to start a comparison and read mismatches, see [Shadow comparison and cutover](shadow-monitoring-sop.en.md).

- Without `--watch` it compares once.
- To get the `cutover-readiness.json` that `cutover` needs, give both `--watch` and `--auto-detect-convergence`.
- It compares the alerts that fired between rounds, not those firing at one moment, so `--interval` must not be shorter than the rules' evaluation interval.
- `validation-report.csv` keeps only the latest round.

```bash
da-tools validate --mapping migration_output/.migration/mapping/shop.yaml
da-tools validate --mapping migration_output/.migration/mapping/shop.yaml --watch --interval 60 --rounds 1440 --auto-detect-convergence
```

| Code | Description |
|---|---|
| `0` | This round agrees; with `--auto-detect-convergence`, enough rounds in a row agreed |
| `1` | Something disagrees or cannot be judged; with `--auto-detect-convergence`, the run ended without enough agreeing rounds in a row |
| `2` | A problem with the arguments or the mapping file, a failed Prometheus query, rules that are not loaded, or a tenant condition that selects no data. `--watch` stops at once too |

⚠️ `validate` in the v2.9.0 image works the old way: it compares values, and its options and exit codes differ. <!-- image-caveat: v2.9.0 -->

---

#### backtest

Estimates the effect of a threshold change from Prometheus history: over a past period, at how many points would the old and the new threshold be exceeded?

```bash
# Compare two conf.d directories
da-tools backtest --config-dir <NEW_DIR> --baseline <OLD_DIR> [options]

# Try a single value
da-tools backtest --tenant <ID> --metric <KEY> --old-value <V> --new-value <V> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | conf.d after the change; needs `--baseline` | — |
| `--tenant <ID>` | The tenant, to try a single value; needs `--metric` | — |
| `--baseline <DIR>` | conf.d before the change | — |
| `--metric <KEY>` | The threshold key, with `--tenant` | — |
| `--old-value <VALUE>` | The value before the change, with `--tenant` | — |
| `--new-value <VALUE>` | The value after the change, with `--tenant` | — |
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--lookback <DURATION>` | How far back to look, e.g. 7d, 24h or 30m | `7d` |
| `--skip-if-unavailable` | Exit 0 when Prometheus is unreachable | — |
| `-o, --output <FILE>` | Also write the JSON report to a file | — |
| `--json` | Print JSON only | — |
| `--markdown-output <FILE>` | Also write a Markdown report to a file, for a PR comment | — |

<!-- DATOOLS_ARGS_END -->

- Comparing two conf.d directories looks at the values each tenant actually gets, so changes to `_defaults.yaml` or a profile count too.
- Trying a single value does not read conf.d. Give at least one of `--old-value` and `--new-value`, written as in conf.d, for example `70` or `70:critical`.

To get conf.d as it was before a change, check out the previous commit into another directory:

```bash
mkdir base && git archive HEAD~1 conf.d | tar -x -C base
da-tools backtest --config-dir conf.d --baseline base/conf.d
```

**How risk is judged**

| Risk | When |
|---|---|
| `HIGH` | It was never exceeded and now would be; the count changes by more than 50%; a newly enabled threshold is exceeded more than 10% of the time; or the new value is written wrong, so the alert stops |
| `MEDIUM` | The count changes by more than 20%; a threshold is disabled; or a newly enabled threshold is exceeded, but no more than 10% of the time |
| `LOW` | Anything else, including neither threshold being exceeded |
| `UNKNOWN` | Not estimated; the report says why |

These are not estimated and don't affect the exit code:

- There is no data for the period.
- No platform alert uses the threshold.
- The threshold has a `{...}` condition, or the same alert also has thresholds with conditions.
- Custom alerts (`_custom_alerts`). Only the tenants whose custom alerts changed are listed.

**Reading the result**

- It counts points in time over the threshold, not alerts. The alert's `for`, maintenance windows and other conditions are not included.
- When Prometheus holds data for one tenant from several clusters, each cluster is estimated separately and the worst one counts.
- `series at the same time that differ only in` usually means the query reached an HA Prometheus pair without deduplication. Query an endpoint that deduplicates, such as Thanos Query.
- When the exit code is `2`, don't read the files from `-o` and `--markdown-output`; they may be left over from an earlier run.

| Code | Description |
|---|---|
| `0` | Done, nothing is `HIGH` |
| `1` | At least one change is `HIGH`; check it before merging |
| `2` | A problem with the arguments, [a conf.d that cannot be read](#confd-refusal), an output file that cannot be written, an unreachable Prometheus, or any failed query |

`--skip-if-unavailable` turns only "Prometheus is unreachable" into `0`; other errors stay the same.

⚠️ The v2.9.0 image guesses the metric from the key's name and queries the wrong one for about half of the thresholds. Don't rely on its result. <!-- image-caveat: v2.9.0 -->

---

#### cutover

Cuts one tenant over once the comparison agrees: it writes `_routing_migrated: active` into the tenant's config file, so that the migrated alerts start notifying.

```bash
da-tools cutover --readiness-json <FILE> --tenant <ID> --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--readiness-json <FILE>` | The `cutover-readiness.json` validate wrote | required |
| `--tenant <ID>` | The tenant to cut over | required |
| `--config-dir <DIR>` | The root of conf.d; the tenant's file is written | required |
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--namespace <NS>` | The namespace of the comparison Job and Alertmanager | `monitoring` |
| `--dry-run` | Print the commands and the file that would be written, and do nothing | — |
| `--force` | Cut over even if the comparison does not agree yet | — |
| `--json-output` | Also print a JSON report | — |

<!-- DATOOLS_ARGS_END -->

It does these things in order:

1. Checks that `--readiness-json` belongs to this tenant and says the rules agree.
2. Deletes the comparison Job named `shadow-monitor`, if there is one.
3. Writes `_routing_migrated: active` into the file that declares the tenant.
4. Prints what you have to do next, with the commands.
5. Checks that Prometheus has this tenant's thresholds.

⚠️ It does **not** apply the routes or remove the old rules. For the order and how to roll back, see [Shadow comparison and cutover](shadow-monitoring-sop.en.md#4-cut-over).

- `--config-dir` takes the root of conf.d, not a subdirectory.
- If the tenant's file cannot be found, two files declare the tenant, or the file cannot be changed, nothing is done.
- If a step fails part-way, the report lists the steps already done.

```bash
da-tools cutover --readiness-json cutover-readiness.json --tenant shop --config-dir conf.d --dry-run
da-tools cutover --readiness-json cutover-readiness.json --tenant shop --config-dir conf.d
```

| Code | Description |
|---|---|
| `0` | Done |
| `1` | Not in agreement yet, the cluster rejected a step, or the tenant's thresholds are not in Prometheus |
| `2` | A problem with the arguments or input file, a conf.d that [cannot be read](#confd-refusal) or written, or an unreachable cluster or Prometheus |

⚠️ `cutover` in the v2.9.0 image deletes the `prometheus-rules-old` ConfigMap, other tenants' old rules included, and does not switch the routing. Don't use it. <!-- image-caveat: v2.9.0 -->

---

#### shadow-verify

Checks the three phases of a shadow comparison: before it starts, while it runs, and before the cutover.

```bash
da-tools shadow-verify <phase> [options]
```

<!-- DATOOLS_ARGS_START -->

**Arguments**

| Parameter | Description |
|------|------|
| `{preflight\|runtime\|convergence\|all}` | The phase to check |

**Options**

| Option | Description | Default |
|------|------|--------|
| `--mapping <FILE>` | The mapping migrate wrote, .migration/mapping/&lt;tenant&gt;.yaml | — |
| `--report-csv <FILE>` | The `validation-report.csv` validate wrote | — |
| `--readiness-json <FILE>` | The `cutover-readiness.json` validate wrote | — |
| `--prometheus <URL>` | Prometheus address | `$PROMETHEUS_URL`, else `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager address | `http://localhost:9093` |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

| Phase | What it checks | Files it needs |
|---|---|---|
| `preflight` | The migrated rules are loaded and notify no one | `--mapping` |
| `runtime` | Whether any alert disagrees or cannot be judged, and whether every tenant is covered | `--report-csv` |
| `convergence` | Whether you can cut over, and whether the latest round disagreed | `--report-csv`, `--readiness-json` |
| `all` | All of the above | All of the above |

⚠️ An item whose file you did not give is **skipped**, and the overall result can still be PASS. Check that nothing was skipped.

```bash
da-tools shadow-verify preflight --mapping migration_output/.migration/mapping/shop.yaml
da-tools shadow-verify runtime --report-csv validation_output/validation-report.csv
da-tools shadow-verify convergence --report-csv validation_output/validation-report.csv --readiness-json validation_output/cutover-readiness.json
```

| Code | Description |
|---|---|
| `0` | Nothing failed |
| `1` | At least one check failed |
| `2` | A problem with the arguments or files, a failed Prometheus query, or an `--alertmanager` you gave that cannot be read |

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

Compares two versions of a rule pack and points out the changes that stop existing silences from working. Use it before upgrading a rule pack.

```bash
da-tools rule-pack-diff --from <OLD_FILE> --to <NEW_FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--from <FILE>` | The old rule pack | required |
| `--to <FILE>` | The new rule pack | required |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when a change breaks silences | — |

<!-- DATOOLS_ARGS_END -->

| Change | Does it break silences? |
|---|---|
| An alert removed or renamed | Yes |
| A label added or removed, or a label value changed (such as `severity: warning` to `critical`) | Yes |
| An alert turned into a recording rule, or the other way round | Yes |
| The expression, annotations, `for:` and other fields | No, listed for information only |

```bash
git show <OLD_TAG>:rule-packs/rule-pack-mariadb.yaml > old.yaml
da-tools rule-pack-diff --from old.yaml --to rule-packs/rule-pack-mariadb.yaml
```

| Code | Description |
|---|---|
| `0` | Compared; without `--ci`, also 0 when a change breaks silences |
| `1` | `--ci` was given and a change breaks silences |
| `2` | Wrong argument, or a file cannot be read or is not a valid rule file |

---

#### silencer-drift-check

After a rule pack upgrade, finds silences that no longer match any alert. Such a silence reports no error, but the alert it used to silence notifies again.

It does not connect to Alertmanager; export the silences to a file first.

```bash
da-tools silencer-drift-check --silences-file <FILE> --rule-pack-dir <DIR> [options]
da-tools silencer-drift-check --silences-file <FILE> --rule-source <PATH> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--silences-file <FILE>` | The silences amtool exported, as JSON | required |
| `--rule-source <PATH>` | Your own rule file, or a directory of them (with its subdirectories) | — |
| `--rule-pack-dir <DIR>` | The platform's rule pack directory | — |
| `--exclude <GLOB>` | With `--rule-source`, skip matching files; a pattern with / is matched against the relative path, otherwise the file name; repeatable | — |
| `--include-inactive` | Also check silences that have expired or not started | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when a silence matches nothing | — |

<!-- DATOOLS_ARGS_END -->

Give either `--rule-pack-dir` or `--rule-source`:

- For the platform's rule pack directory use `--rule-pack-dir`, which accepts `rule-pack-*.yaml` only.
- For your own rule file or directory use `--rule-source`. It also reads rules held in a ConfigMap or a `PrometheusRule`. YAML that is not rules makes it exit `2`; leave such files out with `--exclude`.

```bash
amtool silence query -o json --alertmanager.url=http://localhost:9093 > silences.json
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/
```

The report also lists how many rules each silence matches, largest first. A number far larger than you expect usually means the matchers are too broad and other alerts are being silenced. It counts rules, not alerts firing now.

⛔ Do not use `--ci` in CI on silences exported from a live system. The `tenant` label in the rule packs is filled in only at query time, so a silence for one tenant (such as `tenant="shop"`) is wrongly reported as matching nothing.

| Code | Description |
|---|---|
| `0` | Checked; without `--ci`, also 0 when a silence matches nothing |
| `1` | `--ci` was given and a silence matches nothing or is malformed |
| `2` | Wrong argument, or the silences file or a rule file cannot be read |

⚠️ The v2.9.0 image has no `--rule-pack-dir` or `--exclude`; use `--rule-source` instead. <!-- image-caveat: v2.9.0 -->

---

#### operator-generate

Turns the rule packs into `PrometheusRule` and `ServiceMonitor` objects for Prometheus Operator. For the whole setup see [Prometheus Operator integration](integration/prometheus-operator-integration.en.md).

```bash
da-tools operator-generate [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule pack directory | `rule-packs` |
| `--output-dir <DIR>` | Write the result into this directory; without it, print to stdout | — |
| `--namespace <NS>` | Namespace written into the generated objects | `monitoring` |
| `--gitops` | Sort keys and leave out timestamps, so every run gives the same output | — |
| `--dry-run` | Print to stdout and write no file | — |
| `--json` | Print JSON | — |
| `--components {all\|rules\|servicemonitor}` | Which kind to generate; all is both | `all` |
| `--kustomize` | Also generate `kustomization.yaml`; use it with `--output-dir` | — |
| `--selector-label <KEY=VALUE>` | Label added to the generated objects so that Prometheus selects them; repeatable | `release=kube-prometheus-stack` |

<!-- DATOOLS_ARGS_END -->

- The rule pack directory may hold only rule packs (`rule-pack-*.yaml`) and their index files; any other YAML makes it exit `2`.
- Prometheus must be able to select the generated objects. If your Helm release is not called `kube-prometheus-stack`, add `--selector-label release=<name>`.
- Rules in the platform's self-monitoring pack that an Operator setup does not need are left out and listed on stderr.
- This command does not generate alert routing. Generate it with [`generate-routes`](#generate-routes), as described in [Set up the alert routes](integration/prometheus-operator-integration.en.md#4-set-up-the-alert-routes).

```bash
# Write files
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir deploy/rules --gitops

# Apply directly
da-tools operator-generate --rule-packs-dir rule-packs/ | kubectl apply -f -
```

| Code | Description |
|---|---|
| `0` | Generated |
| `2` | Wrong argument, the rule pack directory cannot be used, or the output directory cannot be written |

⚠️ The v2.9.0 image also reads conf.d and generates an `AlertmanagerConfig` per tenant; do not apply those files. <!-- image-caveat: v2.9.0 -->

---

#### operator-check

Checks whether the platform's rules, scrape configuration and Secret mounts are in place in a Prometheus Operator cluster.

```bash
da-tools operator-check [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--namespace <NS>` | Namespace to check | `monitoring` |
| `--rule-packs-dir <DIR>` | Rule pack directory, to compare the count; not compared when the default directory does not exist | `rule-packs` |
| `--prometheus <URL>` | Prometheus address; scrape targets are checked only when it is given | — |
| `--secret-mounts <FILE>` | The list generate-routes `--secret-mounts-out` wrote; Secret mounts are checked only when it is given | — |
| `--alertmanager <NAME>` | Check this Alertmanager only; needs `--secret-mounts` | all of them |
| `--kubeconfig <FILE>` | The kubeconfig file | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when something failed | — |

<!-- DATOOLS_ARGS_END -->

| Check | What a failure or warning means |
|---|---|
| Operator | Prometheus Operator is not installed in the cluster |
| `PrometheusRule` | The cluster holds fewer than there are rule packs, or none |
| `ServiceMonitor` | There is none |
| `AlertmanagerConfig` | Objects generated by an older version are still there and come before your routes; [remove them](integration/prometheus-operator-integration.en.md#remove-alertmanagerconfig-objects-left-by-an-older-version) |
| Secret mounts | Alertmanager does not mount a Secret a receiver uses, so those notifications cannot be sent. Checked only with `--secret-mounts` |
| Scrape targets | An exporter cannot be scraped. Checked only with `--prometheus` |

```bash
da-tools operator-check --namespace monitoring --prometheus http://localhost:9090
```

The identity it runs as must be able to read the CRD list and the objects above in `--namespace`. It does not read what is inside a Secret, so it cannot tell that a key is missing from one.

| Code | Description |
|---|---|
| `0` | Checked; without `--ci`, also 0 when something failed |
| `1` | `--ci` was given and something failed |
| `2` | Wrong argument, the cluster is unreachable or permission is missing, or the Prometheus targets cannot be read |

⚠️ The v2.9.0 image has no `--secret-mounts`, and warns when there is no `AlertmanagerConfig`; ignore that warning. <!-- image-caveat: v2.9.0 -->

---

#### runtime-audit

Compares the rule packs with the rules Prometheus has actually loaded, and finds rules that are not loaded or fail to run. It only reads and changes nothing.

```bash
da-tools runtime-audit --prometheus <URL> [options]
da-tools runtime-audit --runtime-json <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule pack directory | `rule-packs` |
| `--prometheus <URL>` | Prometheus address | — |
| `--runtime-json <FILE>` | Read a saved `/api/v1/rules` response instead of connecting | — |
| `--strict-orphan` | Count ORPHAN as a difference too; needs `--ci` | — |
| `--json` | Print JSON | — |
| `--ci` | Exit 1 when there is a difference | — |

<!-- DATOOLS_ARGS_END -->

| Result | Meaning | Common cause |
|---|---|---|
| `MISSING` | In the rule packs, not loaded by Prometheus | A failed reload, or a ConfigMap not updated yet or deleted |
| `UNHEALTHY` | Loaded, but fails to run | See `lastError` in the message |
| `ORPHAN` | Still loaded by Prometheus, no longer in the rule packs | An old rule was not removed |

- `ORPHAN` looks only at groups that are in the rule packs, so your own other rules are not listed.
- If you deploy only some of the rule packs, the others are reported as `MISSING`. Point `--rule-packs-dir` at a directory holding only the ones you deploy.
- If you deploy with `operator-generate`, the platform rules it leaves out are also reported as `MISSING`. That is expected.

```bash
da-tools runtime-audit --prometheus http://localhost:9090
```

| Code | Description |
|---|---|
| `0` | No difference, or `--ci` was not given |
| `1` | `--ci` was given and there is a `MISSING` or `UNHEALTHY`; with `--strict-orphan`, an `ORPHAN` too |
| `2` | Wrong argument, a rule pack cannot be read, or the rules cannot be read from Prometheus |

---

#### migrate-to-operator

Turns rules held in ConfigMaps into `PrometheusRule` objects and adds a migration checklist. For the platform's own rule packs use [`operator-generate`](#operator-generate); this command is for rules you wrote yourself.

```bash
da-tools migrate-to-operator --source-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--source-dir <DIR>` | Directory holding the ConfigMaps or rule files | required |
| `--output-dir <DIR>` | Write the result and the checklist into this directory; without it, print to stdout | — |
| `--namespace <NS>` | Namespace written into the generated objects | `monitoring` |
| `--dry-run` | Print to stdout and write no file | — |
| `--checklist-only` | Print the checklist only and write no file | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

- It reads only the YAML files at the top level of `--source-dir`: ConfigMaps, the output of `kubectl get cm -o yaml`, or plain rule files.
- One ConfigMap gives one `PrometheusRule`, named `da-rule-pack-<source name>`.
- Objects that already are a `PrometheusRule` are not converted, only listed in the checklist.
- It does not generate alert routing. For all the steps, and for going back, see [Move over from ConfigMap mode](integration/prometheus-operator-integration.en.md#move-over-from-configmap-mode).

```bash
# Look at the result first
da-tools migrate-to-operator --source-dir configmaps/

# Write files
da-tools migrate-to-operator --source-dir configmaps/ --output-dir ./migration-output
```

| Code | Description |
|---|---|
| `0` | Converted |
| `2` | Something is wrong and no file was written; the message says what |

It exits `2` when:

- The source directory cannot be used, holds no YAML, or holds a file that is neither rules nor a Kubernetes object.
- Two sources would give objects of the same name, or a name breaks the Kubernetes rules.
- Two files in one ConfigMap have a group of the same name. Rename one of them first.
- The output directory holds a `da-rule-pack-*.yaml` left by an earlier run that this run would not write. Move it away first.

⚠️ The v2.9.0 image also reads conf.d and generates `AlertmanagerConfig` objects, writes to `migration-output` when `--output-dir` is not given, and names objects differently. After running a newer version again, delete the objects with the old names as the checklist says, or the same rules are loaded twice. <!-- image-caveat: v2.9.0 -->

---

#### migrate-credentials

Finds notification credentials written out in conf.d, changes the tenants' ones into Secret references, and lists the credentials to replace. For the steps see [Replace credentials already written in plain text](integration/notification-routing.en.md#replace-credentials-already-written-in-plain-text); for which fields count, see [Which fields need a Secret](integration/notification-routing.en.md#which-fields-need-a-secret).

```bash
da-tools migrate-credentials --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--config-dir <DIR>` | The root of conf.d | required |
| `--write` | Rewrite conf.d and write the Secret files; needs `--manifests-out` | — |
| `--manifests-out <DIR>` | Directory for the Secret files, which must be outside any Git working tree; without `--write` only the path is checked | — |
| `--policy <PATH>` | Deployment policy file, the same one for every command. Without it the allowlist of receiver domains is not applied | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

Without `--write` it only prints the plan. With `--write` it does two things, and neither of them if any place cannot be changed:

1. Writes one Secret file per tenant, `da-<tenant>.yaml`, into `--manifests-out`. It holds the credentials themselves, so the directory must be outside any Git working tree.
2. Replaces the credentials in conf.d with references to the Secret.

Credential values are written only to the Secret files, never to the screen or the JSON report. To see what changed, use `git diff`.

What the report holds:

| JSON field | Contents | What to do |
|---|---|---|
| `plan` | Places that will be rewritten | Check them, then add `--write` |
| `decisions` | Places the tool does not handle, with the reason, such as credentials in platform files or a URL with a user name and password | Change them yourself |
| `rotate` | Every plain-text credential found, with file, line and tenant | Replace every one |
| `blocked_after_rewrite` | Settings that would still be refused after the rewrite, usually because the policy does not allow the destination | Fix them, then run again |
| `unread`, `unjudged` | Files nothing reads, or receivers written so that they cannot be judged | Fix them, then run again |

⛔ The tool only guarantees that the fields it rewrote are no longer plain text. Comments, other files and the Git history may still hold the same value, so replace every credential listed under `rotate`.

| Code | Description |
|---|---|
| `0` | No plain-text credential was found and every file was read |
| `1` | Something needs your attention. Also 1 after a successful `--write`, because the credentials have not been replaced yet |
| `2` | Wrong argument, a file cannot be read, `--manifests-out` cannot be used, or a write failed. The message says which files were already written |

In a container, mount the `--manifests-out` directory separately. The container cannot see the host's Git, so make sure yourself that the directory is not in any Git working tree:

```bash
mkdir -m 700 -p "$HOME/da-secrets"
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace -v "$HOME/da-secrets:/secrets" \
  ghcr.io/vencil/da-tools:v0.0.0-dev migrate-credentials --config-dir conf.d \
  --manifests-out /secrets --write
```

⚠️ The v2.9.0 image does not have this command; use a newer image. <!-- image-caveat: v2.9.0 -->

---

#### rule-pack-split

Splits the rule packs in two: recording rules computed in each edge cluster, and thresholds and alerts judged in the central cluster. For when you need this and how to load the result, see [Multi-cluster integration](integration/federation-integration.en.md#step-4-split-the-kubernetes-pack-onto-the-edges).

```bash
da-tools rule-pack-split [options]
```

<!-- DATOOLS_ARGS_START -->

**Options**

| Option | Description | Default |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule pack directory | `rule-packs` |
| `--output-dir <DIR>` | Output directory | `split-output/` |
| `--operator` | Write PrometheusRule objects | — |
| `--namespace <NS>` | With `--operator`, the namespace written into the objects | `monitoring` |
| `--gitops` | Sort keys, so every run gives the same output | — |
| `--dry-run` | Show the result and write no file | — |
| `--json` | Print JSON | — |

<!-- DATOOLS_ARGS_END -->

```bash
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/
```

In the output directory, `edge-rules/` goes to the edge clusters and `central-rules/` to central. The platform's self-monitoring pack is not split; keep it on central as it is.

`NOTE: edge must federate from central` means the edge rules need data that only central has. Set it up as described in [Series the edges pull from central](integration/federation-integration.en.md#series-the-edges-pull-from-central), or those rules give no result.

| Code | Description |
|---|---|
| `0` | Split |
| `1` | Split, but the central rules use series the edge does not produce; they are listed |
| `2` | Wrong argument, the rule pack directory cannot be used, or the output directory cannot be written |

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
