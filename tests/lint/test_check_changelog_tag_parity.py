"""check_changelog_tag_parity — CHANGELOG release headings ⇔ v* platform tags (#4294)."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(REPO / "scripts" / "tools"))
import check_changelog_tag_parity as ctp  # noqa: E402

V = lambda s: tuple(int(x) for x in s.lstrip("v").split("."))  # noqa: E731


def test_headings_read_release_headings_only():
    text = ("## [Unreleased]\n\n## [v2.1.0] — x (2026-01-02)\n### Added\n"
            "## [v2.0.0] — y\n  ## [v9.9.9] indented is not a heading\n")
    assert ctp.headings(text) == [V("2.1.0"), V("2.0.0")]


def test_final_tags_drop_prereleases_and_line_tags():
    names = ["v2.0.0", "v2.0.0-preview.2", "v2.1.0", "tools/v2.1.0", "exporter/v1.0.0", " v2.2.0 "]
    assert ctp.final_tags(names) == {V("2.0.0"), V("2.1.0"), V("2.2.0")}


def test_equal_sets_pass():
    assert ctp.compare([V("2.1.0"), V("2.0.0")], {V("2.0.0"), V("2.1.0")}) == ([], [])


def test_a_tag_without_a_heading_is_named():
    missing_heading, missing_tag = ctp.compare([V("2.9.0"), V("2.0.0")],
                                               {V("2.0.0"), V("2.9.0"), V("2.9.1")})
    assert missing_heading == [V("2.9.1")] and missing_tag == []


def test_an_old_heading_without_a_tag_is_named():
    missing_heading, missing_tag = ctp.compare([V("2.2.0"), V("2.1.0"), V("2.0.0")],
                                               {V("2.0.0"), V("2.2.0")})
    assert missing_heading == [] and missing_tag == [V("2.1.0")]


def test_the_newest_heading_may_wait_for_its_tag():
    """The CHANGELOG is distilled before the tag is pushed (vibe-release)."""
    assert ctp.compare([V("2.10.0"), V("2.9.0")], {V("2.9.0")}) == ([], [])


def test_the_newest_heading_below_a_tag_is_not_excused():
    """Excused only while it is above every tag: a heading for an old version
    that was simply never tagged is still named."""
    _, missing_tag = ctp.compare([V("2.5.0"), V("2.0.0")], {V("2.0.0"), V("2.6.0")})
    assert missing_tag == [V("2.5.0")]


def test_tags_below_the_oldest_heading_belong_to_the_archive():
    assert ctp.compare([V("2.0.0")], {V("1.11.0"), V("2.0.0")}) == ([], [])


def test_versions_compare_numerically_not_as_text():
    assert ctp.compare([V("2.10.0"), V("2.9.0")], {V("2.9.0"), V("2.10.0")}) == ([], [])


def _run(monkeypatch, capsys, tags, text, changed=True):
    monkeypatch.setattr(ctp, "_git_tags", lambda: tags)
    monkeypatch.setattr(ctp, "changelog_changed", lambda base: changed)
    monkeypatch.setattr(ctp, "CHANGELOG", _write(text))
    monkeypatch.setattr(sys, "argv", ["check_changelog_tag_parity.py", "--ci"])
    rc = ctp.main()
    return rc, capsys.readouterr()


_tmp = {}


def _write(text):
    p = _tmp["dir"] / "CHANGELOG.md"
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _tmpdir(tmp_path):
    _tmp["dir"] = tmp_path


def test_no_tags_is_exit_2_not_a_pass(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, [], "## [v2.0.0] — x\n")
    assert rc == 2 and "cannot be judged" in out.err and "OK" not in out.out


def test_only_prerelease_tags_is_exit_2(monkeypatch, capsys):
    rc, _ = _run(monkeypatch, capsys, ["v2.0.0-preview"], "## [v2.0.0] — x\n")
    assert rc == 2


def test_a_changelog_without_headings_is_exit_2(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, ["v2.0.0"], "# Changelog\n")
    assert rc == 2 and "no `## [vX.Y.Z]` heading" in out.err


def test_a_difference_is_exit_1_and_names_both_sides(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, ["v2.0.0", "v2.2.0", "v2.3.0"],
                   "## [v2.3.0] — a\n## [v2.1.0] — b\n## [v2.0.0] — c\n")
    assert rc == 1
    assert "tag v2.2.0 has no `## [v2.2.0]` heading" in out.out
    assert "heading `## [v2.1.0]` has no git tag v2.1.0" in out.out


def test_a_missing_heading_with_changelog_untouched_only_warns(monkeypatch, capsys):
    """A hotfix tag pushed from a release branch must not turn every unrelated
    pull request red: without a change to CHANGELOG.md it is a CI warning."""
    rc, out = _run(monkeypatch, capsys, ["v2.0.0", "v2.0.1"], "## [v2.0.0] — c\n",
                   changed=False)
    assert rc == 0, out
    assert "::warning title=changelog-tag-parity::tag v2.0.1 has no" in out.out
    assert "❌" not in out.out


def test_a_missing_heading_fails_once_changelog_is_touched(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, ["v2.0.0", "v2.0.1"], "## [v2.0.0] — c\n",
                   changed=True)
    assert rc == 1 and "tag v2.0.1 has no `## [v2.0.1]` heading" in out.out
    assert "git show v2.0.1:CHANGELOG.md" in out.out


def test_a_missing_tag_fails_with_changelog_untouched(monkeypatch, capsys):
    """Only an edit to CHANGELOG.md adds a heading, so this direction is
    always enforced."""
    rc, out = _run(monkeypatch, capsys, ["v2.0.0", "v2.2.0"],
                   "## [v2.2.0] — a\n## [v2.1.0] — b\n## [v2.0.0] — c\n", changed=False)
    assert rc == 1 and "heading `## [v2.1.0]` has no git tag v2.1.0" in out.out


def test_an_unresolvable_diff_base_is_exit_2(monkeypatch, capsys):
    def boom(base):
        raise ctp._lint_helpers.DiffBaseMissingError("no origin/main")
    monkeypatch.setattr(ctp, "_git_tags", lambda: ["v2.0.0", "v2.0.1"])
    monkeypatch.setattr(ctp, "changelog_changed", boom)
    monkeypatch.setattr(ctp, "CHANGELOG", _write("## [v2.0.0] — c\n"))
    monkeypatch.setattr(sys, "argv", ["check_changelog_tag_parity.py", "--ci"])
    assert ctp.main() == 2
    assert "cannot tell whether CHANGELOG.md changed" in capsys.readouterr().err


def test_the_repository_headings_all_have_tags():
    """The real CHANGELOG.md: every heading has its tag. Only this direction —
    a tag pushed elsewhere (a hotfix) must not fail an unrelated run. Skipped
    on a checkout without tags; CI's Lint job runs the gate itself."""
    if not ctp.final_tags(ctp._git_tags()):
        pytest.skip("no v* tags in this checkout")
    heads = ctp.headings(ctp.CHANGELOG.read_text(encoding="utf-8"))
    assert ctp.compare(heads, ctp.final_tags(ctp._git_tags()))[1] == []
