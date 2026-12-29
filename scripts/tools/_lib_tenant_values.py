"""Per-tenant values from Go: /metrics via da-guard served-values, /effective via da-guard effective.

What /metrics serves (#2115) and what tenant-api's /effective resolves
(#2564), each read from da-guard rather than re-derived in Python.

Semantics: `da-guard served-values` = /metrics, `da-guard effective` =
/effective. This module runs those subcommands and parses their JSON; it
decides nothing about the values itself.

`load_served_tree(conf_d, at=None, binary=None, schedules=False)` returns a `ServedTree`:
`tenants` is `load_served_values`'s answer, `skipped` the files the exporter's
load read but serves no tenant from (a file outside the `_` files with no
`tenants:` mapping, #2115 R3), each a `SkippedFile(file, reason)` in the words
of the load; `stderr_lines` every non-empty line da-guard wrote to stderr on
a run that succeeded (a successful run would otherwise swallow them), split on
"\n" only. They are not sorted into kinds here. The keys of `values` / `severities` /
`schedules` / `dropped` are canonical; a key a caller holds in a retired
#1231 spelling is put in the canonical one by `key_spellings` (`da-guard
key-spellings`, #3556) — no table or rule of it is kept here. `print_load_warnings` prints
both: each of those lines behind `DA_GUARD_PREFIX` and escaped with
`safe_label`, then one named WARN line per skipped file. A file the load
cannot stat or read (da-guard's `unreadable`) is not a warning: it raises
`ParseFailedError`, as a file that does not decode does.

What is passed on is da-guard's stderr line by line, never a faithful copy of
what the exporter meant: a file name holding a real "\n" is printed by Go as
two lines, and nothing here can tell those two from two messages. The prefix
is what keeps either of them off column 0.

`load_served_schedules(conf_d, at=None, binary=None, partial=False,
tenants=None)` (#3877) returns a `ServedSchedules`: `tenants` is each
tenant's `schedules` alone (key -> `KeySchedule`, as below), from `da-guard
served-values --schedules-only`, which reads nothing at `at` alone — so a
part of the day /metrics cannot be gathered in is a segment carrying that
error wherever `at` (default: now) falls, never a failed run, and the time
of day cannot change the answer; `at` still decides what has expired. For a
caller that judges the whole day and reads no value at an instant. The other
fields, `partial` and `tenants` are `load_served_tree`'s.

`load_served_facts(conf_d, binary=None, partial=False)`
(#3918) returns a `ServedFacts`: `tenants` is each tenant's `TenantFacts`
(`custom_alerts`, `custom_alerts_error`, `custom_alerts_finding`,
`metadata`, `routing`, `expected_exporters`, `severity_dedup`,
`namespaces`), from
`da-guard served-values --config-facts`, which resolves and gathers
nothing — so the time the run starts at, and a part of the day /metrics
cannot be gathered in, change nothing. For a caller whose verdict must not
depend on when it runs. `severity_dedup_problems` / `severity_dedup_schedules`
(#3621, #4535) are the tree's `_severity_dedup` values the exporter does not
read and those written with a schedule — for the route generator's inhibit
rules. The other fields and `partial` are `load_served_tree`'s;
`whole_served_facts` raises for a partial answer what `partial=False`
would have.

`load_served_values(conf_d, at=None, binary=None, schedules=False)` returns
`{tenant_id: TenantValues}`:

* `values` — every key /metrics serves for the tenant, canonical spelling; a
  threshold's value is a float, a reserved key's value is what the
  exporter's resolver for it reads at `at` (default: now).
* `severities` — the severity label of each threshold key in `values`.
* `unserved` — keys the tenant's merged config carries with no entry in
  `values` (switched off included), value as written; plus the threshold
  keys it inherits from a subtree `_defaults.yaml` that the exporter cannot
  deliver (not declared at the root or in `optional_overrides:`; reserved
  keys, keys the exporter never serves as a threshold row such as
  `_silent_*` / `_state_*`, and switched-off keys excluded; #1976) — for
  those the value is the exporter's
  normalised rendering of the deepest threshold-shaped one, not as written.
* `dropped` — keys whose row /metrics drops because the exporter cannot build
  its series; key → the reason for each dropped row. `dropped` is keyed by the
  canonical spelling, `unserved` by the spelling as written.
* `schedules` — None unless `schedules=True` (da-guard `--schedules`: it
  resolves the tree once per part of the day in which some schedule changes,
  so it is asked for only by a caller that reads it). Then: the whole UTC day
  of every threshold key /metrics serves at
  some minute of it (or whose `expires:` the exporter honours), canonical
  spelling → `KeySchedule` (#2115 (c)): `segments`, each a
  `ScheduleSegment(start, end, value, severity, error, series, reason)` — `"HH:MM"` to
  `"HH:MM"` (the last ends `"24:00"`), in order with no gap; `value` a float
  as in `values`, or None when the key has no /metrics row in that segment
  (`severity` None too). `error` is None except in a segment (never the one
  holding `at`) in which the exporter's /metrics cannot be gathered at all:
  then it is da-guard's text for that failure, and `value` / `severity` are
  None — nothing is served then, for any key. `series` is the key's series
  in that segment, as in `TenantValues.series` (a window serving
  `N:critical` is another series); None exactly when `value` is None.
  The segments are the exporter's reading, so a
  caller checking "every part of the day" reads them as they are and never
  reads the `overrides:` of the config itself. `expires` (as written) and
  `expired` (the exporter's verdict at `at`) are None unless the exporter
  honours a time-box on the key (base keys only); the segments already
  follow that verdict.
* `series` (#2750) — for each threshold key of `severities` (exactly those
  keys), the /metrics series its rows are, a tuple of `Series(name, labels,
  metric_key, legacy_twin, dimensions, dimensions_regex)`: `name` and `labels`
  (the full label set) as the Gather of the exporter's /metrics returns them,
  `metric_key` the key the exporter's resolver parsed the `component` /
  `metric` labels from (`X` for `X_critical` and for `X{db="a"}`), and the
  dimensional labels the key writes (`{}` for none). Every key derived from a
  retired alias's target (the target, its `_critical`, its dimensional
  spellings) has two: its own row first, then its legacy twin — the same
  value under the retired metric identity, `legacy_twin` True (the
  resolver's mark). A key /metrics serves no row for
  (`unserved`, or only `dropped`) has no entry, nor does `_custom_alerts`.
* `state_filters` (ADR-204) — every state filter on for the tenant at `at`,
  filter name -> the `severity` label of its `user_state_filter` row on
  /metrics. A filter that is off has no entry; `values["_state_<filter>"]`
  stays the True / False reading.
* `time_boxes` — every time-box the exporter honours on an operational mode,
  `_silent_mode` (one `TimeBox` per silenced severity) or `_state_maintenance`
  -> its `TimeBox(target, expires, expired)`s. The mode's reading in `values`
  only says whether it is in force at `at`; extending it or making it
  open-ended changes this instead.
* `routing` — the tenant's `_routing` as the exporter module's routing
  resolver reads it, None when it accepts none. The collector does not read
  `_routing` (the route generator does), so it is not in `values`; a
  `_routing` the resolver rejects is in `unserved`, as written.
* `keys` (ADR-205 §5) — every key of the tenant's merged config and
  of `unserved`, spelt as there -> `ServedKey(exporter, reason, registered,
  declared, hint)`: whether the exporter reads it (a threshold key, a `_` key
  the reserved-key registry does not list and `_custom_alerts`: whether it
  has /metrics rows, kept or dropped; any other `_` key as the registry
  declares, except a `_state_<filter>` for a filter the root does not
  declare), and if
  not, why (`SERVED_KEY_REASONS`; #3140: `value_non_finite` /
  `value_unparsed` is a value the row resolver refused and served no row
  for, not a switch-off, and `refused` names such a refusal also when the
  platform default is served instead; `root_default_refused` is a key
  the tenant does not write whose root `defaults:` value the resolver
  refuses, so it gets no default row — `refused` says why, #3250;
  `base_disabled` is a `<base>_critical` / `<base>{…}` key served no row
  because the tenant switches its base off, #3046). A no-row schedule segment's `reason`
  says the same per part of the day (`SEGMENT_REASONS`). For a `_` key, `registered` says whether
  the registry lists it and `declared` names its other readers, reader ->
  layers. Facts, not a verdict: `disabled` does not say whether switching
  the key off changed anything: with `disable_effects=True` (da-guard
  `--disable-effects`) `disable` says so — "effective" or "noop" — for
  every key that reads `disable` in some part of the day,
  registered `_` keys aside.

The document must name its shape: a `schema` other than
`SERVED_VALUES_SCHEMA` is refused. One of `SERVED_VALUES_OLDER_SCHEMAS`, or
none at all, names a da-guard older than this tool (ADR-204); any other may
be a newer one and is not called older. Every da-guard that writes
`SERVED_VALUES_SCHEMA` writes every field above, so a document of that
schema missing one, or carrying one of another shape, is broken output —
never read as an older binary's.

Whether /metrics serves at all follows Gather over the same collectors
production /metrics serves. A tree whose output would carry any string that
is not valid UTF-8 is refused (JSON cannot carry it), even where the exporter
only drops that row and /metrics still serves.

`load_effective(conf_d, binary=None)` returns `{tenant_id: TenantEffective}`,
one entry per tenant of the tree, each field tenant-api's /effective answer
for that tenant (`effective_config`, `merged_hash`, `source_file`,
`source_hash`, `defaults_chain`, `platform_overlay`, `profile_overlay`,
`warnings`) plus:

* `profile` — the profile the tenant is bound to, None for none.
* `key_sources` — per top-level key of `effective_config`, a `KeySource`:
  `layer` (`defaults` / `platform` / `profile` / `tenant`), `file` (relative
  to `conf_d`) and `level` (the index in `defaults_chain`, 0 = root; None
  outside the defaults layer). A mapping merged across layers names the
  highest layer that wrote any part of it. A key whose layer is `tenant` is
  one the tenant's own file writes (`file` is then `source_file`): the
  readers that act on a tenant's file (threshold-govern, #2116) act on
  those keys only, in the spelling `effective_config` keys them by, which
  is the one written.
* `not_served` — per key /metrics does not serve as written, a
  `NotServedKey`: `reason` (da-guard effective's `not_served` reasons, e.g.
  `value_unparsed`, `window_invalid`) and `file` (relative to `conf_d`; ""
  when no single file applies). Mostly keys of `effective_config` whose
  shown value is not served; a few entries name a key `effective_config`
  does not hold — a `_` key a subdirectory `_defaults.yaml` writes, a
  losing spelling (`spelling_duplicate`), and a key the tenant's profile
  may not fill in (`profile_not_filled`, keyed by the canonical name). Empty
  when /metrics serves every value as written. A da-guard whose effective document lacks the
  field is named as older than this tool (#2065). Which of them da-guard's
  `value_not_served` refuses is da-guard's to say (its check's findings,
  `load_guard_report`, #3387), not re-derived here.
* `dead_entries` (#3502) — per threshold key of `effective_config` written
  as a schedule, the entries of it /metrics serves at no minute of the UTC
  day, a tuple of `DeadEntry(entry, window, value, reason)` (`reason` one of
  `DEAD_ENTRY_REASONS`): a window the windows before it cover, or a
  `default` the windows cover. The key itself is served, so it is not in
  `not_served`. `{}` when none. A da-guard whose effective document lacks
  the field is named as older than this tool.

`effective_config` is the JSON as /effective sends it: a YAML `.inf` / `.nan`
arrives as the text `"Infinity"` / `"-Infinity"` / `"NaN"`.

`load_effective_tree(conf_d, binary=None)` returns an `EffectiveTree`:
`tenants` is `load_effective`'s answer, `skipped` the files the walk takes no
tenant from — the same `SkippedFile` list, in the same words, as
`load_served_tree`'s (da-guard effective's `skipped`, #2115 R3), for a
caller that needs only /effective and so does not run served-values at all.

`run_effective(conf_d, overlay=None, binary=None)` returns an `EffectiveRun`
(#2906, describe-tenant's whole read of a tree): `load_effective_tree`'s
tenants and skipped files, plus what the exporter's load drops —
`parse_failed`, `unreadable` — and `stderr_lines`, returned rather than
raised (exit 3 still writes every tenant it resolved). `overlay`, a
`(rel_path, file)` pair, runs `da-guard effective --overlay rel_path=file`:
the tree read as if `rel_path` (relative to `conf_d`) held `file`'s bytes.
A refused overlay is exit 2, `EffectiveError`, as any tree effective
rejects (a tenant declared twice among them).

`load_key_refs(conf_d, metrics, binary=None)` returns a `KeyRefsTree`
(#1822): for each metric key asked about, every key of the tree whose
platform key the exporter judges it to be (`da-guard key-refs`: the check
ValidateTenantKeys runs — a retired alias spelling, the `_critical` tier,
a dimensional key in any label spelling), each a `KeyRef(file, section,
owner, key, nested)` with `key` as written and `nested` marking a
`_`-prefixed file below the root; beside them the load's `parse_failed`
and `unreadable`, `unscanned` (files whose keys da-guard could not list,
as `SkippedFile`s) and `stderr_lines`. Unlike the two loaders it does NOT
raise `ParseFailedError`: a file the exporter drops is an answer its caller
reads (`parse_failed` / `unreadable`), not a reason to stop. It raises
`DaGuardNotFoundError` and `KeyRefsError` (a `DaGuardError`) as the loaders
raise theirs.

`load_custom_alert_pack(conf_d, binary=None)` returns a `CustomAlertPack`
(#3229): the custom-alert rule pack (ADR-105) `da-guard
compile-custom-alerts` compiles from the entries the exporter serves or has
switched off — `groups` as the pack's `groups:` list, `shapes`, the entries
it does not serve (`not_compiled`, each a `NotCompiledEntry`), the tenants
whose `_custom_alerts` is no list (`block_errors`), the non-active
recipes in use (`lifecycle`), and the load's `skipped`, `parse_failed`,
`unreadable` and `stderr_lines`. Like `load_key_refs` a file the load drops
is an answer, not `ParseFailedError`. A tree whose /metrics cannot be
gathered is `CustomAlertPackError` (exit 2), as a tree the load rejects.

`binary` is the da-guard path; without it, `$DA_GUARD_BINARY`, then
`da-guard` on `$PATH` (the resolution `da-tools guard` uses).

Raises (both loaders):

* `ParseFailedError` (a `YamlFileError`, `_lib_io`) — the exporter's load
  skips a file that does not decode (`parse_failed`) or a path it cannot
  stat or read (`unreadable`: a dangling symlink, a file it may not read, a
  sub-directory it may not list; a symlink to a directory is not one), both
  loaders (`load_effective` since #2588: an unreadable tenant file would
  drop its tenants, an unreadable `_defaults.yaml` the values every tenant
  inherits from it); `path` names the first, the one-line message names all
  (an unreadable one with its reason, `stat_error` / `read_error` /
  `walk_error` / `special_file`), `unreadable` lists the unreadable ones, `stderr_lines`
  carries da-guard's stderr whole (the exporter's reasons among it).
  A tree from which the load keeps no file at all because every config
  file is unreadable (or its only entries are sub-directories it cannot
  list) raises `ParseFailedError` from both loaders too (#2627; before,
  `da-guard served-values` refused it with exit 2, "no .yaml files
  found"), and so does a `conf_d` that cannot be read itself, named in
  `unreadable` as `.` (`walk_error` when it cannot be listed, `stat_error`
  when it cannot be stat'ed) (#2627; before, exit 2 from all three
  subcommands). A tree with no config file at all, or a `conf_d`
  that does not exist, is still exit 2: `ServedValuesError` /
  `EffectiveError`.
* `DaGuardNotFoundError` — no da-guard binary; the message says how to get one.
* `ServedValuesError` / `EffectiveError` (both `DaGuardError`) — da-guard
  failed, or its output is not the JSON it should be (for `effective`, a
  `schema` other than `da-guard.effective/v1` included); carries the exit
  code and stderr. `binary_fault` says whether the binary failed rather
  than the tree (#2725): it could not be run, exited with a code the
  subcommand never uses, wrote output that is not its JSON (`broken`), or
  is older than this tool (`stale`) — a missing field, or exit 2 from a
  da-guard that does not accept the subcommand and flags, which the same
  argv plus `-h` asks it (no file is written, its stderr is not read).
  Exit 2 from a da-guard that accepts them is the tree's (no config file,
  a tree the exporter's load rejects). ⚠️ Known limitation: a timeout, a
  da-guard killed by a signal (negative exit code) and a Go panic (exit 2,
  `-h` still 0) are not classified as the binary's fault.

#2115: https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115
#2564: https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2564
"""
from __future__ import annotations

import functools
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple, TextIO, TypeVar

