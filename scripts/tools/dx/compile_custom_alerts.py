#!/usr/bin/env python3
"""Compile Custom Alert recipes → rule-packs/rule-pack-custom-alerts.yaml.

ADR-105 §3 (#741). ONE vectorised `group_left` rule set per
shape (rule count = shape count, NOT per-tenant fan-out — preserves the
rule-pack O(M) invariant). Tenants never write PromQL.

The pack is the exporter's, not this script's (#3229): `da-guard
compile-custom-alerts` judges every tenant's `_custom_alerts` as the exporter
serves it (the entries served-values lists), computes each recipe_id, and
emits the rules — the served entries plus the switched-off ones (a rule ready
for when the tenant switches one back on). This script runs it
(`_lib_tenant_values.load_custom_alert_pack`), serialises the pack, and owns
the I/O guards below. An entry the exporter does not serve gets no rule and a
stderr line. da-guard is required (`$DA_GUARD_BINARY`, or `da-guard` on PATH;
`scripts/ops/with_da_binaries.sh` builds one); without it, exit 2.

The generated pack flows through the EXISTING fan-out unchanged (both glob
`rule-pack-*.yaml`): generate_rulepack_configmaps.py → configmap, and
operator_generate.py → PrometheusRule CRD.

Source of declarations (`--config-dir`): defaults to the LIVE exporter tree
`components/threshold-exporter/config/conf.d` — the same canonical source every
gate (Makefile `custom-alerts-compile*` / pre-commit / CI) pins explicitly, and
the tree the committed pack is compiled from. The source MUST be the
conf.d the exporter serves, or recipe_id will not match emit. The docs example
tree (`rule-packs/recipes/examples/conf.d/`) stays reachable via `--config-dir`.

Destination (`--out`): **required to write** (#1582). It is NOT derived from
`--config-dir` — the default below is anchored on the repository — so a compile of
some other tree used to land on this repo's shipped pack. Measured on the example
tree named above: 7016 -> 42302 bytes, 11 rules -> 65, at rc=0. It is not silent —
the write prints `_net_rule_change_note`, which names all 8 rules it removed — but
nothing about it is blocking, and `cwd` isolation does not help either because the
default is `__file__`-anchored. `--check` still defaults: it compares, not writes.

`--check` regenerates in memory and SEMANTICALLY compares against the committed
pack (via _rulepack_sync), so a stale / hand-edited pack is a hard failure.

⛔ A compile that produces NOTHING will not overwrite a pack that has rules
(`--allow-empty` to override, refused while declarations go unserved). A source
file the compiler stops seeing — renamed, moved, or a name its discovery does not
match — is indistinguishable from "the last recipe was removed" at this layer, and
the write is irreversible in the working tree. See `_erases_committed_rules`.

⛔ Nor will a compile overwrite rules it cannot produce because this da-tools
does not know the declaration behind them (an unknown recipe or field):
`_unsupported_losses`. `--check` says so instead of advising a regenerate.

⚠️ What those guards do NOT cover, measured rather than assumed:
  * **Partial loss.** Three tenants, rename one file: rc=0 and that tenant's rules
    are simply absent. `--check` still catches it as drift, and now names what
    regenerating would remove (`_rules_regenerating_would_drop`) — but nothing
    refuses the write.
  * **No pack, no baseline.** The comparison is against the pack on disk, so a
    first compile — a greenfield tree, a fresh `--out`, a deleted pack — has
    nothing to compare and writes whatever it got. Only the zero-shape warning
    speaks up there.
  * **The library entry point.** `build_pack()` has no guard at all; callers that
    import this module and render themselves (recipe-preview) bypass everything here.

Exit codes:
    0  wrote file / in sync (--check)
    1  drift detected (--check) / refused to erase the committed pack, or rules
       this da-tools does not know the declarations of (write)
    2  error (no --out on a write, missing source, no da-guard, a tree the
       exporter rejects as a whole or whose /metrics cannot be gathered, two
       shapes on one recipe_id, …)
"""
from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path
from typing import List

import yaml

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "lint"))
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _rulepack_sync as sync  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import find_project_root  # noqa: E402  (#2852)
from _lib_io import safe_label  # noqa: E402  (#1538 output-layer escaping; #3276)
from _lib_paths import classify_path  # noqa: E402  (#3276)
from _lib_io import (  # noqa: E402  (#1789; #3982: the artifact entry)
    check_repo_artifact, exit_on_output_write_error, write_repo_artifact)
from _lib_validation import artifact_file_type  # noqa: E402  (#3982)

try:
    from _lib_compat import try_utf8_stdout  # noqa: E402
except Exception:  # pragma: no cover
    def try_utf8_stdout() -> None:  # type: ignore
        pass

import _lib_tenant_values as tv  # noqa: E402


DEFAULT_CONFIG_REL = "components/threshold-exporter/config/conf.d"
OUT_REL = "rule-packs/rule-pack-custom-alerts.yaml"


#: #4225: outside a scripts/tools tree — the da-tools image — the command a
#: reader can paste is the image's, never a repository path.
IMAGE_COMMAND = "da-tools compile-custom-alerts"


def _repo_root() -> "Path | None":
    """This tree's root, never an enclosing project's (#2852).

    The nearest ancestor with a ``.git`` used to decide it, so a copy without
    one (vendored, ``git archive``) took the OUTER project's conf.d as the
    default input and its pack as the ``--check`` target. None outside a
    ``scripts/tools`` tree, e.g. the recipe-preview image, which calls
    ``build_pack`` / ``_render`` and never ``main``.
    """
    return find_project_root(_THIS_DIR)


class _BlockDumper(yaml.SafeDumper):
    """Emit multiline strings as `|` block scalars for readable PromQL exprs."""


def _str_representer(dumper: yaml.Dumper, data: str):
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_BlockDumper.add_representer(str, _str_representer)


def build_pack(config_dir, binary=None, timeout=tv.DEFAULT_TIMEOUT) -> "tv.CustomAlertPack":
    """The custom-alert rule pack for the conf.d tree at `config_dir`, as
    `da-guard compile-custom-alerts` compiles it. Raises what
    `tv.load_custom_alert_pack` raises."""
    return tv.load_custom_alert_pack(config_dir, binary=binary, timeout=timeout)


