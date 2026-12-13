"""`da-tools init`'s interactive flow answers in DA_LANG, whole.

The bilingual help contract (tests/shared/test_bilingual_help_contract.py)
covers `--help` only. The questions init asks were not covered, and one of
them mixed the two languages: the multi-select question was English in a
zh run, with a Chinese "(預設: …)" after it.

So the flow runs here as the operator runs it — a subprocess, answers on
stdin — once per language:

* ``DA_LANG=en``: nothing printed carries CJK (the same predicate the help
  contract uses for its English-only tools).
* ``DA_LANG=zh``: the run completes and the multi-select question is the
  Chinese one, with its hint in the same language.

``--dry-run`` keeps the run free of `da-guard` (nothing is written).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "tools" / "ops" / "init_project.py"
sys.path.insert(0, str(REPO / "tests" / "shared"))
from test_bilingual_help_contract import CJK_RE  # noqa: E402

# An unknown CI platform first (the choice question's "say it, ask again"
# path), then the defaults for every other question.
_ANSWERS = "nope\n" + "\n" * 12


def _run(tmp_path: Path, lang: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if k not in ("DA_LANG", "LC_ALL", "LANG", "LANGUAGE")}
    env["DA_LANG"] = lang
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(TOOL), "-o", str(tmp_path / "proj"), "--dry-run"],
        input=_ANSWERS, capture_output=True, text=True, encoding="utf-8",
        env=env, cwd=tmp_path, timeout=120)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """One run per language, shared by the assertions below (each run walks
    the whole flow in a fresh interpreter, which is the slow part)."""
    return {lang: _run(tmp_path_factory.mktemp(f"init-{lang}"), lang)
            for lang in ("en", "zh")}


def test_the_english_run_prints_no_cjk(runs):
    proc = runs["en"]
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout + proc.stderr
    hit = CJK_RE.search(out)
    assert hit is None, (
        "DA_LANG=en init printed CJK: "
        f"{out[max(0, hit.start() - 60):hit.start() + 60]!r}")
    assert "Enter numbers or names, comma-separated (default: " in out


def test_the_chinese_run_asks_the_multi_select_in_chinese(runs):
    proc = runs["zh"]
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "輸入編號或名稱，以逗號分隔 (預設: " in proc.stdout
    assert "Enter numbers or names" not in proc.stdout


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_the_flow_reaches_the_plan(runs, lang):
    """Anti-vacuity: the answers above walk the whole question set, so the
    assertions are about the full flow, not a run that stopped early."""
    proc = runs[lang]
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert ".da-init.yaml" in proc.stdout