from _lib_io import YamlFileError, safe_label  # noqa: E402
from _lib_label import child_line, child_lines, child_text  # noqa: E402  (#4774)
from _lib_validation import ShapeError as _ShapeError, error_text, shown_key, shown_value  # noqa: E402  (#3961: what da-guard echoes from the tree)
from _lib_exitcodes import exit_caller_error  # noqa: E402
from _lib_constants import (  # noqa: E402
    TOP_LEVEL_READ_ELSEWHERE, VALID_RESERVED_KEYS, VALID_RESERVED_PREFIXES,
)
from _lib_godispatch import DA_GUARD  # noqa: E402  (da-guard's resolution)
import _lib_tool_fault  # noqa: E402  (#3862: where "da-guard did not run" is recorded)

__all__ = [
    "DaGuardError",
    "DaGuardNotFoundError",
    "EffectiveError",
    "GuardFinding",
    "GuardReport",
    "GuardReportError",
    "KeySchedule",
    "KeySource",
    "NotServedKey",
    "DeadEntry",
    "NOT_SERVED_REASONS",
    "DEAD_ENTRY_REASONS",
    "ScheduleSegment",
    "Series",
    "ServedFacts",
    "ServedSchedules",
    "ServedTree",
    "ServedValuesError",
    "SkippedFile",
    "TenantEffective",
    "TenantFacts",
    "TenantValues",
    "UngatheredPart",
    "UnreadableFile",
    "YamlFileError",
    "EffectiveTree",
    "KeyRef",
    "KeyRefsError",
    "KeyRefsTree",
    "CustomAlertPack",
    "CustomAlertPackError",
    "LifecycleUse",
    "NotCompiledEntry",
    "DA_GUARD_PREFIX",
    "MISSING_BINARY_MESSAGE",
    "ParseFailedError",
    "exit_on_served_values_error",
    "is_tenant_reserved_key",
    "key_spellings",
    "load_effective",
    "load_effective_tree",
    "load_guard_report",
    "load_custom_alert_pack",
    "load_key_refs",
    "SeverityDedupProblem",
    "SeverityDedupSchedule",
    "load_served_facts",
    "load_served_schedules",
    "load_served_tree",
    "load_served_values",
    "whole_served_facts",
    "print_load_error",
    "print_load_warnings",
    "written_config",
]

SUBCOMMAND = "served-values"
# The `schema` value load_served_tree reads; any other is refused (ADR-204).
SERVED_VALUES_SCHEMA = "da-guard.served-values/v9"
#: Earlier versions of the document: a da-guard writing one is older than
#: this tool (v1: `key_checks` as sentences that quoted the key — #3703;
#: v2: no `ungathered` beside the schedules — #3991; v3: no
#: `unserved_thresholds` beside a --schedules-only tenant's schedules — #4073;
#: v4: no `routing` among a --config-facts tenant's fields — #4109; v5: the
#: declared exporter kinds as `_metadata.db_type`, no `_expected_exporters` —
#: #4097; v6: no `severity_dedup` among a --config-facts tenant's fields, no
#: `severity_dedup_problems` / `severity_dedup_schedules` — #4535; v7: no
#: `namespaces` among a --config-facts tenant's fields — #5327; v8: no
#: `next_expiry` in a --schedules-only document — #3802).
SERVED_VALUES_OLDER_SCHEMAS = ("da-guard.served-values/v1", "da-guard.served-values/v2",
                               "da-guard.served-values/v3", "da-guard.served-values/v4",
                               "da-guard.served-values/v5", "da-guard.served-values/v6",
                               "da-guard.served-values/v7", "da-guard.served-values/v8")
#: The fields of every --config-facts tenant (#3918), and those it may lack:
#: `custom_alerts_error` only beside a block that does not decode, `routing`
#: when the resolver accepts no `_routing` (#4109).
_FACTS_FIELDS = frozenset({"custom_alerts", "custom_alerts_finding", "metadata",
                           "expected_exporters", "severity_dedup", "namespaces"})
_FACTS_OPTIONAL = frozenset({"custom_alerts_error", "routing"})
EFFECTIVE_SUBCOMMAND = "effective"
# The `schema` value load_effective reads; any other is refused.
EFFECTIVE_SCHEMA = "da-guard.effective/v1"
KEY_REFS_SUBCOMMAND = "key-refs"
# The `schema` value load_key_refs reads; any other is refused.
KEY_REFS_SCHEMA = "da-guard.key-refs/v1"
CUSTOM_ALERT_PACK_SUBCOMMAND = "compile-custom-alerts"
# The `schema` value load_custom_alert_pack reads; any other is refused.
CUSTOM_ALERT_PACK_SCHEMA = "da-guard.compile-custom-alerts/v3"
#: v1 judged a block whole and read past fields it did not know; v2 had no
#: `rules_yaml`.
CUSTOM_ALERT_PACK_OLDER_SCHEMAS = ("da-guard.compile-custom-alerts/v1", "da-guard.compile-custom-alerts/v2")
_SEVERITY_DEDUP_MODES = frozenset({"enable", "disable"})
_SEVERITY_DEDUP_LAYERS = frozenset({"tenant", "platform_tenants", "profile"})
_SEVERITY_DEDUP_SECTIONS = frozenset({"tenants", "profiles"})
_KEY_REF_SECTIONS = frozenset({"defaults", "optional_overrides", "tenants", "profiles"})
# "builtin" (#3832): the platform's default-armed value, compiled into the
# readers below the root `defaults:` — no file, no level.
_KEY_LAYERS = frozenset({"builtin", "defaults", "platform", "profile", "tenant"})
# Seconds: generous for a large tree, and a hang still ends.
DEFAULT_TIMEOUT = 600

_EXIT_OK = 0
_EXIT_CALLER_ERR = 2  # da-guard's own: caller error, e.g. a flag it does not know
_EXIT_PARSE_FAILED = 3


class Series(NamedTuple):
    """One /metrics series a threshold key is served as (#2750)."""
    name: str                          # the family name, as the Gather returns it
    labels: dict[str, str]             # the series' full label set
    metric_key: str                    # the key the resolver parsed component/metric from
    legacy_twin: bool                  # the #1231 twin: the row again under the retired identity
    dimensions: dict[str, str]         # `{db="a"}` -> {"db": "a"}; {} for none
    dimensions_regex: dict[str, str]   # `{ts=~"SYS.*"}` -> {"ts": "SYS.*"}; {} for none


class ScheduleSegment(NamedTuple):
    start: str              # "HH:MM", UTC
    end: str                # "HH:MM", UTC; the day's last segment ends "24:00"
    value: float | None     # None: no /metrics row for the key in [start, end)
    severity: str | None    # None exactly when value is None
    error: str | None = None  # da-guard's text when /metrics cannot be gathered in [start, end)
    series: tuple[Series, ...] | None = None  # None exactly when value is None
    # #3140, only when value is None: why there is no row — one of
    # SEGMENT_REASONS ("disabled", "value_non_finite", "value_unparsed",
    # "base_disabled"), or
    # None when there is nothing to serve.
    reason: str | None = None


class KeySchedule(NamedTuple):
    segments: list[ScheduleSegment]
    expires: str | None     # the time-box as written, when the exporter honours one
    expired: bool | None    # the exporter's verdict at `at`; None without a time-box

    def as_json(self) -> "list[dict[str, Any]]":
        """The day as a tool hands it on (#4025, #4027): da-guard's segments
        as served-values writes them, `series` left out — `{from, to, value,
        severity}` where the key has a row, `{from, to, value: null,
        reason}` where it has none (`reason` only when da-guard gives one),
        `{from, to, error}` where /metrics cannot be gathered. One segment
        `00:00`-`24:00` when the value does not change over the day."""
        out = []
        for seg in self.segments:
            doc: dict[str, Any] = {"from": seg.start, "to": seg.end}
            if seg.error is not None:
                doc["error"] = seg.error
            elif seg.value is not None:
                doc["value"] = seg.value
                doc["severity"] = seg.severity
            else:
                doc["value"] = None
                if seg.reason is not None:
                    doc["reason"] = seg.reason
            out.append(doc)
        return out


class TimeBox(NamedTuple):
    target: str    # the silenced severity for `_silent_mode`; "" for `_state_maintenance`
    expires: str   # RFC3339, as the exporter parsed it
    expired: bool  # the exporter's verdict at `at`


class TenantValues(NamedTuple):
    tenant_id: str
    values: dict[str, Any]
    severities: dict[str, str]
    unserved: dict[str, Any]
    dropped: dict[str, list[str]]
    schedules: dict[str, KeySchedule] | None  # None unless asked for (schedules=True)
    series: dict[str, tuple[Series, ...]]     # threshold key -> its /metrics series (#2750)
    state_filters: dict[str, str]             # filter on at `at` -> its user_state_filter severity
    time_boxes: dict[str, tuple[TimeBox, ...]]  # `_silent_mode` / `_state_maintenance` -> its time-boxes
    # `_routing` as the exporter module's routing resolver reads it (the
    # collector does not read it, so it is not in `values`); None when the
    # resolver accepts none for the tenant.
    routing: dict[str, Any] | None = None
    # ADR-205 §5: every key of the tenant's merged config and of
    # `unserved` -> whether the exporter reads it, and why not.
    keys: dict[str, "ServedKey"] = {}
    # The custom-alert rows the tenant's `_custom_alerts` asks /metrics to
    # serve, counted before the per-tenant metric limit truncates them
    # (#3042: what the per-tenant cap is judged on; `values["_custom_alerts"]`
    # is what survives the truncation). `load_served_tree` always sets it
    # (#3961: a document without the field is broken output); the default
    # is only for a `TenantValues` built by hand.
    custom_alert_rows: int = 0
    # Every element of the tenant's `_custom_alerts`, in declaration order, as
    # the exporter's resolver judges it (#3042; what the custom-alert compiler
    # builds its rules from); () when it has none or the block does not
    # decode (`custom_alerts_error`). Always set, as `custom_alert_rows`.
    custom_alerts: "tuple[CustomAlertEntry, ...]" = ()
    # Why the tenant's `_custom_alerts` does not decode (no entry, nothing
    # served); None when it does.
    custom_alerts_error: str | None = None
    # #3235: the kind of the error da-guard reports for a block that does
    # not decode (Go's `guard.CustomAlertBlockFindingKind`); None when it
    # decodes. Go's verdict — a reader lists it.
    custom_alerts_finding: str | None = None
    # ADR-205 §11: the exporter's own checks on the tenant's keys that a CI
    # reader prints and no longer judges itself (#3703: records, `KeyCheck`).
    # `load_served_tree` always sets it — a document without the field is
    # broken output; None only on a `TenantValues` built by hand.
    key_checks: "tuple[KeyCheck, ...] | None" = None


#: The kinds of a key check — Go's `config.KeyCheckKinds`
#: (pkg/config/key_check.go): a dimensional key's `version` label
#: (ADR-102 §1) and a key in a retired spelling (#1231). A closed set: a kind
#: outside it is output this reader cannot read.
#: tests/shared/test_key_check_kinds_parity.py reads the Go constants and
#: holds both sets to them.
KEY_CHECK_KINDS = frozenset({
    "version_label_regex", "version_label_empty", "version_label_default", "version_label_charset",
    "renamed_shadowed", "renamed_critical_dimensional", "renamed", "renamed_over_refused",
})
#: The kinds about a retired spelling (Go's `KeyCheckKind.IsRenamed`): an
#: advisory; the others are about a `version` label that fails the exporter's check.
KEY_CHECK_RENAMED_KINDS = frozenset({"renamed_shadowed", "renamed_critical_dimensional", "renamed",
                                     "renamed_over_refused"})


class KeyCheck(NamedTuple):
    """One entry of served-values' per-tenant `key_checks` (#3703): one of
    the exporter's checks on a key as written (Go's `config.KeyCheck`).
    `key` (the key as the tenant's config writes it) and `head` (its metric
    name) are the author's text — a message names them through
    `shown_key`; `reason` is Go's constant sentence for the kind, and
    `replacement_head` the alias table's name of the replacing spelling (a
    renamed kind only, else None). A reader prints them and judges nothing."""
    kind: str
    key: str
    head: str
    replacement_head: str | None
    reason: str


_KEY_CHECK_FIELDS = frozenset(KeyCheck._fields)


def _key_checks(e: Any, what: str = "key_checks") -> "tuple[KeyCheck, ...]":
    """A tenant's `key_checks`, checked: a list of records, each with every
    field of `KeyCheck` and no other, `kind` from `KEY_CHECK_KINDS`, and a
    `replacement_head` exactly on a renamed kind. The mapping of sentences a
    da-guard older than #3703 wrote is named by its document's schema
    (served-values v1, key-verdict v3), never here: under this reader's
    schemas it is broken output.

    A record carries the author's key, so a message names a place (an
    index, a field name — da-guard's words, not the author's) and a type
    name, never a value (#3703): it reaches a generator's stderr and
    `--findings-json` through the error that reports it."""
    if not isinstance(e, list):
        raise _ShapeError(f"{what} is a {type(e).__name__}, not a list")
    out = []
    for i, c in enumerate(e):
        w = f"{what}[{i}]"
        if not isinstance(c, dict):
            raise _ShapeError(f"{w} is a {type(c).__name__}, not a record")
        if set(c) != _KEY_CHECK_FIELDS:
            # Counts, never the document's field names (#3961).
            raise _ShapeError(f"{w} lacks {len(_KEY_CHECK_FIELDS - set(c))} of the fields "
                              f"{sorted(_KEY_CHECK_FIELDS)} and has {len(set(c) - _KEY_CHECK_FIELDS)} other(s)")
        for f in ("kind", "key", "head", "reason"):
            if not isinstance(c[f], str):
                raise _ShapeError(f"{w}.{f} is a {type(c[f]).__name__}, not a string")
        kind, repl = c["kind"], c["replacement_head"]
        if kind not in KEY_CHECK_KINDS:
            raise _ShapeError(f"{w}.kind is none of {sorted(KEY_CHECK_KINDS)}")
        if not isinstance(repl, (str, type(None))):
            raise _ShapeError(f"{w}.replacement_head is a {type(repl).__name__}, not a string or null")
        # `kind` is one of KEY_CHECK_KINDS here: Go's word, safe to name.
        if (repl is not None) != (kind in KEY_CHECK_RENAMED_KINDS):
            raise _ShapeError(f"{w}: kind {kind} {'with' if repl is not None else 'without'} a replacement_head")
        out.append(KeyCheck(kind, c["key"], c["head"], repl, c["reason"]))
    return tuple(out)


class CustomAlertEntry(NamedTuple):
    """One element of served-values' per-tenant `custom_alerts` (#3042).
    `spec` is the entry as the exporter's resolver decoded it (string values;
    selectors / selectors_re string maps, group_by strings, min_events an int
    when written as one). `status` is one of `CUSTOM_ALERT_STATUSES`;
    `recipe_id` and `severities` are set for a served or disabled entry,
    `reason` for a rejected or duplicate one. `refused` (#3209) is set only
    on a rejected entry the exporter rejects for its `threshold:` — one of
    `SERVED_KEY_REFUSALS`, as Go wrote it; da-guard reports that entry as
    `value_not_served`. `finding` (#3234, #3235) is the kind of the error
    da-guard reports for the entry (Go's `guard.CustomAlertFindingKind`):
    set on every entry the exporter does not serve except a switched-off
    one, None on a served or disabled entry. It is Go's verdict — a reader
    lists it and judges nothing."""
    index: int
    spec: dict[str, Any]
    status: str
    reason: str | None = None
    recipe_id: str | None = None
    severities: tuple[str, ...] = ()
    refused: str | None = None
    finding: str | None = None


#: The closed set of served-values' `custom_alerts[*].status`.
CUSTOM_ALERT_STATUSES = frozenset({"served", "disabled", "rejected", "duplicate"})


class ServedKey(NamedTuple):
    """One entry of served-values' per-tenant `keys` (ADR-205 §5):
    facts, no verdict. `reason` is None when `exporter` is True, else one of
    `SERVED_KEY_REASONS`; `registered` is None for a key without the `_`
    prefix; `declared` is the registry's other readers of a `_` key, reader
    -> the layers it reads the key in."""
    exporter: bool
    reason: str | None = None
    registered: bool | None = None
    declared: dict[str, tuple[str, ...]] = {}
    hint: str | None = None
    # Only from `disable_effects=True`, for a key that reads `disable` in some
    # part of the day: "effective" | "noop" (ADR-205 §8).
    disable: str | None = None
    # #3140: why the exporter's row resolver refused the key's value at
    # `at` — one of `SERVED_KEY_REFUSALS` ("non_finite", "unparsed") — both
    # when it then served the platform default (`exporter` True) and when it
    # served no row (`reason` "value_non_finite" / "value_unparsed", or
    # "root_default_refused": the refused value is the root default's).
    # None when the value is read (a number, or a disable).
    refused: str | None = None
    # Only from `disable_effects=True` (#3046): for a `<base>_critical` /
    # `<base>{…}` key the tenant's base `disable` switches off in some part
    # of the day, that base; None otherwise.
    switched_off_with: str | None = None
    # #3502: for a threshold key written as a schedule, the entries of it
    # /metrics serves at no minute of the day; () for none.
    dead_entries: "tuple[DeadEntry, ...]" = ()


