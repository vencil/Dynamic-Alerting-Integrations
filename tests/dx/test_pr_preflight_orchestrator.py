"""Tests for pr_preflight.py."""
from __future__ import annotations

import os
import re
import sys
import subprocess as _subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'tools', 'dx')
sys.path.insert(0, _TOOLS_DIR)

import pr_preflight as pp  # noqa: E402
from _preflight_checks import stub_checks  # noqa: E402


# ---------------------------------------------------------------------------
# PreflightReport — aggregation + summary
# ---------------------------------------------------------------------------
class TestPreflightReport:
    def test_empty_report_no_failure_no_warning(self):
        r = pp.PreflightReport()
        assert r.has_failure is False
        assert r.has_warning is False

    def test_pass_only_no_failure_no_warning(self):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.PASS, "ok"))
        r.add(pp.CheckResult("c2", pp.Status.PASS, "ok"))
        assert r.has_failure is False
        assert r.has_warning is False

    def test_warning_only_marks_warning_not_failure(self):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.PASS, "ok"))
        r.add(pp.CheckResult("c2", pp.Status.WARN, "caution"))
        assert r.has_failure is False
        assert r.has_warning is True

    def test_failure_marks_failure(self):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.PASS, "ok"))
        r.add(pp.CheckResult("c2", pp.Status.FAIL, "broken"))
        assert r.has_failure is True

    def test_skip_neither_failure_nor_warning(self):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.SKIP, "skipped"))
        assert r.has_failure is False
        assert r.has_warning is False

    def test_print_summary_blocked_message(self, capsys):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.FAIL, "bad"))
        r.print_summary()
        out = capsys.readouterr().out
        assert "BLOCKED" in out
        assert "c1" in out
        assert "bad" in out

    def test_print_summary_caution_on_warning_only(self, capsys):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.WARN, "warn"))
        r.print_summary()
        out = capsys.readouterr().out
        assert "CAUTION" in out

    def test_print_summary_ready_on_clean(self, capsys):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.PASS, "ok"))
        r.print_summary()
        out = capsys.readouterr().out
        assert "READY" in out

    # #2141：WARN／SKIP 可能是「量不到」（gh 不可用、還沒開 PR），總結行不可
    # 據此說「可合併」或「所有檢查通過」。比的是結構：判定關鍵字、行內的
    # 計數、以及「是否宣稱全部通過」只在全部 PASS 時為真。
    @pytest.mark.parametrize("statuses, keyword, counts", [
        (["PASS", "FAIL", "WARN"], "BLOCKED", []),
        (["PASS", "WARN"], "CAUTION", [1]),
        (["PASS", "WARN", "WARN", "SKIP"], "CAUTION", [2, 1]),
        (["PASS", "SKIP"], "READY", [1]),
        (["PASS", "PASS"], "READY", []),
    ], ids=["fail", "warn", "warn+skip", "skip-only", "control-all-pass"])
    def test_print_summary_claims_only_what_was_measured(self, capsys, statuses,
                                                         keyword, counts):
        r = pp.PreflightReport()
        for i, s in enumerate(statuses):
            r.add(pp.CheckResult(f"c{i}", pp.Status[s], "m"))
        r.print_summary()
        verdict = [ln for ln in capsys.readouterr().out.splitlines()
                   if any(k in ln for k in ("BLOCKED", "CAUTION", "READY"))]
        assert len(verdict) == 1, verdict
        line = verdict[0]
        claims_all_passed = any(w in line for w in ("可合併", "可以 merge", "所有檢查通過"))
        got = ([k for k in ("BLOCKED", "CAUTION", "READY") if k in line],
               [int(n) for n in re.findall(r"\d+", line)], claims_all_passed)
        assert got == ([keyword], counts, set(statuses) == {"PASS"}), line

    def test_print_summary_includes_detail_lines(self, capsys):
        r = pp.PreflightReport()
        r.add(pp.CheckResult("c1", pp.Status.FAIL, "msg", detail="line-a\nline-b"))
        r.print_summary()
        out = capsys.readouterr().out
        assert "line-a" in out
        assert "line-b" in out


