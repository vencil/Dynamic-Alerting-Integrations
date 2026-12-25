"""ADR numbering by topic (#5054): docs/adr/topics.yaml, read through
scripts/tools/_lib_adr_topics.py.

Pinned contracts
----------------
1. ``parse_topics`` refuses ranges outside 100..999, overlapping ranges, a
   repeated id, and an ``issued`` outside ``lo-1..hi``.
2. ``slugify`` turns an English title into the file-name slug; ``set_issued``
   rewrites one topic's ``issued`` and keeps every other byte.
3. ``generate_adr_index.convention_problems`` checks every ADR:
   a topic owns it, it is not above ``issued``, it has an ``.en.md`` whose
   title gives its file name, its status is one line in both files. It
   also refuses an ``issued`` below an existing ADR.
4. ``issued_regressions`` refuses an ``issued`` lower than at the base
   revision, or a topic (or the whole file) removed since; a base without
   topics.yaml passes; a base that does not resolve raises. No number is
   held by two ADRs.
5. ``adr_refs.py new`` issues ``issued + 1``, writes both skeletons (which
   then keep every convention) and raises ``issued``; it refuses an unknown
   topic, a full range and a number that already has a file.
6. ``adr_refs.py move`` to a number of 100+ names the files after the English
   title; ``move ADR-n ADR-n`` renames them after a title change.
"""
from __future__ import annotations

import datetime
import subprocess
from pathlib import Path

import pytest

import _lib_adr_topics as topics_lib
import adr_refs
import generate_adr_index as gai
from _lib_exitcodes import CallerError

TOPICS = """\
# comment kept
topics:
  - id: alerting
    range: [100, 199]
    zh: 告警
    en: Alerting
    issued: 99
  - id: api
    range: [300, 399]
    zh: API
    en: API
    issued: 300  # trailing comment kept
"""


def _topics(text: str = TOPICS) -> "list[topics_lib.Topic]":
    return topics_lib.parse_topics(text)


# --------------------------------------------------------------------------
# 1. parse_topics
# --------------------------------------------------------------------------
class TestParseTopics:
    def test_reads_ranges_and_issued(self):
        alerting, api = _topics()
        assert (alerting.id, alerting.lo, alerting.hi, alerting.issued) == ("alerting", 100, 199, 99)
        assert api.owns(350) and not api.owns(200)

    @pytest.mark.parametrize("old,new,match", [
        ("range: [100, 199]", "range: [50, 99]", "within 100..999"),
        ("range: [300, 399]", "range: [150, 399]", "overlap"),
        ("id: api", "id: alerting", "appears twice"),
        ("issued: 99", "issued: 98", "must be an integer in 99..199"),
        ("issued: 300  #", "issued: 400  #", "299..399"),
        ("id: api", "id: Api", "kebab-case"),
        ("    en: API\n", "", "`en`"),
    ])
    def test_refuses(self, old, new, match):
        with pytest.raises(topics_lib.TopicsError, match=match):
            _topics(TOPICS.replace(old, new, 1))

    def test_refuses_a_repeated_key(self):
        with pytest.raises(topics_lib.TopicsError, match="not readable"):
            _topics(TOPICS.replace("    issued: 99\n", "    issued: 99\n    issued: 120\n"))

    def test_the_repository_file_parses(self):
        repo = Path(__file__).resolve().parents[2]
        topics = topics_lib.load_topics(repo)
        assert topics and all(t.lo >= topics_lib.FIRST_TOPIC_NUMBER for t in topics)


