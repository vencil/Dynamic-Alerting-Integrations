"""Contract tests for scripts/tools/dx/generate_portal_reference.py.

The overview page's tool tables come from the tool registry and the portal's
glossary from docs/glossary{,.en}.md. These tests pin what is refused (a term
in one language only, a dangling related term, a tool that does not exist),
that links survive the move out of docs/, and that --check goes red on a hand
edit and green after a run.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys

import pytest

import _cli_catalog as cat
import generate_portal_reference as gen

ZH = """# 術語表

## A

**Alpha（甲）**
:   甲的說明，見 [乙](integration/README.md#x)。
    <!-- portal: core | related: `B` | tool: playground -->

**`B`**
:   乙。見 [外部](https://example.com/a.md)。
    <!-- portal: ops -->

## 內部代號

**不是條目**
"""
EN = """## A

**Alpha**
:   About alpha, see [b](integration/README.en.md#x).

**`B`**
:   About b, see [guide](a/b.en.md).
"""
REGISTRY = {"tools": [{"key": "playground"}]}
ZH = ZH.replace("related: `B`", "related: B")


def _render(zh=ZH, en=EN):
    return json.loads(gen.render_glossary(zh, en, REGISTRY))


def test_terms_are_paired_by_their_english_name_and_links_become_site_urls():
    a, b = _render()["terms"]
    assert (a["term"], a["title"]["zh"], a["related"], a["tool"]) == ("Alpha", "Alpha（甲）", ["B"], "playground")
    assert f"]({gen.SITE}integration/#x)" in a["def"]["zh"]
    assert f"]({gen.SITE}en/integration/#x)" in a["def"]["en"]
    assert b["title"]["en"] == "B"
    assert "](https://example.com/a.md)" in b["def"]["zh"]
    assert f"]({gen.SITE}en/a/b/)" in b["def"]["en"]


@pytest.mark.parametrize("zh, en, message", [
    (ZH, EN.replace("**Alpha**", "**Omega**"), "different terms: Alpha, Omega"),
    (ZH.replace("related: B", "related: Nope"), EN, "related names no term: Nope"),
    (ZH.replace("tool: playground", "tool: gone"), EN, "tool 'gone' is not in"),
    (ZH.replace("portal: ops", "portal: misc"), EN, "category 'misc'"),
    (ZH.replace("    <!-- portal: ops -->\n", ""), EN, "B: no `<!-- portal:"),
    (ZH.replace(":   乙", "\n:   乙"), EN, "must be the next line"),
])
def test_a_source_that_would_mislead_the_reader_is_refused(zh, en, message):
    with pytest.raises(gen.SourceShapeError, match=re.escape(message)):
        _render(zh, en)


def test_phase_order_and_titles_are_the_hubs():
    hub = (gen.REPO_ROOT / "tools/portal/src/pages/hub-render.js").read_text(encoding="utf-8")
    order = re.search(r"var PHASES = \[([^\]]+)\]", hub).group(1)
    assert re.findall(r"'(\w+)'", order) == list(gen.PHASES)
    for phase, (zh, en) in gen.PHASES.items():
        assert re.findall(rf"'phase-title-{phase}': '([^']+)'", hub) == [en, zh]


def test_the_tables_list_every_public_tool_once():
    registry = gen.load_registry()
    public = {t["key"] for t in registry["tools"] if t["journey_phase"] != gen.INTERNAL_PHASE}
    assert len(public) > 20
    for lang in ("zh", "en"):
        keys = re.findall(r"component=([\w-]+)&", gen.render_tool_tables(registry, lang))
        assert sorted(keys) == sorted(public)


@pytest.fixture
def repo_copy(tmp_path, monkeypatch):
    def copy(src):
        dst = tmp_path / src.relative_to(gen.REPO_ROOT)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        return dst
    overview = {k: copy(v) for k, v in gen.OVERVIEW.items()}
    data = copy(gen.GLOSSARY_JSON)
    commands = copy(gen.CLI_COMMANDS_JS)
    monkeypatch.setattr(gen, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gen, "OVERVIEW", overview)
    monkeypatch.setattr(gen, "GLOSSARY_JSON", data)
    monkeypatch.setattr(gen, "CLI_COMMANDS_JS", commands)
    return overview["zh"], data, commands


def _main(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["generate_portal_reference.py", *argv])
    return gen.main()


@pytest.mark.parametrize("which", [0, 1, 2])
def test_a_hand_edit_is_red_and_a_run_makes_it_green(repo_copy, monkeypatch, capsys, which):
    assert _main(monkeypatch, "--check") == 0
    path = repo_copy[which]
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("Rule Pack", "Rule Pak", 1), encoding="utf-8")
    assert _main(monkeypatch, "--check") == 1
    assert "已過期" in capsys.readouterr().out
    assert _main(monkeypatch) == 0
    if which > 0:
        assert path.read_text(encoding="utf-8") == text
    assert _main(monkeypatch, "--check") == 0


def test_an_unwritable_target_is_rc2_one_line(repo_copy, monkeypatch, capsys):
    data = repo_copy[1]
    data.unlink()
    data.mkdir()
    assert _main(monkeypatch) == 2
    err = capsys.readouterr().err.strip()
    assert err.startswith("ERROR:") and "\n" not in err and "glossary.json" in err


# ── the CLI Playground's command catalog ───────────────────────────────────
def _parser():
    p = argparse.ArgumentParser()
    p.add_argument("metrics", nargs="+", help="names")
    p.add_argument("--need", required=True, choices=["a", "b"], help="One. Two.")
    p.add_argument("--hidden", help=argparse.SUPPRESS)
    p.add_argument("--n", default=3, help="how many (default: %(default)s)")
    p.add_argument("--tag", action="append", help="t")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--x", action="store_true")
    g.add_argument("--y")
    return p


def test_a_parser_becomes_the_fields_the_page_shows():
    out = cat.describe(_parser())
    assert out["args"] == [{"name": "metrics", "help": "names", "required": True, "list": True}]
    assert out["flags"] == [
        {"name": "--need", "help": "One.", "required": True, "choices": ["a", "b"]},
        {"name": "--n", "help": "how many (default: 3)"},
        {"name": "--tag", "help": "t", "repeat": True},
        {"name": "--x", "help": "", "type": "checkbox", "oneOf": 1},
        {"name": "--y", "help": "", "oneOf": 1},
    ]


def test_a_command_with_subcommands_has_no_fields_of_its_own():
    p = argparse.ArgumentParser()
    p.add_subparsers().add_parser("log")
    assert cat.describe(p) == {}


@pytest.mark.parametrize("text,want", [
    ("第一句。第二句。", "第一句。"),
    ("Walks *.yaml, e.g. a.yaml. Then stops.", "Walks *.yaml, e.g. a.yaml."),
    ("清單 (#1560，只報告)", "清單"),
    ("a" * 150 + "; " + "b" * 50, "a" * 150 + "…"),
])
def test_a_help_text_is_cut_to_what_fits_a_field(text, want):
    assert cat.first_sentence(text) == want


def test_every_command_is_listed_with_both_languages():
    source = cat.ENTRYPOINT_PATH.read_text(encoding="utf-8")
    js = gen.CLI_COMMANDS_JS.read_text(encoding="utf-8")
    for name in cat.parse_command_table_text(source):
        assert f"  '{name}': {{\n    description: t(" in js, name


def test_a_tool_that_cannot_be_loaded_is_refused(monkeypatch):
    monkeypatch.setattr(cat.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(
        argv, 1, stdout=b"", stderr=b"boom\n"))
    with pytest.raises(cat.CatalogError, match="failed"):
        cat._capture_in_child("zh")
