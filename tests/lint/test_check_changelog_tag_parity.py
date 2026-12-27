"""check_changelog_tag_parity — CHANGELOG + archive release headings ⇔ v* platform
tags and their commit dates (#4294, #4396)."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
import check_changelog_tag_parity as ctp  # noqa: E402
import _lint_exemptions  # noqa: E402
from _workflow_steps import load_precommit  # noqa: E402

V = lambda s: tuple(int(x) for x in s.lstrip("v").split("."))  # noqa: E731
D = "2026-01-01"


def H(v, date=D, source="CHANGELOG.md"):
    return ctp.Heading(V(v), date, source)


def T(*pairs):
    """T("2.0.0", "2.1.0") → every tag on D; T(("2.0.0", day)) for another day."""
    return {V(p) if isinstance(p, str) else V(p[0]): (D if isinstance(p, str) else p[1])
            for p in pairs}


# ── parsing ──────────────────────────────────────────────────────────────────

def test_headings_read_release_headings_and_their_dates():
    text = ("## [Unreleased]\n\n## [v2.1.0] — x (2026-01-02)\n### Added\n"
            "## [v2.0.0] - y\n  ## [v9.9.9] indented is not a heading (2026-01-01)\n")
    assert ctp.headings(text, "A.md") == [
        ctp.Heading(V("2.1.0"), "2026-01-02", "A.md", "## [v2.1.0] — x (2026-01-02)"),
        ctp.Heading(V("2.0.0"), None, "A.md", "## [v2.0.0] - y"),
    ]


def test_the_gate_reads_the_main_file_and_the_archive():
    assert ctp.CHANGELOGS == ("CHANGELOG.md", "CHANGELOG-archive.md")


def test_a_date_version_needs_no_heading():
    """Its changes are in the GitHub Release (ADR-504, ADR-505)."""
    assert ctp.final_tags(["v2.9.1", "v2027.1.0"]) == {V("2.9.1")}


def test_final_tags_drop_prereleases_and_line_tags():
    names = ["v2.0.0", "v2.0.0-preview.2", "v2.1.0", "tools/v2.1.0", "exporter/v1.0.0", " v2.2.0 "]
    assert ctp.final_tags(names) == {V("2.0.0"), V("2.1.0"), V("2.2.0")}


# ── compare ──────────────────────────────────────────────────────────────────

def test_equal_sets_and_dates_have_no_finding():
    f = ctp.compare([H("2.1.0"), H("1.0.0", source="CHANGELOG-archive.md")],
                    T("1.0.0", "2.1.0"))
    assert not f.always() and not f.on_change()


def test_more_tags_than_headings_names_the_tag():
    f = ctp.compare([H("2.9.0"), H("2.0.0")], T("2.0.0", "2.9.0", "2.9.1"))
    assert f.missing_heading == [V("2.9.1")] and f.missing_tag == []


def test_an_archive_tag_needs_a_heading_too():
    """No floor at the main file's oldest heading any more (#4396)."""
    f = ctp.compare([H("2.0.0")], T("1.0.1", "2.0.0"))
    assert f.missing_heading == [V("1.0.1")]


def test_more_headings_than_tags_names_the_heading():
    f = ctp.compare([H("2.2.0"), H("2.1.0"), H("2.0.0")], T("2.0.0", "2.2.0"))
    assert f.missing_tag == [V("2.1.0")] and f.always()


def test_the_newest_heading_may_wait_for_its_tag():
    """The CHANGELOG is distilled before the tag is pushed (vibe-release)."""
    f = ctp.compare([H("2.10.0", "2099-01-01"), H("2.9.0")], T("2.9.0"))
    assert not f.always() and not f.on_change()


def test_the_newest_heading_below_a_tag_is_not_excused():
    f = ctp.compare([H("2.5.0"), H("2.0.0")], T("2.0.0", "2.6.0"))
    assert V("2.5.0") in f.missing_tag


