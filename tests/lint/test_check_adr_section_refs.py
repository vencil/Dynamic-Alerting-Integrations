"""Self-test for check_adr_section_refs.py (ADR-027 §9 item 8).

An ``ADR-NNN §<section>`` reference must name a heading of that ADR, by its
number, code or name; ``ADR-NNN`` alone must name an ADR that exists.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml


import check_adr_section_refs as lint  # noqa: E402

ADR_024 = """# ADR-024: an example

## 狀態

## 決策

### 3. Custom Alerts：平台 authored 的 recipe

### 5. 驗證雙層

## 相鄰破口：gateway fail-open 的顯式風險接受

### D3 honest boundary + PII 最小化

#### ⚠️ Implementation gotcha：Regex 邊界

```yaml
## 9. a heading inside a code block is not a heading
```
"""


@pytest.fixture()
def adrs(tmp_path: Path) -> dict[str, list[lint.Heading]]:
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "024-example.md").write_text(ADR_024, encoding="utf-8")
    (tmp_path / "docs" / "adr" / "024-example.en.md").write_text(
        "# ADR-024\n\n## Consequences\n\n### 7. Forecast recipe\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "adr" / "027-identity.md").write_text("# ADR-027\n\n## 決定\n\n### 7. 範圍\n", encoding="utf-8")
    return lint.load_adrs(tmp_path)


def _sections(adrs, line: str) -> list[str]:
    return [f.section for f in lint.scan_text("x.go", line, adrs)]


@pytest.mark.parametrize(
    "line",
    [
        "see ADR-024 §3 for the recipe library",
        "(ADR-024 §5.)",
        "ADR-024 §7 and ADR-024 §Consequences",  # the English file's headings count too
        "ADR-024 §Custom alerts",  # name after the leading number
        "ADR-024 §驗證雙層的兩層",  # CJK running text: the heading is a prefix
        "ADR-024 §fail-open",  # a name inside the heading
        "ADR-024 §D3",  # a leading code
        "ADR-024 §Implementation gotcha",  # leading symbols are not the name
        "ADR-024 §3、§5 and ADR-024's §7",
        "ADR-027 §7",
    ],
)
# adr-check: ADR-305/9.8a
def test_existing_sections_pass(adrs, line):
    assert _sections(adrs, line) == []


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("ADR-024 §S6b-2 (#741)", ["S6b-2"]),
        ("ADR-024 §9", ["9"]),  # only inside a code block
        ("ADR-024 §4", ["4"]),
        ("ADR-024 §3、§8", ["8"]),  # a chained section is checked too
        ("ADR-024 §3 / §Nonexistent", ["Nonexistent"]),
        ("ADR-099 §1", ["1"]),  # no such ADR
    ],
)
# adr-check: ADR-305/9.8a
def test_missing_sections_fail(adrs, line, want):
    assert _sections(adrs, line) == want


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("ADR-099 decided it", ["099"]),
        ("a pre-ADR-099 record, see ADR-098", ["098", "099"]),
        ("ADR-024 and ADR-027 exist", []),
        ("ADR-0999 and XADR-099 are no ADR numbers", []),
        ("ADR-099 §1", ["099"]),  # one finding, not two
        ("ADR-024/099, ADR-027、098 and ADR-024～097", ["097", "098", "099"]),
        ("ADR-024 / 027", []),
    ],
)
# adr-check: ADR-305/9.8b
def test_a_number_with_no_adr_fails(adrs, line, want):
    assert [f.adr for f in lint.scan_text("x.go", line, adrs)] == want


def test_a_required_check_name_is_no_reference(adrs, tmp_path):
    name = "Federation E2E (ADR-099 IV)"
    (tmp_path / ".github").mkdir()
    (tmp_path / lint.REQUIRED_CHECKS).write_text(
        f"required:\n  - {{name: {name}, kind: gate}}\n", encoding="utf-8")
    names = lint.required_check_names(tmp_path)
    assert names == [name]
    assert lint.scan_text("ci.yml", f"name: {name} — run", adrs, not_refs=names) == []
    assert [f.adr for f in lint.scan_text("ci.yml", f"{name}, see ADR-099", adrs, not_refs=names)] == ["099"]


def test_the_real_required_check_names_are_read():
    """The reader follows the shape the file really has: every entry gives a name."""
    data = yaml.safe_load((lint.REPO_ROOT / lint.REQUIRED_CHECKS).read_text(encoding="utf-8"))
    assert sorted(lint.required_check_names(lint.REPO_ROOT)) == sorted(c["name"] for c in data["required"])


# A link to the ADR between ADR-NNN and §, and a reference broken onto the
# next line (a wrapped comment or paragraph), are the same reference (#4193).
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("see [ADR-024](../adr/024-example.md) §3.", []),
        ("[ADR-024](../adr/024-example.md#3-custom) §Blast radius", ["Blast"]),
        ("[ADR-024](../adr/024-example.md)§9 and §5", ["9"]),
        ("(ADR-024\n# §5 validation)", []),
        ("(ADR-024\n# §Blast radius Layer 3)", ["Blast"]),
        ("// see ADR-024\n// §3、§8", ["8"]),
        ("-- ADR-024\n-- §4", ["4"]),
        (" * ADR-024's\n * §S6b-2", ["S6b-2"]),
        ("; ADR-024 \n; §4", ["4"]),
        ("> quoting [ADR-024](x.md)\n> §4 here", ["4"]),
        ("a paragraph wrapped after ADR-024\n§4 as its section", ["4"]),
        ("ADR-099\n# §1", ["1"]),
        ("ADR-024 [§驗證雙層](../adr/024-example.md)", []),
        ("ADR-024 [§Nonexistent](../adr/024-example.md)", ["Nonexistent"]),
        ("see ADR-024\n[§Nonexistent](x.md)", ["Nonexistent"]),
    ],
)
# adr-check: ADR-305/9.8a
def test_link_and_line_break_references_are_checked(adrs, text, want):
    assert _sections(adrs, text) == want


@pytest.mark.parametrize(
    "text",
    [
        "ADR-024\n\n§4 after a blank line is not its section",
        "ADR-024 is cited\n§4 here is not after it",  # ADR-NNN does not end the line
        "ADR-024\n# see §4 below",  # § does not open the next line
        "ADR-024",  # the last line
    ],
)
# adr-check: ADR-305/9.8a
def test_a_section_not_continuing_the_reference_is_not_its_section(adrs, text):
    assert _sections(adrs, text) == []


# adr-check: ADR-305/9.8a
def test_a_broken_reference_is_reported_on_the_line_with_the_adr(adrs):
    found = lint.scan_text("x.yaml", "a: 1\n# (ADR-024\n#  §4)\n", adrs)
    assert [(f.line, f.adr, f.section) for f in found] == [(2, "024", "4")]


def test_find_findings_scans_tracked_files_and_skips_changelog(tmp_path: Path):
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "024-example.md").write_text(ADR_024, encoding="utf-8")
    (tmp_path / "a.go").write_text("// ADR-024 §S5 validation\n// ADR-024 §5 validation\n", encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text("- ADR-024 §S5 (released)\n", encoding="utf-8")
    (tmp_path / "untracked.md").write_text("ADR-024 §S5\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    subprocess.run(["git", "add", "docs", "a.go", "CHANGELOG.md"], cwd=tmp_path, check=True, timeout=30)
    found = lint.find_findings(tmp_path)
    assert [(f.path, f.line, f.section) for f in found] == [("a.go", 1, "S5")]


def test_an_untracked_adr_does_not_satisfy_a_reference(tmp_path: Path):
    # A new ADR left unstaged must not make a reference pass locally that
    # fails on CI's clean checkout.
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "024-example.md").write_text(ADR_024, encoding="utf-8")
    (tmp_path / "docs" / "adr" / "099-new.md").write_text("# ADR-099\n\n## 1. New\n", encoding="utf-8")
    (tmp_path / "a.go").write_text("// ADR-099 §1 new decision\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    subprocess.run(["git", "add", "docs/adr/024-example.md", "a.go"], cwd=tmp_path, check=True, timeout=30)
    found = lint.find_findings(tmp_path)
    assert [(f.path, f.adr, f.reason) for f in found] == [("a.go", "099", "no such ADR under docs/adr/")]


def test_find_findings_without_adrs_cannot_run(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    with pytest.raises(FileNotFoundError):
        lint.find_findings(tmp_path)


_ONE = [lint.Finding("a.go", 1, "024", "S5", "no heading of the ADR has this number or name")]


@pytest.mark.parametrize("argv, findings, want", [
    ([], _ONE, lint.EXIT_OK),             # report-only without --ci
    (["--ci"], _ONE, lint.EXIT_VIOLATION),
    (["--ci"], [], lint.EXIT_OK),
])
def test_main_exit_code(monkeypatch, capsys, argv, findings, want):
    monkeypatch.setattr(sys, "argv", ["check_adr_section_refs.py", *argv])
    monkeypatch.setattr(lint, "find_findings", lambda: findings)
    assert lint.main() == want
    if findings:
        assert "a.go:1: ADR-024 S5" in capsys.readouterr().out


def test_main_without_adrs_is_a_caller_error(monkeypatch):
    def no_adrs():
        raise FileNotFoundError("no tracked ADR")
    monkeypatch.setattr(sys, "argv", ["check_adr_section_refs.py", "--ci"])
    monkeypatch.setattr(lint, "find_findings", no_adrs)
    assert lint.main() == lint.EXIT_CALLER_ERROR


def test_main_json_report_carries_the_ci_status(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["check_adr_section_refs.py", "--json", "--ci"])
    monkeypatch.setattr(lint, "find_findings", lambda: _ONE)
    rep = lint.main()
    assert isinstance(rep, lint.Report)
    assert rep.status == lint.EXIT_VIOLATION
    assert rep.document == [{"path": "a.go", "line": 1, "adr": "024", "section": "S5",
                        "reason": "no heading of the ADR has this number or name"}]


# #4293: what a reference names inside its section — a quoted name, an
# item number — and ADR-024's retired codes.
ADR_036 = """# ADR-036

