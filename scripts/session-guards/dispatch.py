#!/usr/bin/env python3
"""The one hook entry: run every session guard a call concerns, in one process.

`.claude/settings.json` wires exactly two commands, both through the launcher:

    bash "$CLAUDE_PROJECT_DIR/scripts/session-guards/run-hooks.sh" dispatch.py PreToolUse
    bash "$CLAUDE_PROJECT_DIR/scripts/session-guards/run-hooks.sh" dispatch.py Stop

One interpreter start and one probe per tool call, instead of one per guard.
Which guards run, for which actions and in what order, is `_registry.GUARDS`;
the liveness gate derives the required `.claude/settings.json` wiring from it
(through `_claude_code.ACTION_TOOLS`).

Merging: every guard the call concerns runs, in order; any block blocks (all
block reasons are reported), and the contexts of the others travel with it.
A guard that crashes is reported on stderr and skipped — never block on a hook
bug — and the guards after it still run.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402  (#3598: the one reader of the payload)
import _lib_exitcodes  # noqa: E402  (#3579: the run() exit, under the hook protocol)
_lib_exitcodes.use_hook_protocol()  # a crash or a failed write never blocks (exit 1)
import _claude_code  # noqa: E402
from _registry import GUARDS, Guard  # noqa: E402

TAG = "dispatch"
_DIR = Path(__file__).resolve().parent


_LOADED: dict[str, ModuleType] = {}


def load(script: str) -> ModuleType:
    """Import a guard by file name (session-init.py is not a module name)."""
    mod = _LOADED.get(script)
    if mod is None:
        name = "_guard_" + Path(script).stem.replace("-", "_")
        spec = importlib.util.spec_from_file_location(name, _DIR / script)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod  # what a dataclass in the guard would look up
        spec.loader.exec_module(mod)
        _LOADED[script] = mod
    return mod


def guards_for(action: str) -> list[Guard]:
    return [g for g in GUARDS if action in g.actions]


def run_guards(call: gl.Call) -> list[gl.Outcome]:
    """Every concerned guard's outcome, in registry order; a crash is skipped."""
    outcomes: list[gl.Outcome] = []
    for guard in guards_for(call.action):
        try:
            outcomes.append(load(guard.script).handle(call))
        except Exception as exc:  # noqa: BLE001 — never block on a hook bug
            print(f"[{TAG}] warning: {guard.script} crashed ({type(exc).__name__}: {exc}); "
                  f"skipped", file=sys.stderr)
    return outcomes


def main(argv: list[str] | None = None) -> int:
    gl.try_utf8_stdout()
    args = sys.argv[1:] if argv is None else argv
    event = args[0] if args else _claude_code.EVENT_PRE_TOOL_USE
    payload = gl.read_payload(lambda why: print(f"[{TAG}] warning: {why}; allowing",
                                                file=sys.stderr))
    if payload is None:
        return 0
    try:
        call = _claude_code.to_call(payload, event)
        if call is None:
            return 0
        return _claude_code.emit(_claude_code.render(event, run_guards(call)))
    except Exception as exc:  # noqa: BLE001 — never block on a hook bug
        print(f"[{TAG}] warning: hook crashed ({exc}); allowing", file=sys.stderr)
        return 0


if __name__ == "__main__":
    _lib_exitcodes.run(main)