def _not_served_count(pack: "tv.CustomAlertPack") -> int:
    """How many things the source declares that the exporter serves none of:
    entries it rejects or drops, lists that do not decode. (A file its load
    skips or cannot read is refused before this is counted.)"""
    return len(pack.not_compiled) + len(pack.block_errors)


_NOTICE_TENANT_SAMPLE = 10   # max tenant names per lifecycle notice (CI-log readability)


def _summarize_tenants(tenants) -> str:
    """`<count> tenant(s) (<=N names[, and M more])` for a lifecycle notice line.

    A deprecated/eol SHARED recipe can be declared by hundreds of tenants (sharing
    is the whole point of vectorization); joining them all makes a multi-kilobyte
    single-line CI warning that some log collectors truncate mid-line. Lead with
    the actionable COUNT, then a bounded sample of names. Full per-tenant
    enumeration belongs in a metric/dashboard, not a log line.
    """
    names = sorted(tenants)
    shown = ", ".join(names[:_NOTICE_TENANT_SAMPLE])
    if len(names) > _NOTICE_TENANT_SAMPLE:
        shown += f", and {len(names) - _NOTICE_TENANT_SAMPLE} more"
    return f"{len(names)} tenant(s) ({shown})"


def lifecycle_notices(lifecycle) -> List[str]:
    """One notice per non-active recipe in use (ADR-105 §8), naming its
    tenants (`tv.LifecycleUse`, da-guard's). Deprecated / eol recipes keep
    compiling (no silent alert loss); the write-side eol rejection lives in
    tenant-api."""
    notices: List[str] = []
    for use in lifecycle:
        tail = ("migrate away — it still compiles." if use.status == "deprecated"
                else "existing declarations still compile, but new tenant-api "
                     "writes using it are rejected until SRE clears the status.")
        notices.append(f"recipe {use.recipe!r} is {use.status}: "
                       f"{_summarize_tenants(use.tenants)}; {tail}")
    return notices


_RECORD_LINE = re.compile(r"^(?P<indent>\s*)- record: (?P<name>\S+)$")


def _with_declarations(body: str, declarations: "dict[str, str]") -> str:
    """*body* with each declaration as a comment line directly above the rule
    it names — where check_cluster_identity.py reads a
    `# da_cluster: tenant-wide …` declaration (a rule has no field for one).
    A declaration naming a rule the pack does not record is an error: it
    would otherwise be dropped without a word."""
    if not declarations:
        return body
    out, placed = [], set()
    for line in body.split("\n"):
        m = _RECORD_LINE.match(line)
        if m and m["name"] in declarations:
            out.append(f"{m['indent']}# {declarations[m['name']]}")
            placed.add(m["name"])
        out.append(line)
    missing = sorted(set(declarations) - placed)
    if missing:
        raise ValueError(f"declaration(s) for rule(s) the pack does not record: {missing}")
    return "\n".join(out)


# The pack's header records what compiled it (#4276 follow-up): a recipe_id
# names a shape, not the rules compiled from it, so a pack an older da-tools
# compiled keeps that compiler's meaning with nothing else in it to say so.
# The version is for a human (support, "which da-tools wrote this"); the
# semantics level (config.CustomAlertSemantics, reported by da-guard) is what
# `--check` compares. The version line is left out of the byte comparison: a
# da-tools release that changes no rule must not make every pack drift.
_COMPILER_LINE = re.compile(r"# Compiler: da-guard (?P<version>\S+)")
_SEMANTICS_LINE = re.compile(r"# Custom-alert semantics: (?P<level>\d+)(?: .*)?")


def _render(groups: List[dict], regenerate: str = "make custom-alerts-compile",
            declarations: "dict[str, str] | None" = None,
            compiler: "tuple[str, int] | None" = None) -> str:
    """The pack as written: header + groups. *regenerate* is the command the
    header tells a reader to run (`_regenerate_command`): the shipped pack's
    make target by default, another file's own command otherwise (#3679).
    *declarations* is the pack's `declarations` (`_with_declarations`).
    *compiler* is (da-guard version, semantics level) as da-guard reported
    them; None (a preview's scratch pack) writes no such lines."""
    header = (
        "# ============================================================\n"
        "# custom-alerts Rule Pack — Tenant-authored declarative alerts\n"
        "# GENERATED from _custom_alerts declarations by\n"
        "# scripts/tools/dx/compile_custom_alerts.py — DO NOT EDIT.\n"
        f"# Run `{regenerate}` after editing the conf.d `_custom_alerts` it compiles.\n"
        "# Rule count = SHAPE count (vectorized, not per-tenant; ADR-105 §4).\n"
    )
    if compiler is not None:
        version, level = compiler
        header += (
            f"# Compiler: da-guard {version}\n"
            f"# Custom-alert semantics: {level} (recompile a pack below the "
            f"compiler's level; its rules carry an older meaning)\n"
        )
    header += "# ============================================================\n"
    body = yaml.dump(
        {"groups": groups},
        Dumper=_BlockDumper,
        sort_keys=False, default_flow_style=False, allow_unicode=True, width=10_000,
    )
    return header + _with_declarations(body, declarations or {})


def _committed_rules(out_path: Path) -> dict:
    """Rules already in the pack at *out_path*, in the same identity form `--check` uses.

    ⚠️ An unreadable / malformed pack answers {} ON PURPOSE, not by accident. This
    function exists to protect content that is there; a pack that cannot be parsed
    has no content to protect, and regenerating it is the repair. Raising here would
    turn "your committed pack is corrupt" into "the compiler no longer runs", i.e. it
    would take away the only way out.

    ⛔ …but only a pack that cannot be READ is that. #3206: the pack is read the
    way Prometheus' rule loader reads it (da-read); a pack the loader refuses
    is the corrupt pack above. No da-read to ask is not — answering {} then
    turned `--check` into "drifted" and disarmed the erase guard, both without
    a word — so that raises (`ConsumerReadError`, naming the binary).
    """
    if not out_path.exists():
        return {}
    cr = sync._consumer_read()
    try:
        return sync._extract(sync._groups_from_rulepack(out_path))
    except cr.InputRefused:
        return {}
    except cr.ConsumerReadError:
        raise
    except Exception:
        return {}


