"""Parity guards for the review-bot configs (.gemini/, .coderabbit.yaml).

* REVIEW.md holds the review instructions. Gemini's GitHub App reads only
  `.gemini/styleguide.md`, so the sections the two share must say the same
  after normalisation.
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


def _section(rel: str, title: str) -> str:
    m = re.search(rf"^## {title}[^\n]*\n(.*?)(?=^## |\Z)", _read(rel), re.S | re.M)
    assert m, f"'## {title}' section missing in {rel}"
    return _norm(re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S))


def test_gemini_says_what_review_md_says():
    for title in ("文件", "程式與設定", "不需要留的"):
        assert _section("REVIEW.md", title) == _section(".gemini/styleguide.md", title), title


def test_coderabbit_has_no_instructions_of_its_own():
    """It reads REVIEW.md by itself; a second text here would drift from it."""
    assert "path_instructions" not in yaml.safe_load(_read(".coderabbit.yaml"))["reviews"]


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