def test_versions_compare_numerically_not_as_text():
    f = ctp.compare([H("2.10.0"), H("2.9.0")], T("2.9.0", "2.10.0"))
    assert not f.always() and not f.on_change()


def test_a_wrong_date_is_named_with_the_tag_date():
    f = ctp.compare([H("2.9.0", "2026-06-06")], T(("2.9.0", "2026-06-09")))
    assert [(h.version, h.date, day) for h, day in f.wrong_date] == \
        [(V("2.9.0"), "2026-06-06", "2026-06-09")]


def test_a_tagged_heading_without_a_date_is_a_wrong_date():
    f = ctp.compare([H("2.9.0", None)], T("2.9.0"))
    assert len(f.wrong_date) == 1


def test_a_version_in_both_files_is_a_duplicate():
    f = ctp.compare([H("2.0.0"), H("2.0.0", source="CHANGELOG-archive.md")], T("2.0.0"))
    assert f.duplicate == [V("2.0.0")] and f.always()


def test_an_excused_untagged_heading_passes():
    asked = []
    f = ctp.compare([H("1.0.0"), H("0.13.0")], T("1.0.0"),
                    lambda h: asked.append(h.version) or h.version == V("0.13.0"))
    assert not f.always() and f.missing_tag == []
    assert asked == [V("0.13.0")]  # only an untagged heading is asked about


def test_a_tagged_heading_is_never_offered_to_the_exemptions():
    # So an entry for a version tagged since covers nothing and goes stale.
    asked = []
    ctp.compare([H("1.0.0"), H("0.13.0")], T("1.0.0", "0.13.0"),
                lambda h: asked.append(h.version) or True)
    assert asked == []


def test_the_shipped_entry_excuses_the_v0_13_0_heading():
    ex = ctp._exemptions()
    archive = ctp.CHANGELOGS[1]
    heads = ctp.headings((ctp.REPO_ROOT / archive).read_text(encoding="utf-8"), archive)
    (h,) = [h for h in heads if h.version == V("0.13.0")]
    e = ex.exempt(h.source, h.text)
    assert e is not None and e.reason.strip()


# ── main ─────────────────────────────────────────────────────────────────────

def _run(monkeypatch, tmp_path, capsys, tags, main_text, archive_text="",
         changed=True, exceptions=None, argv=("--ci",), head="2026-01-01",
         shallow=False, factory=None):
    main_p, arch_p = tmp_path / "CHANGELOG.md", tmp_path / "CHANGELOG-archive.md"
    main_p.write_text(main_text, encoding="utf-8")
    arch_p.write_text(archive_text, encoding="utf-8")
    monkeypatch.setattr(ctp, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ctp, "_git_tag_dates", lambda: tags)
    monkeypatch.setattr(ctp, "_head_date", lambda: head)
    monkeypatch.setattr(ctp, "_is_shallow", lambda: shallow)
    monkeypatch.setattr(ctp, "changelog_changed", lambda base: changed)
    entries = [_lint_exemptions.Exemption(
        "changelog-tag-parity", "CHANGELOG-archive.md", reason, "## [%s]" % ctp._fmt(v))
        for v, reason in (exceptions or {}).items()]
    monkeypatch.setattr(ctp, "_exemptions", factory or (lambda: _lint_exemptions.LintExemptions(
        "changelog-tag-parity", scope="full", entries=entries)))
    monkeypatch.setattr(sys, "argv", ["check_changelog_tag_parity.py", *argv])
    rc = ctp.main()
    return rc, capsys.readouterr()


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    return lambda *a, **k: _run(monkeypatch, tmp_path, capsys, *a, **k)


def test_all_equal_is_exit_0(run):
    rc, out = run(T("2.0.0", "1.0.0"), f"## [v2.0.0] — a ({D})\n",
                  f"## [v1.0.0] - b ({D})\n")
    assert rc == 0 and out.out.startswith("OK 2 ")


def test_no_tags_is_exit_2_not_a_pass(run):
    rc, out = run({}, f"## [v2.0.0] — x ({D})\n")
    assert rc == 2 and "cannot be judged" in out.err and "OK" not in out.out


