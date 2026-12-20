"""Unit tests for check_unpinned_deps.py (#1158).

Regression target: `pip install <pkg>` / `go install <mod>@latest` with no
version tracks *latest* on every CI run — the schemathesis `filter_too_much`
seed-flake was one of ~24 such sites. This gate blocks a NEW unpinned install
from silently reintroducing that drift class.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest


import check_unpinned_deps as gate  # noqa: E402
import _lint_exemptions  # noqa: E402


def _write(tmp_path: Path, name: str, content: str) -> Path:
    f = tmp_path / name
    f.write_text(content, encoding="utf-8")
    return f


class TestLiveRepoIsClean:
    def test_real_repo_has_no_unpinned_installs(self):
        """The shipped CI/build files must have no unpinned pip/go/npm install.

        Failure here means someone reintroduced the #1158 drift pattern (or a
        new one) without pinning it or baselining it — the regression target.
        """
        root = gate._repo_root()
        findings = gate.scan_repo(
            root, _lint_exemptions.LintExemptions("unpinned-deps", scope="full", root=root))
        assert findings == [], "unpinned installs found:\n" + "\n".join(
            f"  {f.file}:{f.lineno} [{f.kind}] {f.detail}" for f in findings
        )


class TestTargetFiles:
    def test_local_composite_actions_are_scanned(self, tmp_path):
        """A `run:` step in a local composite action runs inside the workflow
        that uses it, so its installs are in scope like the workflow's own."""
        act = tmp_path / ".github" / "actions" / "x"
        act.mkdir(parents=True)
        (act / "action.yml").write_text(
            "runs:\n  using: composite\n  steps:\n    - run: pip install pyyaml\n"
            "      shell: bash\n", encoding="utf-8")
        assert act / "action.yml" in gate._target_files(tmp_path)
        assert [f.kind for f in gate.scan_repo(tmp_path)] == ["pip"]


class TestPipDetection:
    def test_constraint_file_pins_everything(self):
        assert gate._pip_unpinned(" pyyaml -c requirements/ci-constraints.txt") == []

    def test_requirements_file_ok(self):
        assert gate._pip_unpinned(" -r tests/contract/requirements.txt") == []

    def test_double_equals_ok(self):
        assert gate._pip_unpinned(" --quiet 'bandit==1.9.4'") == []

    def test_upgrade_pip_self_flagged(self):
        assert gate._pip_unpinned(" --upgrade pip") == ["pip"]
        assert gate._pip_unpinned(" --quiet -U pip") == ["pip"]
        assert gate._pip_unpinned(" --upgrade 'pip==26.0'") == []

    def test_bare_package_flagged(self):
        assert gate._pip_unpinned(" pyyaml") == ["pyyaml"]
        assert "requests" in gate._pip_unpinned(" requests flask")

    def test_stops_at_shell_operator(self):
        # only the pip command counts, not a following `&& something`
        assert gate._pip_unpinned(" --no-cache-dir 'pip==26.0' && echo done") == []

    def test_trailing_shell_comment_not_tokenized(self):
        # a pinned install with a trailing `# comment` must not tokenize the
        # comment words as unpinned packages (CodeRabbit #1166) …
        assert gate._pip_unpinned(" foo==1.0  # pin for reproducibility") == []
        # … while an unpinned package before a comment is still caught
        assert gate._pip_unpinned(" foo  # note") == ["foo"]


class TestGoDetection:
    def test_latest_flagged(self):
        assert gate._GO_RE.search("go install github.com/swaggo/swag/cmd/swag@latest")

    def test_pinned_semver_not_flagged(self):
        assert not gate._GO_RE.search("go install github.com/swaggo/swag/cmd/swag@v1.16.6")

    def test_pinned_pseudo_version_not_flagged(self):
        assert not gate._GO_RE.search(
            "go install golang.org/x/perf/cmd/benchstat@v0.0.0-20260709024250-82a0b07e230d"
        )

    def test_go_run_latest_flagged(self):
        assert gate._GO_RE.search('go run "github.com/swaggo/swag/cmd/swag@latest" init')

    def test_go_run_pinned_not_flagged(self):
        assert not gate._GO_RE.search("go run github.com/swaggo/swag/cmd/swag@v1.16.6 init")

    def test_version_from_a_variable_flagged(self):
        # #4967: what a variable holds is not checked, so it is no pin
        assert gate._GO_RE.search('go run "github.com/swaggo/swag/cmd/swag@${SWAG_VERSION}" init')
        assert gate._GO_RE.search("go install example.com/tool@$V")

    def test_go_run_of_a_local_package_not_flagged(self):
        assert not gate._GO_RE.search("go run ./cmd/gen-error-contract --check")


