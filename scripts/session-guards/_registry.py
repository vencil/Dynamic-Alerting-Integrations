"""The single list of session guards: which actions each handles, in run order.

Pure data, vendor-neutral, no side effects on import — so the liveness gate
(`scripts/tools/lint/check_session_guard_liveness.py`) can import it to derive
the `.claude/settings.json` wiring it requires, and `run-hooks.sh` can read the
guard names out of it for its no-interpreter message without running Python.
`dispatch.py` runs exactly these. A test holds
`docs/internal/hook-vs-skill-coverage.md` §2 to this list.

⛔ Keep each entry on one line in the `Guard("<script>", …)` shape:
run-hooks.sh reads the names with a bash regex.
"""
# No `from __future__ import annotations`: see _guardlib.py.

import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402


@dataclasses.dataclass(frozen=True)
class Guard:
    script: str                 # file in this directory exposing handle(call)
    actions: tuple[str, ...]    # vendor-neutral actions it handles


#: Order is run order: session-init first (its chores precede anything else
#: in a session), the blocking guard before the ones that only add context.
GUARDS: tuple[Guard, ...] = (
    Guard("session-init.py", (gl.ACTION_COMMAND, gl.ACTION_WRITE, gl.ACTION_EDIT)),
    Guard("preflight_bash.py", (gl.ACTION_COMMAND, gl.ACTION_WRITE)),
    Guard("skill_usage.py", (gl.ACTION_SKILL,)),
    Guard("paths_map.py", (gl.ACTION_COMMAND, gl.ACTION_WRITE, gl.ACTION_EDIT)),
    Guard("stop_evidence.py", (gl.ACTION_STOP,)),
)