def _header_lines(text: str) -> List[str]:
    """The pack's leading comment block (the header `_render` writes)."""
    lines = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        lines.append(line)
    return lines


def recorded_compiler(text: str) -> "tuple[str | None, int | None]":
    """(da-guard version, semantics level) the pack's header records; None for
    a part it does not record (a pack compiled before the header had them)."""
    version = level = None
    for line in _header_lines(text):
        if m := _COMPILER_LINE.fullmatch(line):
            version = m["version"]
        elif m := _SEMANTICS_LINE.fullmatch(line):
            level = int(m["level"])
    return version, level


def semantics_verdict(text: str, current: int) -> "tuple[str, str] | None":
    """None when the pack's recorded semantics level is *current*; else
    ("older" | "newer", why). A pack that records no level is older: every
    compiler that writes the line writes level >= 1."""
    version, level = recorded_compiler(text)
    by = f"da-guard {version}" if version else "a da-tools that did not record its version"
    if level is None:
        return ("older", f"the pack records no custom-alert semantics level (compiled by {by}); "
                         f"this compiler is at level {current}, so a recipe_id in it may compile "
                         f"to rules with another meaning now — recompile it with this da-tools")
    if level < current:
        return ("older", f"the pack was compiled at custom-alert semantics {level} (by {by}); "
                         f"this compiler is at {current}: the same recipe_id now compiles to rules "
                         f"with another meaning — recompile it with this da-tools")
    if level > current:
        return ("newer", f"the pack was compiled at custom-alert semantics {level} (by {by}), "
                         f"newer than this compiler's {current}: this da-tools is older than the "
                         f"one that wrote it")
    return None


def _without_compiler_line(text: "str | None") -> "str | None":
    """*text* without its header's `# Compiler:` line (see _COMPILER_LINE)."""
    if text is None:
        return None
    head = len(_header_lines(text))
    lines = text.split("\n")
    return "\n".join(line for i, line in enumerate(lines)
                     if not (i < head and _COMPILER_LINE.fullmatch(line)))


def _committed_text(out_path: Path) -> "str | None":
    """The pack's text as `read_text` gives it (universal newlines, so a CRLF
    checkout compares equal), or None when it cannot be read."""
    try:
        return out_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _erases_committed_rules(produced: dict, committed: dict) -> bool:
    """True when writing *produced* would leave the pack with none of its rules.

    ⛔ THE PREDICATE IS "PRODUCED NOTHING", NOT "PRODUCED FEWER". Losing SOME rules
    is a legitimate everyday edit (a tenant retires one recipe), so gating on any
    shrink would fail-red on ordinary work and the guard would be removed. Losing
    ALL of them is the shape that means the compiler saw an empty source — which a
    rename, a move, or a filename its discovery does not match produces just as
    readily as a genuine "the last recipe is gone".

    ⚠️ NOT GUARDED, on purpose and measured: partial loss. Renaming one of three
    tenant files still drops that tenant's alerts silently through this path
    (measured: rc=0, `Compiled 2 shape(s)`, that tenant's rules simply absent).
    `_rules_regenerating_would_drop` is what makes that visible in the message;
    this predicate deliberately does not fire on it.

    ⚠️ NOT GUARDED, and this one is structural: *committed* is read from the pack
    on disk, so when there is no pack there is no baseline and nothing fires. A
    first compile of a tree whose declarations the loader cannot see writes an
    empty pack and every downstream gate agrees with it. `_render_write_summary`
    is the only thing that speaks up in that case, and it only warns.
    """
    return bool(committed) and not produced


def _rules_regenerating_would_drop(produced: dict, committed: dict) -> set:
    """Rule identities the committed pack has that this compile did NOT produce.

    ⛔ THIS IS A DISCLOSURE, NOT A GATE, and the difference is the whole design.
    Regenerating is the right answer to ordinary drift, so a message that forbade
    it whenever anything disappeared would be wrong far more often than right —
    an edited recipe legitimately retires its old rule identity. What is NOT
    acceptable is telling someone to regenerate without saying what regenerating
    removes: measured on a three-tenant tree, renaming one file made `--check` red
    with the plain "run the compiler" remedy, and following it dropped that
    tenant's alerts from the pack, the ConfigMaps and the CRD with rc=0 and every
    gate green. Naming the casualties costs nothing and is always true.
    """
    return set(committed) - set(produced)


def _unsupported_losses(pack: "tv.CustomAlertPack", produced: dict, committed: dict) -> list:
    """`(entry, its rules)` for each declaration this da-tools does not know
    (an unknown recipe, field or enum value) that may be what the pack on disk
    has rules for, rules this compile would remove.

    Such an entry is a misspelling or was written for a newer da-tools, and the
    rules in the pack say which is likelier: a newer one compiled them. Dropping
    them is a limit of this compiler, not drift of the pack, so it is refused
    where an ordinary partial loss is only disclosed. A compiled rule is found by
    the `<recipe>__<metric>__` its recipe_id starts with: the rest depends on
    what this build does not know, and a rule names no tenant. So an entry the
    pack has no such rule for (a misspelt recipe, a new metric) blocks nobody
    else's compile, and one that shares both with a rule retired in the same
    change does; the refusal lists the rules, so the reader can tell."""
    dropped = _rules_regenerating_would_drop(produced, committed)
    out = []
    for e in pack.not_compiled:
        if not (e.unsupported and e.recipe and e.metric):
            continue
        # `<group>::<kind>::<name>` (_rulepack_sync), the name as the compiler
        # writes it: Custom_<id>, custom:<id>:… or custom:<what>:<id>.
        prefix = re.compile(r"[^:]+::(?:alert::Custom_|record::custom:(?:[a-z]+:)?)"
                            rf"{re.escape(e.recipe)}__{re.escape(e.metric)}__")
        rules = sorted(ident for ident in dropped if prefix.match(ident))
        if rules:
            out.append((e, rules))
    return out


def _unsupported_losses_text(losses: list) -> str:
    return "".join(
        f"     tenant={safe_label(e.tenant)} _custom_alerts[{e.index}] "
        f"name={safe_label(e.name)!r}: {safe_label(e.reason)}\n"
        + "".join(f"       −{ident}\n" for ident in rules) for e, rules in losses) + (
        "   Correct the declaration, or compile with the da-tools it was written for. "
        "To retire the rules listed, delete the declaration first.")


