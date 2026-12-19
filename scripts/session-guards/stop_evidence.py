#!/usr/bin/env python3
"""Session guard (action `stop`): a claim needs an evidence block, and the
evidence must have run.

Rule (AGENTS.md #7 / CLAUDE.md 不可協商 #5, agent 指引改善計畫 PR-C, #1737)
------------------------------------------------------------------------
A sentence that claims an outcome (通過／乾淨／修好／綠／passed／fixed) is paired
with an evidence block — a fenced block whose first non-blank line starts with
``$ `` — or sits on a line that starts with ``[未驗]``. The shape half is the
same ruler PR-C landed (`agent_output_metrics.has_evidence_fence`); this hook
adds the only *source* check that can be done mechanically: every ``$ <command>``
line in ANY fence (`agent_output_metrics.fence_commands`) must equal a command
— or one `&&`/`||`/`;`/`|` segment of a command — this turn actually ran through
the Bash / PowerShell tool, as recorded in the session transcript. Commands a
subagent ran are not this turn's (CLAUDE.md #5: agent 回報成功不算). Known
boundary: the transcript records tool *calls*, not exit codes, so the `B` of a
`A && B` that never executed still counts as run.

How "this turn" is found
------------------------
The Stop payload carries `prompt_id`; the prompt record (a human message or a
background-task notification — the harness gives each its own promptId)
carries the same `promptId`. The turn is that record up to the next prompt
record with another id, and the commands are the `tool_use` blocks of the
assistant records in between — written when the tool is called, so a
transcript that still lags by the last tool_result names every command.
Without a `prompt_id` the hook falls back to "after the last prompt record".

Blocking: exit 2 with the reason on stderr, **at most once per prompt**
(`stop_hook_active` in the payload, plus a marker keyed by prompt_id for
harness versions that omit that field). The second Stop always passes, so a
false positive costs one extra turn and can never loop.

Unmeasurable ≠ clean: when the transcript cannot be read, or holds no record
for this prompt yet (it is written asynchronously), the source check is
skipped and says so on stderr. The shape check still runs.

The transcript is read only when it can change the verdict: a message that
cites no `$ ` command needs none of it (the shape check reads the message
alone), and most stops cite none. No ledger is kept: the one-time live-fire
check it existed for is done, and nothing read it after.

Manual use
----------
    printf '%s' "$MSG" | bash scripts/session-guards/run-hooks.sh stop_evidence.py --message-stdin
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402
import _lib_exitcodes  # noqa: E402  (#3579: the run() exit, under the hook protocol)
_lib_exitcodes.use_hook_protocol()  # a crash or a failed write never blocks (exit 1)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "dx"))  # agent_output_metrics

TAG = "stop-evidence"
UNVERIFIED_MARK = "[未驗]"
COMMAND_TOOLS = ("Bash", "PowerShell")

# The claim words are the owner's list (#1737 line, PR-D). `綠` on its own is
# broad by design: the cost of a false positive is bounded to one re-issue per
# prompt (see module docstring), the cost of a missed claim is not.
CLAIM_RE = re.compile(r"通過|乾淨|修好|綠|\bpassed\b|\bfixed\b", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"[。！？\n]|(?<=[.!?])\s")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")


# ---------------------------------------------------------------------------
# Message analysis (pure)
# ---------------------------------------------------------------------------

def _aom():
    """The PR-C ruler, imported lazily so a missing module is an instrument
    failure reported by the caller, not an import-time crash."""
    import agent_output_metrics  # noqa: WPS433
    return agent_output_metrics


def prose_only(body: str) -> str:
    """The message with fenced blocks removed (fence rules from the ruler)."""
    aom = _aom()
    fence = None
    out: list[str] = []
    for line in body.split("\n"):
        m = aom._FENCE_RE.match(line)
        if m:
            fence, toggled = aom.fence_step(fence, m.group(1), m.group(2))
            if toggled:
                continue
        if fence is None:
            out.append(line)
    return "\n".join(out)


_LINE_LEAD_RE = re.compile(r"^[\s>*+\-]*(?:\d+[.)]\s*)?")


def claim_sentences(body: str) -> list[str]:
    """Sentences outside fences that contain a claim word, minus `[未驗]` lines.

    The exemption unit is the LINE, and the mark must LEAD it — exactly the
    shape the rule text prescribes (`[未驗] <宣稱>`, one line each). A mark
    tacked onto the end of a comma-chained line of claims exempts nothing.
    """
    prose = _INLINE_CODE_RE.sub("", prose_only(body))
    found: list[str] = []
    for line in prose.split("\n"):
        if _LINE_LEAD_RE.sub("", line, count=1).startswith(UNVERIFIED_MARK):
            continue
        for sent in _SENTENCE_SPLIT_RE.split(line):
            s = sent.strip()
            if s and CLAIM_RE.search(s):
                found.append(s)
    return found


def normalize_command(cmd: str) -> str:
    return " ".join(cmd.strip().rstrip("\\").split())


_SEGMENT_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


def command_segments(cmd: str) -> set[str]:
    """The whole command plus each `&&` / `||` / `;` / `|` separated segment,
    whitespace-normalised. A citation must EQUAL one of these: quoting the
    interesting half of `cd x && pytest -q t.py` is honest, quoting `$ pytest`
    or `$ pytest tests/` when only one file ran is not (substring matching
    let exactly that over-claim through)."""
    whole = normalize_command(cmd)
    segs = {whole}
    for part in _SEGMENT_SPLIT_RE.split(whole):
        part = part.strip()
        if part:
            segs.add(part)
    return segs


def missing_commands(cited: list[str], executed: list[str]) -> list[str]:
    """Cited commands that equal no executed command nor one of its segments."""
    ran: set[str] = set()
    for e in executed:
        ran |= command_segments(e)
    out: list[str] = []
    for c in cited:
        nc = normalize_command(c)
        if nc and nc not in ran:
            out.append(nc)
    return out


def verdict(message: str, executed: list[str] | None) -> tuple[bool, list[str]]:
    """(ok, reasons). `executed=None` means the transcript was unmeasurable.

    Shape: a claim clause needs an evidence fence (`has_evidence_fence`).
    Source: every `$ ` command line in ANY fence (`fence_commands`) must have
    run — checked whether or not the message makes a claim, since a fabricated
    `$ cmd` is a false claim whatever the prose says.
    """
    aom = _aom()
    claims = claim_sentences(message)
    cited = aom.fence_commands(message)
    reasons: list[str] = []
    if claims and not aom.has_evidence_fence(message):
        shown = "；".join(c[:60] for c in claims[:3])
        reasons.append(
            f"宣稱句沒有證據區塊：{shown}。每句「通過／修好／乾淨／綠」要配一個 fenced "
            f"block（第一行 `$ 指令`＋輸出節錄 ≤ 8 行）；沒跑的改寫成一行 `{UNVERIFIED_MARK}`。")
    if cited and executed is not None:
        missing = missing_commands(cited, executed)
        if missing:
            shown = "；".join(f"`$ {m[:80]}`" for m in missing[:3])
            reasons.append(
                f"證據區塊引用的指令在本回合沒有跑過：{shown}。只准逐字引用這一回合自己透過 "
                f"Bash／PowerShell 執行的指令（整條或 `&&`／`;`／`|` 切出的一段；子代理跑的不算；"
                f"輸出節錄裡以 `$ ` 開頭的行請刪掉或去掉 `$ `），或整行改成 `{UNVERIFIED_MARK} <宣稱>`。")
    return (not reasons), reasons


# ---------------------------------------------------------------------------
# Transcript (I/O)
# ---------------------------------------------------------------------------

def _iter_records(path: Path):
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                yield rec


def _is_prompt_record(rec: dict) -> bool:
    """A user record that opens a turn: prose content, not a tool_result.

    A background-task notification opens a turn too (the harness gives it its
    own promptId) — excluding it made a third of real turns unmeasurable and
    silently skipped the source check on them.
    """
    if rec.get("type") != "user" or rec.get("isMeta"):
        return False
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list) and content:
        return all(isinstance(b, dict) and b.get("type") == "text" for b in content)
    return False


def _commands_in(rec: dict) -> list[str]:
    out: list[str] = []
    content = (rec.get("message") or {}).get("content")
    if not isinstance(content, list):
        return out
    for b in content:
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in COMMAND_TOOLS:
            cmd = (b.get("input") or {}).get("command")
            if isinstance(cmd, str) and cmd.strip():
                out.append(cmd)
    return out


def _texts_in(rec: dict) -> list[str]:
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [b["text"] for b in content
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]


def executed_commands(transcript_path: str | None, prompt_id: str | None) -> list[str] | None:
    """Commands this turn ran, or None when that cannot be measured."""
    if not transcript_path:
        return None
    path = Path(transcript_path)
    try:
        if not path.is_file():
            return None
        recs = list(_iter_records(path))
    except OSError:
        return None
    # The turn starts at the human prompt record carrying this promptId and
    # runs to the next human prompt with a different one. Commands are read
    # from the assistant `tool_use` records in between — those are written
    # when the tool is CALLED, so a transcript that lags by the last
    # tool_result still names every command (reading commands back through
    # tool_result.sourceToolAssistantUUID would turn that lag into a false
    # "never ran"). Only a missing prompt record means "not written yet".
    start = None
    if prompt_id:
        for i, rec in enumerate(recs):
            if _is_prompt_record(rec) and rec.get("promptId") == prompt_id:
                start = i
                break
        if start is None:
            return None  # nothing of this prompt written yet
    else:
        for i, rec in enumerate(recs):
            if _is_prompt_record(rec):
                start = i
        if start is None:
            return None
    cmds: list[str] = []
    for rec in recs[start + 1:]:
        if _is_prompt_record(rec) and (not prompt_id or rec.get("promptId") not in (None, prompt_id)):
            break
        if rec.get("type") == "assistant":
            cmds.extend(_commands_in(rec))
    return cmds


def last_assistant_text(transcript_path: str | None) -> str:
    """Fallback for harness versions without `last_assistant_message`."""
    if not transcript_path:
        return ""
    try:
        recs = list(_iter_records(Path(transcript_path)))
    except OSError:
        return ""
    texts: list[str] = []
    for rec in reversed(recs):
        if rec.get("type") == "assistant":
            t = _texts_in(rec)
            if t:
                texts = t
                break
    return "\n".join(texts)


# ---------------------------------------------------------------------------
# Hook
# ---------------------------------------------------------------------------

def marker_path(call: gl.Call) -> Path:
    pid = re.sub(r"[^A-Za-z0-9-]", "_", call.prompt_id or "noprompt")[:64]
    return call.state_dir() / f"vibe-stop-evidence.{gl.sid_digest(call.session_id or 'nosession')}.{pid}"


def handle(call: gl.Call) -> gl.Outcome:
    if call.action != gl.ACTION_STOP or call.stop_retry:
        return gl.ALLOW
    marker = marker_path(call)
    if marker.exists():
        return gl.ALLOW  # already blocked once for this prompt

    message = call.message
    if not message.strip():
        message = last_assistant_text(call.transcript)
    if not message.strip():
        return gl.ALLOW

    executed: list[str] | None = None
    if _aom().fence_commands(message):
        try:
            executed = executed_commands(call.transcript, call.prompt_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[{TAG}] warning: transcript unreadable ({exc}); source check skipped",
                  file=sys.stderr)
        if executed is None:
            print(f"[{TAG}] note: transcript has no record of this prompt yet; "
                  f"source check skipped (shape check still applies)", file=sys.stderr)

    ok, reasons = verdict(message, executed)
    if ok:
        return gl.ALLOW
    try:
        marker.write_text(gl.utc_now_iso(), encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"[{TAG}] warning: could not write marker {marker}: {exc}", file=sys.stderr)
    lines = [f"[{TAG}] BLOCKED (一次)："]
    lines += [f"  - {r}" for r in reasons]
    lines.append("  規則：AGENTS.md #7 / CLAUDE.md 不可協商 #5；重送這則訊息時補上證據區塊或 `[未驗]`。")
    return gl.Outcome(block="\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    gl.try_utf8_stdout()
    parser = argparse.ArgumentParser(description="Stop-hook evidence check.")
    parser.add_argument("--message-stdin", action="store_true",
                        help="read a message (not a payload) from stdin; print the verdict; "
                             "rc 2 when it would block")
    parser.add_argument("--transcript", default=None, help="with --message-stdin: transcript to check against")
    parser.add_argument("--prompt-id", default=None, help="with --message-stdin: prompt id in that transcript")
    args = parser.parse_args(argv)

    if args.message_stdin:
        try:
            message = gl.read_stdin_text()  # UTF-8 whatever the locale (#3598)
        except UnicodeDecodeError as exc:
            raise _lib_exitcodes.CallerError(
                f"--message-stdin: stdin is not UTF-8 ({exc})", reason="stdin_not_utf8") from None
        if message is None or not message.strip():
            # No message was read (no stdin, a terminal, `<&-`, an empty pipe):
            # there is nothing to judge, so never "ok" for it.
            raise _lib_exitcodes.CallerError(
                "--message-stdin: no message on stdin (empty, closed or a terminal); "
                "pipe the message in", reason="stdin_absent")
        executed = executed_commands(args.transcript, args.prompt_id) if args.transcript else None
        ok, reasons = verdict(message, executed)
        print(json.dumps({"ok": ok, "reasons": reasons,
                          "executed": None if executed is None else len(executed)},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 2

    import _claude_code
    return _claude_code.run_single(handle, TAG, _claude_code.EVENT_STOP)


if __name__ == "__main__":
    _lib_exitcodes.run(main)
