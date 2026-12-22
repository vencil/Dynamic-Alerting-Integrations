#!/usr/bin/env python3
"""Tests for check_devcontainer_dep_parity.py (#1254).

Covers three faces:
  1. Parsing — pip command tokenization, JSONC comment stripping, ci.yml job
     location. These are where a silent wrong-parse would make the gate pass
     vacuously.
  2. Verdicts — drift / ok / caller-error exit codes (dev-rules #13).
  3. Live repo — the real tree is clean AND a mutant (drop a package from the
     real devcontainer.json) must turn it red. Without the mutant half, an
     always-empty parse would look identical to "no drift".
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_LINT_DIR = REPO_ROOT / "scripts" / "tools" / "lint"

import check_devcontainer_dep_parity as mod  # noqa: E402
from _lib_exitcodes import emit_result  # noqa: E402  (#3216: in-process main() → exit status)

SCRIPT = _LINT_DIR / "check_devcontainer_dep_parity.py"

# A ci.yml skeleton whose job matches the full-suite detector.
_CI_TEMPLATE = """\
name: CI
on: [push]
jobs:
  aggregation-gate:
    name: Python Tests
    steps:
      - run: echo "no tests here"
  python-tests-run:
    name: Python Tests — run (1/3)
    steps:
      - name: Install
        run: pip install {packages} -c requirements/ci-constraints.txt
      - name: Run
        run: pytest tests/ --tb=short -n auto --cov --cov-report=xml
