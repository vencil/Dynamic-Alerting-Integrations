"""squash_merge.py — the merge path composes and checks the landed message
(#4224 A6). Pure composition is tested with git's real trailer parser; the
GitHub calls are stubbed at `_gh`."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/tools/dx"))
sys.path.insert(0, str(ROOT / "scripts/tools"))
import squash_merge as sm  # noqa: E402

TRAILERS_A = ("Refs: #10\n"
              "Self-Review-Pass-2: mutant A turned red\n"
              "Co-Authored-By: Bot <bot@example.com>")
TRAILERS_B = ("Refs: #10\n"
              "Self-Review-Pass-2: mutant B turned red\n"
              "Co-Authored-By: Bot <bot@example.com>")


def _msg(header: str, body: str = "", trailers: str = "") -> str:
    parts = [header] + [p for p in (body, trailers) if p]
    return "\n\n".join(parts) + "\n"


def _trailer_block(message: str) -> list[str]:
    return [f"{k}: {v}" for k, v in sm.parse_trailers(message)]


class TestCompose:
    def test_one_commit_keeps_its_body_and_trailers(self):
        out = sm.compose("feat(dx): x", 7, [_msg("feat(dx): x", "why it changed", TRAILERS_A)])
        assert out.splitlines()[0] == "feat(dx): x (#7)"
        assert "why it changed" in out
        assert _trailer_block(out) == TRAILERS_A.splitlines()

    def test_trailers_of_every_commit_land_in_one_block(self):
        """#4333's shape: the landed message must still carry the trailer,
        and git must read every line of the merged block as a trailer."""
        out = sm.compose("feat(dx): x", 7, [
            _msg("fix(dx): a", "body a", TRAILERS_A),
            _msg("fix(dx): b", "body b", TRAILERS_B),
        ])
        assert _trailer_block(out) == [
            "Refs: #10",
            "Self-Review-Pass-2: mutant A turned red",
            "Co-Authored-By: Bot <bot@example.com>",
            "Self-Review-Pass-2: mutant B turned red",
        ]
        assert "* fix(dx): a\n\nbody a" in out and "* fix(dx): b\n\nbody b" in out

    def test_merge_commits_contribute_nothing(self):
        out = sm.compose("feat(dx): x", 7, [
            _msg("fix(dx): a", "body a", TRAILERS_A),
            _msg("Merge branch 'main' into feature", "conflict notes"),
        ])
        assert "conflict notes" not in out and "Merge branch" not in out
        assert "* " not in out  # one kept commit: no per-commit bullets

    def test_a_body_without_trailers_is_kept_whole(self):
        out = sm.compose("docs: x", 7, [_msg("docs: x", "line one\n\nline two")])
        assert "line one\n\nline two" in out
        assert sm.parse_trailers(out) == []


class TestProblems:
    def test_a_composed_message_from_a_clean_pr_passes(self):
        out = sm.compose("feat(dx): x", 4439, [_msg("feat(dx): x", "b", TRAILERS_A)])
        assert sm.problems(out, ROOT) == []

    def test_the_suffix_can_push_the_header_over(self):
        """92 chars of title + ` (#4439)` = 100 passes; 93 does not."""
        ok = sm.compose("feat: " + "x" * 86, 4439, [_msg("feat: y")])
        over = sm.compose("feat: " + "x" * 87, 4439, [_msg("feat: y")])
        assert sm.problems(ok, ROOT) == []
        assert any("header too long" in p for p in sm.problems(over, ROOT))


class _FakeGh:
    def __init__(self, pr: dict, commits: list[str], merge_rc: int = 0):
        self.pr, self.commits, self.merge_rc = pr, commits, merge_rc
        self.calls: list[tuple] = []

    def __call__(self, args, stdin=None):
        self.calls.append((tuple(args), stdin))
        if args[0] == "-X":
            return self.merge_rc, json.dumps({"sha": "abc"}), "409 head moved"
        if "/commits" in args[0]:
            return 0, json.dumps([{"commit": {"message": m}} for m in self.commits]), ""
        return 0, json.dumps(self.pr), ""


def _pr(state="clean", **kw):
    base = {"title": "feat(dx): x", "state": "open", "draft": False,
            "mergeable_state": state, "head": {"sha": "f00d" * 10}}
    base.update(kw)
    return base


class TestMain:
    def test_print_only_by_default(self, monkeypatch, capsys):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7"]) == 0
        assert not any(a[0] == "-X" for a, _ in gh.calls)
        assert "feat(dx): x (#7)" in capsys.readouterr().out

    def test_merge_is_pinned_to_the_head_it_read(self, monkeypatch):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 0
        (args, stdin), = [c for c in gh.calls if c[0][0] == "-X"]
        sent = json.loads(stdin)
        assert sent["sha"] == "f00d" * 10 and sent["merge_method"] == "squash"
        assert sent["commit_title"] == "feat(dx): x (#7)"
        assert "Self-Review-Pass-2: mutant A turned red" in sent["commit_message"]

    @pytest.mark.parametrize("state", ["blocked", "behind", "dirty", "unstable", "unknown"])
    def test_refuses_unless_clean(self, monkeypatch, state):
        gh = _FakeGh(_pr(state), [_msg("feat(dx): x")])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)

    def test_refuses_a_message_that_breaks_the_rules(self, monkeypatch):
        gh = _FakeGh(_pr(title="feat(nosuchscope): x"), [_msg("feat(dx): x")])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)

    def test_a_refused_merge_is_reported_not_swallowed(self, monkeypatch):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x")], merge_rc=1)
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 1

    def test_gh_failure_is_a_caller_error(self, monkeypatch):
        monkeypatch.setattr(sm, "_gh", lambda args, stdin=None: (127, "", "gh not found"))
        assert sm.main(["7"]) == 2


def test_the_cli_runs_as_a_script():
    proc = subprocess.run([sys.executable, str(ROOT / "scripts/tools/dx/squash_merge.py"),
                           "--help"], capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert proc.returncode == 0 and "--merge" in proc.stdout