#: The closed set of served-values' `keys[*].refused` (pkg/config Refused*).
SERVED_KEY_REFUSALS = frozenset({"non_finite", "unparsed"})

#: The closed set of a no-row schedule segment's `reason` (#3140; `base_disabled`, #3046).
SEGMENT_REASONS = frozenset({"disabled", "value_non_finite", "value_unparsed", "base_disabled"})

#: The closed set of served-values' `keys[*].disable`.
DISABLE_EFFECTS = frozenset({"effective", "noop"})

#: The closed set of served-values' `keys[*].reason` (cmd/da-guard
#: served_values.go keyReason*).
SERVED_KEY_REASONS = frozenset({
    "disabled", "no_row", "dimension_undeclared", "undeliverable", "shadowed", "not_exporter_key",
    "state_filter_undeclared", "unregistered", "retired",
    "value_non_finite", "value_unparsed", "root_default_refused", "base_disabled",
})

#: The `keys[*].reason` values of a refused value that leaves no row: the
#: ones `refused` comes with when `exporter` is False.
SERVED_KEY_REFUSED_REASONS = frozenset({"value_non_finite", "value_unparsed", "root_default_refused"})


class SkippedFile(NamedTuple):
    file: str    # root-relative slash path, as the exporter's scan keys it
    reason: str  # the load's own words


class ServedTree(NamedTuple):
    tenants: dict[str, TenantValues]
    skipped: list[SkippedFile]
    stderr_lines: list[str]  # every non-empty line of da-guard's stderr, as written
    # With `partial=True` only: the files the load skips (they do not decode)
    # and cannot read; their tenants are absent from `tenants`.
    parse_failed: "tuple[str, ...] | list[str]" = ()
    unreadable: "tuple[UnreadableFile, ...] | list[UnreadableFile]" = ()
    # With `tenants` only (the subset mode): the requested tenants the tree
    # has no tenant for; `tenants` then holds the others.
    absent: "tuple[str, ...]" = ()
    # #3250: the root `defaults:` thresholds whose value the exporter refuses
    # (served-values' `root_defaults_refused`), sorted by key: the tree's
    # verdict, for every tenant that does not write the key. None when the
    # exporter dropped the root carrier itself (no verdict).
    root_defaults_refused: "tuple[RootDefaultRefused, ...] | None" = ()


class UngatheredPart(NamedTuple):
    """One part of the UTC day in which the exporter's /metrics cannot be
    gathered at all (#3991): its scrape fails as a whole, so no tenant is
    served anything in [start, end)."""
    start: str  # "HH:MM", UTC
    end: str    # "HH:MM", UTC; at most "24:00"
    error: str  # da-guard's text: the Gather's failure


def ungathered_refusal(parts: "tuple[UngatheredPart, ...]") -> "str | None":
    """Why a reader of the whole day can judge nothing (#4025, #4027): the
    parts of the day /metrics cannot be gathered in, named with da-guard's
    text — None when there is none. In such a part no key of any tenant is
    served, so what a key is there is not known: a tool that reads the day
    whole refuses (rc 2) rather than judge the rest of the day as the day."""
    if not parts:
        return None
    spans = "; ".join(f"{p.start}-{p.end} UTC ({p.error})" for p in parts)
    return (f"the exporter's /metrics cannot be gathered in part of the day, so nothing "
            f"is judged: {spans}")


#: The fields of every --schedules-only tenant (#3877, #4073).
_DAY_FIELDS = frozenset({"schedules", "unserved_thresholds"})


class ServedSchedules(NamedTuple):
    """`load_served_schedules`' answer (#3877): `ServedTree` with each
    tenant's schedules alone — no field read at an instant exists to be
    misread. `ungathered` (#3991) is every part of the day /metrics cannot
    be gathered in, in order, for the whole tree: a key's segments carry
    such a part only where its tenant serves the key, so a tenant serving
    no key there — or a tree that cannot be gathered all day, every
    tenant's schedules then empty — is known from it alone.
    `unserved_thresholds` (#4073) is each tenant's threshold keys served at
    no minute of the day — written or inherited, keyed and valued as
    `TenantValues.unserved` (an `expires:` judged at `at`) — or None for
    every tenant when `ungathered` is not empty: what would have been served
    in such a part is not known. `next_expiry` is where the
    tree next changes by itself, None when nowhere (`after_each_expiry`); the
    whole tree's, whatever `tenants` was asked for."""
    tenants: dict[str, dict[str, KeySchedule]]
    skipped: list[SkippedFile]
    stderr_lines: list[str]
    ungathered: "tuple[UngatheredPart, ...]"
    parse_failed: "tuple[str, ...] | list[str]" = ()
    unreadable: "tuple[UnreadableFile, ...] | list[UnreadableFile]" = ()
    absent: "tuple[str, ...]" = ()
    unserved_thresholds: "dict[str, dict[str, Any] | None]" = {}
    next_expiry: NextExpiry | None = None


class NextExpiry(NamedTuple):
    """A --schedules-only document's `next_expiry`: the first `expires:` to
    come of a value a tenant gets, and the tenants that get one ending then.
    Every other tenant's schedules hold past it."""
    at: str  # RFC3339, as `at=` takes it
    tenants: "tuple[str, ...]"


#: How many `expires:` a check looks past (`after_each_expiry`), nearest
#: first: each costs a reading of the tree, and a tree may hold any number.
EXPIRY_READINGS = 100


def after_each_expiry(first: Any, load: "Callable[[NextExpiry], Any]") -> "tuple[list[tuple[str, Any]], str | None]":
    """The tree after each `expires:` still to come: `(instant, load(next))`
    in order, *load* reading the tenants that change there and no other; and
    the instant from which nothing was read because `EXPIRY_READINGS` were
    (None: nothing left out). A check that judges only the present passes a
    tree that goes wrong the day a time-box ends, with no file changed and so
    no check run then.

    *first* is the reading at the present; it and what *load* returns carry
    `next_expiry`. ⛔ The instants and the tenants are da-guard's, one reading
    naming the next, never worked out here from the `expires:` a reading
    shows: what a time-box gives way to may be time-boxed itself, and only
    the reading after the first ends shows it."""
    steps: list[tuple[str, Any]] = []
    step = first.next_expiry
    while step is not None:
        if len(steps) == EXPIRY_READINGS:
            return steps, step.at
        reading = load(step)
        steps.append((step.at, reading))
        step = reading.next_expiry
    return steps, None


def expiries_left_out(at: str | None) -> list[str]:
    """The line naming what `after_each_expiry` did not read ([] for None)."""
    return [] if at is None else [
        f"not judged from {at} on: only the first {EXPIRY_READINGS} `expires:` to come are"]


class RootDefaultRefused(NamedTuple):
    key: str      # the threshold key, as the root `defaults:` writes it
    text: str     # its value, as written
    refused: str  # one of `SERVED_KEY_REFUSALS`


class UnreadableFile(NamedTuple):
    file: str    # root-relative slash path (a directory's, for walk_error)
    reason: str  # closed set: "stat_error" | "read_error" | "walk_error" | "special_file"


class ParseFailedError(YamlFileError):
    """The exporter's load skips a file that does not decode (parse_failed)
    or that it cannot stat or read (unreadable).

    `str()` keeps `YamlFileError`'s one-line contract; `stderr_lines` is
    da-guard's stderr, every non-empty line as written, for a caller to show
    below that line; `unreadable` the unreadable files ([] when none);
    `parse_failed` every file da-guard named as not decoding, root-relative
    slash paths as it wrote them ([] when none) — `path` is only the first,
    the list is the whole answer."""

    def __init__(self, path: str, cause: Exception, stderr_lines: list[str],
                 unreadable: list[UnreadableFile] | None = None,
                 parse_failed: list[str] | None = None,
                 document: "dict[str, Any] | None" = None) -> None:
        super().__init__(path, cause)
        self.stderr_lines = stderr_lines
        self.unreadable = list(unreadable or [])
        self.parse_failed = list(parse_failed or [])
        # The JSON da-guard wrote beside the exit 3, for a reader that can
        # use what the load did judge (#3250: effective's root_defaults_*).
        self.document = document
        # load_effective_tree fills these from `document` (None: not judged).
        self.root_defaults_refused: "tuple[RootDefaultRefused, ...] | None" = None
        self.root_defaults_reserved: "tuple[str, ...] | None" = None
        # #3832: effective's builtin_defaults, filled the same way (None: not
        # judged) — a root platform file that cannot be read withholds the
        # built-in layer, and only this document says so.
        self.builtin_defaults: "BuiltinDefaults | None" = None


#: The closed set of a built-in key's `state` in effective's
#: `builtin_defaults` (pkg/config BuiltinState*, #3832). A state outside it
#: is output this reader cannot read.
BUILTIN_STATES = frozenset({"builtin", "overridden", "opted_out", "withheld"})


class BuiltinDefault(NamedTuple):
    """One key of effective's `builtin_defaults` (#3832): `value` the
    platform's, `state` one of BUILTIN_STATES, `root_value` the number the
    tree's `defaults:` gives the key (`overridden` only, else None),
    `tenants` how many tenants /metrics serves the platform's value
    (`builtin` only, else None)."""
    value: float
    state: str
    root_value: float | None
    tenants: int | None = None


#: The closed set of an off key's `state` in effective's
#: `builtin_defaults.off` (pkg/config BuiltinStateOff and the shared states,
#: #4163).
BUILTIN_OFF_STATES = frozenset({"off", "overridden", "opted_out", "withheld"})


class BuiltinOff(NamedTuple):
    """One key of effective's `builtin_defaults.off` (#4163): a key the
    platform ships no value for, which the built-in layer values off.
    `pack` the rule pack that reads it, `state` one of BUILTIN_OFF_STATES,
    `root_value` the tree's number (`overridden` only, else None),
    `configured` how many tenants serve it a threshold or switch it off."""
    pack: str
    state: str
    root_value: float | None
    configured: int


class BuiltinDefaults(NamedTuple):
    """effective's `builtin_defaults` (#3832): the built-in layer the
    da-guard was compiled with — `digest` names it — and, per key, what the
    exporter's build of the tree does with it: `keys` the table of values,
    `off` the off table (#4163; None only where a test builds one by hand)."""
    digest: str
    keys: "dict[str, BuiltinDefault]"
    off: "dict[str, BuiltinOff] | None" = None


class KeySource(NamedTuple):
    layer: str
    file: str
    level: int | None


class NotServedKey(NamedTuple):
    reason: str  # one of NOT_SERVED_REASONS
    file: str


#: The closed set of da-guard effective's `not_served[*].reason`
#: (pkg/config NotServedReasons; TestNotServedReasons_PythonReaderIsThisList
#: pins this set to it). A reason outside it is output this reader cannot
#: read, never read as some other reason (#3502).
NOT_SERVED_REASONS = frozenset({
    "parse_failed", "root_defaults_unwrapped", "value_rejected", "value_unparsed",
    "value_unparsed_dropped", "window_invalid", "undeliverable", "root_null_undeclared",
    "root_default_refused", "root_defaults_reserved", "spelling_duplicate",
    "unregistered", "unconsumed", "profile_not_filled", "base_disabled",
})

#: The closed set of a dead schedule entry's `reason` (pkg/config
#: DeadEntryReasons, pinned the same way; #3502).
DEAD_ENTRY_REASONS = frozenset({"default_covered", "window_covered"})

#: A dead entry that is an override: `overrides[<i>]`, i the 0-based index.
_OVERRIDE_ENTRY = re.compile(r"overrides\[(0|[1-9][0-9]*)\]")


class DeadEntry(NamedTuple):
    """One entry of a threshold value's schedule /metrics serves at no minute
    of the UTC day (#3502): `entry` is "default" or "overrides[<i>]",
    `window` the entry's `window:` as written (None for the default),
    `value` its value as written, `reason` one of DEAD_ENTRY_REASONS."""
    entry: str
    window: str | None
    value: str
    reason: str
    #: Fields da-guard leaves out of the JSON when empty (Go `omitempty`):
    #: a writer of this record leaves them out when None (#4077).
    OMIT_WHEN_NONE = ("window",)


def dead_entries(v: Any, what: str) -> "tuple[DeadEntry, ...]":
    """A `dead_entries` list as da-guard writes it, checked: every field of
    its type, every reason from DEAD_ENTRY_REASONS, a window exactly on a
    window's entry."""
    if not isinstance(v, list):
        raise _ShapeError(f"{what}: not a list: {shown_value(v)}")
    out = []
    for e in v:
        if not isinstance(e, dict):
            raise _ShapeError(f"{what}: not an object: {shown_value(e)}")
        entry, value, reason, window = e["entry"], e["value"], e["reason"], e.get("window")
        if not all(isinstance(x, str) for x in (entry, value, reason)) or (
                window is not None and not isinstance(window, str)):
            raise _ShapeError(f"{what}: not strings: {shown_value(e)}")
        if reason not in DEAD_ENTRY_REASONS:
            raise _ShapeError(f"{what}: reason {shown_value(reason)} is none of {sorted(DEAD_ENTRY_REASONS)}")
        if (entry == "default") != (window is None):
            raise _ShapeError(f"{what}: entry {shown_value(entry)} with window {shown_value(window)}")
        # The entry names the default or an override by its 0-based index,
        # and each has its own reason: the default is covered by the windows,
        # a window by the windows written before it.
        want = "default_covered" if entry == "default" else "window_covered"
        if (entry != "default" and not _OVERRIDE_ENTRY.fullmatch(entry)) or reason != want:
            raise _ShapeError(f"{what}: entry {shown_value(entry)} with reason {shown_value(reason)}")
        out.append(DeadEntry(entry, window, value, reason))
    return tuple(out)


class TenantEffective(NamedTuple):
    tenant_id: str
    effective_config: dict[str, Any]
    key_sources: dict[str, KeySource]
    profile: str | None
    merged_hash: str
    source_file: str
    source_hash: str
    defaults_chain: list[str]
    platform_overlay: list[dict[str, Any]]
    profile_overlay: list[dict[str, Any]]
    warnings: list[str]
    not_served: dict[str, NotServedKey]
    # #3502: per threshold key of effective_config written as a schedule, the
    # entries /metrics serves at no minute of the day; {} when none.
    dead_entries: "dict[str, tuple[DeadEntry, ...]]"


class EffectiveTree(NamedTuple):
    tenants: dict[str, TenantEffective]
    skipped: list[SkippedFile]  # as ServedTree.skipped: files the walk takes no tenant from
    absent: "tuple[str, ...]" = ()  # as ServedTree.absent
    # as ServedTree.root_defaults_refused, from the same build (#3250); None
    # when the resolve stopped on a file it cannot decode (not judged)
    root_defaults_refused: "tuple[RootDefaultRefused, ...] | None" = ()
    # the registered `_` keys of the root `defaults:`, which reach no tenant
    # (da-guard's root_defaults_reserved_key, #3250), sorted; None as above
    root_defaults_reserved: "tuple[str, ...] | None" = ()
    # the built-in table and each key's state in this tree (#3832); None
    # when no build ran (not judged)
    builtin_defaults: "BuiltinDefaults | None" = None
    # every non-empty line of da-guard effective's stderr, as written (the
    # exporter load's own WARN lines; nothing is resolved at an instant, so
    # the time of day changes none of them — #3990), as ServedTree's
    stderr_lines: "tuple[str, ...] | list[str]" = ()


class EffectiveRun(NamedTuple):
    tenants: dict[str, TenantEffective]
    skipped: list[SkippedFile]
    parse_failed: list[str]            # the files the exporter's load skips (do not decode)
    unreadable: list[UnreadableFile]   # the paths the load cannot stat, read or list
    stderr_lines: list[str]            # every non-empty line of da-guard's stderr, as written


class KeyRef(NamedTuple):
    file: str     # root-relative slash path, as the exporter's scan keys it
    section: str  # "defaults" | "optional_overrides" | "tenants" | "profiles"
    owner: str    # tenant id / profile name; "" for defaults and optional_overrides
    key: str      # the key as the file writes it
    nested: bool = False  # a `_`-prefixed file below the root (the flat load does not merge it)


class KeyRefsTree(NamedTuple):
    refs: dict[str, list[KeyRef]]      # every metric asked about -> its references
    parse_failed: list[str]            # the files the exporter's load skips (do not decode)
    unreadable: list[UnreadableFile]   # the paths the load cannot stat, read or list
    unscanned: list[SkippedFile]       # files the load kept whose keys da-guard could not list
    stderr_lines: list[str]            # every non-empty line of da-guard's stderr, as written


