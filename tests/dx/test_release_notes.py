"""release_notes.py: a release's changes are the fragments the previous
release's commit does not have (ADR-505)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

import generate_changelog as gc
import release_notes as rn
import release_publish as rp

ROOT = Path(__file__).resolve().parents[2]
LATEST = "<!-- latest-release: v2027.1.0; builtin-thresholds: 0123456789ab -->"


def _git(where: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(where), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True, encoding="utf-8",
                          timeout=60).stdout.strip()


def fragment(entry: str, topic: str = "ci", section: str = "Changed", breaking: bool = False,
             created: str = "2026-12-01T00:00:00+00:00") -> str:
    return (f"---\nsection: {section}\ntopic: {topic}\nissues: []\n"
            f"breaking: {str(breaking).lower()}\ncreated: {created}\n---\n{entry}\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A checkout with an `origin`, two fragments and the README committed."""
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, timeout=60)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True, timeout=60)
    _git(work, "remote", "add", "origin", str(origin))
    (work / gc.FRAGMENT_DIR).mkdir()
    add(work, "README", "# not a fragment")
    add(work, "one", fragment("- **one**：[x](docs/a.md)"))
    add(work, "two", fragment("- **⚠️ Breaking：two**：change it", breaking=True))
    (work / rn.CHANGELOG).write_text(f"# Changelog\n\n{LATEST}\n", encoding="utf-8")
    commit(work)
    monkeypatch.setattr(rn, "REPO_ROOT", work)
    monkeypatch.chdir(work)  # released_versions asks the `origin` of the cwd
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return work


def add(work: Path, name: str, text: str) -> None:
    (work / gc.FRAGMENT_DIR / f"{name}.md").write_text(text, encoding="utf-8")


def commit(work: Path, tag: "str | None" = None) -> str:
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "x")
    if tag:
        _git(work, "tag", tag)
        _git(work, "push", "-q", "origin", tag)
    return _git(work, "rev-parse", "HEAD")


def run(work: Path, version: str = "2027.2.0") -> "tuple[int, str, str]":
    out = work.parent / "out"
    rc = rn.main(["--version", version, "--out", str(out)])
    if rc:
        return rc, "", ""
    return rc, *((out / n).read_text(encoding="utf-8") for n in (rn.NOTES, rn.CHANGES))


def test_the_first_date_release_takes_every_fragment(repo, capsys):
    rc, notes, changes = run(repo)
    assert rc == 0, capsys.readouterr()
    head = _git(repo, "rev-parse", "HEAD")
    assert notes.startswith("## 不相容的變更（1）\n\n- **⚠️ Breaking：two**：change it\n")
    assert "**one**" not in notes and "Changed 1。" in notes
    assert changes.index("**⚠️ Breaking：two**") < changes.index("**one**")
    assert f"](https://github.com/{rp.GITHUB_REPO}/blob/{head}/docs/a.md)" in changes
    assert "not a fragment" not in changes and "v2.9.0" in changes


def test_later_ones_take_what_the_previous_release_did_not_have(repo, capsys):
    commit_at = "2027.1.10"
    _git(repo, "commit", "-q", "--allow-empty", "-m", "x")
    _git(repo, "tag", "v2027.1.9")
    _git(repo, "push", "-q", "origin", "v2027.1.9")
    add(repo, "ten", fragment("- **ten**：t"))
    commit(repo, f"v{commit_at}")
    add(repo, "new", fragment("- **new**：n"))
    commit(repo)
    rc, notes, changes = run(repo)
    assert rc == 0, capsys.readouterr()
    assert f"自 v{commit_at} 以來" in changes and "**new**" in changes
    assert not [n for n in ("one", "two", "ten") if f"**{n}**" in changes]
    assert "## 不相容的變更（0）\n\n沒有。" in notes


def test_a_later_release_is_not_the_previous_one(repo):
    commit(_touch(repo), "v2027.2.1")
    assert "v2.9.0" in run(repo, "2027.2.0")[2]


def _touch(work: Path) -> Path:
    add(work, "three", fragment("- **three**：3"))
    return work


def test_an_edited_released_fragment_is_left_out_and_named(repo, capsys):
    _git(repo, "tag", "v2027.1.0")
    _git(repo, "push", "-q", "origin", "v2027.1.0")
    add(repo, "one", fragment("- **one again**：more"))
    (repo / gc.FRAGMENT_DIR / "two.md").unlink()
    commit(repo)
    rc, _notes, changes = run(repo)
    said = capsys.readouterr()
    assert rc == 0 and "one again" not in changes
    assert "::warning" in said.out + said.err and "one.md" in said.out + said.err
    assert "two.md" not in said.out + said.err


def test_a_broken_fragment_stops_it(repo, capsys):
    add(repo, "bad", fragment("- **bad**：x", section="Nope"))
    commit(repo)
    assert run(repo)[0] == 1
    assert "bad.md" in capsys.readouterr().err


def test_an_unreachable_origin_is_rc2(repo, capsys):
    _git(repo, "remote", "set-url", "origin", str(repo.parent / "gone.git"))
    assert run(repo)[0] == 2
    assert "::error" in capsys.readouterr().err


