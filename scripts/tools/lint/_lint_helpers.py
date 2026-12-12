#!/usr/bin/env python3
"""_lint_helpers.py — Shared utilities for lint tools.

v2.4.0: Extracted from duplicated code in check_build_completeness.py,
check_cli_coverage.py, and tests/test_entrypoint.py.

v2.8.0: Added diff-aware helpers for class (b)/(c) lints (per
docs/internal/lint-policy.md): get_diff_added_lines, resolve_diff_base,
parse_bypass_tag.

Provides common parsers for entrypoint.py COMMAND_MAP and build.sh TOOL_FILES.
"""
from __future__ import annotations

import ast
import io
import os
import re
import shlex
import subprocess
import sys
import tokenize
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent

ENTRYPOINT_PATH = REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py"
BUILD_SH_PATH = REPO_ROOT / "components" / "da-tools" / "app" / "build.sh"

# The portal's CLI Playground command catalog. ⛔ The SOURCE, never
# docs/assets/dist/*.js — that bundle is build output of `make portal-build`
# and is not in git (#3738), so a checkout may not have it at all.
PORTAL_PLAYGROUND_PATH = (REPO_ROOT / "tools" / "portal" / "src" / "interactive"
                          / "tools" / "cli-playground" / "commands.js")

# build.sh items that are libraries/data, not CLI commands
BUILD_EXEMPT = frozenset({
    "_lib_python.py",
    "_lib_constants.py",
    "_lib_validation.py",
    "_lib_prometheus.py",
    "_lib_cluster_identity.py",  # #4097: the one reading of a Prometheus' cluster identity; library, not CLI
    "_lib_atomic_write.py",  # #3107: library, not CLI
    "_lib_kubectl.py",  # #3207/#3210, #3539: kubectl launcher and cluster reader, library not CLI
    "_lib_engine.py",  # #3611 / #3539: engine locate/run, imported by _lib_kubectl; library not CLI
    "_lib_io.py",
    "_lib_output.py",  # #4223: the output entries, split out of _lib_io; library not CLI
    # #3276 — caller-path judgement (stdlib only) and safe_label, split out
    # of _lib_io so tools without PyYAML can import them. Library, not CLI.
    "_lib_paths.py",
    "_lib_label.py",
    # #3446 — what a caller-given value selects + the one directory listing.
    # Library, not CLI.
    "_lib_input.py",
    "_lib_yaml_strict.py",  # #4064: the one strict YAML loader
    "_lib_prompt.py",  # #3822: the one read of an interactive answer
    # #3662 — the one definition of validation-report.csv. Library, not CLI.
    "_lib_shadow_report.py",
    # v2.10.0 (da-tools ROI r5) — minimal CRD YAML serializer shared by
    # operator_generate + migrate_to_operator. Library, not CLI.
    "_lib_yaml.py",
    # v2.8.0 PR-2 — shared dispatcher absorbs ~95% of guard /
    # parser dispatcher boilerplate. Library, not CLI.
    "_lib_godispatch.py",
    # #2744 — validate-config's json_schema row imports its verdict. Shipped
    # as a library; `check_confd_schema` is not a da-tools command.
    "check_confd_schema.py",
    # #4225 — compile-custom-alerts' --check compares through its semantic
    # diff. Shipped as a library; `check_rulepack_sync` is not a da-tools command.
    "check_rulepack_sync.py",
    # #3862 — the record of a reader binary that did not run. Library, not CLI.
    "_lib_tool_fault.py",
    # v2.8.0 PR #432 — cross-platform compat helpers (try_utf8_stdout
    # consolidated from 4 callsites). Library, not CLI.
    "_lib_compat.py",
    # #452 Track A — canonical 0/1/2 exit-code constants. Library, not CLI.
    "_lib_exitcodes.py",
    # #1911 (conf.d family) — single answer to "what is in a conf.d/": the recursive read
    # plus the guard a flat reader calls so a hierarchical tree can never
    # look empty. Library, not CLI.
    "_lib_confd.py",
    # #2115 — per-tenant values as /metrics serves them (runs `da-guard
    # served-values`). Imported by blind_spot_discovery,
    # analyze_rule_pack_gaps, policy_engine and policy_opa_bridge.
    # Library, not CLI.
    "_lib_tenant_values.py",
    # #3016 — ADR-038's shared verdict on unread keys (library for explain_keys)
    "_lib_key_verdict.py",
    # #1516 — credential-field redaction shared by config_diff and
    # _render_diff (list mirrors tenant-api credmask). Library, not CLI.
    "_lib_redact.py",
    # #1516 — runs `da-guard parse-tree` and reads its document; imported by
    # config_diff and _lib_parse_cache. Library, not CLI.
    "_lib_parse_tree.py",
    # #1516 (ADR-037) — renders both conf.d trees and compares the renders.
    # Library imported by config_diff.py, not a CLI command.
    "_render_diff.py",
    # #2883 / ADR-036 §12 — reads `tenant-api state show`'s JSON (--state);
    # imported by offboard_tenant and generate_tenant_metadata. Library, not CLI.
    "_lib_tenant_state.py",
    # #3206 (ADR-036 §12) — runs da-crdecode / da-read for a manifest or an
    # Alertmanager config; imported by onboard_platform. Library, not CLI.
    "_lib_consumer_read.py",
    # #1595 D1b — the metric family → source table and operator-generate's
    # portability derivation. Library, not CLI.
    "_lib_metric_sources.py",
    # v2.8.0 PR-3a — generate_alertmanager_routes.py split into 5 helpers.
    # These are library modules consumed by the main file via re-export,
    # not CLI commands themselves.
    "_grar_validate.py",
    "_grar_merge.py",
    "_grar_parse.py",
    "_grar_routes.py",
    "_grar_render.py",
    # init_project.py (`da-tools init`) split by concern into these siblings;
    # libraries the CLI imports, not commands.
    "_init_lang.py",
    "_init_pins.py",
    "_init_layout.py",
    "_init_dupkey.py",
    "_init_confd_content.py",
    "_init_ci_common.py",
    "_init_ci_github.py",
    "_init_ci_gitlab.py",
    "_init_gitlab_root.py",
    "_init_deploy.py",
    "_init_precommit.py",
    "_init_prompts.py",
    "_init_validate.py",
    "_init_confd_tree.py",
    "_init_plan.py",
    "_init_ownership.py",
    "_init_generate.py",
    "_init_summary.py",
    "_init_dry_run.py",
    # v2.8.0 Phase B Track A A5: ship-but-not-public CLI design tradeoff.
    # describe_tenant.py is a v2.7.0 internal tool that ships in the docker
    # image as a transitive dependency for tenant_verify.py (which IS
    # public via `da-tools tenant-verify`). The arg shape may change before
    # describe_tenant gets its own promotion to a stable da-tools subcommand,
    # so we deliberately keep it out of COMMAND_MAP. See
    # components/da-tools/app/build.sh near the dx/describe_tenant.py entry
    # for the full rationale.
    "describe_tenant.py",
    # #924 / ADR-028 — long-running revocation-reconciler DAEMON, run as a
    # Deployment via direct invoke (python3 …/_federation_revocation_reconciler.py),
    # not a `da-tools <cmd>` operator CLI. Baked into the image but exempt from
    # COMMAND_MAP; the `_` prefix marks it non-dispatched.
    "_federation_revocation_reconciler.py",
    # #719 — shared SoT extractor for the threshold observed-map. Library
    # imported by threshold_recommend.py (and transitively threshold_govern.py),
    # not a CLI command. Ships together with its data file
    # metric_observed_map.yaml (same-dir lookup via DEFAULT_MAP_PATH).
    "_observed_map_lib.py",
    # #719 — data file for _observed_map_lib.py (non-.py entries are already
    # filtered by the orphan check; listed so the data file is named beside its lib).
    "metric_observed_map.yaml",
    # #1310 — threshold-registry loader lib. Imported at top level by
    # scaffold_tenant.py for `is_flat_key` (which optional_overrides
    # keys the platform ships on the declared list, and therefore which ones the
    # interactive prompt may pre-fill). Library, not CLI: the registry gate that
    # drives it is a pre-commit lint, not a `da-tools <cmd>`.
    "_registry_lib.py",
    # D-A PR-3 — the threshold half of scaffold_tenant.RULE_PACKS, GENERATED
    # from rule-packs/threshold-registry.yaml (the image has no repo tree to
    # read the YAML from). Data module imported by scaffold_tenant, not a CLI.
    "_rule_packs_generated.py",
    # Threshold key -> alert names, read from the rule packs (shipped as
    # REPO_DATA_FILES). Library imported by config_diff.py and
    # patch_config.py for their affected-alerts output, not a CLI command.
    "_threshold_alerts.py",
    # #2901 — the conf.d parse entry point + content-addressed cache; imported
    # by _lib_confd and _grar_parse. Library, not CLI.
    "_lib_parse_cache.py",
    # #2906 — a conf.d writer's pre-write parse-tree confirmation (ADR-036
    # §2); imported by the writers. Library, not CLI.
    "_lib_write_check.py",
    # #3206 — sends a Python tool's change of an existing conf.d file to
    # `da-guard write` (ADR-036 §2: only Go writes conf.d); imported by
    # patch_config and deprecate_rule. Library, not CLI.
    "_lib_confedit.py",
    # #2901 — generator_service's judgement process and its request checks /
    # result frames / cache store. Libraries of `da-tools generator-service`.
    "_gsvc_child.py",
    "_gsvc_proto.py",
})


