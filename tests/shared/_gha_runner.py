"""A port of the GitHub Actions runner's workflow-command parser, for tests
that ask "would the runner act on this output?" (#4626).

Source: actions/runner src/Runner.Worker/ActionCommand.cs (TryParseV2, the
unescape tables) and ActionCommandManager (stdout and stderr both parsed).
"""
from __future__ import annotations

import re

_DATA_UNESCAPE = (("%0D", "\r"), ("%0A", "\n"), ("%25", "%"))
_PROPERTY_UNESCAPE = (("%0D", "\r"), ("%0A", "\n"), ("%3A", ":"), ("%2C", ","), ("%25", "%"))


def _unescape(value: str, table) -> str:
    for escaped, token in table:
        value = value.replace(escaped, token)
    return value


#: Every command the runner registers (ActionCommandManager): any of them in a
#: tool's output is a forged one unless the tool sent it.
RUNNER_COMMANDS = frozenset({
    "error", "warning", "notice", "debug", "group", "endgroup", "add-mask", "echo",
    "stop-commands", "set-output", "set-env", "save-state", "add-path",
    "add-matcher", "remove-matcher"})


def runner_commands(output: str, registered=RUNNER_COMMANDS):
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


def legacy_commands(output: str) -> list[str]:
    """Lines the runner's legacy parser (``##[`` anywhere in a line) would read."""
    return [line for line in re.split(r"\r\n|\r|\n", output) if "##[" in line]

