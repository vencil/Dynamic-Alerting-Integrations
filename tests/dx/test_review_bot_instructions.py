"""Parity guards for the review-bot configs (.gemini/, .coderabbit.yaml).

* The docs-review instruction exists twice (CodeRabbit `&docs_claims` and the
  Gemini styleguide "文件" section). Both must say the same thing after
  normalisation; this replaces the old "edit one, remember the other" comment.
* `.gemini/config.yaml` `ignore_patterns` must cover every directory the
  adapter generator owns, so Gemini never leaves findings on generated files.
* `.gemini/settings.json` must point Gemini CLI at AGENTS.md: the CLI reads
  only GEMINI.md by default, and AGENTS.md is the shared master copy.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re

import yaml

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _read(rel: str) -> str:
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


def _norm(text: str) -> str:
    """Drop markdown decoration and all whitespace; keep the words."""
    text = text.replace("`", "").replace("**", "")
    return re.sub(r"\s+", "", text)


def _coderabbit_docs_instruction() -> str:
    cfg = yaml.safe_load(_read(".coderabbit.yaml"))
    for entry in cfg["reviews"]["path_instructions"]:
        if entry["path"] == "docs/**/*.md":
            return entry["instructions"]
    raise AssertionError("docs/**/*.md path instruction missing in .coderabbit.yaml")


def _gemini_docs_section() -> str:
    text = _read(".gemini/styleguide.md")
    m = re.search(r"^## 文件[^\n]*\n(.*?)(?=^## )", text, re.S | re.M)
    assert m, "'## 文件' section missing in .gemini/styleguide.md"
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)
    return body


def test_docs_review_instruction_same_in_both_bots():
    assert _norm(_coderabbit_docs_instruction()) == _norm(_gemini_docs_section())


def test_coderabbit_docs_instruction_shared_by_all_docs_paths():
    cfg = yaml.safe_load(_read(".coderabbit.yaml"))
    texts = {e["instructions"] for e in cfg["reviews"]["path_instructions"]}
    assert len(texts) == 1, "path_instructions should share one anchored text"


def _generator_roots() -> tuple[str, ...]:
    path = os.path.join(REPO, "scripts", "tools", "dx", "gen_agent_adapters.py")
    spec = importlib.util.spec_from_file_location("_gen_agent_adapters_for_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return tuple(mod.OUT_ROOTS)


def test_gemini_ignores_every_generator_output_root():
    cfg = yaml.safe_load(_read(".gemini/config.yaml"))
    patterns = cfg["ignore_patterns"]
    roots = _generator_roots()
    assert roots, "generator exposes no output roots"
    missing = [
        r for r in roots
        if not any(p.startswith(r.rstrip("/") + "/") for p in patterns)
    ]
    assert not missing, f"generated roots not in .gemini/config.yaml ignore_patterns: {missing}"


def test_gemini_cli_reads_agents_md():
    """Gemini CLI reads GEMINI.md unless `context.fileName` says otherwise
    (gemini-cli docs/cli/gemini-md.md); without this it never sees AGENTS.md."""
    cfg = json.loads(_read(".gemini/settings.json"))
    names = cfg.get("context", {}).get("fileName")
    names = [names] if isinstance(names, str) else (names or [])
    assert "AGENTS.md" in names, f".gemini/settings.json context.fileName = {names!r}"
    assert os.path.isfile(os.path.join(REPO, "AGENTS.md"))