def _net_rule_change_note(produced: dict, committed: dict) -> str:
    """What regenerating changes, as −removed / +added — empty when nothing goes.

    ⛔ THE `+ADDED` HALF IS WHAT MAKES THIS READABLE INSTEAD OF NOISE. A rule identity
    encodes the window, the metric and the operator, so an ordinary `window: 5m -> 10m`
    retires four identities and creates four — and a note that reported only the four
    removals was, measured, WORD-FOR-WORD IDENTICAL to the note for a tenant whose file
    had genuinely vanished. A disclosure that cannot tell the everyday case from the
    one that matters gets skimmed past, and then it is not a disclosure. −4 / +4 and
    −4 / +0 are distinguishable at a glance.
    """
    dropped = _rules_regenerating_would_drop(produced, committed)
    if not dropped:
        return ""
    added = set(produced) - set(committed)
    lines = [f"   ⚠ Regenerating: −{len(dropped)} rule(s) the pack has, +{len(added)} it does not.\n"]
    if not added:
        lines.append("     Nothing replaces them — this is a net loss of coverage.\n")
    lines.extend(f"       −{ident}\n" for ident in sorted(dropped))
    lines.append("     If you did not mean to retire those, find out why the compiler no "
                 "longer produces them before regenerating.\n")
    return "".join(lines)


def _rerun_command(args) -> str:
    """A command the reader can paste, carrying the arguments THEY used.

    ⛔ NAMING A BARE FLAG IS NOT AN ESCAPE HATCH. The documented way to run this
    compiler is `make custom-alerts-compile`, whose recipe takes no arguments — so
    "re-run with --allow-empty" is not something the person who hit this can do.
    Either they abandon the documented path and reconstruct the invocation from
    memory, or they hard-wire the flag into the Makefile target, which turns the
    guard off for everyone. Printing the whole command removes that fork.
    """
    # ⛔ THE INTERPRETER AND THE SCRIPT ARE RESOLVED, NOT SPELLED. `python` is the
    # Microsoft Store stub on a stock Windows host (exit 49, no output), every caller
    # in this repo says `python3`, and a repo-relative script path only works from the
    # repo root. Measured on all three: the printed line failed rc=2 or 49.
    parts = ([IMAGE_COMMAND] if _repo_root() is None
             else [_shell_quote(sys.executable), _shell_quote(Path(__file__).resolve())])
    if args.config_dir:
        parts.append(f"--config-dir {_shell_quote(args.config_dir)}")
    # ⛔ THE TARGET IS ECHOED, NEVER INVENTED (#1582). Three cases, and the third is
    # the one that made this function dangerous:
    #
    #   --out given                  -> echo it. The reader chose the target.
    #   --out absent, --config-dir absent -> echo the repo default. That IS the pack
    #                                   `--check` just compared against, and emptying
    #                                   it is the legitimate "the last recipe really
    #                                   was removed" flow.
    #   --out absent, --config-dir GIVEN  -> ⛔ NAME NOTHING. `--check` compared the
    #                                   tree they named against THIS repo's shipped
    #                                   pack, so "write the empty pack" is not a
    #                                   remedy for anything they did.
    #
    # ⚠️ Measured, and it is why this branch exists: an earlier version of this change
    # filled the third case in with the repo default "so the reader can see which pack
    # they are about to empty". Blind review pasted the resulting line verbatim —
    # rc=0, shipped pack 7016 -> 447 bytes. Before that version the line carried no
    # `--out` at all and the new write gate refused it; naming the default converted a
    # command the gate would have BLOCKED into one that works and destroys.
    if args.out:
        parts.append(f"--out {_shell_quote(args.out)}")
    elif not args.config_dir and _repo_root() is not None:
        parts.append(f"--out {_shell_quote(_repo_root() / OUT_REL)}")
    else:
        return ""  # no offer: see the third case above
    parts.append("--allow-empty")
    return " ".join(parts)


def _shown_path(out_path: Path, repo: "Path | None") -> Path:
    """*out_path* repo-relative when it is inside the repo, else as given.

    `relative_to` raises ValueError for an --out outside the repo (or on another
    drive on Windows); without the fallback the success line would crash AFTER
    the file was written."""
    try:
        return out_path.relative_to(repo) if repo is not None else out_path
    except ValueError:
        return out_path


def _regenerate_command(out_path: Path, config_dir: Path, repo: "Path | None") -> str:
    """The command that rewrites *out_path* from *config_dir* (#3679): what the
    drift message prescribes and what the pack's header says.

    ⛔ THE COMPARED FILE DECIDES, NOT THE SHIPPED ONE. `--check --out X` compares
    against X (the runtime canary's compiled bundle is one), and telling that
    reader to run `make custom-alerts-compile` rewrites a different file and
    leaves X red. The shipped pack keeps its documented make target.

    ⛔ DERIVED FROM THE RESOLVED PATHS, NEVER FROM HOW THEY WERE SPELLED. The
    header is part of the file `--check` compares byte for byte, and the writer
    (`$(CURDIR)/…`, absolute) and the checkers (relative) spell the same file
    differently; inside the repo both become repo-relative, so they agree. The
    command runs from the repo root, through the wrapper that builds da-guard,
    so it pastes on any checkout — never this process's interpreter path."""
    def shown(p: Path) -> str:
        if repo is not None:
            try:
                return Path(p).resolve().relative_to(repo.resolve()).as_posix()
            except ValueError:
                pass
        # Outside the repo: absolute, since the command runs from the repo
        # root and a relative spelling would name another file there.
        return str(Path(p).resolve())

    if repo is not None and shown(out_path) == OUT_REL:
        return "make custom-alerts-compile"
    if repo is None:
        return (f"{IMAGE_COMMAND} --config-dir {_shell_quote(shown(config_dir))} "
                f"--out {_shell_quote(shown(out_path))}")
    return (f"bash scripts/ops/with_da_binaries.sh python3 scripts/tools/dx/compile_custom_alerts.py "
            f"--config-dir {_shell_quote(shown(config_dir))} --out {_shell_quote(shown(out_path))}")