def test_an_unreadable_tag_commit_is_exit_2(monkeypatch, tmp_path, capsys):
    def boom():
        raise OSError("tag v2.0.0 does not point to a readable commit")
    monkeypatch.setattr(ctp, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ctp, "CHANGELOGS", ("a.md",))
    (tmp_path / "a.md").write_text(f"## [v2.0.0] — x ({D})\n", encoding="utf-8")
    monkeypatch.setattr(ctp, "_git_tag_dates", boom)
    monkeypatch.setattr(sys, "argv", ["check_changelog_tag_parity.py", "--ci"])
    assert ctp.main() == 2 and "readable commit" in capsys.readouterr().err


def test_headings_carry_the_repo_relative_path_an_entry_names(monkeypatch, tmp_path, capsys):
    """A CHANGELOG outside the repository root still matches by its whole
    repo-relative path: a heading's source is that path, not the file name, so
    the lint-exemptions.toml entry excuses it and the wrap-up excuse still finds
    the main file's first heading. With the file name as source, both miss."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "CHANGELOG.md").write_text(
        f"## [v2.1.0] — next ({D})\n## [v2.0.0] — a ({D})\n", encoding="utf-8")
    (tmp_path / "docs" / "CHANGELOG-archive.md").write_text(
        f"## [v1.0.0] - b ({D})\n## [v0.13.0] - c ({D})\n", encoding="utf-8")
    monkeypatch.setattr(ctp, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ctp, "CHANGELOGS", ("docs/CHANGELOG.md", "docs/CHANGELOG-archive.md"))
    monkeypatch.setattr(ctp, "_git_tag_dates", lambda: T("2.0.0", "1.0.0"))
    monkeypatch.setattr(ctp, "_is_shallow", lambda: False)
    monkeypatch.setattr(ctp, "changelog_changed", lambda base: True)
    entry = _lint_exemptions.Exemption(
        "changelog-tag-parity", "docs/CHANGELOG-archive.md", "never tagged", "## [v0.13.0]")
    monkeypatch.setattr(ctp, "_exemptions", lambda: _lint_exemptions.LintExemptions(
        "changelog-tag-parity", scope="full", entries=[entry]))
    monkeypatch.setattr(sys, "argv", ["check_changelog_tag_parity.py", "--ci"])
    rc = ctp.main()
    out = capsys.readouterr()
    assert rc == 0, out.out + out.err


def test_a_missing_archive_is_exit_2(monkeypatch, tmp_path, capsys):
    (tmp_path / "CHANGELOG.md").write_text(f"## [v2.0.0] — x ({D})\n", encoding="utf-8")
    monkeypatch.setattr(ctp, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ctp, "_git_tag_dates", lambda: T("2.0.0"))
    monkeypatch.setattr(sys, "argv", ["check_changelog_tag_parity.py", "--ci"])
    assert ctp.main() == 2


def test_no_headings_is_exit_2(run):
    rc, out = run(T("2.0.0"), "# Changelog\n")
    assert rc == 2 and "no `## [vX.Y.Z]` heading" in out.err


def test_more_headings_than_tags_is_exit_1(run):
    rc, out = run(T("2.0.0", "2.2.0"),
                  f"## [v2.2.0] — a ({D})\n## [v2.1.0] — b ({D})\n## [v2.0.0] — c ({D})\n",
                  changed=False)
    assert rc == 1 and "heading `## [v2.1.0]` has no git tag v2.1.0" in out.out


def test_an_archive_heading_without_a_tag_is_exit_1(run):
    rc, out = run(T("2.0.0", "1.0.0"), f"## [v2.0.0] — a ({D})\n",
                  f"## [v1.0.0] - b ({D})\n## [v0.13.0] - c ({D})\n", changed=False)
    assert rc == 1 and "heading `## [v0.13.0]` has no git tag" in out.out


def test_more_tags_than_headings_is_exit_1_once_a_changelog_is_touched(run):
    rc, out = run(T("2.0.0", "1.0.0", "1.0.1"), f"## [v2.0.0] — a ({D})\n",
                  f"## [v1.0.0] - b ({D})\n")
    assert rc == 1 and "tag v1.0.1 has no `## [v1.0.1]` heading" in out.out
    assert "git show v1.0.1:CHANGELOG.md" in out.out


def test_a_wrong_date_is_exit_1_once_a_changelog_is_touched(run):
    rc, out = run(T(("2.9.0", "2026-06-09")), "## [v2.9.0] — a (2026-06-06)\n")
    assert rc == 1 and "dated 2026-06-06" in out.out and "(2026-06-09)" in out.out


def test_a_tag_side_difference_with_changelogs_untouched_only_warns(run):
    """A hotfix tag pushed from a release branch, or a tag pushed a day after
    the wrap-up guessed its date, must not turn every unrelated pull request
    red: without a change to a CHANGELOG file it is a CI warning."""
    rc, out = run(T("2.0.0", "2.0.1", ("2.1.0", "2026-02-02")),
                  f"## [v2.1.0] — a ({D})\n## [v2.0.0] — c ({D})\n", changed=False)
    assert rc == 0, out
    assert "::warning title=changelog-tag-parity::tag v2.0.1 has no" in out.out
    assert "::warning title=changelog-tag-parity::CHANGELOG.md `## [v2.1.0]` is dated" in out.out
    assert "❌" not in out.out


def test_a_duplicate_across_the_two_files_is_exit_1(run):
    rc, out = run(T("2.0.0"), f"## [v2.0.0] — a ({D})\n", f"## [v2.0.0] - b ({D})\n",
                  changed=False)
    assert rc == 1 and "more than once" in out.out


@pytest.mark.parametrize("tags, archive", [
    (T("1.0.0", "0.13.0"), f"## [v1.0.0] - a ({D})\n## [v0.13.0] - b ({D})\n"),
    (T("1.0.0"), f"## [v1.0.0] - a ({D})\n"),
], ids=["tagged-since", "no-heading"])
def test_an_entry_that_excused_nothing_is_exit_1(run, tags, archive):
    rc, out = run(tags, "", archive, changed=False,
                  exceptions={V("0.13.0"): "never tagged"})
    assert rc == 1 and "excused nothing" in out.out


def test_an_unreadable_exemption_file_is_exit_2(run):
    def boom():
        raise _lint_exemptions.ExemptionFileError("lint-exemptions.toml: cannot read")
    rc, out = run(T("1.0.0"), f"## [v1.0.0] — a ({D})\n", factory=boom)
    assert rc == 2 and "cannot read" in out.err


def test_an_exception_with_a_reason_is_exit_0(run):
    rc, out = run(T("1.0.0"), f"## [v1.0.0] — a ({D})\n", f"## [v0.13.0] - b ({D})\n",
                  changed=False, exceptions={V("0.13.0"): "never tagged"})
    assert rc == 0 and out.out.startswith("OK")


def test_a_prerelease_tag_is_not_a_release(run):
    """Only final tags reach _git_tag_dates' result; a heading for a version
    that has nothing but a pre-release tag is a heading without a tag."""
    assert ctp.final_tags(["v2.1.0-preview"]) == set()
    rc, out = run(T("2.0.0", "2.2.0"),
                  f"## [v2.2.0] — a ({D})\n## [v2.1.0] — b ({D})\n## [v2.0.0] — c ({D})\n")
    assert rc == 1 and "`## [v2.1.0]` has no git tag" in out.out


def test_an_unresolvable_diff_base_is_exit_2(run, monkeypatch, capsys):
    def boom(base):
        raise ctp._lint_helpers.DiffBaseMissingError("no origin/main")
    run(T("2.0.0", "2.0.1"), f"## [v2.0.0] — c ({D})\n")  # sets up files and tags
    monkeypatch.setattr(ctp, "changelog_changed", boom)
    assert ctp.main() == 2
    assert "cannot tell whether the CHANGELOG files changed" in capsys.readouterr().err


def test_pre_tag_advises_when_the_new_heading_is_not_heads_date(run):
    rc, out = run(T("2.0.0"), f"## [v2.1.0] — a (2026-03-01)\n## [v2.0.0] — c ({D})\n",
                  argv=("--ci", "--pre-tag"), head="2026-03-02")
    assert rc == 0
    assert "pre-tag: `## [v2.1.0]` is dated 2026-03-01" in out.out and "2026-03-02" in out.out


def test_pre_tag_is_silent_when_the_date_matches_or_nothing_is_untagged(run):
    rc, out = run(T("2.0.0"), f"## [v2.1.0] — a (2026-03-02)\n## [v2.0.0] — c ({D})\n",
                  argv=("--ci", "--pre-tag"), head="2026-03-02")
    assert rc == 0 and "pre-tag" not in out.out
    rc, out = run(T("2.0.0"), f"## [v2.0.0] — c ({D})\n", argv=("--ci", "--pre-tag"),
                  head="2026-03-09")
    assert rc == 0 and "pre-tag" not in out.out


# ── F2: the wrap-up excuse is narrow ────────────────────────────────────────

@pytest.mark.parametrize("nxt", ["3.0.0", "2.10.0", "2.9.2"])
def test_the_next_major_minor_or_patch_may_wait_for_its_tag(nxt):
    f = ctp.compare([H(nxt), H("2.9.1")], T("2.9.1"))
    assert f.missing_tag == []


@pytest.mark.parametrize("far", ["99.0.0", "2.11.0", "2.9.3", "3.1.0"])
def test_a_version_beyond_the_next_one_is_not_excused(far):
    f = ctp.compare([H(far), H("2.9.1")], T("2.9.1"))
    assert f.missing_tag == [V(far)]


def test_an_archive_heading_above_every_tag_is_not_excused():
    """#4396 review: `## [v99.0.0]` at the bottom of the archive passed."""
    heads = [H("2.9.0"), H("1.0.0", source="CHANGELOG-archive.md"),
             H("99.0.0", source="CHANGELOG-archive.md")]
    f = ctp.compare(heads, T("2.9.0", "1.0.0"))
    assert f.missing_tag == [V("99.0.0")]