def _strip_bom(text: str) -> str:
    """Drop a leading BOM.

    ⛔ Both text readers need this and both used to do it inline — two copies
    of a one-liner is still two copies, and the first version of the fix landed
    in only one of them. The BOM matters because ``\\ufeff`` is not whitespace:
    a word-start anchor cannot match a header on line 1 behind one, so the
    array (or the command map) reads as EMPTY. The file wrappers open with
    ``utf-8-sig``, but the tag-blob caller decodes with plain ``utf-8`` and
    hands the BOM straight through.
    """
    return text.lstrip("﻿")


# ── Python source as the interpreter reads it (#2601) ──────────────────

class PythonSourceError(Exception):
    """A ``.py`` file an AST lint could not read, decode or parse.

    ⛔ Callers must REPORT this, not swallow it: a scanner that skips a file
    it cannot parse reports that file as clean, and the cheapest way to make
    a file unparseable to a scanner — but not to the interpreter — used to be
    a UTF-8 BOM or a PEP 263 coding cookie (#2601).
    """


def decode_python_source(data: bytes) -> str:
    """Decode *data* the way the interpreter decodes a source file.

    The encoding comes from ``tokenize.detect_encoding``: a UTF-8 BOM selects
    ``utf-8-sig``, which strips EXACTLY one BOM (a second one stays in the
    text as U+FEFF and ``ast.parse`` rejects it — so does the interpreter);
    a PEP 263 coding cookie selects its codec; otherwise UTF-8.

    Newlines are normalised to ``\\n`` (``\\r\\n`` and a lone ``\\r`` are both
    line ends to the tokenizer), so ``text.split("\\n")[lineno - 1]`` is the
    line an AST node's ``lineno`` names. ⛔ Not ``str.splitlines()``: it also
    breaks on ``\\x0c`` / ``\\x1c`` / ``\\x85`` / ``\\u2028``, which the
    tokenizer does not, so every line after one of those would shift.

    Raises ``SyntaxError`` (bad or unknown cookie, BOM next to a non-UTF-8
    cookie) or ``UnicodeDecodeError`` (bytes the declared codec rejects).
    """
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    text = data.decode(encoding)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_python_file(path: Path) -> Tuple[ast.Module, List[str]]:
    """Read, decode and parse *path*; return ``(tree, source_lines)``.

    ``source_lines[lineno - 1]`` is the line an AST node's ``lineno`` names
    (see ``decode_python_source``). Every failure — unreadable file,
    undecodable bytes, a syntax error — raises ``PythonSourceError`` whose
    message names the file and the cause; nothing is returned empty.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PythonSourceError(f"{path}: cannot read: {exc}") from exc
    try:
        source = decode_python_source(data)
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
        raise PythonSourceError(
            f"{path}: cannot parse as Python: {type(exc).__name__}: {exc}"
        ) from exc
    return tree, source.split("\n")


def char_col_offset(line: str, col_offset: int) -> int:
    """Turn an AST ``col_offset`` on *line* into a 0-based CHARACTER offset.

    ``ast`` reports ``col_offset`` (and ``end_col_offset``) in UTF-8 BYTES of
    the parsed ``str`` — whatever codec the file was decoded with — so on
    ``名稱 = 1; f()`` the call sits at byte 13 but character 9 (#2646). The
    first *col_offset* bytes of *line*'s UTF-8 encoding are decoded and
    counted; callers that print a 1-based column add 1 themselves.

    *line* must be the line the node's ``lineno`` names, as
    ``parse_python_file`` returns it (BOM already stripped, so line 1 is not
    shifted by it). A form feed or tab is one byte and one character. A
    *col_offset* that falls inside a multi-byte character cannot come from
    ``ast`` for that line and raises ``UnicodeDecodeError`` rather than
    returning a guess.
    """
    return len(line.encode("utf-8")[:col_offset].decode("utf-8"))


_COMMAND_MAP_ENTRY_RE = re.compile(r'"([a-z][a-z0-9-]+)":\s*"([^"]+)"')


def parse_command_map_text(text: str) -> Dict[str, str]:
    """Parse ``COMMAND_MAP`` (command → script filename) from entrypoint source.

    ⛔ THE reader — ``check_image_pin_capability.py`` imports this rather than
    keeping its own transcription for tag blobs. It used to keep one, and that
    copy sat thirty lines above a ``⛔`` comment saying transcriptions-that-must-
    be-kept-in-sync are themselves the defect: the admonition had a live
    instance in its own file.
    """
    commands: Dict[str, str] = {}
    in_map = False
    for line in _strip_bom(text).split("\n"):
        stripped = line.strip()
        if stripped.startswith("COMMAND_MAP"):
            in_map = True
            continue
        if in_map:
            if stripped == "}":
                break
            m = _COMMAND_MAP_ENTRY_RE.match(stripped)
            if m:
                commands[m.group(1)] = m.group(2)
    return commands


def parse_command_map(path: Path | None = None) -> Dict[str, str]:
    """Parse COMMAND_MAP from entrypoint.py.

    Returns dict mapping command name → script filename.
    e.g. {"check-alert": "check_alert.py", ...}
    """
    return parse_command_map_text(
        (path or ENTRYPOINT_PATH).read_text(encoding="utf-8-sig"))


def parse_command_map_keys(path: Path | None = None) -> Set[str]:
    """Parse COMMAND_MAP keys only (command names, no script filenames)."""
    return set(parse_command_map(path).keys())


# ⚠️ The upper bound is not cosmetic. `NETWORK_MODES` sits directly below
# `COMMANDS` in the same file and its keys (`k8s`, `docker-desktop`, `linux`)
# match the very same shape — scanning the whole file reports those three as
# subcommands the image does not dispatch. Measured on the tree as it stands:
# bounded 18 keys, unbounded 21.
_PORTAL_COMMANDS_OPEN = "const COMMANDS = {"
_PORTAL_COMMANDS_CLOSE = "const NETWORK_MODES"
# ⚠️ `[a-z0-9-]+` (two chars minimum), NOT `*`, deliberately: it is the same
# shape `_COMMAND_MAP_ENTRY_RE` accepts. A one-character key would be
# invisible to the entrypoint parser too, so matching it here would produce
# a finding this oracle cannot actually answer — "the image does not
# dispatch it" would mean "my other parser cannot see it either".
_PORTAL_COMMAND_KEY_RE = re.compile(r"^  '([a-z][a-z0-9-]+)':\s*\{", re.M)


def parse_portal_playground_commands_text(text: str) -> List[Tuple[str, int]]:
    """Parse the portal CLI Playground's ``COMMANDS`` keys → [(key, line), …].

    The keys ARE the subcommands: `engine.js` builds its copy-paste line as
    ``docker run … ghcr.io/vencil/da-tools:vX.Y.Z `` + ``selectedCommand``,
    and `selectedCommand` is a key of this object. So a key that the image
    does not dispatch is a customer pressing Copy and getting
    `Unknown command` (#1836).

    ⛔ Deliberately a BOUNDED regex over one top-level object literal, not a
    JS parser. The day this catalog stops being a literal — generated, merged
    from another module, reindented — the right answer is to die loudly so a
    human re-points the extractor, NOT to return fewer keys: a release would
    then print a green tick over a catalog it had silently stopped reading.
    Hence every failure mode here RAISES. Same rule #1534 set for the doc
    extractor, applied to the second source.
    """
    text = _strip_bom(text)
    start = text.find(_PORTAL_COMMANDS_OPEN)
    if start < 0:
        raise ValueError(
            f"could not find {_PORTAL_COMMANDS_OPEN!r} in the portal CLI "
            f"Playground catalog — the command object is no longer a top-level "
            f"literal with that exact name. Re-point this extractor at wherever "
            f"the playground now gets its subcommands; do not delete the "
            f"anchor check, which is the only thing standing between a moved "
            f"catalog and a release that grades nothing."
        )
    end = text.find(_PORTAL_COMMANDS_CLOSE, start)
    if end < 0:
        raise ValueError(
            f"found {_PORTAL_COMMANDS_OPEN!r} but not the {_PORTAL_COMMANDS_CLOSE!r} "
            f"that closes the scan below it. Without that bound the scan runs to "
            f"end of file and reports the network-mode keys as subcommands. "
            f"Re-point the bound at whatever now follows the catalog."
        )
    block = text[start:end]
    base = text.count("\n", 0, start)
    found = [(m.group(1), base + block.count("\n", 0, m.start()) + 1)
             for m in _PORTAL_COMMAND_KEY_RE.finditer(block)]
    if not found:
        raise ValueError(
            "extracted 0 command keys from the portal CLI Playground catalog. "
            "Both anchors were found, so the catalog is there and the KEY shape "
            "changed under it (reindented, double-quoted, or computed). Zero is "
            "refused rather than returned: it is indistinguishable from a clean "
            "catalog at every call site."
        )
    return found


def parse_portal_playground_commands(path: Path | None = None
                                     ) -> List[Tuple[str, int]]:
    """Read the portal CLI Playground catalog and parse its ``COMMANDS`` keys."""
    return parse_portal_playground_commands_text(
        (path or PORTAL_PLAYGROUND_PATH).read_text(encoding="utf-8-sig"))


def parse_build_sh_tools(path: Path | None = None) -> Set[str]:
    """Parse TOOL_FILES array from build.sh.

    Returns set of basenames (e.g. {"check_alert.py", ...}). Delegates the
    actual parsing to :func:`parse_build_sh_tool_paths` (the single source of
    truth) and applies ``basename`` here, so the two APIs cannot drift.
    """
    return {os.path.basename(p) for p in parse_build_sh_tool_paths(path)}


def parse_build_sh_tool_paths(path: Path | None = None) -> Set[str]:
    """Parse TOOL_FILES array from build.sh, keeping relative paths.

    Unlike :func:`parse_build_sh_tools` (basenames, for set comparison with
    COMMAND_MAP), this preserves the ``scripts/tools/``-relative path as
    written in build.sh (e.g. ``"ops/threshold_recommend.py"``) so callers
    can open and inspect the source files (the transitive underscore-import
    scan in check_build_completeness.py needs file contents, not just names).
    """
    return _parse_build_sh_array(path or BUILD_SH_PATH, "TOOL_FILES")


def parse_build_sh_repo_data_files(path: Path | None = None) -> Set[str]:
    """Parse the ``REPO_DATA_FILES`` array from build.sh (repo-root-relative).

    ``TOOL_FILES`` entries resolve against ``scripts/tools``; this second array
    carries the files a shipped tool reads from elsewhere in the repo tree and
    which therefore need copying into the flat image by their own loop (#1494).
    Returned paths are PROJECT_ROOT-relative as written, e.g.
    ``k8s/03-monitoring/configmap-rules-platform.yaml``.

    An absent array is not an error — it yields the empty set, so callers that
    only care about ``TOOL_FILES`` keep working against an older build.sh.
    """
    return _parse_build_sh_array(path or BUILD_SH_PATH, "REPO_DATA_FILES")


_BASH_COMMENT_RE = re.compile(r"(?:^|\s)#.*$")


def strip_bash_comment(line: str) -> str:
    """Remove a bash comment from *line*, using bash's own rule.

    ⛔ ``#`` opens a comment only at the START OF A WORD — line start or after
    whitespace. A naive ``split("#", 1)`` also truncates ``ops/a.py#tag`` and
    ``"ops/c#d.py"``, which bash keeps whole; the reader would then look for a
    file under a shortened name, find nothing, and SILENTLY skip it. That is
    the fail-open direction, so the rule is transcribed rather than
    approximated.

    Verified against bash: ``TOOL_FILES=( ops/a.py#no-space  ops/b.py  # c
    "ops/c#d.py" )`` expands to three words, two of which keep their ``#``.
    """
    return _BASH_COMMENT_RE.sub("", line).strip()


def array_open_pattern(array_name: str) -> str:
    r"""Regex source matching a bash array header for *array_name*.

    ⛔ Anchored, not a substring. A plain ``f"{name}=(" in line`` test also
    matches ``EXTRA_TOOL_FILES=(``, so a second, unrelated array opens the block
    and donates its entries to this one's caller.

    ⛔ Anchored at LINE START, not at any whitespace. ``(?:^|[\s;])`` treats the
    space inside a double-quoted string as a word start, so a line that merely
    MENTIONS the array — ``echo "  packaged: TOOL_FILES=( ops/ghost.py )"``, a
    doc heredoc, a log message — opened a block. Combined with "a line may open
    and close", the first such mention won outright and the reader stopped
    there: measured against real bash, three ordinary build.sh shapes returned
    the ghost list INSTEAD of the array. That is the silent direction, and it
    was a REGRESSION against the pre-rework reader, which over-collected on
    those inputs (loud) rather than replacing them.

    The line is ``.strip()``-ed before matching, so an indented header still
    matches; only a header in the MIDDLE of a line stops matching. A leading
    declaration keyword is allowed, because ``local TOOL_FILES=(`` and
    ``declare -a TOOL_FILES=(`` are ordinary and a bare ``^`` anchor dropped
    both — the array then read as EMPTY. ⛔ That regression was invisible to the
    boundary table (16 rows, none of them declared) and only showed up against a
    corpus of real-shaped build.sh files: **a test table is not an oracle**.

    ⚠️ NOT allowed: a header after ``;`` on a shared line (``MODE=x;
    TOOL_FILES=( … )``). Permitting it would also permit ``echo "…; TOOL_FILES=(
    ghost )"``, and the two are textually identical. The chosen failure
    direction is the loud one: an unread header yields an EMPTY set, and empty
    is loud in every consumer measured (the bidirectional check errors on all 51
    commands, ``capabilities_for_tag`` refuses 0 entries outright, and the
    flat-layout harness asserts a non-empty set) — whereas a hijacked header is
    silently WRONG.

    ⚠️ ``NAME+=(`` deliberately does NOT match: see :func:`parse_build_sh_array_text`
    for why modelling bash's assignment semantics textually was reverted.
    """
    return (r"^(?:(?:local|declare|export|readonly|typeset)"
            r"(?:\s+-\w+)*\s+)?" + re.escape(array_name) + r"=\(")


@lru_cache(maxsize=None)
def _array_open_re(array_name: str) -> "re.Pattern[str]":
    return re.compile(array_open_pattern(array_name))


def _split_at_array_close(text: str) -> "tuple[str, bool]":
    """``(before_the_close, closed)`` for one line of an array literal.

    ⛔ ONE rule for the close, used on the header line and on every body line
    alike. Matching a shape instead — ``stripped == ")"``, then
    ``stripped.endswith(")")`` — is what kept the "block opens and never
    closes" class alive through three rounds of fixes: each round added the
    spelling it had been shown (`)`, `)  # comment`, `TOOL_FILES=()`) and
    declared the class closed, and the next round found `);` and
    ``) > /dev/null``. Both are ordinary bash and both made the reader swallow
    the whole rest of build.sh as entries.

    Quote-aware, because ``"ops/a(1).py"`` is a legal entry and the ``)``
    inside it does not close anything. Backslash escapes are honoured for the
    same reason.

    ⛔ Also EXPANSION-aware. ``$(…)`` and ``$((…))`` carry their own ``)``, and
    reading the first one as the array's close silently dropped every remaining
    entry — measured, ``TOOL_FILES=( a  b$(( 0 + 1 )).py  diagnose.py )`` lost
    ``diagnose.py`` and gained four fragments, where the pre-rework reader kept
    all three. Depth counting is cheap; being wrong here is not.
    """
    quote = ""
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "\\":
            i += 2
            continue
        elif ch == "$" and text[i + 1:i + 3] == "((":
            depth += 2
            i += 3
            continue
        elif ch == "$" and text[i + 1:i + 2] == "(":
            depth += 1
            i += 2
            continue
        elif ch == ")":
            if depth == 0:
                return text[:i], True
            depth -= 1
        i += 1
    return text, False


def _array_words(text: str) -> "list[str]":
    """Split one array fragment into words the way bash would.

    ``shlex`` rather than ``.split()`` so a quoted entry survives whole.

    ⛔ A trailing lone ``\\`` is a LINE CONTINUATION, not a word. bash joins the
    lines and yields the entries either side; this reader works line by line,
    so it drops the marker instead — leaving it in produced a phantom entry
    named ``\\`` (measured against real bash, which yields two entries and no
    such token).

    Unbalanced quotes fall back to whitespace splitting: this reader must never
    raise on a build.sh it cannot fully understand — a crash here takes down
    the lint that was supposed to report the problem. ⚠️ The fallback strips
    quote characters too, because leaving a leading ``"`` on the name makes the
    file read as absent, and "absent" is silently skipped.
    """
    try:
        words = shlex.split(text, comments=False)
    except ValueError:
        words = [w.strip("\"'") for w in text.split()]
    return [w for w in (x.strip("(),") for x in words) if w and w != "\\"]


def parse_build_sh_array_text(text: str, array_name: str) -> Set[str]:
    """Parse one bash array out of build.sh **source text**.

    ⛔ THE reader for these arrays — there is no second copy.
    ``check_image_pin_capability.py`` needs the same rules against a git TAG's
    blob (text, not a file), and used to keep its own transcription;
    ``test_text_parsers_match_lib_lint_helpers_on_head`` existed to notice when
    the two drifted. A transcription that must be kept in sync is the defect,
    not the drift detector: measured, four parsing rules had to be applied in
    two places and one round fixed only one side. The file-reading wrapper is
    :func:`_parse_build_sh_array`; everything else lives here.

    Rules, each with the measured failure it prevents:

    * **Strip the comment before every other test.** ``# TOOL_FILES=(`` must
      not open a block (measured: yielded ``ops/ghost.py``) and ``)  # end of
      list`` must close one (measured: swallowed every remaining line of
      build.sh as entries).
    * **Anchor the array name at a word start.** ``in stripped`` let
      ``EXTRA_TOOL_FILES=(`` match (measured: yielded ``ops/extra.py``).
    * **Parse the header line's remainder, and close on it.** Without this,
      ``TOOL_FILES=()`` and the one-line ``TOOL_FILES=( a b )`` opened a block
      that never closed — same swallow-the-rest failure as the trailing-comment
      case, and the one-line form did not even yield its own entries. This is
      why the fix is not "handle three more spellings": the *class* is "a line
      that both opens and closes", and the class is closed by parsing the line
      rather than by pattern-matching its shape.
    * **Stop at the first close.** A revision tried to model bash's assignment
      semantics instead (``+=`` appends, plain ``=`` resets) and kept scanning
      to EOF so a later block could be seen. Measured against real ``bash``,
      that made THREE ordinary constructs wrong, every one of them in the
      silent direction — the array was replaced by whatever the last textual
      ``NAME=(`` happened to be:

      ==============================================  ==================  ================
      build.sh construct                              bash                that revision
      ==============================================  ==================  ================
      ``usage() { echo "  TOOL_FILES=( ops/x.py )" }``  ``a.py b.py``       ``x.py``
      ``if [ "$M" = 1 ]; then TOOL_FILES=( t.py ); fi``  ``a.py``            ``t.py``
      a heredoc that mentions the array                ``a.py``            ``doc.py``
      ==============================================  ==================  ================

      Text scanning cannot tell an assignment from a mention of one; only a
      shell can. Stopping at the close is what the reader can actually justify,
      and it is what every one of those cases needs.

      ⚠️ Consequence: a later ``NAME+=( … )`` is NOT read. ⛔ The first version
      of this note claimed that was safe because "under-reporting is loud in the
      bidirectional check" — measured, that is FALSE for the likeliest case. A
      library, a data file or a ``BUILD_EXEMPT`` daemon added via ``+=`` passes
      completely green: the bidirectional check only speaks when the file is in
      ``COMMAND_MAP``, and ``check_layout_depth_assumptions`` — #1494's own rule
      — never sees it at all. So the note is no longer the mitigation:
      ``check_build_completeness.check_append_form_arrays`` rejects the form
      outright, with a message naming the replacement.
    """
    entries: Set[str] = set()
    in_block = False
    open_re = _array_open_re(array_name)
    # ⛔ Strip a BOM HERE, not only in the file wrapper. The tag-blob caller
    # decodes with plain ``utf-8``, so a BOM reached this reader untouched, the
    # word-start anchor could not match a header on line 1, and that tag read
    # as shipping NO tools at all. Fixing only the wrapper left the shared
    # reader carrying the defect for its other caller.
    for line in _strip_bom(text).split("\n"):
        stripped = strip_bash_comment(line.strip())
        if not stripped:
            continue
        if not in_block:
            m = open_re.search(stripped)
            if m is None:
                continue
            in_block = True
            stripped = stripped[m.end():]
        # ⛔ 同一條收尾規則，陣列頭那一行與每一行本體都走它。用形狀比對
        # （`== ")"`、`endswith(")")`）是這一類活過三輪修法的原因：每一輪都補上
        # 剛被指出的那個拼法然後宣告關閉，下一輪就找到 `);` 與 `) > /dev/null`。
        body, closed = _split_at_array_close(stripped)
        entries.update(_array_words(body))
        if closed:
            break
    return entries


def _parse_build_sh_array(path: Path, array_name: str) -> Set[str]:
    """File-reading wrapper over :func:`parse_build_sh_array_text`.

    ⛔ ``utf-8-sig``. A BOM is invisible to bash and to Python's import
    machinery, but ``\\ufeff`` is not whitespace, so the word-start anchor
    could not match a header on line 1 and the array read as EMPTY — the
    silent, worse direction. This repo already assumes BOMs exist (two
    scanners in ``check_build_completeness.py`` open with ``utf-8-sig`` for the
    same reason, citing Windows editors).
    """
    return parse_build_sh_array_text(
        path.read_text(encoding="utf-8-sig"), array_name)


# ---------------------------------------------------------------------------
# Diff-aware lint helpers (lint-policy.md compliance for class b/c lints)
# ---------------------------------------------------------------------------


class DiffBaseMissingError(RuntimeError):
    """Raised when the diff base ref (e.g. origin/main) cannot be resolved.

    Most common cause: GitHub Actions ``actions/checkout`` defaults to
    ``fetch-depth: 1`` (shallow clone), which leaves no ``origin/main`` in
    the CI worker's ``.git`` directory. See ``docs/internal/lint-policy.md``
    §"GitHub Actions 淺拷貝陷阱" — workflows running diff-aware lints must
    set ``fetch-depth: 0`` (full history) or explicitly ``git fetch origin
    <base-ref>`` before invoking the lint.
    """


def resolve_diff_base_ref(env_var: str = "LINT_DIFF_BASE",
                          default: str = "origin/main") -> Tuple[str, str]:
    """Return ``(ref, commit)``: the base ref and its merge base with HEAD.

    Resolution order for ``ref``:

    1. ``$LINT_DIFF_BASE`` env var (explicit override; useful for testing
       a different branch base locally).
    2. ``origin/$GITHUB_BASE_REF`` (auto-set by GitHub Actions on
       ``pull_request`` events; means "the branch this PR targets").
    3. ``origin/main`` default for local dev not on a PR branch.

    ``commit`` is ``git merge-base <ref> HEAD``, and it is what callers diff
    the working tree against (#2205). Diffing against ``ref`` itself is
    two-way: on a branch that is BEHIND the base, every file the base changed
    since the fork shows its old content as "added", so a violation the base
    already fixed is reported against this branch — and the fix hint sends
    the contributor to exempt lines they never touched. In CI the checkout
    is the PR merge commit, whose merge base with the base ref is the base
    tip, so CI sees the same diff as before.

    Raises ``DiffBaseMissingError`` with a fetch hint when the ref does not
    resolve, or when it has no merge base with HEAD (a shallow clone cut
    below the fork point, or unrelated histories) — never silently falls
    through to "scan everything" or back to the two-way diff, which would
    defeat the diff-aware purpose per lint-policy.md.
    """
    base = os.environ.get(env_var)
    if not base:
        gh_base = os.environ.get("GITHUB_BASE_REF")
        if gh_base:
            base = f"origin/{gh_base}"
        else:
            base = default
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(REPO_ROOT), timeout=10,
    )
    hint_branch = base.removeprefix("origin/")
    if result.returncode != 0:
        raise DiffBaseMissingError(
            f"git diff base ref '{base}' does not resolve in this repo.\n"
            f"  - In CI: `git fetch --no-tags origin {hint_branch}` before the\n"
            f"    lint. ⛔ `actions/checkout` with fetch-depth: 0 alone does\n"
            f"    NOT guarantee a refs/remotes/origin/{hint_branch} ref (measured;\n"
            f"    see the fetch step in .github/workflows/ci.yml)\n"
            f"  - Locally: ensure you have an up-to-date `origin/main`\n"
            f"    (run `git fetch origin main`)\n"
            f"  - Override with $LINT_DIFF_BASE if your base branch differs\n"
            f"  See docs/internal/lint-policy.md §\"GitHub Actions 淺拷貝陷阱\""
        )
    mb = subprocess.run(
        ["git", "merge-base", base, "HEAD"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(REPO_ROOT), timeout=10,
    )
    commit = mb.stdout.strip()
    if mb.returncode != 0 or not commit:
        raise DiffBaseMissingError(
            f"'{base}' and HEAD have no merge base in this repo, so what this\n"
            f"branch changed cannot be told apart from what '{base}' changed.\n"
            f"  - Shallow clone: deepen it, e.g.\n"
            f"    `git fetch --deepen=1000 origin {hint_branch}` (or fetch-depth: 0 in CI)\n"
            f"  - Override with $LINT_DIFF_BASE if your base branch differs"
        )
    return base, commit


def resolve_diff_base_labeled(explicit: str | None = None) -> Tuple[str, str]:
    """Return ``(commit, label)`` for a lint's ``--diff-base`` handling.

    ``explicit`` (the ``--diff-base`` value) is used as given, as both. Without
    it the commit is the merge base from ``resolve_diff_base_ref`` and the
    label keeps the ref's name, so "mode=diff vs ..." still says which branch
    was compared instead of printing a bare SHA (#2205).
    """
    if explicit:
        return explicit, explicit
    ref, commit = resolve_diff_base_ref()
    return commit, f"{ref} (merge base {commit[:12]})"


def resolve_diff_base(env_var: str = "LINT_DIFF_BASE", default: str = "origin/main") -> str:
    """Return the commit diff-aware lints diff against: the merge base of the
    base ref and HEAD. See ``resolve_diff_base_ref`` for resolution and
    failure modes (#2205)."""
    return resolve_diff_base_ref(env_var, default)[1]


class DiffScanError(RuntimeError):
    """Raised when ``git diff`` itself fails or times out during a diff scan.

    Distinct from ``DiffBaseMissingError``: that one is raised *before* the
    scan, only on the resolve path. An explicit ``--diff-base`` skips that
    check, and git can still fail on a ref that did resolve. Callers turn this
    into ``EXIT_CALLER_ERROR`` — an empty file list here would read as "no
    offenders" and print OK (#1987).
    """


def diff_changed_paths(base: str, cwd: Path, pathspecs: tuple = (),
                       timeout: int = 10) -> List[str]:
    """Return repo-relative paths changed in the working tree vs ``base``,
    except deletions.

    Runs ``git diff --name-only -z --diff-filter=d <base> [-- <pathspecs>]``.
    Deleted files are excluded on purpose: deleting an offender is the fix.

    ⛔ The filter EXCLUDES the one status whose path is gone (lowercase ``d``)
    instead of listing the ones to keep (#2025). ``AM`` hid every other status
    that still leaves a file at the path: a rename (``R``, so ``git mv`` into a
    violating place read as clean), a copy (``C``, under the user's own
    ``diff.renames=copies``) and a type change (``T``, a symlink replaced by a
    regular file). ``--name-only`` prints only the new path for R and C.

    ``-z`` is load-bearing: without it git C-quotes any path with a non-ASCII
    byte (``"_\\346\\270\\254.bat"``, per ``core.quotePath``), the caller's
    suffix and ``is_file()`` checks miss it, and a staged violation reads as
    clean. Paths are decoded with ``surrogateescape`` so a non-UTF-8 name
    still round-trips to the file on disk.

    ⛔ Raises ``DiffScanError`` on a non-zero git exit or a timeout. It never
    returns ``[]`` for a failed scan — that is the #1987 shape, where "could
    not measure" and "measured, nothing found" became the same output.
    """
    cmd = ["git", "diff", "--name-only", "-z", "--diff-filter=d", base]
    if pathspecs:
        cmd += ["--", *pathspecs]
    try:
        result = subprocess.run(
            cmd, capture_output=True, cwd=str(cwd), check=True,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or b"").decode("utf-8", "replace").strip()
        detail = stderr or f"exit {e.returncode}"
        raise DiffScanError(
            f"`git diff` against '{base}' failed, so the diff scan could not "
            f"run: {detail}"
        ) from e
    except subprocess.TimeoutExpired as e:
        raise DiffScanError(
            f"`git diff` against '{base}' timed out after {timeout}s, so the "
            f"diff scan could not run"
        ) from e
    names = result.stdout.decode("utf-8", "surrogateescape").split("\0")
    return [name for name in names if name]


_HUNK_HEADER_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,(\d+))?\s+@@")


def _parse_unified_zero_diff(diff_text: str) -> list:
    """Parse `git diff --unified=0` output and return added lines with line numbers."""
    added = []
    current_lineno = None
    for line in diff_text.splitlines():
        if line.startswith("@@"):
            m = _HUNK_HEADER_RE.match(line)
            current_lineno = int(m.group(1)) if m else None
            continue
        if current_lineno is None:
            continue
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added.append((current_lineno, line[1:]))
            current_lineno += 1
        elif line.startswith("-"):
            pass  # deleted lines don't advance new-file line counter
        else:
            current_lineno += 1  # context line — guard for non-unified=0
    return added


def get_diff_added_lines(file_path: Path, base: str) -> list:
    """Return ``[(line_no, content), ...]`` for lines ADDED in current diff vs ``base``.

    Parses ``git diff --unified=0`` hunks. Existing (unchanged) lines and
    removed (``-``) lines are not returned. ``line_no`` is the line number
    in the *current* (post-diff) file, suitable for citing in lint errors.

    Returns ``[]`` if the file is identical to base. Returns all file lines
    if the file is newly added in this diff (no base version).
    """
    if file_path.is_absolute():
        try:
            rel = file_path.relative_to(REPO_ROOT)
        except ValueError:
            rel = file_path
    else:
        rel = file_path
    result = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", base, "--", str(rel)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(REPO_ROOT), check=True, timeout=30,
    )
    return _parse_unified_zero_diff(result.stdout)


# PR-body bypass tag matcher per lint-policy.md §4. CI workflows pass
# ${{ github.event.pull_request.body }} via env var or file flag.
#
# ⛔ Only what a reviewer reads as a live block on the PR page counts (#4442),
# and "what is visible" is answered by GitHub's own Markdown library, not by
# a second parser that approximates it. Regex blacklists (round 1) and a
# CommonMark token walk (rounds 2-4) each disagreed with GitHub on new
# shapes — an unclosed `<!--` inside an HTML block, an unreferenced footnote
# definition, text joined across `<br>` — and that class has no end while
# two parsers are involved. So: cmark-gfm (the `cmarkgfm` binding, GitHub's
# extensions plus footnotes, raw HTML kept) renders the body, and the
# standard-library HTML parser walks the result. The block must be two
# adjacent lines of a TOP-LEVEL <p> (only <details> may wrap it); anything
# the HTML hides (comments, attributes, hidden / template / struck / pre
# content, footnotes) never counts, and HTML that does not parse cleanly
# (a construct still open at the end, an unbalanced tag) grants nothing.
_BYPASS_TAG_LINE_RE = re.compile(r"bypass-lint:[ \t]*(?P<lint_name>[\w-]+)[ \t]*", re.IGNORECASE)
_BYPASS_REASON_LINE_RE = re.compile(r"reason:[ \t]*(?P<reason>.*)", re.IGNORECASE)
# A placeholder is ONE angle-bracket span and nothing else, once code
# backticks, surrounding blanks and trailing punctuation are taken off:
# `<why ...>`, `<理由>`, "`<why>`.", "<>=30 words>" (the shape the tools'
# own templates printed). `<changeme> is the documented value` is a reason.
_PLACEHOLDER_RE = re.compile(r"<[^<>]*>|<>=?[^<>]*>")
_TRAILING_PUNCT = " \t.,;:!?。，；：！？、"
# A reason must show the reader at least one glyph. This is an allowlist,
# not a list of invisible characters (that list has no end, #4442 round 5):
# format characters (category Cf: zero widths, soft hyphen, bidi controls)
# are dropped, and what is left must hold a letter, digit, punctuation or
# symbol (L*, N*, P*, S*) other than the few that fonts draw blank.
_SHOWN_CATEGORIES = ("L", "N", "P", "S")
_BLANK_GLYPHS = frozenset("\u115f\u1160\u3164\uffa0\u2800")
_GFM_EXTENSIONS = ("table", "autolink", "tagfilter", "strikethrough", "tasklist")
# Elements whose content a reader does not see as live prose.
_INVISIBLE_TAGS = frozenset({"script", "style", "template", "textarea", "title",
                             "del", "s", "strike", "pre"})
# Elements that only change how text looks: a tag line may be wrapped in
# them (`**bypass-lint:** x`) and still reads as one line. Any other element
# inside a line (inline HTML such as <span>, an image, a link, code) cuts it.
_FORMAT_TAGS = frozenset({"strong", "em", "b", "i"})
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input",
                        "link", "meta", "param", "source", "track", "wbr"})


class _MarkupAnomaly(ValueError):
    """The rendered HTML does not parse cleanly; visibility is undecidable."""


def _render_gfm(pr_body: str) -> str:
    """``pr_body`` rendered the way GitHub renders a PR description, before
    its sanitizer. Raises ImportError when cmarkgfm is not installed."""
    import cmarkgfm
    from cmarkgfm.cmark import Options
    options = (Options.CMARK_OPT_UNSAFE | Options.CMARK_OPT_FOOTNOTES
               | Options.CMARK_OPT_GITHUB_PRE_LANG)
    return cmarkgfm.markdown_to_html_with_extensions(
        pr_body, options=options, extensions=list(_GFM_EXTENSIONS))


class _TopLevelLines(HTMLParser):
    """Collects the visible lines of every top-level <p>.

    ``paragraphs`` is ``[[line, ...], ...]``; a line is a list of items:
    ``("text", s, plain)`` — visible text, ``plain`` when only format
    elements sit between it and the <p> — or ``("cut", mark)`` where an
    element, comment or hidden content interrupts the line (``mark`` is a
    backtick for <code>, else empty)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list = []  # [(tag, invisible)]
        self.paragraphs: list = []
        self._para = None  # stack depth of the open top-level <p>
        self._after_br = False
        self.anomaly = ""
        # Paragraphs (by index) with a "$" in their text, shown or hidden, or
        # in a comment: GitHub's math pass works on the Markdown source.
        self.dollar: set = set()

    def _note_dollar(self, text: str) -> None:
        if self._para is not None and "$" in text:
            self.dollar.add(len(self.paragraphs) - 1)

    def _line(self) -> list:
        return self.paragraphs[-1][-1]

    def _cut(self, mark: str = "") -> None:
        if self._para is not None:
            self._line().append(("cut", mark))
            self._after_br = False

    def handle_starttag(self, tag, attrs):
        names = {name for name, _ in attrs}
        # Footnotes need no rule of their own: cmark-gfm drops unreferenced
        # ones and puts the rest in <section><ol><li>, never a top-level <p>.
        invisible = tag in _INVISIBLE_TAGS or "hidden" in names
        if self._para is not None:
            if tag == "br" and not invisible:
                self.paragraphs[-1].append([])
                self._after_br = True
            elif invisible or tag not in _FORMAT_TAGS:
                self._cut("`" if tag == "code" and not invisible else "")
        elif (tag == "p" and not invisible
              and all(t == "details" and not inv for t, inv in self.stack)):
            self._para = len(self.stack)
            self.paragraphs.append([[]])
            self._after_br = False
        if tag not in _VOID_TAGS:
            self.stack.append((tag, invisible))

    def handle_startendtag(self, tag, attrs):
        # `<span/>` opens a span in HTML; only void elements are complete.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in _VOID_TAGS:
            self._cut()
            return
        if not self.stack or self.stack[-1][0] != tag:
            self.anomaly = self.anomaly or f"unbalanced </{tag}>"
            return
        _, invisible = self.stack.pop()
        if self._para is not None and len(self.stack) == self._para:
            self._para = None
        elif invisible or tag not in _FORMAT_TAGS:
            self._cut("`" if tag == "code" and not invisible else "")

    def handle_data(self, data):
        self._note_dollar(data)
        if self._para is None or any(inv for _, inv in self.stack):
            return
        plain = all(t in _FORMAT_TAGS for t, _ in self.stack[self._para + 1:])
        if self._after_br and data.startswith("\n"):
            data = data[1:]  # cmark writes a hard break as "<br />\n"
        self._after_br = False
        for i, piece in enumerate(data.split("\n")):
            if i:
                self.paragraphs[-1].append([])
            if piece:
                self._line().append(("text", piece, plain))

    def handle_comment(self, data):
        self._note_dollar(data)
        self._cut()

    def handle_decl(self, decl):
        self._cut()

    def handle_pi(self, data):
        self._cut()

    def unknown_decl(self, data):
        self._cut()


def _top_level_parse(pr_body: str) -> "_TopLevelLines":
    """The finished walker over ``pr_body``'s rendered HTML. Raises
    ImportError without cmarkgfm, _MarkupAnomaly on HTML that does not
    parse cleanly."""
    parser = _TopLevelLines()
    parser.feed(_render_gfm(pr_body))
    if parser.rawdata.strip():
        raise _MarkupAnomaly(f"markup left open at the end: {parser.rawdata.strip()[:40]!r}")
    if parser.anomaly:
        raise _MarkupAnomaly(parser.anomaly)
    if parser.stack:
        raise _MarkupAnomaly(f"<{parser.stack[-1][0]}> never closed")
    return parser


def _top_level_paragraphs(pr_body: str) -> list:
    """Item lines (see _TopLevelLines) of every top-level paragraph.
    Raises like _top_level_parse."""
    return _top_level_parse(pr_body).paragraphs


def _render_line(line) -> str:
    return "".join(item[1] for item in line)


def top_level_paragraph_lines(pr_body: str) -> List[List[str]]:
    """The lines of every top-level paragraph of ``pr_body`` as a reader
    sees them (inline code keeps its backticks), one list per paragraph.
    Raises like _top_level_paragraphs."""
    return [[_render_line(line) for line in para] for para in _top_level_paragraphs(pr_body)]


def _tag_line_text(line):
    """The line's text if it is plain visible text only; else None. Text is
    never joined across a cut: `bypass-<br>lint:` is not a tag."""
    if not line or any(item[0] != "text" or not item[2] for item in line):
        return None
    return "".join(item[1] for item in line)


def _reason_line_text(line):
    """The rendered line if ``reason:`` sits whole in the text that opens it,
    before any cut; else None.

    That text needs no plainness check of its own: it is plain whenever the
    line above passed _tag_line_text. A non-format element still open at the
    start of this line was opened either on the tag line, leaving a cut
    there, or before it, leaving the tag line not plain (#4442 round 5: a
    second check here could never fail alone, so no test could pin it)."""
    head = ""
    for item in line:
        if item[0] != "text":
            break
        head += item[1]
    if not head.lstrip().lower().startswith("reason:"):
        return None
    return _render_line(line)


def _drop_format_chars(text: str) -> str:
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def _shows_a_glyph(text: str) -> bool:
    return any(unicodedata.category(c)[0] in _SHOWN_CATEGORIES and c not in _BLANK_GLYPHS
               for c in text)


def _is_placeholder(reason: str) -> bool:
    """True when the reason shows the reader nothing (no glyph, see
    _SHOWN_CATEGORIES) or only an angle-bracket placeholder."""
    core = reason.replace("`", "").strip().rstrip(_TRAILING_PUNCT).strip()
    return not _shows_a_glyph(core) or bool(_PLACEHOLDER_RE.fullmatch(core))


def bypass_template(lint_name: str, why: str) -> str:
    """The bypass block a tool prints for the operator to paste into the PR
    description: both lines at column 1, a blank line on either side. An
    indented copy would be a Markdown code block, which parse_bypass_tag
    does not read (#4442) — so no tool hand-writes this block."""
    return f"\n\nbypass-lint: {lint_name}\nreason: <{why}>\n\n"


def parse_bypass_tag(pr_body, lint_name: str):
    """Return the bypass reason if ``pr_body`` contains a valid ``bypass-lint:
    <lint_name>`` block, else None.

    Spec from lint-policy.md §4: in a top-level paragraph, one line is
    exactly ``bypass-lint: <name>`` and the next line of the same paragraph
    is ``reason: <text>``, the text on that line and not only an
    ``<angle-bracket placeholder>`` and showing at least one glyph (see
    _SHOWN_CATEGORIES). A paragraph with a ``$`` in its text or comments never counts:
    GitHub may typeset it as math. Optional ``issue: #NN`` after. The
    label, name and ``reason:`` match case-insensitively.

    Fail-closed, with the cause on stderr — never a regex fallback: without
    cmarkgfm nothing is visible, and a body whose rendered HTML does not
    parse cleanly grants no bypass.
    """
    if not pr_body:
        return None
    try:
        parsed = _top_level_parse(pr_body)
    except ImportError as exc:
        print(f"WARN: bypass-lint ignored — cmarkgfm is not installed ({exc}); "
              "install it with -c requirements/ci-constraints.txt", file=sys.stderr)
        return None
    except _MarkupAnomaly as exc:
        if "bypass-lint" in pr_body.lower():
            print(f"WARN: bypass-lint ignored — the PR description's HTML does not "
                  f"parse cleanly ({exc}); close every HTML tag and comment",
                  file=sys.stderr)
        return None
    for index, lines in enumerate(parsed.paragraphs):
        if index in parsed.dollar:
            # GitHub typesets `$…$` / `$$…$$` as math on the PR page and
            # cmark-gfm does not, so what this paragraph shows is unknown.
            if any("bypass-lint" in _render_line(line).lower() for line in lines):
                print("WARN: bypass-lint ignored in a paragraph that contains \"$\" — "
                      "GitHub may render it as math; keep the block in its own "
                      "paragraph without \"$\"", file=sys.stderr)
            continue
        for tag_line, reason_line in zip(lines, lines[1:]):
            tag = _BYPASS_TAG_LINE_RE.fullmatch((_tag_line_text(tag_line) or "").strip())
            if not tag or tag.group("lint_name").lower() != lint_name.lower():
                continue
            m = _BYPASS_REASON_LINE_RE.fullmatch((_reason_line_text(reason_line) or "").strip())
            if not m:
                continue
            reason = _drop_format_chars(m.group("reason")).strip()
            if not _is_placeholder(reason):
                return reason
    return None