def key_refs_under(tree: KeyRefsTree, prefix: str) -> KeyRefsTree:
    """The part of a root's `key-refs` answer under directory *prefix*
    (root-relative, '/'), its paths relative to *prefix* (#2825) — the
    exporter's verdicts left as the ROOT's run gave them. `key-refs` run on a
    directory below the root judges it as a root (a subtree carrier's legal
    value reads as a root default the exporter drops, and the references in
    it go unlisted), as `parse-tree` would (`_lib_parse_tree.subtree_of`)."""
    lead = prefix.rstrip("/") + "/"

    def under(path: str) -> str | None:
        return path[len(lead):] if path.startswith(lead) else None

    return KeyRefsTree(
        {m: [r._replace(file=under(r.file)) for r in refs if under(r.file) is not None]
         for m, refs in tree.refs.items()},
        [under(f) for f in tree.parse_failed if under(f) is not None],
        [u._replace(file=under(u.file)) for u in tree.unreadable if under(u.file) is not None],
        [u._replace(file=under(u.file)) for u in tree.unscanned if under(u.file) is not None],
        tree.stderr_lines)


class SeverityDedupProblem(NamedTuple):
    """A `_severity_dedup` value the exporter does not read (#3621), in the
    file and layer that writes it — Go's LayerValueProblem."""
    file: str     # root-relative slash path
    layer: str    # "tenant" | "platform_tenants" | "profile"
    owner: str    # the tenant id, or for "profile" the profile name
    problem: str  # the exporter's own words: a fixed sentence that quotes no value (#3703)
    value: str    # the value as the file wrote it


class SeverityDedupSchedule(NamedTuple):
    """A `_severity_dedup` written with a time window or expires (#3621):
    the exporter reads its `default` alone (#3269)."""
    file: str     # root-relative slash path
    section: str  # "tenants" | "profiles"
    owner: str    # the tenant id, or the profile name


class NotCompiledEntry(NamedTuple):
    """An entry the exporter does not serve, so no rule (#3229)."""
    tenant: str
    index: int
    name: str
    status: str  # "rejected" | "duplicate"
    reason: str
    # da-guard's recipe contract does not have the entry's recipe or one of its
    # fields; recipe and metric are the entry's then, "" otherwise.
    unsupported: bool = False
    recipe: str = ""
    metric: str = ""


class LifecycleUse(NamedTuple):
    """A recipe whose contract status is not active, and the tenants a
    compiled entry declares it for (ADR-105 §8)."""
    recipe: str
    status: str  # "deprecated" | "eol"
    tenants: tuple[str, ...]


class CustomAlertPack(NamedTuple):
    groups: list[dict[str, Any]]           # the pack's `groups:` list, in pack order
    shapes: int
    not_compiled: list[NotCompiledEntry]
    block_errors: dict[str, str]           # tenant -> why its `_custom_alerts` is no list
    lifecycle: list[LifecycleUse]
    skipped: list[SkippedFile]
    parse_failed: list[str]
    unreadable: list[UnreadableFile]
    stderr_lines: list[str]
    # `groups` as the rule file Prometheus loads, da-guard's text: the only
    # serialisation, comments check_cluster_identity.py reads included.
    rules_yaml: str = ""
    # The da-guard that compiled the pack (`v<da-tools VERSION>`, or `dev`)
    # and config.CustomAlertSemantics: what the serialiser writes into the
    # pack's header (compile_custom_alerts._render).
    compiler_version: str = ""
    semantics: int = 0


class DaGuardNotFoundError(FileNotFoundError):
    """No da-guard binary at the explicit path, `$DA_GUARD_BINARY` or `$PATH`."""


class DaGuardError(RuntimeError):
    """A da-guard subcommand failed. `returncode` and `stderr` are its own.
    `stale` is True when the failure is named as a da-guard older than this
    tool (its output lacks a field this tool reads, or it does not accept
    the subcommand and flags this tool runs) — the binary's fault, not the
    config tree's. `broken` is True when the binary cannot be run or does
    not answer as da-guard does (an exit code the subcommand never uses,
    output that is not its JSON) — the binary's fault too (#2725)."""

    def __init__(self, message: str, returncode: int | None, stderr: str,
                 stale: bool = False, broken: bool = False) -> None:
        self.message = message
        self.returncode = returncode
        self.stderr = stderr
        self.stale = stale
        self.broken = broken
        #: #3862: whether `_lib_tool_fault` has been asked about this error
        #: (recorded, or decided to be the tree's).
        self.fault_judged = False
        #: #3862: the Go runtime ended it for want of memory under this
        #: process's memory limit with exit 2 and its own out-of-memory line
        #: (`_lib_tool_fault.end_reason`); one ended by a signal has a
        #: negative `returncode` instead.
        self.memory_end = False
        detail = stderr.strip()
        super().__init__(f"{message}: {detail}" if detail else message)

    @property
    def binary_fault(self) -> bool:
        """The da-guard binary failed, not the config tree (#2725)."""
        return self.stale or self.broken

    @property
    def stderr_lines(self) -> list[str]:
        """Every non-empty line of `stderr`, as `ServedTree.stderr_lines`
        splits a successful run's (#1822: a caller that goes on after the
        failure passes them on whole)."""
        return child_lines(self.stderr)


class ServedValuesError(DaGuardError):
    """da-guard served-values failed."""


class EffectiveError(DaGuardError):
    """da-guard effective failed."""


class KeyRefsError(DaGuardError):
    """da-guard key-refs failed."""


class CustomAlertPackError(DaGuardError):
    """da-guard compile-custom-alerts failed."""


# Every line of da-guard's stderr a tool passes on is printed behind this, on
# both paths (a successful run, and the lines below an ERROR), so none of it
# ever starts at column 0 — not even text after a "\n" inside a file name.
DA_GUARD_PREFIX = "  da-guard| "


# A line of da-guard's stderr is `child_lines`' (#4774): split on "\n" only.
# NEL, \v, \f and \x1c-\x1e inside one reach `safe_label`, which prints each
# as `?`; U+2028/2029 are not control characters to it and stay inside the
# line, behind `DA_GUARD_PREFIX`.


def _threshold(v: Any) -> float:
    """A threshold value from the JSON as a float: a finite JSON number (an
    int when it has no fraction), nothing else (#4765). The exporter serves
    no NaN / ±Inf row and da-guard writes no text for one, so a string, or
    the bare `NaN` / `Infinity` token Python's json module reads into a
    float, is a document this tool does not read — never a value to compare."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _ShapeError(f"not a threshold value: {shown_value(v)}")
    try:
        f = float(v)
    except OverflowError:  # an int past float range
        raise _ShapeError(f"not a finite threshold value: {shown_value(v)}") from None
    if not math.isfinite(f):
        raise _ShapeError(f"not a finite threshold value: {shown_value(v)}")
    return f


_T = TypeVar("_T")


class _OlderSchema(_ShapeError):
    """A da-guard document whose `schema` is an older version of the one its
    reader reads (`_run_da_guard`'s *older_schemas*)."""


def _fault(subcommand: str, reason: str) -> None:
    """#3862: this da-guard run did not run (see `_lib_tool_fault`)."""
    _lib_tool_fault.record("da-guard", subcommand, reason)


def _judges_its_faults(fn: _F) -> _F:
    """`_run_da_guard`'s errors are marked as judged there (#3862): each
    branch that decided the binary failed recorded it, and one it raised for
    the tree (a parse-tree refusal it passes on as `broken`) must not be
    recorded later by `_records_output_faults`."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DaGuardError as e:
            e.fault_judged = True
            raise
    return run  # type: ignore[return-value]


def _records_output_faults(subcommand: str) -> "Callable[[_F], _F]":
    """A loader that reads `_run_da_guard`'s document further: a `stale`
    or `broken` error it raises itself (a field missing or of the wrong
    shape) is da-guard's output, and is recorded (#3862)."""
    def wrap(fn: _F) -> _F:
        @functools.wraps(fn)
        def load(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except DaGuardError as e:
                if e.binary_fault and not e.fault_judged:
                    _fault(subcommand, "stale" if e.stale else "bad_output")
                    e.fault_judged = True
                raise
        return load  # type: ignore[return-value]
    return wrap


@_judges_its_faults
def _run_da_guard(
    subcommand: str,
    extra: list[str],
    conf_d: str | Path,
    binary: str | None,
    timeout: float,
    error: type[DaGuardError],
    schema: str | None,
    read: Callable[[dict[str, Any]], _T],
    reads_unreadable: bool = False,
    dropped_ok: bool = False,
    older_schemas: "tuple[str, ...]" = (),
    fields_added_since: "tuple[tuple[str], ...] | None" = None,
) -> tuple[_T, int, str]:
    """Run `da-guard <subcommand> --config-dir <conf_d> <extra>` and return
    (`read(document)`, the exit code, stderr) — the one error contract both
    loaders share. `read` takes from the document what its caller reads
    (`tenants`, and for served-values `skipped`); a field it needs that is
    missing or not of its shape is output that is not the JSON it should be.

    Raises: a missing binary; an exit code other than 0 / 3; output that is
    not the JSON it should be (with `schema` given, a `schema` field of any
    other value included; a missing `skipped` / `unreadable` named as a
    da-guard older than this tool); `ParseFailedError` for a non-empty
    `parse_failed` or — with `reads_unreadable`, which makes `unreadable` a
    field the document must carry — `unreadable`; exit 3 with neither.
    With `dropped_ok` (key-refs, #1822) a non-empty `parse_failed` /
    `unreadable` is returned through `read` instead of raised; exit 3 with
    neither is still output that is not da-guard's. *older_schemas*: earlier
    versions of `schema`, which name the binary as older than this tool.
    *fields_added_since*: the fields whose absence names the binary as older
    (None: `_FIELDS_ADDED_SINCE`; `()` for a document whose every older
    shape its schema names, key-verdict v3)."""
    if fields_added_since is None:
        fields_added_since = _FIELDS_ADDED_SINCE
    dispatcher = DA_GUARD
    exe = dispatcher.resolve_binary(binary)
    if exe is None:
        _fault(subcommand, "not_found")
        raise DaGuardNotFoundError(dispatcher.binary_missing_message(binary).rstrip())

    # ⛔ The run's fail-closed exit (#3206), before this read: the tenants come from a tree
    # Go serves, or from none. served-values carries only exit 3's half of
    # Go's per-path verdict; the whole of it is parse-tree's, read once per
    # tree and run (`reader_for`, the reader every other read of this tree
    # in the run shares), with the da-guard and the limit this run used.
    # A judge (`judging()`) reads such a tree on purpose, and runs no
    # parse-tree for it here; nor does a run whose reader already read it.
    import _lib_parse_cache  # lazy: it imports modules that import this one
    # A parse-tree that cannot answer is this loader's own failure: its error
    # type, so every caller's handler for a failing da-guard applies (rc 2) —
    # never a traceback out of a served-values read.
    # Not a directory: served-values names that itself, as before.
    try:
        if os.path.isdir(conf_d):
            _lib_parse_cache.require_servable(conf_d, binary=exe, timeout=timeout)
    except _lib_parse_cache.ParseTreeError as e:
        # #3862: a parse-tree that did not run was recorded where it ran
        # (`_lib_parse_tree._run_stdout`); one that answered for the tree was not.
        import _lib_parse_tree  # lazy, as above
        text = ' '.join(str(e).split())
        if isinstance(e, _lib_parse_tree.BinaryMissing):
            raise DaGuardNotFoundError(text) from e
        # parse-tree's own words name a da-guard older than this tool.
        stale = "older than this tool" in text
        raise error(f"da-guard parse-tree (the tree's index): {text}", None, "",
                    stale=stale, broken=not stale) from e
    cmd = [exe, subcommand, "--config-dir", str(conf_d), *extra]
    try:
        # Bytes, not text: stderr may carry a file name that is not UTF-8
        # (the exporter's load logs it as is).
        # Under a memory limit, GOTRACEBACK=crash: the Go runtime's own
        # out-of-memory is a signal (below), not exit 2 (ADR-203 §3).
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=timeout,
                              env=_lib_tool_fault.go_program_env())
    except subprocess.TimeoutExpired as e:
        _fault(subcommand, "timed_out")
        raise error(f"da-guard {subcommand} did not finish within {timeout}s", None,
                    child_text(e.stderr)) from e
    except OSError as e:
        # #2725: not executable, not a program this system runs, … — the binary.
        _fault(subcommand, _lib_tool_fault.os_error_reason(e, exe))
        raise error(f"da-guard {subcommand} could not be run ({exe}): {e}", None, "",
                    broken=True) from e

    stderr = child_text(proc.stderr)
    # #3862: a signal, or exit 2 with the Go runtime's own out-of-memory line
    # under the judgement's memory limit (it failed before it read
    # GOTRACEBACK): `_lib_tool_fault.end_reason`, the one judge of the three
    # run functions. Without a limit, exit 2 is read below as always.
    end = _lib_tool_fault.end_reason(proc.returncode, proc.stderr,
                                     _lib_tool_fault.memory_limited())
    if end is not None and proc.returncode >= 0:
        # Its memory, not the tree's answer nor a da-guard older than this
        # tool: never asked of the binary (`_accepts`).
        _fault(subcommand, end)
        exc = error(f"da-guard {subcommand} ran out of memory (exit {proc.returncode}) under "
                    "this process's memory limit (RLIMIT_DATA)", proc.returncode, stderr)
        exc.memory_end = True
        raise exc
    if proc.returncode == _EXIT_CALLER_ERR:
        # Exit 2 is da-guard's caller error AND a tree the exporter's load
        # rejects (no config file, a tenant declared twice, …). Which one is
        # asked of the binary, not of its stderr (#2725): the same argv plus
        # `-h` exits 0 only when it knows the subcommand and every flag.
        if not _accepts(cmd, timeout):
            _fault(subcommand, "stale")
            raise error(
                f"da-guard {subcommand} exited {proc.returncode}, and this da-guard does not accept "
                f"`{subcommand}` with {' '.join(a for a in cmd[2:] if a.startswith('--'))} — it is "
                "older than this tool: upgrade or rebuild it", proc.returncode, stderr, stale=True)
        # #3724: on a tree a declared input named that changed since its
        # judgement, exit 2 is that change — a refusal naming the flag
        # (`refuse_changed` tells it from the tree's own refusal).
        _lib_parse_cache.refuse_changed(
            conf_d, child_line(stderr, keep_end=True) or f"da-guard {subcommand} exited 2")
        raise error(f"da-guard {subcommand} exited {proc.returncode}", proc.returncode, stderr)
    if proc.returncode < 0:
        # Killed by a signal (OOM, a timeout of the CI job, …): not classified,
        # like the timeout above — neither `broken` nor `stale` (#2725 known
        # limitation; such a row is still advised as the tree's). #3862: but
        # it did not run, so it is recorded — the Go runtime's own end under
        # the judgement's memory limit as that write's memory, not a fault.
        _fault(subcommand, end)
        raise error(f"da-guard {subcommand} exited {proc.returncode}", proc.returncode, stderr)
    if proc.returncode not in (_EXIT_OK, _EXIT_PARSE_FAILED):
        _fault(subcommand, "unexpected_exit")
        raise error(f"da-guard {subcommand} exited {proc.returncode}, an exit code it never uses "
                    "(0, 2 or 3): this binary does not run as da-guard does",
                    proc.returncode, stderr, broken=True)
    try:
        doc = json.loads(proc.stdout.decode("utf-8"))
        if schema is not None and doc["schema"] != schema:
            older = doc["schema"] in older_schemas
            raise (_OlderSchema if older else _ShapeError)(
                f"schema {doc['schema']!r}, this reader reads {schema!r}")
        parse_failed = list(doc["parse_failed"])
        got = read(doc)
        unreadable = ([UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]]
                      if reads_unreadable else [])
        # #3965: every walk document names what it read; one without the
        # field is a da-guard older than this tool (`stale` below). Asked
        # last: a document wrong elsewhere is named for that first.
        config_hash = doc["config_hash"]
        if config_hash is not None and not isinstance(config_hash, str):
            raise _ShapeError(f"config_hash is a {type(config_hash).__name__}, not a string")
    except (ValueError, KeyError, TypeError) as e:  # UnicodeDecodeError is a ValueError
        # A field every da-guard of this tool's version writes, or a schema the
        # caller names as an older version of its document, is a da-guard
        # older than this tool — named so, not as broken output (key-verdict's
        # document gained `parse_failed`, a v2 and `blocks` after its first
        # version, #3489, #3016). A schema this reader does not know may be a newer one: not
        # called older.
        stale = (" — this da-guard is older than this tool: upgrade or rebuild it"
                 if isinstance(e, _OlderSchema)
                 or (isinstance(e, KeyError) and (e.args in fields_added_since
                                                  or e.args == ("config_hash",)
                                                  or (e.args == ("schema",) and subcommand == SUBCOMMAND)))
                else "")
        # Not the tree's either way: da-guard writes this JSON whatever the
        # tree holds (#2725).
        _fault(subcommand, "stale" if stale else "bad_output")
        raise error(
            f"da-guard {subcommand} exited {proc.returncode} without the expected JSON ({error_text(e)}){stale}",
            proc.returncode, stderr, stale=bool(stale), broken=not stale) from e

    # #3965: a walk of a judged tree that read another tree is the flag's
    # refusal, whatever the exit code — never an answer from other input. An
    # overlaid run claims no identity (null): it is the caller's draft.
    if "--overlay" not in extra:
        _lib_parse_cache.check_judged(conf_d, config_hash, f"da-guard {subcommand}")
    if (parse_failed or unreadable) and not dropped_ok:
        raise _dropped_error(conf_d, parse_failed, unreadable, child_lines(stderr), doc)
    if proc.returncode != _EXIT_OK and not (parse_failed or unreadable):
        fields = "parse_failed or unreadable" if reads_unreadable else "parse_failed"
        _fault(subcommand, "bad_output")
        raise error(
            f"da-guard {subcommand} exited {proc.returncode} with no file in {fields}",
            proc.returncode, stderr, broken=True)
    return got, proc.returncode, stderr


