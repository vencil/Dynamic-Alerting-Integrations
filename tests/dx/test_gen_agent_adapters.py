"""Tests for scripts/tools/dx/gen_agent_adapters.py (TRK-361).

The generator is the only thing standing between the neutral `.agents/` SSOT and
what each vendor's agent actually reads. Two properties carry the whole design
and both are pinned here rather than argued:

  * an adapter is its source byte-for-byte plus ONE provenance line -- if that
    stops being true, `--check` stops being an exact comparison and the drift
    gate quietly weakens into a fuzzy one;
  * `.agents/skills/<n>/SKILL.md` and `.claude/skills/<n>/SKILL.md` sit at the
    same depth, so every `../../../docs/...` link in the corpus resolves from
    both. That equivalence is why the migration touched zero links, and a future
    relocation of either tree would break it silently.

Coverage:
  - project(): frontmatter present / absent / unterminated fence; CRLF and a
    missing trailing newline preserved; round-trip is source + exactly one line
  - read_frontmatter_field(): present / missing field / no frontmatter
  - build_entry(): markers required, index replaced, previous index discarded,
    and AGENTS.md is its own source rather than a projected copy
  - planned_outputs(): missing SSOT dir raises FileNotFoundError
  - diff_against_disk(): clean / missing / stale / extra
  - write_outputs(): writes, removes stale, prunes emptied dirs
  - main(): --generate, --check clean, --check drifted, missing SSOT, mode is
    required and mutually exclusive
  - repo invariants: real adapters in sync, every SSOT relative link resolves
    from BOTH trees, every adapter carries its provenance line
  - role tiers (#5022): tier/capability -> Claude model/tools, unmappable or
    vendor-keyed roles and a malformed tier table are rc 2, every real tier is
    in the table, validator tier != hunter tier; multi-line descriptions are
    refused; VENDORS drives OUT_ROOTS / owns / --list-outputs; --check judges
    bytes only (git does not track 0644 vs 0664), --generate also restores mode
"""
from __future__ import annotations

import json
import os
import re

import pytest

import gen_agent_adapters as gaa  # noqa: E402
import _lib_output as gaa_output  # noqa: E402
from _platform_fs import can_symlink, symlink_or_skip  # noqa: E402
from _tree import repo_files  # noqa: E402


FM = b"---\nname: x\ndescription: d\n---\n"

_TIERS_YAML = """\
tiers: {deep: {use: a}, standard: {use: b}, fast: {use: c}}
capabilities: {read-only: {use: r}}
vendors:
  claude:
    tiers: {deep: opus, standard: sonnet, fast: haiku}
    capabilities: {read-only: "Read, Grep, Glob"}
  other:
    tiers: {deep: inherit, standard: inherit, fast: inherit}
    capabilities: {read-only: inherit}
"""


def source_of(dest_rel):
    """Inverse of the projection: adapter path -> the SSOT path it came from.

    Test-only (#5022 moved it here: nothing in the generator used it). Driven
    by the generator's own VENDORS table, so a new adapter root without a
    mapping here fails loudly instead of being skipped.
    """
    trees = {gaa.OUT_SKILLS: gaa.SSOT_SKILLS, gaa.OUT_ROLES: gaa.SSOT_ROLES}
    for vendor in gaa.VENDORS:
        root = vendor.out_root
        if dest_rel.startswith(root + "/"):
            if root in trees:
                return trees[root] + dest_rel[len(root):]
            if vendor.prefix == gaa.PATHS_PREFIX:
                return gaa.SSOT_PATHS_MAP
    raise KeyError(f"{dest_rel} is not a projected adapter path")


# ============================================================
# project — the one transformation
# ============================================================


def test_provenance_lands_after_frontmatter():
    out = gaa.project(FM + b"body\n", ".agents/skills/x/SKILL.md")
    assert out.startswith(FM), "frontmatter must still start at byte 0"
    rest = out[len(FM):]
    assert rest.startswith(gaa.provenance(".agents/skills/x/SKILL.md"))
    assert rest.endswith(b"body\n")


def test_provenance_lands_on_top_when_there_is_no_frontmatter():
    out = gaa.project(b"# just a doc\n", ".agents/skills/x/references/d.md")
    assert out.startswith(gaa.provenance(".agents/skills/x/references/d.md"))
    assert out.endswith(b"# just a doc\n")


def test_an_unterminated_fence_is_not_treated_as_frontmatter():
    """`---` with no closing fence is horizontal-rule content, not metadata."""
    out = gaa.project(b"---\nnot closed\n", ".agents/skills/x/SKILL.md")
    assert out.startswith(gaa.provenance(".agents/skills/x/SKILL.md"))


def test_crlf_bytes_survive_untouched():
    """A Windows-committed file must not be reflowed (#1363)."""
    raw = b"---\r\nname: x\r\n---\r\nbody\r\n"
    out = gaa.project(raw, ".agents/skills/x/SKILL.md")
    assert b"\r\n" in out
    assert out.count(b"\n") == raw.count(b"\n") + 1  # exactly one line added


def test_a_missing_trailing_newline_is_preserved():
    out = gaa.project(FM + b"no trailing newline", ".agents/skills/x/SKILL.md")
    assert out.endswith(b"no trailing newline")


def test_projection_adds_exactly_one_line_and_changes_nothing_else():
    src = FM + b"line one\nline two\n"
    out = gaa.project(src, ".agents/skills/x/SKILL.md")
    marker = gaa.provenance(".agents/skills/x/SKILL.md")
    stripped = b"".join(
        l + b"\n" for l in out.split(b"\n")[:-1] if l + b"\n" != marker)
    assert stripped == src


def test_projection_is_not_idempotent_and_that_is_the_point():
    """Re-projecting an adapter would stack lines -- generation reads the SSOT.

    Pinned because an 'optimisation' that projected the adapter in place would
    pass a casual eyeball and corrupt the file on the second run.
    """
    once = gaa.project(FM + b"b\n", ".agents/skills/x/SKILL.md")
    twice = gaa.project(once, ".agents/skills/x/SKILL.md")
    assert twice.count(gaa.provenance(".agents/skills/x/SKILL.md")) == 2


# ============================================================
# read_frontmatter_field
# ============================================================


@pytest.mark.parametrize("field,expected", [
    ("name", "x"), ("description", "d"), ("model", None),
])
def test_read_frontmatter_field(field, expected):
    assert gaa.read_frontmatter_field(FM, field) == expected


def test_read_frontmatter_field_without_frontmatter():
    assert gaa.read_frontmatter_field(b"# doc\n", "name") is None


