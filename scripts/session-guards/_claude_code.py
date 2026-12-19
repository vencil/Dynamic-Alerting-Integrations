"""Claude Code adapter: its hook payload in, its hook output out.

The only module in this directory that knows Claude Code's field names
(`tool_name`, `tool_input.command`, `last_assistant_message`, …) and its output
contract. Guards see a vendor-neutral `_guardlib.Call` and answer with an
`_guardlib.Outcome`; another agent's hooks reuse the guards by writing an
adapter like this one.

Output contract (measured in this repo since #824 / #1737):
  * a block   → exit 2, reasons on stderr (the model reads stderr only then);
  * a context → exit 0, ``hookSpecificOutput.additionalContext`` on stdout for
    PreToolUse; a Stop hook has no such field, so there it goes out as a
    ``systemMessage``;
  * nothing   → exit 0, no output.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402

EVENT_PRE_TOOL_USE = "PreToolUse"
EVENT_STOP = "Stop"

#: Claude Code tool name(s) for each action. The `.claude/settings.json`
#: matcher must cover every tool a registered guard's actions map to; the
#: liveness gate derives that from here.
ACTION_TOOLS: dict[str, tuple[str, ...]] = {
    gl.ACTION_COMMAND: ("Bash",),
    gl.ACTION_WRITE: ("Write",),
    gl.ACTION_EDIT: ("Edit", "MultiEdit"),
    gl.ACTION_SKILL: ("Skill",),
}
_TOOL_ACTION = {tool: action for action, tools in ACTION_TOOLS.items() for tool in tools}


def to_call(payload: dict, event: str = EVENT_PRE_TOOL_USE) -> gl.Call | None:
    """The vendor-neutral call for a payload; None for a tool no guard knows."""
    common = {
        "session_id": str(payload.get("session_id") or ""),
        "prompt_id": str(payload.get("prompt_id") or ""),
        "cwd": payload.get("cwd") if isinstance(payload.get("cwd"), str) and payload.get("cwd") else None,
        "scratch_dir": payload.get("scratchpad_dir") if isinstance(payload.get("scratchpad_dir"), str) else "",
        "project_dir": os.environ.get("CLAUDE_PROJECT_DIR") or "",
    }
    if event == EVENT_STOP:
        message = payload.get("last_assistant_message")
        transcript = payload.get("transcript_path")
        return gl.Call(action=gl.ACTION_STOP,
                       message=message if isinstance(message, str) else "",
                       transcript=transcript if isinstance(transcript, str) else "",
                       stop_retry=bool(payload.get("stop_hook_active")), **common)
    action = _TOOL_ACTION.get(str(payload.get("tool_name") or ""))
    if action is None:
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}

    def text(key: str) -> str:
        value = tool_input.get(key)
        return value if isinstance(value, str) else ""

    return gl.Call(action=action, command=text("command"), path=text("file_path"),
                   skill=text("skill"), **common)


def render(event: str, outcomes: Iterable[gl.Outcome]) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) for the merged outcomes of every guard.

    Any block blocks; its reasons come first on stderr, followed by the
    contexts other guards produced for the same call, so nothing they meant
    the model to read is lost to the block.
    """
    blocks: list[str] = []
    contexts: list[str] = []
    for o in outcomes:
        if o.block:
            blocks.append(o.block)
        if o.context:
            contexts.append(o.context)
    if blocks:
        return 2, "", "\n\n".join(blocks + contexts) + "\n"
    if not contexts:
        return 0, "", ""
    return 0, context_json(event, "\n".join(contexts)) + "\n", ""


def context_json(event: str, text: str) -> str:
    """Non-blocking text for the model, in the shape *event* accepts."""
    if event == EVENT_STOP:
        return json.dumps({"systemMessage": text}, ensure_ascii=False)
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}},
                      ensure_ascii=False)


def emit(rc_out_err: tuple[int, str, str]) -> int:
    rc, out, err = rc_out_err
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return rc


def run_single(handle: "Callable[[gl.Call], gl.Outcome]", tag: str,
               event: str = EVENT_PRE_TOOL_USE) -> int:
    """One guard's hook path on stdin (manual runs and tests; the wired entry
    is dispatch.py). An unreadable payload is warned about and allowed."""
    payload = gl.read_payload(lambda why: print(f"[{tag}] warning: {why}; allowing",
                                                file=sys.stderr))
    if payload is None:
        return 0
    try:
        call = to_call(payload, event)
        if call is None:
            return 0
        return emit(render(event, [handle(call)]))
    except Exception as exc:  # noqa: BLE001 — never block on a hook bug
        print(f"[{tag}] warning: hook crashed ({exc}); allowing", file=sys.stderr)
        return 0