def _dropped_error(conf_d: str | Path, parse_failed: "list[str]", unreadable: "list[UnreadableFile]",
                   stderr_lines: "list[str]", doc: "dict[str, Any] | None") -> ParseFailedError:
    """The `ParseFailedError` for a document naming files the exporter's
    load drops — `_run_da_guard`'s without `dropped_ok`, and
    `whole_served_facts`' (#4535): one sentence for both."""
    clauses = []
    if parse_failed:
        clauses.append(f"the exporter's load skips {len(parse_failed)} file(s) that do not decode: "
                       f"{', '.join(parse_failed)}")
    if unreadable:
        clauses.append(f"the exporter's load cannot read {len(unreadable)} path(s): "
                       f"{', '.join(f'{u.file} ({u.reason})' for u in unreadable)}")
    first = parse_failed[0] if parse_failed else unreadable[0].file
    return ParseFailedError(str(Path(conf_d) / first), ValueError("; ".join(clauses)),
                            stderr_lines, list(unreadable), [str(f) for f in parse_failed], doc)


# Fields a da-guard document gained after its first version: one missing
# names the binary as older than this tool (#3489, #3016). Not key-verdict's
# nor served-values': their every older shape is named by their schema
# (key-verdict since v3, #3835; served-values since v2, #3703), so they pass
# `fields_added_since=()`.
_FIELDS_ADDED_SINCE = (("skipped",), ("unreadable",), ("parse_failed",),
                       ("dead_entries",),   # #3502: effective's
                       ("compiler_version",), ("semantics",))  # #4276 follow-up: compile-custom-alerts'