def _header_command(out_path: Path, config_dir: Path, repo: "Path | None") -> str:
    """The command the pack's header names: `_regenerate_command` when both
    paths are in the repo (the shipped pack, the runtime canary), else a
    placeholder. ⛔ The header is OUTPUT: a temp tree's path in it would make
    two compiles of the same declarations differ by where they were written,
    which is what tests/shared/test_reserved_key_probes.py compares."""
    cmd = _regenerate_command(out_path, config_dir, repo)
    if repo is not None and all(Path(p).resolve().is_relative_to(repo.resolve())
                                for p in (out_path, config_dir)):
        return cmd
    if repo is None:
        return f"{IMAGE_COMMAND} --config-dir <tree> --out <this file>"
    return "compile_custom_alerts.py --config-dir <tree> --out <this file>"


# ⛔ ONE STRING, TWO POLARITIES. The erasing branch must carry this and the ordinary
# drift branch must not; a test that spells the sentence out instead pins the wording,
# so rewording it — or writing it in Chinese, which is this repo's house style for
# user-facing prose — would turn a build red for no behavioural reason. Naming the
# constant lets the tests assert the polarity and lets the prose move freely.
DO_NOT_REGENERATE = ("⛔ Do not regenerate to clear this. Regenerating here deletes "
                     "every custom alert in the pack.")

# The other prohibition. Both are constants for the same reason: every defect this
# guard has shipped so far was one branch's message contradicting itself or blaming
# the wrong cause, and a test can only pair a prohibition with the offer it forbids
# if both have names. See `test_no_message_forbids_and_offers_the_same_thing`.
DO_NOT_ALLOW_EMPTY = ("⛔ Fix those declarations first. Do NOT pass --allow-empty here: "
                      "the source is not empty, and writing an empty pack would drop "
                      "rules that are still declared.")

# The third one, named for the same reason (#1582). main() has THREE refusals that all
# return EXIT_CALLER_ERROR — a missing --out, a missing config dir, and an invalid
# declaration tree (the `Exit codes:` block at the top of this module lists all three)
# — so a test that wants to say WHICH one fired cannot use the exit code. A constant
# does that without pinning the sentence.
OUT_REQUIRED = "--out is required to write"


def _shell_quote(value) -> str:
    """Quote a path for pasting back into the shell this process is running under.

    ⚠️ Measured on the whitespace-only version this replaced: `--config-dir` under
    `C:/…/my conf.d` produced a line argparse rejected with `unrecognized arguments:
    conf.d` (rc=2). Loud, at least.

    ⛔ WHITESPACE IS NOT THE ONLY THING THAT NEEDS QUOTING. Measured with Python's
    own POSIX tokenizer (`shlex.split(..., posix=True)`), which is the parser a
    pasted line meets: of five sample values, the whitespace-only rule round-tripped
    three and raised `ValueError` on the two containing a quote character — i.e. it
    emitted a command line that does not parse. `shlex.quote` round-tripped all five.
    (CodeRabbit, #1591.)

    ⛔ WHAT A REAL SHELL DOES WITH A PASTED LINE IS NOT MEASURED HERE, and three
    attempts to measure it from a scripted harness each produced a wrong answer
    before a must-fire control caught them (`bash -c` through MSYS argv; a `.sh`
    file that came back rc=127 for every case including the trivial one; a
    PowerShell run that passed the quoted text as a VARIABLE, which is not the
    thing being tested — a shell only interprets quotes while parsing a command
    line). So the sh prediction that a double-quoted `a$b` would additionally be
    parameter-expanded — pointing the command at a DIFFERENT tree at rc=0 — stays a
    prediction. The tokenizer result above stands on its own.

    ⚠️ One form, not a platform branch, and the reason is that `os.name` answers the
    wrong question: it is `nt` for Git Bash and PowerShell alike, so branching on it
    would hand the cmd.exe form to this repo's Windows developers, who use neither.
    `'…'` is literal in sh/bash/zsh and (by its documented rules, not measured here)
    in PowerShell; cmd.exe does not treat it as quoting at all — a path with a
    special character pasted there needs its own quoting, and this does not provide
    it.
    """
    return shlex.quote(str(value))


def _deliberate_empty_offer(args, not_served: int) -> str:
    """The paste-able way to write an empty pack on purpose — withheld while the
    source declares something the exporter does not serve.

    ⛔ THIS FUNCTION EXISTS BECAUSE THE FIRST VERSION CONTRADICTED ITSELF. The
    quarantine branch said "Do NOT pass --allow-empty here" and three lines later
    printed a command containing `--allow-empty`, i.e. the same defect this whole
    change is about — a message naming the cheaper, destructive move — reproduced
    one layer down, inside the fix for it. A reader who skims takes the command.
    """
    if not_served:
        return ""
    command = _rerun_command(args)
    if not command:
        # ⛔ NO TARGET, NO OFFER (#1582). `_rerun_command` withholds a command when the
        # reader redirected `--config-dir` and named no `--out`: what they compared
        # against was THIS repo's shipped pack, not an output of the tree they named,
        # so there is no empty pack for them to write on purpose. Saying that is the
        # honest answer; printing a command that fills the target in for them was
        # measured writing 447 bytes over a 7016-byte shipped pack at rc=0.
        return ("\n   ⚠ No paste-able command here, on purpose: --config-dir pointed at "
                "another tree while --out did not, so this comparison was against THIS "
                "repo's pack. If you meant to compile that tree, name where it goes with "
                "--out; if you meant to empty this repo's pack, run it without "
                "--config-dir.")
    return (f"\n   Once you know which of those it is, and only if the declarations really "
            f"are gone, write the empty pack deliberately with\n"
            f"     {command}")