class TestOpsScriptsGoOnly:
    """scripts/ops/*.sh are read for go installs alone (#4967): their pip
    lines are hint text, never flagged."""

    def test_ops_script_go_checked_pip_not(self, tmp_path):
        ops = tmp_path / "scripts" / "ops"
        ops.mkdir(parents=True)
        (ops / "gen.sh").write_text(
            'go run "example.com/tool@${V}" init\n'
            'echo "pip install mkdocs-material"\n'
            "npm install -g something\n",
            encoding="utf-8")
        assert ops / "gen.sh" in gate._target_files(tmp_path)
        assert [f.kind for f in gate.scan_repo(tmp_path)] == ["go"]

    def test_other_scripts_not_read(self, tmp_path):
        tools = tmp_path / "scripts" / "tools"
        tools.mkdir(parents=True)
        (tools / "x.sh").write_text("go install example.com/tool@latest\n", encoding="utf-8")
        assert gate.scan_repo(tmp_path) == []


class TestNpmDetection:
    # _npm_unpinned receives the text AFTER the install/i/add keyword
    # (the `rest` group of _NPM_RE), matching the real call site.
    def test_unpinned_global_flagged(self):
        assert gate._npm_unpinned(" -g some-cli") == ["some-cli"]

    def test_unpinned_scoped_flagged(self):
        # a leading @scope is not a version
        assert gate._npm_unpinned(" --save-dev @commitlint/cli") == ["@commitlint/cli"]

    def test_versioned_ok(self):
        assert gate._npm_unpinned(" -g @mermaid-js/mermaid-cli@11.2.0") == []

    def test_bare_install_uses_lockfile(self):
        assert gate._npm_unpinned(" ") == []


class TestScanFileCatchesViolations:
    def test_workflow_with_unpinned_installs(self, tmp_path):
        f = _write(
            tmp_path,
            "w.yml",
            "jobs:\n  x:\n    steps:\n"
            "      - run: pip install requests\n"
            "      - run: go install example.com/x/tool@latest\n"
            "      - run: npm install -g some-cli\n",
        )
        kinds = {fi.kind for fi in gate.scan_file(f, tmp_path)}
        assert kinds == {"pip", "go", "npm"}


class TestChainedAndContinuation:
    def test_second_chained_install_not_hidden(self, tmp_path):
        # a pinned first install must not shield an unpinned second (idiomatic
        # in Dockerfiles: `RUN pip install A && pip install B`)
        f = _write(tmp_path, "Dockerfile",
                   "RUN pip install foo==1.0 && pip install bar\n")
        found = gate.scan_file(f, tmp_path)
        assert [x.detail for x in found] == ["unpinned package(s): bar"]

    def test_backslash_continuation_packages_caught(self, tmp_path):
        f = _write(tmp_path, "Dockerfile",
                   "RUN pip install \\\n    flask requests\n")
        bad = {p for x in gate.scan_file(f, tmp_path) for p in x.detail.split(": ")[1].split(", ")}
        assert {"flask", "requests"} <= bad

    def test_backslash_continuation_constraint_not_false_flagged(self, tmp_path):
        # `-c` on the continuation line must count — no false positive on a
        # correctly pinned multi-line install (would otherwise red a valid PR)
        f = _write(tmp_path, "w.yml",
                   "        run: pip install requests \\\n"
                   "          -c requirements/ci-constraints.txt\n")
        assert gate.scan_file(f, tmp_path) == []


class TestComments:
    def test_whole_line_and_makefile_at_comments_skipped(self, tmp_path):
        f = _write(
            tmp_path,
            "Makefile",
            "\t@# 依賴：pip install mkdocs-material\n"
            "# go install example.com/tool@latest\n",
        )
        assert gate.scan_file(f, tmp_path) == []


def _ex(path, match):
    return _lint_exemptions.Exemption(lint="unpinned-deps", path=path,
                                      reason="a reviewed reason", match=match)


