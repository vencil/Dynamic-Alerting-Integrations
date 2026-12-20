"""A workflow `run:` written as a YAML plain scalar carries no comment (#5052).

In a plain scalar, a space followed by `#` starts a YAML comment: the string
ends there and the rest of the line is dropped without a word. #5059 shipped

    run: echo "... since #5052; ..."

and bash received `echo "... since`, an unclosed quote: exit 2. actionlint
does not catch it (its shellcheck integration is off, see
.pre-commit-config.yaml), and the YAML parses fine.

The rule: when a `run:` value is a plain scalar, nothing may follow it on its
last line. A `#` that is meant for bash belongs in a `|` block or a quoted
scalar; a comment meant for YAML goes on the line above.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def plain_run_tails(text: str) -> list[tuple[int, str]]:
    """(line, dropped tail) for every plain-scalar `run:` followed by text."""
    lines = text.splitlines()
    found: list[tuple[int, str]] = []

    def walk(node: yaml.Node) -> None:
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                if (isinstance(key, yaml.ScalarNode) and key.value == "run"
                        and isinstance(value, yaml.ScalarNode)
                        and value.style is None):
                    end = value.end_mark
                    tail = lines[end.line][end.column:].strip() if end.line < len(lines) else ""
                    if tail:
                        found.append((end.line + 1, tail))
                walk(value)
        elif isinstance(node, yaml.SequenceNode):
            for child in node.value:
                walk(child)

    root = yaml.compose(text)
    if root is not None:
        walk(root)
    return found


@pytest.mark.parametrize("text, rejected", [
    ('steps:\n  - run: echo "a since #5052; b"\n', True),
    ("steps:\n  - run: make test  # why\n", True),
    ('steps:\n  - run: |\n      echo "a since #5052; b"\n', False),
    ("steps:\n  - run: 'echo a #b'\n", False),
    ('steps:\n  - run: echo "a#b"\n', False),
    ("steps:\n  # why\n  - run: make test\n", False),
])
def test_rule_controls(text: str, rejected: bool) -> None:
    assert bool(plain_run_tails(text)) is rejected


def test_workflows_found() -> None:
    assert WORKFLOWS, "no workflow files: the rule below would pass vacuously"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_plain_run_with_trailing_text(path: Path) -> None:
    problems = plain_run_tails(path.read_text(encoding="utf-8"))
    assert not problems, (
        f"{path.name}: a plain-scalar `run:` drops the rest of its line "
        "(` #` starts a YAML comment). Use `run: |` or quote it: "
        + "; ".join(f"line {n}: {t!r}" for n, t in problems))