def _nothing_compiled_diagnosis(config_dir: Path, not_served: int) -> str:
    """Why this compile produced no rules — ordered by what to check first.

    ⛔ THE QUARANTINE BRANCH IS NOT A NICETY. #1008 fail-soft drops an invalid
    recipe and compiles the rest, so a single mistyped `window: 5x` in the only
    tenant that declares anything makes `produced` empty while the source still
    declares that recipe. Measured: the first version of this message sent that
    reader looking for a renamed file and offered them the flag that erases the
    pack — a one-character fix answered with a destructive one. The compiler is
    holding the count two dozen lines further up; it can simply say so. (Since
    #3042 the drop is the exporter's — an entry it rejects, a list or a file it
    cannot decode — and the count is of those.)

    ⛔ THE QUARANTINE NOTE IS ADDITIVE, NOT A REPLACEMENT, and getting that wrong was
    a regression of its own. The first version early-returned, which swallowed "the
    compiler read: <dir>" — a line the version before it printed unconditionally. A
    rename and a typo can be true at the same time, and the reader who is told only
    about the typo fixes it, recompiles, and lands in the partial-loss path with a
    tick and rc=0. Whose tree was read is never the wrong thing to say.
    """
    head = f"   The compiler read: {config_dir}\n"
    if not_served:
        return (f"{head}"
                f"   {not_served} declaration(s) were listed above as not served by the exporter — "
                f"the source still declares them, they just did not compile.\n"
                f"   {DO_NOT_ALLOW_EMPTY}\n"
                f"   ⚠ Fixing them may still leave fewer rules than the pack has — check the "
                f"count after recompiling.")
    return (f"{head}"
            f"   Check, in this order:\n"
            f"     1. a declaration the compiler stopped seeing — a renamed, moved or deleted\n"
            f"        source file, or a filename its discovery does not match;\n"
            f"     2. the last declaration really was removed — that is a legitimate end state.")