def test_a_version_that_is_not_a_date_is_rc2(repo):
    assert run(repo, "3.0.0")[0] == 2


def test_too_many_breaking_changes_become_headlines_by_topic(repo, monkeypatch):
    monkeypatch.setattr(rn, "FULL_TEXT_MAX", 10)
    add(repo, "b", fragment("- **⚠️ Breaking：b**：long", topic="aa", section="Fixed", breaking=True))
    add(repo, "c", fragment("- **c**：long", topic="aa", breaking=True,
                            created="2026-12-02T00:00:00+00:00"))
    commit(repo)
    _rc, notes, changes = run(repo)
    assert "**aa**\n\n- b\n- c\n\n**ci**\n\n- two\n" in notes and "long" not in notes
    assert changes.count("long") == 2


def test_the_summary_page_shows_the_same_text(repo, monkeypatch):
    page = repo.parent / "summary"
    page.write_text("before\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))
    _rc, notes, _changes = run(repo)
    assert page.read_text(encoding="utf-8") == "before\n" + notes


def test_an_unwritable_file_is_rc2_one_line(repo, capsys):
    out = repo.parent / "out"
    (out / rn.NOTES).mkdir(parents=True)
    with pytest.raises(SystemExit) as stop:
        rn.main(["--version", "2027.2.0", "--out", str(out)])
    err = capsys.readouterr().err.strip().splitlines()
    assert stop.value.code == 2 and len(err) == 1 and rn.NOTES in err[0]


@pytest.mark.parametrize("entry, says", [
    ("- **⚠️ Breaking：x（a）**：y", "x（a）"),
    ("- **⚠️ BREAKING（branch protection）：x**：y", "x"),
    ("- **BREAKING — `x` y**：z", "`x` y"),
    ("- ⚠️ **x\n  y**：z", "x y"),
    ("- **breaking 的定義**：z", "breaking 的定義"),
])
def test_headline(entry, says):
    assert gc.headline(entry) == says


@pytest.mark.parametrize("link, there", [
    ("(docs/a.md#b)", "docs/a.md#b"), ("(../docs/a.md)", "docs/a.md"), ("(helm/x/)", "helm/x/")])
def test_repo_links_become_urls(link, there):
    assert gc.absolute_links(f"[t]{link}", "abc") == \
        f"[t](https://github.com/{rp.GITHUB_REPO}/blob/abc/{there})"
    for kept in ("[t](https://docs/a)", "[t](#docs/)", "`docs/a.md`"):
        assert gc.absolute_links(kept, "abc") == kept


def test_notes_github_would_refuse_stop_it(repo, monkeypatch, capsys):
    monkeypatch.setattr(rn, "NOTES_MAX", 20)
    assert run(repo)[0] == 1 and "would refuse" in capsys.readouterr().err


def test_the_live_tree_fits_in_a_release_text():
    names = [p.name for p in gc.fragment_paths(ROOT)]
    assert len(rn.notes(rn.read(ROOT, names), "a" * 40)) < rn.NOTES_MAX


def changelog(work: Path, *sections: str, latest: str = LATEST) -> None:
    (work / rn.CHANGELOG).write_text("\n\n".join(["# Changelog", latest, *sections]) + "\n", encoding="utf-8")


def test_the_section_opens_the_notes_and_the_headlines_move(repo):
    changelog(repo, "## v2027.2.0\n\nshort\n\n### Points\n\n- [x](docs/a.md)", "## v2027.1.0\n\nold")
    revision = commit(repo)
    _rc, notes, changes = run(repo)
    assert notes.startswith("short\n\n## Points\n") and f"/blob/{revision}/docs/a.md)" in notes
    assert "共 2 項：Changed 2。" in notes and "其中 1 項不相容" in notes and "ci 1。" in notes
    assert "two" not in notes and "old" not in notes
    assert changes.index("## 不相容的變更：標題（1）\n\n**ci**\n\n- two\n") < changes.index("change it")


def test_without_a_section_the_notes_are_the_fragments(repo):
    changelog(repo, "## v2027.1.0\n\nabout 2027.1.0")
    commit(repo, "v2027.1.0")
    add(repo, "three", fragment("- **three**：y", breaking=True))
    commit(repo)
    _rc, notes, changes = run(repo)
    assert "about 2027.1.0" not in notes and "three" in notes and "：標題（" not in changes


def test_a_section_for_another_unreleased_version_stops_it(repo, capsys):
    changelog(repo, "## v2027.1.0\n\nold")
    commit(repo, "v2027.1.0")
    changelog(repo, "## v2027.1.1\n\nnew", "## v2027.1.0\n\nold")
    commit(repo)
    assert run(repo)[0] == 1 and "v2027.1.1" in capsys.readouterr().err
    assert run(repo, "2027.1.1")[1].startswith("new\n")


@pytest.mark.parametrize("sections, latest, says", [
    (["## [Unreleased]\n\nx"], LATEST, "line 5"),
    (["## v2.9.1\n\nx"], LATEST, "line 5"),
    (["## v2027.1.0 (today)\n\nx"], LATEST, "line 5"),
    (["## v2027.1.0\n\nx", "## v2027.1.0\n\ny"], LATEST, "second section"),
    (["## v2027.1.9\n\nx", "## v2027.1.10\n\ny"], LATEST, "newest first"),
    (["## v2027.1.0", "## v2027.1.9\n\ny"], LATEST, "is empty"),
    (["## v2027.1.0\n\nx"], "", "latest-release"),
])
def test_lint_names_what_is_wrong(repo, capsys, sections, latest, says):
    changelog(repo, *sections, latest=latest)
    assert rn.main(["--lint"]) == 1
    assert says in capsys.readouterr().err


def test_lint_reads_past_a_fence(repo):
    changelog(repo, "## v2027.1.0\n\n```\n## not a heading\n```")
    assert rn.main(["--lint", str(repo / rn.CHANGELOG)]) == 0


def test_lint_runs_on_the_live_file_from_the_hook_and_validate_all():
    import validate_all
    from _workflow_steps import load_precommit
    hook = next(h for r in load_precommit(ROOT / ".pre-commit-config.yaml")["repos"]
                for h in r["hooks"] if h["id"] == "changelog-format")
    assert hook["entry"].endswith("release_notes.py --lint") and re.search(hook["files"], rn.CHANGELOG)
    row = next(t for t in validate_all.TOOLS if t[0] == "changelog_format")
    assert row[1:3] == ("dx/release_notes.py", ["--lint", rn.CHANGELOG])
    assert rn.sections((ROOT / rn.CHANGELOG).read_text(encoding="utf-8"))


@pytest.fixture
def released(repo):
    """v2027.2.0 released from *repo*, with the live threshold table."""
    changelog(repo, "## v2027.2.0\n\n[x](docs/a.md)", "## v2027.1.0\n\n[y](docs/b.md)")
    (repo / rn.REGISTRY).parent.mkdir()
    (repo / rn.REGISTRY).write_text((ROOT / rn.REGISTRY).read_text(encoding="utf-8"), encoding="utf-8")
    commit(repo, "v2027.2.0")
    return repo


def test_tidy_drops_what_the_release_took(released, capsys):
    import _registry_lib
    revision = _git(released, "rev-parse", "HEAD")
    add(released, "three", fragment("- **three**：3"))
    (released / rn.REGISTRY).write_text("broken: [", encoding="utf-8")  # the released one counts
    assert rn.main(["--tidy"]) == 0, capsys.readouterr().err
    assert sorted(p.name for p in (released / gc.FRAGMENT_DIR).iterdir()) == ["README.md", "three.md"]
    text = (released / rn.CHANGELOG).read_text(encoding="utf-8")
    digest = _registry_lib.builtin_layer_digest(_registry_lib.load_registry())
    assert f"<!-- latest-release: v2027.2.0; builtin-thresholds: {digest} -->" in text
    assert f"/blob/{revision}/docs/a.md)" in text and "[y](docs/b.md)" in text
    assert rn.main(["--tidy"]) == 0 and (released / rn.CHANGELOG).read_text(encoding="utf-8") == text


def test_tidy_keeps_and_names_an_edited_fragment(released, capsys):
    add(released, "one", fragment("- **one again**：more"))
    assert rn.main(["--tidy"]) == 1
    assert "one.md" in capsys.readouterr().err
    assert (released / gc.FRAGMENT_DIR / "one.md").is_file()
    assert not (released / gc.FRAGMENT_DIR / "two.md").exists()


@pytest.mark.parametrize("has_it", [True, False])
def test_tidy_keeps_the_history_of_the_clone(released, tmp_path, monkeypatch, has_it):
    """`fetch --depth=1` of the tag cut a full clone off at the release."""
    if not has_it:  # a full clone made before the release
        _git(released, "push", "-q", "origin", "HEAD~1:refs/heads/main")
        clone = tmp_path / "clone"
        subprocess.run(["git", "clone", "-q", "--no-tags", "-b", "main", str(tmp_path / "origin.git"),
                        str(clone)], check=True, timeout=60)
        monkeypatch.setattr(rn, "REPO_ROOT", clone)
        monkeypatch.chdir(clone)
    before = _git(rn.REPO_ROOT, "rev-list", "HEAD")
    assert rn.main(["--tidy"]) == 0
    assert _git(rn.REPO_ROOT, "rev-parse", "--is-shallow-repository") == "false"
    assert _git(rn.REPO_ROOT, "rev-list", "HEAD") == before


def test_tidy_without_a_release_is_rc2(repo):
    assert rn.main(["--tidy"]) == 2


def test_the_live_sections_link_to_pages_and_headings_that_exist():
    text = (ROOT / rn.CHANGELOG).read_text(encoding="utf-8")
    links = re.findall(r"\]\((?!https?://)([^)#]+)(?:#([^)]+))?\)", text)
    assert gc.absolute_links(text, "x").count("/blob/x/") == len(links)
    for page, section in links:
        body = (ROOT / page).read_text(encoding="utf-8")
        slugs = {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-")
                 for h in re.findall(r"(?m)^#+ (.+)$", body)}
        assert not section or section in slugs, f"{page} has no section {section}"
