"""test_configmap_assemble_make.py — `make configmap-assemble` (ADR-207)

The target runs scripts/ops/configmap_assemble.sh, which refuses this repo's
development sample tree (#1797) and execs `da-guard confd-split`. What the
artifact holds is da-guard's and is tested with it
(components/threshold-exporter/app/cmd/da-guard/confd_split_test.go); this
file holds the two things that are this repository's:

* the recipe is inert to make and to the shell (no value of CONFDIR is ever
  parsed as code, no selection of files moves back into the recipe), and the
  wrapper can fail the target;
* the sample-tree refusal cannot be walked around, and keys on that
  directory alone.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from _platform_fs import symlink_or_skip
from _lib_consumer_read import CUSTOM_ALERT_RULES_CONFIGMAP  # noqa: E402
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ops" / "configmap_assemble.sh"
SAMPLE_TREE = REPO / "components" / "threshold-exporter" / "config" / "conf.d"
TARGET = "configmap-assemble"

_TENANT = "tenants:\n  {t}:\n    mysql_connections: 50\n"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="the wrapper is a bash script; the target runs on Linux/macOS")


def _tree(base: Path, names, *, tenant_of=None, at="conf.d") -> Path:
    d = base / at
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_text(_TENANT.format(t=(tenant_of or {}).get(n, Path(n).stem)),
                           encoding="utf-8")
    return d


#: bash by its resolved path: on Windows the bare name is WSL's (the module
#: is skipped there; the rule is repo-wide, tests/shared/test_platform_fs.py).
_BASH = shutil.which("bash") or "bash"


def _run(config_dir, out_dir, *, cwd=REPO, allow=False):
    env = {k: v for k, v in os.environ.items() if k != "ALLOW_SAMPLE_CONFDIR"}
    if allow:
        env["ALLOW_SAMPLE_CONFDIR"] = "1"
    return subprocess.run(
        [_BASH, str(SCRIPT), str(config_dir), str(out_dir)],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=env, timeout=300)


@pytest.fixture(autouse=True)
def _da_guard(da_guard_env):
    """The wrapper execs $DA_GUARD_BINARY: the one built from this checkout."""
    return da_guard_env


# ── the recipe ───────────────────────────────────────────────────────


def _recipe_lines() -> list[str]:
    """The recipe lines of the target, read with make's own rule: the run of
    TAB-prefixed lines right under the rule line, ending at the first line
    that is neither TAB-prefixed nor blank. (Not "up to the next target
    name": inserting a target between two would point this at a neighbour.)
    """
    lines = _lib_makefile.text(REPO).splitlines()
    start = next((i for i, ln in enumerate(lines)
                  if ln.startswith(TARGET + ":")
                  and i + 1 < len(lines) and lines[i + 1].startswith("\t")),
                 None)
    assert start is not None, (
        f"no rule line for `{TARGET}` with a recipe right under it in the Makefile")
    body = []
    for ln in lines[start + 1:]:
        if ln.startswith("\t"):
            body.append(ln)
        elif ln.strip() == "":
            continue
        else:
            break
    return body


def _make(*args: str) -> str:
    r = subprocess.run(["make", *args], cwd=REPO, capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _make_rule_block() -> list[str]:
    """What make itself says about the target (`--print-data-base`): the rule
    line, target-specific variables, and the recipe as stored, unexpanded."""
    for para in _make("--print-data-base", "-n", TARGET).split("\n\n"):
        lines = para.splitlines()
        if (any(ln.startswith(TARGET + ":") for ln in lines)
                and any(ln.startswith("#  recipe to execute") for ln in lines)):
            return lines
    raise AssertionError(f"make --print-data-base printed no rule for {TARGET}")


_needs_make = pytest.mark.skipif(shutil.which("make") is None,
                                 reason="needs GNU make to answer for its own recipe")


class TestTheRecipeIsInertToMakeAndToTheShell:
    """One property and one reconciliation, neither an enumeration of
    spellings (two blocklists of `$(`-like strings were walked past before):

    * source side: with the `$$` escapes removed, no recipe line holds a
      `$`. `$$` is the only literal dollar in a recipe, so any other `$` is
      make about to expand something, comments included (make expands a
      recipe comment before `#` reaches the shell, so a function call there
      RUNS);
    * make's two sources agree: the recipe as stored normalises to exactly
      what `make -n` prints;
    * and the expansion is exactly the one wrapper call, so no second
      command (a glob, a `ls "$$CONFDIR"`) can live beside it: that is a
      literal dollar to make, invisible to the two arms above.

    ⚠️ Scope: this target's recipe, prerequisites and target-specific
    variables. A Makefile-wide `SHELL`, `.SHELLFLAGS`, `.EXTRA_PREREQS` or a
    second `::` rule is outside what a target-scoped assertion can see.
    """

    def test_the_recipe_calls_the_wrapper(self):
        """必響對照組: an empty recipe would satisfy both properties below."""
        body = "\n".join(_recipe_lines())
        assert "scripts/ops/configmap_assemble.sh" in body, body
        assert '"$$CONFDIR"' in body, body

    def test_no_recipe_line_holds_a_dollar_make_would_expand(self):
        offenders = [ln for ln in _recipe_lines() if "$" in ln.replace("$$", "")]
        assert not offenders, (
            "make will expand something in this recipe (`$(...)`, `${VAR}`, "
            "`$D`; a comment line is no exception). Export a variable and "
            "read it as `$$NAME`:\n" + "\n".join(offenders))

    @_needs_make
    def test_make_reads_the_same_recipe_lines_this_file_does(self):
        block = _make_rule_block()
        at = next(i for i, ln in enumerate(block)
                  if ln.startswith("#  recipe to execute"))
        assert block[at + 1:] == _recipe_lines()

    @_needs_make
    def test_the_expansion_is_the_recipe_with_nothing_expanded(self):
        block = _make_rule_block()
        at = next(i for i, ln in enumerate(block)
                  if ln.startswith("#  recipe to execute"))
        stored = [ln[1:].lstrip("@-+").replace("$$", "$") for ln in block[at + 1:]]
        assert stored == _make("-n", TARGET).splitlines(), (
            "make expanded something in this recipe: a printed line is not "
            "the line it stored")

    @_needs_make
    def test_the_expansion_is_exactly_the_wrapper_call(self):
        """A PIN: adding an argument to the call is meant to red it; update
        the expected line in the same commit, do not loosen it."""
        text = _make("-n", TARGET).replace("\\\n", " ")
        commands = [" ".join(ln.split()) for ln in text.splitlines()
                    if ln.strip() and not ln.lstrip().startswith("#")]
        assert commands == [
            'bash scripts/ops/configmap_assemble.sh "$CONFDIR" "$CONFIGMAP_OUTDIR"'
        ], text

    @_needs_make
    def test_nothing_else_reaches_into_this_target(self):
        """No prerequisite (its recipe would run, and expand, first) and no
        target-specific variable (`SHELL := <wrapper>` changes how the same
        text runs)."""
        block = _make_rule_block()
        prereqs = [ln.split(":=", 1)[1].strip() for ln in block
                   if ln.startswith("# ^ :=") or ln.startswith("# | :=")]
        assert prereqs and not any(prereqs), prereqs
        overrides = [ln for ln in block
                     if ln.startswith(TARGET + ":") and "=" in ln.split(":", 1)[1]]
        assert not overrides, overrides

    def test_the_makefile_default_confdir_is_the_sample_tree(self):
        """#1797 in one line: the built-in default IS the tree the wrapper
        refuses. Repointing CONFDIR moves the default out of the refusal."""
        m = re.search(r"^CONFDIR := (.+)$", _lib_makefile.text(REPO), re.M)
        assert m, "CONFDIR assignment not found"
        assert (REPO / m.group(1).strip()).resolve() == SAMPLE_TREE.resolve()


@_needs_make
class TestTheTargetCanFail:
    """The wrapper must be able to STOP the target (a `-` prefix or `|| true`
    on the recipe line would let it run on)."""

    def test_a_duplicate_tenant_fails_the_target_and_writes_nothing(self, tmp_path):
        d = _tree(tmp_path, ["a.yaml", "b.yaml"], tenant_of={"a.yaml": "t-x", "b.yaml": "t-x"})
        # Each test writes to its own out-dir, never the repo's .build/: a
        # developer's artifacts stay theirs, and a parallel test's write
        # cannot look like this one's.
        out = tmp_path / "out"
        r = subprocess.run(["make", TARGET, f"CONFDIR={d}", f"CONFIGMAP_OUTDIR={out}"],
                           cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        assert r.returncode != 0, r.stdout + r.stderr
        assert "exporter would reject" in r.stderr, r.stderr
        assert not out.exists(), "the target wrote its artifact anyway"

    def test_a_confdir_holding_shell_syntax_is_a_path_not_code(self, tmp_path):
        """CONFDIR is read as the exported shell variable: a shell command
        substitution in its value is part of a file name, never run. (A
        `$(...)` would be make's own variable reference on the command line,
        expanded by make before any shell; the backtick form is the shell's.)"""
        canary = tmp_path / "ran"
        d = tmp_path / f"`touch {canary}`"
        _tree(d, ["t-a.yaml"])
        out = tmp_path / "out"
        r = subprocess.run(["make", TARGET, f"CONFDIR={d}/conf.d", f"CONFIGMAP_OUTDIR={out}"],
                           cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        assert r.returncode == 0, r.stdout + r.stderr
        assert (out / "values.yaml").is_file(), r.stdout + r.stderr
        assert not canary.exists(), "the value of CONFDIR ran as a command"


# ── the sample tree (#1797) ──────────────────────────────────────────


class TestTheSampleTreeBlockCannotBeWalkedAround:

    def test_the_sample_tree_is_refused_and_nothing_is_written(self, tmp_path):
        r = _run(SAMPLE_TREE, tmp_path / "out")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "SAMPLE" in r.stderr and "PER-CHECKOUT" in r.stderr, r.stderr
        assert not (tmp_path / "out").exists()

    def test_allow_sample_confdir_lets_it_through(self, tmp_path):
        r = _run(SAMPLE_TREE, tmp_path / "out", allow=True)
        assert r.returncode == 0, r.stdout + r.stderr
        assert (tmp_path / "out" / "values.yaml").is_file()

    def test_a_symlink_to_the_sample_tree_is_refused(self, tmp_path):
        link = tmp_path / "conf.d"
        symlink_or_skip(SAMPLE_TREE, link, target_is_directory=True)
        r = _run(link, tmp_path / "out")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "SAMPLE" in r.stderr, r.stderr

    def test_a_dot_prefixed_relative_path_is_refused(self, tmp_path):
        rel = "./" + SAMPLE_TREE.relative_to(REPO).as_posix() + "/."
        r = _run(rel, tmp_path / "out")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "SAMPLE" in r.stderr, r.stderr

    def test_a_subdirectory_of_the_sample_tree_is_refused(self, tmp_path):
        """Containment, not equality: `examples/` is the same demonstration
        material one level down."""
        sub = SAMPLE_TREE / "examples"
        assert sub.is_dir(), f"{sub} is the fixture; it must exist in-repo"
        r = _run(sub, tmp_path / "out")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "SAMPLE" in r.stderr, r.stderr

    def test_the_rules_can_be_left_out(self, tmp_path, monkeypatch):
        """#5097: the shards of a tree whose rules one ConfigMap cannot hold."""
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / "t.yaml").write_text('tenants:\n  t:\n    cpu_pct: "80"\n', encoding="utf-8")
        for value, written in (("none", False), ("configmap", True)):
            monkeypatch.setenv("CUSTOM_ALERT_RULES", value)
            r = _run(d, tmp_path / value)
            assert r.returncode == 0, r.stderr
            assert (tmp_path / value / "custom-alert-rules.yaml").is_file() is written

    def test_a_customers_own_tree_is_unaffected(self, tmp_path):
        """必響對照組: the block keys on that directory, not on a tree that
        happens to hold a tenant called db-a."""
        d = _tree(tmp_path, ["db-a.yaml", "db-b.yaml"])
        r = _run(d, tmp_path / "out")
        assert r.returncode == 0, r.stdout + r.stderr

    def test_a_tree_outside_the_repo_ending_in_the_same_names_is_not(self, tmp_path):
        mirror = tmp_path / "components" / "threshold-exporter" / "config"
        d = _tree(mirror, ["db-a.yaml"], at="conf.d")
        assert d.as_posix().endswith(SAMPLE_TREE.relative_to(REPO).as_posix()), d
        r = _run(d, tmp_path / "out")
        assert r.returncode == 0, r.stdout + r.stderr

    def test_a_second_checkout_of_this_very_tree_is_let_through(self, tmp_path):
        """The DISCLOSED boundary as an assertion: the sample path is derived
        from the script's location, so a byte-identical copy in another
        checkout builds; the refusal message names that scope."""
        other = tmp_path / "second-checkout" / SAMPLE_TREE.relative_to(REPO)
        shutil.copytree(SAMPLE_TREE, other)
        r = _run(other, tmp_path / "out")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "SAMPLE" not in r.stderr, r.stderr

    def test_run_from_another_directory_the_refusal_still_holds(self, tmp_path):
        """The sample path comes from the script's own location, not the cwd."""
        r = _run(SAMPLE_TREE, tmp_path / "out", cwd=tmp_path)
        assert r.returncode == 1, r.stdout + r.stderr

    def test_a_missing_tree_is_left_to_da_guard(self, tmp_path):
        r = _run(tmp_path / "nope", tmp_path / "out")
        assert r.returncode == 2 and "not a directory" in r.stderr, r.stderr

    def test_a_usage_error_is_exit_2(self, tmp_path):
        r = subprocess.run([_BASH, str(SCRIPT), str(tmp_path)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode == 2 and "usage" in r.stderr, r.stderr

    def test_a_dash_is_a_directory_named_dash_not_oldpwd(self, tmp_path):
        """`cd -- -` is `cd "$OLDPWD"`: read that way, the refusal would judge
        $OLDPWD while da-guard reads `./-`, a link to the sample tree."""
        symlink_or_skip(SAMPLE_TREE, tmp_path / "-", target_is_directory=True)
        env = {k: v for k, v in os.environ.items() if k != "ALLOW_SAMPLE_CONFDIR"}
        env["OLDPWD"] = str(tmp_path / "elsewhere")
        (tmp_path / "elsewhere").mkdir()
        r = subprocess.run([_BASH, str(SCRIPT), "-", str(tmp_path / "out")], cwd=tmp_path,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=300)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "SAMPLE" in r.stderr, r.stderr
        assert not (tmp_path / "out").exists()


# ── which da-guard ───────────────────────────────────────────────────


class TestOnlyDaGuardIsNeeded:
    """confd-split is da-guard alone: a caller who set DA_GUARD_BINARY (the
    da-tools image, a CI with a prebuilt binary) needs no Go, and nothing
    else is built."""

    @_needs_make
    def test_the_target_runs_with_da_guard_set_and_no_go(self, tmp_path):
        d = _tree(tmp_path, ["t-a.yaml"])
        bindir = tmp_path / "bin"  # make, bash and coreutils, but no go
        bindir.mkdir()
        for tool in ("make", "bash", "sh", "dirname", "env", "cat"):
            found = shutil.which(tool)
            if found:
                symlink_or_skip(found, bindir / tool)
        env = {k: v for k, v in os.environ.items()
               if k not in ("DA_READ_BINARY", "DA_CRDECODE_BINARY", "ALLOW_SAMPLE_CONFDIR")}
        env["PATH"] = str(bindir)
        assert shutil.which("go", path=env["PATH"]) is None
        out = tmp_path / "out"
        r = subprocess.run(["make", TARGET, f"CONFDIR={d}", f"CONFIGMAP_OUTDIR={out}"],
                           cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
        assert (out / "configmaps.yaml").is_file(), r.stdout + r.stderr
        # The rules ConfigMap the reference Prometheus mounts leaves the same
        # command, under the name and key the mount lint holds it to (#5097).
        rules = yaml.safe_load((out / "custom-alert-rules.yaml").read_text(encoding="utf-8"))
        assert (rules["metadata"]["name"], *rules["data"]) == CUSTOM_ALERT_RULES_CONFIGMAP