@exit_on_output_write_error
def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description="Compile custom-alert recipes → rule pack")
    parser.add_argument("--check", action="store_true",
                        help="verify committed pack matches source (semantic); exit 1 on drift")
    in_image = _repo_root() is None  # #4225: no repository, so no defaults
    parser.add_argument("--config-dir", default=None,
                        help="conf.d tree with _custom_alerts (required here)" if in_image
                        else f"conf.d tree with _custom_alerts (default: {DEFAULT_CONFIG_REL})")
    # #3982 (owner 2026-11-18): an artifact — a tracked pack Prometheus loads
    # and this tool reads back (the erase guard, --check): replaced whole, so
    # a failed write leaves the previous pack; `-` and "" are refused.
    parser.add_argument("--out", default=None, type=artifact_file_type(then=Path),
                        help=("output rule pack path — required here, also for --check, "
                              "which compares against it") if in_image
                        else (f"output rule pack path — REQUIRED to write. Optional "
                              f"for --check, which compares against {OUT_REL} (#1582)"))
    parser.add_argument("--allow-empty", action="store_true",
                        help="write a pack with no rules over one that has rules "
                             "(refused by default; only when removing the last recipe is intended)")
    args = parser.parse_args()

    repo = _repo_root()
    if repo is None and not (args.config_dir and args.out):
        print(f"ERROR: {_THIS_DIR} is not inside a scripts/tools tree, so there "
              f"is no repo to take the defaults from. Pass both --config-dir "
              f"and --out.", file=sys.stderr)
        return EXIT_CALLER_ERROR
    config_dir = Path(args.config_dir) if args.config_dir else repo / DEFAULT_CONFIG_REL
    out_path = Path(args.out) if args.out else repo / OUT_REL

    # ⛔ A WRITE MUST NAME ITS TARGET (#1582). `out_path` above is anchored on the
    # REPO, not on `config_dir` — so pointing `--config-dir` at another tree and
    # omitting `--out` compiles THAT tree over THIS repo's shipped pack. Measured on
    # `rule-packs/recipes/examples/conf.d`, a tree this module's own docstring says
    # stays reachable via `--config-dir`: 7016 -> 42302 bytes, 11 rules -> 65, at
    # rc=0. ⚠️ NOT silent — the casualty note below names all 8 removed rules — but
    # advisory only, which is the whole problem. Running from outside the repo does
    # not help either: the default is `__file__`-anchored, so `cwd` cannot reach it.
    #
    # ⛔ THE GATE IS ON `--out`, NOT ON "IS `--config-dir` THE DEFAULT". Gating on
    # "did they redirect the input" was the other candidate and it is weaker in one
    # specific way: the `--allow-empty` remedy this module prints (see
    # `_rerun_command`) is reachable from the DEFAULT config-dir too, and that gate
    # would wave it through. "Name where it goes" is the same sentence in both cases.
    #
    # `--check` writes nothing, so it keeps the default — there the path is the
    # comparison target, not an output. All three read-only callers in this repo
    # (Makefile, pre-commit, ci.yml) pass no `--out` and must keep working.
    if not args.check and args.out is None:
        print(f"ERROR: {OUT_REQUIRED}. The default output "
              f"({OUT_REL}) is anchored on the repository, NOT on --config-dir, so "
              f"omitting it while --config-dir points elsewhere overwrites this "
              f"repo's shipped pack with a compile of that other tree (#1582).\n"
              f"   To regenerate this repo's pack:  make custom-alerts-compile\n"
              f"   To compile another tree:         --out <path>\n"
              f"   To compare without writing:      --check", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # #3276: the shared judgement of a caller-given path.
    problem = classify_path(config_dir, "dir", lang="en", flag="--config-dir" if args.config_dir else None)
    if problem is not None:
        word = "not found" if problem.missing else "not usable"
        print(f"ERROR: config dir {word}: {problem.message}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        pack = build_pack(config_dir)
    except (tv.DaGuardNotFoundError, tv.DaGuardError) as e:
        # No da-guard, a tree the exporter's load rejects as a whole (a
        # tenant declared twice, …) or whose /metrics cannot be gathered, two
        # shapes on one recipe_id: nothing to compile from.
        tv.print_load_error(e)
        return EXIT_CALLER_ERROR

    groups = pack.groups

    # The exporter's own load warnings (a directory symlink it does not
    # follow, a file it serves no tenant from, …), as every da-guard reader
    # prints them: they say which declarations it never saw.
    tv.print_load_warnings(pack)

    # A tree with a file the load skips or cannot read is refused before the
    # compile (the shared conf.d refusal, #3206). The compile reads the tree
    # again: a file that breaks in between gets here, and is refused the
    # same way — never a pack without its tenants.
    if pack.parse_failed or pack.unreadable:
        for path in pack.parse_failed:
            print(f"ERROR: the exporter's load skips {safe_label(path)} (it does not decode)",
                  file=sys.stderr)
        for u in pack.unreadable:
            print(f"ERROR: the exporter's load cannot read {safe_label(u.file)} ({u.reason})",
                  file=sys.stderr)
        print(f"ERROR: the conf.d at {config_dir} changed while it was read; nothing is "
              f"written (run it again)", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # What the source declares and the exporter does not serve gets no rule —
    # said here, never silently. Not a failure: the exporter's own report
    # (da-guard, tenant-api's write check) is where such an entry is refused.
    for tenant, reason in sorted(pack.block_errors.items()):
        print(f"  ⚠ tenant={safe_label(tenant)}: the exporter serves none of its "
              f"_custom_alerts, not compiled: {safe_label(reason)}", file=sys.stderr)
    for e in pack.not_compiled:
        print(f"  ⚠ tenant={safe_label(e.tenant)} _custom_alerts[{e.index}] "
              f"name={safe_label(e.name)!r}: {e.status} by the exporter, not compiled: "
              f"{safe_label(e.reason)}", file=sys.stderr)
    not_served = _not_served_count(pack)

    # Non-fatal recipe-lifecycle notices (ADR-105 §8): deprecated/eol recipes in
    # use still compile (no silent alert loss); surface them to stderr so a GitOps
    # PR / CI log flags the migration debt without breaking the build.
    for notice in lifecycle_notices(pack.lifecycle):
        print(f"  ⚠ recipe-lifecycle: {notice}", file=sys.stderr)

    # Prerequisite notice (#692): disk-fill recipes (kubelet_volume_stats_*)
    # depend on cluster-side plumbing the compiler CANNOT verify — a CSI driver
    # implementing NodeGetVolumeStats and a kubelet volume-stats scrape job that keeps
    # the tenant namespaces (the compiler derives `tenant` from `namespace`, #4178).
    # Surface it at author-time so the
    # GitOps author wires it (honest: we INFORM, we do not assert the prereq is met).
    # byo_check.py verifies the live flow; CustomRecipeDiskInert is the runtime backstop.
    byo_check = ("da-tools byo-check prometheus" if repo is None
                 else "byo_check.py prometheus")  # #4225: the image's command there
    # The metrics the compiled rules read, off their parse trees (#4264): a
    # substring of the text also took a label value or `x_container_fs_y`.
    cr = sync._consumer_read()
    try:
        reads = {name for names in cr.promql_metric_names(
                     [r.get("expr", "") for g in groups for r in g.get("rules", [])],
                     raise_refused=True)
                 for name in names}
    except cr.ConsumerReadError as exc:
        print(f"ERROR: {cr.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if any(name.startswith("kubelet_volume_stats_") for name in reads):
        print("  ⚠ disk-recipe prerequisite: a disk-fill recipe (kubelet_volume_stats_*) "
              "compiled — it only fires if the cluster has CSI NodeGetVolumeStats and a kubelet "
              "volume-stats scrape job that keeps the tenant namespaces. Verify the live flow "
              f"with `{byo_check}`.", file=sys.stderr)

    # Prerequisite notice (#692): disk-IOPS recipes (container_fs_*) depend on a
    # cadvisor container_fs scrape keeping the tenant namespaces AND on the storage exposing
    # I/O to cgroup blkio — network volumes (NFS/EFS) bypass blkio and emit 0. It is
    # PER-CONTAINER, not per-PVC. We INFORM at author-time; byo_check.py is the live
    # fidelity gate (no runtime sentinel — an inert IOPS recipe is always platform-side).
    if any(name.startswith("container_fs_") for name in reads):
        print("  ⚠ disk-IOPS-recipe prerequisite: a disk-IOPS recipe (container_fs_*) compiled "
              "— it only fires if cadvisor scrapes container_fs from the tenant namespaces "
              "AND the storage exposes I/O to cgroup blkio (network volumes like NFS/EFS bypass "
              f"it → 0). Per-CONTAINER, not per-PVC. Verify the live flow with `{byo_check}` "
              "after a representative load test.", file=sys.stderr)

    produced = sync._extract(groups)
    # #3982: the artifact's preconditions before the first read — a FIFO
    # would block the erase guard's read and --check's, a device read as
    # an empty pack.
    check_repo_artifact(out_path, flag="--out" if args.out is not None else None)
    try:
        committed = _committed_rules(out_path)
    except cr.ConsumerReadError as exc:
        print(f"ERROR: {cr.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    regenerate = _regenerate_command(out_path, config_dir, repo)
    rendered = _render(groups, _header_command(out_path, config_dir, repo), pack.declarations,
                       (pack.compiler_version, pack.semantics))
    committed_text = _committed_text(out_path)
    semantics = (semantics_verdict(committed_text, pack.semantics)
                 if committed and committed_text is not None else None)
    unsupported = _unsupported_losses(pack, produced, committed)
    if args.check:
        if semantics is not None and semantics[0] == "newer":
            # ⛔ NOT "regenerate": that is this older compiler writing its older
            # meaning over the newer one's — the very reversal the level exists
            # to catch.
            print(f"  ❌ {_shown_path(out_path, repo)}: {semantics[1]}.")
            print(f"\n❌ custom-alerts rule pack compiled by a newer da-tools. Run --check with "
                  f"that da-tools (or a newer one); do not regenerate with this one.",
                  file=sys.stderr)
            return EXIT_VIOLATION
        findings = sync._diff_maps(produced, committed)
        if semantics is not None:
            findings = [semantics[1]] + findings
        # ⛔ THE FILE IS THE COMPILER'S WHOLE, SO IT IS COMPARED WHOLE (#3679).
        # The rule-identity comparison above is blind to what it does not key
        # on: a second rule under an existing name overwrites the first in its
        # map, and group `labels` / `limit` / `query_offset` are not in it —
        # measured, both left a hand-edited canary green. A pack this compiler
        # writes is exactly `rendered`; anything else is a hand edit.
        # An empty pack is compared too: `groups: []` with a hand-edited or
        # missing header is still not what the compiler writes.
        if not findings and _without_compiler_line(committed_text) != _without_compiler_line(rendered):
            findings = [f"not byte-for-byte the compiler's output (a hand edit the rule "
                        f"comparison does not key on: a duplicate rule, a group field, "
                        f"the header or layout)"]
        if findings:
            print(f"  ❌ {_shown_path(out_path, repo)} drifted from custom-alert source:")
            for f in findings:
                print(f"       {f}")
            if unsupported:
                print(f"\n❌ this da-tools ({pack.compiler_version}) does not know declaration(s) "
                      f"the pack may have rules for, so this is not drift it can repair: do not "
                      f"regenerate with it, that removes the rules listed.\n"
                      f"{_unsupported_losses_text(unsupported)}", file=sys.stderr)
                return EXIT_VIOLATION
            # ⛔ THE REMEDY LINE IS BRANCHED, AND THAT IS THE POINT. "Regenerate" is
            # the right answer to ordinary drift and the WRONG answer when the source
            # compiled to nothing — regenerating is then what deletes the pack.
            # Measured: renaming one tenant file to `.yml` turns this gate red, and
            # following the instruction this line used to print unconditionally
            # emptied the shipped pack (7016 -> 447 bytes) and turned the gate green.
            if _erases_committed_rules(produced, committed):
                print(f"\n❌ custom-alerts rule pack out of sync — and the source now "
                      f"compiles to NOTHING while the committed pack has "
                      f"{len(committed)} rule(s).\n"
                      f"   {DO_NOT_REGENERATE}\n"
                      f"{_nothing_compiled_diagnosis(config_dir, not_served)}"
                      f"{_deliberate_empty_offer(args, not_served)}", file=sys.stderr)
            else:
                # ⛔ THE CASUALTY LIST IS THE HALF THAT WAS MISSING. This branch used
                # to say "regenerate" and nothing else, including for partial loss —
                # the same defect one size down. Measured on three tenants: renaming
                # one file landed HERE, and following this line dropped that tenant's
                # alerts from pack, ConfigMaps and CRD at rc=0 with every gate green.
                print(f"\n❌ custom-alerts rule pack out of sync. "
                      f"Run `{regenerate}` to regenerate.", file=sys.stderr)
                print(_net_rule_change_note(produced, committed), end="", file=sys.stderr)
            return EXIT_VIOLATION
        print(f"✅ custom-alerts rule pack matches source "
              f"({pack.shapes} shape(s)).")
        return EXIT_OK

    # ⛔ COMPUTED BEFORE THE WRITE, so the refusal below names the pack the same way
    # the success line does. A refusal that prints an absolute path while every other
    # line prints a repo-relative one reads like it is talking about a different file.
    shown = _shown_path(out_path, repo)

    if unsupported:
        print(f"❌ refusing to write: this da-tools ({pack.compiler_version}) does not know "
              f"declaration(s) {shown} may have rules for, and writing would remove the rules listed.\n"
              f"{_unsupported_losses_text(unsupported)}", file=sys.stderr)
        return EXIT_VIOLATION

    if _erases_committed_rules(produced, committed) and not args.allow_empty:
        print(f"❌ refusing to write: this compile produced no rules, and "
              f"{shown} currently has {len(committed)}.\n"
              f"   Writing would remove every custom alert from the pack, and the "
              f"working-tree copy is gone once it is written.\n"
              f"{_nothing_compiled_diagnosis(config_dir, not_served)}"
              f"{_deliberate_empty_offer(args, not_served)}", file=sys.stderr)
        return EXIT_VIOLATION

    # ⛔ THE FLAG IS NOT A UNIVERSAL OVERRIDE. `--allow-empty` says "I mean to ship a
    # pack with no rules"; declarations the exporter does not serve say "the source
    # still declares rules, they just did not compile". Those two cannot both be true, and honouring the
    # flag here would answer a mistyped `window:` by deleting every rule in the pack.
    if args.allow_empty and not_served and not produced:
        print(f"❌ refusing to write: --allow-empty says the source has no declarations, "
              f"but {not_served} declaration(s) were listed above as not served — the source "
              f"declares them and they did not compile.\n"
              f"   Fix or remove those declarations; the flag is for a source that is "
              f"genuinely empty.", file=sys.stderr)
        return EXIT_VIOLATION

    if semantics is not None and semantics[0] == "newer":
        # A warning, not a refusal: rolling da-tools back on purpose is a
        # legitimate choice. But it reverses the rules' meaning, and the write
        # below is the last moment anything can say so.
        print(f"⚠ WARNING: {_shown_path(out_path, repo)}: {semantics[1]}. Writing it with this "
              f"da-tools compiles the older meaning back; upgrade da-tools unless that is "
              f"intended.", file=sys.stderr)

    # #3982: atomic replace — a failed write leaves the previous pack whole
    # (it used to leave a truncated one that --check read as an older pack).
    write_repo_artifact(out_path, rendered, flag="--out")
    if pack.shapes:
        print(f"✅ Compiled {pack.shapes} shape(s) → {shown}")
    else:
        # ⛔ AN EMPTY COMPILE NEVER GETS A TICK. `✅ Compiled 0 shape(s)` with rc=0 is
        # the exact signature of the incident this guard exists for, and the guard
        # itself cannot fire when there is no pack to compare against — a greenfield
        # tree whose declarations the loader cannot see compiles to nothing on day one
        # and every downstream gate agrees (measured). This line is all that stands
        # between that and silence, so it says what happened rather than congratulating.
        #
        # ⛔ AND IT REUSES THE DIAGNOSIS RATHER THAN GUESSING. Saying "the compiler did
        # not see their declarations" is false when the compiler saw them and threw
        # them out itself — the same misattribution this change already fixed once, one
        # branch over. `not_served` is in hand here too.
        print(f"⚠ Compiled 0 shape(s) → {shown} — the pack now contains no rules.")
        print(_nothing_compiled_diagnosis(config_dir, not_served), file=sys.stderr)
    # ⛔ THE CASUALTY NOTE BELONGS ON THE PATH THAT ACTUALLY DELETES, TOO. It was on
    # `--check` only, i.e. on the branch that changes nothing — while the write that
    # really drops the rules said `✅ Compiled N shape(s)` and named none of them.
    if pack.shapes:
        print(_net_rule_change_note(produced, committed), end="", file=sys.stderr)
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
