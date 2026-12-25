"""Tests for the individual check_* functions in pr_preflight.py.

Follow-up to test_pr_preflight_orchestrator.py (which covered the
PreflightReport aggregation + main() orchestration). This file fills
the remaining coverage gap by exercising each individual check that
shells out to git / gh / pre-commit / python — all subprocess calls
are monkeypatched so no real external tools are invoked.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest


import pr_preflight as pp  # noqa: E402


def _cp(returncode: int = 0, stdout: str = "", stderr: str = ""):
    """Build a subprocess.CompletedProcess stub matching what pp.run returns."""
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr,
    )


def _stub_run_sequence(monkeypatch, responses):
    """Replace pp.run with an iterator yielding stubbed CompletedProcess in order.

    Useful when the function under test makes multiple `run` calls.
    """
    it = iter(responses)

    def fake_run(*args, **kwargs):
        try:
            return next(it)
        except StopIteration as exc:
            raise AssertionError(
                f"check made more `run` calls than mocked: cmd={args[0] if args else '?'}"
            ) from exc

    monkeypatch.setattr(pp, "run", fake_run)


def _stub_run_constant(monkeypatch, response):
    """Replace pp.run with a function that always returns the same response."""
    monkeypatch.setattr(pp, "run", lambda *a, **kw: response)


# ---------------------------------------------------------------------------
# check_branch_identity
# ---------------------------------------------------------------------------
class TestCheckBranchIdentity:
    def test_feature_branch_passes(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "feat/x\n"))
        result = pp.check_branch_identity()
        assert result.status == pp.Status.PASS
        assert "feat/x" in result.message

    def test_main_branch_fails(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "main\n"))
        result = pp.check_branch_identity()
        assert result.status == pp.Status.FAIL
        assert "main" in result.message

    def test_master_branch_fails(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "master\n"))
        result = pp.check_branch_identity()
        assert result.status == pp.Status.FAIL

    def test_detached_head_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "HEAD\n"))
        result = pp.check_branch_identity()
        assert result.status == pp.Status.WARN
        assert "Detached" in result.message

    def test_git_failure_treats_branch_as_unknown(self, monkeypatch):
        # rev-parse fails → branch becomes "unknown" → PASS (not main/master)
        _stub_run_constant(monkeypatch, _cp(128, "", "fatal: not a git repo"))
        result = pp.check_branch_identity()
        assert result.status == pp.Status.PASS
        assert "unknown" in result.message


# ---------------------------------------------------------------------------
# check_behind_main
# ---------------------------------------------------------------------------
class TestCheckBehindMain:
    def test_synced_passes(self, monkeypatch):
        _stub_run_sequence(monkeypatch, [
            _cp(0),                # git fetch (return value ignored)
            _cp(0, "0\n"),         # rev-list count = 0
        ])
        result = pp.check_behind_main()
        assert result.status == pp.Status.PASS
        assert "0 commits behind" in result.message

    def test_1_to_5_warns_with_recommendation(self, monkeypatch):
        _stub_run_sequence(monkeypatch, [_cp(0), _cp(0, "3\n")])
        result = pp.check_behind_main()
        assert result.status == pp.Status.WARN
        assert "落後 3" in result.message
        # The "<= 5" branch uses softer language
        assert "建議" in result.message

    def test_more_than_5_uses_stronger_language(self, monkeypatch):
        _stub_run_sequence(monkeypatch, [_cp(0), _cp(0, "10\n")])
        result = pp.check_behind_main()
        assert result.status == pp.Status.WARN
        assert "落後 10" in result.message
        assert "強烈" in result.message

    def test_rev_list_failure_warns(self, monkeypatch):
        _stub_run_sequence(monkeypatch, [
            _cp(0),                # fetch
            _cp(128, "", "no such ref"),   # rev-list fails
        ])
        result = pp.check_behind_main()
        assert result.status == pp.Status.WARN
        assert "無法計算" in result.message


# ---------------------------------------------------------------------------
# check_conflict
# ---------------------------------------------------------------------------
class TestCheckConflict:
    def test_synced_short_circuits_to_pass(self, monkeypatch):
        # First rev-list returns "0" → fast path, no merge-tree call.
        _stub_run_sequence(monkeypatch, [_cp(0, "0\n")])
        result = pp.check_conflict()
        assert result.status == pp.Status.PASS
        assert "已同步" in result.message

    def test_merge_tree_success_passes(self, monkeypatch):
        # rev-list non-zero → merge-tree returns 0 with no CONFLICT → PASS.
        _stub_run_sequence(monkeypatch, [
            _cp(0, "3\n"),         # rev-list count = 3 (behind, will check)
            _cp(0, "tree-id\n"),   # merge-tree clean
        ])
        result = pp.check_conflict()
        assert result.status == pp.Status.PASS
        assert "merge-tree" in result.message

    def test_merge_tree_conflict_fails(self, monkeypatch):
        merge_tree_output = "tree-id\nCONFLICT (content): Merge conflict in foo.go\n"
        _stub_run_sequence(monkeypatch, [
            _cp(0, "3\n"),
            _cp(1, merge_tree_output, ""),
        ])
        result = pp.check_conflict()
        assert result.status == pp.Status.FAIL
        assert "1 個檔案衝突" in result.message
        assert "foo.go" in result.detail

    def test_merge_tree_unavailable_with_fuse_lock_warns(
        self, monkeypatch, tmp_path,
    ):
        # merge-tree fails with no CONFLICT in output. Then ORIG_HEAD.lock
        # exists → graceful WARN about FUSE.
        monkeypatch.chdir(tmp_path)
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        (git_dir / "ORIG_HEAD.lock").write_text("")

        _stub_run_sequence(monkeypatch, [
            _cp(0, "3\n"),
            _cp(1, "", "unknown subcommand merge-tree"),  # old git
        ])
        result = pp.check_conflict()
        assert result.status == pp.Status.WARN
        assert "FUSE" in result.message

    def test_merge_no_commit_fallback_passes(self, monkeypatch, tmp_path):
        # merge-tree fails AND no FUSE lock → falls through to merge --no-commit
        monkeypatch.chdir(tmp_path)
        _stub_run_sequence(monkeypatch, [
            _cp(0, "3\n"),
            _cp(1, "", "unknown subcommand"),     # merge-tree fails (old git)
            _cp(0, "", ""),                       # merge --no-commit succeeds
            _cp(0, "", ""),                       # merge --abort
        ])
        result = pp.check_conflict()
        assert result.status == pp.Status.PASS
        assert "dry-run" in result.message

    def test_merge_no_commit_fallback_conflict_fails(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        merge_output = (
            "Auto-merging file.txt\n"
            "CONFLICT (content): Merge conflict in file.txt\n"
        )
        _stub_run_sequence(monkeypatch, [
            _cp(0, "3\n"),
            _cp(1, "", "unknown"),                # merge-tree fails
            _cp(1, merge_output, ""),             # merge --no-commit conflict
            _cp(0, "", ""),                       # merge --abort
        ])
        result = pp.check_conflict()
        assert result.status == pp.Status.FAIL
        assert "1 個檔案衝突" in result.message
        assert "file.txt" in result.detail

    @pytest.mark.parametrize(
        "responses",
        [
            [_cp(0, "3\n"), _cp(1, "CONFLICT (content): Merge conflict in a.txt\n", "")],
            [_cp(0, "3\n"), _cp(1, "", "unknown"),
             _cp(1, "CONFLICT (content): Merge conflict in a.txt\n", ""), _cp(0)],
        ],
        ids=["merge-tree", "merge-fallback"],
    )
    def test_both_conflict_paths_disclose_the_origin_main_limit(
        self, monkeypatch, tmp_path, responses
    ):
        """#1476 — the base is always origin/main, so a stacked PR can inherit
        every conflict listed here. Both FAIL paths have to say so; the note is
        compared as a constant so this pins disclosure, not wording."""
        monkeypatch.chdir(tmp_path)
        _stub_run_sequence(monkeypatch, responses)
        result = pp.check_conflict()
        assert result.status == pp.Status.FAIL
        assert pp._STACKED_PR_NOTE in result.detail


# ---------------------------------------------------------------------------
# check_local_hooks
# ---------------------------------------------------------------------------
class TestCheckLocalHooks:
    """⛔ These pin how pre-commit's OUTPUT is parsed. `check_local_hooks` also
    refuses up front when the pre-push guards are not on the push path (#1664,
    #1689), and that probe goes through the same `pp.run`, which
    `_stub_run_constant` replaces with one constant CompletedProcess — so
    without pinning it the probe reads that stub as the installer's verdict,
    returns False, and every test here fails on the early return instead of on
    what it is about. The wiring branch has its own test below, plus
    `TestPrepushWiring` in test_preflight_marker.py.
    """

    @staticmethod
    def _assume_installed(monkeypatch, installed=True):
        monkeypatch.setattr(
            pp,
            "_prepush_guards_wired",
            lambda: (installed, "stubbed by _assume_installed"),
        )

    def test_all_pass(self, monkeypatch):
        self._assume_installed(monkeypatch)
        _stub_run_constant(monkeypatch, _cp(0, "hook-a..............Passed\n"))
        result = pp.check_local_hooks()
        assert result.status == pp.Status.PASS

    def test_missing_prepush_hook_fails_before_running_anything(self, monkeypatch):
        """The guards cannot fire if they are not on the push path, so preflight
        says so instead of reporting on the pre-commit stage alone."""
        self._assume_installed(monkeypatch, installed=False)

        def _boom(*a, **k):  # pragma: no cover - must not be reached
            raise AssertionError(f"pp.run was called with {(a[0] if a else k)!r} despite unwired pre-push guards")

        monkeypatch.setattr(pp, "run", _boom)
        result = pp.check_local_hooks()
        assert result.status == pp.Status.FAIL
        assert "pre-push" in result.message
        # ⛔ The remedy has to be the one that works. This assertion demanded
        # `pre-commit install --hook-type pre-push` before #1689; that never
        # installs the guards, and it exits 1 outright while core.hooksPath is
        # set — a remedy that cannot reach green.
        assert "bash scripts/ops/install_prepush_hook.sh" in result.detail
        # ⛔ NOT ASSERTED, on purpose: "the detail must not RECOMMEND the old
        # command". The detail names it inside a ⛔ prohibition, so any
        # substring check is satisfied by the very line that warns against it —
        # recommend-vs-prohibit is a prose distinction and pinning it would mean
        # pinning wording. The first draft of this test tried, and what it
        # actually wrote was a tautology (`... or "⛔" in detail`).
        # the stub's own explanation is surfaced rather than swallowed
        assert "stubbed by _assume_installed" in result.detail

    def test_run_precommit_false_skips_the_run_but_not_the_wiring_probe(
        self, monkeypatch
    ):
        """#1811 — the quick path drops `pre-commit run`, never the wiring probe.

        `--skip-hooks` used to take the whole row out, which took out the only
        place that answers "are the pre-push guards still on the push path?".
        """
        probed = []

        def _probe():
            probed.append(1)
            return True, "stubbed-wired"

        monkeypatch.setattr(pp, "_prepush_guards_wired", _probe)

        def _boom(*a, **k):  # pragma: no cover - must not be reached
            raise AssertionError(f"pp.run was called with {(a[0] if a else k)!r} despite run_precommit=False")

        monkeypatch.setattr(pp, "run", _boom)

        result = pp.check_local_hooks(run_precommit=False)
        assert probed == [1]
        assert result.status == pp.Status.SKIP
        assert "stubbed-wired" in result.message

    def test_run_precommit_false_still_fails_when_unwired(self, monkeypatch):
        """The quick path must not fail open — an unwired clone is still red.

        Counterpart to the test above: proving the probe *runs* is not the same
        as proving its verdict still gates. Before #1811 the quick path
        reported SKIP unconditionally, whatever the probe would have said.
        """
        self._assume_installed(monkeypatch, installed=False)

        def _boom(*a, **k):  # pragma: no cover - must not be reached
            raise AssertionError(f"pp.run was called with {(a[0] if a else k)!r} despite unwired pre-push guards")

        monkeypatch.setattr(pp, "run", _boom)

        result = pp.check_local_hooks(run_precommit=False)
        assert result.status == pp.Status.FAIL
        assert "bash scripts/ops/install_prepush_hook.sh" in result.detail

    def test_an_unmeasurable_wiring_probe_is_not_reported_as_not_installed(
        self, monkeypatch
    ):
        """git that cannot run is "cannot tell", not "the guards are missing".

        The Windows escape hatch supports a PATH without git and passes
        `--skip-hooks`, so it reaches this probe. Reporting "not installed"
        there prescribes the installer, which cannot fix it. Still a FAIL.
        """
        missing = pp.subprocess.CompletedProcess(
            ["git"], returncode=127, stdout="", stderr="command not found: git"
        )
        monkeypatch.setattr(pp, "run", lambda *a, **k: missing)

        result = pp.check_local_hooks(run_precommit=False)
        assert result.status == pp.Status.FAIL
        assert "command not found: git" in result.detail
        assert "install_prepush_hook.sh" not in result.detail

    def test_clearing_the_marker_does_not_crash_when_git_cannot_run(
        self, monkeypatch, tmp_path
    ):
        """A Local hooks FAIL clears the marker; that path must survive no git.

        ⛔ Without git there is no HEAD sha, so there is no marker to name —
        None, not a crash and not a guess at which file to delete.
        """
        def _no_git(*a, **k):
            raise FileNotFoundError("git")

        monkeypatch.setattr(pp.subprocess, "run", _no_git)
        removed, problem = pp.clear_marker(tmp_path)
        assert removed is None
        assert problem, "undecidable must be reported, not read as 'nothing to do'"

    def test_failed_hooks_parsed(self, monkeypatch):
        self._assume_installed(monkeypatch)
        output = (
            "hook-a..................Passed\n"
            "hook-b..................Failed\n"
            "hook-c..................Failed\n"
        )
        _stub_run_constant(monkeypatch, _cp(1, output))
        result = pp.check_local_hooks()
        assert result.status == pp.Status.FAIL
        assert "2 hook(s) 失敗" in result.message
        assert "1 通過" in result.message
        assert "hook-b" in result.detail
        assert "hook-c" in result.detail

    def test_subprocess_error_fails_with_stderr(self, monkeypatch):
        self._assume_installed(monkeypatch)
        _stub_run_constant(monkeypatch, _cp(127, "", "pre-commit: command not found"))
        result = pp.check_local_hooks()
        assert result.status == pp.Status.FAIL
        assert "command not found" in result.detail


# ---------------------------------------------------------------------------
# check_scope_drift
# ---------------------------------------------------------------------------
class TestCheckScopeDrift:
    def test_clean_passes(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, ""))
        result = pp.check_scope_drift()
        assert result.status == pp.Status.PASS

    def test_failure_parses_fail_headline(self, monkeypatch):
        output = (
            "PASS: working tree clean\n"
            "FAIL: tool-map drift detected\n"
            "         delta count: 3\n"
        )
        _stub_run_constant(monkeypatch, _cp(1, output, ""))
        result = pp.check_scope_drift()
        assert result.status == pp.Status.FAIL
        assert "FAIL: tool-map drift detected" in result.message

    def test_failure_with_no_output(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(1, "", ""))
        result = pp.check_scope_drift()
        assert result.status == pp.Status.FAIL
        assert "no output" in result.message

    def test_uses_sys_executable_not_bare_python3(self, monkeypatch):
        """Regression guard for #436: bare 'python3' launches the MS Store
        App Execution Alias stub on fresh Windows hosts (exits 49 with
        'Python was not found') — see windows-mcp-playbook trap #63. The
        subprocess must dispatch through sys.executable so the already-running
        interpreter forks the child."""
        captured = {}

        def fake_run(cmd, *a, **kw):
            captured["cmd"] = cmd
            return _cp(0, "")

        monkeypatch.setattr(pp, "run", fake_run)
        pp.check_scope_drift()
        cmd = captured["cmd"]
        assert cmd[0] == sys.executable, (
            f"expected cmd[0] == sys.executable ({sys.executable!r}), "
            f"got {cmd[0]!r} — bare 'python3' hits the Windows MS Store stub"
        )
        assert cmd[0] != "python3", (
            "must not pass bare 'python3' — see #436 / playbook trap #63"
        )


# ---------------------------------------------------------------------------
# _soft_fail_check_names
# ---------------------------------------------------------------------------
class TestSoftFailCheckNames:
    @staticmethod
    def _write_wf(wf_dir: Path, fname: str, body: str) -> None:
        wf_dir.mkdir(parents=True, exist_ok=True)
        (wf_dir / fname).write_text(body, encoding="utf-8")

    def test_continue_on_error_job_is_collected(self, tmp_path, monkeypatch):
        wf = tmp_path / ".github" / "workflows"
        self._write_wf(
            wf, "soft.yml",
            "name: Soft WF\njobs:\n  j:\n    name: Soft Check\n"
            "    continue-on-error: true\n    runs-on: ubuntu-latest\n",
        )
        self._write_wf(
            wf, "hard.yml",
            "name: Hard WF\njobs:\n  j:\n    name: Hard Check\n"
            "    runs-on: ubuntu-latest\n",
        )
        monkeypatch.chdir(tmp_path)
        names = pp._soft_fail_check_names()
        assert "Soft Check" in names
        assert "Hard Check" not in names

    def test_unnamed_job_falls_back_to_job_id(self, tmp_path, monkeypatch):
        wf = tmp_path / ".github" / "workflows"
        self._write_wf(
            wf, "soft.yaml",
            "jobs:\n  my-job:\n    continue-on-error: true\n"
            "    runs-on: ubuntu-latest\n",
        )
        monkeypatch.chdir(tmp_path)
        assert "my-job" in pp._soft_fail_check_names()

    def test_no_workflows_dir_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert pp._soft_fail_check_names() == set()

    def test_unparseable_workflow_is_skipped(self, tmp_path, monkeypatch):
        wf = tmp_path / ".github" / "workflows"
        self._write_wf(wf, "broken.yml", "jobs: [this is: not valid yaml")
        monkeypatch.chdir(tmp_path)
        # No crash; the broken file contributes nothing.
        assert pp._soft_fail_check_names() == set()

    def test_quoted_true_continue_on_error_is_collected(self, tmp_path, monkeypatch):
        # GitHub accepts `continue-on-error: "true"` (quoted) — YAML parses
        # it as the string "true", not bool True. It must still count.
        wf = tmp_path / ".github" / "workflows"
        self._write_wf(
            wf, "q.yml",
            'name: Q\njobs:\n  j:\n    name: Quoted Soft\n'
            '    continue-on-error: "true"\n    runs-on: ubuntu-latest\n',
        )
        monkeypatch.chdir(tmp_path)
        assert "Quoted Soft" in pp._soft_fail_check_names()


# ---------------------------------------------------------------------------
# check_ci_status
# ---------------------------------------------------------------------------
class TestCheckCIStatus:
    def test_no_pr_returns_skip(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(1, "", "no open pull request found"))
        result = pp.check_ci_status()
        assert result.status == pp.Status.SKIP

    def test_gh_unavailable_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(1, "", "gh: command not found"))
        result = pp.check_ci_status()
        assert result.status == pp.Status.WARN

    def test_empty_checks_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "[]", ""))
        result = pp.check_ci_status()
        assert result.status == pp.Status.WARN
        assert "無 CI checks" in result.message

    def test_all_pass(self, monkeypatch):
        checks = [
            {"name": "Lint", "state": "SUCCESS", "bucket": "pass"},
            {"name": "Tests", "state": "SUCCESS", "bucket": "pass"},
        ]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        result = pp.check_ci_status()
        assert result.status == pp.Status.PASS
        assert "全部 2 個" in result.message

    def test_pending_warns(self, monkeypatch):
        checks = [
            {"name": "Lint", "state": "SUCCESS", "bucket": "pass"},
            {"name": "Tests", "state": "PENDING", "bucket": "pending"},
        ]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        result = pp.check_ci_status()
        assert result.status == pp.Status.WARN
        assert "1 個 check 還在跑" in result.message

    # #2140：只有 `pass` 算通過、只有 `skipping` 是中性；`cancel`、缺 bucket、
    # gh 日後新增的值都沒有結論，必須是 WARN 並在 detail 列出是哪幾個 check。
    # 先前它們不進任何一桶，全部被取消時印「全部 0 個 checks 通過」並 PASS。
    # 最後兩格是對照：全 pass 與 pass＋skipping 必須仍是 PASS（skipping 不可
    # 被當成沒有結論）。
    @pytest.mark.parametrize("buckets, want, listed", [
        (["cancel", "cancel"], pp.Status.WARN, ["c0", "c1"]),
        (["pass", "cancel"], pp.Status.WARN, ["c1"]),
        (["pass", None], pp.Status.WARN, ["c1"]),
        (["pass", "some-future-bucket"], pp.Status.WARN, ["c1"]),
        (["pending", "cancel"], pp.Status.WARN, ["c1"]),
        (["skipping", "skipping"], pp.Status.WARN, []),
        (["pass", "pass"], pp.Status.PASS, []),
        (["pass", "skipping"], pp.Status.PASS, []),
    ], ids=["all-cancel", "pass+cancel", "missing-bucket", "unknown-bucket",
            "pending+cancel", "all-skipping", "control-all-pass",
            "control-pass+skipping"])
    def test_only_pass_counts_as_passed(self, monkeypatch, buckets, want, listed):
        checks = [{"name": f"c{i}", "state": "X", **({} if b is None else {"bucket": b})}
                  for i, b in enumerate(buckets)]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        result = pp.check_ci_status()
        # detail 每行一個 check：「· <name> (…)」；比的是列出了誰，不是措辭。
        got = [line.split()[1] for line in result.detail.splitlines()]
        assert (result.status, got) == (want, listed), result

    def test_hard_failure_does_not_guess_its_cause_from_main_runs(self, monkeypatch):
        # #1996：`gh run list --branch main --limit 1` 回的是 main 上任一
        # workflow 的最新 run，不載「main 的 CI 結論」——不能據此斷言失敗是
        # 本 PR 引入的。這裡讓 main 的最新 run 是綠的：若 preflight 仍去查
        # main、再下結論，就會印出那句肯定句。另放一個通過的 check，讓
        # 「從 PR 自己的通過／失敗數推成因」的寫法也有機會現形。
        checks = [{"name": "Lint", "state": "FAILURE", "bucket": "fail"},
                  {"name": "Tests", "state": "SUCCESS", "bucket": "pass"}]
        cmds = []

        def fake_run(cmd, *a, **kw):
            cmds.append(cmd)
            if cmd[:3] == ["gh", "pr", "checks"]:
                return _cp(0, json.dumps(checks))
            if cmd[:3] == ["gh", "run", "list"]:
                return _cp(0, json.dumps([{"conclusion": "success",
                                           "headBranch": "main",
                                           "databaseId": 1}]))
            return _cp(1, "", "unexpected command")

        monkeypatch.setattr(pp, "run", fake_run)
        monkeypatch.setattr(pp, "_ci_ran_on_stale_head", lambda pr=None: None)
        # Hermetic: don't read the repo's real workflow soft-fail set, else a
        # future continue-on-error on "Lint" would flip this FAIL→WARN (CR #820).
        monkeypatch.setattr(pp, "_soft_fail_check_names", lambda: set())
        result = pp.check_ci_status()
        # 整筆結果逐欄相等，不比對措辭。
        assert (result.name, result.status, result.message, result.detail) == (
            "CI status", pp.Status.FAIL, "1 failed / 1 passed / 0 pending", "· Lint")
        assert all(c[:3] == ["gh", "pr", "checks"] for c in cmds), cmds

    # 三態語意（fix-push 悖論 carve-out，#819 / 對抗式 review 攻擊面 2）：
    #   stale（PR head 為本地 HEAD 祖先）→ WARN；same-sha / 非祖先 / 不可判定 → FAIL。
    def test_hard_fail_on_stale_pr_head_downgrades_to_warn(self, monkeypatch):
        checks = [{"name": "Portal Tests", "state": "FAILURE", "bucket": "fail"}]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        monkeypatch.setattr(pp, "_ci_ran_on_stale_head", lambda pr=None: "abcd1234")
        monkeypatch.setattr(pp, "_soft_fail_check_names", lambda: set())
        result = pp.check_ci_status()
        assert result.status == pp.Status.WARN
        assert "abcd1234" in result.message          # 指明失敗跑在哪個 PR head
        assert "Portal Tests" in result.detail       # 失敗清單仍保留在 detail

    def test_hard_fail_on_current_head_stays_fail(self, monkeypatch):
        # merge-readiness（PR head == 本地 HEAD）：紅 CI 必須維持 FAIL 的牙齒。
        checks = [{"name": "Go Tests", "state": "FAILURE", "bucket": "fail"}]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        monkeypatch.setattr(pp, "_ci_ran_on_stale_head", lambda pr=None: None)
        monkeypatch.setattr(pp, "_soft_fail_check_names", lambda: set())
        result = pp.check_ci_status()
        assert result.status == pp.Status.FAIL

    def test_ci_ran_on_stale_head_states(self, monkeypatch):
        # helper 釘訊號：gh pr view headRefOid vs 本地 HEAD + 祖先證明。
        # 兩次 run 呼叫：先 gh pr view、後 git merge-base --is-ancestor。
        local = "78f0797f37f136ad521742181931bc3dc52e3cc7"
        monkeypatch.setattr(pp, "_head_sha", lambda root: local)
        # (1) PR head 是本地 HEAD 祖先（merge-base rc=0）→ stale，回 PR head 短 SHA。
        _stub_run_sequence(monkeypatch, [
            _cp(0, json.dumps({"headRefOid": "a" * 40})),  # gh pr view
            _cp(0),                                         # merge-base: 是祖先
        ])
        assert pp._ci_ran_on_stale_head() == "a" * 8
        # (1b) PR head ≠ 本地 HEAD 但「非祖先」（diverged / 遠端較新，rc=1）→ None。
        _stub_run_sequence(monkeypatch, [
            _cp(0, json.dumps({"headRefOid": "a" * 40})),  # gh pr view
            _cp(1),                                         # merge-base: 非祖先
        ])
        assert pp._ci_ran_on_stale_head() is None
        # (2) PR head == 本地 HEAD → None（merge-base 之前就短路）。
        _stub_run_constant(
            monkeypatch, _cp(0, json.dumps({"headRefOid": local})))
        assert pp._ci_ran_on_stale_head() is None
        # (3) 不可判定一律保守 None：gh 失敗 / 非 JSON / 缺欄位 / 本地 HEAD 不可得。
        _stub_run_constant(monkeypatch, _cp(1, "", "gh: network error"))
        assert pp._ci_ran_on_stale_head() is None
        _stub_run_constant(monkeypatch, _cp(0, "{not json"))
        assert pp._ci_ran_on_stale_head() is None
        _stub_run_constant(monkeypatch, _cp(0, json.dumps({})))
        assert pp._ci_ran_on_stale_head() is None
        monkeypatch.setattr(pp, "_head_sha", lambda root: None)
        _stub_run_constant(
            monkeypatch, _cp(0, json.dumps({"headRefOid": "a" * 40})))
        assert pp._ci_ran_on_stale_head() is None

    def test_ci_ran_on_stale_head_passes_pr_number(self, monkeypatch):
        # pr_number 必須傳進 gh 命令（多 PR 同 repo 時不能讓 gh 自猜）。
        local = "b" * 40
        monkeypatch.setattr(pp, "_head_sha", lambda root: local)
        cmds = []

        def fake_run(cmd, *a, **kw):
            cmds.append(cmd)
            if cmd[:3] == ["gh", "pr", "view"]:
                return _cp(0, json.dumps({"headRefOid": "c" * 40}))
            return _cp(0)  # merge-base: 是祖先

        monkeypatch.setattr(pp, "run", fake_run)
        assert pp._ci_ran_on_stale_head(123) == "c" * 8
        gh_cmd = next(c for c in cmds if c[:3] == ["gh", "pr", "view"])
        assert "123" in gh_cmd

    def test_invalid_json_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "{not json"))
        result = pp.check_ci_status()
        assert result.status == pp.Status.WARN
        assert "解析" in result.message

    def test_soft_fail_check_only_warns_not_fails(self, monkeypatch):
        # A red check that is continue-on-error must NOT FAIL preflight —
        # it cannot block the merge, so it must not wedge the marker gate
        # (the #543 deadlock fix).
        checks = [
            {"name": "Lint", "state": "SUCCESS", "bucket": "pass"},
            {"name": "Soft Check", "state": "FAILURE", "bucket": "fail"},
        ]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        monkeypatch.setattr(pp, "_soft_fail_check_names", lambda: {"Soft Check"})
        result = pp.check_ci_status()
        assert result.status == pp.Status.WARN
        assert "soft-fail" in result.message

    def test_hard_failure_alongside_soft_still_fails(self, monkeypatch):
        # A real (non-soft) red check still FAILs; the headline count
        # excludes the soft one so it reflects only merge-blocking failures.
        checks = [
            {"name": "Real Check", "state": "FAILURE", "bucket": "fail"},
            {"name": "Soft Check", "state": "FAILURE", "bucket": "fail"},
        ]
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(checks)))
        monkeypatch.setattr(pp, "_soft_fail_check_names", lambda: {"Soft Check"})
        result = pp.check_ci_status()
        assert result.status == pp.Status.FAIL
        assert "1 failed" in result.message
        assert "Real Check" in result.detail


# ---------------------------------------------------------------------------
# check_pr_mergeable
# ---------------------------------------------------------------------------
class TestCheckPRMergeable:
    def test_no_pr_returns_skip(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(1, "", "no open pull request"))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.SKIP

    def test_gh_other_error_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(1, "", "API rate limit"))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.WARN
        assert "rate limit" in result.detail

    def test_conflicting_warns(self, monkeypatch):
        # CONFLICTING reflects GitHub's view of the pushed PR head; a
        # conflict resolved locally but not yet pushed still reports it,
        # so this is a WARN — a FAIL would deadlock the resolving push.
        payload = {
            "mergeable": "CONFLICTING",
            "mergeStateStatus": "DIRTY",
            "reviewDecision": "",
        }
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(payload)))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.WARN
        assert "衝突" in result.message

    @pytest.mark.parametrize("review", ["", "REVIEW_REQUIRED", "APPROVED"])
    def test_blocked_names_no_rule(self, monkeypatch, review):
        # #1924: BLOCKED does not say which rule blocks; the old message
        # guessed "需要 review approval" from reviewDecision, which is ""
        # on every PR of a repo that requires no review. Whatever
        # reviewDecision says, the message must not name a rule.
        payload = {
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "BLOCKED",
            "reviewDecision": review,
            "baseRefName": "release/v9",
        }
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(payload)))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.WARN
        assert "BLOCKED" in result.message
        assert "review" not in result.message + result.detail
        # The pointers must carry the PR's own base, not a fixed branch.
        assert "branches/release/v9/protection" in result.detail
        assert "rules/branches/release/v9" in result.detail

    def test_clean_mergeable_passes(self, monkeypatch):
        payload = {
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "reviewDecision": "APPROVED",
        }
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(payload)))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.PASS
        assert "可直接 merge" in result.message

    def test_unknown_state_warns(self, monkeypatch):
        payload = {
            "mergeable": "UNKNOWN",
            "mergeStateStatus": "UNKNOWN",
            "reviewDecision": "",
        }
        _stub_run_constant(monkeypatch, _cp(0, json.dumps(payload)))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.WARN
        assert "UNKNOWN" in result.message

    def test_invalid_json_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "{not json"))
        result = pp.check_pr_mergeable()
        assert result.status == pp.Status.WARN


# ============================================================
# check_commit_scope_range — pre-empt first-CI-red deadlock
# ============================================================
# Uses the REAL .commitlintrc.yaml enum (via _read_commitlint_enum) so the
# allowed-scope set is whatever the repo actually enforces. `exporter` is a
# valid scope; `threshold-exporter` is NOT (the exact mistake that caused the
# #689 deadlock). git log output is stubbed via pp.run.
class TestCheckCommitScopeRange:
    # `check_commit_scope_range` reads `git log --format=%B%x00`: whole messages,
    # NUL-delimited. It needs the whole message because two of commitlint's merge
    # wildcards are multiline (#1756 review) — a `Merge branch …` line in the BODY
    # is enough for CI to skip the commit. `_log()` builds that stub payload.

    @staticmethod
    def _log(*messages: str) -> str:
        # `git log` ends each record with a newline, so every message but the
        # first arrives with a leading one.
        return "".join(m + "\0\n" for m in messages)

    def test_valid_scope_passes(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, self._log("fix(exporter): foo bar\n")))
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.PASS

    def test_invalid_scope_fails(self, monkeypatch):
        # `threshold-exporter` is not in scope-enum → must FAIL so the
        # preflight marker is withheld before the bad commit reaches a PR.
        _stub_run_constant(
            monkeypatch, _cp(0, self._log("fix(threshold-exporter): foo\n")),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.FAIL
        assert "threshold-exporter" in (result.detail or "")

    def test_one_bad_among_many_fails(self, monkeypatch):
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log("fix(exporter): ok\n", "chore(bogusscope): bad\n")),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.FAIL
        assert "1/2" in result.message

    def test_body_is_not_mistaken_for_a_second_commit(self, monkeypatch):
        """One commit with a multi-line body is one commit, not several.

        The NUL delimiter is what makes this true; splitting on newlines would
        validate `body line` as a header and FAIL.
        """
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log("fix(exporter): ok\n\nbody line\n\nRefs: #1\n")),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.PASS
        assert "1 commit(s)" in result.message

    def test_no_commits_skips(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(0, "\n"))
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.SKIP

    def test_git_failure_warns(self, monkeypatch):
        _stub_run_constant(monkeypatch, _cp(128, "", "fatal: bad revision"))
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.WARN

    # --- #1756: commitlint defaultIgnores parity ---------------------------
    # CI's commitlint drops these commits before any rule runs, so FAILing on
    # them here is a local-red / CI-green block that also clears the preflight
    # marker (which then blocks the push).

    def test_merge_commit_does_not_fail(self, monkeypatch):
        """The subject `git merge main` / GitHub "Update branch" writes."""
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log(
                "fix(exporter): ok\n",
                "Merge remote-tracking branch 'origin/main' into feat/x\n",
            )),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.PASS
        assert "略過 1" in result.message

    def test_older_merge_commit_does_not_fail(self, monkeypatch):
        """The subject `git merge origin/main` writes, with a commit after it."""
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log(
                "fix(exporter): ok\n",
                "Merge remote-tracking branch 'origin/main'\n",
            )),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.PASS
        assert "略過 1" in result.message

    def test_merge_branch_subject_does_not_fail(self, monkeypatch):
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log("fix(exporter): ok\n", "Merge branch 'main' into feat/x\n")),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.PASS

    def test_merge_line_in_body_is_ignored_like_ci(self, monkeypatch):
        """#1756 review: the merge wildcards are multiline upstream.

        A bad header whose BODY carries `Merge branch …` is skipped by CI, so
        FAILing on it locally would re-open the gap this check exists to close.
        Measured on commitlint 21.2.2 with this repo's config: exit 0, and
        exit 1 once `defaultIgnores: false` is set.
        """
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log(
                "invalid(scope): header\n\nMerge branch 'main' into feature/x\n",
            )),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.SKIP
        assert "略過 1" in result.message

    def test_all_commits_ignored_skips(self, monkeypatch):
        _stub_run_constant(
            monkeypatch, _cp(0, self._log("Merge pull request #1 from vencil/feat/x\n")),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.SKIP
        assert "略過 1" in result.message

    def test_ignored_commit_does_not_mask_a_real_violation(self, monkeypatch):
        """Control: the skip must not swallow the violation next to it, and
        the denominator must count only what was actually validated."""
        _stub_run_constant(
            monkeypatch,
            _cp(0, self._log(
                "Merge branch 'main' into feat/x\n",
                "fix(threshold-exporter): bad scope\n",
            )),
        )
        result = pp.check_commit_scope_range()
        assert result.status == pp.Status.FAIL
        assert "1/1" in result.message
        assert "threshold-exporter" in (result.detail or "")


# ---------------------------------------------------------------------------
# 啟動期失敗必須變成可判讀的結果，不是 traceback
# ---------------------------------------------------------------------------
class TestLaunchFailuresAreMeasurable:
    """⛔ 這一族守的是本 PR 的主不變式在「工具起不來」時也成立。

    `--skip-hooks` 現在會走到接線判定，而那一問唯一的資料來源是
    `run(["git", ...])`。若 git 起不來時例外逃出去，preflight 以 traceback
    收場——而 traceback 與「量了、沒事」在呼叫端分不開。
    """

    @staticmethod
    def _denied(*a, **k):
        raise PermissionError(13, "Permission denied")

    @staticmethod
    def _missing(*a, **k):
        raise FileNotFoundError("git")

    def test_run_converts_a_launch_permission_error_into_a_result(self, monkeypatch):
        monkeypatch.setattr(pp.subprocess, "run", self._denied)
        r = pp.run(["git", "rev-parse", "HEAD"])
        assert r.returncode == 126
        assert "cannot launch git" in r.stderr

    def test_run_still_tells_missing_apart_from_not_executable(self, monkeypatch):
        """必不響對照組：127（找不到）不可以被 126（起不來）蓋掉。

        兩者的出路不同——前者是 PATH，後者是權限／檔案本身。
        """
        monkeypatch.setattr(pp.subprocess, "run", self._missing)
        r = pp.run(["git", "rev-parse", "HEAD"])
        assert r.returncode == 127
        assert "command not found: git" in r.stderr

    def test_the_wiring_probe_says_unmeasurable_when_git_cannot_launch(
        self, monkeypatch
    ):
        """整條路徑：PermissionError -> FAIL「量不到」，而不是 traceback。

        ⛔ 也不可以退成「守衛沒裝」——那會開出安裝器這帖藥，而 git 起不來時
        照做回不到綠。
        """
        monkeypatch.setattr(pp.subprocess, "run", self._denied)
        result = pp.check_local_hooks(run_precommit=False)
        assert result.status == pp.Status.FAIL
        assert "量不到" in result.message
        assert "cannot launch git" in result.detail
        assert "install_prepush_hook.sh" not in result.detail

    def test_head_sha_returns_none_when_git_cannot_launch(self, monkeypatch, tmp_path):
        monkeypatch.setattr(pp.subprocess, "run", self._denied)
        assert pp._head_sha(tmp_path) is None

