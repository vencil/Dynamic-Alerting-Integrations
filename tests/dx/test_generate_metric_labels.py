"""generate_metric_labels.py (#4387): --check against the committed reading,
and a write that fails.

The reading itself (da-guard metric-labels over the charts' Go source) is
Go's, tested in pkg/metricdecl; here `render` is replaced so the CLI's own
contract is what runs.
"""
from __future__ import annotations

import pytest

import generate_metric_labels as gml  # noqa: E402  (path via conftest)

EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR = 0, 1, 2


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """The tool pointed at a scratch repo whose reading is `{}\\n`."""
    monkeypatch.setattr(gml, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gml, "OUTPUT", tmp_path / "metric_labels.json")
    monkeypatch.setattr(gml, "render", lambda _root: "{}\n")
    return tmp_path


def _main(monkeypatch, *args: str) -> int:
    monkeypatch.setattr("sys.argv", ["generate_metric_labels.py", *args])
    return gml.main()


def test_check_is_1_when_the_file_differs_and_0_when_it_agrees(tree, monkeypatch, capsys):
    (tree / "metric_labels.json").write_text("{\"stale\": {}}\n", encoding="utf-8", newline="\n")
    assert _main(monkeypatch, "--check") == EXIT_VIOLATION
    assert "is stale" in capsys.readouterr().err
    (tree / "metric_labels.json").write_text("{}\n", encoding="utf-8", newline="\n")
    assert _main(monkeypatch, "--check") == EXIT_OK


def test_check_is_1_when_the_file_is_missing(tree, monkeypatch):
    assert _main(monkeypatch, "--check") == EXIT_VIOLATION


def test_write_writes_the_reading(tree, monkeypatch):
    assert _main(monkeypatch) == EXIT_OK
    assert (tree / "metric_labels.json").read_text(encoding="utf-8") == "{}\n"


def test_a_write_that_cannot_land_is_rc_2_and_writes_nothing(tree, monkeypatch, capsys):
    """The target is a directory: write_repo_artifact refuses it, and the tool
    answers 2 naming the file, never a traceback or rc 0."""
    (tree / "metric_labels.json").mkdir()
    assert _main(monkeypatch) == EXIT_CALLER_ERROR
    assert "metric_labels.json" in capsys.readouterr().err
    assert (tree / "metric_labels.json").is_dir()


def test_a_reading_that_cannot_be_had_is_rc_2(tree, monkeypatch, capsys):
    def refuse(_root):
        raise gml._lib_parse_tree.ParseTreeError("da-guard was not found")
    monkeypatch.setattr(gml, "render", refuse)
    assert _main(monkeypatch, "--check") == EXIT_CALLER_ERROR
    assert "da-guard was not found" in capsys.readouterr().err
