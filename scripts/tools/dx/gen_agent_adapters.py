#!/usr/bin/env python3
"""Generate the per-vendor agent adapters from the neutral .agents/ SSOT (TRK-361).

    python3 scripts/tools/dx/gen_agent_adapters.py --generate
    python3 scripts/tools/dx/gen_agent_adapters.py --check     # drift gate

WHAT THIS IS FOR
================
The project's agent instructions used to live only under `.claude/`, which made
them unusable by any other coding agent. They now live in a vendor-neutral tree:

    .agents/skills/<name>/SKILL.md   workflow skills (+ references/**)
    .agents/roles/<name>.md          subagent role prompts (tier + capability)
    .agents/model-tiers.yaml         tier -> each vendor's model,
                                     capability -> each vendor's tool list

and this script projects that tree into whatever each vendor actually reads:

    .claude/skills/<name>/**        Claude Code only discovers skills HERE
    .claude/agents/<name>.md        Claude Code only discovers subagents HERE
    AGENTS.md                       the Linux Foundation AAIF neutral standard
                                    (which vendors read it by default, and how
                                    to point the others at it:
                                    docs/internal/agents/review-bots.md section 8)

A second, smaller SSOT rides along (agent 指引改善計畫 PR-D):

    .agents/paths-map.json          glob -> "read this section" + one constraint

projected into each vendor's own path-scoped mechanism, so the three agree on
what a path means without three hand-kept copies:

    .cursor/skills/vibe-paths-<id>/SKILL.md      Cursor: `paths:` frontmatter
    .github/instructions/vibe-paths-<id>.instructions.md
                                                 Copilot: `applyTo:` frontmatter
    (Claude Code reads the JSON directly, from the PreToolUse hook
     scripts/session-guards/paths_map.py; nothing to project)

Ownership there is prefix-scoped (`owns()`): only `vibe-paths-*` under those
two roots is reported as `extra` or removed by `--generate`. They are the
vendors' own user directories, so a hand-written file next to the projections
is left alone — unlike `.claude/skills`, which this generator owns outright.

WHY COPIES AND NOT SYMLINKS
===========================
Symlinks are not an option here, and that is measured rather than assumed: this
repo's own test suite records three tests erroring on a Windows host because tar
could not create a symlink (PR #1457), and the Windows escape hatch
(`make win-commit`) is a supported path. Copies plus a drift gate is the same
shape the repo already uses for every other generated artifact (tool-map,
README counts).

The cost is honest: every skill edit touches two files, and the skill text
exists twice in git. The gate below is what keeps the second copy from becoming
a second source of truth.

WHY THE GENERATOR IS DELIBERATELY DUMB -- AND ITS ONE TRANSFORMATION
====================================================================
An adapter is the SSOT file byte-for-byte, plus ONE inserted provenance line.
No reformatting, no template expansion. Two reasons:

  * a transforming generator is itself a defect surface, and it would be the
    only unreviewed thing standing between the SSOT and what the agent reads;
  * `--check` can then be an exact byte comparison. A generator that reflows
    text needs a fuzzy comparison, and a fuzzy drift gate is one that some real
    drift slips through.

ONE exception, for roles only (#5022): a role's frontmatter names a capability
TIER (`tier: deep|standard|fast`) and a `capability:` instead of a vendor's
model and tool list, and the Claude projection rewrites exactly those two
lines into Claude's `model:` / `tools:` through `.agents/model-tiers.yaml`.
That is the price of keeping vendor model names out of the SSOT: a model
choice is a cost/strength trade made per vendor, and a role that named
`opus` would be wrong for every other vendor and stale on the next model
rename. The rewrite is still a whole-line substitution of two known keys --
every other byte is copied, so `--check` stays an exact byte comparison of
what this function produces, and an unknown tier or capability is a caller
error (rc 2), never a guess.

Relative links survive the projection for free: `.agents/skills/<n>/SKILL.md` and
`.claude/skills/<n>/SKILL.md` sit at the same depth, so every `../../../docs/...`
in the corpus resolves identically from both. That was verified over all 29 such
links before the move, and `tests/dx/test_gen_agent_adapters.py` pins it.

WHO ELSE READS THE OUTPUT LIST
==============================
`OUT_ROOTS` and `output_patterns()` (CLI: `--list-outputs`, one gitignore-style
pattern per line) are derived from the `VENDORS` table, so a tool that must
skip generated files (e.g. a review bot's ignore list) can derive it instead of
keeping a hand copy that misses the next vendor root.

EXIT CODES (scripts/tools/_lib_exitcodes.py)
============================================
  0  --generate wrote successfully, --check found no drift, or --list-outputs
  1  --check found drift (adapters stale in bytes or mode, extra, or
     missing) -- run --generate
  2  cannot do the job: SSOT tree missing, unreadable, or malformed (an
     unknown tier, a multi-line description, a role naming a vendor model)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import stat
import sys
from typing import Callable, NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR,
    EXIT_OK,
    EXIT_VIOLATION,
)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    OutputWriteError, check_repo_artifact, exit_on_output_write_error,
    write_repo_artifacts)

REPO_ROOT = os.path.normpath(os.path.join(_THIS_DIR, "..", "..", ".."))

SSOT_SKILLS = ".agents/skills"
SSOT_ROLES = ".agents/roles"

OUT_ENTRY = "AGENTS.md"

# Path-triggered guidance (PR-D). One JSON SSOT, two projected roots. JSON and
# not YAML because the Claude hook reads it on the host interpreter, which
# may have no pyyaml.
SSOT_PATHS_MAP = ".agents/paths-map.json"
PATHS_PREFIX = "vibe-paths-"
PATHS_MAP_VALIDATOR = "scripts/session-guards/_paths_map_schema.py"

# Role tiers (#5022): roles name a capability tier and a capability, never a
# vendor's model or tool list; this file maps both per vendor. YAML (unlike the
# paths-map) because only this generator reads it, and it runs with pyyaml.
SSOT_MODEL_TIERS = ".agents/model-tiers.yaml"
TIER_KEY = "tier"
CAPABILITY_KEY = "capability"
# The vendor whose role adapters this generator writes, and the frontmatter
# keys its subagent loader reads. A role that already carries one of them in
# the SSOT is refused: the vendor value would be a second, vendor-specific
# source next to the tier.
CLAUDE = "claude"
CLAUDE_ROLE_KEYS = {TIER_KEY: "model", CAPABILITY_KEY: "tools"}

# A skill's `evals/` directory stays SSOT-only: it holds trigger eval sets
# (JSON) that MEASURE the skill, not instruction text. No vendor reads it, and
# JSON has no comment syntax for a provenance line -- projecting it would break
# the pinned invariant that every adapter names its source.
NOT_PROJECTED_DIR = "evals"

# AGENTS.md is BOTH source and output: its prose is hand-written and its skill
# index is machine-maintained between these two markers. It is not a projected
# copy like the files under .claude/, and deliberately so -- it must sit at the
# repo root for the vendors that read it, and a source file one directory down
# would need every `docs/...` link rewritten on projection. That rewrite is
# exactly the kind of clever generator this design refuses: measured, an
# `agents/AGENTS.base.md` carrying root-relative links reported 9 broken links
# the moment the corpus was brought under the doc-link gate. Same depth, no
# rewrite, no magic.
INDEX_BEGIN = "<!-- BEGIN GENERATED SKILL INDEX -->"  # also lists the roles
INDEX_END = "<!-- END GENERATED SKILL INDEX -->"

FRONTMATTER_FENCE = b"---"

# Provenance has to be a comment in the ADAPTER's own language, not markdown's.
# `<!-- ... -->` inside a .js file only parses because Annex B keeps legacy
# HTML-comment syntax alive in sloppy scripts; it is a hard parse error the
# moment anything reads the file as an ES module. One comment style per suffix,
# and an unknown suffix gets no line at all rather than a guessed one -- the
# drift gate still owns those files, so a missing marker costs nothing while a
# wrong marker corrupts the artefact.
COMMENT_STYLES = {
    ".md": ("<!-- ", " -->"),
    ".markdown": ("<!-- ", " -->"),
    ".js": ("// ", ""),
    ".mjs": ("// ", ""),
    ".cjs": ("// ", ""),
    ".ts": ("// ", ""),
    ".py": ("# ", ""),
    ".sh": ("# ", ""),
    ".yaml": ("# ", ""),
    ".yml": ("# ", ""),
}


def provenance(source_rel, eol=b"\n", style_of=None):
    """The single line that separates an adapter from its source, or b"" .

    Returns empty bytes for a suffix with no known comment syntax: silence is
    recoverable, a syntactically invalid marker is not. `style_of` picks the
    comment syntax from a different path than the one named — the paths-map
    outputs are markdown generated from a JSON source.
    """
    style = COMMENT_STYLES.get(os.path.splitext(style_of or source_rel)[1].lower())
    if style is None:
        return b""
    open_tag, close_tag = style
    text = (f"{open_tag}此檔為產生物，來源 {source_rel} —— 請改那份 SSOT，"
            f"再跑 `make agent-adapters`；不要直接編輯這份複本。{close_tag}")
    return text.encode("utf-8") + eol


def project(raw, source_rel):
    """SSOT bytes -> adapter bytes: identical, plus one provenance line.

    Inserted AFTER the YAML frontmatter when there is one, because frontmatter
    must start at byte 0 or the vendor stops recognising the file. Files without
    frontmatter (references/**) take the line at the top.

    Operates on bytes end to end. Decoding to str would let Python's universal
    newlines rewrite CRLF into LF and silently reflow a file that a Windows host
    committed -- the failure mode #1363 shipped ("only changed one number, but
    touched every line").
    """
    span = frontmatter_span(raw)
    if span is None:
        line = provenance(source_rel, source_eol(raw))
        return line + raw
    _body_start, cut, eol = span
    return raw[:cut] + provenance(source_rel, eol) + raw[cut:]


def source_eol(raw):
    """The line ending this file already uses -- CRLF only if the first one is.

    A Windows host writes CRLF, and appending an LF-terminated line into a CRLF
    file leaves one odd line that every subsequent diff carries. Cheap to match,
    and it keeps the adapter byte-comparable with what a regeneration on either
    host produces.
    """
    first_lf = raw.find(b"\n")
    if first_lf > 0 and raw[first_lf - 1:first_lf] == b"\r":
        return b"\r\n"
    return b"\n"


def frontmatter_span(raw):
    """(body_start, insert_at, eol) for leading YAML frontmatter, else None.

    Recognises both `---\n` and `---\r\n` fences. Getting this wrong is not a
    cosmetic miss: an unrecognised CRLF fence sends the provenance line to byte
    0, which pushes the frontmatter off the top of the file and makes every
    vendor stop seeing the skill's name and description at all.
    """
    eol = source_eol(raw)
    opening = FRONTMATTER_FENCE + eol
    if not raw.startswith(opening):
        return None
    closing = eol + FRONTMATTER_FENCE + eol
    end = raw.find(closing, len(opening) - len(eol))
    if end == -1:
        # An opening fence with no closing one: not frontmatter, leave it alone.
        return None
    return len(opening), end + len(closing), eol


# ============================================================
# paths-map projection
# ============================================================


def paths_map_entries():
    """The validated entry list of `.agents/paths-map.json`.

    Validation is borrowed from the hook that consumes the same file
    (`_paths_map_schema.validate_map`, which the hook imports too — the
    schema module, never the hook, whose import declares the hook protocol
    for the whole process), so the generator and the runtime reader cannot
    disagree about what a well-formed map is. Raises FileNotFoundError when
    either file is absent and ValueError when the map is malformed.
    """
    # The validator is code shipped next to this generator, so it resolves
    # from this file's own tree; REPO_ROOT names the SSOT/adapter tree, which
    # tests point at a fixture directory that carries no scripts/.
    validator_abs = os.path.normpath(os.path.join(_THIS_DIR, "..", "..", "..", PATHS_MAP_VALIDATOR))
    map_abs = os.path.join(REPO_ROOT, SSOT_PATHS_MAP)
    if not os.path.isfile(map_abs):
        return []  # no map, no projections; --generate then prunes stale ones
    if not os.path.isfile(validator_abs):
        raise FileNotFoundError(PATHS_MAP_VALIDATOR)
    spec = importlib.util.spec_from_file_location("_paths_map_validator", validator_abs)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with open(map_abs, encoding="utf-8") as fh:
        data = json.load(fh)
    try:
        return mod.validate_map(data)
    except mod.MapError as exc:
        raise ValueError(f"{SSOT_PATHS_MAP}: {exc}") from exc


def _yaml_str(value):
    """A double-quoted YAML scalar; JSON's escaping is a valid subset."""
    return json.dumps(value, ensure_ascii=False)


def _paths_map_body(entry):
    lines = [f"# {PATHS_PREFIX}{entry['id']}", ""]
    reads = entry.get("read") or []
    if reads:
        lines.append("先讀：")
        for r in reads:
            lines.append(f"- `{r['file']}`" + (f" §{r['section']}" if r.get("section") else ""))
        lines.append("")
    lines.append(f"約束：{entry['note']}")
    lines.append("")
    return "\n".join(lines)


def cursor_skill_bytes(entry):
    """`.cursor/skills/<name>/SKILL.md` — Cursor attaches it while the agent
    reads or edits a file matching `paths:` (cursor.com/docs/skills)."""
    name = PATHS_PREFIX + entry["id"]
    desc = f"Vibe 路徑觸發指引：動到 {'、'.join(entry['paths'])} 之前先讀的章節與一句約束。"
    fm = ["---", f"name: {name}", f"description: {_yaml_str(desc)}", "paths:"]
    fm += [f"  - {_yaml_str(p)}" for p in entry["paths"]]
    fm.append("---")
    head = ("\n".join(fm) + "\n").encode("utf-8")
    return head + provenance(SSOT_PATHS_MAP, style_of="x.md") + _paths_map_body(entry).encode("utf-8")


def copilot_instruction_bytes(entry):
    """`.github/instructions/<name>.instructions.md` — Copilot applies it to
    files matching the comma-joined `applyTo` globs (docs.github.com)."""
    fm = ["---", f"applyTo: {_yaml_str(','.join(entry['paths']))}", "---"]
    head = ("\n".join(fm) + "\n").encode("utf-8")
    return head + provenance(SSOT_PATHS_MAP, style_of="x.md") + _paths_map_body(entry).encode("utf-8")


def render_cursor_paths(out_root):
    """`.cursor/skills/vibe-paths-<id>/SKILL.md` for every paths-map entry."""
    return {f"{out_root}/{PATHS_PREFIX}{e['id']}/SKILL.md": cursor_skill_bytes(e)
            for e in paths_map_entries()}


def render_copilot_paths(out_root):
    """`.github/instructions/vibe-paths-<id>.instructions.md` for every entry."""
    return {f"{out_root}/{PATHS_PREFIX}{e['id']}.instructions.md":
            copilot_instruction_bytes(e) for e in paths_map_entries()}


# ============================================================
# model tiers -- the one frontmatter transformation (roles only)
# ============================================================


def load_model_tiers():
    """The validated `.agents/model-tiers.yaml`, or ValueError naming what is wrong.

    Checked here, not trusted: every vendor must map every tier and every
    capability, so a tier added for one vendor cannot leave another vendor's
    role adapter without a model. FileNotFoundError when the file is absent.
    """
    path = os.path.join(REPO_ROOT, SSOT_MODEL_TIERS)
    if not os.path.isfile(path):
        raise FileNotFoundError(SSOT_MODEL_TIERS)
    from _lib_yaml_strict import strict_safe_load  # pyyaml: only this file needs it
    with open(path, encoding="utf-8") as fh:
        try:
            data = strict_safe_load(fh)
        except Exception as exc:  # yaml.YAMLError / DuplicateKeyError
            raise ValueError(f"{SSOT_MODEL_TIERS}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{SSOT_MODEL_TIERS}: top level must be a mapping")
    for section in ("tiers", "capabilities", "vendors"):
        if not isinstance(data.get(section), dict) or not data[section]:
            raise ValueError(f"{SSOT_MODEL_TIERS}: `{section}` must be a non-empty mapping")
    tiers, caps = set(data["tiers"]), set(data["capabilities"])
    for vendor, spec in data["vendors"].items():
        if not isinstance(spec, dict):
            raise ValueError(f"{SSOT_MODEL_TIERS}: vendors.{vendor} must be a mapping")
        for section, want in (("tiers", tiers), ("capabilities", caps)):
            got = spec.get(section)
            if not isinstance(got, dict) or set(got) != want or not all(
                    isinstance(v, str) and v.strip() for v in got.values()):
                raise ValueError(
                    f"{SSOT_MODEL_TIERS}: vendors.{vendor}.{section} must map exactly "
                    f"{sorted(want)} to non-empty strings")
    if CLAUDE not in data["vendors"]:
        raise ValueError(f"{SSOT_MODEL_TIERS}: vendors.{CLAUDE} is required (roles are projected for it)")
    return data


def _frontmatter_lines(raw, source_rel):
    """(span, [line bytes with their EOL]) of *raw*'s frontmatter, or ValueError."""
    span = frontmatter_span(raw)
    if span is None:
        raise ValueError(f"{source_rel}: a role needs YAML frontmatter")
    body_start, insert_at, eol = span
    closing = len(eol) + len(FRONTMATTER_FENCE) + len(eol)
    block = raw[body_start:insert_at - closing + len(eol)]
    return span, block.splitlines(keepends=True)


def role_fields(raw, source_rel):
    """{key: value} of a role's single-line frontmatter scalars."""
    _span, lines = _frontmatter_lines(raw, source_rel)
    out = {}
    for line in lines:
        text = line.decode("utf-8").rstrip("\r\n")
        key, sep, value = text.partition(":")
        if sep and key and not key.startswith((" ", "\t")):
            out[key] = value.strip()
    return out


def project_role(raw, source_rel, tiers):
    """A role's SSOT bytes -> its Claude adapter: `tier:` / `capability:`
    rewritten to Claude's keys through model-tiers.yaml, then the
    provenance line. Every other byte is copied."""
    span, lines = _frontmatter_lines(raw, source_rel)
    fields = role_fields(raw, source_rel)
    vendor_keys = CLAUDE_ROLE_KEYS
    clash = sorted(set(vendor_keys.values()) & set(fields))
    if clash:
        raise ValueError(
            f"{source_rel}: names the vendor key(s) {clash}; a role states "
            f"`{TIER_KEY}:` and `{CAPABILITY_KEY}:` and {SSOT_MODEL_TIERS} maps them")
    for required in (TIER_KEY, CAPABILITY_KEY):
        # A role with no capability would project with no `tools:` line,
        # i.e. every tool: a read-only role silently losing its limit.
        if required not in fields:
            raise ValueError(f"{source_rel}: `{required}:` is required")
    spec = tiers["vendors"][CLAUDE]
    table = {TIER_KEY: spec["tiers"], CAPABILITY_KEY: spec["capabilities"]}
    out = []
    for line in lines:
        text = line.decode("utf-8")
        key, sep, value = text.partition(":")
        if sep and key in table:
            value = value.strip()
            if value not in table[key]:
                raise ValueError(
                    f"{source_rel}: unknown {key} `{value}` (known: {sorted(table[key])})")
            eol = line[len(line.rstrip(b"\r\n")):]
            line = f"{vendor_keys[key]}: {table[key][value]}".encode("utf-8") + eol
        out.append(line)
    body_start, insert_at, eol = span
    closing = len(eol) + len(FRONTMATTER_FENCE) + len(eol)
    head = raw[:body_start] + b"".join(out) + raw[insert_at - closing + len(eol):insert_at]
    return head + provenance(source_rel, eol) + raw[insert_at:]


# ============================================================
# the vendor table
# ============================================================


def _project_tree(ssot_root, out_root, transform=None):
    """Every file under *ssot_root* projected to the same path under *out_root*."""
    if not os.path.isdir(os.path.join(REPO_ROOT, ssot_root)):
        raise FileNotFoundError(ssot_root)
    plan = {}
    for source_rel in iter_ssot(ssot_root):
        with open(os.path.join(REPO_ROOT, source_rel), "rb") as fh:
            raw = fh.read()
        plan[out_root + source_rel[len(ssot_root):]] = (
            transform(raw, source_rel) if transform else project(raw, source_rel))
    return plan


def render_claude_skills(out_root):
    return _project_tree(SSOT_SKILLS, out_root)


def render_claude_roles(out_root):
    tiers = load_model_tiers()
    return _project_tree(SSOT_ROLES, out_root,
                         lambda raw, rel: project_role(raw, rel, tiers))


class Vendor(NamedTuple):
    """One projected output root.

    `prefix` is the ownership boundary: "" owns the root outright (nothing else
    writes there); a non-empty prefix owns only the entries whose name starts
    with it, because the root is the vendor's own user directory and a
    hand-written file next to the projections must be neither `extra` nor
    deleted. `render(out_root)` returns {dest_rel: bytes}.
    """
    name: str
    out_root: str
    prefix: str
    render: Callable[[str], dict]


VENDORS = (
    Vendor("claude-skills", ".claude/skills", "", render_claude_skills),
    Vendor("claude-agents", ".claude/agents", "", render_claude_roles),
    Vendor("cursor-paths", ".cursor/skills", PATHS_PREFIX, render_cursor_paths),
    Vendor("copilot-paths", ".github/instructions", PATHS_PREFIX, render_copilot_paths),
)

# Every directory this generator writes into (walked for stale files). Derived,
# so a new vendor row is the only edit a new output root needs.
OUT_ROOTS = tuple(v.out_root for v in VENDORS)
_BY_NAME = {v.name: v for v in VENDORS}
OUT_SKILLS = _BY_NAME["claude-skills"].out_root
OUT_ROLES = _BY_NAME["claude-agents"].out_root
OUT_CURSOR = _BY_NAME["cursor-paths"].out_root
OUT_COPILOT = _BY_NAME["copilot-paths"].out_root


def output_patterns():
    """One gitignore-style pattern per generated output, for other tools.

    A whole-root vendor is `root/`; a prefix-owned one is `root/prefix*`
    (matching both the Cursor skill directories and the Copilot files).
    AGENTS.md is NOT listed: it is hand-written prose with a generated block,
    and every vendor reads it.
    """
    return [f"{v.out_root}/{v.prefix}*" if v.prefix else f"{v.out_root}/"
            for v in VENDORS]


class UnsafePath(Exception):
    """An SSOT source or adapter target that this generator refuses to touch."""


def iter_ssot(root):
    """Every file under one SSOT dir, repo-relative and sorted.

    Symlinks are refused rather than followed. `make agent-adapters` gets run
    on whatever branch happens to be checked out, so a symlinked SSOT file is a
    way to pull content from outside the worktree into a committed artefact
    that reviewers read as repo content. Refusing is safe because the SSOT has
    no legitimate symlink today, and this repo cannot rely on symlinks anyway
    (they do not survive a Windows host -- PR #1457).

    `NOT_PROJECTED_DIR` (`evals/`) is pruned from the walk: see the constant.
    """
    src_abs = os.path.join(REPO_ROOT, root)
    out = []
    for dirpath, dirs, files in os.walk(src_abs):
        for name in sorted(dirs):
            if os.path.islink(os.path.join(dirpath, name)):
                raise UnsafePath(
                    f"{os.path.relpath(os.path.join(dirpath, name), REPO_ROOT)} "
                    "is a symlinked directory; the SSOT must be real files")
        if NOT_PROJECTED_DIR in dirs:
            dirs.remove(NOT_PROJECTED_DIR)
        for name in sorted(files):
            abs_path = os.path.join(dirpath, name)
            if os.path.islink(abs_path):
                raise UnsafePath(
                    f"{os.path.relpath(abs_path, REPO_ROOT)} is a symlink; "
                    "the SSOT must be real files")
            out.append(os.path.relpath(abs_path, REPO_ROOT).replace(os.sep, "/"))
    return sorted(out)


def assert_writable_target(dest_rel):
    """Refuse an adapter path that escapes REPO_ROOT or is an existing symlink.

    Two distinct escapes, both cheap to close: a `..` segment in the projected
    path, and an existing symlink at the destination that `open(..., "wb")`
    would happily follow out of the tree.
    """
    abs_path = os.path.join(REPO_ROOT, dest_rel)
    resolved_root = os.path.realpath(REPO_ROOT)
    if os.path.commonpath([os.path.realpath(os.path.dirname(abs_path)),
                           resolved_root]) != resolved_root:
        raise UnsafePath(f"{dest_rel} resolves outside the repository")
    if os.path.islink(abs_path):
        raise UnsafePath(f"{dest_rel} is a symlink; refusing to write through it")
    return abs_path


def read_frontmatter_field(raw, field):
    """Pull one scalar field out of leading YAML frontmatter, or None.

    A hand-rolled reader rather than a YAML parse: the index needs single-line
    scalars only. A block scalar (`>` / `|`, with any chomping or indent
    indicator) or a plain scalar continued on an indented next line is
    refused with ValueError instead of returned: reading it
    line-wise would put the indicator itself into the index, and the vendors'
    own loaders do not all fold it the same way.
    """
    span = frontmatter_span(raw)
    if span is None:
        return None
    body_start, insert_at, eol = span
    block = raw[body_start:insert_at - len(eol) - len(FRONTMATTER_FENCE)].decode(
        "utf-8", "replace")
    prefix = field + ":"
    lines = block.splitlines()
    for k, line in enumerate(lines):
        if line.startswith(prefix):
            value = line[len(prefix):].strip()
            if re.fullmatch(r"[>|][0-9+-]*", value):
                raise ValueError(
                    f"frontmatter `{field}:` is a multi-line block scalar ({value}); "
                    "write it on one line")
            if k + 1 < len(lines) and lines[k + 1][:1] in (" ", "\t"):
                # A plain scalar folded onto an indented next line: a YAML
                # loader reads all of it, this reader only the first line.
                raise ValueError(
                    f"frontmatter `{field}:` continues on the next line; "
                    "write it on one line")
            return value
    return None


def planned_outputs():
    """Every adapter file this generator owns -> its bytes.

    Raises FileNotFoundError when the SSOT tree is absent (caller error).
    """
    plan = {}
    for vendor in VENDORS:
        plan.update(vendor.render(vendor.out_root))
    plan[OUT_ENTRY] = build_entry()
    return plan


def _description(raw, source_rel):
    try:
        return read_frontmatter_field(raw, "description") or ""
    except ValueError as exc:
        raise ValueError(f"{source_rel}: {exc}") from exc


def skill_index_rows():
    """One markdown row per skill, derived from the SSOT frontmatter."""
    rows = []
    src_abs = os.path.join(REPO_ROOT, SSOT_SKILLS)
    for name in sorted(os.listdir(src_abs)):
        skill_md = os.path.join(src_abs, name, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        with open(skill_md, "rb") as fh:
            raw = fh.read()
        desc = _description(raw, f"{SSOT_SKILLS}/{name}/SKILL.md")
        rows.append(f"| [`{name}`]({SSOT_SKILLS}/{name}/SKILL.md) | {desc} |")
    return rows


def role_index_rows():
    """One markdown row per role: name, tier, description -- so a vendor that
    has no subagent loader still learns which roles exist and how strong a
    model each is meant to get."""
    rows = []
    src_abs = os.path.join(REPO_ROOT, SSOT_ROLES)
    if not os.path.isdir(src_abs):
        return rows
    for name in sorted(os.listdir(src_abs)):
        if not name.endswith(".md"):
            continue
        rel = f"{SSOT_ROLES}/{name}"
        with open(os.path.join(src_abs, name), "rb") as fh:
            raw = fh.read()
        tier = read_frontmatter_field(raw, TIER_KEY) or ""
        rows.append(f"| [`{name[:-3]}`]({rel}) | `{tier}` | {_description(raw, rel)} |")
    return rows


def build_entry():
    """AGENTS.md's own prose with the skill index refreshed between the markers.

    Reads the file it also writes. Editing the prose is the supported workflow;
    only the marked block is machine-owned, so `--check` fails exactly when a
    skill was added, removed, or re-described without refreshing the index.
    """
    base_abs = os.path.join(REPO_ROOT, OUT_ENTRY)
    if not os.path.isfile(base_abs):
        raise FileNotFoundError(OUT_ENTRY)
    with open(base_abs, "rb") as fh:
        text = fh.read().decode("utf-8")
    if INDEX_BEGIN not in text or INDEX_END not in text:
        raise ValueError(
            f"{OUT_ENTRY} must contain both {INDEX_BEGIN} and {INDEX_END}")
    head, rest = text.split(INDEX_BEGIN, 1)
    _stale, tail = rest.split(INDEX_END, 1)
    roles = role_index_rows()
    block = "\n".join([
        INDEX_BEGIN,
        "",
        "| Skill | When it applies |",
        "|---|---|",
        *skill_index_rows(),
        "",
        *(["| Role | Tier | What it does |", "|---|---|---|", *roles, ""] if roles else []),
        INDEX_END,
    ])
    return (head + block + tail).encode("utf-8")


def existing_outputs():
    """Adapter files currently on disk, so stale ones can be reported/removed."""
    found = set()
    for out_root in OUT_ROOTS:
        abs_root = os.path.join(REPO_ROOT, out_root)
        for dirpath, _dirs, files in os.walk(abs_root):
            for name in files:
                abs_path = os.path.join(dirpath, name)
                rel = os.path.relpath(abs_path, REPO_ROOT).replace(os.sep, "/")
                if owns(rel):
                    found.add(rel)
    if os.path.isfile(os.path.join(REPO_ROOT, OUT_ENTRY)):
        found.add(OUT_ENTRY)
    return found


def owns(dest_rel):
    """Whether this generator may report/remove `dest_rel` as an adapter.

    Read off the `VENDORS` table: a root with no prefix is owned outright;
    under a prefixed root (the vendor's own user directory) only the entries
    starting with the prefix are, so a hand-written
    `team-style.instructions.md` or `my-skill/` next to the projections is
    neither `extra` nor deleted.
    """
    for vendor in VENDORS:
        if dest_rel.startswith(vendor.out_root + "/"):
            return dest_rel[len(vendor.out_root) + 1:].startswith(vendor.prefix)
    return False


def diff_against_disk(plan):
    """(missing, stale, extra) — the three ways an adapter tree can drift.

    `stale` is judged on what git records (`_same_bytes`: bytes and the
    execute bit). The other permission bits are deliberately NOT drift:
    git does not record them, so a fresh checkout under umask 002 holds every adapter as 0664 and a
    mode-aware `--check` would go red on a tree git calls clean. The mode is
    the writer's business: `--generate` (`_up_to_date`) also rewrites a
    right-bytes, wrong-mode adapter back to ADAPTER_MODE.
    """
    on_disk = existing_outputs()
    missing, stale = [], []
    for dest_rel, want in sorted(plan.items()):
        abs_path = os.path.join(REPO_ROOT, dest_rel)
        if not os.path.isfile(abs_path):
            missing.append(dest_rel)
        elif not _same_bytes(abs_path, want):
            stale.append(dest_rel)
    extra = sorted(on_disk - set(plan))
    return missing, stale, extra


# Generated artefacts ship 0644, the same mode every sibling generator sets
# (dev-rules §5 SAST; gated by tests/shared/test_sast.py). Without it the
# adapter inherits whatever umask the regenerating host had, and the mode
# difference shows up as repo churn on the next machine.
ADAPTER_MODE = stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH


def _has_adapter_mode(st_mode):
    """Whether *st_mode* is the mode a written adapter ends up with. POSIX:
    exactly ADAPTER_MODE. Windows keeps one permission bit, read-only, and
    reports a writable file as 0o666 whatever was asked: there the
    representable state, writable, is the whole comparison."""
    if os.name == "nt":
        return bool(st_mode & stat.S_IWRITE)
    return stat.S_IMODE(st_mode) == ADAPTER_MODE


def _same_bytes(abs_path, data):
    """Whether *abs_path* holds exactly *data* and no owner execute bit — the
    two things git records about a file (git reads only S_IXUSR for 100755);
    unreadable counts as not."""
    try:
        if os.name != "nt" and os.stat(abs_path).st_mode & stat.S_IXUSR:
            return False
        with open(abs_path, "rb") as fh:
            return fh.read() == data
    except OSError:
        return False


def _up_to_date(abs_path, data):
    """Whether *abs_path* already holds *data* with the adapter mode. Called
    after `check_repo_artifact`, so a file that is there is a regular one;
    anything unreadable is "not up to date" and the write that follows
    reports it."""
    try:
        if not _has_adapter_mode(os.stat(abs_path).st_mode):
            return False
    except OSError:
        return False
    return _same_bytes(abs_path, data)


def write_outputs(plan):
    """Write every adapter that differs from *plan*, then remove the stale
    ones. Returns the removed paths; the written ones are printed once all
    are written — a write that fails part-way names the earlier ones in its
    error (#4250)."""
    # Every target is judged BEFORE any directory is created or any file
    # written (#3981): `makedirs` follows a symlinked ancestor, and a
    # directory created outside the tree, or a file written before a later
    # target is refused, is not undone by refusing afterwards. Each is
    # checked before `_up_to_date` reads it (a FIFO would block the read).
    targets = []
    for dest_rel, data in sorted(plan.items()):
        abs_path = assert_writable_target(dest_rel)
        check_repo_artifact(abs_path)
        targets.append((dest_rel, abs_path, data))
    # #4250: only the adapters that differ in bytes or mode — an up-to-date
    # one is not rewritten, as before — and each of them judged writable
    # (a read-only one, or a directory that takes no new file) before the
    # first is written.
    changed = [(dest_rel, abs_path, data) for dest_rel, abs_path, data in targets
               if not _up_to_date(abs_path, data)]
    write_repo_artifacts([(abs_path, data, ADAPTER_MODE) for _rel, abs_path, data in changed],
                         make_dirs=True)
    for dest_rel, _abs, _data in changed:
        print(f"   wrote {dest_rel}")
    removed = []
    for dest_rel in sorted(existing_outputs() - set(plan)):
        _remove(os.remove, os.path.join(REPO_ROOT, dest_rel))
        removed.append(dest_rel)
        print(f"   removed stale adapter: {dest_rel}")
    # An emptied skill dir left behind would still be discovered by the vendor.
    for out_root in OUT_ROOTS:
        for dirpath, dirs, files in os.walk(os.path.join(REPO_ROOT, out_root),
                                            topdown=False):
            rel = os.path.relpath(dirpath, REPO_ROOT).replace(os.sep, "/")
            if (not files and not dirs and dirpath != os.path.join(REPO_ROOT, out_root)
                    and owns(rel + "/x")):  # never prune a vendor dir we do not own
                _remove(os.rmdir, dirpath)
    return removed


def _remove(remove, path):
    """*remove*(*path*); a refusal is the write class (rc 2, one line), like
    the writes beside it — the stale adapters removed before it are already
    named."""
    try:
        remove(path)
    except OSError as exc:
        raise OutputWriteError(path, exc, action="remove") from exc


def build_parser():
    parser = ToolArgumentParser(
        description=("Project the neutral .agents/ SSOT into the per-vendor "
                     "adapter files (.claude/**), and refresh the AGENTS.md "
                     "skill index."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", action="store_true",
                      help="write the adapters and delete stale ones")
    mode.add_argument("--check", action="store_true",
                      help="report drift without writing (exit 1 on drift)")
    mode.add_argument("--list-outputs", action="store_true",
                      help="print one gitignore-style pattern per generated "
                           "output root, then exit")
    return parser


@exit_on_output_write_error
def main(argv=None):
    try_utf8_stdout()
    args = build_parser().parse_args(argv)

    if args.list_outputs:
        for pattern in output_patterns():
            print(pattern)
        return EXIT_OK

    try:
        plan = planned_outputs()
    except FileNotFoundError as exc:
        print(f"ERROR: SSOT path missing: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except UnsafePath as exc:
        print(f"ERROR: refusing to run — {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except (ValueError, OSError) as exc:
        print(f"ERROR: cannot build the adapter plan: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if args.check:
        missing, stale, extra = diff_against_disk(plan)
        if not (missing or stale or extra):
            print(f"✅ agent adapters in sync ({len(plan)} files from "
                  f"{SSOT_SKILLS}/, {SSOT_ROLES}/, {SSOT_MODEL_TIERS}, "
                  f"{SSOT_PATHS_MAP}, and the {OUT_ENTRY} index)")
            return EXIT_OK
        for label, items in (("missing", missing), ("stale (bytes or mode)", stale),
                             ("extra (no SSOT source)", extra)):
            for item in items:
                print(f"  {label}: {item}", file=sys.stderr)
        print("❌ agent adapters drifted — run `make agent-adapters` "
              "(edit the .agents/ SSOT, never the adapter)", file=sys.stderr)
        return EXIT_VIOLATION

    try:
        removed = write_outputs(plan)
    except UnsafePath as exc:
        print(f"ERROR: refusing to write — {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    print(f"✅ {len(plan)} adapter file(s) in step with the .agents/ SSOT"
          + (f"; {len(removed)} stale one(s) removed" if removed else ""))
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