# ---------------------------------------------------------------------------
# validate_conventional_header — pure
# ---------------------------------------------------------------------------
class TestValidateConventionalHeader:
    def test_minimal_valid_header(self):
        assert pp.validate_conventional_header("feat: add thing") == []

    def test_with_scope(self):
        assert pp.validate_conventional_header("fix(ci): typo") == []

    def test_empty_header_errors(self):
        errs = pp.validate_conventional_header("")
        assert any("empty" in e for e in errs)

    def test_too_long_errors(self):
        long = "feat: " + ("x" * 200)
        errs = pp.validate_conventional_header(long, max_length=100)
        assert any("too long" in e for e in errs)

    def test_no_colon_format_error(self):
        errs = pp.validate_conventional_header("just a sentence")
        assert any("conventional-commits" in e for e in errs)

    def test_type_enum_violation(self):
        errs = pp.validate_conventional_header(
            "wat: stuff", type_enum=["feat", "fix"]
        )
        assert any("not in allowed enum" in e and "wat" in e for e in errs)

    def test_scope_enum_violation(self):
        errs = pp.validate_conventional_header(
            "fix(rogue): stuff", scope_enum=["ci", "docs"]
        )
        assert any("scope 'rogue' not in allowed enum" in e for e in errs)

    def test_empty_subject_errors(self):
        errs = pp.validate_conventional_header("feat:    ")
        assert any("subject is empty" in e for e in errs)


# ---------------------------------------------------------------------------
# validate_commit_msg_body — pure
# ---------------------------------------------------------------------------
class TestValidateCommitMsgBody:
    def test_empty_input_no_errors(self):
        assert pp.validate_commit_msg_body([]) == []

    def test_only_comments_no_header_no_errors(self):
        assert pp.validate_commit_msg_body(["# comment", "# more"]) == []

    def test_header_only_no_errors(self):
        assert pp.validate_commit_msg_body(["feat: add thing"]) == []

    def test_short_body_with_blank_line_passes(self):
        lines = ["feat: x", "", "Body line."]
        assert pp.validate_commit_msg_body(lines) == []

    def test_long_body_line_is_not_an_error(self):
        lines = ["feat: x", "", "x" * 200]
        assert pp.validate_commit_msg_body(lines) == []

    def test_missing_blank_line_after_header_warns(self):
        # Body line directly after header without blank separator.
        lines = ["feat: x", "Body line."]
        errs = pp.validate_commit_msg_body(lines)
        assert any("body-leading-blank" in e for e in errs)


# ---------------------------------------------------------------------------
# detect_commit_msg_bom — pure (file-bound)
# ---------------------------------------------------------------------------
class TestDetectCommitMsgBom:
    def test_clean_file_returns_none(self, tmp_path):
        f = tmp_path / "msg"
        f.write_bytes(b"feat: clean\n\nbody\n")
        assert pp.detect_commit_msg_bom(f) is None

    def test_utf8_bom_detected(self, tmp_path):
        f = tmp_path / "msg"
        f.write_bytes(b"\xef\xbb\xbffeat: bom\n")
        result = pp.detect_commit_msg_bom(f)
        assert result is not None
        assert "UTF-8 BOM" in result

    def test_utf16_le_bom_detected(self, tmp_path):
        f = tmp_path / "msg"
        f.write_bytes(b"\xff\xfef\x00e\x00")
        result = pp.detect_commit_msg_bom(f)
        assert result is not None
        assert "UTF-16 LE" in result

    def test_utf16_be_bom_detected(self, tmp_path):
        f = tmp_path / "msg"
        f.write_bytes(b"\xfe\xff\x00f\x00e")
        result = pp.detect_commit_msg_bom(f)
        assert result is not None
        assert "UTF-16 BE" in result

    def test_missing_file_returns_none(self, tmp_path):
        ghost = tmp_path / "no-such-file"
        # OSError caught → None.
        assert pp.detect_commit_msg_bom(ghost) is None

    def test_empty_file_returns_none(self, tmp_path):
        f = tmp_path / "msg"
        f.write_bytes(b"")
        assert pp.detect_commit_msg_bom(f) is None