def test_only_the_first_heading_of_the_main_file_is_excused():
    f = ctp.compare([H("2.9.0"), H("2.10.0")], T("2.9.0"))
    assert f.missing_tag == [V("2.10.0")]
    f = ctp.compare([H("2.10.0", source="CHANGELOG-archive.md")], T("2.9.0"))
    assert f.missing_tag == [V("2.10.0")]


def test_a_far_future_archive_heading_is_exit_1(run):
    rc, out = run(T("2.0.0"), f"## [v2.0.0] — a ({D})\n", "## [v99.0.0] - fake (2026-01-01)\n",
                  changed=False)
    assert rc == 1 and "heading `## [v99.0.0]` has no git tag" in out.out


# ── F3: a heading variant is a finding, not invisible ───────────────────────

@pytest.mark.parametrize("line", [
    "##  [v1.0.0] - x (2026-01-01)", "## [V1.0.0] - x (2026-01-01)",
    "## [v1.0.0+b1] - x (2026-01-01)", "## v1.0.0 - x (2026-01-01)",
    "## [1.0.0] - x (2026-01-01)", "### [v1.0.0] - x (2026-01-01)",
    "## [v01.0.0] - x (2026-01-01)", "## [v1.00.0] - x (2026-01-01)",
])
def test_a_malformed_release_heading_is_exit_1(run, line):
    rc, out = run(T("2.0.0"), f"## [v2.0.0] — a ({D})\n", line + "\n", changed=False)
    assert rc == 1 and "looks like a release heading" in out.out, out.out


