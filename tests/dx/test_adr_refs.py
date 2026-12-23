"""adr_refs.py: move every reference of an ADR, rename one of its sections.

Each test builds a small git repository under tmp_path: two or three ADRs
and the files that cite them, in the shapes the repository uses.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import adr_refs
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, CallerError
from _lib_output import OutputWriteError

ADR_001 = """# ADR-001: severity dedup

## 決策

### 1. 抑制

## 後果
"""
ADR_001_EN = """# ADR-001: severity dedup

## Decision

### 1. Inhibit

## Consequences
"""
ADR_003 = """# ADR-003: sentinel

## 決策

1. 第一點
2. 第二點

## 背景
"""
ADR_003_EN = """# ADR-003: sentinel

## Decision

1. one
2. two

## Background
"""
ADR_017 = """# ADR-017: defaults

## 決策

### 9. 路由設定沿目錄逐層繼承

見 [下方](#9-路由設定沿目錄逐層繼承)。

<!-- BEGIN GENERATED: adr-checks section=9 -->
<!-- END GENERATED: adr-checks -->
"""
TOPICS = """topics:
  - id: alerting
    range: [100, 199]
    zh: 告警
    en: Alerting
    issued: 99
"""
CHANGELOG = """# Changelog

## [Unreleased]

- ADR-003 §決策 changed.

## [v1.0.0] — 2026-01-01

- ADR-003 §決策 shipped; see docs/adr/003-sentinel.md.
"""
CODE = """// ADR-003 §Decision item 2: the sentinel
// (see ADR-003
// §Background)
// adr-check: ADR-017/9.1a
func f() {}
"""
DOC = """See [ADR-003](../adr/003-sentinel.md) §決策 and
[the English one](./003-sentinel.en.md), and
[routing](../adr/017-defaults.md#9-路由設定沿目錄逐層繼承) (ADR-017 §9, ADR-017 §決策).
ADR-0031 is not ADR-003; nor is xADR-003.
"""


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, timeout=30)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", "fixture"],
                   cwd=tmp_path, check=True, timeout=30)
    return tmp_path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path, {
        "docs/adr/001-severity-dedup.md": ADR_001,
        "docs/adr/001-severity-dedup.en.md": ADR_001_EN,
        "docs/adr/003-sentinel.md": ADR_003,
        "docs/adr/003-sentinel.en.md": ADR_003_EN,
        "docs/adr/017-defaults.md": ADR_017,
        "docs/adr/topics.yaml": TOPICS,
        "CHANGELOG.md": CHANGELOG,
        "app/main.go": CODE,
        "docs/guide/doc.md": DOC,
    })


def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def _snapshot(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}


def test_renumber_renames_the_files_and_every_reference(repo: Path):
    assert adr_refs.main(["move", "ADR-003", "ADR-103"], repo) == EXIT_OK
    assert not (repo / "docs/adr/003-sentinel.md").exists()
    assert _read(repo, "docs/adr/103-sentinel.md").startswith("# ADR-103: sentinel")
    assert _read(repo, "docs/adr/103-sentinel.en.md").startswith("# ADR-103: sentinel")
    code = _read(repo, "app/main.go")
    assert "// ADR-103 §Decision item 2" in code and "// (see ADR-103\n// §Background)" in code
    doc = _read(repo, "docs/guide/doc.md")
    assert "[ADR-103](../adr/103-sentinel.md) §決策" in doc
    assert "(./103-sentinel.en.md)" in doc
    assert "ADR-0031 is not ADR-103; nor is xADR-003." in doc


def test_released_changelog_sections_are_not_rewritten(repo: Path):
    adr_refs.main(["move", "ADR-003", "ADR-103"], repo)
    log = _read(repo, "CHANGELOG.md")
    assert "- ADR-103 §決策 changed." in log
    assert "- ADR-003 §決策 shipped; see docs/adr/003-sentinel.md." in log


def test_merge_with_a_section_map(repo: Path):
    status = adr_refs.main(["move", "ADR-003", "ADR-001", "--section-map", "Background=Consequences"], repo)
    assert status == EXIT_OK
    assert not (repo / "docs/adr/003-sentinel.md").exists()
    code = _read(repo, "app/main.go")
    assert "// ADR-001 §Decision item 2" in code
    assert "// (see ADR-001\n// §Consequences)" in code
    assert "[ADR-001](../adr/001-severity-dedup.md) §決策" in _read(repo, "docs/guide/doc.md")


def test_merge_refuses_a_section_the_target_lacks(repo: Path):
    before = _snapshot(repo)
    assert adr_refs.main(["move", "ADR-003", "ADR-001"], repo) == EXIT_VIOLATION
    assert _snapshot(repo) == before  # nothing written


def test_merge_refuses_a_mapped_section_the_target_lacks(repo: Path):
    # A typo in --section-map is caught like a kept token, not written as given.
    before = _snapshot(repo)
    status = adr_refs.main(["move", "ADR-003", "ADR-001", "--section-map", "Background=Consequense"], repo)
    assert status == EXIT_VIOLATION
    assert _snapshot(repo) == before


def test_merge_refuses_uncommitted_edits_to_the_removed_adr(repo: Path):
    # git rm would drop the edits with the file.
    (repo / "docs/adr/003-sentinel.md").write_text(ADR_003 + "\nmerged text not yet copied\n", encoding="utf-8")
    before = _snapshot(repo)
    with pytest.raises(CallerError, match="uncommitted changes"):
        adr_refs.main(["move", "ADR-003", "ADR-001", "--section-map", "Background=Consequences"], repo)
    assert _snapshot(repo) == before


def test_a_file_that_cannot_be_written_leaves_the_tree_untouched(repo: Path, monkeypatch):
    # Judged before the first git mv and the first write: no half-moved ADR.
    def refuse(path, **_):
        if str(path).endswith("app/main.go"):
            raise OutputWriteError(path, PermissionError(13, "Permission denied"))
        return str(path)
    monkeypatch.setattr(adr_refs, "check_writable_artifact", refuse)
    before = _snapshot(repo)
    with pytest.raises(OutputWriteError):
        adr_refs.main(["move", "ADR-003", "ADR-103"], repo)
    assert _snapshot(repo) == before


def test_dry_run_writes_nothing(repo: Path, capsys):
    before = _snapshot(repo)
    assert adr_refs.main(["move", "ADR-003", "ADR-103", "--dry-run"], repo) == EXIT_OK
    assert _snapshot(repo) == before
    err = capsys.readouterr().err
    assert "would rename docs/adr/003-sentinel.md → docs/adr/103-sentinel.md" in err
    assert "  app/main.go: 2" in err
    assert "make adr-index" in err


def test_rename_section_renames_the_heading_references_anchors_and_markers(repo: Path):
    assert adr_refs.main(["rename-section", "ADR-017", "9", "4"], repo) == EXIT_OK
    adr = _read(repo, "docs/adr/017-defaults.md")
    assert "### 4. 路由設定沿目錄逐層繼承" in adr
    assert "[下方](#4-路由設定沿目錄逐層繼承)" in adr
    assert "adr-checks section=4 -->" in adr
    doc = _read(repo, "docs/guide/doc.md")
    assert "(../adr/017-defaults.md#4-路由設定沿目錄逐層繼承)" in doc
    assert "(ADR-017 §4, ADR-017 §決策)" in doc
    assert "// adr-check: ADR-017/4.1a" in _read(repo, "app/main.go")


def test_rename_section_by_name(repo: Path):
    assert adr_refs.main(["rename-section", "ADR-003", "Background", "Context"], repo) == EXIT_OK
    assert "## Context" in _read(repo, "docs/adr/003-sentinel.en.md")
    assert "// §Context)" in _read(repo, "app/main.go")


def test_rename_section_refuses_a_name_already_taken(repo: Path):
    with pytest.raises(CallerError):
        adr_refs.main(["rename-section", "ADR-003", "Background", "Decision"], repo)


@pytest.mark.parametrize("argv", [
    ["move", "ADR-009", "ADR-103"],            # no such ADR
    ["move", "ADR-003", "ADR-003"],            # the same one
    ["move", "ADR-003", "103-x"],              # not an ADR number
    ["move", "ADR-003", "ADR-001", "--section-map", "Background"],  # not OLD=NEW
    ["rename-section", "ADR-017", "7", "8"],   # no such heading
])
def test_caller_errors(repo: Path, argv: list[str]):
    with pytest.raises(CallerError):
        adr_refs.main(argv, repo)


def test_git_output_that_is_not_utf8_is_a_caller_error(repo: Path, monkeypatch):
    # A path decoded with "replace" would name no file; refused before any write.
    class Res:
        returncode, stdout, stderr = 0, b"docs/\xff.md\0", b""
    monkeypatch.setattr(adr_refs.subprocess, "run", lambda *a, **k: Res())
    with pytest.raises(CallerError, match="not UTF-8"):
        adr_refs.main(["move", "ADR-003", "ADR-103"], repo)


def test_derived_names_the_regenerators_of_the_touched_files():
    cmds = adr_refs.derived(["docs/adr/001-x.md", "components/tenant-api/internal/handler/h.go", "README.md"])
    assert cmds[:3] == ["make adr-index",
                        "python3 scripts/tools/dx/generate_doc_map.py --generate --lang all",
                        "python3 scripts/tools/dx/gen_adr_checks.py --write"]
    assert "make api-docs" in cmds
    assert adr_refs.derived(["README.md"]) == []