# ---------------------------------------------------------------------------
# main() — orchestrator entry points
# ---------------------------------------------------------------------------
class TestMainOrchestrator:
    def _stub_all_checks(self, monkeypatch, fail_check=None, warn_check=None):
        """Stub every check; everything but `fail_check` / `warn_check` PASSes.

        Both name the check FUNCTION (`"check_conflict"`), not a label.
        ⛔ While the stubs are in place, `subprocess.Popen` raises instead of
        starting a process.
        """
        chosen = {fail_check: pp.Status.FAIL, warn_check: pp.Status.WARN}
        names = stub_checks(
            monkeypatch, pp, lambda n: chosen.get(n, pp.Status.PASS)
        )
        # A name that matches nothing would quietly turn the case into all-pass.
        assert {fail_check, warn_check} - {None} <= set(names)

        def _no_process(*a, **kw):
            raise AssertionError(
                f"main() started a process with every check_* stubbed: "
                f"{a[:1] or kw.get('args')}"
            )

        monkeypatch.setattr(_subprocess, "Popen", _no_process)

    def _stub_repo_root_and_marker(self, monkeypatch, tmp_path):
        """Avoid touching real git state: stub repo-root + marker writers."""
        monkeypatch.setattr(pp, "find_repo_root", lambda: tmp_path)
        monkeypatch.setattr(pp, "write_marker", lambda repo_root: (None, None))
        monkeypatch.setattr(pp, "clear_marker", lambda repo_root: (None, None))
        monkeypatch.setattr(os, "chdir", lambda p: None)

    def test_check_commit_msg_path_short_circuits(self, monkeypatch, tmp_path, capsys, cli_argv):
        # Provide a valid commit-msg file → check_commit_msg_file returns 0.
        f = tmp_path / "msg"
        f.write_text("feat: ok\n", encoding="utf-8")
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        monkeypatch.setattr(pp, "check_commit_msg_file",
                            lambda path, repo_root: 0)
        cli_argv("pr_preflight.py", "--check-commit-msg", str(f))
        assert pp.main() == 0

    @pytest.mark.parametrize(
        "status, want_rc",
        [("PASS", 0), ("SKIP", 0), ("FAIL", 1), ("WARN", 1)],
        ids=["pass", "skip", "fail", "unlistable-range-fails-closed"],
    )
    def test_check_commit_range_exit_codes(self, monkeypatch, tmp_path, cli_argv,
                                           status, want_rc):
        """The CI `commitlint` job's range step: only PASS/SKIP pass. WARN is
        what check_commit_scope_range returns when it cannot list the range,
        and in CI that must not read as success (#4224 A6)."""
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        seen = {}

        def fake(base_ref):
            seen["base"] = base_ref
            return pp.CheckResult("Commit scope", pp.Status[status], "m")

        monkeypatch.setattr(pp, "check_commit_scope_range", fake)
        cli_argv("pr_preflight.py", "--check-commit-range", "--base-ref", "origin/x")
        assert pp.main() == want_rc
        assert seen["base"] == "origin/x"

    def test_check_pr_title_passes_the_pr_number(self, monkeypatch, tmp_path, cli_argv):
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        seen = {}
        monkeypatch.setattr(
            pp, "check_pr_title",
            lambda title, repo_root, pr_number=None: seen.update(n=pr_number) or 0)
        cli_argv("pr_preflight.py", "--check-pr-title=feat: x", "--pr", "4439")
        assert pp.main() == 0
        assert seen["n"] == 4439

    def test_check_pr_title_path_short_circuits(self, monkeypatch, tmp_path, cli_argv):
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        monkeypatch.setattr(pp, "check_pr_title",
                            lambda title, repo_root, pr_number=None: 0)
        cli_argv("pr_preflight.py", "--check-pr-title", "feat: x")
        assert pp.main() == 0

    @pytest.mark.parametrize(
        "kwargs, want_rc",
        [({}, 0),
         ({"warn_check": "check_behind_main"}, 0),
         ({"fail_check": "check_conflict"}, 1)],
        ids=["all-pass", "warn-only", "fail"],
    )
    def test_exit_code_follows_the_report_not_a_flag(
        self, monkeypatch, tmp_path, cli_argv, kwargs, want_rc
    ):
        """#1472 — FAIL ⇒ 1 無條件；WARN ⇒ 0。⛔ 三格都不帶旗標。"""
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        self._stub_all_checks(monkeypatch, **kwargs)
        cli_argv("pr_preflight.py")
        assert pp.main() == want_rc

    def test_a_process_started_outside_the_checks_raises(
        self, monkeypatch, tmp_path, cli_argv
    ):
        """#1953 — a step of `main()` that is not a `check_*` is not stubbed.

        Starting a process from it raises instead of running. The probe calls
        `Popen` itself: probing through `run()` would stay green with the
        tripwire moved up a layer.
        """
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        self._stub_all_checks(monkeypatch)
        monkeypatch.setattr(
            pp.PreflightReport, "print_summary",
            lambda self: _subprocess.Popen(["git", "--version"]),
        )
        cli_argv("pr_preflight.py")
        with pytest.raises(AssertionError, match="started a process"):
            pp.main()

    def test_a_stub_rejects_a_keyword_the_real_check_does_not_take(self, monkeypatch):
        self._stub_all_checks(monkeypatch)
        with pytest.raises(TypeError):
            pp.check_conflict(no_such_parameter_1953=1)

    def test_the_removed_ci_flag_is_rejected(self, monkeypatch, tmp_path, cli_argv, capsys):
        """⛔ `--ci` 已刪（#1472）：加回來不會讓上面三格轉紅。"""
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        self._stub_all_checks(monkeypatch)
        cli_argv("pr_preflight.py", "--ci")
        with pytest.raises(SystemExit) as exc:
            pp.main()
        assert exc.value.code == 2
        # ⛔ 訊息要指名票號，否則 argparse 的通用錯誤同樣是 rc 2。
        assert "1472" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "flags, want_run_precommit",
        [(("--skip-hooks",), False), ((), True)],
        ids=["skip-hooks", "full"],
    )
    def test_local_hooks_is_called_on_both_poles_of_skip_hooks(
        self, monkeypatch, tmp_path, capsys, cli_argv, flags, want_run_precommit
    ):
        """#1811 — `check_local_hooks` is called with or without `--skip-hooks`.

        The flag decides only whether pre-commit runs; without it the run must
        still happen. A FAIL from the check reaches the exit code either way.
        """
        self._stub_repo_root_and_marker(monkeypatch, tmp_path)
        self._stub_all_checks(monkeypatch)

        seen = {}

        def _recording_check(*, run_precommit=True):
            seen["run_precommit"] = run_precommit
            return pp.CheckResult(
                "Local hooks", pp.Status.FAIL, "stubbed-unwired"
            )

        monkeypatch.setattr(pp, "check_local_hooks", _recording_check)

        cli_argv("pr_preflight.py", *flags)
        assert pp.main() == 1
        assert seen == {"run_precommit": want_run_precommit}
        out = capsys.readouterr().out
        assert "Local hooks" in out
        assert "stubbed-unwired" in out