class TestExemptions:
    """#4941: exceptions live in lint-exemptions.toml, read through
    LintExemptions, not in a list inside this lint."""

    def test_an_entry_excuses_the_finding_on_its_line_only(self, tmp_path):
        f = _write(tmp_path, "Makefile",
                   "\tnpm install -g foo\n\tnpm install -g bar\n")
        ex = _lint_exemptions.LintExemptions(
            "unpinned-deps", scope="full", entries=[_ex("Makefile", "-g foo")])
        left = gate.scan_file(f, tmp_path, ex)
        assert [x.line for x in left] == ["npm install -g bar"]
        assert [e.match for e in ex.used] == ["-g foo"]

    def test_text_on_a_line_without_a_finding_excuses_nothing(self, tmp_path):
        """The entry is consulted per finding: a line that merely contains the
        text, with no unpinned install on it, does not use it up."""
        f = _write(tmp_path, "Makefile",
                   "\techo foo\n\tpip install -c c.txt foo\n")
        ex = _lint_exemptions.LintExemptions(
            "unpinned-deps", scope="full", entries=[_ex("Makefile", "foo")])
        assert gate.scan_file(f, tmp_path, ex) == []
        assert [e.match for e in ex.unmatched(["Makefile"])] == ["foo"]

    def test_an_entry_for_another_file_does_not_apply(self, tmp_path):
        f = _write(tmp_path, "Makefile", "\tnpm install -g foo\n")
        ex = _lint_exemptions.LintExemptions(
            "unpinned-deps", scope="full", entries=[_ex("other/Makefile", "-g foo")])
        assert len(gate.scan_file(f, tmp_path, ex)) == 1

    def test_a_whole_file_entry_is_refused(self):
        with pytest.raises(_lint_exemptions.ExemptionFileError):
            _lint_exemptions.LintExemptions(
                "unpinned-deps", scope="full", entries=[_ex("Makefile", None)])

    def test_every_live_entry_is_used_and_in_scope(self):
        """The real file: each unpinned-deps entry excuses a finding today and
        names a file this lint reads."""
        root = gate._repo_root()
        ex = _lint_exemptions.LintExemptions("unpinned-deps", scope="full", root=root)
        assert gate.scan_repo(root, ex) == []
        targets = [p.relative_to(root).as_posix() for p in gate._target_files(root)]
        assert ex.unmatched(targets) == []
        assert ex.used, "no unpinned-deps entry in lint-exemptions.toml"
        assert all(gate.in_exemption_scope(e.path) for e in ex.used)


class TestMainExemptions:
    def test_a_stale_entry_fails_ci(self, tmp_path, monkeypatch, capsys):
        (tmp_path / ".github").mkdir()
        _write(tmp_path, "Makefile", "x:\n\techo ok\n")
        (tmp_path / "lint-exemptions.toml").write_text(
            '[[exemption]]\nlint = "unpinned-deps"\npath = "Makefile"\n'
            'match = "echo ok"\nreason = "a reviewed reason"\n', encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["check_unpinned_deps", "--root", str(tmp_path), "--ci"])
        assert gate.main() == 1
        assert "no longer match any finding" in capsys.readouterr().out

    def test_a_stale_entry_is_advisory_without_ci(self, tmp_path, monkeypatch, capsys):
        # Same contract as findings: without --ci the run reports and exits 0.
        (tmp_path / ".github").mkdir()
        _write(tmp_path, "Makefile", "x:\n\techo ok\n")
        (tmp_path / "lint-exemptions.toml").write_text(
            '[[exemption]]\nlint = "unpinned-deps"\npath = "Makefile"\n'
            'match = "echo ok"\nreason = "a reviewed reason"\n', encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["check_unpinned_deps", "--root", str(tmp_path)])
        assert gate.main() == 0
        assert "no longer match any finding" in capsys.readouterr().out

    def test_a_makefile_make_cannot_read_is_rc_2(self, tmp_path, monkeypatch, capsys):
        """The Makefile's files are make's answer (#5021); no answer is not a
        clean tree."""
        (tmp_path / ".github").mkdir()
        _write(tmp_path, "Makefile", "\techo ok\n")  # a recipe before any target
        (tmp_path / "lint-exemptions.toml").write_text("", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["check_unpinned_deps", "--root", str(tmp_path), "--ci"])
        assert gate.main() == 2
        assert "recipe commences before first target" in capsys.readouterr().err

    def test_an_unreadable_exemption_file_is_rc_2(self, tmp_path, monkeypatch):
        (tmp_path / ".github").mkdir()
        _write(tmp_path, "Makefile", "x:\n\techo ok\n")
        (tmp_path / "lint-exemptions.toml").write_text("not = [toml", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["check_unpinned_deps", "--root", str(tmp_path), "--ci"])
        assert gate.main() == 2
