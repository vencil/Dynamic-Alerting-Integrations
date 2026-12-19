"""Guards for skill descriptions and their `evals/trigger.json` sets.

Positioning of `evals/trigger.json`: it is a SPECIFICATION for writing each
skill's `description` (which queries it must cover, which it must stay out of).
It is never executed against a model, so a green run here proves shape only,
not that any agent triggers correctly. Reviewing a description change means
reading it against that file by hand.

What is mechanically guarded:
- every skill has an eval set; it parses to {query, should_trigger} items of
  both classes without duplicates; no query names a skill or role (that would
  measure name recall, not description quality);
- every `description` is a single-line scalar of at most 300 characters. Claude
  truncates long skill listings, and the SKIP clause sits at the end, so a long
  description silently loses the part that says when NOT to use the skill.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / ".agents" / "skills"
ROLES = REPO_ROOT / ".agents" / "roles"
SKILL_DIRS = sorted(d for d in SKILLS.iterdir() if (d / "SKILL.md").is_file())
AGENT_NAMES = sorted({d.name for d in SKILL_DIRS} | {p.stem for p in ROLES.glob("*.md")})


def _load(d: Path) -> list:
    return json.loads((d / "evals" / "trigger.json").read_text(encoding="utf-8"))


def test_every_skill_has_an_eval_set_and_every_eval_set_has_a_skill():
    missing = [d.name for d in SKILL_DIRS if not (d / "evals" / "trigger.json").is_file()]
    assert not missing, f"skills without evals/trigger.json: {missing}"
    orphans = [p for p in SKILLS.glob("*/evals/trigger.json") if not (p.parents[1] / "SKILL.md").is_file()]
    assert not orphans, f"eval sets under a dir with no SKILL.md: {orphans}"


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=[d.name for d in SKILL_DIRS])
def test_eval_set_shape(skill_dir: Path):
    items = _load(skill_dir)
    assert isinstance(items, list) and items, "must be a non-empty JSON list"
    for i, it in enumerate(items):
        assert isinstance(it, dict) and set(it) == {"query", "should_trigger"}, f"item {i}: {it}"
        assert isinstance(it["query"], str) and it["query"].strip(), f"item {i}: empty query"
        assert isinstance(it["should_trigger"], bool), f"item {i}: should_trigger not bool"
    classes = {it["should_trigger"] for it in items}
    assert classes == {True, False}, "both should-trigger and should-not queries are required"
    queries = [it["query"] for it in items]
    assert len(set(queries)) == len(queries), "duplicate query in set"


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=[d.name for d in SKILL_DIRS])
def test_no_query_names_a_skill_or_role(skill_dir: Path):
    assert len(AGENT_NAMES) > len(SKILL_DIRS), "roles must be in the name set too"
    assert [n for n in AGENT_NAMES if n.casefold() in "用 VIBE-RELEASE 收尾".casefold()] == ["vibe-release"]
    leaks = [(it["query"], n) for it in _load(skill_dir) for n in AGENT_NAMES
             if n.casefold() in it["query"].casefold()]
    assert not leaks, f"queries naming a skill/role: {leaks}"


MAX_DESCRIPTION_CHARS = 300


def _description_lines(skill_dir: Path) -> list[str]:
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    front = text.split("---", 2)[1]
    return [ln for ln in front.splitlines() if re.match(r"description\s*:", ln)]


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=[d.name for d in SKILL_DIRS])
def test_description_is_a_single_line_scalar(skill_dir: Path):
    lines = _description_lines(skill_dir)
    assert len(lines) == 1, f"{skill_dir.name}: need exactly one description line"
    value = lines[0].split(":", 1)[1].strip()
    assert value and value[0] not in "|>", f"{skill_dir.name}: block scalar description"
    front = (skill_dir / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[1]
    after = front.split(lines[0], 1)[1].splitlines()[1:]
    assert not (after and after[0].startswith((" ", "\t"))), \
        f"{skill_dir.name}: description continues on a following line"


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=[d.name for d in SKILL_DIRS])
def test_description_fits_the_listing_budget(skill_dir: Path):
    value = _description_lines(skill_dir)[0].split(":", 1)[1].strip()
    assert len(value) <= MAX_DESCRIPTION_CHARS, (
        f"{skill_dir.name}: description is {len(value)} chars (> {MAX_DESCRIPTION_CHARS}); "
        "the listing truncates and the SKIP clause is lost")