# --------------------------------------------------------------------------
# 2. slugify / set_issued
# --------------------------------------------------------------------------
class TestSlugAndIssued:
    @pytest.mark.parametrize("title,slug", [
        ("Caller identity", "caller-identity"),
        ("Config diff compares rendered output!", "config-diff-compares-rendered-output"),
        # Only the main clause: up to a colon, comma, semicolon, dash or parenthesis.
        ("conf.d is parsed once — Go reads the YAML", "conf-d-is-parsed-once"),
        ("Dev auth bypass: five layers", "dev-auth-bypass"),
        ("Split into ConfigMaps, changed by a restart", "split-into-configmaps"),
        ("Tenant topologies (1:1, N:1)", "tenant-topologies"),
        ("A 1:1 mapping, single-writer", "a-1-1-mapping"),
        ("(Draft) caller identity", "draft-caller-identity"),
        ("  ConfigMap   v2 / shards ", "configmap-v2-shards"),
        ("中文", ""),
    ])
    def test_slugify(self, title, slug):
        assert topics_lib.slugify(title) == slug

    def test_set_issued_touches_one_line(self):
        out = topics_lib.set_issued(TOPICS, "api", 301)
        assert out == TOPICS.replace("issued: 300  #", "issued: 301  #")
        assert topics_lib.set_issued(TOPICS, "alerting", 100) == TOPICS.replace(
            "issued: 99", "issued: 100")

    @pytest.mark.parametrize("id_line", ["  - id: 'api'", '  - id: "api"', "  - id: api  # note"])
    def test_set_issued_reads_the_id_as_the_parser_does(self, id_line):
        text = TOPICS.replace("  - id: api", id_line)
        assert _topics(text)[1].id == "api"
        assert "issued: 301  #" in topics_lib.set_issued(text, "api", 301)

    def test_a_layout_the_writer_cannot_edit_is_refused_on_read(self):
        # Valid YAML, but `id` is not the item's first line: set_issued could
        # not find it, so `adr-new` would stop. The reader refuses it up front.
        text = TOPICS.replace("  - id: api\n    range: [300, 399]\n",
                              "  - range: [300, 399]\n    id: api\n")
        with pytest.raises(topics_lib.TopicsError, match="cannot update"):
            _topics(text)

    @pytest.mark.parametrize("extra", [
        # a nested `issued:` the line-based writer would hit first
        "    metadata:\n      issued: 123\n",
        # a block scalar whose text holds an `issued:` line
        "    note: |\n      issued: 5\n",
    ])
    def test_a_second_issued_line_in_the_item_is_refused_on_read(self, extra):
        text = TOPICS.replace("    en: Alerting\n", "    en: Alerting\n" + extra)
        with pytest.raises(topics_lib.TopicsError, match="cannot update"):
            _topics(text)

    def test_set_issued_unknown_topic(self):
        with pytest.raises(topics_lib.TopicsError, match="no `- id: nope`"):
            topics_lib.set_issued(TOPICS, "nope", 1)


# --------------------------------------------------------------------------
# 3. convention_problems
# --------------------------------------------------------------------------
def _entry(number: str, slug: str, *, en_title: str = "", block: str = "**Accepted**（2026-12-20）",
           en_block: str = "**Accepted** (2026-12-20)", en: bool = True) -> gai.AdrEntry:
    return gai.AdrEntry(
        number=number, title="標題", status_name="Accepted", rel_path=f"adr/{number}-{slug}.md",
        en_title=en_title if en else "", en_filename=f"{number}-{slug}.en.md" if en else "",
        fm_status="accepted", en_status_name="Accepted" if en else "",
        status_block=block, en_status_block=en_block if en else "")


class TestConventions:
    def test_a_conforming_adr_passes(self):
        e = _entry("300", "caller-identity", en_title="Caller identity")
        assert gai.convention_problems([e], _topics()) == []

    def test_successor_tail_is_allowed(self):
        e = _entry("300", "x", en_title="X", block="**Superseded**（2026-12-20）→ ADR-301",
                   en_block="**Superseded** (2026-12-20) → ADR-301")
        assert gai.convention_problems([e], _topics()) == []

    @pytest.mark.parametrize("kwargs,match", [
        (dict(number="250", slug="x", en_title="X"), "in no topic range"),
        (dict(number="017", slug="x", en_title="X"), "in no topic range"),
        (dict(number="301", slug="x", en_title="X"), "above topic 'api'"),
        (dict(number="300", slug="x", en=False), "has no `.en.md`"),
        (dict(number="300", slug="old-name", en_title="New name"), "300-new-name.md"),
        (dict(number="300", slug="x", en_title="X", block="✅ **Accepted**（2026-12-20）"), "`## 狀態`"),
        (dict(number="300", slug="x", en_title="X", block="**Accepted**\n修訂"), "`## 狀態`"),
        (dict(number="300", slug="x", en_title="X", block="**Accepted**（v2.9.0）"), "`## 狀態`"),
        (dict(number="300", slug="x", en_title="X", en_block="Accepted"), "`## Status`"),
    ])
    def test_refuses(self, kwargs, match):
        number, slug = kwargs.pop("number"), kwargs.pop("slug")
        problems = gai.convention_problems([_entry(number, slug, **kwargs)], _topics())
        assert any(match in p for p in problems), problems

    def test_issued_below_an_existing_adr(self):
        e = _entry("300", "x", en_title="X")
        problems = gai.convention_problems([e], _topics(TOPICS.replace("issued: 300  #", "issued: 299  #")))
        assert any("below ADR-300, which exists" in p for p in problems), problems

    def test_no_topics_file_refuses_every_new_number(self):
        e = _entry("300", "x", en_title="X")
        assert any("no topic range" in p for p in gai.convention_problems([e], None))