## 決策

### 2. 解析結果 JSON

**寫 conf.d 檔：Go 是唯一的寫者。** Python 工具只決定「改什麼」。

### 3. 運作方式

1. 一
2. 二

- 不是第三項
#### 3.1 細節

3. 子節的第三項

## 待決題

### 5. 判定的參數
"""


@pytest.fixture()
def sections(tmp_path: Path):
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "036-example.md").write_text(ADR_036, encoding="utf-8")
    (tmp_path / "docs" / "adr" / "036-example.en.md").write_text(
        "# ADR-036\n\n### 2. The JSON\n\n**Go is the only writer.**\n", encoding="utf-8"
    )
    return lint.load_adrs(tmp_path), lint.load_sections(tmp_path)


def _reasons(sections, line: str) -> list[str]:
    adrs, secs = sections
    return [f.reason for f in lint.scan_text("x.go", line, adrs, secs)]


@pytest.mark.parametrize(
    "line",
    [
        '// ADR-036 §2 "寫 conf.d 檔：Go 是唯一的寫者"',
        "// ADR-036 §2 「Go 是唯一的寫者」",  # a phrase of the section
        '// (ADR-036 §2 "Go is the only writer", step 10)',  # the other language's file
        '// ADR-036 §2 "寫conf.d檔"',  # spaces are not compared
        "// ADR-036 §3 item 2",
        "// ADR-036 §3 第 3 項",  # an item of a subsection counts for the section
        "// ADR-036 §2 is the JSON",  # nothing named inside the section
        "// ADR-036 §待決 5",  # a numbered subsection of the section
        "// ADR-036 §待決 5：how it runs",
        "// ADR-036 §待決 2026-08 量到",  # a date
        "// ADR-036 §待決 16 台機器",  # a count
        "// ADR-036 §待決 30 秒",
        "// ADR-036 §待決 25s",
        "// ADR-036 §細節 9 of them",  # no numbered subsections: the number is prose
    ],
)
# adr-check: ADR-305/9.8a
def test_names_inside_the_section_pass(sections, line):
    assert _reasons(sections, line) == []


@pytest.mark.parametrize(
    "line, want",
    [
        ('// ADR-036 §2 "寫 conf.d：Go 是唯一的寫者"', 'the quoted name "寫 conf.d：Go 是唯一的寫者" is not in §2'),
        ('// ADR-036 §3 "Go 是唯一的寫者"', 'the quoted name "Go 是唯一的寫者" is not in §3'),
        ("// ADR-036 §3 item 4", "§3 has no item 4"),
        ("// ADR-036 §2 item 1", "§2 has no item 1"),
        ("// ADR-036 §待決 9", "§待決 has no subsection 9"),
        ("// ADR-036 §待決 4）", "§待決 has no subsection 4"),
    ],
)
# adr-check: ADR-305/9.8a
def test_names_not_inside_the_section_fail(sections, line, want):
    assert _reasons(sections, line) == [want]


@pytest.mark.parametrize(
    "text, want",
    [
        # A quote opened at the end of a line and closed on the next.
        ('// ADR-036 §2 "Go is the only\n// writer", step 10\n', []),
        ('// ADR-036 §2 "Go is the only\n// reader", step 10\n',
         ['the quoted name "Go is the only reader" is not in §2']),
    ],
)
# adr-check: ADR-305/9.8a
def test_a_quote_wrapped_onto_the_next_line_is_one_quote(sections, text, want):
    adrs, secs = sections
    assert [f.reason for f in lint.scan_text("x.go", text, adrs, secs)] == want


# adr-check: ADR-305/9.8a
def test_a_section_named_in_one_language_holds_the_other_files_text(tmp_path: Path):
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "099-x.md").write_text(
        "# ADR-099\n\n## 決策\n\n## 後果\n\n序列數截斷要固定。\n", encoding="utf-8")
    (tmp_path / "docs" / "adr" / "099-x.en.md").write_text(
        "# ADR-099\n\n## Decision\n\n## Consequences\n\nSeries truncation must be stable.\n", encoding="utf-8")
    adrs, secs = lint.load_adrs(tmp_path), lint.load_sections(tmp_path)
    def reasons(line):
        return [f.reason for f in lint.scan_text("x.go", line, adrs, secs)]
    assert reasons('// ADR-099 §Consequences "序列數截斷要固定"') == []
    assert reasons('// ADR-099 §後果 "Series truncation"') == []
    assert reasons('// ADR-099 §Consequences "不存在的句子"') == [
        'the quoted name "不存在的句子" is not in §Consequences']


def test_a_missing_section_is_one_finding_not_two(sections):
    assert _reasons(sections, '// ADR-036 §9 "Go 是唯一的寫者"') == [
        "no heading of the ADR has this number or name"
    ]


def test_a_section_number_with_a_letter_is_one_token(adrs):
    # ``§2b`` was read as ``§2`` and passed; ADR-024's example has no ``2b``.
    assert _sections(adrs, "// ADR-024 §2b slot") == ["2b"]


# adr-check: ADR-305/9.8a
def test_the_repository_is_clean():
    assert lint.find_findings() == []


# A part of an ADR cited in a form other than § (#5054).
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("ADR-024 Decision 9", "Decision 9"),
        ("ADR-024 decisions 3, 4", "decisions 3"),
        ("ADR-024 決策 4）", "決策 4"),
        ("ADR-024 contract 6", "contract 6"),
        ("ADR-024 point 7", "point 7"),
        ("ADR-024 item 8", "item 8"),
        ("ADR-024 section 9", "section 9"),
        ("ADR-024 第 7 點", "第 7"),
        ("ADR-024 #6;", "#6"),
        ("ADR-024 Capability B,", "Capability B"),
        ("[ADR-024](../adr/024-example.md) Decision 9", "Decision 9"),
        ("ADR-024's decision 5", "decision 5"),
        ("// (ADR-024\n// decision 5): x", "decision 5"),  # broken onto the next line
        ("// (ADR-024 decision\n// 5): x", "decision // 5"),
        ("# ADR-024 Capability\n# B, #741", "Capability # B"),
        ("ADR-024 決定 5", "決定 5"),  # 038's zh heading is 決定
        ("ADR-024 §決策 9", "§決策 9"),  # a § before the word: still item 9, not §決策
        ("ADR-024 的決策 9", "決策 9"),
        ("ADR-024（決策 9）", "決策 9"),
        ("ADR-024: decision 9", "decision 9"),
        ("ADR-024 Decision\u00a09", "Decision 9"),  # a no-break space
    ],
)
def test_non_section_forms_fail(adrs, text, want):
    found = lint.scan_text("x.go", text, adrs)
    assert [(f.line, f.section) for f in found] == [(1, want)]
    assert "§" in found[0].reason


@pytest.mark.parametrize(
    "text",
    [
        "ADR-024 §3 item 2",  # the § form, an item inside it
        "ADR-024 §決策 第 9 點",
        "ADR-024 §Decision item 9",
        "(ADR-024, #741)",  # an issue after the ADR, not a part of it
        "ADR-024 #741",  # an issue number has more than two digits
        "ADR-024 決策層驗證",  # a word, not a numbered part
        "ADR-024 clause",  # no number
        "ADR-024 step 4 (#2906)",  # not yet a finding (see the lint's docstring)
        "ADR-024 第 3 步",
    ],
)
def test_section_and_other_forms_pass(adrs, text):
    assert [f for f in lint.scan_text("x.go", text, adrs) if "not a §" in f.reason] == []