# ---------------------------------------------------------------------------
# check_pass2_trailer_strict — issue #454
# ---------------------------------------------------------------------------
# This is the CI strict-mode gate for Self-Review-Pass-2: trailers. Tests
# stub subprocess.run so no real git state is touched. We rely on git's
# native --format=%(trailers:key=...) parser, so we don't need to test
# case-insensitivity / multi-line folding ourselves — those are git's
# responsibility, and re-asserting them here would only verify our mock.
class TestCheckPass2TrailerStrict:
    @staticmethod
    def _cp(returncode: int = 0, stdout: str = "", stderr: str = ""):
        return _subprocess.CompletedProcess(
            args=[], returncode=returncode, stdout=stdout, stderr=stderr,
        )

    def _stub_subprocess(self, monkeypatch, count_result, log_result=None,
                         diff_result=None):
        """Stub pr_preflight.run() (the helper that wraps subprocess.run with
        uniform timeout / FileNotFoundError handling) with a call sequence.

        First call = `git rev-list --count`; second = `git log --format=...`;
        third = `git diff --name-only` for the doc-only exemption (#3935),
        reached only when no trailer was found. Pass log_result=None to
        verify the second call wasn't reached (used for the empty-range
        SKIP path). Real-git coverage of the exemption lives in
        test_pass2_doc_only_exemption.py.
        """
        calls = {"i": 0}
        results = [count_result] + ([log_result] if log_result is not None else [])
        if diff_result is not None:
            results.append(diff_result)

        def fake_run(cmd, *args, **kwargs):
            i = calls["i"]
            calls["i"] += 1
            if i >= len(results):
                raise AssertionError(
                    f"Unexpected pp.run call #{i + 1}: cmd={cmd}"
                )
            return results[i]

        monkeypatch.setattr(pp, "run", fake_run)
        return calls

    def test_trailer_present_returns_zero(self, monkeypatch, tmp_path):
        """At least one commit in range carries the trailer → exit 0."""
        self._stub_subprocess(
            monkeypatch,
            count_result=self._cp(0, "3\n"),
            log_result=self._cp(0, "dogfood mutated foo(), test_bar caught (✓)\n"),
        )
        assert pp.check_pass2_trailer_strict() == 0

    def test_no_trailer_in_any_commit_fails_with_amend_hint(self, monkeypatch, tmp_path, capsys):
        """Range non-empty but trailer absent → exit 1 + helpful stderr."""
        self._stub_subprocess(
            monkeypatch,
            count_result=self._cp(0, "2\n"),
            log_result=self._cp(0, ""),  # empty stdout = no trailers found
            diff_result=self._cp(0, "scripts/x.py\0docs/a.md\0"),  # not doc-only
        )
        rc = pp.check_pass2_trailer_strict()
        assert rc == 1
        err = capsys.readouterr().err
        assert "Self-Review-Pass-2" in err
        assert "git commit --amend" in err  # actionable recovery hint
        assert "force-with-lease" in err  # safe push variant

    def test_empty_range_skips_with_zero(self, monkeypatch, tmp_path, capsys):
        """No commits in <base>..HEAD → SKIP (exit 0), don't false-fail.

        Catches the case where HEAD is on base or behind it — should be
        caught by check_branch_identity / check_behind_main, not this gate.
        """
        calls = self._stub_subprocess(
            monkeypatch,
            count_result=self._cp(0, "0\n"),
            log_result=None,  # log call must NOT happen
        )
        assert pp.check_pass2_trailer_strict() == 0
        assert calls["i"] == 1, "git log should not be invoked when range is empty"
        out = capsys.readouterr().out
        assert "skipping" in out.lower()

    def test_rev_list_failure_returns_one_with_checkout_hint(self, monkeypatch, tmp_path, capsys):
        """Common CI failure: an `actions/checkout` shallow clone makes
        origin/main unresolvable. Error message must point at fetch-depth: 0.
        """
        self._stub_subprocess(
            monkeypatch,
            count_result=self._cp(
                128, "",
                "fatal: ambiguous argument 'origin/main..HEAD': "
                "unknown revision or path not in the working tree.",
            ),
            log_result=None,  # log call must NOT happen if rev-list failed
        )
        rc = pp.check_pass2_trailer_strict()
        assert rc == 1
        err = capsys.readouterr().err
        assert "fetch-depth: 0" in err  # actionable CI guidance
        assert "actions/checkout" in err

    def test_log_failure_returns_one(self, monkeypatch, tmp_path, capsys):
        """Less common: rev-list succeeds but log fails (e.g. corrupt repo).
        Still surface the underlying git error."""
        self._stub_subprocess(
            monkeypatch,
            count_result=self._cp(0, "1\n"),
            log_result=self._cp(128, "", "fatal: bad revision"),
        )
        rc = pp.check_pass2_trailer_strict()
        assert rc == 1
        err = capsys.readouterr().err
        assert "git log" in err
        assert "bad revision" in err

    def test_custom_base_ref_threaded_through(self, monkeypatch, tmp_path):
        """The base_ref kwarg must reach the git commands (so the workflow
        can pass origin/<base_branch> from pull_request.base.ref)."""
        captured_cmds = []

        def fake_run(cmd, *args, **kwargs):
            captured_cmds.append(cmd)
            return self._cp(0, "1\n" if len(captured_cmds) == 1 else "trailer\n")

        monkeypatch.setattr(pp, "run", fake_run)
        pp.check_pass2_trailer_strict(base_ref="origin/develop")
        # Both git invocations should embed origin/develop, not origin/main.
        assert any("origin/develop..HEAD" in arg for arg in captured_cmds[0])
        assert any("origin/develop..HEAD" in arg for arg in captured_cmds[1])

    def test_git_not_on_path_surfaces_uniform_error(self, monkeypatch, tmp_path, capsys):
        """`pp.run()` collapses FileNotFoundError into rc=127 synthetic
        CompletedProcess. Verify the check surfaces this without crashing."""
        # rc=127 = "command not found" (POSIX convention pp.run encodes).
        self._stub_subprocess(
            monkeypatch,
            count_result=self._cp(127, "", "command not found: git"),
            log_result=None,
        )
        rc = pp.check_pass2_trailer_strict()
        assert rc == 1
        err = capsys.readouterr().err
        assert "git rev-list" in err
        assert "command not found" in err

    def test_cli_flag_dispatches_to_function(self, monkeypatch, tmp_path, cli_argv):
        """`--check-pass2-trailer-strict` short-circuits main() like the
        sibling --check-commit-msg / --check-pr-title fast paths."""
        monkeypatch.setattr(pp, "find_repo_root", lambda: tmp_path)
        monkeypatch.setattr(os, "chdir", lambda p: None)
        called = {"n": 0, "base_ref": None, "head_ref": None}

        def fake_check(base_ref="origin/main", head_ref=None):
            called["n"] += 1
            called["base_ref"] = base_ref
            called["head_ref"] = head_ref
            return 0

        monkeypatch.setattr(pp, "check_pass2_trailer_strict", fake_check)
        cli_argv("pr_preflight.py", "--check-pass2-trailer-strict",
                 "--base-ref", "origin/release-2.9", "--head-ref", "renovate/x")
        assert pp.main() == 0
        assert called["n"] == 1
        assert called["base_ref"] == "origin/release-2.9"
        assert called["head_ref"] == "renovate/x"