# --------------------------------------------------------------------------
# 4. issued_regressions
# --------------------------------------------------------------------------
def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, timeout=30)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    return tmp_path


class TestIssuedRegressions:
    def _commit(self, repo: Path, text: str) -> None:
        (repo / "docs/adr/topics.yaml").write_text(text, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "x")

    def test_lower_than_base(self, repo):
        self._commit(repo, TOPICS)
        now = _topics(TOPICS.replace("issued: 300  #", "issued: 299  #"))
        [line] = gai.issued_regressions(now, repo / "docs/adr", ("HEAD", "HEAD"))
        assert "from 300 at HEAD to 299" in line

    def test_topic_removed(self, repo):
        self._commit(repo, TOPICS)
        now = [t for t in _topics() if t.id != "api"]
        [line] = gai.issued_regressions(now, repo / "docs/adr", ("HEAD", "HEAD"))
        assert "'api'" in line and "is gone" in line

    def test_equal_or_higher_passes(self, repo):
        self._commit(repo, TOPICS)
        assert gai.issued_regressions(_topics(), repo / "docs/adr", ("HEAD", "HEAD")) == []
        higher = _topics(TOPICS.replace("issued: 300  #", "issued: 305  #"))
        assert gai.issued_regressions(higher, repo / "docs/adr", ("HEAD", "HEAD")) == []

    def test_base_without_the_file_passes(self, repo):
        (repo / "README").write_text("x", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "x")
        assert gai.issued_regressions(_topics(), repo / "docs/adr", ("HEAD", "HEAD")) == []

    def test_deleted_topics_file_is_a_regression(self, repo):
        self._commit(repo, TOPICS)
        [a, b] = gai.issued_regressions([], repo / "docs/adr", ("HEAD", "HEAD"))
        assert "is gone" in a and "is gone" in b

    def _adr(self, repo: Path, name: str) -> None:
        (repo / "docs/adr" / name).write_text("# x\n", encoding="utf-8")

    def test_a_retired_number_taken_again_is_refused(self, repo):
        # The base issued 300 and no longer has it (merged or retired): a
        # branch that created its own ADR-300 is reissuing it.
        self._commit(repo, TOPICS)
        [line] = gai.issued_regressions(_topics(), repo / "docs/adr", ("HEAD", "HEAD"), [300])
        assert "ADR-300 is new here" in line and "never reissued" in line

    def test_the_next_number_and_a_number_the_base_has_pass(self, repo):
        self._adr(repo, "300-kept.md")
        self._commit(repo, TOPICS)
        now = _topics(TOPICS.replace("issued: 300  #", "issued: 301  #"))
        assert gai.issued_regressions(now, repo / "docs/adr", ("HEAD", "HEAD"), [300, 301]) == []

    def test_a_hooks_git_dir_changes_nothing(self, repo, monkeypatch):
        # `git commit` in a linked worktree exports GIT_DIR to its hooks.
        self._adr(repo, "300-kept.md")
        self._commit(repo, TOPICS)
        wt = repo.parent / f"{repo.name}-wt"
        _git(repo, "worktree", "add", "-q", str(wt))
        monkeypatch.setenv("GIT_DIR", str(repo / ".git" / "worktrees" / wt.name))
        monkeypatch.setenv("GIT_INDEX_FILE", str(repo / ".git" / "worktrees" / wt.name / "index"))
        adr, base = wt / "docs/adr", ("HEAD", "HEAD")
        assert gai.issued_regressions(_topics(), adr, base, [300]) == []
        lower = _topics(TOPICS.replace("issued: 300  #", "issued: 299  #"))
        [line] = gai.issued_regressions(lower, adr, base)
        assert "from 300 at HEAD to 299" in line

    def test_a_new_number_below_100_is_refused(self, repo):
        self._adr(repo, "005-old.md")
        self._adr(repo, "006-old.en.md")
        self._commit(repo, TOPICS)
        [line] = gai.issued_regressions(_topics(), repo / "docs/adr", ("HEAD", "HEAD"), [5, 6, 7])
        assert "ADR-007 is new" in line and "below 100" in line

    def test_unresolvable_base_fails_closed(self, monkeypatch):
        monkeypatch.setenv("LINT_DIFF_BASE", "no-such-ref-5054")
        with pytest.raises(gai.DiffBaseMissingError):
            gai.issued_regressions(_topics(), Path(gai.ADR_DIR))


