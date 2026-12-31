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


def summarise(work: Path, text: str) -> None:
    path = work / rn.SUMMARY
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_a_summary_opens_the_notes_and_the_headlines_move(repo):
    summarise(repo, "short\n\n- [x](docs/a.md)\n")
    revision = commit(repo)
    _rc, notes, changes = run(repo)
    assert notes.startswith("short\n") and f"/blob/{revision}/docs/a.md)" in notes
    assert "共 2 項：Changed 2。" in notes and "其中 1 項不相容" in notes and "ci 1。" in notes
    assert "two" not in notes
    assert changes.index("## 不相容的變更：標題（1）\n\n**ci**\n\n- two\n") < changes.index("change it")


def test_a_summary_the_previous_release_had_is_not_used_again(repo):
    summarise(repo, "about 2027.1.0\n")
    commit(repo, "v2027.1.0")
    add(repo, "three", fragment("- **three**：y", breaking=True))
    commit(repo)
    _rc, notes, changes = run(repo)
    assert "about 2027.1.0" not in notes and "three" in notes and "：標題（" not in changes
    _git(repo, "update-index", "--chmod=+x", rn.SUMMARY)
    _git(repo, "commit", "-qm", "mode only")
    assert "about 2027.1.0" not in run(repo)[1]
    summarise(repo, "about 2027.2.0\n")
    commit(repo)
    assert run(repo)[1].startswith("about 2027.2.0\n")


def test_an_empty_summary_stops_it(repo, capsys):
    summarise(repo, "\n")
    commit(repo)
    assert run(repo)[0] == 1 and rn.SUMMARY in capsys.readouterr().err


def test_the_live_summary_links_to_pages_and_sections_that_exist():
    path = ROOT / rn.SUMMARY
    if not path.is_file():
        pytest.skip("no summary for the next release")
    text = path.read_text(encoding="utf-8")
    links = re.findall(r"\]\((?!https?://)([^)#]+)(?:#([^)]+))?\)", text)
    assert gc.absolute_links(text, "x").count("/blob/x/") == len(links)
    for page, section in links:
        body = (ROOT / page).read_text(encoding="utf-8")
        slugs = {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-")
                 for h in re.findall(r"(?m)^#+ (.+)$", body)}
        assert not section or section in slugs, (
            f"{page} has no section {section}. If {rn.SUMMARY} is already released, delete it")
