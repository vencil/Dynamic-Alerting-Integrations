"""`ConfdReader.tree` takes its verdicts on a document once (da-tools
refactor W4), not on every accessor.

Every accessor of a CLI run's index (`read`, `node`, `entry`, `not_read`,
`carrier`, …) goes through `tree`, which re-ran the root's listing verdict
(`_judge_root`, a scan of every entry), the refusal (`refused_entries`, a
second scan) and a `realpath` of the root each time: O(entries) per
accessor, O(N²) for a tool that reads each of N files. A verdict that
passed passes again on the same document, so each is now taken once per
document — and again when what it depends on changes: another document,
`declared` set afterwards (`declared_trees`), a `forget` of the root (the
long-running recipe preview), or the reader leaving `judging()`.

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import os

import pytest

import _lib_input  # noqa: E402
import _lib_parse_cache as pc  # noqa: E402
import _lib_parse_tree as pt  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_guard_env")

_FILES = 12


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "_defaults.yaml").write_text("defaults:\n  cpu: 50\n", encoding="utf-8")
    for i in range(_FILES):
        (tmp_path / f"t{i}.yaml").write_text(f"tenants:\n  t{i}:\n    cpu: {i}\n",
                                             encoding="utf-8")
    return tmp_path


@pytest.fixture
def counted(monkeypatch):
    """How often the refusal and the root's listing verdict run."""
    runs = {"refusal": 0, "root": 0}
    real_refuse, real_listed = pt.refuse_unservable, _lib_input.require_listed

    def refuse(*a, **k):
        runs["refusal"] += 1
        return real_refuse(*a, **k)

    def listed(*a, **k):
        runs["root"] += 1
        return real_listed(*a, **k)
    monkeypatch.setattr(pt, "refuse_unservable", refuse)
    monkeypatch.setattr(_lib_input, "require_listed", listed)
    return runs


def _read_everything(reader, root, times=3):
    for _ in range(times):
        for i in range(_FILES):
            assert reader.read(root / f"t{i}.yaml") == {"tenants": {f"t{i}": {"cpu": i}}}
            reader.entry(root / f"t{i}.yaml")


def test_the_verdicts_are_taken_once_per_document(tree, counted):
    reader = pc.ConfdReader(tree)
    reader.declared = ("--config-dir", "en")
    _read_everything(reader, tree)
    # 3 × 12 reads and 3 × 12 entries: one refusal, one root verdict.
    assert counted == {"refusal": 1, "root": 1}
    assert os.path.realpath(tree) in pc._SERVABLE


def test_another_document_is_judged_again(tree, counted):
    reader = pc.ConfdReader(tree)
    reader.read(tree / "t0.yaml")
    reader._tree = pt.load(tree)
    reader.read(tree / "t0.yaml")
    assert counted["refusal"] == 2


def test_declared_set_afterwards_is_judged(tree, counted):
    reader = pc.ConfdReader(tree)
    reader.read(tree / "t0.yaml")
    assert counted["root"] == 0          # not a declared input: nothing to judge
    reader.declared = ("--config-dir", "en")
    reader.read(tree / "t0.yaml")
    reader.read(tree / "t1.yaml")
    assert counted["root"] == 1


def test_a_forgotten_root_is_indexed_again_on_the_next_read(tree, counted):
    reader = pc.ConfdReader(tree)
    reader.read(tree / "t0.yaml")
    pc.forget(tree)
    assert os.path.realpath(tree) not in pc._SERVABLE
    reader.read(tree / "t0.yaml")
    assert os.path.realpath(tree) in pc._SERVABLE
    assert counted["refusal"] == 2
    pc.forget(tree)


def test_a_reader_leaving_judging_takes_the_refusal_then(tree, counted):
    reader = pc.ConfdReader(tree)
    with pc.judging():
        reader.read(tree / "t0.yaml")
    assert counted["refusal"] == 0
    _read_everything(reader, tree, times=1)
    assert counted["refusal"] == 1


def test_a_refused_tree_is_refused_on_every_read(tree, counted):
    (tree / "broken.yaml").write_text("tenants: [\n", encoding="utf-8")
    reader = pc.ConfdReader(tree)
    for _ in range(2):
        with pytest.raises(SystemExit):
            reader.read(tree / "t0.yaml")
    assert counted["refusal"] == 2
