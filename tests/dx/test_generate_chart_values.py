"""test_generate_chart_values.py — the VALUES.md generator."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

import generate_chart_values as gcv

SOURCE = """\
# Banner of the file, not of a key.

# How many pods run, e.g. two for a spare. The rest is detail.
replicas: 2
image:
  # ── Registry path ──
  repository: ghcr.io/x/y  # not used: the comment above wins
  # renovate: datasource=docker depName=x
  tag: ""
  pull: Always  # When to pull (#1234)
resources:
  limits:
    memory: 64Mi
extra: []
pipe: "a|b"
script: |
  one
  two
"""


def _by_key(source=SOURCE):
    return {name: (line, default, text) for name, line, default, text in gcv.rows(source)}


def test_rows_carry_line_default_and_first_sentence():
    rows = _by_key()
    assert rows["replicas"] == (4, "`2`", "How many pods run, e.g. two for a spare.")
    assert rows["image.repository"][2] == "Registry path"
    assert rows["image.tag"][1:] == ('`""`', "")
    assert rows["image.pull"][2] == "When to pull"
    assert rows["extra"][1] == "`[]`"
    assert rows["pipe"][1] == "`a\\|b`"
    assert rows["script"][1] == "（見 values.yaml）"


def test_a_mapping_without_comments_is_one_row():
    rows = _by_key()
    assert "resources" in rows
    assert not [k for k in rows if k.startswith("resources.")]


def test_text_that_looks_like_markup_is_escaped():
    text = gcv.render("c", "# Use <name> or `a|b` here\nk: 1\n")
    assert "Use \\<name> or `a\\|b` here" in text


def test_a_key_without_a_value_shows_null_not_an_empty_code_span():
    assert _by_key("a:\nb: \"\"\n")["a"][1] == "`null`"
    assert _by_key("a:\nb: \"\"\n")["b"][1] == '`""`'


@pytest.mark.parametrize("source, text", [
    ('k: "Use # here\n  and on"\n', ""),
    ('k: {a: "x # y",\n  b: 1}\n', ""),
    ("k: # note\n  value\n", "note"),
    ("k: | # note\n  a # b\n", "note"),
])
def test_only_a_comment_on_the_keys_line_is_a_comment(source, text):
    assert _by_key(source)["k"][2] == text


def test_a_long_default_is_cut():
    row = _by_key(f"k: {'x' * 80}\n")["k"]
    assert row[1].endswith("…`") and len(row[1]) < 60


@pytest.fixture
def repo(tmp_path, monkeypatch):
    chart = tmp_path / "helm" / "demo"
    chart.mkdir(parents=True)
    (chart / "Chart.yaml").write_text("name: demo\n", encoding="utf-8")
    (chart / "values.yaml").write_text("# One.\na: 1\n", encoding="utf-8")
    monkeypatch.setattr(gcv, "require_project_root", lambda *a, **k: tmp_path)
    return chart


def _run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["generate_chart_values.py", *argv])
    return gcv.main()


def test_check_fails_on_drift_and_passes_after_writing(repo, monkeypatch):
    assert _run(monkeypatch, "--check") == 1
    assert _run(monkeypatch) == 0
    assert _run(monkeypatch, "--check") == 0
    (repo / "values.yaml").write_text("# One.\na: 2\n", encoding="utf-8")
    assert _run(monkeypatch, "--check") == 1


@pytest.mark.parametrize("bad", ["- a\n", "a: [\n", "", "a: 1\na: 2\n"])
def test_an_unusable_values_file_is_a_caller_error(repo, monkeypatch, bad):
    (repo / "values.yaml").write_text(bad, encoding="utf-8")
    assert _run(monkeypatch, "--check") == 2


def test_a_write_that_cannot_land_is_rc_2_and_writes_nothing(repo, monkeypatch, capsys):
    """The second chart's page is a directory: the batch is refused whole."""
    other = repo.parent / "later"
    other.mkdir()
    for name in ("Chart.yaml", "values.yaml"):
        (other / name).write_bytes((repo / name).read_bytes())
    (other / "VALUES.md").mkdir()
    assert _run(monkeypatch) == 2
    assert "VALUES.md" in capsys.readouterr().err
    assert not (repo / "VALUES.md").exists()


def test_every_top_level_key_of_every_chart_is_on_its_page():
    root = Path(gcv.__file__).resolve().parents[3]
    for page, content in gcv.pages(root):
        values = yaml.safe_load((page.parent / "values.yaml").read_text(encoding="utf-8"))
        missing = [k for k in values if f"[`{k}`]" not in content and f"[`{k}." not in content]
        assert not missing, f"{page.parent.name}: {missing}"