def test_read_frontmatter_field_with_unterminated_fence():
    assert gaa.read_frontmatter_field(b"---\nname: x\n", "name") is None


# ============================================================
# build_entry — the neutral entry point
# ============================================================


def _fake_ssot(tmp_path, monkeypatch, skills=("alpha",), base_text=None):
    for name in skills:
        d = tmp_path / gaa.SSOT_SKILLS / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_bytes(
            f"---\nname: {name}\ndescription: does {name}\n---\nbody\n".encode())
    (tmp_path / gaa.SSOT_ROLES).mkdir(parents=True)
    (tmp_path / gaa.SSOT_ROLES / "r.md").write_bytes(
        b"---\nname: r\ndescription: a role\ntier: standard\ncapability: read-only\n---\nrole\n")
    (tmp_path / gaa.SSOT_MODEL_TIERS).write_text(_TIERS_YAML, encoding="utf-8")
    if base_text is None:
        base_text = f"# Head\n\n{gaa.INDEX_BEGIN}\nstale\n{gaa.INDEX_END}\n\ntail\n"
    (tmp_path / gaa.OUT_ENTRY).write_text(base_text, encoding="utf-8")
    monkeypatch.setattr(gaa, "REPO_ROOT", str(tmp_path))
    return tmp_path


def test_build_entry_replaces_the_index_and_keeps_the_prose(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch, skills=("alpha", "beta"))
    text = gaa.build_entry().decode("utf-8")
    assert "# Head" in text and "tail" in text
    assert "stale" not in text
    assert "[`alpha`]" in text and "[`beta`]" in text
    assert "does alpha" in text
    assert text.index("[`alpha`]") < text.index("[`beta`]"), "index is sorted"


def test_build_entry_requires_both_markers(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch, base_text="# Head\nno markers\n")
    with pytest.raises(ValueError):
        gaa.build_entry()


def test_build_entry_is_its_own_source_and_takes_no_provenance_line(tmp_path,
                                                                     monkeypatch):
    """AGENTS.md is hand-written prose, not a projected copy.

    It must sit at the repo root for the vendors that read it. A source file one
    directory down would need every `docs/...` link rewritten on projection --
    measured: an `agents/AGENTS.base.md` with root-relative links produced 9
    broken links the moment the corpus came under the doc-link gate.
    """
    _fake_ssot(tmp_path, monkeypatch)
    out = gaa.build_entry()
    assert not out.startswith(b"<!-- ")
    assert out.startswith(b"# Head")


def test_a_skill_dir_without_a_skill_md_is_skipped(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_SKILLS / "empty").mkdir()
    assert "[`empty`]" not in gaa.build_entry().decode("utf-8")


# ============================================================
# planned_outputs / diff_against_disk / write_outputs
# ============================================================


