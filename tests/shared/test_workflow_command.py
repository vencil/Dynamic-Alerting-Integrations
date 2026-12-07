"""`_lib_compat.workflow_command` is the one way a tool prints a GitHub
Actions workflow command (#4626).

The runner reads a line on stdout or stderr as a command when, after leading
white space, it starts with ``::`` (actions/runner ``ActionCommand.TryParseV2``).
A message or property built from data — a changelog line, a probe log's
malformed record, a peer's answer — that carries a newline therefore forges a
second command unless it is escaped as the runner unescapes it.

Two layers:
  1. Behaviour: what `format_workflow_command` prints parses, under a port
     of the runner's parser, as exactly ONE command whose data and
     properties are the caller's, byte for byte, whatever they hold.
  2. Gate: no other Python source under scripts/ or components/ holds a
     command literal (AST string constants, docstrings excluded), so a new
     emitter cannot bypass the escaping. The scanner is fed a planted
     literal first, so a scanner that sees nothing fails here.
"""
from __future__ import annotations

import ast
import io
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "tools"))

import _lib_compat  # noqa: E402
from _lib_compat import format_workflow_command, workflow_command  # noqa: E402

# ── A port of the runner's parser (actions/runner src/Runner.Worker/ActionCommand.cs)

_DATA_UNESCAPE = (("%0D", "\r"), ("%0A", "\n"), ("%25", "%"))
_PROPERTY_UNESCAPE = (("%0D", "\r"), ("%0A", "\n"), ("%3A", ":"), ("%2C", ","), ("%25", "%"))


def _unescape(value: str, table) -> str:
    for escaped, token in table:
        value = value.replace(escaped, token)
    return value


def runner_commands(output: str, registered=frozenset({"error", "warning", "notice"})):
    """Every (command, properties, data) the runner would act on in ``output``.
    Lines split as .NET's StreamReader.ReadLine splits them (\\n, \\r, \\r\\n);
    leading white space trimmed as String.TrimStart trims it (str.isspace)."""
    found = []
    for line in re.split(r"\r\n|\r|\n", output):
        message = line.lstrip()
        if not message.startswith("::"):
            continue
        end = message.find("::", 2)
        if end < 0:
            continue
        info = message[2:end]
        name, _, props = info.partition(" ")
        if name not in registered:
            continue
        properties = {}
        for prop in filter(None, props.strip().split(",")):
            key, sep, value = prop.partition("=")
            if sep and key and value:
                properties[key] = _unescape(value, _PROPERTY_UNESCAPE)
        found.append((name, properties, _unescape(message[end + 2:], _DATA_UNESCAPE)))
    return found


HOSTILE = [
    "plain",
    "x\n::error::forged",
    "x\r::warning::forged",
    "x\r\n  ::notice::forged",
    "100% done, 50%0A not a newline",
    "a::b::c",
    "",
]


@pytest.mark.parametrize("message", HOSTILE)
@pytest.mark.parametrize("title", [None, "Race report", "a,b=c::d\n::error::e", "50%"])
def test_one_command_carrying_the_callers_text(message, title):
    line = format_workflow_command("warning", message, title=title)
    assert "\n" not in line and "\r" not in line
    expected_props = {} if title is None else {"title": title}
    assert runner_commands(line) == [("warning", expected_props, message)]


def test_the_runner_port_sees_a_forged_line():
    """The port has teeth: the unescaped shape it is fed above forges."""
    assert len(runner_commands("::warning::x\n::error::forged")) == 2
    assert runner_commands("  　::error::y") == [("error", {}, "y")]


def test_refuses_what_a_tool_may_not_send():
    for command in ("add-mask", "set-output", "stop-commands", "error x", ""):
        with pytest.raises(ValueError):
            format_workflow_command(command, "m")
    for name in ("ti tle", "a,b", "a=b", "a:b", ""):
        with pytest.raises(ValueError):
            format_workflow_command("error", "m", **{name: "v"})


def test_prints_to_the_stream_looked_up_at_call_time(monkeypatch):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    workflow_command("notice", "n")
    workflow_command("error", "e", file=err, title="t")
    assert out.getvalue() == "::notice::n\n"
    assert err.getvalue() == "::error title=t::e\n"


# ── Gate: no command literal outside _lib_compat

_COMMAND_LITERAL = re.compile(
    r"::(?:error|warning|notice|debug|group|endgroup|add-mask|stop-commands|"
    r"set-output|set-env|save-state|add-path|add-matcher|remove-matcher|echo)(?=[\s:])"
    r"|##\[(?:error|warning|notice|debug|group|endgroup|command|section)\]")

# path → why its literals are not this process's own output.
ALLOWED = {
    "scripts/tools/ops/init_project.py":
        "writes a customer's workflow YAML; its `::error::` lines are shell in "
        "that file, run by the customer's runner, not printed by this tool",
}


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list):
            for stmt in body:
                if (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                        and isinstance(stmt.value.value, str)):
                    ids.add(id(stmt.value))
    return ids


def command_literals(source: str) -> list[int]:
    """Line numbers of string constants (f-string parts included) holding a
    workflow command, docstrings and bare string statements excluded."""
    tree = ast.parse(source)
    skip = _docstring_ids(tree)
    return sorted(
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and id(node) not in skip and _COMMAND_LITERAL.search(node.value))


def _sources():
    for top in ("scripts", "components"):
        for path in sorted((REPO / top).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            parts = path.relative_to(REPO).parts
            if "tests" in parts or path.name.startswith("test_") or "node_modules" in parts:
                continue
            yield rel, path


def test_the_scanner_sees_a_planted_literal():
    planted = (
        '"""::error:: in a docstring is prose."""\n'
        'x = 1\n'
        'print(f"::error title=t::{x}")\n'
        'print("  ##[warning]legacy")\n'
        'y = "a :: b"\n'
    )
    assert command_literals(planted) == [3, 4]


def test_no_command_literal_outside_the_helper():
    offenders = []
    seen_allowed = set()
    for rel, path in _sources():
        lines = command_literals(path.read_text(encoding="utf-8"))
        if not lines:
            continue
        if rel in ALLOWED:
            seen_allowed.add(rel)
            continue
        offenders.append(f"{rel}:{','.join(map(str, lines))}")
    assert not offenders, (
        "a workflow-command literal outside _lib_compat.workflow_command — its "
        "data is not escaped, so a newline in it forges a command (#4626):\n  "
        + "\n  ".join(offenders))
    assert seen_allowed == set(ALLOWED), (
        f"stale ALLOWED entries (no literal there now): {set(ALLOWED) - seen_allowed}")


def test_the_helper_lives_where_every_tool_already_reaches():
    """_lib_compat is chain-imported by every carrier lib
    (tests/shared/test_console_encoding_resilience.py), and the recipe-preview
    image copies it, so no layout lacks the helper."""
    assert _lib_compat.WORKFLOW_COMMANDS == {"error", "warning", "notice"}
