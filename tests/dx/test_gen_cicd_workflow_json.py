"""Tests for gen_cicd_workflow_json (#5209).

cicd-workflow.json is what the portal's CI/CD setup wizard shows, rendered by
`da-tools init`'s own GitHub generator. These pin that the committed copy is
current, that the image slot is the only thing left open, and the exit codes
the pre-commit / CI drift gate relies on.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import gen_cicd_workflow_json as gen
import _init_pins

_REPO = Path(__file__).resolve().parents[2]


def test_committed_copy_matches_the_cli():
    # Bytes: a CRLF copy would reach the portal bundle.
    assert (_REPO / gen.OUT_REL).read_bytes() == gen.render().encode("utf-8"), (
        "run `make cicd-workflow-json`")


def test_every_template_has_one_image_slot_and_the_pinned_actions():
    doc = json.loads(gen.render())
    assert doc["daToolsImage"] == _init_pins.DA_TOOLS_IMAGE
    assert set(doc["deployMethods"]) == {"helm", "kustomize"}
    for deploy in doc["deployMethods"]:
        text = "\n".join(gen.unfold(doc["lines"], deploy))
        # The wizard replaces the first occurrence only.
        assert text.count(gen.IMAGE_PLACEHOLDER) == 1, deploy
        assert _init_pins.DA_TOOLS_IMAGE not in text, deploy
        for pin in (_init_pins.CHECKOUT_ACTION, _init_pins.SETUP_HELM_ACTION,
                    _init_pins.STICKY_COMMENT_ACTION):
            assert f"uses: {pin}" in text, (deploy, pin)


def test_a_shared_line_is_written_once_and_every_method_reads_back_whole():
    a = ["on:", "", "x: 1", "same", "tail"]
    b = ["on:", "", "y: 2", "y: 3", "same"]
    folded = gen.fold({"a": a, "b": b})
    assert folded == ["on:", "", {"a": ["x: 1"], "b": ["y: 2", "y: 3"]}, "same",
                      {"a": ["tail"], "b": []}]
    assert (gen.unfold(folded, "a"), gen.unfold(folded, "b")) == (a, b)
    with pytest.raises(ValueError, match="two deploy methods"):
        gen.fold({"a": a, "b": b, "c": a})


def _run(monkeypatch, *argv) -> int:
    monkeypatch.setattr(sys, "argv", ["gen_cicd_workflow_json.py", *argv])
    return gen.main()


def test_check_reports_drift(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    assert _run(monkeypatch, "--check") == 1  # copy missing
    assert _run(monkeypatch) == 0
    assert _run(monkeypatch, "--check") == 0
    copy = tmp_path / gen.OUT_REL
    copy.write_bytes(copy.read_bytes().replace(b"actions/checkout@v", b"actions/checkout@v9", 1))
    capsys.readouterr()
    assert _run(monkeypatch, "--check") == 1
    assert "make cicd-workflow-json" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["--check"]])
def test_no_readable_version_is_a_caller_error(monkeypatch, tmp_path, argv, capsys):
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(_init_pins, "DA_TOOLS_IMAGE", None)
    assert _run(monkeypatch, *argv) == 2
    assert "VERSION" in capsys.readouterr().err
    assert not (tmp_path / gen.OUT_REL).exists()
