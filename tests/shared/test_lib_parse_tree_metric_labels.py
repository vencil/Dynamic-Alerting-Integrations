"""_lib_parse_tree.metric_labels (#4387): what `da-guard metric-labels` is
asked, and how its answer is read. The reading itself is Go's
(pkg/metricdecl); here the binary's stdout is given, so an answer this tool
cannot read is refused whole, never partly used.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "tools"))

import _lib_parse_tree as lpt  # noqa: E402


@pytest.fixture
def answer(monkeypatch):
    """Make da-guard answer *out*; record the arguments it was asked with."""
    asked: list[list[str]] = []

    def give(out: bytes):
        def fake(args, binary, timeout, stdin=None, *, what=lpt.SUBCOMMAND, accept=frozenset({0})):
            asked.append(list(args))
            return out
        monkeypatch.setattr(lpt, "_run_stdout", fake)
        return asked
    return give


def test_an_answer_is_read_as_labels_or_none_and_its_type(answer):
    asked = answer(b'{"a": {"labels": ["tenant"], "type": "gauge"},'
                   b' "b": {"labels": [], "type": ""}, "c": {"labels": null, "type": "counter"}}\n')
    got = lpt.metric_labels("exposition", "/src", ["testutil", "cmd"])
    assert got == {"a": (("tenant",), "gauge"), "b": ((), ""), "c": (None, "counter")}
    assert asked == [[lpt.METRIC_LABELS, "--reader", "exposition", "--root", "/src",
                      "--skip", "testutil,cmd"]]


def test_no_skip_asks_without_the_flag(answer):
    asked = answer(b"{}")
    assert lpt.metric_labels("client-golang", "/src") == {}
    assert asked == [[lpt.METRIC_LABELS, "--reader", "client-golang", "--root", "/src"]]


def test_a_reader_da_guard_has_not_is_refused_before_it_runs(answer):
    asked = answer(b"{}")
    with pytest.raises(ValueError, match="reader must be one of"):
        lpt.metric_labels("python", "/src")
    assert asked == []


@pytest.mark.parametrize("out", [
    b"not json",
    b'["a"]',                                              # not an object
    b'{"a": {"labels": []}}',                              # no type
    b'{"a": {"labels": [], "type": "gauge", "x": 1}}',     # an unknown field
    b'{"a": {"labels": "tenant", "type": "gauge"}}',       # labels not a list
    b'{"a": {"labels": [1], "type": "gauge"}}',            # a label not a string
    b'{"a": {"labels": [], "type": null}}',                # type not a string
    b'{"a": ["tenant"]}',                                  # the family not an object
    b"\xff",                                               # not UTF-8
])
def test_an_answer_of_the_wrong_shape_is_refused_whole(answer, out):
    answer(out)
    with pytest.raises(lpt.ParseTreeError, match="wrote no answer this tool can read"):
        lpt.metric_labels("exposition", "/src")