# --------------------------------------------------------------------------
# 5. adr_refs.py new
# --------------------------------------------------------------------------
@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs/adr/topics.yaml").write_text(TOPICS, encoding="utf-8")
    (tmp_path / "mkdocs.yml").write_text('extra:\n  platform_version: "2.9.0"\n', encoding="utf-8")
    return tmp_path


TODAY = datetime.date(2026, 12, 20)


class TestNew:
    def test_writes_skeletons_that_keep_the_conventions(self, tree):
        plan = adr_refs.plan_new(tree, "api", "Caller identity", "呼叫者身分", TODAY)
        assert sorted(plan.texts) == ["docs/adr/301-caller-identity.en.md",
                                      "docs/adr/301-caller-identity.md", "docs/adr/topics.yaml"]
        for rel, text in plan.texts.items():
            (tree / rel).write_text(text, encoding="utf-8")
        assert "issued: 301  # trailing comment kept" in (
            tree / "docs/adr/topics.yaml").read_text(encoding="utf-8")
        entry = gai.parse_adr(tree / "docs/adr/301-caller-identity.md")
        assert (entry.title, entry.en_title, entry.status_name) == ("呼叫者身分", "Caller identity", "Proposed")
        topics = topics_lib.load_topics(tree)
        assert gai.convention_problems([entry], topics) == []
        assert gai.status_mismatches([entry]) == []
        zh = (tree / "docs/adr/301-caller-identity.md").read_text(encoding="utf-8")
        assert "version: v2.9.0" in zh and "created_at: 2026-12-20" in zh

    def test_first_number_of_an_empty_topic(self, tree):
        plan = adr_refs.plan_new(tree, "alerting", "Severity dedup", "", TODAY)
        assert "docs/adr/100-severity-dedup.md" in plan.texts
        assert 'title: "ADR-100: Severity dedup"' in plan.texts["docs/adr/100-severity-dedup.md"]

    def test_main_writes_and_dry_run_does_not(self, tree):
        assert adr_refs.main(["new", "api", "X", "--dry-run"], root=tree) == 0
        assert not (tree / "docs/adr/301-x.md").exists()
        assert adr_refs.main(["new", "api", "X"], root=tree) == 0
        assert (tree / "docs/adr/301-x.md").is_file() and (tree / "docs/adr/301-x.en.md").is_file()
        assert adr_refs.main(["new", "api", "Y"], root=tree) == 0
        assert (tree / "docs/adr/302-y.md").is_file()

    @pytest.mark.parametrize("topic,title,match", [
        ("nope", "X", "no topic 'nope'"),
        ("api", "中文", "empty file name"),
        ("api", 'Say "hi"', "double quote"),
    ])
    def test_refuses(self, tree, topic, title, match):
        with pytest.raises(CallerError, match=match):
            adr_refs.plan_new(tree, topic, title, "", TODAY)

    def test_refuses_a_full_range(self, tree):
        (tree / "docs/adr/topics.yaml").write_text(
            TOPICS.replace("issued: 300  #", "issued: 399  #"), encoding="utf-8")
        with pytest.raises(CallerError, match="every number up to 399"):
            adr_refs.plan_new(tree, "api", "X", "", TODAY)

    def test_refuses_a_number_that_has_a_file(self, tree):
        (tree / "docs/adr/301-other.md").write_text("x", encoding="utf-8")
        with pytest.raises(CallerError, match="ADR-301 already has 301-other.md"):
            adr_refs.plan_new(tree, "api", "X", "", TODAY)


# --------------------------------------------------------------------------
# 6. adr_refs.py move: the slug follows the English title from 100 up
# --------------------------------------------------------------------------
def _adr(num: str, en_title: str) -> "dict[str, str]":
    return {
        "zh": f'---\ntitle: "ADR-{num}: 中文"\n---\n\n# ADR-{num}: 中文\n',
        "en": f'---\ntitle: "ADR-{num}: {en_title}"\n---\n\n# ADR-{num}: {en_title}\n',
    }