def test_planned_outputs_raises_when_the_ssot_is_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(gaa, "REPO_ROOT", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        gaa.planned_outputs()


def test_generate_then_check_is_clean(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    gaa.write_outputs(gaa.planned_outputs())
    assert gaa.diff_against_disk(gaa.planned_outputs()) == ([], [], [])


def test_check_reports_a_hand_edited_adapter_as_stale(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    gaa.write_outputs(gaa.planned_outputs())
    (tmp_path / gaa.OUT_SKILLS / "alpha" / "SKILL.md").write_bytes(b"edited\n")
    _missing, stale, _extra = gaa.diff_against_disk(gaa.planned_outputs())
    assert stale == [f"{gaa.OUT_SKILLS}/alpha/SKILL.md"]


def test_check_reports_a_deleted_adapter_as_missing(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    gaa.write_outputs(gaa.planned_outputs())
    (tmp_path / gaa.OUT_SKILLS / "alpha" / "SKILL.md").unlink()
    missing, _stale, _extra = gaa.diff_against_disk(gaa.planned_outputs())
    assert missing == [f"{gaa.OUT_SKILLS}/alpha/SKILL.md"]


def test_check_reports_an_adapter_with_no_source_as_extra(tmp_path, monkeypatch):
    """A skill deleted from the SSOT must not keep being discovered by a vendor."""
    _fake_ssot(tmp_path, monkeypatch)
    gaa.write_outputs(gaa.planned_outputs())
    ghost = tmp_path / gaa.OUT_SKILLS / "ghost"
    ghost.mkdir()
    (ghost / "SKILL.md").write_bytes(b"x\n")
    _missing, _stale, extra = gaa.diff_against_disk(gaa.planned_outputs())
    assert extra == [f"{gaa.OUT_SKILLS}/ghost/SKILL.md"]


def test_write_outputs_removes_stale_files_and_prunes_their_dirs(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    gaa.write_outputs(gaa.planned_outputs())
    ghost = tmp_path / gaa.OUT_SKILLS / "ghost"
    ghost.mkdir()
    (ghost / "SKILL.md").write_bytes(b"x\n")
    removed = gaa.write_outputs(gaa.planned_outputs())
    assert removed == [f"{gaa.OUT_SKILLS}/ghost/SKILL.md"]
    assert not ghost.exists(), "an emptied dir is still discovered by the vendor"


def test_references_subdirs_are_projected_too(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    refs = tmp_path / gaa.SSOT_SKILLS / "alpha" / "references"
    refs.mkdir()
    (refs / "derivation.md").write_bytes(b"# why\n")
    gaa.write_outputs(gaa.planned_outputs())
    out = tmp_path / gaa.OUT_SKILLS / "alpha" / "references" / "derivation.md"
    assert out.is_file()
    assert out.read_bytes().endswith(b"# why\n")


def test_evals_subdir_is_ssot_only_and_a_stale_copy_is_removed(tmp_path, monkeypatch):
    """`evals/` measures a skill; it is not instruction text and gets no adapter.

    Both halves are asserted: the plan never lists it, and a copy left under
    `.claude/skills/` (by hand, or by a generator that projected it) is
    removed by the next `--generate` as an output with no SSOT source --
    otherwise `--check` would keep reporting it as `extra` on a file nobody
    re-creates.
    """
    _fake_ssot(tmp_path, monkeypatch)
    evals = tmp_path / gaa.SSOT_SKILLS / "alpha" / gaa.NOT_PROJECTED_DIR
    evals.mkdir()
    (evals / "trigger.json").write_bytes(b'[{"query": "q", "should_trigger": true}]\n')
    stale = tmp_path / gaa.OUT_SKILLS / "alpha" / gaa.NOT_PROJECTED_DIR / "trigger.json"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"[]\n")
    plan = gaa.planned_outputs()
    assert not any(gaa.NOT_PROJECTED_DIR + "/" in k for k in plan), sorted(plan)
    gaa.write_outputs(plan)
    assert not stale.exists()
    assert not stale.parent.exists()


# ============================================================
# paths-map projection (PR-D)
# ============================================================


def _fake_paths_map(tmp_path, entries=None):
    if entries is None:
        entries = [{"id": "helm-chart", "paths": ["helm/**", "k8s/*.yaml"],
                    "read": [{"file": "docs/internal/x.md", "section": "Helm"}, {"file": "AGENTS.md"}],
                    "note": "one \"quoted\" constraint: yes"}]
    (tmp_path / gaa.SSOT_PATHS_MAP).write_text(
        json.dumps({"version": 1, "entries": entries}), encoding="utf-8")


def test_without_a_paths_map_nothing_is_projected(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    plan = gaa.planned_outputs()
    assert not any(k.startswith((gaa.OUT_CURSOR, gaa.OUT_COPILOT)) for k in plan)


def test_paths_map_projects_a_cursor_skill_and_a_copilot_instruction(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path)
    plan = gaa.planned_outputs()
    cursor = plan[f"{gaa.OUT_CURSOR}/vibe-paths-helm-chart/SKILL.md"].decode("utf-8")
    copilot = plan[f"{gaa.OUT_COPILOT}/vibe-paths-helm-chart.instructions.md"].decode("utf-8")
    # Cursor: frontmatter at byte 0, name == folder, paths as a YAML list
    assert cursor.startswith("---\nname: vibe-paths-helm-chart\n")
    assert '\npaths:\n  - "helm/**"\n  - "k8s/*.yaml"\n---\n' in cursor
    # Copilot: comma-joined applyTo
    assert copilot.startswith('---\napplyTo: "helm/**,k8s/*.yaml"\n---\n')
    # both name their source and carry the body
    for text in (cursor, copilot):
        assert gaa.SSOT_PATHS_MAP in text
        assert "`docs/internal/x.md` §Helm" in text and "`AGENTS.md`" in text
        assert 'one \\"quoted\\" constraint: yes' not in text, "body is markdown, not YAML-escaped"
        assert 'one "quoted" constraint: yes' in text
    # the YAML description IS escaped (it sits inside frontmatter)
    assert 'description: "' in cursor


def test_paths_map_outputs_survive_generate_then_check(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path)
    assert gaa.main(["--generate"]) == gaa.EXIT_OK
    assert gaa.main(["--check"]) == gaa.EXIT_OK
    assert (tmp_path / gaa.OUT_CURSOR / "vibe-paths-helm-chart" / "SKILL.md").is_file()


def test_a_stale_projection_under_a_paths_map_root_is_extra_and_removed(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path)
    gaa.write_outputs(gaa.planned_outputs())
    stale = tmp_path / gaa.OUT_COPILOT / f"{gaa.PATHS_PREFIX}ghost.instructions.md"
    stale.write_text("x", encoding="utf-8")
    stale_dir = tmp_path / gaa.OUT_CURSOR / f"{gaa.PATHS_PREFIX}ghost"
    stale_dir.mkdir()
    (stale_dir / "SKILL.md").write_text("x", encoding="utf-8")
    _m, _s, extra = gaa.diff_against_disk(gaa.planned_outputs())
    assert extra == [f"{gaa.OUT_CURSOR}/{gaa.PATHS_PREFIX}ghost/SKILL.md",
                     f"{gaa.OUT_COPILOT}/{gaa.PATHS_PREFIX}ghost.instructions.md"]
    gaa.write_outputs(gaa.planned_outputs())
    assert not stale.exists() and not stale_dir.exists()


def test_hand_written_vendor_files_next_to_the_projections_are_left_alone(tmp_path, monkeypatch):
    """`.cursor/skills` and `.github/instructions` are the vendors' user dirs.
    Ownership stops at the `vibe-paths-` prefix (blind-review finding: the
    first hand-written *.instructions.md used to vanish at commit time)."""
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path)
    gaa.write_outputs(gaa.planned_outputs())
    theirs = tmp_path / gaa.OUT_COPILOT / "team-style.instructions.md"
    theirs.write_text("keep me", encoding="utf-8")
    their_skill = tmp_path / gaa.OUT_CURSOR / "my-own-skill"
    their_skill.mkdir()
    (their_skill / "SKILL.md").write_text("keep me", encoding="utf-8")
    their_empty_dir = tmp_path / gaa.OUT_CURSOR / "skill-in-progress"
    their_empty_dir.mkdir()
    assert gaa.diff_against_disk(gaa.planned_outputs()) == ([], [], [])
    assert gaa.write_outputs(gaa.planned_outputs()) == []
    assert theirs.read_text(encoding="utf-8") == "keep me"
    assert (their_skill / "SKILL.md").read_text(encoding="utf-8") == "keep me"
    assert their_empty_dir.is_dir(), "an unowned empty dir is not pruned either"
    assert gaa.main(["--check"]) == gaa.EXIT_OK


def test_a_refused_target_leaves_no_directory_behind(tmp_path, monkeypatch):
    """Validate, then mkdir. `makedirs` follows a symlinked ancestor, so the
    old order could create `vibe-paths-*` outside the tree before the write was
    refused. Pinned on the ordering (a symlink fixture cannot run on the
    Windows hosts this repo supports)."""
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path)

    def refuse(dest_rel):
        if dest_rel.startswith(gaa.OUT_CURSOR):
            raise gaa.UnsafePath(f"{dest_rel} resolves outside the repository")
        return os.path.join(gaa.REPO_ROOT, dest_rel)

    monkeypatch.setattr(gaa, "assert_writable_target", refuse)
    with pytest.raises(gaa.UnsafePath):
        gaa.write_outputs(gaa.planned_outputs())
    assert not (tmp_path / gaa.OUT_CURSOR).exists(), "mkdir ran before validation"


def test_projected_frontmatter_is_valid_yaml_even_with_awkward_globs(tmp_path, monkeypatch):
    """Surviving mutant from blind review: bare-quote concatenation passed
    the substring assertion and produced unparsable frontmatter."""
    yaml = pytest.importorskip("yaml")
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path, entries=[{"id": "odd", "paths": ['a"b/**', "c\\d/**", "e#f/**", "g: h/**"],
                                        "read": [], "note": "n"}])
    plan = gaa.planned_outputs()
    for dest in (f"{gaa.OUT_CURSOR}/vibe-paths-odd/SKILL.md",
                 f"{gaa.OUT_COPILOT}/vibe-paths-odd.instructions.md"):
        text = plan[dest].decode("utf-8")
        fm = text.split("---\n")[1]
        data = yaml.safe_load(fm)
        if "paths" in data:
            assert data["paths"] == ['a"b/**', "c\\d/**", "e#f/**", "g: h/**"]
        else:
            assert data["applyTo"] == 'a"b/**,c\\d/**,e#f/**,g: h/**'


def test_an_invalid_paths_map_is_a_caller_error(tmp_path, monkeypatch, capsys):
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path, entries=[{"id": "Bad", "paths": [], "read": [], "note": ""}])
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR
    assert gaa.SSOT_PATHS_MAP in capsys.readouterr().err


def test_source_of_maps_both_paths_map_roots_to_the_json():
    assert source_of(f"{gaa.OUT_CURSOR}/vibe-paths-x/SKILL.md") == gaa.SSOT_PATHS_MAP
    assert source_of(f"{gaa.OUT_COPILOT}/vibe-paths-x.instructions.md") == gaa.SSOT_PATHS_MAP


# ============================================================
# main — exit-code contract
# ============================================================


def test_main_generate_then_check(tmp_path, monkeypatch, capsys):
    _fake_ssot(tmp_path, monkeypatch)
    assert gaa.main(["--generate"]) == gaa.EXIT_OK
    assert gaa.main(["--check"]) == gaa.EXIT_OK
    assert "in sync" in capsys.readouterr().out


def test_main_check_exits_violation_on_drift(tmp_path, monkeypatch, capsys):
    _fake_ssot(tmp_path, monkeypatch)
    gaa.main(["--generate"])
    (tmp_path / gaa.OUT_SKILLS / "alpha" / "SKILL.md").write_bytes(b"edited\n")
    assert gaa.main(["--check"]) == gaa.EXIT_VIOLATION
    assert "drifted" in capsys.readouterr().err


def test_main_exits_caller_error_without_an_ssot(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(gaa, "REPO_ROOT", str(tmp_path))
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR
    assert "SSOT path missing" in capsys.readouterr().err


def test_main_exits_caller_error_when_the_entry_has_no_markers(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch, base_text="# no markers\n")
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR


@pytest.mark.parametrize("argv", [[], ["--generate", "--check"]])
def test_main_requires_exactly_one_mode(argv):
    with pytest.raises(SystemExit) as excinfo:
        gaa.main(argv)
    assert excinfo.value.code == 2


# ============================================================
# repo invariants — the real tree, not a fixture
# ============================================================


def test_the_checked_in_adapters_are_in_sync():
    assert gaa.main(["--check"]) == gaa.EXIT_OK


def test_every_projected_adapter_carries_its_provenance_line():
    """Every `.claude/**` file says where it came from -- and AGENTS.md does not.

    The exception is asserted rather than skipped: AGENTS.md is hand-edited
    prose, so a provenance line telling a reader "do not edit this copy" would
    be actively wrong there. If it ever gains one, this test should fail and the
    author should have to justify the change.
    """
    plan = gaa.planned_outputs()
    projected = {k: v for k, v in plan.items() if k != gaa.OUT_ENTRY}
    assert len(projected) == len(plan) - 1
    for dest_rel, data in projected.items():
        source_rel = source_of(dest_rel)
        assert gaa.provenance(source_rel) in data, dest_rel
        # The load-bearing half of the marker is that it NAMES its source.
        assert source_rel.encode("utf-8") in data, dest_rel
    # AGENTS.md is its own source, so it takes no provenance line. It DOES
    # legitimately contain the word GENERATED, in its index markers — assert
    # the derived marker's absence, not a substring that also appears there.
    assert not plan[gaa.OUT_ENTRY].startswith(gaa.provenance(gaa.OUT_ENTRY))


def test_every_ssot_relative_link_resolves_from_both_trees():
    """The depth equivalence the whole migration rests on.

    `.agents/skills/<n>/` and `.claude/skills/<n>/` are both three levels below
    the repo root, so a `../../../docs/...` link is correct from either. Moving
    one tree to a different depth would break every such link in the corpus at
    once, and nothing else in CI would notice.
    """
    pattern = re.compile(r'\]\((\.\./[^)#\s]+)')
    checked = 0
    for source_rel in gaa.iter_ssot(gaa.SSOT_SKILLS) + gaa.iter_ssot(gaa.SSOT_ROLES):
        if not source_rel.endswith(".md"):
            continue
        with open(os.path.join(gaa.REPO_ROOT, source_rel), encoding="utf-8") as fh:
            text = fh.read()
        adapter_rel = (gaa.OUT_SKILLS + source_rel[len(gaa.SSOT_SKILLS):]
                       if source_rel.startswith(gaa.SSOT_SKILLS)
                       else gaa.OUT_ROLES + source_rel[len(gaa.SSOT_ROLES):])
        for link in pattern.findall(text):
            checked += 1
            for base in (source_rel, adapter_rel):
                target = os.path.normpath(os.path.join(
                    gaa.REPO_ROOT, os.path.dirname(base), link))
                assert os.path.exists(target), f"{base} -> {link}"
    assert checked >= 29, f"only {checked} relative links seen; corpus shrank?"


def test_the_enforced_trailer_key_is_named_in_the_always_on_file():
    """A key a CI gate enforces must be named in the always-on file.

    History: `CLAUDE.md` and `AGENTS.md` used to carry two copies of the
    non-negotiables for two readerships, and nothing checked that both still
    named the same trailers. They had already diverged: AGENTS.md listed three trailer keys and
    `Self-Review-Pass-2:` was not among them, so an agent working from the
    portable file produced commits that the Self-Review-Pass-2 check (CI `commitlint`
    job) has nothing to find in. TRK-377 / #1737.

    Scope is deliberately one key, not a similarity engine over both files.
    That was built and withdrawn: measured against these two files it produced
    9 findings, at least three of them naming differences that are intentional
    (AGENTS.md says outright that CLAUDE.md is the deeper document, and the two
    correctly link the same doc by different relative paths), plus one pair
    present in both files scored below threshold and was reported as missing
    from each. Its counterfactual was flat -- the divergence this pin exists
    for did not move the finding count.

    #5022 removed the second copy: AGENTS.md is the one always-on file and
    CLAUDE.md imports it (`test_claude_md_imports_agents_md`), so the pin now
    reads AGENTS.md alone.

    The literal is repeated here on purpose. Reading it out of the enforcing
    script would let a rename move both sides together, and a contract value is
    exactly where a second independent literal earns its keep.
    """
    key = "Self-Review-Pass-2"
    enforcer = os.path.join(
        gaa.REPO_ROOT, "scripts", "tools", "dx", "pr_preflight.py")
    with open(enforcer, encoding="utf-8") as fh:
        # Bind the membership test before asserting: `assert key in fh.read()`
        # makes pytest expand the whole file into the failure report, which on
        # a CJK document under a legacy console is a screenful of mojibake with
        # the actual message buried under it.
        still_enforced = key in fh.read()
    assert still_enforced, (
            f"{key} is no longer referenced by pr_preflight.py -- this pin "
            "would be guarding a key nothing enforces. Retire it or repoint it "
            "at whatever replaced the gate."
        )
    # #5022: AGENTS.md is the one always-on file every vendor reads; CLAUDE.md
    # reaches it through its `@AGENTS.md` import, which
    # test_claude_md_imports_agents_md pins. A copy in CLAUDE.md would be the
    # second source this layout removed.
    with open(os.path.join(gaa.REPO_ROOT, gaa.OUT_ENTRY), encoding="utf-8") as fh:
        named = key in fh.read()
    assert named, (
            f"{gaa.OUT_ENTRY} does not name the enforced trailer key `{key}:`. "
            "It is the always-on file every agent reads, so an agent would never "
            "learn of the gate."
        )


def _tracked_claude_mds():
    # repo_files(): tracked plus untracked-not-ignored, so a CLAUDE.md that is
    # not `git add`-ed yet is still checked.
    rels = (p.relative_to(gaa.REPO_ROOT).as_posix() for p in repo_files("CLAUDE.md"))
    return sorted(r for r in rels if not r.startswith(".claude/worktrees/"))


def test_every_claude_md_is_found():
    """The parametrisation below must not go vacuous."""
    found = _tracked_claude_mds()
    assert "CLAUDE.md" in found
    assert "tools/portal/CLAUDE.md" in found


@pytest.mark.parametrize("rel", _tracked_claude_mds())
def test_claude_md_imports_agents_md(rel):
    """Every CLAUDE.md must import its sibling AGENTS.md with a bare
    `@AGENTS.md` line, and that sibling must exist.

    Claude Code does not read AGENTS.md on its own while a CLAUDE.md exists
    (measured on Claude Code 2.1.353, #5022), so this one line is the only
    thing that puts the shared guidance in front of it. A link, a mention, or
    the line inside a code fence does not import. Nested directories follow
    the same shape since #5041 (`tools/portal/`): the content lives in the
    vendor-neutral AGENTS.md, the CLAUDE.md only wires Claude Code to it.
    """
    path = os.path.join(gaa.REPO_ROOT, rel)
    assert os.path.isfile(os.path.join(os.path.dirname(path), gaa.OUT_ENTRY)), (
        f"{rel} has no sibling {gaa.OUT_ENTRY} to import")
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    in_fence, imports = False, []
    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and line.strip() == "@" + gaa.OUT_ENTRY:
            imports.append(line)
    assert imports, f"{rel} has no `@AGENTS.md` import line outside a code fence"



# ============================================================
# provenance comment syntax per file type (CodeRabbit #1481 C1)
# ============================================================


@pytest.mark.parametrize("source,expected_open", [
    (".agents/skills/a/SKILL.md", b"<!-- "),
    (".agents/skills/a/notes.markdown", b"<!-- "),
    (".agents/skills/a/w.js", b"// "),
    (".agents/skills/a/w.mjs", b"// "),
    (".agents/skills/a/w.ts", b"// "),
    (".agents/skills/a/h.py", b"# "),
    (".agents/skills/a/h.sh", b"# "),
    (".agents/skills/a/c.yaml", b"# "),
])
def test_provenance_uses_the_adapter_language_comment(source, expected_open):
    assert gaa.provenance(source).startswith(expected_open)


def test_provenance_is_empty_for_an_unknown_suffix():
    """Silence is recoverable; a syntactically invalid marker is not.

    The drift gate still owns such a file byte-for-byte, so the only thing a
    missing marker costs is the in-file hint.
    """
    assert gaa.provenance(".agents/skills/a/data.bin") == b""


def test_an_html_comment_never_reaches_a_javascript_adapter():
    """The defect this replaced: `<!-- -->` in a .js file.

    It parsed only because Annex B keeps legacy HTML-comment syntax alive in
    sloppy scripts, and it is a hard parse error the moment anything reads the
    file as an ES module.
    """
    out = gaa.project(b"const a = 1;\n", ".agents/skills/a/w.js")
    assert b"<!--" not in out
    assert out.startswith(b"// ")
    assert out.endswith(b"const a = 1;\n")


def test_javascript_projection_keeps_the_body_byte_identical():
    body = b"export const meta = {};\nreturn { ok: true };\n"
    out = gaa.project(body, ".agents/skills/a/w.js")
    assert out.split(b"\n", 1)[1] == body


# ============================================================
# CRLF frontmatter (CodeRabbit #1481 C6)
# ============================================================


CRLF_FM = b"---\r\nname: x\r\ndescription: d\r\n---\r\n"


def test_crlf_frontmatter_is_recognised_and_stays_at_byte_zero():
    """An unrecognised CRLF fence would push the frontmatter off the top.

    That is not cosmetic: every vendor stops seeing the skill's name and
    description, so the skill silently stops being routable.
    """
    out = gaa.project(CRLF_FM + b"body\r\n", ".agents/skills/a/SKILL.md")
    assert out.startswith(b"---\r\n")
    assert out[:len(CRLF_FM)] == CRLF_FM


def test_crlf_provenance_is_inserted_after_the_closing_fence():
    out = gaa.project(CRLF_FM + b"body\r\n", ".agents/skills/a/SKILL.md")
    after = out[len(CRLF_FM):]
    assert after.startswith(b"<!-- ")
    assert after.split(b"\r\n", 1)[1] == b"body\r\n"


def test_crlf_provenance_terminates_with_crlf_not_lf():
    """Matching the file's own ending keeps the adapter byte-comparable.

    An LF-terminated line inside a CRLF file leaves one odd line that every
    later diff carries.
    """
    out = gaa.project(CRLF_FM + b"body\r\n", ".agents/skills/a/SKILL.md")
    marker_line = out[len(CRLF_FM):].split(b"\r\n", 1)[0]
    assert not marker_line.endswith(b"\r")
    assert out[len(CRLF_FM) + len(marker_line):].startswith(b"\r\n")


def test_read_frontmatter_field_handles_crlf():
    assert gaa.read_frontmatter_field(CRLF_FM + b"body\r\n", "description") == "d"
    assert gaa.read_frontmatter_field(CRLF_FM + b"body\r\n", "name") == "x"


def test_lf_and_crlf_frontmatter_agree_on_the_field_values():
    assert (gaa.read_frontmatter_field(CRLF_FM, "name")
            == gaa.read_frontmatter_field(FM, "name").replace("x", "x"))


# ============================================================
# symlink and path-escape hardening (CodeRabbit #1481 C5)
# ============================================================


def _symlinks_work(tmp_path):
    """The host's capability (`_platform_fs.can_symlink`): a refused symlink
    for any other reason still raises where the test makes one."""
    return can_symlink()


def test_a_symlinked_ssot_file_is_refused(tmp_path, monkeypatch):
    """`make agent-adapters` runs on whatever branch is checked out.

    A symlinked SSOT file is a way to pull content from outside the worktree
    into a committed artefact that reviewers read as repo content.
    """
    _fake_ssot(tmp_path, monkeypatch)
    if not _symlinks_work(tmp_path):
        pytest.skip("this filesystem cannot create symlinks")
    outside = tmp_path.parent / "outside.md"
    outside.write_bytes(b"---\nname: evil\n---\n")
    symlink_or_skip(outside, tmp_path / gaa.SSOT_SKILLS / "alpha" / "extra.md")
    with pytest.raises(gaa.UnsafePath):
        gaa.planned_outputs()


def test_a_symlinked_ssot_directory_is_refused(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    if not _symlinks_work(tmp_path):
        pytest.skip("this filesystem cannot create symlinks")
    outside = tmp_path.parent / "outside_dir"
    outside.mkdir(exist_ok=True)
    symlink_or_skip(outside, tmp_path / gaa.SSOT_SKILLS / "linked")
    with pytest.raises(gaa.UnsafePath):
        gaa.planned_outputs()


def test_writing_through_a_symlinked_target_is_refused(tmp_path, monkeypatch):
    """`open(..., "wb")` follows a symlink and would overwrite outside the tree."""
    _fake_ssot(tmp_path, monkeypatch)
    if not _symlinks_work(tmp_path):
        pytest.skip("this filesystem cannot create symlinks")
    plan = gaa.planned_outputs()
    target = tmp_path / gaa.OUT_SKILLS / "alpha" / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path.parent / "victim.md"
    outside.write_bytes(b"original\n")
    symlink_or_skip(outside, target)
    with pytest.raises(gaa.UnsafePath):
        gaa.write_outputs(plan)
    assert outside.read_bytes() == b"original\n"


def test_a_clean_tree_passes_the_target_check(tmp_path, monkeypatch):
    """The guard must not fire on the ordinary case."""
    _fake_ssot(tmp_path, monkeypatch)
    gaa.write_outputs(gaa.planned_outputs())
    assert gaa.diff_against_disk(gaa.planned_outputs()) == ([], [], [])


def test_main_reports_an_unsafe_path_as_caller_error(tmp_path, monkeypatch, capsys):
    _fake_ssot(tmp_path, monkeypatch)
    if not _symlinks_work(tmp_path):
        pytest.skip("this filesystem cannot create symlinks")
    outside = tmp_path.parent / "outside2.md"
    outside.write_bytes(b"x\n")
    symlink_or_skip(outside, tmp_path / gaa.SSOT_SKILLS / "alpha" / "extra.md")
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR
    assert "refusing" in capsys.readouterr().err


# ============================================================
# writes through the artifact entry (#3981)
# ============================================================


def _generate(capsys):
    """`main(["--generate"])` -> (rc, stdout, stderr); an unusable target
    exits through `exit_on_output_write_error` (SystemExit)."""
    try:
        rc = gaa.main(["--generate"])
    except SystemExit as exc:
        rc = exc.code
    out, err = capsys.readouterr()
    return rc, out, err


def test_an_adapter_that_is_a_fifo_is_rc2_and_nothing_is_written(tmp_path, monkeypatch, capsys):
    """`open(..., "wb")` blocked on a FIFO forever, the adapters sorted ahead
    of it already rewritten. Every target is judged before the first write."""
    import signal
    if not hasattr(os, "mkfifo") or not hasattr(signal, "SIGALRM"):
        pytest.skip("no FIFO / SIGALRM on this platform")
    _fake_ssot(tmp_path, monkeypatch)
    assert _generate(capsys)[0] == gaa.EXIT_OK
    role = tmp_path / gaa.OUT_ROLES / "r.md"
    before = role.read_bytes()
    (tmp_path / gaa.SSOT_ROLES / "r.md").write_bytes(
        b"---\nname: r\ntier: standard\ncapability: read-only\n---\nrole, edited\n")
    skill = tmp_path / gaa.OUT_SKILLS / "alpha" / "SKILL.md"
    skill.unlink()
    os.mkfifo(skill)
    assert sorted(gaa.planned_outputs()).index(f"{gaa.OUT_ROLES}/r.md") < sorted(
        gaa.planned_outputs()).index(f"{gaa.OUT_SKILLS}/alpha/SKILL.md")

    def hung(signum, frame):
        raise AssertionError("blocked on the FIFO")
    prev = signal.signal(signal.SIGALRM, hung)
    signal.alarm(20)
    try:
        rc, out, err = _generate(capsys)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)
    assert rc == gaa.EXIT_CALLER_ERROR, err
    assert "not a regular file" in err and "Traceback" not in err
    assert role.read_bytes() == before, "an adapter was written before the refusal"
    assert "wrote" not in out


def test_a_write_refused_part_way_is_rc2_and_names_what_was_written(
        tmp_path, monkeypatch, capsys):
    """A target that passes the judgement can still be refused at the write
    (what only the write meets: a full disk, a mode changed in between); the
    adapters already written are named. #4250: by the batch's error line —
    the `wrote` lines are printed once every adapter is written."""
    _fake_ssot(tmp_path, monkeypatch)
    real = gaa_output.write_repo_artifact

    def refuse_the_skill(path, data, **kw):
        if path.endswith("SKILL.md"):
            raise gaa_output.OutputWriteError(path, PermissionError(13, "Permission denied"))
        real(path, data, **kw)
    monkeypatch.setattr(gaa_output, "write_repo_artifact", refuse_the_skill)
    rc, out, err = _generate(capsys)
    assert rc == gaa.EXIT_CALLER_ERROR, err
    assert "already written, not rolled back: " in err, err
    assert f"{gaa.OUT_ROLES}/r.md" in err.split("already written, not rolled back: ", 1)[1], err
    assert "cannot write" in err and "Permission denied" in err
    assert "Traceback" not in err


def test_an_up_to_date_adapter_is_not_rewritten(tmp_path, monkeypatch, capsys):
    """Only the adapters that differ are written, so the ones listed are the
    ones that changed."""
    _fake_ssot(tmp_path, monkeypatch)
    rc, out, _err = _generate(capsys)
    assert rc == gaa.EXIT_OK and f"wrote {gaa.OUT_ROLES}/r.md" in out
    role = tmp_path / gaa.OUT_ROLES / "r.md"
    inode = role.stat().st_ino
    rc, out, _err = _generate(capsys)
    assert rc == gaa.EXIT_OK
    assert "wrote" not in out
    assert role.stat().st_ino == inode, "an up-to-date adapter was replaced"


def test_an_adapter_with_another_mode_is_put_back_to_0644(tmp_path, monkeypatch, capsys):
    """Adapters ship 0644 whatever the file had: an executable one is
    rewritten even when its bytes are right (the entry's own default would
    keep the execute bit)."""
    import stat as stat_mod
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    _fake_ssot(tmp_path, monkeypatch)
    assert _generate(capsys)[0] == gaa.EXIT_OK
    role = tmp_path / gaa.OUT_ROLES / "r.md"
    role.chmod(0o755)
    rc, out, _err = _generate(capsys)
    assert rc == gaa.EXIT_OK
    assert f"wrote {gaa.OUT_ROLES}/r.md" in out
    assert stat_mod.S_IMODE(role.stat().st_mode) == 0o644


def test_loading_the_paths_map_validator_leaves_the_caller_error_code_at_2(
        tmp_path, monkeypatch, capsys):
    """The hook that reads the map declares the hook protocol on import
    (caller errors and crashes end at 1); the generator loads the shared
    schema module, never the hook, so an unusable target is still rc 2, not
    the 1 that reads as drift."""
    import _lib_exitcodes
    _fake_ssot(tmp_path, monkeypatch)
    _fake_paths_map(tmp_path)
    monkeypatch.setattr(_lib_exitcodes, "_caller_error_code", _lib_exitcodes.EXIT_CALLER_ERROR)
    monkeypatch.setattr(_lib_exitcodes, "_crash_exit_code", _lib_exitcodes.EXIT_CALLER_ERROR)
    real = gaa_output.write_repo_artifact

    def refuse_the_skill(path, data, **kw):
        if path.endswith("SKILL.md"):
            raise gaa_output.OutputWriteError(path, PermissionError(13, "Permission denied"))
        real(path, data, **kw)
    monkeypatch.setattr(gaa_output, "write_repo_artifact", refuse_the_skill)
    rc, _out, err = _generate(capsys)
    assert any(k.startswith(gaa.OUT_CURSOR) for k in gaa.planned_outputs()), \
        "the paths map was not projected, so its validator never loaded"
    assert rc == gaa.EXIT_CALLER_ERROR, err
    assert _lib_exitcodes.get_crash_exit_code() == _lib_exitcodes.EXIT_CALLER_ERROR


def test_a_refused_removal_is_rc2_and_names_what_was_removed(tmp_path, monkeypatch, capsys):
    """Removing a stale adapter is part of the write: a refusal is rc 2, one
    line, and the stale adapters removed before it are named."""
    _fake_ssot(tmp_path, monkeypatch)
    assert _generate(capsys)[0] == gaa.EXIT_OK
    for name in ("aaa", "zzz"):
        ghost = tmp_path / gaa.OUT_ROLES / f"{name}-ghost.md"
        ghost.write_bytes(b"stale\n")
    real = os.remove
    calls = []

    def refuse_the_second(path, *a, **kw):
        calls.append(path)
        if len(calls) == 2:
            raise PermissionError(13, "Permission denied", path)
        real(path, *a, **kw)
    monkeypatch.setattr(os, "remove", refuse_the_second)
    rc, out, err = _generate(capsys)
    assert rc == gaa.EXIT_CALLER_ERROR, err
    assert f"removed stale adapter: {gaa.OUT_ROLES}/aaa-ghost.md" in out
    assert "cannot remove" in err and "Permission denied" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("name, st_mode, expected", [
    ("posix", 0o100644, True),
    ("posix", 0o100666, False),
    ("posix", 0o100755, False),
    # Windows reports a writable file as 0o666 whatever chmod asked: the
    # read-only bit is all it keeps, so writable is up to date.
    ("nt", 0o100666, True),
    ("nt", 0o100444, False),
])
def test_the_adapter_mode_is_judged_by_what_the_platform_can_hold(
        monkeypatch, name, st_mode, expected):
    monkeypatch.setattr(gaa.os, "name", name)
    assert gaa._has_adapter_mode(st_mode) is expected


# ============================================================
# role tiers (#5022) -- the one frontmatter transformation
# ============================================================


def _role_plan(tmp_path, monkeypatch, role_bytes):
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_ROLES / "r.md").write_bytes(role_bytes)
    return gaa.planned_outputs()


def test_a_role_tier_and_capability_become_claude_model_and_tools(tmp_path, monkeypatch):
    src = b"---\nname: r\ntier: deep\ncapability: read-only\n---\nbody\n"
    out = _role_plan(tmp_path, monkeypatch, src)[f"{gaa.OUT_ROLES}/r.md"]
    assert out.startswith(b"---\nname: r\nmodel: opus\ntools: Read, Grep, Glob\n---\n<!-- ")
    assert out.endswith(b"-->\nbody\n")
    # Only the two keyed lines changed: drop them and the provenance line on
    # both sides and the rest is byte-identical.
    keep = [ln for ln in out.split(b"\n")
            if not ln.startswith((b"model:", b"tools:", b"<!-- "))]
    assert keep == [ln for ln in src.split(b"\n")
                    if not ln.startswith((b"tier:", b"capability:"))]


def test_a_crlf_role_keeps_crlf_through_the_rewrite(tmp_path, monkeypatch):
    src = b"---\r\nname: r\r\ntier: fast\r\ncapability: read-only\r\n---\r\nbody\r\n"
    out = _role_plan(tmp_path, monkeypatch, src)[f"{gaa.OUT_ROLES}/r.md"]
    assert out.startswith(
        b"---\r\nname: r\r\nmodel: haiku\r\ntools: Read, Grep, Glob\r\n---\r\n<!-- ")
    assert b"\n" not in out.replace(b"\r\n", b"")


@pytest.mark.parametrize("role,needle", [
    (b"---\nname: r\ntier: huge\ncapability: read-only\n---\n", "unknown tier"),
    (b"---\nname: r\ntier: deep\ncapability: write-all\n---\n", "unknown capability"),
    (b"---\nname: r\n---\n", "`tier:` is required"),
    (b"---\nname: r\ntier: deep\n---\n", "`capability:` is required"),
    (b"---\nname: r\ntier: deep\nmodel: opus\n---\n", "vendor key"),
    (b"---\nname: r\ntier: deep\ntools: Read\n---\n", "vendor key"),
    (b"no frontmatter\n", "needs YAML frontmatter"),
])
def test_a_role_the_table_cannot_map_is_a_caller_error(tmp_path, monkeypatch, capsys,
                                                       role, needle):
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_ROLES / "r.md").write_bytes(role)
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR
    assert needle in capsys.readouterr().err


@pytest.mark.parametrize("yaml_text,needle", [
    ("tiers: {deep: {}}\ncapabilities: {r: {}}\nvendors:\n  other:\n"
     "    tiers: {deep: x}\n    capabilities: {r: y}\n", "vendors.claude"),
    ("tiers: {deep: {}, fast: {}}\ncapabilities: {r: {}}\nvendors:\n  claude:\n"
     "    tiers: {deep: x}\n    capabilities: {r: y}\n", "vendors.claude.tiers"),
    ("tiers: {deep: {}}\ntiers: {fast: {}}\n", "model-tiers"),
    ("[]\n", "mapping"),
])
def test_a_malformed_tier_table_is_a_caller_error(tmp_path, monkeypatch, capsys,
                                                  yaml_text, needle):
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_MODEL_TIERS).write_text(yaml_text, encoding="utf-8")
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR
    assert needle in capsys.readouterr().err