"""

_DEVCONTAINER_TEMPLATE = """\
{{
  // a comment mentioning https://example.com must not break parsing
  "name": "vibe",
  "postCreateCommand": "pip3 install --user {packages} -c requirements/ci-constraints.txt && curl -Lo ./kind https://example.com/kind"
}}
"""


def _write_pair(tmp_path: Path, ci_packages: str, dev_packages: str):
    ci = tmp_path / "ci.yml"
    dev = tmp_path / "devcontainer.json"
    ci.write_text(_CI_TEMPLATE.format(packages=ci_packages), encoding="utf-8")
    dev.write_text(
        _DEVCONTAINER_TEMPLATE.format(packages=dev_packages), encoding="utf-8"
    )
    return ci, dev


def _run(ci: Path, dev: Path, *extra: str) -> int:
    return emit_result(mod.main(["--ci", str(ci), "--devcontainer", str(dev), *extra]))


# ── 1. Parsing ───────────────────────────────────────────────────────


class TestNormalize:
    @pytest.mark.parametrize("raw,expected", [
        ("PyYAML", "pyyaml"),
        ("pytest_cov", "pytest-cov"),
        ("promql.parser", "promql-parser"),
        ("hypothesis==6.156.9", "hypothesis"),
        ("pytest>=8,<9", "pytest"),
        ("requests[security]", "requests"),
    ])
    def test_pep503_equivalence(self, raw, expected):
        assert mod.normalize(raw) == expected


class TestPackagesFromPipCommand:
    def test_basic(self):
        assert mod.packages_from_pip_command("pip install a b c") == {"a", "b", "c"}

    def test_flag_values_are_not_packages(self):
        # Regression guard: `-c requirements/ci-constraints.txt` must not
        # yield a bogus "requirements/ci-constraints.txt" package.
        pkgs = mod.packages_from_pip_command(
            "pip3 install --user pyyaml -c requirements/ci-constraints.txt"
        )
        assert pkgs == {"pyyaml"}

    def test_stops_at_command_chain(self):
        pkgs = mod.packages_from_pip_command(
            "pip install pyyaml && curl -Lo ./kind https://example.com/kind"
        )
        assert pkgs == {"pyyaml"}

    def test_python_dash_m_pip_form(self):
        assert mod.packages_from_pip_command("python -m pip install foo") == {"foo"}

    def test_multiple_installs_are_unioned(self):
        pkgs = mod.packages_from_pip_command(
            "pip install a && echo hi && pip install b"
        )
        assert pkgs == {"a", "b"}

    def test_non_pip_command_yields_nothing(self):
        assert mod.packages_from_pip_command("npm install left-pad") == set()


class TestDevcontainerParsing:
    def test_comment_with_url_survives(self, tmp_path):
        _, dev = _write_pair(tmp_path, "a", "pyyaml")
        assert mod.devcontainer_packages(dev) == {"pyyaml"}

    def test_missing_file_is_caller_error(self, tmp_path):
        with pytest.raises(mod.ParityError, match="not found"):
            mod.devcontainer_packages(tmp_path / "nope.json")

    def test_missing_postcreatecommand_is_caller_error(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_text('{"name": "x"}', encoding="utf-8")
        with pytest.raises(mod.ParityError, match="postCreateCommand"):
            mod.devcontainer_packages(p)

    def test_list_form_postcreatecommand(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_text(
            json.dumps({"postCreateCommand": ["pip", "install", "foo"]}),
            encoding="utf-8",
        )
        assert mod.devcontainer_packages(p) == {"foo"}

    def test_malformed_json_is_caller_error(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_text("{ not json", encoding="utf-8")
        with pytest.raises(mod.ParityError, match="cannot parse"):
            mod.devcontainer_packages(p)

    def test_unterminated_block_comment_is_caller_error(self, tmp_path):
        """Dropping the rest would let a truncated file parse as what came before."""
        p = tmp_path / "devcontainer.json"
        p.write_text('{"postCreateCommand": "pip install foo"} /* cut off', encoding="utf-8")
        with pytest.raises(mod.ParityError, match="unterminated /\\* comment"):
            mod.devcontainer_packages(p)

    def test_block_comment_keeps_line_breaks_and_strings(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_text('{\n/* a\n b */ "postCreateCommand": "pip install \\"foo\\" '
                     'https://x/*y*/"\n}', encoding="utf-8")
        assert mod._strip_jsonc_comments(p.read_text(encoding="utf-8")).count("\n") == 3
        # the `/*` inside the string value is text, not a comment opener
        assert mod.devcontainer_packages(p) == {"foo", "https://x/*y*/"}

    def test_undecodable_file_is_caller_error(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_bytes(b'{"postCreateCommand": "pip install \xff"}')
        with pytest.raises(mod.ParityError, match="cannot read devcontainer.json"):
            mod.devcontainer_packages(p)

    def test_non_object_json_is_caller_error(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(mod.ParityError, match="not a JSON object"):
            mod.devcontainer_packages(p)

    def test_non_string_postcreatecommand_is_caller_error(self, tmp_path):
        p = tmp_path / "devcontainer.json"
        p.write_text('{"postCreateCommand": {"a": "pip install x"}}', encoding="utf-8")
        with pytest.raises(mod.ParityError, match="expected string or list"):
            mod.devcontainer_packages(p)


class TestCiParsing:
    def test_picks_full_suite_job_not_aggregation_gate(self, tmp_path):
        ci, _ = _write_pair(tmp_path, "pytest pyyaml", "pytest pyyaml")
        assert mod.ci_packages(ci) == {"pytest", "pyyaml"}

    def test_no_matching_job_is_caller_error(self, tmp_path):
        ci = tmp_path / "ci.yml"
        ci.write_text(
            "jobs:\n  a:\n    steps:\n      - run: echo hi\n", encoding="utf-8"
        )
        with pytest.raises(mod.ParityError, match="no job"):
            mod.ci_packages(ci)

    def test_matching_job_with_no_pip_is_caller_error(self, tmp_path):
        """Fail-closed: a parse that finds zero packages must NOT pass."""
        ci = tmp_path / "ci.yml"
        ci.write_text(
            "jobs:\n  a:\n    steps:\n"
            "      - run: pytest tests/ --cov --cov-report=xml\n",
            encoding="utf-8",
        )
        with pytest.raises(mod.ParityError, match="vacuously"):
            mod.ci_packages(ci)

    def test_malformed_yaml_is_caller_error(self, tmp_path):
        ci = tmp_path / "ci.yml"
        ci.write_text("jobs: [unclosed\n", encoding="utf-8")
        with pytest.raises(mod.ParityError, match="cannot parse"):
            mod.ci_packages(ci)


# ── 2. Verdicts ──────────────────────────────────────────────────────


class TestVerdicts:
    def test_parity_holds_exits_zero(self, tmp_path):
        ci, dev = _write_pair(tmp_path, "pyyaml pytest", "pyyaml pytest mkdocs-material")
        assert _run(ci, dev) == 0

    def test_missing_package_exits_one(self, tmp_path):
        ci, dev = _write_pair(tmp_path, "pyyaml hypothesis", "pyyaml")
        assert _run(ci, dev) == 1

    def test_name_normalization_prevents_false_drift(self, tmp_path):
        """`PyYAML` in CI and `pyyaml` in devcontainer are the SAME package."""
        ci, dev = _write_pair(tmp_path, "PyYAML pytest_cov", "pyyaml pytest-cov")
        assert _run(ci, dev) == 0

    def test_devcontainer_extras_are_allowed(self, tmp_path):
        ci, dev = _write_pair(tmp_path, "pytest", "pytest mkdocs-material extra-thing")
        assert _run(ci, dev) == 0

    def test_caller_error_exits_two(self, tmp_path):
        ci, _ = _write_pair(tmp_path, "pytest", "pytest")
        assert _run(ci, tmp_path / "missing.json") == 2

    def test_json_output_shape_on_drift(self, tmp_path, capsys):
        ci, dev = _write_pair(tmp_path, "pyyaml hypothesis", "pyyaml")
        rc = _run(ci, dev, "--json")
        payload = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert payload["status"] == "drift"
        assert payload["missing"] == ["hypothesis"]

    def test_json_output_on_caller_error(self, tmp_path, capsys):
        """#3617: under --json a caller error leaves stdout empty, the cause
        on stderr (it used to be a `{"status": "error"}` document)."""
        ci, _ = _write_pair(tmp_path, "pytest", "pytest")
        rc = _run(ci, tmp_path / "missing.json", "--json")
        out = capsys.readouterr()
        assert rc == 2
        assert out.out == ""
        assert "ERROR: devcontainer.json not found:" in out.err, out.err


# ── 3. Live repo + mutant ────────────────────────────────────────────


class TestLiveRepo:
    def test_real_repo_is_clean(self):
        rc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert rc.returncode == 0, (
            f"real repo has devcontainer dep drift:\n{rc.stdout}\n{rc.stderr}"
        )

    def test_mutant_real_devcontainer_turns_red(self, tmp_path):
        """Drop the test set from the REAL devcontainer.json → must fail.

        Guards against the always-green failure mode: if the parse silently
        returned an empty CI set, `test_real_repo_is_clean` would still pass.
        """
        real = REPO_ROOT / ".devcontainer" / "devcontainer.json"
        text = real.read_text(encoding="utf-8")
        use = "-r requirements/sets/test.txt "
        assert use in text, "fixture assumption broke: the test set is not installed"
        mutant = tmp_path / "devcontainer.json"
        mutant.write_text(text.replace(use, "", 1), encoding="utf-8")

        rc = mod.main([
            "--devcontainer", str(mutant),
            "--ci", str(REPO_ROOT / ".github" / "workflows" / "ci.yml"),
        ])
        assert rc == 1


class TestSets:
    """requirements/sets/<set>.txt is the one list (#5085)."""

    @staticmethod
    def _tree(tmp_path: Path) -> Path:
        for rel in {r for rels in mod.SET_USERS.values() for r in rels} | {
                f"{mod.SETS_DIR}/{name}.txt" for name in mod.SET_USERS}:
            dest = tmp_path / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((REPO_ROOT / rel).read_bytes())
        return tmp_path

    def test_the_repo_s_users_install_their_sets(self, tmp_path):
        assert mod.set_problems(self._tree(tmp_path)) == []

    @pytest.mark.parametrize("name,rel", [
        (name, rel) for name, rels in sorted(mod.SET_USERS.items()) for rel in rels])
    def test_each_user_that_stops_installing_its_set_is_named(self, tmp_path, name, rel):
        path = self._tree(tmp_path) / rel
        text = path.read_text(encoding="utf-8")
        use = f"requirements/sets/{name}.txt" if rel == mod.SESSION_START else f"-r requirements/sets/{name}.txt"
        assert use in text
        path.write_text(text.replace(use, "pyyaml"), encoding="utf-8")
        assert mod.set_problems(tmp_path) == [
            f"{rel}: does not install -r requirements/sets/{name}.txt"]

    @pytest.mark.parametrize("instead", [
        "pip install pyyaml pytest # was pip install -r requirements/sets/test.txt",
        'pip install pyyaml pytest && echo "pip install -r requirements/sets/test.txt"',
    ])
    def test_naming_the_install_is_not_installing(self, tmp_path, instead):
        rel = ".github/workflows/nightly-mutation-pilot.yaml"
        path = self._tree(tmp_path) / rel
        text = path.read_text(encoding="utf-8")
        old = "run: pip install -r requirements/sets/test.txt"
        assert text.count(old) == 1
        path.write_text(text.replace(old, f"run: |\n          {instead}"), encoding="utf-8")
        assert mod.set_problems(tmp_path) == [
            f"{rel}: does not install -r requirements/sets/test.txt"]

    def test_ci_must_install_the_set_in_the_job_that_runs_the_suite(self, tmp_path):
        path = self._tree(tmp_path) / mod.CI_WORKFLOW
        path.write_text("""jobs:
  suite:
    steps:
      - run: pip install pyyaml pytest pytest-cov
      - run: python3 -m pytest tests/ --cov=scripts
  other:
    steps:
      - run: pip install -r requirements/sets/test.txt
""", encoding="utf-8")
        assert mod.set_problems(tmp_path) == [
            f"{mod.CI_WORKFLOW}: does not install -r requirements/sets/test.txt"]

    @pytest.mark.parametrize("step", [
        "- run: pip install pyyaml pytest pytest-cov hypothesis -c requirements/ci-constraints.txt",
        """- run: |
          python3 -m pip install --quiet PyYAML pytest_cov \\
            hypothesis==6.0 vulture""",
        "- run: PKGS='pyyaml pytest pytest-cov hypothesis'; pip install $PKGS",
        "- run: pip install $PKGS\n        env: {PKGS: pyyaml pytest pytest-cov hypothesis}",
        "- run: >-\n          pip install\n          pyyaml\n          pytest\n          pytest-cov\n          hypothesis",
        "- run: |\n          pip install pyyaml pytest\n          pip install pytest-cov hypothesis",
        "- run: pip -q install pyyaml pytest pytest-cov hypothesis",
    ])
    @pytest.mark.parametrize("rel,head", [
        (".github/workflows/new.yaml", "jobs:\n  a:\n    steps:\n      "),
        (".github/actions/new/action.yml", "runs:\n    steps:\n      "),
    ])
    def test_a_set_spelled_out_in_a_step_is_named(self, tmp_path, rel, head, step):
        path = self._tree(tmp_path) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{head}{step}\n", encoding="utf-8")
        (problem,) = mod.set_problems(tmp_path)
        assert problem.startswith(f"{rel}: spells out") and "sets/test.txt" in problem

    @pytest.mark.parametrize("line", [
        'CI_PKGS="pytest pytest-cov \\\nhypothesis pathspec"\npip install $CI_PKGS',
        'CI_PKGS="pytest pytest-cov hypothesis pathspec"\nfor p in $CI_PKGS; do\n  pip install "$p"\ndone',
        "for p in pytest pytest-cov hypothesis pathspec; do pip install $p; done",
    ])
    def test_a_set_spelled_out_in_session_start_is_named(self, tmp_path, line):
        path = self._tree(tmp_path) / mod.SESSION_START
        path.write_text(path.read_text(encoding="utf-8") + f"\n{line}\n", encoding="utf-8")
        (problem,) = mod.set_problems(tmp_path)
        assert problem.startswith(f"{mod.SESSION_START}: spells out")

    def test_a_copy_that_covers_more_of_a_smaller_set_is_still_named(self, tmp_path):
        """4 of `test`, and 3 of the shorter `docs`: below the threshold there,
        but a higher share of it."""
        path = self._tree(tmp_path) / ".github/workflows/new.yaml"
        path.write_text("jobs:\n  a:\n    steps:\n      - run: pip install pyyaml markdown mkdocs pytest\n",
                        encoding="utf-8")
        (problem,) = mod.set_problems(tmp_path)
        assert problem.endswith("use -r requirements/sets/test.txt")

    def test_a_small_install_and_a_comment_are_not_copies(self, tmp_path):
        path = self._tree(tmp_path) / ".github/workflows/new.yaml"
        path.write_text("""jobs:
  a:
    steps:
      # pip install pyyaml pytest pytest-cov hypothesis vulture
      - run: |
          # hypothesis and vulture are not needed here
          pip install pre-commit pyyaml pytest -c requirements/ci-constraints.txt
""", encoding="utf-8")
        assert mod.set_problems(tmp_path) == []

    def test_a_set_file_nobody_registered_is_named(self, tmp_path):
        (self._tree(tmp_path) / mod.SETS_DIR / "foo.txt").write_text("requests\n", encoding="utf-8")
        (problem,) = mod.set_problems(tmp_path)
        assert problem.startswith("requirements/sets/foo.txt: not in SET_USERS")

    def test_a_set_problem_alone_fails_the_run(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(mod, "set_problems", lambda root: ["x.yaml: spells out a set"])
        assert mod.main([]) == 1
        assert "x.yaml: spells out a set" in capsys.readouterr().err
        report = mod.main(["--json"])
        assert report.status == 1 and report.document["status"] == "drift"

    def test_a_requirements_file_that_names_nothing_is_a_caller_error(self, tmp_path):
        (self._tree(tmp_path) / mod.SETS_DIR / "test.txt").write_text("# empty\n", encoding="utf-8")
        with pytest.raises(mod.ParityError, match="names no package"):
            mod.set_problems(tmp_path)

    def test_a_dash_r_file_s_names_count_as_installed(self):
        got = mod.packages_from_pip_command("pip install -r requirements/sets/test.txt extra")
        assert {"hypothesis", "extra"} <= got


class TestCliContract:
    def test_help_exits_zero(self):
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--help"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert r.returncode == 0

    def test_unknown_flag_exits_two(self):
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--nope"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert r.returncode == 2
