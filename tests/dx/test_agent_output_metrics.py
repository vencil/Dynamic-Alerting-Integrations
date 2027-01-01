"""Tests for scripts/tools/dx/agent_output_metrics.py: the entry / fence /
percentile definitions in its module docstring, and the CLI exit-code contract."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

DX_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "dx")
import agent_output_metrics as aom  # noqa: E402
from _lib_exitcodes import emit_result  # noqa: E402

SCRIPT = os.path.join(DX_DIR, "agent_output_metrics.py")

SAMPLE = """# Changelog

## [Unreleased]

<!-- staging note -->

### Fixed

- **entry one** short
- **entry two** first line
  second line of two
  - nested bullet of two

  after a blank, still two
- **entry three** only line

### Added

- **entry four** in Added
```
- not an entry: inside a column-0 fence
```
- **entry five** after the fence

## [v2.9.0] - 2026-06-06

- old entry
"""


# ============================================================
# iter_entries
# ============================================================


def _entries():
    return list(aom.iter_entries(aom.split_lines(SAMPLE), 1))


def test_entry_count_and_line_numbers_are_bullets():
    ents = _entries()
    assert [e[1].splitlines()[0] for e in ents] == [
        "- **entry one** short",
        "- **entry two** first line",
        "- **entry three** only line",
        "- **entry four** in Added",
        "- **entry five** after the fence",
        "- old entry",
    ]
    lines = SAMPLE.splitlines()
    for no, body in ents:
        assert lines[no - 1] == body.splitlines()[0]


def test_continuation_nested_wrapped_and_blank_do_not_close():
    two = _entries()[1][1]
    assert "second line of two" in two
    assert "nested bullet of two" in two
    assert "after a blank, still two" in two


def test_column0_fence_content_is_no_entry_and_closes_the_previous_one():
    ents = _entries()
    assert all("inside a column-0 fence" not in body for _, body in ents)
    assert ents[3][1] == "- **entry four** in Added"


def test_column0_heading_closes_entry():
    """`### Added` follows entry three at column 0 -- it must not be absorbed."""
    assert _entries()[2][1] == "- **entry three** only line"


def test_tilde_fence_at_column0_hides_bullets_and_only_its_own_marker_closes_it():
    block = ["- e1", "~~~", "- not an entry", "```", "- still not", "~~~", "- e2"]
    got = [b for _, b in aom.iter_entries(block, 1)]
    assert got == ["- e1", "- e2"]


def test_one_space_indent_closes_entry():
    block = ["- one", "  cont", " single", "- two"]
    assert [b for _, b in aom.iter_entries(block, 1)] == ["- one\n  cont", "- two"]


# ============================================================
# prose_len
# ============================================================


# ============================================================
# nearest_rank
# ============================================================


@pytest.mark.parametrize("p,expected", [(0.5, 2), (0.75, 3), (0.9, 4), (1.0, 4)])
def test_nearest_rank_convention(p, expected):
    assert aom.nearest_rank([1, 2, 3, 4], p) == expected


def test_nearest_rank_empty_is_zero():
    assert aom.nearest_rank([], 0.5) == 0
    assert aom.length_stats([]) == {"median": 0, "p75": 0, "p90": 0, "max": 0}


# ============================================================
# has_evidence_fence
# ============================================================


def test_evidence_fence_positive_and_tilde():
    assert aom.has_evidence_fence("claim\n```\n$ make test\nok\n```\n")
    assert aom.has_evidence_fence("claim\n~~~\n\n  $ pytest -q\n~~~\n")


def test_dollar_in_prose_is_not_evidence():
    assert not aom.has_evidence_fence("cost is $ 5 and\n$ nope outside fence\n")


def test_evidence_commands_lists_every_command_line_of_an_evidence_fence():
    body = "claim\n```\n$ make test\nok\n  $ pytest -q\n3 passed\n```\n"
    assert aom.evidence_commands(body) == ["make test", "pytest -q"]


def test_evidence_commands_ignores_fences_that_do_not_open_with_a_command():
    # `$ later` inside an output-first block is output, not a command
    assert aom.evidence_commands("```\nplain\n$ later\n```\n") == []
    # an evidence fence after a non-evidence one is still found
    assert aom.evidence_commands("```\nplain\n```\n```\n$ ls\n```\n") == ["ls"]
    # a `$ ` line after a non-`$` output line in an evidence fence is still a command
    assert aom.evidence_commands("```\n$ a\nout\n$ b\n```\n") == ["a", "b"]


def test_fence_commands_reads_every_dollar_line_of_every_fence():
    # output-first fence: no evidence for shape, but its `$ ` lines ARE citations;
    # indentation never demotes a `$ ` line to output (an indented fake block
    # would otherwise pass shape while escaping source)
    body = "```\nlog\n$ make test\n```\n- item\n  ```\n  $ pytest -q\n    $ deeper\n  ```\n"
    assert aom.has_evidence_fence(body), "the indented fence opens with a command"
    assert aom.fence_commands(body) == ["make test", "pytest -q", "deeper"]
    assert aom.fence_commands("prose $ not in a fence\n") == []


def test_evidence_commands_and_has_evidence_fence_are_one_ruler():
    for body in ("```\n$ a\n```\n", "```\nx\n```\n", "prose $ a\n", "~~~\n\n$ a\n~~~\n",
                 "```\nx\n~~~\n~~~\n$ ls\n```\n"):
        assert aom.has_evidence_fence(body) is bool(aom.evidence_commands(body)), body


def test_fence_whose_first_line_is_not_a_command_is_not_evidence():
    assert not aom.has_evidence_fence("```\nplain output\n$ later line\n```\n")
    assert not aom.has_evidence_fence("```python\nx = 1\n```\n")


def test_tilde_inside_backtick_fence_does_not_close_it():
    # Discriminating case: an any-marker toggle would close on the first
    # `~~~`, reopen on the second, and read `$ ls` as a first line -> True.
    assert aom.has_evidence_fence("```\nx\n~~~\n~~~\n$ ls\n```\n") is False
    assert aom.has_evidence_fence("~~~\nx\n```\n```\n$ ls\n~~~\n") is False


def test_fence_closer_must_be_bare_and_backtick_info_string_may_not_contain_backtick():
    # "``` trailing" is content, not a closer -> `$ ls` is still inside the block
    assert aom.has_evidence_fence("```\nx\n``` trailing\n$ ls\n```\n") is False
    # "```a`b" cannot open a backtick fence -> `$ ls` is prose, not evidence
    assert aom.has_evidence_fence("```a`b\n$ ls\n```\n") is False
    assert aom.has_evidence_fence("```bash\n$ ls\n```   \n") is True
    block = ["- e1", "```", "- x", "``` not a closer", "- y", "```", "- e2"]
    assert [b for _, b in aom.iter_entries(block, 1)] == ["- e1", "- e2"]


def test_blank_lines_inside_an_entry_count_but_trailing_ones_do_not():
    block = ["- a", "", "  b", "", "", "- c", ""]
    assert [b for _, b in aom.iter_entries(block, 1)] == ["- a\n\n  b", "- c"]


def test_longer_fence_may_contain_shorter_one():
    assert aom.has_evidence_fence("````\n```\n$ ls\n```\n````\n") is False
    assert aom.has_evidence_fence("````\n$ ls\n```\n````\n") is True
    block = ["- e1", "````", "```", "- inner", "```", "````", "- e2"]
    assert [b for _, b in aom.iter_entries(block, 1)] == ["- e1", "- e2"]


# ============================================================
# CLI
# ============================================================


def _run(args, **kw):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **kw)


def test_help_exits_zero():
    assert _run(["--help"]).returncode == 0


def test_no_subcommand_is_caller_error():
    p = _run([])
    assert p.returncode == 2
    assert "subcommand" in p.stderr


def test_a_negative_limit_is_a_caller_error():
    assert _run(["pr-bodies", "--limit", "-1"]).returncode == 2


def test_pr_bodies_gh_failure_reports_the_first_stderr_line(monkeypatch, capsys):
    def boom(*a, **k):
        raise subprocess.CalledProcessError(1, ["gh"], stderr="invalid value for --limit: 0\n\nUsage: ...\n  -w, --web\n")
    monkeypatch.setattr(aom.subprocess, "run", boom)
    assert aom.main(["pr-bodies", "--limit", "0"]) == 2
    err = capsys.readouterr().err
    assert "invalid value for --limit: 0" in err
    assert "--web" not in err


def test_pr_bodies_wrong_element_shape_is_a_caller_error(monkeypatch, capsys):
    monkeypatch.setattr(aom, "_run_gh", lambda state, limit: json.dumps([1, 2]))
    assert aom.main(["--json", "pr-bodies"]) == 2
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(aom, "_run_gh", lambda state, limit: json.dumps([{"body": "x"}]))
    assert aom.main(["pr-bodies"]) == 2
    assert aom.pr_shape_error([{"number": True, "body": "x"}]) is not None
    assert aom.pr_shape_error([{"number": 7, "body": None}]) is None


def test_pr_bodies_gh_missing_is_caller_error(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("gh")
    monkeypatch.setattr(aom.subprocess, "run", boom)
    assert aom.main(["pr-bodies"]) == 2


def test_pr_bodies_counts_fences(monkeypatch, capsys):
    fake = [
        {"number": 1, "body": "## Evidence\n```\n$ make test\n3 passed\n```\n"},
        {"number": 2, "body": "no evidence here"},
        {"number": 3, "body": None},
    ]
    monkeypatch.setattr(aom, "_run_gh", lambda state, limit: json.dumps(fake))
    assert emit_result(aom.main(["--json", "pr-bodies", "--limit", "3"])) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["prs"] == 3
    assert doc["with_evidence_fence"] == 1
    assert doc["evidence_fence_prs"] == [1]
    assert doc["chars"]["max"] == len(fake[0]["body"])


def test_pr_bodies_non_json_is_caller_error(monkeypatch):
    monkeypatch.setattr(aom, "_run_gh", lambda state, limit: "not json")
    assert aom.main(["pr-bodies"]) == 2