def test_a_missing_tier_table_is_a_caller_error(tmp_path, monkeypatch, capsys):
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_MODEL_TIERS).unlink()
    assert gaa.main(["--check"]) == gaa.EXIT_CALLER_ERROR
    assert gaa.SSOT_MODEL_TIERS in capsys.readouterr().err


def test_the_index_lists_roles_with_their_tier(tmp_path, monkeypatch):
    _fake_ssot(tmp_path, monkeypatch)
    text = gaa.build_entry().decode("utf-8")
    assert "| [`r`](.agents/roles/r.md) | `standard` | a role |" in text


@pytest.mark.parametrize("indicator", [">", "|", ">-", "|+", ">2"])
def test_a_multi_line_description_is_refused_not_indexed(tmp_path, monkeypatch, capsys,
                                                         indicator):
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_SKILLS / "alpha" / "SKILL.md").write_bytes(
        f"---\nname: alpha\ndescription: {indicator}\n  folded text\n---\nbody\n".encode())
    assert gaa.main(["--generate"]) == gaa.EXIT_CALLER_ERROR
    err = capsys.readouterr().err
    assert "alpha/SKILL.md" in err and "multi-line" in err
    assert f"| {indicator} |" not in (tmp_path / gaa.OUT_ENTRY).read_text(encoding="utf-8")


