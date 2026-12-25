#!/usr/bin/env python3
"""explain_keys.py — `da-tools explain-keys`: per tenant, who reads each key and what it does.

ADR-205 §9: let users check and test their own config. For each
tenant of a conf.d, every key of its config is listed with

* where it comes from: the layer and file of the tenant's effective config;
* who reads it: the exporter (what /metrics serves), and the readers the
  reserved-key registry declares for that layer (route generator,
  custom-alert compiler, Policy-as-Code, annotation), plus Policy-as-Code
  for a key a `_policies` rule names as `target`;
* the verdict (read / unread) with its severity and reason;
* what a `disable` does (effective / noop);
* the value as written (`value`).

Each key's entry is `da-guard key-verdict`'s row as it is, less the tenant
(#4077: `kv.KeyVerdict`, so `hint`, `dead_entries` and `gate_kind` too), and
each finding its finding, every record written as an object.

All of it is the shared verdict (`da-guard key-verdict`, read through
`_lib_key_verdict.judge_tree`), not a reading of this tool's own. It is
judged over each tenant's whole UTC day: `--at` decides only what has
expired (`expires:`), so the same tree gives the same result at any time of
day (#3835). What /metrics serves at one instant is `da-guard served-values
--at`'s; the v1 document's `served` (that instant's value) is gone.

`--assert FILE` compares the result with an expected document of the same
shape and fails (exit 1) on any difference, so a CI can pin what a tenant's
config means — like `amtool config routes test` or `promtool test rules`.
The expected file lists, per tenant it names, every key that tenant has;
each key entry is compared on the fields it gives (leave out `value` to pin
only the verdict). Tenants it does not name are not compared. Nothing
compared depends on the time of day the check runs at, so `--at` is needed
only to pin what has expired; an expected file that still names `served`
(v1) is refused (exit 2), never compared as passing.

The tool reports what it finds; whether a value is what you meant is yours
to check here.

Exit codes (dev-rules §13, `_lib_exitcodes`):
  0  done (and, with --assert, the result matches)
  1  --assert: the result differs from the expected document
  2  caller error: --config-dir missing, no da-guard or da-guard failed, an
     --assert file that cannot be read, or a --tenant the tree does not have

`--json`: stdout is one JSON document (schema ``da-tools.explain-keys/v3``)
on every path that has an answer. A caller error leaves stdout empty, the
cause on stderr (#3617: it was ``status: "caller_error"`` and ``reason``
with ``tenants`` empty). A tree with no root platform file is judged as
any other (#3832: the built-in layer), so v3 has no ``undecidable``. The `--assert` file is refused (exit 2) when an entry has a field this
document does not have or a tenant lists a key twice: either would let it
pass without comparing what it seems to.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
for _p in (_TOOLS, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _lib_key_verdict as kv  # noqa: E402
from _lib_i18n import in_lang  # noqa: E402  (the one text-table lookup)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
import _lib_tenant_values as tv  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, CallerError, Report)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_io import YamlFileError, safe_label  # noqa: E402
import _lib_input  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _lib_parse_tree  # noqa: E402
from _lib_parse_tree import ParseTreeError  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_validation import positive_seconds  # noqa: E402

SCHEMA = "da-tools.explain-keys/v3"  # v3 (#3832): no `undecidable`; v2 (#3835): judged over the whole day, no `served`
DEFAULT_TIMEOUT = tv.DEFAULT_TIMEOUT
#: What this tool writes at the top level; an expected file may carry them
#: (it is often this tool's own output) but only `tenants` is compared.
TOP_FIELDS = frozenset({"schema", "status", "at", "tenants", "findings",
                        "assert_differences"})
#: The per-key fields an expected file may pin: da-guard key-verdict's own
#: row (`kv.KeyVerdict`, #4077), less the tenant (the mapping it sits under)
#: and the key (what an entry is matched by).
FIELDS = tuple(f for f in kv.KeyVerdict._fields if f not in ("tenant", "key"))
#: Fields an expected file of an earlier schema may carry that this one does
#: not write: field → why it is gone. Refused by name, so an old pin is not
#: read as a misspelling.
REMOVED_FIELDS = {"served": "removed in schema v2 (#3835): the verdict is judged over the whole "
                            "day; what /metrics serves at one instant is `da-guard served-values --at`'s"}
#: The same, for the top level: an expected file is often this tool's own
#: output, so an older one carries what this schema no longer writes.
TOP_REMOVED_FIELDS = {"undecidable": "removed in schema v3 (#3832): a tree with no root platform "
                                     "file is judged as any other, so no key is undecidable"}


class ExplainError(Exception):
    """A caller error: exit 2 with this reason."""


def _json_value(v: Any) -> Any:
    """*v* as JSON writes it, the way da-guard does (#4077): a record
    (NamedTuple — a `tv.DeadEntry`, a verdict row, a finding) as an object
    of its fields (less those its `OMIT_WHEN_NONE` names, when None), a
    tuple as a list. `json` alone would write a record as a positional array.
    tests/ops/test_explain_keys pins the result to da-guard's own output."""
    if isinstance(v, tuple) and hasattr(v, "_fields"):
        omit = getattr(v, "OMIT_WHEN_NONE", ())  # Go's `omitempty`
        return {f: _json_value(x) for f, x in zip(v._fields, v) if not (x is None and f in omit)}
    if isinstance(v, (tuple, list)):
        return [_json_value(x) for x in v]
    return v


def _entry(v: kv.KeyVerdict) -> dict[str, Any]:
    """The row da-guard key-verdict writes for *v* (#4077): every field, the
    tenant left out (it is the mapping the row sits under)."""
    row = _json_value(v)
    del row["tenant"]
    return row


def explain(conf_d: Path, tenants: list[str], at: Optional[str], binary: Optional[str],
            timeout: float) -> dict[str, Any]:
    """The explain-keys document. *binary* / *timeout* (the CLI's
    `--da-guard-binary` / `--timeout`) are this run's da-guard for every
    read — the conf.d listing `_lib_confd` takes on its behalf as well as
    the tree and served-values reads (`_lib_parse_tree.use_da_guard`, #3206).

    ⛔ *conf_d* is the one `main` judged (`_lib_parse_cache.declared_trees`,
    #3751): it is read through the run's reader of it (`reader_for`), never
    judged again here."""
    with _lib_parse_tree.use_da_guard(binary, timeout):
        return _explain(conf_d, tenants, at, binary, timeout)


def _explain(conf_d: Path, tenants: list[str], at: Optional[str], binary: Optional[str],
             timeout: float) -> dict[str, Any]:
    # The verdict takes `_policies` from the root `_defaults.yaml` only, as
    # Policy-as-Code does; say which subdirectory ones it does not count.
    # #3206: ONE reader — one parse-tree document — for the note and the verdict.
    reader = _lib_parse_cache.reader_for(conf_d)
    try:
        kv.note_root_only_policies(conf_d, reader)
        verdict = kv.judge_tree(conf_d, at=at, binary=binary, timeout=timeout, reader=reader)
    except (tv.DaGuardNotFoundError, tv.DaGuardError, tv.ParseFailedError) as e:
        raise ExplainError(f"da-guard: {e}") from e
    except ParseTreeError as e:
        # The root `_policies` read (ADR-203 step 4): no usable parse-tree.
        raise ExplainError(f"da-guard parse-tree: {' '.join(str(e).split())}") from e
    except YamlFileError as e:
        raise ExplainError(str(e)) from e
    except ValueError as e:
        problems = getattr(e, "problems", None)  # policy_engine.InvalidPolicyRules
        if problems is None:
            raise
        raise ExplainError("\n".join([str(e), *problems])) from e
    missing = sorted(set(tenants) - set(verdict.keys))
    if missing:
        raise ExplainError(f"no such tenant in {conf_d}: {', '.join(missing)}")
    shown = tenants or sorted(verdict.keys)
    return {
        "schema": SCHEMA,
        "status": "ok",
        "at": at,
        "tenants": {t: [_entry(v) for v in verdict.keys[t]] for t in shown},
        "findings": [_json_value(f) for f in verdict.findings
                     if not tenants or set(f.tenants) & set(tenants)],
    }


#: --assert as a declared input reads it (#3797): a JSON object.
ASSERT_DOCUMENT = _lib_input.Document("json", dict)


def compare(doc: dict[str, Any], expected: Any) -> list[str]:
    """Every difference between `doc` and the expected document, one line each."""
    if not isinstance(expected, dict) or not isinstance(expected.get("tenants"), dict):
        raise ExplainError("--assert: the expected document needs a `tenants` mapping")
    removed_top = sorted(set(expected) & set(TOP_REMOVED_FIELDS))
    if removed_top:
        raise ExplainError(f"--assert: top-level field `{removed_top[0]}` "
                           f"{TOP_REMOVED_FIELDS[removed_top[0]]}; delete it from the expected file "
                           "(only `tenants` is compared)")
    unknown_top = sorted(set(expected) - TOP_FIELDS)
    if unknown_top:
        raise ExplainError(f"--assert: unknown top-level field(s) {unknown_top}; only `tenants` is compared")
    out = []
    for tenant, want in sorted(expected["tenants"].items()):
        got = {e["key"]: e for e in doc["tenants"].get(tenant, [])}
        if tenant not in doc["tenants"]:
            out.append(f"{tenant}: not in the result")
            continue
        if not isinstance(want, list) or not all(isinstance(e, dict) and isinstance(e.get("key"), str)
                                                  for e in want):
            raise ExplainError(f"--assert: tenants.{tenant} must be a list of entries with a string `key`")
        wanted: dict[str, dict] = {}
        for e in want:
            removed = sorted(set(e) & set(REMOVED_FIELDS))
            if removed:
                raise ExplainError(f"--assert: tenants.{tenant}: {e['key']}: field `{removed[0]}` "
                                   f"{REMOVED_FIELDS[removed[0]]}")
            unknown = sorted(set(e) - {"key", *FIELDS})
            if unknown:
                # A misspelt field would otherwise compare nothing and pass.
                raise ExplainError(f"--assert: tenants.{tenant}: {e['key']}: unknown field(s) {unknown}")
            if e["key"] in wanted:
                raise ExplainError(f"--assert: tenants.{tenant}: {e['key']} is listed twice")
            wanted[e["key"]] = e
        for key in sorted(set(got) - set(wanted)):
            out.append(f"{tenant}: {key}: in the result, not expected")
        for key in sorted(set(wanted) - set(got)):
            out.append(f"{tenant}: {key}: expected, not in the result")
        for key in sorted(set(wanted) & set(got)):
            for field in FIELDS:
                if field in wanted[key] and wanted[key][field] != got[key][field]:
                    out.append(f"{tenant}: {key}: {field}: expected {json.dumps(wanted[key][field])}, "
                               f"got {json.dumps(got[key][field])}")
    return out


def render_text(doc: dict[str, Any]) -> str:
    lines = []
    for tenant, rows in doc["tenants"].items():
        lines.append(safe_label(tenant))
        table = [("key", "source", "read_by", "verdict", "severity", "disable")]
        for e in rows:
            table.append((safe_label(e["key"]), safe_label(e["file"] or "—"), ",".join(e["read_by"]) or "—",
                          e["verdict"], e["severity"] or "—", e["disable"] or "—"))
        widths = [max(len(str(r[i])) for r in table) for i in range(len(table[0]))]
        for r in table:
            lines.append("  " + "  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip())
        lines.append("")
    if doc["findings"]:
        lines.append("Findings:")
        for f in doc["findings"]:
            who = ", ".join(safe_label(t) for t in f["tenants"][:5]) + (
                f" (+{len(f['tenants']) - 5} more)" if len(f["tenants"]) > 5 else "")
            why = f" ({f['reason']})" if f["reason"] else ""
            if f.get("base"):
                why = f" (switched off with its base {safe_label(f['base'])})"  # #3046
            if f.get("same_series_as"):
                why = " (one /metrics series with " + ", ".join(  # #5198
                    safe_label(k) for k in f["same_series_as"]) + ")"
            lines.append(f"  {f['severity']}: {f['kind']}: {safe_label(f['key'])} in "
                         f"{safe_label(f['file'] or '?')}{why} — {who or 'no tenant'}")
    return "\n".join(lines).rstrip("\n")


# ── CLI ──────────────────────────────────────────────────────────────────

_HELP = {
    "description": {
        "zh": "對 conf.d 的每個租戶，逐鍵列出：來源層與檔案、哪些讀取端讀它、"
              "依整天判的判決、`disable` 的作用與寫下的值（ADR-205 §9）。",
        "en": "For each tenant of a conf.d, list every key of its config: where it comes "
              "from, which readers read it, the verdict over the whole UTC day, what a "
              "`disable` does and the value as written (ADR-205 §9).",
    },
    "epilog": {
        "zh": "結束碼：0 完成（--assert 時結果相符）、1 --assert 不符、2 呼叫錯誤（--config-dir "
              "不存在、找不到 da-guard 或 da-guard 失敗、--assert 檔讀不了，或 --tenant "
              f"不存在）。--json：stdout 恰好一份 JSON，schema {SCHEMA}。",
        "en": "Exit codes: 0 done (and --assert matches), 1 --assert differs, 2 caller error "
              "(no --config-dir, no da-guard, da-guard failed, unreadable --assert file, "
              "or unknown --tenant). "
              f"--json: one document on stdout, schema {SCHEMA}.",
    },
    "config_dir": {
        "zh": "conf.d/ 根目錄。",
        "en": "Path to the conf.d/ root.",
    },
    "tenant": {
        "zh": "只列這個租戶（可重複）。預設：全部租戶。",
        "en": "Only this tenant (repeatable). Default: every tenant.",
    },
    "at": {
        "zh": "判斷時效（`expires:`）是否已過的時間點，RFC3339；一天中的幾點不影響結果。預設：現在。",
        "en": "Instant to read time-boxes (`expires:`) at, RFC3339; the time of day changes "
              "nothing. Default: now.",
    },
    "assert": {
        "zh": "預期結果（與 --json 同形狀）；有任何不同即結束碼 1。",
        "en": "Expected document (same shape as --json); exit 1 on any difference.",
    },
    "json": {
        "zh": "以一份 JSON 輸出結果。",
        "en": "Print the result as one JSON document.",
    },
    "binary": {
        "zh": "da-guard 路徑（預設依序：$DA_GUARD_BINARY、$PATH 上的 da-guard）。",
        "en": "Path to da-guard (default: $DA_GUARD_BINARY, then da-guard on $PATH).",
    },
    "timeout": {
        "zh": f"每次執行 da-guard 的上限秒數（預設 {DEFAULT_TIMEOUT}）。",
        "en": f"Seconds each da-guard run may take (default {DEFAULT_TIMEOUT}).",
    },
}


def build_parser() -> argparse.ArgumentParser:
    h = in_lang(_HELP, detect_cli_lang())
    p = ToolArgumentParser(prog="da-tools explain-keys", description=h["description"],
                                epilog=h["epilog"])
    # #3751: an empty conf.d is refused naming the flag (it was da-guard's
    # "no .yaml files found in <path>", rc 2, the flag unnamed).
    _lib_input.add_input(p, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
                         empty=_lib_input.EMPTY_REFUSED, required=True, help=h["config_dir"])
    p.add_argument("--tenant", action="append", default=[], help=h["tenant"])
    p.add_argument("--at", default=None, help=h["at"])
    # #3797: a declared document (dest `assert`: read with getattr), read once.
    _lib_input.add_input(p, "--assert", decode=ASSERT_DOCUMENT, metavar="FILE",
                         help=h["assert"])
    add_json_arg(p, h["json"])
    p.add_argument("--da-guard-binary", default=None, help=h["binary"])
    p.add_argument("--timeout", type=positive_seconds, default=DEFAULT_TIMEOUT, help=h["timeout"])
    return p


def _fail(reason: str, as_json: bool) -> "int | Report":
    first, *rest = reason.split("\n")
    print(f"ERROR: {safe_label(first)}", file=sys.stderr)
    for line in rest:
        print(f"  {safe_label(line)}", file=sys.stderr)
    return EXIT_CALLER_ERROR


def main(argv: Optional[list[str]] = None) -> "int | Report":
    args = build_parser().parse_args(argv)
    # One reader of --config-dir for the run: the one `declared_trees` judged.
    with _lib_parse_cache.session():
        return _main(args)


def _main(args: argparse.Namespace) -> "int | Report":
    try:
        expected = None
        # #3797: judged and read once by its declaration (`_lib_input.document`:
        # the path, strict UTF-8, JSON, an object — a CallerError naming the
        # flag); `compare` judges what the object holds.
        expected = _lib_input.document(args, "assert", lang="en")
        # #3751: judged once — the path, a root da-guard cannot list, an
        # empty tree — each refusal naming --config-dir.
        [conf_d] = _lib_parse_cache.declared_trees(args, "config_dir", lang="en",
                                                   binary=args.da_guard_binary,
                                                   timeout=args.timeout)
        doc = explain(conf_d, args.tenant, args.at, args.da_guard_binary, args.timeout)
        diffs = compare(doc, expected) if expected is not None else []
    except CallerError:
        raise  # rc 2, one line naming the flag (`_lib_exitcodes.run`)
    except ParseTreeError as e:
        return _fail(f"da-guard parse-tree: {' '.join(str(e).split())}", args.json)
    except ExplainError as e:
        return _fail(str(e), args.json)
    except Exception as e:  # noqa: BLE001 — every failure is exit 2 with a reason, never a traceback
        return _fail(f"explain-keys could not finish: {type(e).__name__}: {' '.join(str(e).split())}",
                     args.json)
    if not args.json:
        print(render_text(doc))
        for d in diffs:
            print(f"ASSERT: {safe_label(d)}", file=sys.stderr)
    if args.json:
        doc["assert_differences"] = diffs
        # #3216: run() encodes it.
        return Report(doc, EXIT_VIOLATION if diffs else EXIT_OK)
    return EXIT_VIOLATION if diffs else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
