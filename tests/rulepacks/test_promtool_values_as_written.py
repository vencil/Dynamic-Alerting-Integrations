"""Every promtool test file's `values` reads as the text written, in Python too (#4554).

promtool reads an input series' `values` into a Go string: `0x30` is "0x30",
the series 0 held for 31 samples. PyYAML's SafeLoader resolves YAML 1.1
implicit types first: `0x30` is the int 48, `010` is 8, `1:30` is 90, `5` is
5. The Python tests that read these files with `yaml.safe_load` and replay or
expand them (test_cluster_metamorphic's `_replay`, test_armed_key_binding,
test_vm_backend_parity, …) then run on another input than promtool did: the
original test stays green while the replay judges a different series. #4488's
`generator-absent-running-but-not-scraped-fires` failed in the replay with
`up` read as 48.

Held on the data, not the readers: a `values` scalar that YAML resolves to
anything but a string is red here, so every reader — today's and the next
one, whatever loader it uses — reads what promtool reads. Write the series
in promtool's expanding notation (`0+0x30`) or quote it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from _tree import repo_files  # noqa: E402

_STR = "tag:yaml.org,2002:str"


def _promtool_test_files() -> "list[Path]":
    return [p for p in repo_files(".yaml", ".yml")
            if "input_series:" in p.read_text(encoding="utf-8")]


def mistyped_values(text: str) -> "list[str]":
    """The `values` scalars of *text*'s input series that YAML resolves to a
    non-string (line: written text → resolved tag)."""
    out = []
    for doc in yaml.compose_all(text, Loader=yaml.SafeLoader):

        def walk(node):
            if isinstance(node, yaml.MappingNode):
                for key, value in node.value:
                    if (isinstance(key, yaml.ScalarNode) and key.value == "values"
                            and isinstance(value, yaml.ScalarNode) and value.tag != _STR):
                        out.append(f"line {value.start_mark.line + 1}: values: {value.value} "
                                   f"→ {value.tag.rsplit(':', 1)[-1]}")
                    walk(value)
            elif isinstance(node, yaml.SequenceNode):
                for item in node.value:
                    walk(item)

        if doc is not None:
            walk(doc)
    return out


def test_every_promtool_values_scalar_is_a_string():
    files = _promtool_test_files()
    # tests/rulepacks holds over a hundred; a discovery that finds none is broken
    assert sum(p.parent == ROOT / "tests" / "rulepacks" for p in files) > 100, len(files)
    bad = {p.relative_to(ROOT).as_posix(): m for p in files
           if (m := mistyped_values(p.read_text(encoding="utf-8")))}
    assert bad == {}, (
        "promtool reads `values` as the text written, PyYAML's safe_load as a YAML 1.1 "
        "scalar — write `0+0x30` (or quote it), not `0x30`:", bad)


@pytest.mark.parametrize("written,read,tag", [
    ("0x30", 48, "int"),
    ("010", 8, "int"),
    ("1:30", 90, "int"),
    ("5", 5, "int"),
    ("~", None, "null"),
])
def test_the_scalars_safe_load_misreads_are_red(written, read, tag):
    text = (
        "rule_files: [x.yaml]\n"
        "tests:\n"
        "  - input_series:\n"
        "      - series: up\n"
        f"        values: {written}\n")
    # the defect: the reading the Python replays used
    assert yaml.safe_load(text)["tests"][0]["input_series"][0]["values"] == read
    assert mistyped_values(text) == [f"line 5: values: {written} → {tag}"]


@pytest.mark.parametrize("written", ["0+0x30", "'0x30'", "0x9 1 2", "1 _ stale", "''"])
def test_strings_pass(written):
    text = f"tests:\n  - input_series:\n      - series: up\n        values: {written}\n"
    assert mistyped_values(text) == []
