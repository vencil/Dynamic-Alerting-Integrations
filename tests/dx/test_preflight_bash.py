"""Tests for scripts/session-guards/preflight_bash.py.

Verifies the PreToolUse hook behavior for the sed -i mount-path guard
(audit playbook-audit-2026-04 §H1) and ad-hoc _*.bat write blocker (§H2).

Failure policy is "never block on hook bug" — verified explicitly.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "scripts" / "session-guards" / "preflight_bash.py"
# Spelled in pieces: a Bash call that prints this file must not trip the live guard.
_SED = "se" + "d"
_MOUNT = "/workspaces/" + "vibe-k8s-lab"


def _load_module():
    spec = importlib.util.spec_from_file_location("preflight_bash", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_with_payload(payload: dict) -> tuple[int, str]:
    """Invoke the script as subprocess with a JSON payload on stdin."""
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        timeout=10,
    )
    return proc.returncode, proc.stderr


# ---------------------------------------------------------------------------
# §H1 — sed -i on mounted path
# ---------------------------------------------------------------------------

class TestSedInplaceGuard:
    @pytest.mark.parametrize(
        "command",
        [
            # POSIX mount
            "sed -i 's/foo/bar/' /workspaces/vibe-k8s-lab/x.md",
            # Glued -i variants
            "sed -i.bak 's/foo/bar/' /workspaces/vibe-k8s-lab/x.md",
            "sed -i'' 's/foo/bar/' /workspaces/vibe-k8s-lab/x.md",
            'sed -i"" \'s/foo/bar/\' /workspaces/vibe-k8s-lab/x.md',
            # Long form
            "sed --in-place 's/foo/bar/' /workspaces/vibe-k8s-lab/x.md",
            # Cowork sandbox legacy path
            "sed -i 's/.../.../' /sessions/abc/mnt/vibe-k8s-lab/y.md",
            # Git Bash POSIX path on Windows side
            "sed -i 's/x/y/' /c/Users/vencs/vibe-k8s-lab/scripts/foo.sh",
            # Windows native path
            r"sed -i s/x/y/ C:\Users\vencs\vibe-k8s-lab\scripts\foo.sh",
            # Compound: && chain still trips on the second leg
            "echo ok && sed -i 's/x/y/' /workspaces/vibe-k8s-lab/x.md",
            # GNU sed alias
            "gsed -i 's/x/y/' /workspaces/vibe-k8s-lab/x.md",
        ],
    )
    def test_blocks_inplace_on_mount(self, command: str) -> None:
        code, stderr = _run_with_payload(
            {"tool_name": "Bash", "tool_input": {"command": command}}
        )
        assert code == 2, f"expected block for {command!r}, stderr={stderr!r}"
        assert "dev-rules #11" in stderr
        assert "Read + Edit" in stderr

    @pytest.mark.parametrize(
        "command",
        [
            # `sed -i` outside mount — allowed
            "sed -i 's/x/y/' /tmp/foo.txt",
            "sed -i.bak 's/x/y/' ~/notes.md",
            # `sed` without -i — allowed (read-only)
            "sed 's/x/y/' /workspaces/vibe-k8s-lab/x.md",
            # Pipe form (no -i) on mount — allowed
            "git show HEAD:x.md | sed 's/x/y/' > /workspaces/vibe-k8s-lab/x.md",
            # Words containing 'sed' — must not match
            "echo passed && pushed origin main",
            "ls /workspaces/vibe-k8s-lab/parsed/",
            # Text inside a quoted string is not a command (#5022: the guard
            # splits shell words now; it used to block these).
            "echo 'we used sed -i in /workspaces/vibe-k8s-lab/ in 2024'",
            "echo '...sed -i...'; cat /workspaces/vibe-k8s-lab/x",
            # An in-place edit, but its target is off the mount
            "sudo sed -i 's/a/b/' /tmp/x",
            # perl without -i only reads
            "perl -pe 's/a/b/' /workspaces/vibe-k8s-lab/x",
        ],
    )
    def test_allows_safe_patterns(self, command: str) -> None:
        code, stderr = _run_with_payload(
            {"tool_name": "Bash", "tool_input": {"command": command}}
        )
        assert code == 0, f"unexpected block for {command!r}: {stderr}"

    @pytest.mark.parametrize(
        "command, cwd",
        [
            # A relative target from a working directory on the mount
            ("sed -i 's/x/y/' x.md", "/workspaces/vibe-k8s-lab"),
            ("sed -i 's/x/y/' docs/x.md", "/workspaces/vibe-k8s-lab/scripts"),
            # `cd` into the mount earlier in the same command
            ("cd /workspaces/vibe-k8s-lab && sed -i 's/x/y/' x.md", "/tmp"),
            ("cd /workspaces/vibe-k8s-lab/docs; sed -i 's/x/y/' ../x.md", "/tmp"),
            # No file operand: the files come from the pipeline
            ("git ls-files | xargs sed -i 's/a/b/'", "/workspaces/vibe-k8s-lab"),
            ("grep -rl foo /workspaces/vibe-k8s-lab/docs | xargs sed -i 's/a/b/'", "/tmp"),
            ("find /workspaces/vibe-k8s-lab -name '*.md' -exec sed -i 's/a/b/' {} \\;", "/tmp"),
            # perl's in-place flags
            ("perl -pi -e 's/a/b/' /workspaces/vibe-k8s-lab/x", "/tmp"),
            ("perl -i.bak -pe 's/a/b/' x", "/workspaces/vibe-k8s-lab"),
            # A script a nested shell runs
            ("bash -c \"sed -i 's/a/b/' /workspaces/vibe-k8s-lab/x\"", "/tmp"),
            # `-i` after the script
            ("sed -e 's/a/b/' -i /workspaces/vibe-k8s-lab/x", "/tmp"),
        ],
    )
    def test_blocks_where_the_shell_would_resolve_the_target(self, command: str, cwd: str) -> None:
        """#5022: each of these went through — the old check needed a mount
        path written in the command, and only knew `sed -i`."""
        code, stderr = _run_with_payload(
            {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
        )
        assert code == 2, f"expected block for {command!r} in {cwd}, stderr={stderr!r}"
        assert "dev-rules #11" in stderr

    @pytest.mark.parametrize(
        "command, cwd",
        [
            ("sed -i 's/x/y/' x.md", "/tmp"),
            ("cd /tmp && sed -i 's/x/y/' x.md", "/workspaces/vibe-k8s-lab"),
            ("git ls-files | xargs sed -i 's/a/b/'", "/tmp"),
            ("sed -i 's/x/y/' x.md", None),  # no cwd in the payload: unknowable, allow
        ],
    )
    def test_allows_the_same_shapes_off_the_mount(self, command: str, cwd) -> None:
        """Must-not-ring controls for the block cases above."""
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        if cwd is not None:
            payload["cwd"] = cwd
        code, stderr = _run_with_payload(payload)
        assert code == 0, f"unexpected block for {command!r} in {cwd}: {stderr}"


# ---------------------------------------------------------------------------
# §H2 — Ad-hoc _*.bat write
# ---------------------------------------------------------------------------

class TestAdHocScriptWriteGuard:
    @pytest.mark.parametrize(
        "file_path",
        [
            r"C:\Users\vencs\vibe-k8s-lab\_my_commit.bat",
            "/workspaces/vibe-k8s-lab/_p99_push.ps1",
            "/c/Users/vencs/vibe-k8s-lab/_quick_fix.cmd",
            r"some\nested\dir\_helper.bat",
        ],
    )
    def test_blocks_ad_hoc_outside_whitelist(self, file_path: str) -> None:
        code, stderr = _run_with_payload(
            {"tool_name": "Write", "tool_input": {"file_path": file_path}}
        )
        assert code == 2, f"expected block for {file_path!r}"
        assert "win_git_escape.bat" in stderr or "win_gh.bat" in stderr

    @pytest.mark.parametrize(
        "file_path",
        [
            # Whitelisted dirs
            "scripts/ops/win_new_subcommand.bat",
            "/workspaces/vibe-k8s-lab/scripts/ops/_local_helper.bat",
            "scripts/tools/lint/_my_helper.ps1",
            "tools/portal/_internal.cmd",
            # Non-script files (no _ prefix)
            "scripts/ops/win_gh.bat",
            "scripts/ops/win_git_escape.bat",
            # Wrong extension (not bat/ps1/cmd)
            "/workspaces/vibe-k8s-lab/_some_doc.md",
            "/workspaces/vibe-k8s-lab/_msg.txt",
        ],
    )
    def test_allows_legit_writes(self, file_path: str) -> None:
        code, _ = _run_with_payload(
            {"tool_name": "Write", "tool_input": {"file_path": file_path}}
        )
        assert code == 0


# ---------------------------------------------------------------------------
# Failure policy — never block on hook bugs
# ---------------------------------------------------------------------------

class TestNeverBlocksOnHookFailure:
    def test_invalid_json_allows(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(_SCRIPT)],
            input="not json {{{",
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=10,
        )
        assert proc.returncode == 0
        assert "warning" in proc.stderr.lower()

    def test_empty_stdin_allows(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(_SCRIPT)],
            input="",
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=10,
        )
        assert proc.returncode == 0

    def test_unknown_tool_allows(self) -> None:
        code, _ = _run_with_payload(
            {"tool_name": "ReadAndPonder", "tool_input": {"x": 1}}
        )
        assert code == 0

    def test_edit_tool_not_intercepted(self) -> None:
        # Edit changes existing files — the ad-hoc whitelist is enforced at
        # commit time by the existing pre-commit hook; we only intercept
        # Write to avoid breaking legitimate Edit on whitelisted scripts.
        code, _ = _run_with_payload(
            {"tool_name": "Edit", "tool_input": {"file_path": r"C:\x\_foo.bat"}}
        )
        assert code == 0


# ---------------------------------------------------------------------------
# Direct module-level smoke (covers the matchers when imported as a lib)
# ---------------------------------------------------------------------------

def test_module_loads_cleanly() -> None:
    mod = _load_module()
    assert mod.check_command("ls /tmp") is None
    assert mod.check_command(_SED + " -i s/x/y/ " + _MOUNT + "/x.md") is not None
    assert mod.check_write("/tmp/_x.bat") is not None


# ---------------------------------------------------------------------------
# #5022 review: shapes the command parser must not let through
# ---------------------------------------------------------------------------

_E = f"{_SED} -i s/a/b/"


@pytest.mark.parametrize("command", [
    # a script handed to a shell, wherever the shell sits in the segment
    f'docker exec vibe-dev-container bash -c "{_E} {_MOUNT}/x.md"',
    f"sudo bash -c '{_E} {_MOUNT}/x.md'",
    f"timeout 30 bash -c '{_E} {_MOUNT}/x.md'",
    f"bash -lc '{_E} {_MOUNT}/x.md'",
    f"bash -c -- '{_E} {_MOUNT}/x.md'",
    f'wsl -e bash -c "{_E} {_MOUNT}/x.md"',
    # a script passed as NAME=<value>
    f'make dc-run CMD="{_E} {_MOUNT}/x.md"',
    # operands the shell expands at run time
    f'for f in {_MOUNT}/*.md; do {_E} "$f"; done',
    f"ls {_MOUNT}/docs/*.md | while read f; do {_E} \"$f\"; done",
    f"F={_MOUNT}/x.md; {_E} $F",
    f"{_E} $(ls {_MOUNT}/docs/*.md)",
])
def test_blocks_edits_the_parser_cannot_see_through(command: str) -> None:
    """Each of these was blocked by the coarse pre-parser guard; the
    parser must keep blocking them (reverting the #5022 fix turns them
    green)."""
    assert _load_module().check_command(command, "/home/u") is not None


@pytest.mark.parametrize("command", [
    f"echo '{_E} {_MOUNT}/x.md'",
    f"grep -rn '{_E}' {_MOUNT}/docs",
    f'for f in /tmp/*.md; do {_E} "$f"; done',
])
def test_mentions_and_off_mount_loops_stay_allowed(command: str) -> None:
    assert _load_module().check_command(command, "/home/u") is None