def test_the_exact_form_and_ordinary_headings_are_not_malformed():
    text = (f"## [v2.0.0] — a ({D})\n### Added\n## [Unreleased]\n# Changelog\n"
            "### 🔧 Tooling\n")
    assert ctp.malformed_headings(text) == []


# ── F4: tag dates peel any chain of tag objects ─────────────────────────────

def _run_git(cwd, *args, env=None):
    import subprocess
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env,
                   timeout=60)


def test_a_tag_of_a_tag_reads_its_commit_date(tmp_path, monkeypatch):
    import os
    env = {**os.environ, "GIT_AUTHOR_DATE": "2026-03-04T23:30:00+00:00",
           "GIT_COMMITTER_DATE": "2026-03-04T23:30:00+00:00",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    _run_git(tmp_path, "init", "-q", env=env)
    _run_git(tmp_path, "commit", "-q", "--allow-empty", "-m", "c", env=env)
    _run_git(tmp_path, "tag", "v1.0.0", env=env)                           # lightweight
    _run_git(tmp_path, "tag", "-a", "-m", "a", "v1.1.0", env=env)          # annotated
    _run_git(tmp_path, "tag", "-a", "-m", "b", "v1.2.0", "v1.1.0", env=env)  # tag of a tag
    _run_git(tmp_path, "tag", "-a", "-m", "p", "v1.3.0-rc.1", env=env)
    monkeypatch.setattr(ctp, "REPO_ROOT", tmp_path)
    assert ctp._git_tag_dates() == {V("1.0.0"): "2026-03-04", V("1.1.0"): "2026-03-04",
                                    V("1.2.0"): "2026-03-04"}


# ── F5: a shallow clone missing tags cannot be judged ───────────────────────

def test_a_shallow_clone_missing_a_tag_is_exit_2(run):
    rc, out = run(T("2.0.0"), f"## [v2.0.0] — a ({D})\n", f"## [v1.0.0] - b ({D})\n",
                  changed=False, shallow=True)
    assert rc == 2 and "shallow clone" in out.err and "v1.0.0" in out.err


def test_a_full_clone_missing_a_tag_is_exit_1(run):
    rc, out = run(T("2.0.0"), f"## [v2.0.0] — a ({D})\n", f"## [v1.0.0] - b ({D})\n",
                  changed=False, shallow=False)
    assert rc == 1 and "heading `## [v1.0.0]` has no git tag" in out.out


# ── F1: the warnings reach CI ───────────────────────────────────────────────

def test_the_hook_shows_its_warnings_on_a_pass():
    """A `::warning` is printed on an rc 0 run; pre-commit drops a passing
    hook's output unless the hook is verbose, and CI runs it through
    pre-commit (#4396 review)."""
    cfg = load_precommit(REPO / ".pre-commit-config.yaml")
    hooks = [h for repo in cfg["repos"] for h in repo.get("hooks", [])
             if h.get("id") == "changelog-tag-parity"]
    assert len(hooks) == 1 and hooks[0].get("verbose") is True

# ── the repository itself ────────────────────────────────────────────────────

def _real_tags():
    try:
        return ctp._git_tag_dates()
    except OSError:
        return {}


def test_the_repository_headings_all_have_tags():
    """The real CHANGELOG files: every heading has its tag (or a reasoned
    exception) and no version is a heading twice. Only these directions — a
    tag pushed elsewhere (a hotfix, or a tag a day after its wrap-up) must not
    fail an unrelated run. Skipped on a checkout without tags; CI's Lint job
    runs the gate itself."""
    tags = _real_tags()
    if not tags:
        pytest.skip("no v* tags in this checkout")
    heads = [h for rel in ctp.CHANGELOGS
             for h in ctp.headings((ctp.REPO_ROOT / rel).read_text(encoding="utf-8"), rel)]
    ex = ctp._exemptions()
    f = ctp.compare(heads, tags, lambda h: ex.exempt(h.source, h.text) is not None)
    assert (f.missing_tag, f.duplicate) == ([], [])
    assert ex.unmatched(ctp.CHANGELOGS) == []