def _move_repo(repo: Path, num: str, slug: str, en_title: str) -> None:
    (repo / "docs/adr/topics.yaml").write_text(TOPICS, encoding="utf-8")
    a = _adr(num, en_title)
    (repo / f"docs/adr/{num}-{slug}.md").write_text(a["zh"], encoding="utf-8")
    (repo / f"docs/adr/{num}-{slug}.en.md").write_text(a["en"], encoding="utf-8")
    (repo / "docs/guide.md").write_text(f"See [it](adr/{num}-{slug}.md) and ADR-{num}.\n",
                                        encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x")


class TestMoveSlug:
    def test_renumber_into_a_topic_takes_the_english_slug(self, repo):
        _move_repo(repo, "042", "old-slug", "Immutable shards")
        assert adr_refs.main(["move", "ADR-042", "ADR-302"], repo) == 0
        assert (repo / "docs/adr/302-immutable-shards.md").is_file()
        assert (repo / "docs/adr/302-immutable-shards.en.md").is_file()
        guide = (repo / "docs/guide.md").read_text(encoding="utf-8")
        assert "(adr/302-immutable-shards.md) and ADR-302." in guide
        # Moving into the topic issues the number.
        assert "issued: 302  # trailing comment kept" in (
            repo / "docs/adr/topics.yaml").read_text(encoding="utf-8")

    def test_single_quoted_title_is_read_like_the_index(self, repo):
        _move_repo(repo, "042", "old-slug", "x")
        en = repo / "docs/adr/042-old-slug.en.md"
        en.write_text("---\ntitle: 'ADR-042: Quoted title'\n---\n", encoding="utf-8")
        _git(repo, "commit", "-qam", "q")
        assert adr_refs.main(["move", "ADR-042", "ADR-301"], repo) == 0
        assert (repo / "docs/adr/301-quoted-title.md").is_file()

    def test_moving_outside_every_topic_is_refused(self, repo):
        _move_repo(repo, "042", "old-slug", "Immutable shards")
        with pytest.raises(CallerError, match="no topic range"):
            adr_refs.main(["move", "ADR-042", "ADR-250"], repo)

    def test_an_untracked_source_is_refused(self, repo):
        _move_repo(repo, "300", "old-title", "New title")
        (repo / "docs/adr/301-fresh.md").write_text(_adr("301", "x")["zh"], encoding="utf-8")
        with pytest.raises(CallerError, match="git add"):
            adr_refs.main(["move", "ADR-301", "ADR-302"], repo)

    def test_same_number_renames_after_a_title_change(self, repo):
        _move_repo(repo, "300", "old-title", "New title")
        assert adr_refs.main(["move", "ADR-300", "ADR-300"], repo) == 0
        assert sorted(p.name for p in (repo / "docs/adr").glob("300-*")) == [
            "300-new-title.en.md", "300-new-title.md"]
        guide = (repo / "docs/guide.md").read_text(encoding="utf-8")
        assert "(adr/300-new-title.md) and ADR-300." in guide

    def test_same_number_with_nothing_to_rename_is_refused(self, repo):
        _move_repo(repo, "300", "new-title", "New title")
        with pytest.raises(CallerError, match="already follow"):
            adr_refs.main(["move", "ADR-300", "ADR-300"], repo)


class TestDuplicateNumber:
    def test_two_adrs_with_one_number(self):
        a = _entry("300", "alpha", en_title="Alpha")
        b = _entry("300", "beta", en_title="Beta")
        [line] = gai.convention_problems([a, b], _topics())
        assert "both 300-alpha.md and 300-beta.md" in line


# --------------------------------------------------------------------------
# 7. The reading order (`reading:`)
# --------------------------------------------------------------------------
READING = TOPICS + """\
reading:
  - id: first
    zh: 先讀
    en: First
    intro_zh: >-
      第一行，
      第二行。
    intro_en: >-
      Line one,
      line two.
    adrs:
      - ADR-300  # why it opens
  - id: second
    zh: 後讀
    en: Second
    intro_zh: 說明。
    intro_en: Words.
    adrs:
      - ADR-150
"""


class TestReading:
    def test_parses_sections_in_order(self):
        first, second = topics_lib.parse_reading(READING)
        assert (first.id, first.adrs, second.adrs) == ("first", ("300",), ("150",))
        # The Chinese paragraph has no space where the YAML folded it.
        assert (first.intro_zh, first.intro_en) == ("第一行，第二行。", "Line one, line two.")

    def test_topics_still_parse_with_it(self):
        assert _topics(READING) == _topics(TOPICS)

    def test_a_file_without_one_has_no_sections(self):
        assert topics_lib.parse_reading(TOPICS) == []

    @pytest.mark.parametrize("old,new,match", [
        ("    en: Second\n", "", "`en` is missing"),
        ("  - id: second", "  - id: first", "appears twice"),
        ("    adrs:\n      - ADR-150\n", "    adrs: []\n", "at least one ADR"),
        ("      - ADR-150\n", "      - ADR-15\n", "write `- ADR-NNN`"),
        ("    adrs:\n      - ADR-150\n", "    adrs: [ADR-150]\n", "on a line of its own"),
        ("      - ADR-150\n", '      - "ADR-150"\n', "on a line of its own"),
    ])
    def test_refuses(self, old, new, match):
        assert old in READING
        with pytest.raises(topics_lib.TopicsError, match=match):
            topics_lib.parse_reading(READING.replace(old, new))

    def test_problems_name_missing_repeated_and_unknown_adrs(self):
        sections = topics_lib.parse_reading(READING + "      - ADR-300\n")
        out = "\n".join(topics_lib.reading_problems(sections, ["300", "301"]))
        assert "ADR-301: is not in the reading order" in out
        assert "ADR-300: is in the reading order 2 times" in out
        assert "ADR-150: is in the reading order but has no file" in out

    def test_new_goes_after_the_topics_highest_number(self, tree):
        (tree / "docs/adr/topics.yaml").write_text(READING, encoding="utf-8")
        plan = adr_refs.plan_new(tree, "api", "X", "", TODAY)
        first, second = topics_lib.parse_reading(plan.texts["docs/adr/topics.yaml"])
        assert (first.adrs, second.adrs) == (("300", "301"), ("150",))
        assert "ADR-301 follows ADR-300" in plan.notes[0]

    def test_new_of_a_topic_not_listed_yet_goes_last(self):
        text, after = topics_lib.insert_reading(
            READING.replace("ADR-300", "ADR-151"), topics_lib.Topic("api", 300, 399, "x", "x", 300), 301)
        assert after == "150" and topics_lib.parse_reading(text)[1].adrs == ("150", "301")

    def test_new_refuses_a_line_that_is_not_in_a_list(self, tree):
        """The `- ADR-300` of a folded intro is text; a line after it would be too."""
        text = READING.replace("    adrs:\n      - ADR-300  # why it opens\n",
                               "    note: >-\n      - ADR-300\n    adrs: [ADR-300]\n")
        assert text != READING and topics_lib.parse_reading(text)
        (tree / "docs/adr/topics.yaml").write_text(text, encoding="utf-8")
        with pytest.raises(adr_refs.CallerError, match="on a line of its own"):
            adr_refs.plan_new(tree, "api", "X", "", TODAY)

    def test_new_without_a_reading_order_adds_no_line(self, tree):
        plan = adr_refs.plan_new(tree, "api", "X", "", TODAY)
        assert plan.notes == [] and "ADR-301" not in plan.texts["docs/adr/topics.yaml"]


class TestMoveReading:
    @pytest.fixture()
    def moved(self, repo: Path) -> Path:
        for num, title in (("300", "One"), ("301", "Two")):
            for lang, text in _adr(num, title).items():
                name = f"{num}-{title.lower()}{'.en' if lang == 'en' else ''}.md"
                (repo / "docs/adr" / name).write_text(text, encoding="utf-8")
        text = READING.replace("issued: 300", "issued: 301").replace("ADR-150", "ADR-301")
        (repo / "docs/adr/topics.yaml").write_text(text, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "reading")
        return repo

    def test_a_merge_drops_the_merged_adr(self, moved):
        text = (moved / "docs/adr/topics.yaml").read_text(encoding="utf-8")
        (moved / "docs/adr/topics.yaml").write_text(
            text.replace("      - ADR-301\n", "      - ADR-301\n      - ADR-300\n").replace(
                "      - ADR-300  # why it opens\n", "      - ADR-302\n"), encoding="utf-8")
        plan = adr_refs.plan_move(moved, "301", "300", {})
        sections = topics_lib.parse_reading(plan.texts["docs/adr/topics.yaml"])
        assert [s.adrs for s in sections] == [("302",), ("300",)]

    def test_a_merge_that_empties_a_section_is_refused(self, moved):
        with pytest.raises(adr_refs.CallerError, match="remove the section"):
            adr_refs.plan_move(moved, "301", "300", {})

    def test_a_renumbering_keeps_the_place(self, moved):
        plan = adr_refs.plan_move(moved, "300", "305", {})
        sections = topics_lib.parse_reading(plan.texts["docs/adr/topics.yaml"])
        assert [s.adrs for s in sections] == [("305",), ("301",)]