def _accepts(cmd: list[str], timeout: float) -> bool:
    """Whether the da-guard in `cmd[0]` knows the subcommand and every flag
    of `cmd`: Go's flag package stops at the first flag it does not know
    (exit 2), and `-h` after all of them is help (exit 0, in every
    da-guard that has the subcommand). A da-guard without the subcommand never parses
    `-h` (it reads the subcommand's name as a stray argument). Nothing is
    written; stderr is not read (#2725)."""
    try:
        proc = subprocess.run([*cmd, "-h"], capture_output=True, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == _EXIT_OK


GENERATED_AT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# strptime alone takes "2019-1-1T0:0:0Z" and a lower-case "z"; Go's RFC3339 does not.
_GENERATED_AT_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def now_at() -> str:
    """The current instant as `served-values --at` takes it (RFC3339, UTC)."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime(GENERATED_AT_FORMAT)


def recorded_at(artifact: object) -> str | None:
    """The `generated` instant a generated JSON artifact recorded, or None.

    A `--check` re-reads served values at this instant rather than now: the
    exporter's answer depends on the time (maintenance expiry, scheduled
    thresholds), and a gate evaluated at "now" would turn red with no file
    changed (#2115 B4). The file is a snapshot as of that instant, so a
    conf.d edit that changes nothing at that instant does not turn it red.

    None (the caller falls back to now) when absent, not exactly
    GENERATED_AT_FORMAT as `served-values --at` parses it, or later than now:
    a `generated` moved into the future would otherwise pick the instant a
    stale file is checked at."""
    from datetime import datetime, timezone
    if not isinstance(artifact, dict):
        return None
    at = artifact.get("generated")
    if not isinstance(at, str) or not _GENERATED_AT_RE.fullmatch(at):
        return None
    try:
        when = datetime.strptime(at, GENERATED_AT_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if when > datetime.now(timezone.utc):
        return None
    return at


def load_served_values(
    conf_d: str | Path,
    at: str | None = None,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    schedules: bool = False,
    disable_effects: bool = False,
) -> dict[str, TenantValues]:
    """`{tenant_id: TenantValues}` for the conf.d tree at `conf_d`, as
    /metrics serves it at `at` (RFC3339; None = now); with `schedules`, each
    tenant's whole day too; with `disable_effects`, what each `disable`
    does (`ServedKey.disable`; the tree is resolved again per switched-off
    key). See the module docstring for the contract and the exceptions."""
    return load_served_tree(conf_d, at=at, binary=binary, timeout=timeout, schedules=schedules,
                            disable_effects=disable_effects).tenants


def requested_tenants(tenants: "Iterable[str] | None") -> "list[str] | None":
    """The requested tenants as da-guard writes them back (sorted,
    deduplicated); None for the whole tree. The caller's mistakes are
    refused, never read as some other request: a bare string (its
    characters would be the tenants), an id that is not a string, an empty
    one, one that is not valid UTF-8 (JSON cannot carry it back), and no
    tenant at all (not the whole tree)."""
    if tenants is None:
        return None
    if isinstance(tenants, (str, bytes)):
        raise TypeError(f"tenants must be an iterable of tenant ids, not one {type(tenants).__name__}")
    requested = list(tenants)
    for t in requested:
        if not isinstance(t, str):
            raise TypeError(f"tenant id '{shown_key(t)}' is not a string")
        try:
            t.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"tenant id '{shown_key(t)}' is not valid UTF-8") from None
    if not requested or "" in requested:
        raise ValueError("tenants must name at least one tenant, and no empty one")
    return sorted(set(requested))


def _subset_args(tenants: "Iterable[str] | None") -> "tuple[list[str], list[str] | None]":
    """`--tenant` per requested tenant, and `requested_tenants`; ([], None)
    for the whole tree."""
    requested = requested_tenants(tenants)
    if requested is None:
        return [], None
    return [a for t in requested for a in ("--tenant", t)], requested


def _next_expiry(raw: Any) -> "NextExpiry | None":
    """`next_expiry` of a --schedules-only document, checked."""
    at, tenants = raw["at"], raw["tenants"]
    if not isinstance(at, str) or not isinstance(tenants, list) or bool(at) != bool(tenants):
        raise _ShapeError("next_expiry is not an instant and the tenants that change at it")
    return NextExpiry(at, tuple(str(t) for t in tenants)) if at else None


def _subset_absent(doc: dict[str, Any], requested: "list[str] | None") -> "tuple[str, ...]":
    """The document's `tenants_absent`, checked: it answers exactly the
    tenants asked for (every one in `tenants` or absent, never both, none
    other), so a tenant not asked for is never read as one not served.
    () for the whole tree, whose document carries neither field."""
    if requested is None:
        if "tenants_requested" in doc or "tenants_absent" in doc:
            raise _ShapeError("a whole-tree document carries tenants_requested / tenants_absent")
        return ()
    got, absent = doc["tenants_requested"], doc["tenants_absent"]
    if not isinstance(absent, list) or got != requested:
        raise _ShapeError(f"tenants_requested {shown_value(got)}, this reader asked for {shown_value(requested)}")
    present = set(doc["tenants"])
    if present & set(absent) or present | set(absent) != set(requested):
        raise _ShapeError(f"tenants {shown_value(sorted(present))} / tenants_absent {shown_value(absent)} "
                         f"do not answer {shown_value(requested)}")
    return tuple(str(t) for t in absent)


@_records_output_faults(SUBCOMMAND)
def load_served_tree(
    conf_d: str | Path,
    at: str | None = None,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    schedules: bool = False,
    disable_effects: bool = False,
    partial: bool = False,
    tenants: "Iterable[str] | None" = None,
) -> ServedTree:
    """`load_served_values`'s tenants plus the files the load serves no
    tenant from. Same arguments and exceptions — except that with `partial`
    a file the load skips or cannot read is no ParseFailedError: the tenants
    of the rest of the tree are returned, and those files are in the tree's
    `parse_failed` / `unreadable`."""
    extra = ["--at", at] if at is not None else []
    if schedules:
        extra.append("--schedules")
    if disable_effects:
        extra.append("--disable-effects")
    subset, requested = _subset_args(tenants)
    extra += subset
    # A da-guard from before --schedules refuses the flag with exit 2; that
    # is named as older than this tool by `_run_da_guard`'s `-h` check, not
    # by a phrase of its stderr (#2725).
    (tenants, skipped, dropped, absent, root_refused), returncode, stderr = _run_da_guard(
        SUBCOMMAND, extra, conf_d, binary, timeout, ServedValuesError, schema=SERVED_VALUES_SCHEMA,
        read=lambda doc: (doc["tenants"],
                          [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["skipped"]],
                          ([str(f) for f in doc["parse_failed"]],
                           [UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]]),
                          _subset_absent(doc, requested), doc["root_defaults_refused"]),
        reads_unreadable=True, dropped_ok=partial,
        older_schemas=SERVED_VALUES_OLDER_SCHEMAS, fields_added_since=())
    _check_tenant_map(tenants, returncode, stderr)
    out: dict[str, TenantValues] = {}
    for tenant_id, tv in tenants.items():
        try:
            severities = dict(tv["severities"])
            values = dict(tv["values"])
            for key in severities:
                values[key] = _threshold(values[key])
            for row in values.get("_custom_alerts") or []:
                row["value"] = _threshold(row["value"])
        except (ValueError, KeyError, TypeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries a value that is not a threshold ({error_text(e)})",
                returncode, stderr, broken=True) from e
        # #3703: every field below is one every da-guard writing this
        # document's schema writes; one missing is broken output, not an
        # older da-guard (that is the schema's to say, `_run_da_guard`).
        try:
            series = {str(k): _series_list(v) for k, v in tv["series"].items()}
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries series that are not of their shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
        try:
            state_filters = _state_filters(tv["state_filters"])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries state_filters that are not of their shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
        try:
            time_boxes = _time_boxes(tv["time_boxes"])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries time_boxes that are not of their shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
        try:
            keys = {str(k): _served_key(e) for k, e in tv["keys"].items()}
            routing = tv.get("routing")
            if routing is not None and not isinstance(routing, dict):
                raise _ShapeError(f"routing is a {type(routing).__name__}")
            alert_rows = tv["custom_alert_rows"]
            if type(alert_rows) is not int or alert_rows < 0:
                raise _ShapeError(f"custom_alert_rows is not a non-negative int ({type(alert_rows).__name__})")
            custom_alerts, custom_alerts_error, custom_alerts_finding = _custom_alerts_fields(tv)
            key_checks = _key_checks(tv["key_checks"])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries keys, routing or custom alerts that are not of their shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
        days: dict[str, KeySchedule] | None = None
        if schedules:
            try:
                days = {k: _key_schedule(s) for k, s in tv["schedules"].items()}
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise ServedValuesError(
                    f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries a schedule that is not of its shape ({error_text(e)})",
                    returncode, stderr, broken=True) from e
        try:
            unserved = dict(tv["unserved"])
            dropped_keys = {k: list(v) for k, v in tv["dropped"].items()}
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries unserved or dropped keys that are not of their shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
        out[tenant_id] = TenantValues(tenant_id, values, severities, unserved,
                                     dropped_keys, days, series,
                                     state_filters, time_boxes, routing, keys, alert_rows,
                                     custom_alerts, custom_alerts_error, custom_alerts_finding,
                                     key_checks)
    return ServedTree(out, skipped, child_lines(stderr), *dropped, absent,
                      _root_defaults_refused(root_refused, returncode, stderr, SUBCOMMAND, ServedValuesError))


def _check_tenant_map(tenants: Any, returncode: int, stderr: str) -> None:
    """served-values' `tenants`, checked before it is read: an object of
    objects. Anything else is not its document (#3862: raised as broken
    output, so `_records_output_faults` records it — never an
    AttributeError a caller takes for a reading it may skip)."""
    if not isinstance(tenants, dict):
        raise ServedValuesError(
            f"da-guard {SUBCOMMAND}: tenants is a {type(tenants).__name__}, not an object",
            returncode, stderr, broken=True)
    for tenant_id, tv in tenants.items():
        if not isinstance(tv, dict):
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' is a {type(tv).__name__}, "
                "not an object", returncode, stderr, broken=True)


@_records_output_faults(SUBCOMMAND)
def load_served_schedules(
    conf_d: str | Path,
    at: str | None = None,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    partial: bool = False,
    tenants: "Iterable[str] | None" = None,
) -> ServedSchedules:
    """Each tenant's whole UTC day as /metrics serves it, and nothing read at
    `at` alone (`da-guard served-values --schedules-only`, #3877): a part of
    the day /metrics cannot be gathered in is a segment whose `error` is set,
    wherever `at` (RFC3339; None = now) falls. Same exceptions as
    `load_served_tree`; a da-guard without `--schedules-only` is named as
    older than this tool. `ungathered` is the document's (#3991): the parts
    of the day no segment may name, since no key is served in them."""
    extra = ["--at", at] if at is not None else []
    extra.append("--schedules-only")
    subset, requested = _subset_args(tenants)
    extra += subset
    (days, skipped, dropped, absent, ungathered, next_expiry), returncode, stderr = _run_da_guard(
        SUBCOMMAND, extra, conf_d, binary, timeout, ServedValuesError, schema=SERVED_VALUES_SCHEMA,
        read=lambda doc: (doc["tenants"],
                          [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["skipped"]],
                          ([str(f) for f in doc["parse_failed"]],
                           [UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]]),
                          _subset_absent(doc, requested),
                          doc["ungathered"], _next_expiry(doc["next_expiry"])),
        reads_unreadable=True, dropped_ok=partial,
        older_schemas=SERVED_VALUES_OLDER_SCHEMAS, fields_added_since=())
    _check_tenant_map(days, returncode, stderr)
    try:
        if not isinstance(ungathered, list):
            raise _ShapeError(f"a {type(ungathered).__name__}, not a list")
        parts = tuple(UngatheredPart(str(p["from"]), str(p["to"]), str(p["error"])) for p in ungathered)
    except (KeyError, TypeError, _ShapeError) as e:
        raise ServedValuesError(
            f"da-guard {SUBCOMMAND}: `ungathered` is not of its shape ({error_text(e)})",
            returncode, stderr, broken=True) from e
    out: dict[str, dict[str, KeySchedule]] = {}
    unserved: dict[str, dict[str, Any] | None] = {}
    for tenant_id, tv in days.items():
        try:
            if set(tv) != _DAY_FIELDS:
                # A document of --schedules instead (a binary that ignores the
                # flag would not exit 0 on it): never read as the day alone.
                missing = sorted(_DAY_FIELDS - set(tv))
                raise _ShapeError(f"not the day alone: {len(set(tv) - _DAY_FIELDS)} other field(s)"
                                  f"{f', and no {missing}' if missing else ''}")
            out[tenant_id] = {str(k): _key_schedule(sch) for k, sch in tv["schedules"].items()}
            day_unserved = tv["unserved_thresholds"]
            if day_unserved is None:
                if not parts:
                    raise _ShapeError("unserved_thresholds is null with nothing in ungathered")
                unserved[tenant_id] = None
            elif parts:
                raise _ShapeError("unserved_thresholds is set although part of the day is ungathered")
            elif not isinstance(day_unserved, dict):
                raise _ShapeError(f"unserved_thresholds is a {type(day_unserved).__name__}, not an object")
            else:
                unserved[tenant_id] = {str(k): v for k, v in day_unserved.items()}
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries a schedule that is not of its shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
    return ServedSchedules(out, skipped, child_lines(stderr), parts, *dropped, absent, unserved, next_expiry)


class TenantFacts(NamedTuple):
    """One tenant of `load_served_facts` (#3918): the fields the exporter
    reads at no instant. `custom_alerts` / `custom_alerts_error` /
    `custom_alerts_finding` as `TenantValues` carries them (a custom alert's
    `status` is the exporter's walk of the entry, not whether /metrics can be
    gathered); `metadata` is `_metadata` as the exporter's resolver reads it,
    as `TenantValues.values["_metadata"]`; `routing` (#4109) the tenant's
    `_routing` as the exporter module's routing resolver reads it, as
    `TenantValues.routing` (None when it accepts none);
    `expected_exporters` (#4097) the entries the tenant declares in
    `_expected_exporters`, as `TenantValues.values["_expected_exporters"]` —
    each as written, an exporter kind or `kind@cluster`: the entries
    `tenant_expected_exporter` is served for, `()` when it declares none or
    the exporter does not read the value. A consumer that asks BY KIND takes
    `expected_exporter_kind` of an entry. `severity_dedup` (#4535) is
    `_severity_dedup` as the exporter's resolver reads it, "enable" or
    "disable", as `TenantValues.values["_severity_dedup"]`. `namespaces`
    (#5327) are the Kubernetes namespaces that are the tenant's (ADR-402), as
    `da_tenant_namespace` is served for them: `()` when the one named like the
    tenant is declared another's."""
    custom_alerts: "tuple[CustomAlertEntry, ...]"
    custom_alerts_error: str | None
    custom_alerts_finding: str | None
    metadata: dict[str, Any]
    routing: "dict[str, Any] | None" = None
    expected_exporters: "tuple[str, ...]" = ()
    severity_dedup: str = "disable"
    namespaces: "tuple[str, ...]" = ()


def expected_exporter_kind(entry: str) -> str:
    """The exporter kind of one `_expected_exporters` entry as written
    (`mariadb@east` → `mariadb`, `redis` → `redis`): the part before `@`, as
    the exporter's own `ExpectedExporterKind` (pkg/config
    expected_exporters.go). What anything that filters, groups or compares BY
    KIND uses; the entry itself is shown and served as written."""
    return entry.partition("@")[0]


def expected_exporter_kinds(entries: "Iterable[str]") -> "list[str]":
    """The kinds *entries* name, each once, in the order first written."""
    return list(dict.fromkeys(expected_exporter_kind(e) for e in entries))


class ServedFacts(NamedTuple):
    """`load_served_facts`' answer (#3918): `ServedTree` with each tenant's
    `TenantFacts` alone, and the tree's `_severity_dedup` values the
    exporter does not read or reads the default of alone (#4535)."""
    tenants: dict[str, TenantFacts]
    skipped: list[SkippedFile]
    stderr_lines: list[str]
    parse_failed: "tuple[str, ...] | list[str]" = ()
    unreadable: "tuple[UnreadableFile, ...] | list[UnreadableFile]" = ()
    severity_dedup_problems: "tuple[SeverityDedupProblem, ...]" = ()
    severity_dedup_schedules: "tuple[SeverityDedupSchedule, ...]" = ()


@_records_output_faults(SUBCOMMAND)
def load_served_facts(
    conf_d: str | Path,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    partial: bool = False,
) -> ServedFacts:
    """Each tenant's fields the exporter reads at no instant (`da-guard
    served-values --config-facts`, #3918): nothing is resolved or gathered,
    so neither the time the run starts at nor a part of the day /metrics
    cannot be gathered in changes the answer — for a reader whose verdict
    must not depend on when it runs. Same exceptions as `load_served_tree`;
    a da-guard without `--config-facts` is named as older than this tool.

    The route generator reads the tree once with it (#4535): each tenant's
    `severity_dedup` and the document's `severity_dedup_problems` /
    `severity_dedup_schedules` are what the retired `da-guard
    severity-dedup` answered (#3621)."""
    def read(doc: dict[str, Any]) -> tuple:
        # The document-level fields are judged after the tenants: another
        # mode's document is named for its tenants first (it lacks these too).
        return (doc["tenants"],
                [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["skipped"]],
                ([str(f) for f in doc["parse_failed"]],
                 [UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]]),
                (doc.get("severity_dedup_problems", _MISSING), doc.get("severity_dedup_schedules", _MISSING)))

    (facts, skipped, dropped, raw_dedup), returncode, stderr = _run_da_guard(
        SUBCOMMAND, ["--config-facts"], conf_d, binary, timeout, ServedValuesError,
        schema=SERVED_VALUES_SCHEMA, read=read,
        reads_unreadable=True, dropped_ok=partial,
        older_schemas=SERVED_VALUES_OLDER_SCHEMAS, fields_added_since=())
    _check_tenant_map(facts, returncode, stderr)
    out: dict[str, TenantFacts] = {}
    for tenant_id, tv in facts.items():
        try:
            if not _FACTS_FIELDS <= set(tv) <= _FACTS_FIELDS | _FACTS_OPTIONAL:
                # Another mode's document (a binary that ignores the flag
                # would not exit 0 on it): never read as these facts.
                raise _ShapeError(f"not a --config-facts tenant: {len(set(tv) - _FACTS_FIELDS - _FACTS_OPTIONAL)} "
                                  f"other field(s), {len(_FACTS_FIELDS - set(tv))} missing")
            custom_alerts, error, finding = _custom_alerts_fields(tv)
            metadata = tv["metadata"]
            if not isinstance(metadata, dict):
                raise _ShapeError(f"metadata is a {type(metadata).__name__}")
            routing = tv.get("routing")
            if "routing" in tv and not isinstance(routing, dict):
                raise _ShapeError(f"routing is a {type(routing).__name__}")
            kinds = tv["expected_exporters"]
            if not (isinstance(kinds, list) and all(isinstance(k, str) for k in kinds)):
                raise _ShapeError("expected_exporters is not a list of strings")
            dedup_mode = tv["severity_dedup"]
            if dedup_mode not in _SEVERITY_DEDUP_MODES:
                raise _ShapeError(f"severity_dedup {shown_value(dedup_mode)} is neither enable nor disable")
            namespaces = tv["namespaces"]
            if not (isinstance(namespaces, list) and all(isinstance(n, str) for n in namespaces)):
                raise _ShapeError("namespaces is not a list of strings")
            out[tenant_id] = TenantFacts(custom_alerts, error, finding, metadata, routing, tuple(kinds),
                                         dedup_mode, tuple(namespaces))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ServedValuesError(
                f"da-guard {SUBCOMMAND}: tenant '{shown_key(tenant_id)}' carries config facts that are not of their shape ({error_text(e)})",
                returncode, stderr, broken=True) from e
    try:
        raw_problems, raw_schedules = raw_dedup
        problems = []
        for p in raw_problems:
            problem = SeverityDedupProblem(p["file"], p["layer"], p["owner"], p["problem"], p["value"])
            if not all(isinstance(v, str) for v in problem) or problem.layer not in _SEVERITY_DEDUP_LAYERS:
                raise _ShapeError(f"problem {shown_value(p)} is not of its shape")
            problems.append(problem)
        schedules = []
        for e in raw_schedules:
            sched = SeverityDedupSchedule(e["file"], e["section"], e["owner"])
            if not all(isinstance(v, str) for v in sched) or sched.section not in _SEVERITY_DEDUP_SECTIONS:
                raise _ShapeError(f"schedule {shown_value(e)} is not of its shape")
            schedules.append(sched)
    except (ValueError, KeyError, TypeError) as e:  # _MISSING is not iterable: a TypeError
        raise ServedValuesError(
            f"da-guard {SUBCOMMAND}: the --config-facts document's severity_dedup_problems / "
            f"severity_dedup_schedules are not of their shape ({error_text(e)})",
            returncode, stderr, broken=True) from e
    return ServedFacts(out, skipped, child_lines(stderr), *dropped, tuple(problems), tuple(schedules))


def whole_served_facts(facts: ServedFacts, conf_d: str | Path) -> ServedFacts:
    """*facts*, read with `partial=True`, as `partial=False` answers: a
    `ParseFailedError` when the exporter's load drops a file (#4535: the
    route generator's one reading of the tree serves a reader that takes a
    partial answer and one that does not)."""
    if facts.parse_failed or facts.unreadable:
        raise _dropped_error(conf_d, list(facts.parse_failed), list(facts.unreadable),
                             list(facts.stderr_lines), None)
    return facts


def _root_defaults_refused(entries: Any, returncode: int, stderr: str, subcommand: str,
                           error: type) -> "tuple[RootDefaultRefused, ...]":
    """served-values' / effective's `root_defaults_refused` (one build, one
    shape), checked; an effective document without it (`_MISSING`) is named
    as older than this tool, with `error` (the subcommand's error class) —
    served-values' schema names its older shapes itself (#3703). Null — effective's when its
    resolve stopped, either's when the exporter dropped the root carrier
    itself — is no verdict: None."""
    if entries is None:
        return None
    if entries is _MISSING:
        raise error(
            f"da-guard {subcommand} exited {returncode} without the expected JSON ('root_defaults_refused') — "
            "this da-guard is older than this tool: upgrade or rebuild it", returncode, stderr, stale=True)
    try:
        out = tuple(RootDefaultRefused(str(e["key"]), str(e["text"]), str(e["refused"])) for e in entries)
        bad = [e.refused for e in out if e.refused not in SERVED_KEY_REFUSALS]
        if bad:
            raise _ShapeError(f"refused {shown_value(bad[0])}")
    except (ValueError, KeyError, TypeError) as e:
        raise error(
            f"da-guard {subcommand}: root_defaults_refused is not of its shape ({error_text(e)})",
            returncode, stderr, broken=True) from e
    return out


def _custom_alerts_fields(tv: dict) -> "tuple[tuple[CustomAlertEntry, ...], str | None, str | None]":
    """A served-values tenant's `custom_alerts`, `custom_alerts_error` and
    `custom_alerts_finding`, checked — one reading for the default mode and
    --config-facts (#3918). Every field but `custom_alerts_error` (written
    only beside a block that does not decode) is required (#3961). Raises
    ShapeError / KeyError on a shape Go does not write."""
    if not isinstance(tv["custom_alerts"], list):
        raise _ShapeError(f"custom_alerts is a {type(tv['custom_alerts']).__name__}, not a list")
    custom_alerts = tuple(_custom_alert_entry(e) for e in tv["custom_alerts"])
    error = tv.get("custom_alerts_error")
    if error is not None and not isinstance(error, str):
        raise _ShapeError(f"custom_alerts_error is a {type(error).__name__}")
    finding = tv["custom_alerts_finding"]
    if finding is not None and (not isinstance(finding, str) or error is None):
        raise _ShapeError(f"custom_alerts_finding {shown_value(finding)} "
                          f"with custom_alerts_error {shown_value(error)}")
    return custom_alerts, error, finding

def _custom_alert_entry(e: Any) -> CustomAlertEntry:
    """One `custom_alerts` entry, checked: a status from the closed set, a
    recipe_id with severities exactly when it is served or disabled, a
    `refused` from the closed set only on a rejected entry, and a `finding`
    only on an entry that is neither served nor disabled."""
    status = e["status"]
    if status not in CUSTOM_ALERT_STATUSES:
        raise _ShapeError(f"custom_alerts status {shown_value(status)}")
    index, spec = e["index"], e["spec"]
    if type(index) is not int or not isinstance(spec, dict):
        raise _ShapeError(f"custom_alerts entry index {shown_value(index)} / spec {type(spec).__name__}")
    rid, sevs = e.get("recipe_id"), tuple(e.get("severities") or ())
    if (status in ("served", "disabled")) != bool(rid and sevs):
        raise _ShapeError(f"custom_alerts entry {index} is {status} with recipe_id {shown_value(rid)}, severities {shown_value(sevs)}")
    refused = e.get("refused")
    if refused is not None and (refused not in SERVED_KEY_REFUSALS or status != "rejected"):
        raise _ShapeError(f"custom_alerts entry {index} is {status} with refused {shown_value(refused)}")
    finding = e["finding"]
    if finding is not None and (not isinstance(finding, str) or status in ("served", "disabled")):
        raise _ShapeError(f"custom_alerts entry {index} is {status} with finding {shown_value(finding)}")
    return CustomAlertEntry(index, dict(spec), status, e.get("reason"), rid, tuple(str(s) for s in sevs),
                            refused, finding)


def _served_key(e: Any) -> ServedKey:
    """One `keys` entry, checked: a reason only when the exporter does not
    read the key, and from the closed set."""
    exporter = e["exporter"]
    if not isinstance(exporter, bool):
        raise _ShapeError(f"exporter is a {type(exporter).__name__}")
    reason = e.get("reason")
    if exporter == (reason is not None) or (reason is not None and reason not in SERVED_KEY_REASONS):
        raise _ShapeError(f"exporter {exporter} with reason {shown_value(reason)}")
    registered = e.get("registered")
    if registered is not None and not isinstance(registered, bool):
        raise _ShapeError(f"registered is a {type(registered).__name__}")
    declared = {str(r): tuple(str(l) for l in layers) for r, layers in (e.get("declared") or {}).items()}
    hint = e.get("hint")
    disable = e.get("disable")
    if disable is not None and disable not in DISABLE_EFFECTS:
        raise _ShapeError(f"disable {shown_value(disable)}")
    refused = e.get("refused")
    if refused is not None and refused not in SERVED_KEY_REFUSALS:
        raise _ShapeError(f"refused {shown_value(refused)}")
    if (reason in SERVED_KEY_REFUSED_REASONS) != (refused is not None and not exporter):
        raise _ShapeError(f"reason {shown_value(reason)} with refused {shown_value(refused)}")
    switched = e.get("switched_off_with")
    if switched is not None and not isinstance(switched, str):
        raise _ShapeError(f"switched_off_with is a {type(switched).__name__}")
    dead = dead_entries(e.get("dead_entries", []), "dead_entries")
    return ServedKey(exporter, reason, registered, declared, None if hint is None else str(hint),
                     disable, refused, switched, dead)


def _time_boxes(m: Any) -> dict[str, tuple[TimeBox, ...]]:
    """A tenant's `time_boxes`, as da-guard wrote it."""
    if not isinstance(m, dict):
        raise _ShapeError(f"not a mapping: {shown_value(m)}")
    out = {}
    for key, boxes in m.items():
        if not isinstance(boxes, list):
            raise _ShapeError(f"{shown_key(key)}: not a list: {shown_value(boxes)}")
        items = []
        for b in boxes:
            expires, expired = b["expires"], b["expired"]
            if not isinstance(expires, str) or not expires or not isinstance(expired, bool):
                raise _ShapeError(f"{shown_key(key)}: not a time-box: {shown_value(b)}")
            items.append(TimeBox(str(b.get("target", "")), expires, expired))
        out[str(key)] = tuple(items)
    return out


def _state_filters(m: Any) -> dict[str, str]:
    """A tenant's `state_filters`, as da-guard wrote it: filter name ->
    {"severity": <non-empty string>}."""
    if not isinstance(m, dict):
        raise _ShapeError(f"not a mapping: {shown_value(m)}")
    out = {}
    for name, sf in m.items():
        sev = sf["severity"]
        if not isinstance(sev, str) or not sev:
            raise _ShapeError(f"{shown_key(name)}: severity is not a non-empty string: {shown_value(sev)}")
        out[str(name)] = sev
    return out


def _str_map(m: Any) -> dict[str, str]:
    if not isinstance(m, dict):
        raise _ShapeError(f"not a mapping: {shown_value(m)}")
    return {str(k): str(v) for k, v in m.items()}


def _series_list(items: Any) -> tuple[Series, ...]:
    """One key's `series`, as da-guard wrote it (a non-empty list)."""
    if not isinstance(items, list) or not items:
        raise _ShapeError(f"series is not a non-empty list: {shown_value(items)}")
    out = []
    for s in items:
        twin = s["legacy_twin"]
        if not isinstance(twin, bool):
            raise _ShapeError(f"legacy_twin is not a boolean: {shown_value(twin)}")
        out.append(Series(str(s["name"]), _str_map(s["labels"]), str(s["metric_key"]), twin,
                          _str_map(s["dimensions"]), _str_map(s["dimensions_regex"])))
    return tuple(out)


def _key_schedule(s: dict[str, Any]) -> KeySchedule:
    """One key's `schedules` entry, as da-guard wrote it; only the value text
    of a non-finite number becomes a float, as in `values`."""
    segments = []
    for seg in s["segments"]:
        if "error" in seg:
            segments.append(ScheduleSegment(str(seg["from"]), str(seg["to"]), None, None,
                                            str(seg["error"])))
            continue
        value = seg["value"]
        reason = seg.get("reason")
        if reason is not None and (value is not None or reason not in SEGMENT_REASONS):
            raise _ShapeError(f"segment reason {shown_value(reason)} with value {shown_value(value)}")
        segments.append(ScheduleSegment(
            str(seg["from"]), str(seg["to"]),
            None if value is None else _threshold(value),
            None if value is None else str(seg["severity"]),
            None,
            None if value is None else _series_list(seg["series"]),
            reason))
    expired = s.get("expired")
    if expired is not None and not isinstance(expired, bool):
        raise _ShapeError(f"expired is not a boolean: {shown_value(expired)}")
    expires = s.get("expires")
    return KeySchedule(segments, None if expires is None else str(expires), expired)


def print_load_warnings(tree: "ServedTree | ServedSchedules | ServedFacts | EffectiveTree | CustomAlertPack",
                        stream: TextIO | None = None) -> None:
    """Every non-empty line da-guard wrote to stderr, each behind
    `DA_GUARD_PREFIX`, then one `WARN: <file>: <reason>` line per file the
    load serves no tenant from, in the load's order (#2115 R3). Every line is
    escaped for the terminal (`safe_label`): the file names in it come from
    the tree."""
    stream = sys.stderr if stream is None else stream
    for line in tree.stderr_lines:
        print(f"{DA_GUARD_PREFIX}{safe_label(line)}", file=stream)
    for s in tree.skipped:
        print(f"WARN: {safe_label(s.file)}: {s.reason}", file=stream)


_F = TypeVar("_F", bound=Callable[..., Any])


def exit_on_served_values_error(fn: _F) -> _F:
    """Decorate a CLI `main` so that da-guard missing or failing exits 2
    (`EXIT_CALLER_ERROR`) with one `ERROR:` line; da-guard's stderr follows,
    every non-empty line escaped and behind `DA_GUARD_PREFIX`.

    `ParseFailedError` gets the line `exit_on_yaml_file_error` prints
    (`ERROR: cannot read <path>: <message>`) with da-guard's stderr below it:
    that decorator prints `str()` only, which is one line by contract, so the
    exporter's reasons would be lost there. Any other `YamlFileError` is left
    to that decorator (or the tool's own handler). `EffectiveError` (a tool
    that also calls `load_effective`) is handled as `ServedValuesError` is.

    A missing binary gets this module's own text, not the dispatcher's: that
    one names `da-tools guard`'s `--da-guard-binary` flag, which the tools
    using this decorator do not have.

    Nothing on stdout, `--json` or not (#3558: no envelope)."""
    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (DaGuardNotFoundError, ParseFailedError, DaGuardError) as exc:
            exit_caller_error(print_load_error(exc), reason="served_values_unavailable")
    return _wrapped  # type: ignore[return-value]


def print_load_error(exc: DaGuardNotFoundError | ParseFailedError | DaGuardError,
                     stream: TextIO | None = None) -> str:
    """The lines `exit_on_served_values_error` prints for `exc`, without the
    exit — for a tool that owes something more on that path: one `ERROR:`
    line, then da-guard's stderr, every non-empty line escaped and behind
    `DA_GUARD_PREFIX`. Returns the `ERROR:` line."""
    stream = sys.stderr if stream is None else stream
    if isinstance(exc, DaGuardNotFoundError):
        head, lines = _missing_binary_message(), []
    elif isinstance(exc, ParseFailedError):
        head, lines = f"cannot read {exc}", exc.stderr_lines
    else:
        head, lines = exc.message, child_lines(exc.stderr)
    # stderr unless the caller collects the lines itself (validate-config
    # puts them in its report row).
    error_line = f"ERROR: {safe_label(head)}"
    print(error_line, file=stream)
    for line in lines:
        print(f"{DA_GUARD_PREFIX}{safe_label(line)}", file=stream)
    return error_line


def _missing_binary_message() -> str:
    """`MISSING_BINARY_MESSAGE`, or — when `$DA_GUARD_BINARY` is set but names
    no file, which stops the resolution there — that path and that fact."""
    env_var = DA_GUARD.env_var
    set_to = os.environ.get(env_var, "").strip()  # as the dispatcher reads it
    if set_to and not os.path.isfile(set_to):
        return (f"da-guard binary not found: ${env_var} is set to '{safe_label(set_to)}', "
                f"and no file exists at that path. Point it at the da-guard binary, or unset "
                f"it to use da-guard on $PATH (the da-tools image ships it as "
                f"/usr/local/bin/da-guard; in a checkout of this repo, `make da-guard-build` "
                f"builds it to .build/da-guard).")
    return MISSING_BINARY_MESSAGE


MISSING_BINARY_MESSAGE = (
    "da-guard binary not found: this tool reads the tenants through da-guard "
    "(`da-guard effective` / `da-guard served-values`). Set $DA_GUARD_BINARY to its path, or put "
    "da-guard on $PATH (the da-tools image ships it as /usr/local/bin/da-guard; "
    "in a checkout of this repo, `make da-guard-build` builds it to .build/da-guard).")


def load_effective(
    conf_d: str | Path,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, TenantEffective]:
    """`{tenant_id: TenantEffective}` for every tenant of the conf.d tree at
    `conf_d`, as tenant-api's /effective resolves it. See the module docstring
    for the contract and the exceptions."""
    return _load_effective(conf_d, binary, timeout, reads_skipped=False).tenants


def load_effective_tree(
    conf_d: str | Path,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    tenants: "Iterable[str] | None" = None,
) -> EffectiveTree:
    """`load_effective`'s tenants plus the files the walk takes no tenant
    from. Same arguments and exceptions; a da-guard without `skipped` in its
    effective document is named as older than this tool (`load_effective`
    does not read the field, so it does not require it). With `tenants`,
    only those are resolved (`--tenant`; `absent` names the ones the tree
    has none for), as `load_served_tree`."""
    return _load_effective(conf_d, binary, timeout, reads_skipped=True, tenants=tenants)


@_records_output_faults(EFFECTIVE_SUBCOMMAND)
def run_effective(
    conf_d: str | Path,
    overlay: "tuple[str, str | Path] | None" = None,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> EffectiveRun:
    """`da-guard effective` over `conf_d` (with `--overlay`, see the module
    docstring), every tenant it resolved and what the load drops, without
    raising `ParseFailedError`. Raises `DaGuardNotFoundError` and
    `EffectiveError` as `load_effective` does."""
    extra = [] if overlay is None else ["--overlay", f"{overlay[0]}={overlay[1]}"]
    (tenants, skipped, parse_failed, unreadable), returncode, stderr = _run_da_guard(
        EFFECTIVE_SUBCOMMAND, extra, conf_d, binary, timeout, EffectiveError, schema=EFFECTIVE_SCHEMA,
        read=lambda doc: (doc["tenants"],
                          [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["skipped"]],
                          [str(f) for f in doc["parse_failed"]],
                          [UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]]),
        reads_unreadable=True, dropped_ok=True)
    return EffectiveRun(_effective_tenants(tenants, returncode, stderr), skipped,
                        parse_failed, unreadable, child_lines(stderr))


@_records_output_faults(EFFECTIVE_SUBCOMMAND)
def _load_effective(conf_d: str | Path, binary: str | None, timeout: float,
                    reads_skipped: bool, tenants: "Iterable[str] | None" = None) -> EffectiveTree:
    subset, requested = _subset_args(tenants)
    try:
        (got, skipped, absent, root_refused, root_reserved, builtin), returncode, stderr = _run_da_guard(
            EFFECTIVE_SUBCOMMAND, subset, conf_d, binary, timeout, EffectiveError, schema=EFFECTIVE_SCHEMA,
            read=lambda doc: (doc["tenants"],
                              [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["skipped"]]
                              if reads_skipped else [],
                              _subset_absent(doc, requested),
                              doc.get("root_defaults_refused", _MISSING) if reads_skipped else [],
                              doc.get("root_defaults_reserved", _MISSING) if reads_skipped else [],
                              doc.get("builtin_defaults", _MISSING) if reads_skipped else None),
            reads_unreadable=True)
    except ParseFailedError as exc:
        # The build's root verdicts stand beside the dropped file (#3250);
        # a reader that cannot use them simply does not read them.
        if reads_skipped and isinstance(exc.document, dict):
            try:
                exc.root_defaults_refused = _root_defaults_refused(
                    exc.document.get("root_defaults_refused", _MISSING), 3, "",
                    EFFECTIVE_SUBCOMMAND, EffectiveError)
                exc.root_defaults_reserved = _root_defaults_reserved(
                    exc.document.get("root_defaults_reserved", _MISSING), 3, "")
            except EffectiveError:
                pass  # left None: not judged
            try:
                exc.builtin_defaults = _builtin_defaults(
                    exc.document.get("builtin_defaults", _MISSING), 3, "")
            except EffectiveError:
                pass  # left None: not judged
        raise
    return EffectiveTree(_effective_tenants(got, returncode, stderr), skipped, absent,
                         _root_defaults_refused(root_refused, returncode, stderr,
                                                EFFECTIVE_SUBCOMMAND, EffectiveError),
                         _root_defaults_reserved(root_reserved, returncode, stderr),
                         _builtin_defaults(builtin, returncode, stderr) if reads_skipped else None,
                         child_lines(stderr))


#: A field a da-guard document does not carry (an older binary), unlike one it
#: carries as null (not judged).
_MISSING = object()


def _root_defaults_reserved(entries: Any, returncode: int, stderr: str) -> "tuple[str, ...] | None":
    """effective's `root_defaults_reserved`, checked: None when da-guard wrote
    null (the resolve stopped: not judged); a da-guard without the field is
    named as older than this tool."""
    if entries is _MISSING:
        raise EffectiveError(
            f"da-guard {EFFECTIVE_SUBCOMMAND} exited {returncode} without the expected JSON "
            "('root_defaults_reserved') — this da-guard is older than this tool: upgrade or rebuild it",
            returncode, stderr, stale=True)
    if entries is None:
        return None
    if not isinstance(entries, list) or not all(isinstance(k, str) for k in entries):
        raise EffectiveError(f"da-guard {EFFECTIVE_SUBCOMMAND}: root_defaults_reserved is not of its shape "
                             f"({shown_value(entries)})", returncode, stderr, broken=True)
    return tuple(entries)


def _builtin_defaults(doc: Any, returncode: int, stderr: str) -> "BuiltinDefaults | None":
    """effective's `builtin_defaults` (#3832), checked: None when da-guard
    wrote null (no build ran: not judged); a da-guard without the field is
    named as older than this tool. The table is not empty; every key carries
    a finite `value` and a state from BUILTIN_STATES, `root_value` (finite)
    exactly on `overridden`, `tenants` (a count) exactly on `builtin`."""
    if doc is _MISSING:
        raise EffectiveError(
            f"da-guard {EFFECTIVE_SUBCOMMAND} exited {returncode} without the expected JSON "
            "('builtin_defaults') — this da-guard is older than this tool: upgrade or rebuild it",
            returncode, stderr, stale=True)
    if doc is None:
        return None
    try:
        digest, keys = doc["digest"], doc["keys"]
        if not isinstance(digest, str) or not digest or not isinstance(keys, dict) or not keys:
            raise _ShapeError(f"digest {shown_value(digest)} with keys {shown_value(keys)}")

        def finite(v: Any, what: str) -> float:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise _ShapeError(f"{what} is not a finite number: {shown_value(v)}")
            return float(v)
        out: dict[str, BuiltinDefault] = {}
        for key, e in keys.items():
            state, root, tenants = e["state"], e.get("root_value"), e.get("tenants")
            if state not in BUILTIN_STATES:
                raise _ShapeError(f"key '{shown_key(key)}': state {shown_value(state)} is none of "
                                  f"{sorted(BUILTIN_STATES)}")
            if (root is None) == (state == "overridden"):
                raise _ShapeError(f"key '{shown_key(key)}': state {shown_value(state)} with "
                                  f"root_value {shown_value(root)}")
            if (tenants is None) == (state == "builtin") or (tenants is not None and (
                    isinstance(tenants, bool) or not isinstance(tenants, int) or tenants < 0)):
                raise _ShapeError(f"key '{shown_key(key)}': state {shown_value(state)} with "
                                  f"tenants {shown_value(tenants)}")
            out[str(key)] = BuiltinDefault(finite(e["value"], f"key '{shown_key(key)}' value"), state,
                                           None if root is None else finite(root, f"key '{shown_key(key)}' root_value"),
                                           tenants)
        if "off" not in doc:
            raise EffectiveError(
                f"da-guard {EFFECTIVE_SUBCOMMAND} exited {returncode} without the expected JSON "
                "('builtin_defaults.off') — this da-guard is older than this tool: upgrade or rebuild it",
                returncode, stderr, stale=True)
        off_doc = doc["off"]
        if not isinstance(off_doc, dict):
            raise _ShapeError(f"off {shown_value(off_doc)}")
        off: dict[str, BuiltinOff] = {}
        for key, e in off_doc.items():
            pack, state, root, configured = e["pack"], e["state"], e.get("root_value"), e["configured"]
            if not isinstance(pack, str) or not pack:
                raise _ShapeError(f"off key '{shown_key(key)}': pack {shown_value(pack)}")
            if state not in BUILTIN_OFF_STATES:
                raise _ShapeError(f"off key '{shown_key(key)}': state {shown_value(state)} is none of "
                                  f"{sorted(BUILTIN_OFF_STATES)}")
            if (root is None) == (state == "overridden"):
                raise _ShapeError(f"off key '{shown_key(key)}': state {shown_value(state)} with "
                                  f"root_value {shown_value(root)}")
            if isinstance(configured, bool) or not isinstance(configured, int) or configured < 0:
                raise _ShapeError(f"off key '{shown_key(key)}': configured {shown_value(configured)}")
            off[str(key)] = BuiltinOff(pack, state,
                                       None if root is None else finite(root, f"off key '{shown_key(key)}' root_value"),
                                       configured)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise EffectiveError(f"da-guard {EFFECTIVE_SUBCOMMAND}: builtin_defaults is not of its shape "
                             f"({error_text(e)})", returncode, stderr, broken=True) from e
    return BuiltinDefaults(digest, out, off)


def _effective_tenants(tenants: Any, returncode: int, stderr: str) -> dict[str, TenantEffective]:
    """The `tenants` of an effective document, each checked for its shape."""
    out: dict[str, TenantEffective] = {}
    try:
        for tenant_id, t in tenants.items():
            if t["tenant_id"] != tenant_id:
                raise _ShapeError(f"entry '{shown_key(tenant_id)}' carries tenant_id '{shown_key(t['tenant_id'])}'")
            sources: dict[str, KeySource] = {}
            for key, ks in t["key_sources"].items():
                layer, level = ks["layer"], ks.get("level")
                if layer not in _KEY_LAYERS:
                    raise _ShapeError(f"tenant '{shown_key(tenant_id)}' key '{shown_key(key)}': unknown layer {shown_value(layer)}")
                if (level is None) == (layer == "defaults"):
                    raise _ShapeError(f"tenant '{shown_key(tenant_id)}' key '{shown_key(key)}': layer {shown_value(layer)} "
                                     f"with level {shown_value(level)}")
                if ("file" in ks) == (layer == "builtin"):
                    raise _ShapeError(f"tenant '{shown_key(tenant_id)}' key '{shown_key(key)}': layer {shown_value(layer)} "
                                     f"with file {shown_value(ks.get('file'))}")
                sources[key] = KeySource(layer, ks.get("file", ""), level)
            effective = dict(t["effective_config"])
            if "not_served" not in t:
                raise EffectiveError(
                    f"da-guard {EFFECTIVE_SUBCOMMAND}: tenant '{shown_key(tenant_id)}' has no `not_served` — "
                    "this da-guard is older than this tool: upgrade or rebuild it",
                    returncode, stderr, stale=True)
            not_served = {}
            for k, v in t["not_served"].items():
                if v["reason"] not in NOT_SERVED_REASONS:
                    # #3502: a reason this reader does not know is not read as
                    # one it does (fail-closed).
                    raise _ShapeError(f"tenant '{shown_key(tenant_id)}' key '{shown_key(k)}': not_served reason {shown_value(v['reason'])} "
                                     f"is none of {sorted(NOT_SERVED_REASONS)}")
                not_served[str(k)] = NotServedKey(str(v["reason"]), str(v.get("file") or ""))
            if "dead_entries" not in t:
                raise EffectiveError(
                    f"da-guard {EFFECTIVE_SUBCOMMAND}: tenant '{shown_key(tenant_id)}' has no `dead_entries` — "
                    "this da-guard is older than this tool: upgrade or rebuild it",
                    returncode, stderr, stale=True)
            dead = {str(k): dead_entries(v, f"tenant '{shown_key(tenant_id)}' dead_entries.{shown_key(k)}")
                    for k, v in t["dead_entries"].items()}
            if set(sources) != set(effective):
                raise _ShapeError(f"tenant '{shown_key(tenant_id)}': key_sources and effective_config differ on "
                                 f"{shown_value(sorted(set(sources) ^ set(effective)))}")
            out[tenant_id] = TenantEffective(
                tenant_id=tenant_id,
                effective_config=effective,
                key_sources=sources,
                profile=t["profile"],
                merged_hash=t["merged_hash"],
                source_file=t["source_file"],
                source_hash=t["source_hash"],
                defaults_chain=list(t["defaults_chain"]),
                platform_overlay=list(t.get("platform_overlay") or []),
                profile_overlay=list(t.get("profile_overlay") or []),
                warnings=list(t.get("warnings") or []),
                not_served=not_served,
                dead_entries=dead,
            )
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise EffectiveError(
            f"da-guard {EFFECTIVE_SUBCOMMAND}: an entry is not the shape this reader reads ({error_text(e)})",
            returncode, stderr, broken=True) from e
    return out


def load_key_refs(
    conf_d: str | Path,
    metrics: list[str],
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> KeyRefsTree:
    """`da-guard key-refs` over the tree at `conf_d` for `metrics` (#1822).
    See the module docstring for the contract and the exceptions."""
    extra: list[str] = []
    for m in metrics:
        extra += ["--metric", m]

    def read(doc: dict[str, Any]) -> KeyRefsTree:
        refs: dict[str, list[KeyRef]] = {}
        for m in metrics:
            got = []
            for r in doc["refs"][m]:
                ref = KeyRef(r["file"], r["section"], r["owner"], r["key"], r["nested"])
                if (not all(isinstance(v, str) for v in ref[:4]) or not isinstance(ref.nested, bool)
                        or ref.section not in _KEY_REF_SECTIONS):
                    raise _ShapeError(f"reference {shown_value(r)} is not of its shape")
                got.append(ref)
            refs[m] = got
        return KeyRefsTree(
            refs, [str(f) for f in doc["parse_failed"]],
            [UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]],
            [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["unscanned"]], [])

    tree, _returncode, stderr = _run_da_guard(
        KEY_REFS_SUBCOMMAND, extra, conf_d, binary, timeout, KeyRefsError, schema=KEY_REFS_SCHEMA,
        read=read, reads_unreadable=True, dropped_ok=True)
    return tree._replace(stderr_lines=child_lines(stderr))


def load_custom_alert_pack(
    conf_d: str | Path,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> CustomAlertPack:
    """`da-guard compile-custom-alerts` over the tree at `conf_d` (#3229).
    See the module docstring for the contract and the exceptions."""

    def read(doc: dict[str, Any]) -> CustomAlertPack:
        groups = doc["groups"]
        shapes = doc["shapes"]
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            raise _ShapeError(f"groups is not a list of groups: {type(groups).__name__}")
        if type(shapes) is not int or shapes < 0:
            raise _ShapeError(f"shapes is {shown_value(shapes)}")
        not_compiled = []
        for e in doc["not_compiled"]:
            nc = NotCompiledEntry(e["tenant"], e["index"], e["name"], e["status"], e["reason"],
                                  e["unsupported"], e["recipe"], e["metric"])
            if (type(nc.index) is not int or type(nc.unsupported) is not bool
                    or not all(isinstance(v, str) for v in (nc.tenant, nc.name, nc.reason, nc.recipe, nc.metric))
                    or nc.status not in ("rejected", "duplicate")):
                raise _ShapeError(f"not_compiled entry {shown_value(e)} is not of its shape")
            not_compiled.append(nc)
        block_errors, lifecycle = doc["block_errors"], doc["lifecycle"]
        if not isinstance(block_errors, dict) or not isinstance(lifecycle, list):
            raise _ShapeError("block_errors / lifecycle is not of its shape")
        uses = []
        for u in lifecycle:
            if not isinstance(u["tenants"], list):
                raise _ShapeError(f"lifecycle entry {shown_value(u)} is not of its shape")
            uses.append(LifecycleUse(str(u["recipe"]), str(u["status"]), tuple(str(t) for t in u["tenants"])))
        block_errors = {str(k): str(v) for k, v in block_errors.items()}
        rules_yaml = doc["rules_yaml"]
        if not isinstance(rules_yaml, str) or not rules_yaml.startswith("groups:"):
            raise _ShapeError(f"rules_yaml is {shown_value(rules_yaml)}")
        compiler_version, semantics = doc["compiler_version"], doc["semantics"]
        if (not isinstance(compiler_version, str) or not compiler_version
                or any(c.isspace() for c in compiler_version)):
            raise _ShapeError(f"compiler_version is {shown_value(compiler_version)}")
        if type(semantics) is not int or semantics < 1:
            raise _ShapeError(f"semantics is {shown_value(semantics)}")
        return CustomAlertPack(
            groups, shapes, not_compiled, block_errors, uses,
            [SkippedFile(str(e["file"]), str(e["reason"])) for e in doc["skipped"]],
            [str(f) for f in doc["parse_failed"]],
            [UnreadableFile(str(e["file"]), str(e["reason"])) for e in doc["unreadable"]], [],
            rules_yaml, compiler_version, semantics)

    pack, _returncode, stderr = _run_da_guard(
        CUSTOM_ALERT_PACK_SUBCOMMAND, [], conf_d, binary, timeout, CustomAlertPackError,
        schema=CUSTOM_ALERT_PACK_SCHEMA, read=read, reads_unreadable=True, dropped_ok=True,
        older_schemas=CUSTOM_ALERT_PACK_OLDER_SCHEMAS)
    return pack._replace(stderr_lines=child_lines(stderr))


def is_tenant_reserved_key(key: str) -> bool:
    """A reserved key a tenant may carry: `VALID_RESERVED_KEYS` or a
    `VALID_RESERVED_PREFIXES` key (generated, as Go's are, from the
    reserved-key registry; ADR-205), minus the platform-level keys another
    reader takes from the top of a defaults file (`TOP_LEVEL_READ_ELSEWHERE`:
    `_routing_defaults`, `_routing_enforced`) that are not themselves tenant
    keys. `_policies` and any other root-only `_` key is not one."""
    if key in VALID_RESERVED_KEYS:
        return True
    return key.startswith(VALID_RESERVED_PREFIXES) and key not in TOP_LEVEL_READ_ELSEWHERE


def key_spellings(keys: "Iterable[str]", binary: str | None = None,
                  timeout: float = DEFAULT_TIMEOUT) -> "_lib_parse_tree.KeySpellings":
    """Every #1231 spelling of each of *keys*, canonical first: one `da-guard
    key-spellings` run (none for no keys). The exporter's rule, asked — no
    Python copy of it (#3556). Raises DaGuardNotFoundError with no binary
    and ServedValuesError for any other failure, so every caller's handler
    for a failing da-guard applies (rc 2)."""
    import _lib_parse_tree  # lazy: it imports modules that import this one
    try:
        return _lib_parse_tree.key_spellings(keys, binary=binary, timeout=timeout)
    except _lib_parse_tree.ParseTreeError as e:
        text = " ".join(str(e).split())
        if isinstance(e, _lib_parse_tree.BinaryMissing):
            raise DaGuardNotFoundError(text) from e
        stale = "older than this tool" in text
        raise ServedValuesError(text, None, "", stale=stale, broken=not stale) from e


_EMPTY_FILL = ("", [], {}, None)


def written_config(effective: TenantEffective, metadata: Any) -> dict[str, Any]:
    """A tenant's config as written plus inherited, for a reader that judges
    what was WRITTEN (#2115 (c), the policy readers): `effective_config`
    (`da-guard effective`) with

    * only the reserved keys a tenant may carry (`is_tenant_reserved_key`):
      a root `_defaults.yaml` without a `defaults:` mapping is merged whole,
      so its `_policies` / `_routing_defaults` would otherwise read as the
      tenant's own;
    * `_metadata` as /metrics inherits it — *metadata*, served-values'
      `_metadata` (`load_served_facts`' `metadata`, which reads nothing at an
      instant, #4025; or a reading's `values["_metadata"]`) — not from
      /effective, which drops `_metadata` at every level: /metrics inherits
      it shallowly (#2115 R4). The fields the exporter fills in empty (`""`,
      `[]`) are not written, and with none left there is no `_metadata`.

    Threshold keys are as written (a retired spelling stays retired)."""
    out: dict[str, Any] = {}
    for key, value in effective.effective_config.items():
        if not key.startswith("_") or (key != "_metadata" and is_tenant_reserved_key(key)):
            out[key] = value
    if isinstance(metadata, dict):
        written = {k: v for k, v in metadata.items()
                   if not any(type(v) is type(e) and v == e for e in _EMPTY_FILL)}
        if written:
            out["_metadata"] = written
    return out


class WholeDay(NamedTuple):
    """`load_whole_day`'s answer (#4073): what a reader of a tenant's whole
    day takes, nothing read at one instant of it. `days` is
    `load_served_schedules`' (its `ungathered` empty, so every tenant's
    `unserved_thresholds` is set); `tenants` is each tenant's
    `written_config`, `_metadata` from `facts` (`load_served_facts`'s,
    #4109: what the exporter reads at no instant)."""
    days: ServedSchedules
    tenants: dict[str, dict[str, Any]]
    facts: "ServedFacts"


@_records_output_faults(SUBCOMMAND)
def load_whole_day(conf_d: str | Path, at: str | None = None) -> WholeDay:
    """The tree at *conf_d* as the readers of the whole day read it (#4025,
    #4073: the OPA bridge, evaluate-policy): `da-guard served-values
    --schedules-only` (*at*: the instant an `expires:` is judged at, None =
    now), `--config-facts` and `da-guard effective`. Prints da-guard's
    stderr and one WARN per file the load serves no tenant from
    (`print_load_warnings`). Raises what the loads raise, and
    `ServedValuesError` when a part of the day cannot be gathered
    (`ungathered_refusal`: in it nothing is known, so the rest of the day is
    not judged as the day) or the three readings disagree on the tenants."""
    days = load_served_schedules(conf_d, at=at)
    print_load_warnings(days)
    refusal = ungathered_refusal(days.ungathered)
    if refusal is not None:
        raise ServedValuesError(f"da-guard {SUBCOMMAND}: {refusal}", None, "")
    facts = load_served_facts(conf_d)
    effective = load_effective(conf_d)
    readings = (set(effective), set(days.tenants), set(facts.tenants))
    if not readings[0] == readings[1] == readings[2]:
        raise ServedValuesError(
            "da-guard served-values and da-guard effective disagree on the tenants of this tree: "
            f"{sorted(set.union(*readings) - set.intersection(*readings))}", None, "")
    return WholeDay(days, {t: written_config(e, facts.tenants[t].metadata)
                           for t, e in sorted(effective.items())}, facts)


# #3387: da-guard's own check (no subcommand, `--format json`) — its findings
# as it judges them, for a reader that takes the severity from Go rather than
# from a Python copy of one finding's predicate (validate-config `guard_errors`).
GUARD_REPORT_SEVERITY_ERROR = "error"
# da-guard's check exit codes (cmd/da-guard/main.go, the stable contract):
# 0 clean; 1 an error finding; 2 caller error, or a tree the load rejects;
# 3 files the exporter's load drops or cannot read (the report still names
# what it judged in the rest); 4 routing / domain policy in the tree, which
# da-guard does not judge (the route generator does). Precedence 3 > 1 > 4 > 0.
_GUARD_EXIT_FINDINGS = 1
_GUARD_EXIT_UNDETERMINED = 4
GUARD_REPORT_EXIT_CODES = frozenset({_EXIT_OK, _GUARD_EXIT_FINDINGS, _EXIT_PARSE_FAILED,
                                     _GUARD_EXIT_UNDETERMINED})


class GuardFinding(NamedTuple):
    severity: str   # "error" | "warn"
    kind: str       # the finding kind (internal/guard/findingkind)
    tenant_id: str  # "" for a finding about no one tenant
    field: str      # "" when the finding names no field; may carry `<file>:`
    message: str


class GuardReport(NamedTuple):
    findings: list[GuardFinding]       # every finding, in da-guard's order
    returncode: int                    # one of GUARD_REPORT_EXIT_CODES
    parse_failed: list[str]            # files the exporter's load drops (exit 3)
    unreadable: list[UnreadableFile]   # paths the load cannot read (exit 3)
    undetermined: int                  # items only the route generator judges (exit 4)
    stderr_lines: list[str]            # every non-empty line of da-guard's stderr, as written


class GuardReportError(DaGuardError):
    """da-guard's check (no subcommand) failed."""


#: A guard report with no config_hash field (a da-guard older than #3965).
_NO_CONFIG_HASH = object()


def _guard_finding(f: Any) -> GuardFinding:
    if not isinstance(f, dict):
        raise _ShapeError(f"a finding that is not an object: {shown_value(f)}")
    sev, kind, msg = f["severity"], f["kind"], f["message"]
    tenant, field = f.get("tenant_id", ""), f.get("field", "")
    if not all(isinstance(v, str) for v in (sev, kind, msg, tenant, field)):
        raise _ShapeError(f"a finding whose fields are not strings: {shown_value(f)}")
    return GuardFinding(sev, kind, tenant, field, msg)


def load_guard_report(
    conf_d: str | Path,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> GuardReport:
    """`da-guard --config-dir <conf_d> --format json` — da-guard's check over
    the whole tree, its `report.findings` as written.

    Exit 0, 1, 3 and 4 are answers: the report is read and returned with the
    exit code; under 3 the files the load drops are in `parse_failed` /
    `unreadable` and the findings cover the rest (a run stopped by a file
    that does not decode has `report: null`: no finding). An answer that
    contradicts its exit code (1 with no error finding, 0 / 4 with one, 3
    naming no file) is output that is not da-guard's.

    Raises `DaGuardNotFoundError` (no binary) and `GuardReportError`, the
    error contract the loaders above share (#2725): exit 2 from a da-guard
    that does not accept these flags (`-h` with the same argv) is `stale`,
    exit 2 otherwise the tree's or the caller's (no config file, a path that
    is not valid UTF-8); an exit code the check never uses, a binary that
    cannot be run, or output that is not its JSON is `broken`; a timeout or a
    signal is not classified."""
    dispatcher = DA_GUARD
    exe = dispatcher.resolve_binary(binary)
    if exe is None:
        raise DaGuardNotFoundError(dispatcher.binary_missing_message(binary).rstrip())
    cmd = [exe, "--config-dir", str(conf_d), "--format", "json"]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise GuardReportError(f"da-guard did not finish within {timeout}s", None,
                               child_text(e.stderr)) from e
    except OSError as e:
        raise GuardReportError(f"da-guard could not be run ({exe}): {e}", None, "", broken=True) from e
    rc = proc.returncode
    stderr = child_text(proc.stderr)
    if rc == _EXIT_CALLER_ERR:
        if not _accepts(cmd, timeout):
            raise GuardReportError(
                f"da-guard exited {rc}, and this da-guard does not accept --config-dir with "
                "--format json — it is older than this tool: upgrade or rebuild it", rc, stderr, stale=True)
        # #3965: on a judged tree, exit 2 is that tree changed (the walks of
        # the run disagreed, or it is refusable now) unless it is as judged.
        import _lib_parse_cache  # lazy, as in _run_da_guard
        _lib_parse_cache.refuse_changed(
            conf_d, child_line(stderr, keep_end=True) or f"da-guard exited {rc}")
        raise GuardReportError(f"da-guard exited {rc}", rc, stderr)
    if rc < 0:
        raise GuardReportError(f"da-guard exited {rc}", rc, stderr)
    if rc not in GUARD_REPORT_EXIT_CODES:
        raise GuardReportError(f"da-guard exited {rc}, an exit code its check never uses "
                               "(0, 1, 2, 3 or 4): this binary does not run as da-guard does",
                               rc, stderr, broken=True)
    try:
        doc = json.loads(proc.stdout.decode("utf-8"))
        report = doc["report"]
        if report is None:
            findings: list[GuardFinding] = []
        elif isinstance(report, dict):
            findings = [_guard_finding(f) for f in (report["findings"] or [])]
        else:
            raise _ShapeError(f"report is {type(report).__name__}")
        parse_failed = [str(f) for f in (doc.get("parse_failed") or [])]
        unreadable = [UnreadableFile(str(e["file"]), str(e["reason"]))
                      for e in (doc.get("unreadable") or [])]
        undetermined = len(doc["undetermined"])
        # #3965: what the check's walk read; its absence is asked after the
        # rest (below), so a document wrong elsewhere is named for that.
        config_hash = doc.get("config_hash", _NO_CONFIG_HASH)
        if config_hash not in (None, _NO_CONFIG_HASH) and not isinstance(config_hash, str):
            raise _ShapeError(f"config_hash is a {type(config_hash).__name__}, not a string")
    except (ValueError, KeyError, TypeError) as e:  # UnicodeDecodeError is a ValueError
        raise GuardReportError(f"da-guard exited {rc} without the expected JSON ({error_text(e)})",
                               rc, stderr, broken=True) from e
    has_error = any(f.severity == GUARD_REPORT_SEVERITY_ERROR for f in findings)
    dropped = bool(parse_failed or unreadable)
    contradiction = (
        "exit 1 with no error finding" if rc == _GUARD_EXIT_FINDINGS and not has_error
        else f"exit {rc} with an error finding" if rc in (_EXIT_OK, _GUARD_EXIT_UNDETERMINED) and has_error
        else "exit 3 with no file in parse_failed or unreadable" if rc == _EXIT_PARSE_FAILED and not dropped
        else f"exit {rc} naming files in parse_failed or unreadable" if rc != _EXIT_PARSE_FAILED and dropped
        else "exit 4 with nothing undetermined" if rc == _GUARD_EXIT_UNDETERMINED and not undetermined
        else None)
    if contradiction:
        raise GuardReportError(f"da-guard answered {contradiction}: this binary does not run as "
                               "da-guard does", rc, stderr, broken=True)
    if config_hash is _NO_CONFIG_HASH:
        raise GuardReportError(f"da-guard exited {rc} without the expected JSON (no config_hash) "
                               "— this da-guard is older than this tool: upgrade or rebuild it",
                               rc, stderr, stale=True)
    import _lib_parse_cache  # lazy, as in _run_da_guard
    _lib_parse_cache.check_judged(conf_d, config_hash, "da-guard")  # #3965
    return GuardReport(findings, rc, parse_failed, unreadable, undetermined, child_lines(stderr))