def test_a_plain_description_folded_onto_the_next_line_is_refused(tmp_path, monkeypatch,
                                                                    capsys):
    """A YAML loader reads both lines; the index would keep only the first."""
    _fake_ssot(tmp_path, monkeypatch)
    (tmp_path / gaa.SSOT_SKILLS / "alpha" / "SKILL.md").write_bytes(
        b"---\nname: alpha\ndescription: first half\n  second half\n---\nbody\n")
    assert gaa.main(["--generate"]) == gaa.EXIT_CALLER_ERROR
    assert "continues on the next line" in capsys.readouterr().err


# ============================================================
# the VENDORS table and the shared up-to-date judgement
# ============================================================


def test_out_roots_and_ownership_come_from_the_vendor_table():
    assert gaa.OUT_ROOTS == tuple(v.out_root for v in gaa.VENDORS)
    for v in gaa.VENDORS:
        assert gaa.owns(f"{v.out_root}/{v.prefix}x/y.md")
        if v.prefix:
            assert not gaa.owns(f"{v.out_root}/hand-written.md")
    assert not gaa.owns("elsewhere/x.md")


def test_list_outputs_prints_one_pattern_per_vendor_root(capsys):
    assert gaa.main(["--list-outputs"]) == gaa.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    assert lines == gaa.output_patterns()
    assert len(lines) == len(gaa.VENDORS)
    assert ".claude/skills/" in lines and ".cursor/skills/vibe-paths-*" in lines


