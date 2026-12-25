"""Tests for check_orphan_lint.py — orphan / dead-lint detector (#717)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_TOOLS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint")
sys.path.insert(0, _TOOLS_DIR)

import check_orphan_lint as ol  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# find_orphans — the core decision
# ---------------------------------------------------------------------------
class TestFindOrphans:
    """A check is orphan iff its filename is absent from the runner corpus."""

    def test_wired_check_passes(self):
        corpus = "entry: python3 scripts/tools/lint/check_foo.py --ci\n"
        assert ol.find_orphans(["check_foo.py"], corpus) == []

    def test_orphan_check_flagged(self):
        corpus = "entry: python3 scripts/tools/lint/check_other.py --ci\n"
        assert ol.find_orphans(["check_foo.py"], corpus) == ["check_foo.py"]

    def test_dogfood_unregistered_stub_is_caught(self):
        """AC dogfood: an unregistered check_xxx_stub.py must be flagged."""
        corpus = "nothing references the stub here"
        orphans = ol.find_orphans(
            ["check_xxx_stub.py", "check_wired.py"],
            corpus + " check_wired.py ")
        assert orphans == ["check_xxx_stub.py"]

    def test_allowlist_suppresses_orphan(self):
        corpus = "no references at all"
        allow = {"check_manual_only.py": "manual forensic tool (#NNN)"}
        assert ol.find_orphans(["check_manual_only.py"], corpus, allow) == []

    def test_allowlist_does_not_hide_other_orphans(self):
        corpus = ""
        allow = {"check_manual_only.py": "ok"}
        orphans = ol.find_orphans(
            ["check_manual_only.py", "check_real_orphan.py"], corpus, allow)
        assert orphans == ["check_real_orphan.py"]

    def test_result_is_sorted_subset_of_input(self):
        corpus = ""
        out = ol.find_orphans(["check_b.py", "check_a.py"], corpus)
        assert out == ["check_b.py", "check_a.py"]  # preserves input order

    def test_longer_name_does_not_mask_shorter(self):
        """A reference to disable_check_foo.py must NOT rescue check_foo.py."""
        corpus = "entry: scripts/tools/lint/disable_check_foo.py --ci\n"
        assert ol.find_orphans(["check_foo.py"], corpus) == ["check_foo.py"]

    def test_underscore_prefix_does_not_mask(self):
        corpus = "run old_check_foo.py\n"
        assert ol.find_orphans(["check_foo.py"], corpus) == ["check_foo.py"]

    def test_pyc_bytecode_does_not_mask(self):
        corpus = "stale: check_foo.pyc\n"
        assert ol.find_orphans(["check_foo.py"], corpus) == ["check_foo.py"]

    def test_real_path_reference_still_matches(self):
        """Genuine path/quote/colon-delimited references must still rescue."""
        for ref in ("scripts/tools/lint/check_foo.py --ci",
                    '"check_foo.py"', "check_foo.py:", "- check_foo.py\n"):
            assert ol.find_orphans(["check_foo.py"], ref) == [], ref


# ---------------------------------------------------------------------------
# find_check_lints — glob scope
# ---------------------------------------------------------------------------
class TestFindCheckLints:
    """Only check_*.py are candidates; helpers (_-prefixed) are excluded."""

    def test_globs_only_check_prefix(self, tmp_path):
        (tmp_path / "check_alpha.py").write_text("", encoding="utf-8")
        (tmp_path / "check_beta.py").write_text("", encoding="utf-8")
        (tmp_path / "_lint_helpers.py").write_text("", encoding="utf-8")
        (tmp_path / "_version_patterns.py").write_text("", encoding="utf-8")
        (tmp_path / "lint_jsx_babel.py").write_text("", encoding="utf-8")
        (tmp_path / "check_gamma.sh").write_text("", encoding="utf-8")
        assert ol.find_check_lints(tmp_path) == [
            "check_alpha.py", "check_beta.py"]


# ---------------------------------------------------------------------------
# gather_referencers — runner corpus boundary
# ---------------------------------------------------------------------------
class TestGatherReferencers:
    """The lint/ dir must NOT count as a referencer (prose cross-refs)."""

    def _scaffold(self, root: Path) -> Path:
        lint_dir = root / "scripts" / "tools" / "lint"
        lint_dir.mkdir(parents=True)
        (root / "scripts" / "tools" / "validate_all.py").write_text(
            "TOOLS = []\n", encoding="utf-8")
        (root / ".pre-commit-config.yaml").write_text("repos: []\n",
                                                      encoding="utf-8")
        (root / "Makefile").write_text("all:\n", encoding="utf-8")
        wf = root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "ci.yml").write_text("name: ci\n", encoding="utf-8")
        return lint_dir

    def test_lint_dir_excluded_from_referencers(self, tmp_path):
        lint_dir = self._scaffold(tmp_path)
        # A lint file that mentions another check in prose — must NOT be a referencer.
        (lint_dir / "check_a.py").write_text(
            '"""see check_b.py for details"""\n', encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        refs = ol.gather_referencers(tmp_path, lint_dir)
        assert all(p.parent != lint_dir for p in refs)

    def test_dx_sibling_counts_as_referencer(self, tmp_path):
        lint_dir = self._scaffold(tmp_path)
        dx = tmp_path / "scripts" / "tools" / "dx"
        dx.mkdir(parents=True)
        (dx / "pr_preflight.py").write_text(
            "run('check_a.py')\n", encoding="utf-8")
        refs = ol.gather_referencers(tmp_path, lint_dir)
        assert (dx / "pr_preflight.py") in refs

    def test_prose_mention_in_lint_does_not_rescue_orphan(self, tmp_path):
        """End-to-end: a check referenced ONLY by another lint's prose is orphan."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text(
            '"""invokes check_a.py conceptually"""\n', encoding="utf-8")
        refs = ol.gather_referencers(tmp_path, lint_dir)
        corpus = ol.read_corpus(refs)
        checks = ol.find_check_lints(lint_dir)
        assert "check_a.py" in ol.find_orphans(checks, corpus)

    # ── #1492: registry membership is not execution ──────────────────

    def _registry(self, tmp_path, keys):
        rows = ", ".join(f'("{k}", "lint/check_{k}.py", [], "x")' for k in keys)
        (tmp_path / "scripts" / "tools" / "validate_all.py").write_text(
            f"TOOLS = [{rows}]\n", encoding="utf-8")

    def _orphans(self, tmp_path, lint_dir):
        refs = ol.gather_referencers(tmp_path, lint_dir)
        corpus = ol.read_corpus(refs)
        reachable = ol.registry_reachable(tmp_path, refs)
        return ol.find_orphans(ol.find_check_lints(lint_dir), corpus, None, reachable)

    def test_registry_membership_alone_does_not_rescue(self, tmp_path):
        """The #1492 defect: a TOOLS row that no caller selects is dead."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a"])
        refs = ol.gather_referencers(tmp_path, lint_dir)
        assert all(p.name != "validate_all.py" for p in refs), refs
        assert self._orphans(tmp_path, lint_dir) == ["check_a.py"]

    def test_only_list_selects_the_row(self, tmp_path):
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        (tmp_path / "Makefile").write_text(
            "lint-docs:\n\t@python3 ./scripts/tools/validate_all.py --only a --ci\n",
            encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_b.py"]

    def test_only_list_across_a_backslash_continuation(self, tmp_path):
        """The real Makefile spreads --only over a continued line. Two keys,
        one selected: a scanner that lost the continuation would see no
        --only, call the line bare and rescue BOTH (blind review: the
        one-key version of this test passed under that mutation)."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        (tmp_path / "Makefile").write_text(
            "lint-docs:\n\t@python3 ./scripts/tools/validate_all.py \\\n"
            "\t\t--only versions,a \\\n\t\t$(ARGS)\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_b.py"]

    def test_backslash_continuation_whose_line_is_not_an_option(self, tmp_path):
        """Re-review: the option-line glue also captures `\t\t--only …`, so
        the row above no longer proves the backslash join. Here the
        continued line is the VALUE (`versions,a`) — only the join sees
        `--only versions,a`; without it the call is `--only` with no
        parsable list → reaches nothing → both rows orphan."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        (tmp_path / "Makefile").write_text(
            "lint-docs:\n\t@python3 ./scripts/tools/validate_all.py --only \\\n"
            "\t\tversions,a --ci\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_b.py"]

    def test_skip_is_subtracted_from_only_as_the_runner_does(self, tmp_path):
        """Re-review: `validate_all` runs `--only` minus `--skip`
        (`n in chosen and n not in skip_set`); the #1620 entry deferred
        exactly this shape to #1492. `--only a,b --skip b` runs only a."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        (tmp_path / "Makefile").write_text(
            "lint-docs:\n\t@python3 ./scripts/tools/validate_all.py "
            "--only a,b --skip b --ci\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_b.py"]

    def test_a_following_yaml_list_item_is_not_an_option_continuation(
            self, tmp_path):
        """Re-review: a zero-flag call followed by the next step's
        `- name:` line must stay fail-closed — gluing that line as args
        made the call look flagged-but-bare and rescued every row."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        wf = tmp_path / ".github" / "workflows" / "ci.yml"
        wf.write_text("    - run: |\n        python scripts/tools/validate_all.py\n"
                      "    - name: next step\n      run: echo done\n",
                      encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_a.py", "check_b.py"]

    def test_yaml_block_lists_one_flag_per_line(self, tmp_path):
        """A `run: >-` / `|` block puts --only on its own line with no
        backslash; treating that as a bare call would rescue every row."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        wf = tmp_path / ".github" / "workflows" / "ci.yml"
        wf.write_text("run: >-\n  python scripts/tools/validate_all.py\n"
                      "  --only a\n  --ci\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_b.py"]

    def test_skip_list_reaches_everything_else(self, tmp_path):
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        (tmp_path / "Makefile").write_text(
            "x:\n\t@python3 ./scripts/tools/validate_all.py --skip a --ci\n",
            encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_a.py"]

    def test_quoted_and_hyphenated_only_values(self, tmp_path):
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        (lint_dir / "check_b.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a", "b"])
        (tmp_path / "Makefile").write_text(
            'x:\n\t@python3 ./scripts/tools/validate_all.py --only="a,cli-x" --ci\n',
            encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_b.py"]

    def test_prefixed_usage_line_in_a_sibling_docstring_is_not_a_call(self, tmp_path):
        """`python3 scripts/tools/validate_all.py --ci` inside a dx script's
        docstring, or after a trailing `#`, has the invocation shape but is
        not executed; counting it bare would rescue every row."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a"])
        dx = tmp_path / "scripts" / "tools" / "dx"
        dx.mkdir(parents=True)
        (dx / "tool.py").write_text(
            '"""Usage:\n    python3 scripts/tools/validate_all.py --ci\n"""\n'
            "x = 1  # python3 scripts/tools/validate_all.py --ci\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_a.py"]

    def test_call_with_no_flags_at_all_is_fail_closed(self, tmp_path):
        """No known caller runs validate_all.py with zero flags; an empty
        argument list is more likely a truncated capture than a run."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a"])
        (tmp_path / "Makefile").write_text(
            "x:\n\t@python3 ./scripts/tools/validate_all.py\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_a.py"]

    def test_bare_caller_reaches_every_row(self, tmp_path):
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a"])
        wf = tmp_path / ".github" / "workflows" / "ci.yml"
        wf.write_text("run: python scripts/tools/validate_all.py --ci\n", encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == []

    def test_prose_and_comment_mentions_are_not_calls(self, tmp_path):
        """A YAML job name, a comment, or a docstring usage line that says
        validate_all.py must not count as a bare (reach-everything) caller."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a"])
        wf = tmp_path / ".github" / "workflows" / "ci.yml"
        wf.write_text("name: Drift Detection (validate_all.py)\n"
                      "# python3 scripts/tools/validate_all.py --ci\n", encoding="utf-8")
        dx = tmp_path / "scripts" / "tools" / "dx"
        dx.mkdir(parents=True)
        (dx / "tool.py").write_text('"""usage: validate_all.py --ci"""\n', encoding="utf-8")
        assert self._orphans(tmp_path, lint_dir) == ["check_a.py"]

    def test_registry_only_orphan_is_named_as_such(self, tmp_path, capsys, monkeypatch):
        """The report says WHY: in TOOLS under key 'a', selected by nobody."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        self._registry(tmp_path, ["a"])
        monkeypatch.setattr(ol.Path, "resolve", lambda self_: self_, raising=False)
        # drive main() against the scaffold by pointing __file__ under it
        fake = tmp_path / "scripts" / "tools" / "lint" / "check_orphan_lint.py"
        monkeypatch.setattr(ol, "__file__", str(fake))
        monkeypatch.setattr("sys.argv", ["check_orphan_lint.py", "--ci"])
        monkeypatch.setattr(ol, "git_index", lambda root: [])  # the scaffold is no git repo
        (tmp_path / "lint-exemptions.toml").write_text("", encoding="utf-8")
        rc = ol.main()
        out = capsys.readouterr().out
        assert rc == 1
        assert "check_frontmatter_versions" not in out
        assert "as 'a'" in out and "registry membership is not execution" in out

    def test_exemption_for_a_no_longer_executable_script_is_stale(
            self, tmp_path, capsys, monkeypatch):
        """An exempted script that lost its shebang and exec bit is no
        finding; its entry must be reported stale, not pass silently."""
        self._scaffold(tmp_path)
        self._registry(tmp_path, [])
        manual = tmp_path / "scripts" / "ops" / "manual.sh"
        manual.parent.mkdir(parents=True, exist_ok=True)
        manual.write_text("echo hi\n", encoding="utf-8")
        (tmp_path / "lint-exemptions.toml").write_text(
            '[[exemption]]\nlint = "orphan-lint"\npath = "scripts/ops/manual.sh"\n'
            'reason = "run by hand"\n', encoding="utf-8")
        monkeypatch.setattr(ol.Path, "resolve", lambda self_: self_, raising=False)
        fake = tmp_path / "scripts" / "tools" / "lint" / "check_orphan_lint.py"
        monkeypatch.setattr(ol, "__file__", str(fake))
        monkeypatch.setattr("sys.argv", ["check_orphan_lint.py", "--ci"])
        monkeypatch.setattr(ol, "git_index",
                            lambda root: [("100644", "scripts/ops/manual.sh")])
        rc = ol.main()
        out = capsys.readouterr().out
        assert rc == 1, out
        assert "no longer match" in out and "scripts/ops/manual.sh" in out

    def test_skips_venv_and_vendored_trees(self, tmp_path):
        """A check_*.py name appearing inside scripts/.venv or node_modules must
        NOT be scanned (local-dev dependency-black-hole guard)."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        for blackhole in (".venv", "venv", "node_modules", "__pycache__"):
            d = tmp_path / "scripts" / blackhole / "pkg"
            d.mkdir(parents=True)
            (d / "vendored.py").write_text("check_a.py\n", encoding="utf-8")
        refs = ol.gather_referencers(tmp_path, lint_dir)
        assert all(not (ol._SKIP_DIRS & set(p.parts)) for p in refs)
        # check_a is referenced ONLY inside the black holes → still orphan
        assert ol.find_orphans(["check_a.py"], ol.read_corpus(refs)) == \
            ["check_a.py"]

    @pytest.mark.parametrize(
        "root_parts", [("venv", "repo"), ("plain",)],
        ids=["under-venv", "plain"])
    def test_checkout_path_does_not_decide_skip(self, tmp_path, root_parts):
        """A repo checked out under a dir named like a black hole (e.g.
        ``.../venv/repo/``) keeps its scripts/ runners (#1810)."""
        root = tmp_path.joinpath(*root_parts)
        lint_dir = self._scaffold(root)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        dx = root / "scripts" / "tools" / "dx"
        dx.mkdir(parents=True)
        (dx / "runner.py").write_text("run('check_a.py')\n", encoding="utf-8")
        refs = ol.gather_referencers(root, lint_dir)
        assert (dx / "runner.py") in refs
        assert ol.find_orphans(["check_a.py"], ol.read_corpus(refs)) == []

    def test_gitlab_ci_reference_rescues(self, tmp_path):
        """A lint wired only into GitLab CI must not be false-flagged."""
        lint_dir = self._scaffold(tmp_path)
        (lint_dir / "check_a.py").write_text("", encoding="utf-8")
        gl = tmp_path / ".gitlab" / "ci"
        gl.mkdir(parents=True)
        (gl / "lint.gitlab-ci.yml").write_text(
            "lint:\n  script: python3 scripts/tools/lint/check_a.py --ci\n",
            encoding="utf-8")
        refs = ol.gather_referencers(tmp_path, lint_dir)
        assert ol.find_orphans(["check_a.py"], ol.read_corpus(refs)) == []


# ---------------------------------------------------------------------------
# Real-repo integration — the wired repo must be clean
# ---------------------------------------------------------------------------
class TestRealRepo:
    """Against the actual tree, every lint is wired → exit 0."""

    def test_repo_is_clean(self):
        script = _REPO_ROOT / "scripts" / "tools" / "lint" / "check_orphan_lint.py"
        result = subprocess.run(
            [sys.executable, str(script), "--ci"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60, cwd=str(_REPO_ROOT),
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_dogfood_planted_stub_in_scaffold(self, tmp_path):
        """AC dogfood, xdist-safe: plant an unwired check_xxx_stub.py into a
        scaffolded tmp repo (NOT the shared real lint dir — that would race a
        concurrent test_repo_is_clean under pytest -n auto) and assert the full
        gather_referencers→find_orphans path flags it, while a wired sibling
        passes."""
        lint_dir = tmp_path / "scripts" / "tools" / "lint"
        lint_dir.mkdir(parents=True)
        (tmp_path / ".pre-commit-config.yaml").write_text(
            "entry: scripts/tools/lint/check_wired.py --ci\n", encoding="utf-8")
        (tmp_path / "scripts" / "tools" / "validate_all.py").write_text(
            "TOOLS = []\n", encoding="utf-8")
        (lint_dir / "check_wired.py").write_text("", encoding="utf-8")
        (lint_dir / "check_xxx_stub.py").write_text(
            "# unwired stub\n", encoding="utf-8")

        refs = ol.gather_referencers(tmp_path, lint_dir)
        corpus = ol.read_corpus(refs)
        orphans = ol.find_orphans(ol.find_check_lints(lint_dir), corpus)
        assert orphans == ["check_xxx_stub.py"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))


# ---------------------------------------------------------------------------
# lint_shell_calls — a lint shell script that runs a check as a step (#4918)
# ---------------------------------------------------------------------------
class TestLintShellCalls:
    def test_a_lint_shell_step_wires_the_check(self, tmp_path):
        (tmp_path / "strict.sh").write_text(
            "set -e\npython3 scripts/tools/lint/check_a.py site || rc=$?\n",
            encoding="utf-8")
        corpus = ol.lint_shell_calls(tmp_path)
        assert ol.find_orphans(["check_a.py"], corpus) == []

    def test_a_comment_in_a_lint_shell_script_does_not(self, tmp_path):
        (tmp_path / "strict.sh").write_text(
            "# see check_a.py\necho hi  # check_a.py too\n", encoding="utf-8")
        corpus = ol.lint_shell_calls(tmp_path)
        assert ol.find_orphans(["check_a.py"], corpus) == ["check_a.py"]

    def test_a_lint_python_file_still_does_not(self, tmp_path):
        (tmp_path / "check_b.py").write_text(
            "subprocess.run(['check_a.py'])\n", encoding="utf-8")
        assert ol.lint_shell_calls(tmp_path) == ""


# ---------------------------------------------------------------------------
# Every executable under scripts/ has a runner (#5021)
# ---------------------------------------------------------------------------
def _scaffold(tmp_path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return sorted(files)


def _orphans(tmp_path, files: dict[str, str], modes: dict[str, str] | None = None):
    tracked = _scaffold(tmp_path, files)
    entries = [((modes or {}).get(rel, "100644"), rel) for rel in tracked]
    scripts = ol.executable_scripts(entries, tmp_path)
    wanted = {k for rel in scripts for k in ol.script_keys(rel)}
    index = ol.build_reference_index(tmp_path, tracked, wanted)
    return ol.find_orphan_scripts(scripts, index)


class TestExecutableScripts:
    def test_exec_bit_or_shebang_makes_an_executable(self, tmp_path):
        tracked = _scaffold(tmp_path, {
            "scripts/ops/a.sh": "#!/bin/bash\n",
            "scripts/ops/b.py": "#!/usr/bin/env python3\n",
            "scripts/ops/run.bat": "@echo off\n",
            "scripts/ops/_lib.py": "x = 1\n",
            "scripts/ops/data.json": "{}\n",
            "tests/t.sh": "#!/bin/bash\n",
        })
        entries = [("100755" if r.endswith(".bat") else "100644", r) for r in tracked]
        assert ol.executable_scripts(entries, tmp_path) == [
            "scripts/ops/a.sh", "scripts/ops/b.py", "scripts/ops/run.bat"]


class TestOrphanScripts:
    def test_planted_runnerless_script_is_red(self, tmp_path):
        assert _orphans(tmp_path, {
            "Makefile": "x:\n\tbash scripts/ops/wired.sh\n",
            "scripts/ops/wired.sh": "#!/bin/bash\n",
            "scripts/ops/planted.sh": "#!/bin/bash\n",
        }) == ["scripts/ops/planted.sh"]

    @pytest.mark.parametrize("runner, text", [
        ("Makefile", "x:\n\tbash scripts/ops/s.sh\n"),
        (".pre-commit-config.yaml", "entry: bash scripts/ops/s.sh\n"),
        (".github/workflows/w.yml", "run: ./scripts/ops/s.sh --ci\n"),
        (".github/actions/a/action.yml", "run: bash $GITHUB_WORKSPACE/scripts/ops/s.sh\n"),
        (".claude/settings.json", '{"command": "bash \\"$CLAUDE_PROJECT_DIR\\"/scripts/ops/s.sh"}'),
        ("scripts/other.sh", "source \"$(dirname \"$0\")/ops/s.sh\"\n"),
        ("scripts/tools/run.bat", '"%~dp0../ops/s.sh"\n'),
        ("scripts/ops/run.bat", '"%~dp0/s.sh"\n'),
        ("scripts/ops/run.bat", '"%~dp0s.sh"\n'),   # %~dp0: the batch file's own directory
        ("components/x/Dockerfile", "COPY scripts/ops/s.sh /app/\n"),
        # session-start.sh installs scripts/hooks/commit-msg this way (#5021)
        (".claude/hooks/session-start.sh", "cp scripts/ops/s.sh .git/hooks/s\n"),
    ])
    def test_each_runner_kind_rescues(self, tmp_path, runner, text):
        assert _orphans(tmp_path, {runner: text, "scripts/ops/s.sh": "#!/bin/bash\n"}) == []

    def test_dp0_names_the_batch_files_own_directory_only(self, tmp_path):
        assert _orphans(tmp_path, {"scripts/run.bat": '"%~dp0s.sh"\n',
                                   "scripts/s.sh": "#!/bin/bash\n",
                                   "scripts/ops/s.sh": "#!/bin/bash\n",
                                   }) == ["scripts/ops/s.sh"]

    def test_a_repo_path_credits_only_that_path(self, tmp_path):
        """`scripts/a/x.sh` names that file, not every x.sh; a bare `x.sh`
        still credits by basename."""
        assert _orphans(tmp_path, {
            "Makefile": "x:\n\tbash scripts/a/x.sh\n",
            "scripts/a/x.sh": "#!/bin/bash\n",
            "scripts/b/x.sh": "#!/bin/bash\n",
        }) == ["scripts/b/x.sh"]
        assert _orphans(tmp_path / "bare", {
            "Makefile": "x:\n\tcd scripts/b && bash x.sh\n",
            "scripts/b/x.sh": "#!/bin/bash\n",
        }) == []

    def test_python_import_rescues(self, tmp_path):
        assert _orphans(tmp_path, {
            "scripts/tools/caller.py": "from tool_x import main\n",
            "scripts/tools/tool_x.py": "#!/usr/bin/env python3\n",
        }) == []

    @pytest.mark.parametrize("test, text", [
        ("tests/dx/test_tool_x.py", "from tool_x import main\n"),
        ("tests/run.sh", "python3 scripts/tools/tool_x.py\n"),
        ("components/x/tool_test.go", 'exec.Command("python3", "scripts/tools/tool_x.py")\n'),
    ])
    def test_a_test_of_a_script_is_not_a_use_of_it(self, tmp_path, test, text):
        """Counting tests kept three tools alive that nothing used."""
        assert _orphans(tmp_path, {
            test: text, "scripts/tools/tool_x.py": "#!/usr/bin/env python3\n",
        }) == ["scripts/tools/tool_x.py"]

    def test_its_own_usage_line_does_not_count(self, tmp_path):
        assert _orphans(tmp_path, {
            "scripts/ops/s.sh": "#!/bin/bash\necho usage: scripts/ops/s.sh\n",
        }) == ["scripts/ops/s.sh"]

    @pytest.mark.parametrize("runner, text", [
        ("Makefile", "# bash scripts/ops/s.sh\n"),
        ("Makefile", "x:\n\techo hi  # was scripts/ops/s.sh\n"),
        ("scripts/other.py", '#!/usr/bin/env python3\n"""Run scripts/ops/s.sh first."""\n'),
        ("scripts/other.py", "#!/usr/bin/env python3\nx = 1  # see s.sh\n"),
        ("tests/fixtures.yaml", "cmd: bash scripts/ops/s.sh\n"),
        ("docs/guide.md", "Run `scripts/ops/s.sh`.\n"),
        ("Makefile", "x:\n\tbash scripts/ops/old_s.sh scripts/ops/s.shx\n"),
    ])
    def test_prose_comments_and_lookalikes_do_not_rescue(self, tmp_path, runner, text):
        files = {runner: text, "scripts/ops/s.sh": "#!/bin/bash\n"}
        orphans = _orphans(tmp_path, files)
        assert "scripts/ops/s.sh" in orphans

    def test_extensionless_executable_is_matched_by_path(self, tmp_path):
        modes = {"scripts/hooks/commit-msg": "100755"}
        assert _orphans(tmp_path, {
            "scripts/hooks/commit-msg": "#!/bin/sh\n",
            "scripts/install.sh": "#!/bin/bash\ncp scripts/hooks/commit-msg .git/hooks/\n",
            "Makefile": "x:\n\tbash scripts/install.sh\n",
        }, modes) == []

    def test_scope_is_scripts_only(self):
        assert ol.in_exemption_scope("scripts/ops/manual_only.sh")
        assert not ol.in_exemption_scope("tests/run.sh")
        assert not ol.in_exemption_scope("scripts/.venv/bin/x.py")