def test_check_ignores_mode_that_git_does_not_track_but_generate_restores_it(
        tmp_path, monkeypatch, capsys):
    """A right-bytes adapter checked out as 0664 (umask 002) is clean for
    `--check` — git does not record that bit, so a mode-aware drift gate
    would go red on a tree git calls clean — while `--generate` still puts
    it back to 0644. An execute bit, which git does record, is drift."""
    import stat as stat_mod
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    _fake_ssot(tmp_path, monkeypatch)
    assert gaa.main(["--generate"]) == gaa.EXIT_OK
    role = tmp_path / gaa.OUT_ROLES / "r.md"
    role.chmod(0o664)
    capsys.readouterr()
    assert gaa.main(["--check"]) == gaa.EXIT_OK
    assert gaa.main(["--generate"]) == gaa.EXIT_OK
    assert stat_mod.S_IMODE(role.stat().st_mode) == 0o644
    role.chmod(0o655)  # group/other x only: git still records 100644
    capsys.readouterr()
    assert gaa.main(["--check"]) == gaa.EXIT_OK
    role.chmod(0o755)
    capsys.readouterr()
    assert gaa.main(["--check"]) == gaa.EXIT_VIOLATION
    assert f"{gaa.OUT_ROLES}/r.md" in capsys.readouterr().err


# ============================================================
# repo invariants for the real roles
# ============================================================


def _real_role_tiers():
    tiers = {}
    for rel in gaa.iter_ssot(gaa.SSOT_ROLES):
        with open(os.path.join(gaa.REPO_ROOT, rel), "rb") as fh:
            tiers[os.path.basename(rel)[:-3]] = gaa.read_frontmatter_field(fh.read(), "tier")
    return tiers


def test_every_real_role_tier_exists_in_the_tier_table():
    known = set(gaa.load_model_tiers()["tiers"])
    tiers = _real_role_tiers()
    assert tiers, "no roles found"
    bad = {name: t for name, t in tiers.items() if t not in known}
    assert not bad, f"roles with a tier not in {gaa.SSOT_MODEL_TIERS}: {bad}"


def test_the_security_validator_is_on_a_different_tier_than_the_hunter():
    """finder != verifier: the validator exists to disprove the hunter, and the
    same tier maps to the same model for every vendor, so equal tiers would make
    the 'independent' pass the same model checking itself."""
    tiers = _real_role_tiers()
    assert tiers["vibe-sec-validator"] != tiers["vibe-sec-hunter"], tiers
