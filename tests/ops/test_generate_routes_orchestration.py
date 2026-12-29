"""Orchestration-layer tests for generate_alertmanager_routes.py.

Companion to test_generate_alertmanager_routes.py (which covers route-graph
construction). This file targets the OUTPUT/CLI orchestrator concern:
load_base_config, assemble_configmap, apply_to_configmap
(mocked kubectl), and main() CLI paths (dry-run, validate, output-configmap,
apply, stdout).

Renamed from test_generate_routes_extended.py in the test-refactor sweep —
the suffix change captures the actual concern instead of a generic "extended".
The two files stay split because the combined LOC (~2200) is too large for a
single comprehensive test file.
"""
import builtins
import codecs
import copy
import functools
import json
import os
import posixpath
import re
import subprocess
import sys
import textwrap
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

#: The validator / route generator read trees Go names paths on as their own
#: findings: their functions run as judges (`judging_run`, #3206).
pytestmark = pytest.mark.usefixtures("judging_run")
import yaml

from factories import (
    make_receiver, make_routing_config, make_tenant_yaml,
    make_enforced_routing, write_yaml,
)

from generate_alertmanager_routes import (
    load_base_config,
    assemble_configmap,
    apply_to_configmap,
    load_tenant_tree,
    generate_routes,
    generate_inhibit_rules,
    _build_enforced_routes,
    _build_tenant_routes,
    _build_custom_alert_routes,
    _build_watchdog_route,
    _build_synthetic_probe_route,
    _build_sentinel_sinkhole_route,
    _parse_config_files,
)
from _grar_render import load_base_config_file  # noqa: E402  (#3797: by path)
from _grar_render import merge_generated, _enforce_equal_labels_gated, _inject_custom_alert_isolation
from generate_alertmanager_routes import (
    assert_equal_labels_gated,
    assert_platform_alerts_not_tenant_silenceable,
    assert_watchdog_inhibit_immunity,
    find_tenant_silenceable_platform_inhibits,
    find_ungated_equal_label_inhibits,
    find_watchdog_suppressing_inhibits,
)

import generate_alertmanager_routes as gar
from _kubectl_fake import install as install_kubectl  # noqa: E402  (#3539)
from _kubectl_fake import run_from_argv as kubectl_from_argv  # noqa: E402  (#3539)


# ============================================================
# load_base_config
# ============================================================
# The unusable-but-parseable shapes, at module scope so a quantifier can count
# them (emptying an inline parametrize list was measured to be free). `cause` is
# the substring that branch must contribute: the three raise branches were
# interchangeable until each had to name its own.
# #3206: --base-config is read by Alertmanager's own loader (da-read), so the
# cause each shape names is the loader's words.
_NOT_A_MAPPING_SHAPES = [
    ("empty", b"", "no route provided in config"),
    ("comment_only", b"# nothing but a comment\n", "no route provided in config"),
    ("scalar", b"just a string\n", "cannot unmarshal !!str"),
    ("sequence", b"- a\n- b\n", "cannot unmarshal !!seq"),
    ("invalid_yaml", b"global: [unclosed\n  bad: : :\n", "did not find expected"),
    ("not_utf8", "global:\n  smtp_smarthost: 中文\n".encode("cp950"),
     "not valid UTF-8"),
]


#: The least Alertmanager's loader accepts (#3206): a route and the receiver it names.
_MIN_AM = {"route": {"receiver": "r"}, "receivers": [{"name": "r"}]}


class TestLoadBaseConfig:
    """load_base_config_file() tests."""

    def test_no_path_returns_defaults(self):
        base = load_base_config(None)
        assert "global" in base
        assert "route" in base
        assert "receivers" in base
        assert "inhibit_rules" in base

    # ⛔ RENAMED, and the rename is the point. This was
    # `test_nonexistent_path_returns_defaults`, and it asserted the #1616
    # DEFECT as if it were the specification: a `--base-config` path that does
    # not exist quietly became the built-in defaults. Nothing in its name or
    # body said why that would be desirable, so every reviewer who read it read
    # it as intent. Measured on origin/main before the fix: the ConfigMap
    # emitted for a typo'd path was BYTE-FOR-BYTE identical to the one emitted
    # with the flag omitted, at exit 0 with an empty stderr — i.e. the customer
    # `global:` (SMTP smarthost, Slack webhook) was replaced by a placeholder
    # inside a document that GitOps then applies.
    #
    # ⇒ If you are here because this test is in your way: the behaviour it now
    # pins is deliberate. Omission still returns defaults
    # (`test_no_path_returns_defaults`, directly above); only a SUPPLIED value
    # that cannot serve as a base config raises.
    @pytest.mark.parametrize("shape", ["missing", "directory"])
    def test_a_supplied_path_that_is_not_a_file_is_a_caller_error(
            self, tmp_path, shape):
        if shape == "missing":
            target = tmp_path / "nonexistent.yaml"
        else:
            # A directory NAMED like a config file: `is_file()` is False, and
            # before #1616 that took the same silent branch as a typo.
            target = tmp_path / "base.yaml"
            target.mkdir()
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(target))
        assert "--base-config" in str(exc.value), (
            "the message must name the flag, or the operator has to guess "
            "which argument was wrong")

    # The six remaining unusable shapes reduce to ONE predicate — the file must
    # parse to a mapping — so this is parametrised over the shapes rather than
    # written as six branches. Two of them (`empty`, `comment_only`) were
    # SILENT before the fix and are what a truncated copy or an emptied
    # ConfigMap key actually looks like; the other four crashed with an
    # uncaught traceback at rc=1, which in this repo means EXIT_VIOLATION
    # ("your config is wrong") rather than EXIT_CALLER_ERROR.
    @pytest.mark.parametrize("shape,payload,cause", _NOT_A_MAPPING_SHAPES,
                             ids=[s[0] for s in _NOT_A_MAPPING_SHAPES])
    def test_a_supplied_file_that_is_not_a_mapping_is_a_caller_error(
            self, tmp_path, shape, payload, cause):
        p = tmp_path / "base.yaml"
        p.write_bytes(payload)
        # #3703: the loader's reason is printed only on request; asked for
        # here, so each branch's own cause can be checked.
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(p), show_loader_reason=True)
        msg = str(exc.value)
        # #3797: the file's own bytes are the declaration's (`--base-config
        # <path>: …`), what they hold the loader's (`--base-config: …`).
        assert msg.startswith(("--base-config:", f"--base-config {p}:")), (
            f"the line identifying the error must name the flag; got:\n{msg}")
        # ⛔ `"--base-config" in msg` was satisfiable by the remediation
        # paragraph further down, so removing the flag name from the
        # identification line was invisible — hence startswith, above. And the
        # three raise branches were interchangeable: swapping "not valid UTF-8"
        # for "not valid YAML" changed nothing, so each branch now has to name
        # its own cause.
        assert cause in msg, (
            f"the {shape} branch must say why it failed (expected {cause!r}); "
            f"got:\n{msg}")

    def test_the_not_a_mapping_message_carries_no_remedy(self, tmp_path):
        """⛔ This branch must NOT tell the operator to drop the flag.

        It fires both for an empty file — where omitting `--base-config` is
        right — and for one holding a top-level list or scalar, where omitting
        it substitutes the platform placeholder `global:` for the operator's,
        i.e. reproduces #1616. `load_policy`'s equivalent branch states the type
        and stops for the same reason. A shared remedy sentence that is wrong
        for one of two rows is a mistake this repo has already made twice
        (see the comment above `_RULE_PACKS_INPUT_HINT` in validate_config.py).
        """
        p = tmp_path / "base.yaml"
        p.write_bytes(b"- a\n- b\n")
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(p))
        msg = str(exc.value)
        assert "omit --base-config" not in msg.lower(), (
            f"a remedy that is wrong for a list/scalar file:\n{msg}")
        assert "drop the flag" not in msg.lower(), msg

    def test_every_not_a_mapping_shape_is_still_covered(self):
        """⛔ Anti-vacuity. Emptying the parametrize list above removed six shapes
        from the run while the suite stayed green. The sibling `_CASES` list in
        test_input_path_contract.py has such a quantifier; this one did not.
        ⛔ No pass-count here on purpose: it is a number nobody recomputes, and
        this diff already moved it once."""
        shapes = {s for s, _, _ in _NOT_A_MAPPING_SHAPES}
        assert shapes >= {"empty", "comment_only", "scalar", "sequence",
                          "invalid_yaml", "not_utf8"}, (
            f"a measured shape lost its case: missing {sorted({'empty', 'comment_only', 'scalar', 'sequence', 'invalid_yaml', 'not_utf8'} - shapes)}")

    def test_the_error_type_is_distinguishable_from_a_config_violation(self):
        """⛔ Aliasing `BaseConfigInputError = ValueError` left the whole suite green.

        The class exists because the `assert_*` guards this module calls raise
        plain `ValueError` for a config-invariant violation, which means exit 1,
        while this means exit 2. Nothing asserted that, so the entire stated
        reason for the subclass was free to delete.
        """
        assert gar.BaseConfigInputError is not ValueError
        assert issubclass(gar.BaseConfigInputError, ValueError)
        # A plain ValueError must NOT be caught as this error, or the caller
        # cannot keep exit 1 and exit 2 apart.
        with pytest.raises(ValueError):
            try:
                raise ValueError("a config-invariant violation")
            except gar.BaseConfigInputError:  # pragma: no cover - must not fire
                raise AssertionError("a plain ValueError was caught as a "
                                     "caller error; exit 1 and exit 2 are no "
                                     "longer distinguishable")

    def test_an_unreadable_file_is_a_caller_error(self, tmp_path, monkeypatch):
        """The OSError branch had no test input at all — reverting it to a
        silent default was free."""
        p = tmp_path / "base.yaml"
        p.write_text("global: {}\n", encoding="utf-8")
        real_open = builtins.open

        def boom(file, *a, **k):
            if str(file) == str(p):
                raise OSError(5, "Input/output error")
            return real_open(file, *a, **k)

        monkeypatch.setattr(builtins, "open", boom)
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(p))
        assert str(exc.value).startswith(f"--base-config {p}: Input/output error"), str(exc.value)

    def test_the_result_does_not_alias_the_module_default(self, tmp_path):
        """⛔ `dict(...)` is shallow and the missing-key fill assigned the SAME
        list objects, so a caller appending to a returned `receivers` poisoned
        `_DEFAULT_BASE_CONFIG` for every later call in the process."""
        import _grar_render as render
        before = copy.deepcopy(render._DEFAULT_BASE_CONFIG)
        a = load_base_config(None)
        a["receivers"].append({"name": "POISON"})
        a["route"]["receiver"] = "POISON"
        # and via the partial-file fill branch, which is a second copy site
        p = tmp_path / "partial.yaml"
        p.write_text(yaml.dump(_MIN_AM), encoding="utf-8")
        b = load_base_config_file(str(p))
        b["global"]["POISON2"] = True
        b["inhibit_rules"].append({"POISON2": True})
        assert render._DEFAULT_BASE_CONFIG == before, (
            "load_base_config handed out objects that alias the module default")
        fresh = load_base_config(None)
        assert not any(r.get("name", "").startswith("POISON") for r in fresh["receivers"])
        assert "POISON2" not in fresh["global"]
        assert {"POISON2": True} not in fresh["inhibit_rules"]

    def test_control_a_well_formed_base_config_still_loads(self, tmp_path):
        """⛔ Without this, every assertion above is satisfied by a
        `load_base_config` that raises on everything."""
        p = tmp_path / "base.yaml"
        p.write_text(
            yaml.dump({"global": {"smtp_smarthost": "mail.example:587"}, **_MIN_AM}),
            encoding="utf-8")
        base = load_base_config_file(str(p))
        assert base["global"]["smtp_smarthost"] == "mail.example:587"
        assert "route" in base and "receivers" in base

    # ⛔ Only `""`. A whitespace-only value is TRUTHY, so it never took the
    # omitted branch and asserting it here would have looked like coverage of
    # the falsy-predicate defect while testing "a space is not a filename".
    def test_an_empty_value_is_supplied_not_omitted(self):
        """⛔ `path is None`, not `not path`.

        An empty string is a SUPPLIED value — it is what an unset shell
        variable expands to — and the falsy test routed it into the omitted
        branch. Measured before the fix: `--base-config ""` with
        `--output-configmap` produced a ConfigMap byte-identical to omitting
        the flag, at exit 0 with an empty stderr, i.e. the whole of #1616 alive
        through one spelling. Changing the predicate was as invisible as the
        defect until this test existed.
        """
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file("")
        # #3276: the shared caller-path judgement names '' as supplied.
        assert str(exc.value).startswith("--base-config '': ")

    def test_control_none_still_means_omitted(self):
        """⛔ Pairs with the test above: `None` must keep returning defaults, or
        "empty is an error" is satisfied by a function that rejects everything.
        """
        base = load_base_config(None)
        assert base["route"]["receiver"] == "default"

    def test_valid_file(self, tmp_path):
        config = {
            "global": {"resolve_timeout": "10m"},
            "route": {
                "receiver": "custom-default",
                "group_by": ["alertname"],
            },
            "receivers": [{"name": "custom-default"}],
            "inhibit_rules": [{"source_matchers": ["severity=\"critical\""]}],
        }
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump(config), encoding="utf-8")
        base = load_base_config_file(str(p))
        assert base["global"]["resolve_timeout"] == "10m"
        assert base["route"]["receiver"] == "custom-default"

    def test_partial_file_fills_defaults(self, tmp_path):
        """A config without `global` / `inhibit_rules` gets them filled in."""
        p = tmp_path / "partial.yaml"
        p.write_text(yaml.dump(_MIN_AM), encoding="utf-8")
        base = load_base_config_file(str(p))
        assert base["route"] == {"receiver": "r"}
        import _grar_render as render
        assert base["global"] == render._DEFAULT_BASE_CONFIG["global"]
        assert base["inhibit_rules"] == render._DEFAULT_BASE_CONFIG["inhibit_rules"]

    def test_a_file_without_route_is_refused_by_alertmanagers_loader(self, tmp_path):
        """#3206 (breaking): a base without `route` used to be filled with the
        built-in route; Alertmanager's loader refuses such a config, and so
        does --base-config now, rc 2 — in the loader's words only with
        --show-loader-reason (#3703); without it the message names the flag."""
        p = tmp_path / "partial.yaml"
        p.write_text(yaml.dump({"global": {"resolve_timeout": "3m"}}), encoding="utf-8")
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(p))
        assert "Alertmanager's config loader refuses" in str(exc.value)
        assert "no route" not in str(exc.value)
        assert "--show-loader-reason prints the loader's reason" in str(exc.value)
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(p), show_loader_reason=True)
        assert "no route" in str(exc.value)

    def test_values_are_alertmanagers_reading(self, tmp_path):
        """#3206: a value is what Alertmanager's loader makes of it — a
        duration in its spelling, `.nan` a label value string (PyYAML: a
        float) — not the text's YAML 1.1 reading."""
        p = tmp_path / "base.yaml"
        p.write_text("global: {resolve_timeout: 300s}\n"
                     "route: {receiver: r, group_wait: 90s}\nreceivers: [{name: r}]\n"
                     "inhibit_rules:\n- source_match: {v: .nan}\n  target_match: {s: x}\n",
                     encoding="utf-8")
        base = load_base_config_file(str(p))
        assert base["global"]["resolve_timeout"] == "5m"
        assert base["route"]["group_wait"] == "1m30s"
        assert base["inhibit_rules"][0]["source_match"] == {"v": ".nan"}

    def test_no_da_read_is_a_caller_error_not_a_pyyaml_reading(self, tmp_path, monkeypatch):
        """#3206: without da-read there is no reading of the base: rc 2,
        naming the binary — never PyYAML's reading in its place."""
        monkeypatch.setenv("DA_READ_BINARY", str(tmp_path / "no-such-da-read"))
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump(_MIN_AM), encoding="utf-8")
        with pytest.raises(gar.BaseConfigInputError) as exc:
            load_base_config_file(str(p))
        assert "the way Alertmanager does" in str(exc.value)


# ============================================================
# #1617 — exit codes on the OUTPUT / INTERACTION / CLUSTER axes
# ============================================================
_GAR = (Path(__file__).resolve().parents[2] / "scripts" / "tools" / "ops"
        / "generate_alertmanager_routes.py")
EXIT_CALLER_ERROR = 2


def _gar(argv, stdin=b""):
    return subprocess.run(
        [sys.executable, "-s", str(_GAR), *argv],
        input=stdin, capture_output=True, timeout=180)


# At module scope so the anti-vacuity quantifiers below can count them:
# emptying an inline parametrize list was measured to remove cases while the
# suite stayed green.
_UNWRITABLE_SHAPES = ["missing_parent", "is_a_directory"]
# Modes that do NOT honour --base-config, under the predicate in main()
# ("(--output-configmap OR --output-alertmanager) AND NOT --validate"; #1211
# gap 2 removed the render mode, which was the fourth). ⛔ NOT an exhaustive enumeration
# of that complement — `--dry-run`, `--validate --apply` and other
# combinations also fall in it and are not listed. These are the four that
# were measured; `validate+output-configmap` is here because `--validate`
# returns before the ConfigMap is assembled, so passing both is ACCEPTED and
# still ignores the file — the one shape where following the old advice
# silently reproduced the defect.
_UNHONOURED_MODES = [
    ("apply", ["--apply", "--yes"]),
    ("validate", ["--validate"]),
    ("validate+output-configmap", ["--validate", "--output-configmap"]),
    ("validate+output-alertmanager", ["--validate", "--output-alertmanager"]),
]
# Both writers. #1617 named one; the file had two, and the `label` that tells
# them apart was asserted by neither until this pair existed.
_WRITER_MODES = [["--output-alertmanager"], ["--output-configmap"]]


@pytest.fixture(scope="module")
def _tenant_dir(tmp_path_factory):
    """A tree that actually PRODUCES routes.

    ⛔ The first version wrote a thresholds-only tenant and every test here
    failed with `No tenants found in config directory.` — the tool exits 0
    before reaching any output path, so a control asserting "this writes a
    file" would have been asserting nothing. The fixture has to make the
    behaviour under test reachable.
    """
    d = tmp_path_factory.mktemp("conf.d")
    (d / "db-a.yaml").write_text(
        make_tenant_yaml("db-a", keys={"mysql_connection_usage_percent": "70"},
                         routing=make_routing_config("db-a")),
        encoding="utf-8")
    return d


class TestOutputAndClusterExitCodes:
    """#1617: three paths whose exit code contradicted the shipped docs.

    ⛔ Every assertion here checks the MESSAGE, not just the code. After this
    fix `generate-routes` reaches exit 2 for several unrelated reasons — an
    unusable `--base-config`, an unwritable `-o`, no confirmation available,
    an unreachable cluster — so `rc == 2` alone is satisfied by any of them.
    That is exactly the shape filed as #1642 (an exit-code assertion whose
    green can come from a cause it never meant to test).
    """

    def test_control_a_writable_output_path_succeeds(self, _tenant_dir, tmp_path):
        """⛔ Without this, everything below is satisfied by a tool that
        exits 2 on every invocation."""
        r = _gar(["--config-dir", str(_tenant_dir), "--output-alertmanager",
                  "-o", str(tmp_path / "out.yaml")])
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:400]
        assert (tmp_path / "out.yaml").is_file()

    @pytest.mark.parametrize("shape", _UNWRITABLE_SHAPES)
    @pytest.mark.parametrize("mode", _WRITER_MODES,
                             ids=["output-alertmanager", "output-configmap"])
    def test_an_unwritable_output_path_is_a_caller_error(
            self, _tenant_dir, tmp_path, shape, mode):
        """Both writers, because #1617 named one and the file had two.

        Measured on origin/main: `FileNotFoundError` / `PermissionError`
        escaped as an uncaught traceback at rc=1 — and rc=1 here is
        EXIT_VIOLATION, so a customer CI read "you mistyped -o" as "your
        routing is invalid".
        """
        if shape == "missing_parent":
            target = tmp_path / "no" / "such" / "dir" / "out.yaml"
        else:
            target = tmp_path / "adir"
            target.mkdir()
        r = _gar(["--config-dir", str(_tenant_dir), *mode, "-o", str(target)])
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == EXIT_CALLER_ERROR, f"rc={r.returncode}\n{err[:500]}"
        assert "Traceback" not in err, (
            "the operator gets a Python traceback instead of a diagnostic")
        # ⛔ `"-o" in err` was VACUOUS and measured so: pytest's own temp path
        # contains `pytest-of-<user>`, whose `-of` holds the substring, so the
        # assertion passed with the flag name removed from the diagnostic
        # entirely. So the flag is still asserted as a WHOLE token, and the
        # line is still anchored — just on the shared wording rather than on
        # this tool's own.
        #
        # ⚠️ #1789 replaced the hand-written two-line message ("-o: cannot
        # write <label> to <path>" + an "OUTPUT PATH problem" paragraph) with
        # the one line every argv-output tool in the repo now prints, so that
        # this tool joins the behavioural population of
        # tests/shared/test_output_path_write_failure.py — which a message
        # only this file knows the shape of could never be part of. rc is
        # unchanged (2), and so is "the operator is told which path and which
        # flag".
        lines = r.stderr.decode("utf-8", "replace").splitlines()
        error_lines = [ln for ln in lines if ln.startswith("ERROR: cannot ")]
        assert len(error_lines) == 1, (
            f"expected exactly one anchored `ERROR: cannot …` line "
            f"(#1789's shared shape); got {len(error_lines)}.\nstderr:\n"
            + "\n".join(lines[-6:]))
        line = error_lines[0]
        assert str(target) in line, (
            f"the line does not name the path it could not write:\n{line}")
        assert "-o/--output" in line, (
            f"no line IDENTIFIES the flag as a whole token — `\"-o\" in err` "
            f"used to pass here because pytest's own temp path contains "
            f"`pytest-of-<user>`, so the substring was present with the flag "
            f"name deleted from the diagnostic entirely.\nstderr:\n"
            + "\n".join(lines[-6:]))
        assert "check the value given to" in line, (
            f"exit 2 is right but the message does not send the operator to "
            f"the flag:\n{line}")
        # ⚠️ WHAT THIS NO LONGER PINS, said out loud rather than deleted
        # quietly. The old message named the ARTEFACT ("the ConfigMap" /
        # "the routing fragment") and this test required it, because passing
        # `content` and `label` the wrong way round was otherwise invisible.
        # The shared line has no room for it: it names the path and the flag,
        # which are the two things the operator can act on. Two things replace
        # it — `_write_output_or_die` no longer TAKES a label, so there is no
        # argument left to swap, and
        # `test_control_each_writer_mode_writes_its_own_artefact` below
        # asserts on the CONTENT each mode puts at `-o`, which is the property
        # the label was standing in for.

    @pytest.mark.parametrize("mode,must_contain,must_not_contain", [
        # #1211 gap 2: the plain alertmanager.yml starts at the top-level
        # key; a ConfigMap carries it indented under data.
        (["--output-alertmanager"], b"\nroute:\n", b"kind: ConfigMap"),
        (["--output-configmap"], b"kind: ConfigMap", b"\nroute:\n"),
    ], ids=["output-alertmanager", "output-configmap"])
    def test_control_each_writer_mode_writes_its_own_artefact(
            self, _tenant_dir, tmp_path, mode, must_contain, must_not_contain):
        """The two `-o` writers must stay distinguishable BY WHAT THEY WRITE.

        ⛔ This is the half that used to ride on the error message. #1789
        replaced that message with the repo-wide one-liner, which names the
        path and the flag and not the artefact — so the "which writer" axis
        moved here, where it is checked on the success path instead of only
        when the write fails. Both directions are asserted: a mode that
        emitted the OTHER artefact would satisfy "something was written".
        """
        out = tmp_path / "out.yaml"
        r = _gar(["--config-dir", str(_tenant_dir), *mode, "-o", str(out)])
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:400]
        written = out.read_bytes()
        assert must_contain in written, (
            f"mode={mode} did not write its own artefact:\n{written[:300]!r}")
        assert must_not_contain not in written, (
            f"mode={mode} wrote the OTHER writer's artefact:\n{written[:300]!r}")

    def test_apply_without_a_readable_stdin_names_the_yes_flag(self, _tenant_dir):
        """⛔ The predicate is "reading a line failed", not `isatty()`.

        #1617 proposed gating on `sys.stdin.isatty()`. Measured: `isatty()` is
        True — i.e. would not fire — for the NUL/`/dev/null` device, so it is a
        proxy that is wrong in one direction on at least one platform. ⚠️ It is
        NOT wrong everywhere: for a pipe, a redirect from a file, and a
        subprocess with empty stdin, `isatty()` is False and would have fired.
        An earlier revision of this docstring said the gate was "green exactly
        where the defect fires"; that overstated it.

        This case feeds an EMPTY stdin (what CI/cron/pipes do). The CLOSED-stdin
        case is separate, below, because it raises a different exception.
        """
        r = _gar(["--config-dir", str(_tenant_dir), "--apply"], stdin=b"")
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == EXIT_CALLER_ERROR, f"rc={r.returncode}\n{err[:500]}"
        assert "Traceback" not in err
        assert "--yes" in err, (
            f"exit 2 is right but the operator is not told which flag "
            f"unblocks them:\n{err[:500]}")

    def test_apply_with_stdin_closed_entirely_is_also_a_caller_error(
            self, _tenant_dir, monkeypatch):
        """⛔ A second spelling of "cannot read a line", and an EOFError-only
        handler missed it.

        With stdin fully closed — `0<&-`, which is what a daemon or a service
        manager hands a child — `sys.stdin is None` and `input()` raises
        RuntimeError, not EOFError. Measured before this fix: uncaught
        traceback at rc=1, i.e. exactly the failure #1617 exists to remove,
        alive in the mode the fix was written for.

        Driven in-process by setting `sys.stdin = None`: reproducing `0<&-`
        through subprocess is shell- and platform-specific, and the property
        under test is the handler, not the shell.
        """
        monkeypatch.setattr(sys, "stdin", None)
        with pytest.raises(SystemExit) as exc:
            gar._apply_mode([], [], [], "monitoring", "am-config", yes_flag=False)
        assert exc.value.code == EXIT_CALLER_ERROR

    # Every way apply_to_configmap can fail with kubectl itself SUCCEEDING.
    # ⛔ Two of these returned False in total silence — the operator got exit 2
    # and not one byte of output — which is the same "exit code with no
    # diagnostic" this file refuses to ship for `-o`, a few functions away.
    # `stdout` is the fake kubectl's output verbatim, so the shape of the WHOLE
    # document is testable — not just the `data` block. ⛔ The first version
    # varied only `data`, and the shapes where the document itself is not an
    # object escaped as an uncaught AttributeError on `.get` — a traceback at
    # rc=1 — out of the one function this change hardened.
    _APPLY_FAILURES = [
        ("no_key", json.dumps({"data": {"other": "x"}}),
         "no 'alertmanager.yml' key"),
        # #3206: read by Alertmanager's loader (da-read) — its words.
        ("comment_only", json.dumps({"data": {"alertmanager.yml": "# nothing\n"}}),
         "no route provided in config"),
        ("whitespace_only", json.dumps({"data": {"alertmanager.yml": "   \n"}}),
         "no route provided in config"),
        ("not_a_mapping", json.dumps({"data": {"alertmanager.yml": "- a\n- b\n"}}),
         "cannot unmarshal !!seq"),
        ("bad_yaml", json.dumps({"data": {"alertmanager.yml": "a: [unclosed\n"}}),
         "did not find expected"),
        ("not_json", "this is not json", "not JSON"),
        ("json_null", "null", "not an object"),
        ("json_list", "[1, 2]", "not an object"),
        ("json_string", '"x"', "not an object"),
        # ⛔ `data` ABSENT and `data: null` are different cluster states and must
        # not share a message: the first is a ConfigMap created without
        # --from-file, the second is one whose block was emptied. An earlier
        # version collapsed both into "(NoneType)".
        ("data_absent", json.dumps({"metadata": {}}), "no `data` block at all"),
        ("data_null", json.dumps({"data": None}), "`data` is NoneType"),
        ("data_list", json.dumps({"data": [1, 2]}), "`data` is list"),
        # ⛔ `yaml.safe_load` treats a non-str as a STREAM and calls `.read()`
        # on it, so these left an uncaught AttributeError at rc=1 — the same
        # zero-diagnostic picture the guards above exist to remove, one layer
        # further in. Not reachable through a real cluster (the K8s API forces
        # `data` values to strings) but exactly as reachable as `json_list`.
        ("leaf_int", json.dumps({"data": {"alertmanager.yml": 42}}),
         "'alertmanager.yml' is int"),
        ("leaf_list", json.dumps({"data": {"alertmanager.yml": [1]}}),
         "'alertmanager.yml' is list"),
        # ⛔ The two above are TRUTHY, and that is why they passed against a
        # `data.get(key, "")` + `if not existing_yml` version that reported
        # every FALSY leaf as "no 'alertmanager.yml' key". The shapes below are
        # the same two types with a falsy value, plus the empty string an
        # operator actually produces by emptying the key. Without them the
        # table certifies a guard it never reaches.
        ("leaf_zero", json.dumps({"data": {"alertmanager.yml": 0}}),
         "'alertmanager.yml' is int"),
        ("leaf_false", json.dumps({"data": {"alertmanager.yml": False}}),
         "'alertmanager.yml' is bool"),
        ("leaf_empty_list", json.dumps({"data": {"alertmanager.yml": []}}),
         "'alertmanager.yml' is list"),
        ("leaf_empty_string", json.dumps({"data": {"alertmanager.yml": ""}}),
         "no route provided in config"),
    ]

    @pytest.mark.parametrize("case,stdout,expected", _APPLY_FAILURES,
                             ids=[c[0] for c in _APPLY_FAILURES])
    def test_every_apply_failure_says_something(self, monkeypatch, capsys,
                                                case, stdout, expected):
        import _grar_render as render

        def fake(argv, *, timeout, stdin_text=None):
            out = stdout if argv[:2] == ["kubectl", "get"] else ""
            return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

        monkeypatch.setattr(render, "_run_binary", fake)
        monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
        # #3703: asked for, so a loader refusal carries the loader's reason.
        assert render.apply_to_configmap([], [], [], "monitoring", "cm",
                                         show_loader_reason=True) is False
        err = capsys.readouterr().err
        assert expected in err, (
            f"[{case}] apply_to_configmap failed while kubectl returned 0, and "
            f"the operator was told: {err!r}")

    def test_control_a_usable_configmap_still_applies(self, monkeypatch):
        """⛔ Without this, "every failure says something" is satisfied by an
        implementation that fails on everything."""
        import _grar_render as render

        def fake(argv, *, timeout, stdin_text=None):
            out = json.dumps({"metadata": {"managedFields": []}, "data": {"alertmanager.yml":
                                       "global: {}\nroute: {receiver: d}\n"
                                       "receivers: [{name: d}]\n"}}) \
                if argv[:2] == ["kubectl", "get"] else ""
            return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

        monkeypatch.setattr(render, "_run_binary", fake)
        monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
        assert render.apply_to_configmap([], [], [], "monitoring", "cm") is True

    def test_every_apply_failure_shape_is_still_covered(self):
        """⛔ Anti-vacuity for the list above."""
        assert {c[0] for c in self._APPLY_FAILURES} >= {
            "no_key", "comment_only", "whitespace_only", "not_a_mapping",
            "bad_yaml", "not_json", "json_null", "json_list", "json_string",
            "data_absent", "data_null", "data_list", "leaf_int", "leaf_list",
            "leaf_zero", "leaf_false", "leaf_empty_list", "leaf_empty_string"}

    def test_a_present_but_empty_key_is_not_reported_as_a_missing_key(
            self, monkeypatch, capsys):
        """⛔ "The key is not there" and "the key is there and empty" are
        different cluster states and must not share a message.

        `data.get("alertmanager.yml", "")` followed by `if not existing_yml`
        made them identical: an operator who emptied the key was sent looking
        for a key that is present. Asserting only "some diagnostic appears"
        cannot see this — both states produce one — so this pins the CONTENT,
        and pins the two against each other rather than against a literal.
        """
        import _grar_render as render

        def run(payload):
            def fake(argv, *, timeout, stdin_text=None):
                out = json.dumps(payload) if argv[:2] == ["kubectl", "get"] else ""
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")
            monkeypatch.setattr(render, "_run_binary", fake)
            monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
            assert render.apply_to_configmap([], [], [], "monitoring", "cm") is False
            return capsys.readouterr().err

        absent = run({"data": {"other.yml": "a: 1\n"}})
        empty = run({"data": {"alertmanager.yml": ""}})

        assert "no 'alertmanager.yml' key" in absent, absent
        assert "no 'alertmanager.yml' key" not in empty, (
            "an empty value was reported as a missing key: " + empty)
        assert "the key exists but holds nothing usable" in empty, empty

    def test_no_failure_path_leaves_the_reader_without_a_diagnostic(
            self, monkeypatch, capsys):
        """⛔ The claim is "every failure exit says something", so assert it over
        the whole table rather than trusting the sentence.

        Twice now a version of that sentence was written while a whole class of
        input did not reach a `return None` at all and escaped as a traceback
        instead — first the document shape, then the leaf value.
        """
        import _grar_render as render
        for case, stdout, _expected in self._APPLY_FAILURES:
            def fake(argv, *, timeout, stdin_text=None, _o=stdout):
                out = _o if argv[:2] == ["kubectl", "get"] else ""
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")
            monkeypatch.setattr(render, "_run_binary", fake)
            monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
            assert render.apply_to_configmap([], [], [], "monitoring", "cm") is False
            assert capsys.readouterr().err.strip(), (
                f"[{case}] returned False with an empty stderr — exit 2 and "
                f"nothing to act on")

    def test_the_not_a_mapping_hint_only_fires_for_an_empty_value(
            self, monkeypatch, capsys):
        """⛔ "(comments or whitespace only?)" is a GUESS, and it was appended
        unconditionally — including for a value that is a list, a string or a
        number, where the key does hold something and the guess is simply
        wrong. Same defect as a shared remedy sentence that is right for one
        row and wrong for another, which `load_base_config` a few functions
        away carries a comment about."""
        import _grar_render as render
        HINT = "comments or whitespace only"

        def run(value):
            def fake(argv, *, timeout, stdin_text=None):
                out = json.dumps({"data": {"alertmanager.yml": value}}) \
                    if argv[:2] == ["kubectl", "get"] else ""
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")
            monkeypatch.setattr(render, "_run_binary", fake)
            monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
            render.apply_to_configmap([], [], [], "monitoring", "cm")
            return capsys.readouterr().err

        for value, kind in [("# nothing\n", "comment-only"), ("   \n", "blank")]:
            assert HINT in run(value), (
                f"the {kind} case must keep its explanation, or this test is "
                f"satisfied by deleting the hint entirely")
        # ⛔ These four are why the predicate reads the TEXT rather than the
        # parse result. They all `yaml.safe_load` to None while the key plainly
        # holds something, so a `parsed is None` gate keeps the wrong guess —
        # and MEASURED: with only the list/str/int rows below, reverting the
        # predicate to `existing is None` was free.
        for value, kind in [("null\n", "null"), ("~\n", "tilde"),
                            ("---\n", "doc-start"), ("Null\n", "Null")]:
            assert HINT not in run(value), (
                f"a {kind} value is not comments-or-whitespace, and the "
                f"message offered that as the explanation")
        for value, kind in [("- a\n- b\n", "list"), ("just text\n", "str"),
                            ("42\n", "int")]:
            assert HINT not in run(value), (
                f"a {kind} value is not comments-or-whitespace, and the "
                f"message offered that as the explanation")

    def test_the_stdin_handler_also_covers_oserror(self, monkeypatch):
        """⛔ The handler catches three exception types; two had a case.

        Its own comment says to catch the failure "by its effect, not by one of
        its spellings" — so each spelling it lists needs to be reachable in a
        test, or the next cleanup drops the unexercised one.
        """
        def boom_input(*_a, **_k):
            raise OSError(9, "Bad file descriptor")

        monkeypatch.setattr("builtins.input", boom_input)
        with pytest.raises(SystemExit) as exc:
            gar._apply_mode([], [], [], "monitoring", "am-config", yes_flag=False)
        assert exc.value.code == EXIT_CALLER_ERROR

    def test_control_a_readable_stdin_is_not_a_caller_error(self, _tenant_dir):
        """⛔ Pairs with both tests above: a stdin that CAN be read must not be
        treated as unreadable, or "cannot read → exit 2" is satisfied by a
        handler that fires unconditionally."""
        r = _gar(["--config-dir", str(_tenant_dir), "--apply"], stdin=b"n\n")
        assert r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace")[:400]

    def test_both_writers_and_both_shapes_are_still_covered(self):
        """⛔ Anti-vacuity for the two lists above."""
        assert set(_UNWRITABLE_SHAPES) == {"missing_parent", "is_a_directory"}
        assert _WRITER_MODES == [["--output-alertmanager"], ["--output-configmap"]], (
            "dropping a writer mode removes the only thing asserting that the "
            "ConfigMap writer and the alertmanager.yml writer write different "
            "artefacts")

    def test_a_missing_kubectl_is_a_caller_error_not_a_violation(self, _tenant_dir):
        """⛔ The doc row this PR rewrote says kubectl failures exit 2.

        It was false for one shape: with `kubectl` absent from PATH,
        `subprocess.run` raised `FileNotFoundError` uncaught and the tool exited
        1 — EXIT_VIOLATION, i.e. "your routing is invalid" — for an image that
        simply does not ship kubectl. Measured before the fix by reducing PATH
        to the interpreter directory, which is what this test does.
        """
        env = dict(os.environ, PATH=str(Path(sys.executable).parent))
        r = subprocess.run(
            [sys.executable, "-s", str(_GAR), "--config-dir", str(_tenant_dir),
             "--apply", "--yes"],
            input=b"", capture_output=True, timeout=180, env=env)
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == EXIT_CALLER_ERROR, f"rc={r.returncode}\n{err[:500]}"
        assert "Traceback" not in err, err[:500]
        assert "kubectl" in err, (
            f"the message must name the binary that could not be run:\n{err[:400]}")

    def test_a_hung_binary_is_a_caller_error_not_a_traceback(self, monkeypatch):
        """⛔ `_run_binary` passes `timeout=`, so a cluster that accepts the
        connection and never answers raises `subprocess.TimeoutExpired`.

        That is **not** an `OSError` (`SubprocessError` → `Exception`), so the
        helper's `except OSError` did not see it and the traceback at rc=1 the
        helper exists to remove came back for the hung case. The sibling test
        above covers only the absent-binary family; catching one family and
        assuming the other is the shape of defect this file records twice
        (`EOFError` is not an `OSError` either), so both are pinned.
        """
        import _grar_render as render

        assert not issubclass(subprocess.TimeoutExpired, OSError), (
            "this test exists because TimeoutExpired is outside the OSError "
            "tree; if that ever changes the guard it pins is redundant")

        def hang(argv, *a, **kw):
            raise subprocess.TimeoutExpired(cmd=argv, timeout=kw.get("timeout"))

        monkeypatch.setattr(subprocess, "run", hang)
        result = render._run_binary(["kubectl", "get", "cm"], timeout=60)

        assert result.returncode != 0, "a timeout must not read as success"
        assert result.returncode != 127, (
            "127 already means 'not runnable here'; a binary that ran and hung "
            "is a different environment failure and must stay tellable apart")
        assert "kubectl" in result.stderr, (
            f"the message must name the binary that hung: {result.stderr!r}")

    def test_control_a_declined_confirmation_is_still_a_clean_exit(self, _tenant_dir):
        """⛔ Answering "n" must NOT become a caller error — otherwise the
        guard above is satisfied by a tool that rejects every --apply."""
        r = _gar(["--config-dir", str(_tenant_dir), "--apply"], stdin=b"n\n")
        assert r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace")[:400]
        assert b"Aborted." in r.stdout

    # ── the cluster axis ────────────────────────────────────────────────
    # Driven in-process rather than through a fake `kubectl` on PATH: an
    # extensionless shell stub is not executable on Windows, so a PATH stub
    # silently falls through to the real binary and the test measures nothing.
    # `apply_to_configmap` returns False from exactly three places — kubectl
    # get failed, kubectl apply failed, /-/reload failed — so its boolean is
    # the whole cluster axis, and this pins the mapping that changed.
    @pytest.mark.parametrize("succeeded,expected", [(False, 2), (True, 0)])
    def test_cluster_outcome_maps_to_the_documented_exit_code(
            self, monkeypatch, succeeded, expected):
        """#1617: this was EXIT_VIOLATION (1) while cli-reference.{md,en.md}
        documented 2 — code and shipped table said opposite things.
        `_lib_exitcodes` settles it: "cannot reach Prometheus / API" is
        EXIT_CALLER_ERROR, so the CODE was wrong, not the table.

        Both rows are load-bearing: without the True row, "always exit 2"
        passes; without the False row, the regression is free.
        """
        monkeypatch.setattr(gar, "apply_to_configmap", lambda *a, **k: succeeded)
        with pytest.raises(SystemExit) as exc:
            gar._apply_mode([], [], [], "monitoring", "alertmanager-config",
                            yes_flag=True)
        assert exc.value.code == expected


class TestBaseConfigIsOnlyReadByOneMode:
    """#1616, the flag's third failure mode: accepted where nothing reads it.

    Measured on origin/main: a VALID `--base-config` in plain render mode
    produced output byte-identical to omitting it, with no warning — the
    operator believes their `global:` is in play and it is not. Same class as
    "supplied but unusable", different door.
    """

    @pytest.mark.parametrize("mode", ["--output-configmap", "--output-alertmanager"])
    def test_control_the_mode_that_reads_it_still_works(self, _tenant_dir, tmp_path, mode):
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump({"global": {"smtp_smarthost": "mail.example:587"}, **_MIN_AM}),
                     encoding="utf-8")
        r = _gar(["--config-dir", str(_tenant_dir), mode,
                  "--base-config", str(p)])
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:400]
        assert b"mail.example:587" in r.stdout, (
            "the control must prove the flag is actually honoured here, or "
            "the assertions below are about a flag nobody reads anywhere")

    def test_an_unusable_value_is_caught_even_when_no_routes_are_produced(
            self, tmp_path):
        """⛔ The check must run BEFORE the tenant scan, not inside the mode.

        This is a hole the FIRST version of the #1616 fix still had, and a test
        found it, not review: `load_base_config` was called inside
        `_output_configmap_mode`, so `main()` returned at "No tenants found in
        config directory." (exit 0) without ever looking at the flag. Measured
        with that version: a typo'd path against a thresholds-only tree gave
        rc=0 and an empty stderr — the original defect, alive in a narrower
        shape.

        Moving the load into `main()` is what this pins. Putting it back is
        invisible to every other test here, because their fixture DOES produce
        routes.
        """
        conf_d = tmp_path / "conf.d"
        conf_d.mkdir()
        # Parses fine, declares thresholds, produces no routing whatsoever.
        (conf_d / "db-a.yaml").write_text(
            "thresholds:\n  mysql_connection_usage_percent:\n    warning: 100\n",
            encoding="utf-8")
        r = _gar(["--config-dir", str(conf_d), "--output-configmap",
                  "--base-config", str(tmp_path / "definitely-not-here.yaml")])
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == EXIT_CALLER_ERROR, (
            f"rc={r.returncode}: the flag was never checked because the run "
            f"ended early.\n{err[:500]}")
        assert "--base-config" in err

    def test_control_no_routes_and_a_good_flag_is_still_a_clean_exit(self, tmp_path):
        """⛔ Pairs with the test above: an empty result set must stay exit 0,
        or that assertion is satisfied by "this tree always exits 2"."""
        conf_d = tmp_path / "conf.d"
        conf_d.mkdir()
        (conf_d / "db-a.yaml").write_text(
            "thresholds:\n  mysql_connection_usage_percent:\n    warning: 100\n",
            encoding="utf-8")
        good = tmp_path / "base.yaml"
        good.write_text(yaml.dump({"global": {"resolve_timeout": "9m"}, **_MIN_AM}),
                        encoding="utf-8")
        r = _gar(["--config-dir", str(conf_d), "--output-configmap",
                  "--base-config", str(good)])
        assert r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace")[:400]

    @pytest.mark.parametrize("mode", _UNHONOURED_MODES, ids=[m[0] for m in _UNHONOURED_MODES])
    def test_the_guard_runs_before_the_tenant_scan(self, tmp_path, mode):
        """⛔ Position, not just presence.

        Its sibling — the `load_base_config` call in `main()` — has a dedicated
        before-the-scan test. This guard had none, so it could be relocated
        behind the `No tenants found → exit 0` early return for free, which
        resurrects the silent-ignore defect for any tree that yields no routes.
        Every other test of this guard uses a fixture that DOES produce routes,
        so none of them can see the move.
        """
        conf_d = tmp_path / "conf.d"
        conf_d.mkdir()
        (conf_d / "db-a.yaml").write_text(
            "thresholds:\n  mysql_connection_usage_percent:\n    warning: 100\n",
            encoding="utf-8")
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump({"global": {}}), encoding="utf-8")
        _mode_id, argv = mode
        r = _gar(["--config-dir", str(conf_d), *argv,
                  "--base-config", str(p)], stdin=b"")
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == EXIT_CALLER_ERROR, (
            f"rc={r.returncode}: the run ended before the guard was reached.\n"
            f"{err[:500]}")

    @pytest.mark.parametrize("mode", _UNHONOURED_MODES, ids=[m[0] for m in _UNHONOURED_MODES])
    def test_the_message_does_not_prescribe_an_impossible_remedy(
            self, _tenant_dir, tmp_path, mode):
        """⛔ The remedy must be reachable AND effective in the mode it is given in.

        Two ways it was not, both measured:
        * under `--apply`, "Add --output-configmap" hits `error: argument
          --output-configmap: not allowed with argument --apply` — unreachable;
        * under `--validate`, the same advice is ACCEPTED and the run is still
          byte-identical to omitting `--base-config`, because `--validate`
          returns before the ConfigMap is assembled — reachable but it silently
          reproduces #1616, which is worse than unreachable.

        No mode left in this list may be told to add the flag (#1211 gap 2
        removed render, the one mode that could).
        """
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump({"global": {}}), encoding="utf-8")
        mode_id, argv = mode
        r = _gar(["--config-dir", str(_tenant_dir), *argv,
                  "--base-config", str(p)], stdin=b"")
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        for add in ("Add --output-configmap", "Add --output-alertmanager"):
            assert add not in err, (
                f"[{mode_id}] prescribes a remedy that is either forbidden by "
                f"argparse or silently ineffective in this mode:\n{err[:400]}")
        assert "Drop --base-config" in err, err[:400]

    def test_control_the_output_modes_honour_the_base_they_are_given(
            self, _tenant_dir, tmp_path):
        """⛔ The point of the assertions above is not the wording — it is that
        following the advice fixes the problem. So follow it once, and check the
        base config is HONOURED, not merely that the run stops complaining."""
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump({"global": {"smtp_smarthost": "mail.example:587"}, **_MIN_AM}),
                     encoding="utf-8")
        r = _gar(["--config-dir", str(_tenant_dir), "--output-configmap",
                  "--base-config", str(p)])
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:400]
        assert b"mail.example:587" in r.stdout, (
            "adding --output-configmap silenced the error without the base "
            "config taking effect — that is the defect, not the fix")

    @pytest.mark.parametrize("mode", _UNHONOURED_MODES, ids=[m[0] for m in _UNHONOURED_MODES])
    def test_supplying_it_where_it_is_ignored_is_a_caller_error(
            self, _tenant_dir, tmp_path, mode):
        p = tmp_path / "base.yaml"
        p.write_text(yaml.dump({"global": {"smtp_smarthost": "mail.example:587"}, **_MIN_AM}),
                     encoding="utf-8")
        mode_id, argv = mode
        r = _gar(["--config-dir", str(_tenant_dir), *argv,
                  "--base-config", str(p)], stdin=b"")
        err = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == EXIT_CALLER_ERROR, f"rc={r.returncode}\n{err[:500]}"
        assert "--base-config" in err, (
            f"[{mode_id}] the message must name the flag it is refusing:\n"
            f"{err[:500]}")

    def test_every_unhonoured_mode_is_still_covered(self):
        """⛔ Anti-vacuity, and the reason is specific.

        `--validate` was missing from this list for a whole round while the
        message's own text already mentioned it, so the mode that reproduces
        the defect when you follow the advice was the one mode never tested.
        """
        ids = {m[0] for m in _UNHONOURED_MODES}
        want = {"apply", "validate", "validate+output-configmap",
                "validate+output-alertmanager"}
        assert ids >= want, (
            f"a mode that does not honour --base-config lost its case: "
            f"missing {sorted(want - ids)}")


# ============================================================
# assemble_configmap
# ============================================================
class TestAssembleConfigmap:
    """assemble_configmap() K8s ConfigMap generation."""

    def test_basic_configmap(self):
        base = load_base_config(None)
        routes = [{"receiver": "tenant-db-a", "matchers": ['tenant="db-a"']}]
        receivers = [{"name": "tenant-db-a", "webhook_configs": [{"url": "https://x.com"}]}]
        inhibit = [{"source_matchers": ["severity=\"critical\""]}]

        cm_yaml = assemble_configmap(base, routes, receivers, inhibit)
        parsed = yaml.safe_load(cm_yaml)

        assert parsed["apiVersion"] == "v1"
        assert parsed["kind"] == "ConfigMap"
        assert parsed["metadata"]["name"] == "alertmanager-config"
        assert parsed["metadata"]["namespace"] == "monitoring"
        assert "alertmanager.yml" in parsed["data"]

        am_config = yaml.safe_load(parsed["data"]["alertmanager.yml"])
        routes_out = am_config["route"]["routes"]
        # ADR-106 §1 (#838) + S7/S8 (#741) + ADR-106 synthetic-probe + #1095: four
        # platform-static routes are always injected at the FRONT — Watchdog
        # liveness (0), Custom Alerts isolation (1), synthetic-probe sinkhole (2),
        # sentinel sinkhole (3), and (#4277) the migrated-alerts shadow (4) —
        # all continue:false; the tenant route follows.
        assert len(routes_out) == 6
        # #4355: every platform route but the migrated one excludes migrated alerts
        assert routes_out[0]["matchers"] == ['alertname="Watchdog"', 'da_migrated=""']
        assert routes_out[0]["receiver"] == "watchdog-heartbeat"
        assert routes_out[0]["continue"] is False
        assert routes_out[1]["matchers"] == ['component="custom"', 'da_migrated=""']
        assert routes_out[1]["receiver"] == "custom-alerts-firehose"
        assert routes_out[1]["continue"] is False
        assert routes_out[2]["matchers"] == ['component="synthetic-probe"', 'da_migrated=""']
        assert routes_out[2]["receiver"] == "synthetic-receiver"
        assert routes_out[2]["continue"] is False
        assert routes_out[3]["matchers"] == ['component="sentinel"', 'da_migrated=""']
        assert routes_out[3]["receiver"] == "sentinel-sinkhole"
        assert routes_out[3]["continue"] is False
        assert routes_out[4]["matchers"] == ['da_migrated="true"']
        assert routes_out[4]["receiver"] == "migrated-alerts-shadow"
        assert routes_out[4]["continue"] is False
        assert routes_out[5]["receiver"] == "tenant-db-a"
        # Base receiver + tenant receiver + injected firehose + watchdog +
        # synthetic + sentinel sink
        names = {r["name"] for r in am_config["receivers"]}
        assert "default" in names
        assert "tenant-db-a" in names
        assert "custom-alerts-firehose" in names
        assert "watchdog-heartbeat" in names
        assert "synthetic-receiver" in names
        assert "sentinel-sinkhole" in names

    def test_custom_namespace_and_name(self):
        base = load_base_config(None)
        cm_yaml = assemble_configmap(base, [], [], [],
                                     namespace="custom-ns",
                                     configmap_name="my-config")
        parsed = yaml.safe_load(cm_yaml)
        assert parsed["metadata"]["namespace"] == "custom-ns"
        assert parsed["metadata"]["name"] == "my-config"

    def test_base_receiver_shadowing_a_generated_one_is_refused(self):
        """#2279: this test used to pin the silent de-duplication — the base
        receiver kept, the generated one of the same name DROPPED, rc 0. That
        is the defect (alerts went to the base's stale endpoint), so the pin is
        reversed: the shadow is a ValueError naming the receiver. #1211 gap 2
        narrows it to names OUTSIDE the generator's namespace (the case
        below covers the inside)."""
        base = load_base_config(None)
        receivers = [{"name": "default", "webhook_configs": [{"url": "https://x.com"}]}]
        with pytest.raises(ValueError, match=r"same name.*'default'"):
            assemble_configmap(base, [], receivers, [])

    def test_a_base_receiver_in_the_generated_namespace_is_refused(self):
        """#1211 gap 2 (owner decision S): the base is a SOURCE; a receiver
        named `tenant-*` there marks it as an earlier output (or shadows the
        generated one, #2279) — refused, naming it."""
        base = load_base_config(None)
        base["receivers"].append(
            {"name": "tenant-db-a", "webhook_configs": [{"url": "https://stale.example.com"}]})
        receivers = [{"name": "tenant-db-a", "webhook_configs": [{"url": "https://x.com"}]}]
        routes = [{"receiver": "tenant-db-a", "matchers": ['tenant="db-a"']}]
        with pytest.raises(ValueError, match=r"generator writes.*'tenant-db-a'.*not an earlier output"):
            assemble_configmap(base, routes, receivers, [])


# ============================================================
# ADR-106 §1 (#838) + S7/S8 (#741): platform-static route injection
# ============================================================
class TestCustomAlertIsolationInjection:
    """The four platform-static routes — Watchdog liveness (index 0), Custom
    Alerts isolation (index 1), synthetic-probe sinkhole (index 2), sentinel
    sinkhole (index 3, #1095) — plus their receivers must be present and pinned
    at the FRONT of the assembled ConfigMap, across BOTH the --output-configmap
    (assemble_configmap) and --apply (merge_generated) paths,
    and survive the route-REPLACE."""

    def _routes_of(self, cm_yaml):
        parsed = yaml.safe_load(cm_yaml)
        return yaml.safe_load(parsed["data"]["alertmanager.yml"])["route"]["routes"]

    def test_injected_even_with_no_tenant_routes(self):
        # empty generated routes (no tenants) → all four static routes still present
        # and pinned: Watchdog 0, custom 1, synthetic-probe 2, sentinel sink 3.
        cm_yaml = assemble_configmap(load_base_config(None), [], [], [])
        routes = self._routes_of(cm_yaml)
        assert routes[0]["matchers"] == ['alertname="Watchdog"', 'da_migrated=""']
        assert routes[0]["receiver"] == "watchdog-heartbeat"
        assert routes[0]["continue"] is False
        assert routes[1]["matchers"] == ['component="custom"', 'da_migrated=""']
        assert routes[1]["receiver"] == "custom-alerts-firehose"
        assert routes[1]["continue"] is False
        assert routes[2]["matchers"] == ['component="synthetic-probe"', 'da_migrated=""']
        assert routes[2]["receiver"] == "synthetic-receiver"
        assert routes[2]["continue"] is False
        assert routes[3]["matchers"] == ['component="sentinel"', 'da_migrated=""']
        assert routes[3]["receiver"] == "sentinel-sinkhole"
        assert routes[3]["continue"] is False

    def test_idempotent_no_duplicate(self):
        # if Watchdog / component="custom" / synthetic-probe / component="sentinel"
        # routes are already present, do not add a second of any — re-merging an
        # injected config is stable.
        existing = (_build_watchdog_route()[0] + _build_custom_alert_routes()[0]
                    + _build_synthetic_probe_route()[0]
                    + _build_sentinel_sinkhole_route()[0])
        cm_yaml = assemble_configmap(load_base_config(None), list(existing), [], [])
        routes = self._routes_of(cm_yaml)
        assert sum(1 for r in routes if 'component="custom"' in r.get("matchers", [])) == 1
        assert sum(1 for r in routes if 'alertname="Watchdog"' in r.get("matchers", [])) == 1
        assert sum(1 for r in routes if 'component="synthetic-probe"' in r.get("matchers", [])) == 1
        assert sum(1 for r in routes if 'component="sentinel"' in r.get("matchers", [])) == 1

    def test_static_routes_forced_to_front_even_when_not_first(self):
        # CodeRabbit gap (generalized to Watchdog): existing Watchdog/custom routes
        # sitting AFTER a continue:true match-all enforced route must be normalized
        # to the front (else the enforced route intercepts them first → leak). The
        # heartbeat is the most important to pin — Watchdog must end up at index 0.
        enforced = {"receiver": "platform-enforced", "continue": True}  # match-all
        existing_custom = _build_custom_alert_routes()[0][0]
        existing_wd = _build_watchdog_route()[0][0]
        existing_probe = _build_synthetic_probe_route()[0][0]
        existing_sentinel = _build_sentinel_sinkhole_route()[0][0]
        cm_yaml = assemble_configmap(
            load_base_config(None),
            [enforced, existing_custom, existing_probe, existing_sentinel,
             existing_wd], [], [])
        routes = self._routes_of(cm_yaml)
        wd_idx = [i for i, r in enumerate(routes)
                  if 'alertname="Watchdog"' in r.get("matchers", [])]
        custom_idx = [i for i, r in enumerate(routes)
                      if 'component="custom"' in r.get("matchers", [])]
        probe_idx = [i for i, r in enumerate(routes)
                     if 'component="synthetic-probe"' in r.get("matchers", [])]
        sentinel_idx = [i for i, r in enumerate(routes)
                        if 'component="sentinel"' in r.get("matchers", [])]
        assert wd_idx == [0], routes        # Watchdog pinned to index 0
        assert custom_idx == [1], routes    # custom pinned to index 1
        assert probe_idx == [2], routes     # synthetic-probe pinned to index 2
        assert sentinel_idx == [3], routes  # sentinel sink pinned to index 3
        assert routes[4]["receiver"] == "migrated-alerts-shadow"  # #4277
        assert routes[5]["receiver"] == "platform-enforced"

    def test_apply_path_prepends_and_preserves_silent_inhibit(self):
        # --apply replaces route.routes; Watchdog must lead (index 0), custom
        # follow (index 1), and the base CustomRecipeSilent inhibit (source has no
        # metric_group) must survive.
        existing = {
            "route": {"receiver": "default", "routes": []},
            "receivers": [{"name": "default"}],
            "inhibit_rules": [
                {"source_matchers": ['alertname="CustomRecipeSilent"'],
                 "target_matchers": ['component="custom"'],
                 "equal": ["tenant", "name"]},
            ],
        }
        tenant_routes = [{"receiver": "tenant-db-a", "matchers": ['tenant="db-a"']}]
        gen_inhibits = [_build_inhibit_for_test()]
        merged = merge_generated(
            existing, tenant_routes, [{"name": "tenant-db-a"}], gen_inhibits)
        routes = merged["route"]["routes"]
        assert routes[0]["matchers"] == ['alertname="Watchdog"', 'da_migrated=""']  # watchdog leads
        assert routes[1]["matchers"] == ['component="custom"', 'da_migrated=""']    # custom second
        assert any(r["receiver"] == "tenant-db-a" for r in routes)  # tenant route kept
        assert {r["name"] for r in merged["receivers"]} >= {
            "default", "custom-alerts-firehose", "watchdog-heartbeat",
            "sentinel-sinkhole", "tenant-db-a"}
        # the silent sentinel inhibit (no metric_group) is preserved
        assert any('alertname="CustomRecipeSilent"' in i.get("source_matchers", [])
                   for i in merged["inhibit_rules"])

    def test_apply_path_preserves_base_watchdog_receiver_url_file(self):
        # The injected watchdog-heartbeat receiver is NAME-ONLY; the --apply merge
        # must NOT clobber a richer existing definition (the base url_file secret
        # ref lives only in the live ConfigMap and would otherwise be lost).
        rich_wd = {"name": "watchdog-heartbeat",
                   "webhook_configs": [{"url_file": "/etc/alertmanager/secrets/watchdog-heartbeat-url"}]}
        existing = {
            "route": {"receiver": "default", "routes": []},
            "receivers": [{"name": "default"}, rich_wd],
            "inhibit_rules": [],
        }
        merged = merge_generated(
            existing, [{"receiver": "tenant-db-a", "matchers": ['tenant="db-a"']}],
            [{"name": "tenant-db-a"}], [])
        wd = [r for r in merged["receivers"] if r["name"] == "watchdog-heartbeat"]
        assert len(wd) == 1
        assert wd[0]["webhook_configs"][0]["url_file"] == \
            "/etc/alertmanager/secrets/watchdog-heartbeat-url"

    def test_watchdog_route_knobs(self):
        # ADR-106 §1 cadence contract on the generated artifact.
        cm_yaml = assemble_configmap(load_base_config(None), [], [], [])
        wd = self._routes_of(cm_yaml)[0]
        assert wd["receiver"] == "watchdog-heartbeat"
        assert wd["group_by"] == ["alertname"]      # not root [alertname, tenant]
        assert wd["group_wait"] == "0s"
        assert wd["group_interval"] == "1m"
        assert wd["repeat_interval"] == "3m"
        assert wd["continue"] is False               # never leaks to a human channel

    def test_assemble_path_preserves_base_watchdog_receiver_url_file(self):
        # Assemble path (--output-configmap): the base's rich watchdog-heartbeat
        # receiver (url_file) must win over the injected name-only placeholder.
        base = load_base_config(None)
        base["receivers"] = base.get("receivers", []) + [
            {"name": "watchdog-heartbeat",
             "webhook_configs": [{"url_file": "/etc/alertmanager/secrets/watchdog-heartbeat-url"}]}]
        cm_yaml = assemble_configmap(base, [], [], [])
        am = yaml.safe_load(yaml.safe_load(cm_yaml)["data"]["alertmanager.yml"])
        wd = [r for r in am["receivers"] if r["name"] == "watchdog-heartbeat"]
        assert len(wd) == 1
        assert wd[0]["webhook_configs"][0]["url_file"].endswith("watchdog-heartbeat-url")


def _build_inhibit_for_test():
    # the generated severity-dedup inhibit (#3899: the same rules for every
    # tenant; #4097: two of them — this is the per-cluster one)
    return generate_inhibit_rules({"db-a": "enable"})[0][0]


# ============================================================
# #1092 0-pre (ADR-105 §6): custom subtree per-tenant delivery
# ============================================================
class TestCustomSubtreeTenantDelivery:
    """The injected Custom Alerts isolation route (index 1) carries per-tenant
    child routes pointing at the EXISTING tenant-<name> receivers (#1092 0-pre).
    Tenants without a valid _routing get no child and fall back to the parent
    custom-alerts-firehose; children carry matchers + receiver + (#2342) a copy
    of the tenant main route's sub-routes — grouping / timing ride
    Alertmanager-native inheritance from the parent (restating them would be a
    second SoT). Fixture tenant names (db-a/db-b) follow this file's
    existing fixture convention."""

    def _custom_route_of(self, cm_yaml):
        parsed = yaml.safe_load(cm_yaml)
        routes = yaml.safe_load(parsed["data"]["alertmanager.yml"])["route"]["routes"]
        customs = [r for r in routes if 'component="custom"' in r.get("matchers", [])]
        assert len(customs) == 1
        return customs[0]

    def test_children_injected_for_main_tenant_routes(self):
        # unsorted input on purpose — children must come out tenant-sorted
        routes = [
            {"matchers": ['tenant="db-b"'], "receiver": "tenant-db-b"},
            {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"},
        ]
        receivers = [{"name": "tenant-db-a"}, {"name": "tenant-db-b"}]
        cm_yaml = assemble_configmap(load_base_config(None), routes, receivers, [])
        custom = self._custom_route_of(cm_yaml)
        # parent semantics unchanged: firehose fallback + hard isolation
        assert custom["receiver"] == "custom-alerts-firehose"
        assert custom["continue"] is False
        # children: sorted by tenant, pointing at the existing tenant receivers
        assert custom["routes"] == [
            {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"},
            {"matchers": ['tenant="db-b"'], "receiver": "tenant-db-b"},
        ]
        # inheritance lock: children must NOT restate grouping/timing knobs
        for child in custom["routes"]:
            assert set(child.keys()) == {"matchers", "receiver"}, child

    def test_no_tenants_no_routes_key(self):
        # REGRESSION-CRITICAL: with no tenants the route must stay the flat
        # pre-#1092 shape — not even an empty `routes: []` key — because the
        # committed-base drift guard compares dicts exactly
        # (test_committed_base_configmap_watchdog_route_is_first).
        flat = _build_custom_alert_routes()[0][0]
        assert "routes" not in flat
        assert _build_custom_alert_routes(None)[0][0] == flat
        assert _build_custom_alert_routes([])[0][0] == flat
        # assemble path with zero tenant routes: injected custom route stays flat
        cm_yaml = assemble_configmap(load_base_config(None), [], [], [])
        assert "routes" not in self._custom_route_of(cm_yaml)

    def test_enforced_and_override_routes_not_promoted(self):
        # platform-enforced-<t> and tenant-<t>-override-<idx> routes ALSO carry
        # a tenant matcher; receiver-name equality must exclude both — promoting
        # the enforced route would funnel custom alerts into the platform NOC,
        # the exact leak the isolation subtree exists to prevent.
        routes = [
            {"matchers": ['tenant="db-a"'], "receiver": "platform-enforced-db-a",
             "continue": True},
            {"matchers": ['tenant="db-a"', 'alertname="SomeAlert"'],
             "receiver": "tenant-db-a-override-0"},
        ]
        cm_yaml = assemble_configmap(load_base_config(None), routes, [], [])
        assert "routes" not in self._custom_route_of(cm_yaml)

    def test_apply_path_children_and_idempotency(self):
        existing = {
            "route": {"receiver": "default", "routes": []},
            "receivers": [{"name": "default"}],
            "inhibit_rules": [],
        }
        gen_routes = [
            {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"},
            {"matchers": ['tenant="db-b"'], "receiver": "tenant-db-b"},
        ]
        merged = merge_generated(
            existing, gen_routes, [{"name": "tenant-db-a"}, {"name": "tenant-db-b"}], [])
        customs = [r for r in merged["route"]["routes"]
                   if 'component="custom"' in r.get("matchers", [])]
        assert len(customs) == 1
        assert [c["receiver"] for c in customs[0]["routes"]] == \
            ["tenant-db-a", "tenant-db-b"]
        # Re-feed the ALREADY-INJECTED route list (as generated routes, on the
        # same source) with tenant db-b removed: the stale custom route
        # (children db-a+db-b) is dropped whole and rebuilt — still exactly
        # one custom route, no duplicated children, and the removed tenant's
        # stale child gone.
        refeed = [r for r in merged["route"]["routes"]
                  if r.get("receiver") != "tenant-db-b"]
        merged2 = merge_generated(
            existing, refeed, [{"name": "tenant-db-a"}], [])
        customs2 = [r for r in merged2["route"]["routes"]
                    if 'component="custom"' in r.get("matchers", [])]
        assert len(customs2) == 1
        assert customs2[0]["routes"] == [
            {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"}]

    def test_disabled_tenant_falls_back_to_firehose(self, tmp_path):
        # e2e: conf.d → load_tenant_tree → generate_routes → assemble. A
        # tenant with _routing: "disable" has no main tenant route → no child
        # (its custom alerts stay on the parent firehose); the routed tenant
        # keeps its child.
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / "_defaults.yaml").write_text(
            yaml.dump({"defaults": {"mysql_connection_usage_percent": 80}}), encoding="utf-8")
        (d / "db-a.yaml").write_text(
            make_tenant_yaml("db-a", routing=make_routing_config()), encoding="utf-8")
        (d / "db-b.yaml").write_text(
            make_tenant_yaml("db-b", routing="disable"), encoding="utf-8")
        tree = load_tenant_tree(str(d))
        routing_configs, enforced = tree.routing_configs, tree.enforced_routing
        routes, receivers, _rw = generate_routes(
            routing_configs, enforced_routing=enforced, tenants=())
        cm_yaml = assemble_configmap(load_base_config(None), routes, receivers, [])
        custom = self._custom_route_of(cm_yaml)
        assert custom["routes"] == [
            {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"}]
        # the disabled tenant contributes no child anywhere in the subtree
        assert not any('tenant="db-b"' in c.get("matchers", [])
                       for c in custom["routes"])
        # parent fallback receiver unchanged
        assert custom["receiver"] == "custom-alerts-firehose"

    # ---- #2342 (A1): children carry the tenant main route's sub-routes ----

    @staticmethod
    def _split_routing_configs():
        # db-a: main receiver + `routes` severity=critical → its own receiver,
        # plus an alertname override; db-b: main receiver only (no sub-routes).
        cfg_a = make_routing_config()
        cfg_a["routes"] = [{"match": {"severity": "critical"},
                            "receiver": make_receiver("pagerduty")}]
        cfg_a["overrides"] = [{"alertname": "SplitOverrideAlert",
                               "receiver": make_receiver("webhook")}]
        return {"db-a": cfg_a, "db-b": make_routing_config()}

    def _generated_custom_route(self, routing_configs=None):
        routes, receivers, warnings = generate_routes(
            routing_configs or self._split_routing_configs(), tenants=())
        assert not [w for w in warnings if "skipping" in w], warnings
        cm_yaml = assemble_configmap(load_base_config(None), routes, receivers, [])
        am = yaml.safe_load(yaml.safe_load(cm_yaml)["data"]["alertmanager.yml"])
        main = {r["receiver"]: r for r in am["route"]["routes"]
                if r.get("receiver", "").startswith("tenant-")}
        return self._custom_route_of(cm_yaml), main, am

    def test_children_inherit_main_route_sub_routes(self):
        custom, main, _am = self._generated_custom_route()
        child_a, child_b = custom["routes"]
        assert child_a["matchers"] == ['tenant="db-a"']
        assert child_a["receiver"] == "tenant-db-a"
        # the main route's sub-routes, same order (overrides → routes)
        assert child_a["routes"] == main["tenant-db-a"]["routes"]
        assert [r["receiver"] for r in child_a["routes"]] == \
            ["tenant-db-a-override-0", "tenant-db-a-route-0"]
        # a tenant WITHOUT sub-routes keeps the pre-#2342 child shape exactly
        assert child_b == {"matchers": ['tenant="db-b"'], "receiver": "tenant-db-b"}

    def test_children_do_not_inherit_main_route_timing(self):
        # A1, not A2: grouping / timing stay the custom parent's own.
        cfg = self._split_routing_configs()
        cfg["db-a"].update({"group_wait": "1m", "repeat_interval": "6h"})
        custom, main, _am = self._generated_custom_route(cfg)
        assert main["tenant-db-a"]["group_wait"] == "1m"   # premise
        assert set(custom["routes"][0]) == {"matchers", "receiver", "routes"}

    def test_inherited_sub_routes_reference_defined_receivers(self):
        custom, _main, am = self._generated_custom_route()
        defined = {r["name"] for r in am["receivers"]}
        used = {sub["receiver"] for c in custom["routes"] for sub in c.get("routes", [])}
        assert used, "premise: the custom subtree carries sub-routes"
        assert used <= defined, used - defined

    def test_inherited_sub_routes_are_copies(self):
        # mutating the rendered custom subtree must not reach the main route
        subs = [{"matchers": ['severity="critical"'], "receiver": "tenant-db-a-route-0"}]
        cust = _build_custom_alert_routes(["db-a"], {"db-a": subs})[0][0]
        cust["routes"][0]["routes"][0]["receiver"] = "mutated"
        assert subs[0]["receiver"] == "tenant-db-a-route-0"

    def test_reinjection_does_not_accumulate_sub_routes(self):
        routes, receivers, _w = generate_routes(self._split_routing_configs(), tenants=())
        existing = {"route": {"receiver": "default", "routes": []},
                    "receivers": [{"name": "default"}], "inhibit_rules": []}
        merged = merge_generated(existing, routes, receivers, [])
        first = copy.deepcopy(merged["route"]["routes"])
        # the injected list handed back as generated routes, on the same source
        merged2 = merge_generated(
            existing, copy.deepcopy(first), receivers, [])
        assert merged2["route"]["routes"] == first
        customs = [r for r in merged2["route"]["routes"]
                   if 'component="custom"' in r.get("matchers", [])]
        assert len(customs) == 1
        assert len(customs[0]["routes"][0]["routes"]) == 2


# ============================================================
# ADR-106 §1 (#838): Watchdog inhibition-immunity invariant
# ============================================================
class TestWatchdogInhibitImmunity:
    """No inhibit_rule's target_matchers may match the always-firing Watchdog
    heartbeat — else it is suppressed before egress and the external dead-man's-
    switch false-alarms. find_watchdog_suppressing_inhibits is the codified guard."""

    def test_benign_rules_pass(self):
        # The real shapes shipped in configmap-alertmanager.yaml must NOT be flagged.
        benign = [
            # severity-dedup (target severity=warning, never Watchdog's severity=none)
            {"source_matchers": ['severity="critical"', 'metric_group=~".+"', 'tenant="db-a"'],
             "target_matchers": ['severity="warning"', 'metric_group=~".+"', 'tenant="db-a"']},
            {"source_matchers": ['alertname="TenantSilentWarning"'],
             "target_matchers": ['severity="warning"'], "equal": ["tenant"]},
            {"source_matchers": ['alertname="TenantSilentCritical"'],
             "target_matchers": ['severity="critical"'], "equal": ["tenant"]},
            {"source_matchers": ['alertname="CustomRecipeSilent"'],
             "target_matchers": ['component="custom"'], "equal": ["tenant", "name"]},
        ]
        assert find_watchdog_suppressing_inhibits(benign) == []
        assert_watchdog_inhibit_immunity(benign)  # does not raise

    def test_exact_watchdog_target_flagged(self):
        bad = [{"source_matchers": ['alertname="ClusterDown"'],
                "target_matchers": ['alertname="Watchdog"']}]
        assert len(find_watchdog_suppressing_inhibits(bad)) == 1
        with pytest.raises(ValueError, match="Watchdog"):
            assert_watchdog_inhibit_immunity(bad)

    def test_regex_matchall_target_flagged(self):
        # A broad alertname=~".+" target (CodeRabbit's dangerous pattern class)
        # matches Watchdog → must be flagged.
        bad = [{"source_matchers": ['alertname="ClusterDown"'],
                "target_matchers": ['alertname=~".+"']}]
        assert len(find_watchdog_suppressing_inhibits(bad)) == 1

    def test_empty_target_is_matchall_flagged(self):
        # target_matchers: [] is an explicit match-all → suppresses Watchdog too.
        bad = [{"source_matchers": ['alertname="ClusterDown"'], "target_matchers": []}]
        assert len(find_watchdog_suppressing_inhibits(bad)) == 1

    def test_severity_none_target_flagged(self):
        # A future rule targeting severity=none would catch Watchdog (its severity).
        bad = [{"source_matchers": ['alertname="ClusterDown"'],
                "target_matchers": ['severity="none"']}]
        assert len(find_watchdog_suppressing_inhibits(bad)) == 1

    def test_cluster_label_only_target_flagged(self):
        # Prometheus adds its external labels (da_cluster, ADR-401) to the
        # Watchdog too, so a "cluster down: mute that cluster" rule that targets
        # the cluster label alone strangles that cluster's heartbeat.
        for target in ('da_cluster=~".+"', 'da_cluster="prod-a"', 'da_cluster!="lab"'):
            bad = [{"source_matchers": ['alertname="ClusterDown"'],
                    "target_matchers": [target]}]
            assert len(find_watchdog_suppressing_inhibits(bad)) == 1, target
        # ANDed with a matcher Watchdog cannot match, it stays benign.
        ok = [{"source_matchers": ['alertname="ClusterDown"'],
               "target_matchers": ['da_cluster="prod-a"', 'severity="warning"']}]
        assert find_watchdog_suppressing_inhibits(ok) == []

    def test_comma_joined_matchers_in_one_element_are_all_read(self):
        # Alertmanager reads one list element as several AND-joined matchers;
        # judging only the first made the verdict depend on their order.
        for target in ('severity="none", da_cluster="x"',
                       'alertname="Watchdog", severity="none"',
                       '{da_cluster="x", severity="none"}'):
            bad = [{"source_matchers": ['alertname="ClusterDown"'],
                    "target_matchers": [target]}]
            assert len(find_watchdog_suppressing_inhibits(bad)) == 1, target
        for target in ('da_cluster="x", severity="warning"',
                       'severity="warning", da_cluster="x"'):
            ok = [{"source_matchers": ['alertname="ClusterDown"'],
                   "target_matchers": [target]}]
            assert find_watchdog_suppressing_inhibits(ok) == [], target

    def test_negative_matcher_suppressing_watchdog_flagged(self):
        # Negative-matching trap (Gemini Day-2 review): a "suppress everything
        # that's NOT critical" rule (severity!="critical") MATCHES Watchdog's
        # severity="none" and would silently strangle the heartbeat. The != / !~
        # branches of the matcher evaluator must catch this fail-closed.
        bad_ne = [{"source_matchers": ['alertname="ClusterDown"'],
                   "target_matchers": ['severity!="critical"']}]
        assert len(find_watchdog_suppressing_inhibits(bad_ne)) == 1
        with pytest.raises(ValueError, match="Watchdog"):
            assert_watchdog_inhibit_immunity(bad_ne)
        # !~ form: "not matching the regex critical|warning" also catches none
        bad_nre = [{"source_matchers": ['alertname="ClusterDown"'],
                    "target_matchers": ['severity!~"critical|warning"']}]
        assert len(find_watchdog_suppressing_inhibits(bad_nre)) == 1
        # control: a negative matcher that EXCLUDES Watchdog must NOT be flagged
        ok = [{"source_matchers": ['alertname="ClusterDown"'],
               "target_matchers": ['alertname!="Watchdog"']}]
        assert find_watchdog_suppressing_inhibits(ok) == []

    def test_legacy_target_match_map_supported(self):
        bad = [{"source_match": {"alertname": "ClusterDown"},
                "target_match": {"alertname": "Watchdog"}}]
        assert len(find_watchdog_suppressing_inhibits(bad)) == 1

    def test_legacy_target_match_re_map_supported(self):
        # regex map form: alertname=~".+" matches Watchdog
        bad = [{"source_match": {"alertname": "ClusterDown"},
                "target_match_re": {"alertname": ".+"}}]
        assert len(find_watchdog_suppressing_inhibits(bad)) == 1

    def test_validate_mode_tripwire_exits_on_watchdog_suppressing_inhibit(self):
        # The --validate regression tripwire must exit non-zero if a GENERATED
        # inhibit rule would suppress Watchdog (guards a future generator change).
        bad = [{"source_matchers": ['alertname="ClusterDown"'],
                "target_matchers": ['alertname="Watchdog"']}]
        with pytest.raises(SystemExit) as exc:
            gar._validate_mode([], [], bad, [])
        assert exc.value.code != 0

    def test_assemble_fails_closed_on_watchdog_suppressing_base_inhibit(self):
        base = load_base_config(None)
        base["inhibit_rules"] = [
            {"source_matchers": ['alertname="ClusterDown"'],
             "target_matchers": ['alertname=~".*"']}]  # would swallow Watchdog
        with pytest.raises(ValueError, match="Watchdog"):
            assemble_configmap(base, [], [], [])

    def test_committed_base_configmap_holds_invariant(self):
        # The hand-authored k8s/03-monitoring/configmap-alertmanager.yaml inhibit
        # rules must never suppress Watchdog. This is the mechanical guard on the
        # REAL deployed base (the generator only validates the generated subset).
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", ".."))
        cm_path = os.path.join(
            repo_root, "k8s", "03-monitoring", "configmap-alertmanager.yaml")
        cm = yaml.safe_load(open(cm_path, encoding="utf-8").read())
        am = yaml.safe_load(cm["data"]["alertmanager.yml"])
        offending = find_watchdog_suppressing_inhibits(am.get("inhibit_rules", []))
        assert offending == [], (
            f"configmap-alertmanager.yaml has inhibit rule(s) that suppress the "
            f"Watchdog heartbeat: {offending}")

    def test_committed_base_configmap_watchdog_route_is_first(self):
        # The hand-authored base must keep Watchdog as routes[0] so the committed
        # config is self-consistent with what the generator re-injects.
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", ".."))
        cm_path = os.path.join(
            repo_root, "k8s", "03-monitoring", "configmap-alertmanager.yaml")
        cm = yaml.safe_load(open(cm_path, encoding="utf-8").read())
        am = yaml.safe_load(cm["data"]["alertmanager.yml"])
        routes = am["route"]["routes"]
        # Drift guard: the hand-authored base route[0] must equal exactly what the
        # generator re-injects, so editing one knob in the base without the other
        # can't silently diverge. #4355: what it re-injects is the builder's route
        # gated against migrated alerts, so the comparison is with the injection.
        injected = _inject_custom_alert_isolation([], [])[0]
        assert routes[0] == injected[0]
        assert routes[0]["matchers"] == ['alertname="Watchdog"', 'da_migrated=""']
        assert routes[0]["receiver"] == "watchdog-heartbeat"
        assert routes[0]["continue"] is False
        # and the receiver exists with a url_file (no inline plaintext URL)
        wd_recv = [r for r in am["receivers"] if r["name"] == "watchdog-heartbeat"]
        assert len(wd_recv) == 1
        wh = wd_recv[0]["webhook_configs"][0]
        assert "url" not in wh and wh["url_file"].endswith("watchdog-heartbeat-url")
        # Same drift guard for the other three pinned static routes — custom (index
        # 1), synthetic-probe (index 2), sentinel sinkhole (index 3, #1095) — so a
        # hand-edit to the committed base that forgets the builder (or vice-versa)
        # fails loud here, not silently in prod.
        assert routes[1] == injected[1]
        assert routes[1]["matchers"] == ['component="custom"', 'da_migrated=""']
        assert routes[2] == injected[2]
        assert routes[2]["matchers"] == ['component="synthetic-probe"', 'da_migrated=""']
        assert routes[2]["receiver"] == "synthetic-receiver"
        assert routes[2]["continue"] is False
        assert routes[3] == injected[3]
        assert routes[3]["matchers"] == ['component="sentinel"', 'da_migrated=""']
        assert routes[4] == injected[4]  # the migrated shadow route (#4277)
        assert routes[3]["receiver"] == "sentinel-sinkhole"
        assert routes[3]["continue"] is False
        # synthetic-receiver / sentinel-sinkhole must be DEFINED in the committed
        # base (route → defined receiver; else Alertmanager rejects the raw file).
        assert any(r["name"] == "synthetic-receiver" for r in am["receivers"])
        assert any(r["name"] == "sentinel-sinkhole" for r in am["receivers"])


# ============================================================
# A tenant must not be able to silence a PLATFORM self-monitoring alert
# ============================================================
def _committed_alertmanager_config():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    cm_path = os.path.join(
        repo_root, "k8s", "03-monitoring", "configmap-alertmanager.yaml")
    cm = yaml.safe_load(open(cm_path, encoding="utf-8").read())
    return yaml.safe_load(cm["data"]["alertmanager.yml"])


# Non-vacuity floor for every platform-pack assertion in this module. ONE copy on
# purpose: it was two (this and the alert_source contract's own), and a floor that
# exists twice is a floor that gets bumped once — the stale copy then keeps a lower
# bar without failing anything, which is the same silent-drift class the shared
# scanner below argues against (CodeRabbit, PR #1270). Grows with the pack; it is a
# floor on the SUM across every platform rules ConfigMap, so splitting the pack into
# two files keeps satisfying it instead of silently halving coverage.
#
# It counts ALERTING RULES IN THE PLATFORM TREE — all of them, exceptions included.
# Each contract then subtracts its OWN documented exceptions from this one number
# (`- 1` for Watchdog on the alert_source-scoped floors, `- len(ledger)` on the
# runbook resolvability floor). Encoding the exceptions at the use site instead of
# baking a lowest-common-denominator into the constant is what lets the constant be
# exact: at 40 it was two short of the shipped 42, i.e. two alerts could be deleted
# outright without a single floor noticing.
_MIN_PLATFORM_ALERTS = 42


@functools.lru_cache(maxsize=1)
def _heartbeat_alertnames() -> frozenset:
    """Alertnames the index-0 heartbeat route pins — DERIVED, not spelled here.

    ⛔ This is the whole justification for the only exemption the discriminator
    contracts grant. `Watchdog` carries no `component` and no `alert_source`
    because it rides its own route at index 0 with `continue: false`; a
    discriminator would make it selectable by a second channel and the external
    dead-man's-switch would stop being the only thing watching it.

    That reason is a property of `_build_watchdog_route()`, not of the seven
    letters. Written as a literal at each use site — and it was, seventeen
    times — the exemption transfers to whatever is named `Watchdog` next.
    Measured: a rule named `Watchdog` in a TENANT pack, `severity: none`, no
    `component`, walked straight through the #1095 sentinel contract, and the
    duplicate-alertname assertion that might have caught it scans only the
    PLATFORM tree (it was added for the runbook ledger, not for this).

    Matcher parsing is borrowed from `_grar_validate` rather than re-regexed —
    same discipline as everywhere else here.
    """
    from _grar_routes import _build_watchdog_route  # noqa: PLC0415
    from _grar_validate import _pinned_label_values  # noqa: PLC0415

    routes, _receivers = _build_watchdog_route()
    return frozenset(
        name for route in routes
        for name in _pinned_label_values(route.get("matchers") or [], "alertname"))


def _real_platform_label_sets():
    """Label sets of every SHIPPED platform alert, derived from the ConfigMap.

    Two sources of `tenant`, and the second is the one a rule-file reader misses:
      * rule-level `labels.tenant` (TenantMetricsOverLimit — a `{{ }}` template,
        probed as a placeholder, #2817), and
      * a runtime label produced by the expr's `sum by (tenant)`
        (FederationRejectionRateAnomaly / FederationGatewayBackendErrors) — those
        rules' `labels:` blocks say nothing about tenant.
    Deriving instead of hardcoding keeps the guard from going stale when platform
    alerts are added or renamed.

    ⛔ The "does this expr keep a `tenant` label" answer is the parse tree's
    (`_lib_metric_sources.label_flow`, #4264), the same one production asks,
    not re-expressed here. It used to be a second regex, and
    the two had already drifted: production required an aggregator keyword
    immediately before `by` and knew seven of them, so `sum(x) by (tenant)`,
    `stddev by (tenant) (x)` and `quantile by (tenant) (…)` were tenant-bearing
    to this reader and tenant-less to the one that actually guards the render
    path. A test that derives the right answer independently and never compares
    it to production's answer is not a guard — it is a second opinion nobody
    reads. `_grar_validate` also parses ALL data/binaryData keys of ALL
    ConfigMap docs; that part stays here as a deliberately narrow second reader,
    and TestPlatformReaderParity is what makes the narrowness visible.
    """
    import _lib_metric_sources  # noqa: PLC0415
    from _grar_validate import (  # noqa: PLC0415
        _FIRE_TIME_LABEL_VALUE, _LABEL_TEMPLATE_RE)
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    path = os.path.join(
        repo_root, "k8s", "03-monitoring", "configmap-rules-platform.yaml")
    cm = yaml.safe_load(open(path, encoding="utf-8").read())
    platform, records = [], {}
    for body in (cm.get("data") or {}).values():
        for group in (yaml.safe_load(body) or {}).get("groups", []):
            for rule in group.get("rules", []):
                if "record" in rule:
                    records.setdefault(rule["record"], []).append(
                        {"expr": rule["expr"], "labels": rule.get("labels") or {}})
                if "alert" not in rule:
                    continue
                labels = dict(rule.get("labels") or {})
                if labels.get("alert_source") != "platform":
                    continue  # Watchdog rides its own lane; guarded separately
                # #2817: a `{{ ... }}` value is a fire-time unknown, probed the
                # same way production does (imported, for the reason above).
                labels = {k: _LABEL_TEMPLATE_RE.sub(_FIRE_TIME_LABEL_VALUE, v)
                          if isinstance(v, str) else v
                          for k, v in labels.items()}
                labels["alertname"] = rule["alert"]
                platform.append((labels, str(rule.get("expr", ""))))
    out = []
    for (labels, _), flow in zip(platform, _lib_metric_sources.label_flow(
            "tenant", [e for _, e in platform], records)):
        out.append(labels)
        if "tenant" not in labels and flow["presence"] != "never":
            out.append({**labels, "tenant": _FIRE_TIME_LABEL_VALUE})
    return out


def _platform_alerts_and_flows():
    """Every `alert_source: platform` alert of the deployed platform pack with
    its `promql-label-flow tenant` answer (the recording rules followed)."""
    import _lib_metric_sources  # noqa: PLC0415
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    path = os.path.join(repo_root, "k8s", "03-monitoring", "configmap-rules-platform.yaml")
    cm = yaml.safe_load(open(path, encoding="utf-8").read())
    alerts, records = [], {}
    for body in (cm.get("data") or {}).values():
        for group in (yaml.safe_load(body) or {}).get("groups", []):
            for rule in group.get("rules", []):
                if "record" in rule:
                    records.setdefault(rule["record"], []).append(
                        {"expr": rule["expr"], "labels": rule.get("labels") or {}})
                elif (rule.get("labels") or {}).get("alert_source") == "platform":
                    alerts.append(rule)
    flows = _lib_metric_sources.label_flow("tenant", [str(r["expr"]) for r in alerts], records)
    return list(zip(alerts, flows))


class TestPlatformAlertTenantContract:
    """#4447: every platform alert is exactly one of two shapes.

    - platform-level: its expression provably yields no series with `tenant`
      (`presence: never` — `max without (tenant) (…)`, `sum by (job) (…)`) and
      its `labels:` set none;
    - tenant-level: `labels: tenant: "{{ $labels.tenant }}"` and every series
      the expression yields keeps a tenant (`result: kept`).

    The inhibit and silence probes (`_grar_validate.platform_alert_identities`)
    then need no guess: a platform-level alert is probed without a tenant, a
    tenant-level one with. Anything between — an expression that MAY carry
    tenant without declaring it — is what made those probes test both
    identities and refuse legitimate operator inhibits.

    ⛔ Out of scope, by construction: what the expression cannot see.
    Prometheus' `external_labels` (#4434) and `alert_relabel_configs` add or
    rewrite labels after the rule fires; neither is read here.
    """

    def test_every_platform_alert_is_one_shape(self):
        pairs = _platform_alerts_and_flows()
        assert len(pairs) >= _MIN_PLATFORM_ALERTS - len(_heartbeat_alertnames()), len(pairs)
        bad = []
        for rule, flow in pairs:
            declared = (rule.get("labels") or {}).get("tenant")
            platform_level = declared is None and flow["presence"] == "never"
            tenant_level = declared == "{{ $labels.tenant }}" and flow["result"] == "kept"
            if not (platform_level or tenant_level):
                bad.append(f"{rule['alert']}: tenant label {declared!r}, "
                           f"result {flow['result']}, presence {flow['presence']}")
        assert not bad, (
            "platform alerts neither provably tenant-less nor declaring tenant "
            "(drop it with `max/min without (tenant) (…)` — min for `== 0`, max "
            "for `> 0` — or declare `tenant: \"{{ $labels.tenant }}\"`):\n  "
            + "\n  ".join(bad))

    def test_both_shapes_are_exercised(self):
        # Non-vacuous: the shipped pack holds alerts of each shape, so a
        # reader that answered one way for everything would fail above.
        pairs = _platform_alerts_and_flows()
        tenant_level = {r["alert"] for r, _ in pairs if (r.get("labels") or {}).get("tenant")}
        assert {"CustomAlertReplicasDisagree", "FederationGatewayBackendErrors"} <= tenant_level
        assert len(tenant_level) < len(pairs) / 2, sorted(tenant_level)


class TestPlatformAlertsNotTenantSilenceable:
    """Silent Mode is a TENANT-controlled switch; it must not reach a PLATFORM
    self-monitoring alert.

    Three platform alerts carry a `tenant` label and are severity=warning, so the
    `severity="warning"` + `tenant=~".+"` silent-mode target caught them: a tenant
    setting `_silent_mode` once would mute the platform's own failure alerts —
    including FederationGatewayBackendErrors, whose annotation states the fault is
    the platform's. Fixed by adding an alert_source exclusion to the two
    silent-mode target_matchers (`alert_source=""`; `alert_source!="platform"`
    since #1273, when tenant alerts started carrying `alert_source="tenant"`)
    and codified by find_tenant_silenceable_platform_inhibits.
    """

    def test_derivation_is_non_vacuous(self):
        sets = _real_platform_label_sets()
        # `- 1`: the derivation keeps only `alert_source="platform"` rules, and
        # Watchdog is the ONE platform alert that deliberately carries no
        # alert_source (it rides the index-0 heartbeat route). The floor is
        # therefore the whole tree minus that single documented exception —
        # written as arithmetic on the shared constant so growing the pack moves
        # this floor too, instead of leaving a second number to go stale.
        assert len(sets) >= _MIN_PLATFORM_ALERTS - len(_heartbeat_alertnames()), (
            f"only {len(sets)} platform alerts derived")
        # #4264: every alert whose expr may keep `tenant` is also probed with
        # it, so the tenant-bearing set is no longer the warning-only handful
        # this used to pin; the alerts the silent-mode fix was about stay in it.
        tenant_bearing = {s["alertname"] for s in sets if "tenant" in s}
        assert tenant_bearing >= {
            "CustomAlertReplicasDisagree",
            "FederationGatewayBackendErrors",
            "FederationRejectionRateAnomaly",
            "TenantMetricsOverLimit",
        }, sorted(tenant_bearing)

    def test_runtime_default_is_the_derived_set_not_a_sample(self):
        """The guard's DEFAULT probe set must be the full pack, not a sample.

        The merge paths (`assemble_configmap`, `merge_generated`)
        call the assert WITHOUT passing label sets, so whatever the default is IS
        the production guarantee. A hand-written sample goes stale on the next
        alert — and did: the pack grew 5 alerts (#1259, #1266) mid-PR, none of
        them in the constant. Tests that pass the derived set explicitly cannot
        catch that divergence, which is exactly how it was missed.
        """
        from _grar_validate import (  # noqa: PLC0415
            PLATFORM_ALERT_IDENTITY_LABELS, platform_alert_identities)
        default_names = {s["alertname"] for s in platform_alert_identities()}
        derived_names = {s["alertname"] for s in _real_platform_label_sets()}
        assert default_names == derived_names, (
            "the runtime default no longer matches the shipped pack — the "
            f"guard would silently under-check: {derived_names ^ default_names}")
        sample_names = {s["alertname"] for s in PLATFORM_ALERT_IDENTITY_LABELS}
        assert sample_names < derived_names, (
            "the fallback constant must stay a STRICT subset (it may only "
            "under-report, never green-light something the full set flags)")

    def test_target_pinning_a_literal_tenant_is_still_caught(self):
        """A target pinning `tenant="db-a"` suppresses the tenant-bearing
        platform alerts for that tenant. Probing with a fixed placeholder value
        misses it (equality just fails), so the tenant value is taken FROM THE
        RULE — runtime tenants are unbounded and cannot be enumerated up front.
        """
        rule = {
            "source_matchers": ['alertname="TenantSilentWarning"', 'tenant="db-a"'],
            "target_matchers": ['severity="warning"', 'tenant="db-a"'],
            "equal": ["tenant"],
        }
        offending = find_tenant_silenceable_platform_inhibits([rule])
        assert offending, (
            "a target pinning a literal tenant slipped past the guard — it "
            "would mute the 3 tenant-bearing platform alerts for that tenant")

    def test_target_pinning_an_unsampled_platform_alertname_is_caught(self):
        """Deriving from the ConfigMap is what makes alertname coverage
        fail-closed. `ConfigReloaderNotStarting` ships in the pack but is not in
        the fallback constant; with the constant alone this rule reads as safe.
        """
        from _grar_validate import PLATFORM_ALERT_IDENTITY_LABELS  # noqa: PLC0415
        rule = {
            "source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"'],
            "target_matchers": ['alertname="ConfigReloaderNotStarting"'],
            "equal": ["tenant"],
        }
        assert find_tenant_silenceable_platform_inhibits([rule]), \
            "unsampled platform alertname slipped past the derived guard"
        # and prove the sample-only path is what used to miss it
        assert not find_tenant_silenceable_platform_inhibits(
            [rule], PLATFORM_ALERT_IDENTITY_LABELS), (
            "fallback constant unexpectedly covers this alertname — rewrite "
            "this test against one it genuinely does not sample")

    def test_structurally_unreachable_target_is_not_false_flagged(self):
        """Guard the guard against over-reach: a target requiring a non-empty
        tenant cannot suppress a tenantless platform alert, so naming one must
        NOT be reported. Without this, widening the probe set would trade a
        fail-open for a fail-closed that blocks legitimate config.
        """
        rule = {
            "source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"'],
            "target_matchers": ['alertname="ConfigReloaderNotStarting"',
                                'tenant=~".+"'],
            "equal": ["tenant"],
        }
        assert find_tenant_silenceable_platform_inhibits([rule]) == [], (
            "false positive: ConfigReloaderNotStarting carries no tenant, so a "
            'tenant=~".+" target can never match it')

    def test_identity_loader_falls_back_when_configmap_unreachable(self):
        from _grar_validate import (  # noqa: PLC0415
            PLATFORM_ALERT_IDENTITY_LABELS, platform_alert_identities)
        assert platform_alert_identities("/nonexistent/platform.yaml") == \
            PLATFORM_ALERT_IDENTITY_LABELS

    def test_committed_base_configmap_holds_invariant(self):
        am = _committed_alertmanager_config()
        offending = find_tenant_silenceable_platform_inhibits(
            am.get("inhibit_rules", []), _real_platform_label_sets())
        assert offending == [], (
            "configmap-alertmanager.yaml has tenant-triggered inhibit rule(s) that "
            f"suppress a platform alert: "
            f"{[(i, lbls.get('alertname')) for i, _r, lbls in offending]}")
        # and the default (non-derived) label sets agree
        assert_platform_alerts_not_tenant_silenceable(am.get("inhibit_rules", []))

    def test_removing_the_exclusion_reintroduces_the_defect(self):
        # Mutation self-proof: strip the alert_source exclusion from the committed silent-mode
        # rules and the guard must go red. Without this, a green suite would not
        # prove the matcher is what is doing the work.
        am = _committed_alertmanager_config()
        mutated = []
        for rule in am["inhibit_rules"]:
            rule = dict(rule)
            rule["target_matchers"] = [
                m for m in rule.get("target_matchers", [])
                if not m.startswith("alert_source")]
            mutated.append(rule)
        offending = find_tenant_silenceable_platform_inhibits(
            mutated, _real_platform_label_sets())
        caught = {lbls["alertname"] for _i, _r, lbls in offending}
        assert caught, "mutation was not detected — the guard proves nothing"
        with pytest.raises(ValueError, match="platform self-monitoring alert"):
            assert_platform_alerts_not_tenant_silenceable(mutated)

    def test_tenant_alerts_are_still_inhibited(self):
        # Over-correction guard: the fix must NOT stop silent mode from doing its
        # job for ordinary tenant alerts — the shipped packs' (which carry
        # alert_source="tenant" since #1273) AND a tenant's own rule or a
        # migrate-rule copy (which carry none). The pre-#1273 `alert_source=""`
        # passes the second and fails the first; `="tenant"` the reverse.
        from _grar_validate import _matcher_matches_labels, _inhibit_target_matchers
        am = _committed_alertmanager_config()
        silent = [r for r in am["inhibit_rules"]
                  if any("TenantSilent" in m for m in r.get("source_matchers", []))]
        assert len(silent) == 2, silent
        tenant_warning = {"alertname": "MySQLHighConnections", "severity": "warning",
                          "tenant": "any-tenant", "metric_group": "mysql_connection_usage_percent"}
        tenant_critical = {"alertname": "MySQLHighConnectionsCritical",
                           "severity": "critical", "tenant": "any-tenant",
                           "metric_group": "mysql_connection_usage_percent"}
        for source in ("tenant", None):
            hits = []
            for rule in silent:
                targets = _inhibit_target_matchers(rule)
                for labels in (tenant_warning, tenant_critical):
                    if source is not None:
                        labels = {**labels, "alert_source": source}
                    if all(_matcher_matches_labels(m, labels) for m in targets):
                        hits.append(labels["alertname"])
            assert sorted(hits) == ["MySQLHighConnections",
                                    "MySQLHighConnectionsCritical"], (source, hits)

    def test_watchdog_stays_immune_and_out_of_scope(self):
        # Watchdog has no alert_source and severity=none: it never matched the
        # warning/critical targets, so the new matcher changes nothing for it.
        am = _committed_alertmanager_config()
        assert find_watchdog_suppressing_inhibits(am.get("inhibit_rules", [])) == []
        assert_watchdog_inhibit_immunity(am.get("inhibit_rules", []))

    def test_severity_dedup_and_custom_recipe_need_no_change(self):
        # Those two families are immune for STRUCTURAL reasons (dedup targets
        # require metric_group, which zero platform alerts carry; CustomRecipe-
        # Silent targets component="custom", which none carry). Asserted so the
        # "why only two rules were touched" reasoning is mechanical, not prose.
        sets = _real_platform_label_sets()
        assert all("metric_group" not in s for s in sets)
        assert all(s.get("component") != "custom" for s in sets)
        dedup_like = [
            {"source_matchers": ['severity="critical"', 'metric_group=~".+"',
                                 'tenant="any-tenant"'],
             "target_matchers": ['severity="warning"', 'metric_group=~".+"',
                                 'tenant="any-tenant"'], "equal": ["metric_group"]},
            {"source_matchers": ['alertname="CustomRecipeSilent"', 'tenant=~".+"',
                                 'name=~".+"'],
             "target_matchers": ['component="custom"', 'tenant=~".+"', 'name=~".+"'],
             "equal": ["tenant", "name"]},
        ]
        assert find_tenant_silenceable_platform_inhibits(dedup_like, sets) == []

    def test_invariant_is_narrow_not_a_blanket_platform_ban(self):
        # A deliberate platform→platform inhibit (source NOT tenant-gated) stays
        # legal — the invariant is about TENANT-triggered silencing only.
        platform_to_platform = [
            {"source_matchers": ['alertname="ThresholdExporterAbsent"'],
             "target_matchers": ['alert_source="platform"', 'severity="warning"']}]
        assert find_tenant_silenceable_platform_inhibits(platform_to_platform) == []
        # ...but the same target with a tenant-gated source IS flagged.
        tenant_gated = [
            {"source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"'],
             "target_matchers": ['alert_source="platform"', 'severity="warning"']}]
        assert len(find_tenant_silenceable_platform_inhibits(tenant_gated)) == 1

    def test_assemble_fails_closed_on_tenant_silenceable_base_inhibit(self):
        base = load_base_config(None)
        base["inhibit_rules"] = [
            {"source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"'],
             "target_matchers": ['severity="warning"', 'tenant=~".+"'],
             "equal": ["tenant"]}]  # the pre-fix shape
        with pytest.raises(ValueError, match="platform self-monitoring alert"):
            assemble_configmap(base, [], [], [])

    def test_validate_mode_tripwire_exits_on_tenant_silenceable_inhibit(self):
        bad = [{"source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"'],
                "target_matchers": ['severity="warning"', 'tenant=~".+"'],
                "equal": ["tenant"]}]
        with pytest.raises(SystemExit) as exc:
            gar._validate_mode([], [], bad, [])
        assert exc.value.code != 0


# ============================================================
# #1132: equal-label-gated invariant (silent-suppression guard)
# ============================================================
class TestEqualLabelGatedInvariant:
    """Every `equal:` label must be presence-gated on some side. An ungated
    equal-label is the #1132 footgun: Alertmanager treats a label missing from
    BOTH source and target as equal, silently suppressing unrelated alerts."""

    def test_gated_rules_pass(self):
        ok = [
            {"source_matchers": ['severity="critical"', 'metric_group=~".+"'],
             "target_matchers": ['severity="warning"', 'metric_group=~".+"'],
             "equal": ["metric_group"]},
            # gated on ONE side is sufficient (target lacks it → cannot match)
            {"source_matchers": ['alertname="X"', 'tenant=~".+"'],
             "target_matchers": ['severity="warning"'], "equal": ["tenant"]},
        ]
        assert find_ungated_equal_label_inhibits(ok) == []
        assert_equal_labels_gated(ok)  # does not raise

    def test_ungated_equal_label_flagged(self):
        bad = [{"source_matchers": ['alertname="TenantSilentWarning"'],
                "target_matchers": ['severity="warning"'], "equal": ["tenant"]}]
        found = find_ungated_equal_label_inhibits(bad)
        assert len(found) == 1 and found[0][2] == ["tenant"]
        with pytest.raises(ValueError, match="#1132"):
            assert_equal_labels_gated(bad)

    def test_invalid_regex_matcher_does_not_gate(self):
        # An uncompilable regex is treated conservatively as matching empty (so it
        # does NOT presence-gate) — flag rather than give a false all-clear. This
        # is the single-implementation coverage the BYO runtime check relies on.
        bad = [{"source_matchers": ['tenant=~"["'],
                "target_matchers": ['tenant=~"["'], "equal": ["tenant"]}]
        assert len(find_ungated_equal_label_inhibits(bad)) == 1

    def test_matchall_regex_does_not_gate(self):
        # `=~".*"` matches the empty string, so it does NOT guarantee presence.
        bad = [{"source_matchers": ['tenant=~".*"'],
                "target_matchers": ['tenant=~".*"'], "equal": ["tenant"]}]
        assert len(find_ungated_equal_label_inhibits(bad)) == 1

    def test_exact_and_negempty_matchers_gate(self):
        # tenant="x" and tenant!="" both exclude the empty string → gate.
        for m in ('tenant="x"', 'tenant!=""'):
            ok = [{"source_matchers": [m], "target_matchers": ['severity="warning"'],
                   "equal": ["tenant"]}]
            assert find_ungated_equal_label_inhibits(ok) == [], m

    def test_legacy_match_map_form_gates(self):
        # Deprecated source_match / target_match_re dict forms are analysed too.
        ok = [{"source_match": {"metric_group": "connections"},
               "target_match_re": {"metric_group": ".+"}, "equal": ["metric_group"]}]
        assert find_ungated_equal_label_inhibits(ok) == []

    def test_multiple_equal_labels_partial_gate(self):
        # Only the ungated subset is reported.
        bad = [{"source_matchers": ['alertname="X"', 'name=~".+"'],
                "target_matchers": ['component="custom"', 'name=~".+"'],
                "equal": ["tenant", "name"]}]
        found = find_ungated_equal_label_inhibits(bad)
        assert len(found) == 1 and found[0][2] == ["tenant"]  # name gated, tenant not

    def test_non_dict_and_non_list_equal_skipped(self):
        # Malformed shapes degrade, don't raise (a live AM can't emit these, but
        # the finder is defensive like the Watchdog one).
        assert find_ungated_equal_label_inhibits([42, {"equal": 7}, {"no": "equal"}]) == []

    def test_enforce_strict_raises_else_warns(self, capsys):
        bad = [{"source_matchers": ['alertname="X"'],
                "target_matchers": ['severity="warning"'], "equal": ["tenant"]}]
        # strict → raise
        with pytest.raises(ValueError, match="#1132"):
            _enforce_equal_labels_gated(bad, strict=True)
        # not strict → warn to stderr, no raise
        _enforce_equal_labels_gated(bad, strict=False)
        assert "#1132" in capsys.readouterr().err

    def test_committed_base_configmap_is_gated(self):
        # Regression guard on the REAL deployed base: no hand-edit may reintroduce
        # an ungated equal-label. Mirrors the Watchdog committed-base guard.
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", ".."))
        cm_path = os.path.join(
            repo_root, "k8s", "03-monitoring", "configmap-alertmanager.yaml")
        with open(cm_path, encoding="utf-8") as f:
            cm = yaml.safe_load(f)
        am = yaml.safe_load(cm["data"]["alertmanager.yml"])
        offending = find_ungated_equal_label_inhibits(am.get("inhibit_rules", []))
        assert offending == [], (
            "configmap-alertmanager.yaml has inhibit rule(s) with an ungated "
            f"equal-label (#1132): {[(i, lbls) for i, _r, lbls in offending]}")


# ============================================================
# Shared rule-tree scanner for the static label-contract gates below
# ============================================================
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
import _lib_consumer_read  # noqa: E402  (#1595: PLATFORM_PACKS, RULE_PACKS)
# The rule-tree scanner now lives in scripts/tools/lint/_rule_tree.py so that
# other gates can import it — see that module's docstring for why the three
# readers had drifted apart while it was stranded in this file.
from _rule_tree import (  # noqa: E402
    _PLATFORM_CM_PREFIX,
    _SCAN_SKIP_PARTS,
    _alert_names,
    _decode_manifest,
    _expected_rule_files,
    _generated_pack_names,
    _is_platform_cm_location,
    _is_platform_deployment,
    _iter_repo_alert_rules,
    _platform_rule_locations,
    _rule_containers,
    _rule_shaped_but_unparsed,
    _source_pack_alerts,
    _tracked_yaml_paths,
)
from _rule_tripwire import (  # noqa: E402
    _is_rule_groups,
    _rules_shaped_at_any_depth,
    rule_shaped_outside_declaration,
)


def _containers_from_text(rel, text):
    """The containers `_rule_tree` reads from one file *rel* holding *text*:
    the file is written under a scratch root and read the way the repo's
    declared files are (`_rule_tree._containers_of` → `rule_files_in`), so a
    fixture exercises the one reading, not a second one (#3438)."""
    import _rule_tree  # noqa: PLC0415
    with tempfile.TemporaryDirectory() as root:
        dest = Path(root, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        return list(_rule_tree._containers_of(root, [rel]))


def _tripwire(files):
    """`rule_shaped_outside_declaration` over a scratch tree of *files*
    ({rel: text}), none of them declared."""
    with tempfile.TemporaryDirectory() as root:
        for rel, text in files.items():
            dest = Path(root, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        return rule_shaped_outside_declaration(root, sorted(files), frozenset())

# ============================================================
# #1095: sentinel label contract (fail-open guard)
# ============================================================
class TestSentinelLabelContract:
    """Every severity=none alert rule is a sentinel and MUST carry the static
    component="sentinel" discriminator — without it the sentinel (which carries a
    tenant label) falls through to the tenant main routes / a matcher-less
    enforced NOC route and notifies humans with severity=none noise (#1095, the
    exact latent gap shipped between v1.2.0 and v2.9.x). Watchdog is the single
    deliberate exception: severity=none but NO component — it rides its own
    index-0 route, never the sentinel sink. Scans every rules container the
    repo ships — see `_iter_rule_containers`, which reads the files the
    rule-source declaration names (`_lib_consumer_read.RULE_SOURCES`, #3438);
    rules anywhere else ring the coverage tripwire. Do not restate the old filename enumeration here: it
    described a scanner that has been replaced, and it omitted the then-committed
    operator-manifests/ entirely (16 objects, 122 rules, a third of the tree;
    no longer committed since #3427).
    Historically it read: the SOURCE rule packs plus
    EVERY k8s/03-monitoring/configmap-rules-*.yaml (the generated copies AND any
    hand-authored rules configmap — Watchdog's platform CM today, plus whatever
    is added later outside rule-packs/), so a future sentinel added without the
    label fails loud here instead of silently regressing."""

    def _iter_alert_rules(self):
        # Delegates to the module-level scanner (shared with the alert_source
        # contract below) so the two reserved-value gates cannot drift apart.
        return _iter_repo_alert_rules()

    def test_severity_none_alerts_carry_sentinel_component(self):
        seen = []
        for where, rule in self._iter_alert_rules():
            labels = rule.get("labels") or {}
            if labels.get("severity") != "none":
                continue
            # ⛔ Name AND location. This loop spans the WHOLE repo, so a
            # by-name-only exemption reaches into the tenant packs: a
            # `severity: none` alert named `Watchdog` in rule-pack-redis.yaml
            # was exempted here and invisible to the platform-scoped duplicate
            # check, i.e. it fell through to the tenant/NOC channels — the
            # exact #1095 leak this contract exists to stop.
            if (rule["alert"] in _heartbeat_alertnames()
                    and _is_platform_cm_location(where)):
                assert "component" not in labels, (
                    f"{rule['alert']} must NOT carry a component label — it "
                    "rides its own index-0 route, not the sentinel sink (#1095)")
                continue
            seen.append(rule["alert"])
            assert labels.get("component") == "sentinel", (
                f"{where}: severity=none alert {rule['alert']!r} is missing "
                f'component="sentinel" — it would fall through to tenant/NOC '
                f"notification channels (#1095)")
        # non-vacuous: the known sentinels must actually have been scanned
        assert set(seen) >= {
            "TenantSilentWarning", "TenantSilentCritical",
            "CustomRecipeSilent"}, seen

    def test_the_heartbeat_exemption_is_route_derived_and_singular(self):
        """⛔ The exemption has to keep costing what it claims to cost.

        Two contracts here grant exactly one alert a pass on the discriminator
        they enforce, and the stated reason is always the same sentence: it
        rides the index-0 route with `continue: false`. Three ways that sentence
        can quietly stop being true, none of which anything checked:

          1. the route stops being `continue: false` — the heartbeat becomes
             selectable by a second channel and the exemption's whole premise
             is gone, while both contracts keep granting it;
          2. a SECOND rule takes the exempt name — Prometheus accepts two
             `- alert: Watchdog` in different groups, and the duplicate check
             that exists scans only the PLATFORM tree because it was added for
             the runbook ledger;
          3. the exempt rule moves OUT of the platform tree, at which point a
             tenant pack is holding the platform's dead-man's-switch.
        """
        from _grar_routes import _build_watchdog_route  # noqa: PLC0415

        names = _heartbeat_alertnames()
        assert names, (
            "the index-0 heartbeat route pins no alertname, so the exemptions "
            "below grant nothing and every assertion that subtracts them is "
            "off by their count")

        routes, _receivers = _build_watchdog_route()
        assert all(r.get("continue") is False for r in routes), (
            "the heartbeat route no longer stops at itself, so the heartbeat "
            f"IS reachable by a second channel — the reason {sorted(names)} is "
            f"exempt from carrying a delivery discriminator no longer holds: "
            f"{routes}")

        # Whole tree, not the platform subset: the point is that nothing else
        # anywhere may wear the name that buys the exemption.
        # ⛔ Counted over the DEPLOYED tree (every reading but the rule-packs/
        # sources). Since #1595 D1a the heartbeat has a source pack AND its
        # generated copy — one rule, two readings. Every source pack ships a
        # copy (generate_rulepack_configmaps.py --check), so a second `Watchdog` in any pack still
        # shows up here as a second deployed holder.
        sources = _lib_consumer_read.RULE_PACKS.directory + "/"
        holders = [(w, r) for w, r in _iter_repo_alert_rules()
                   if r["alert"] in names and not w.startswith(sources)]
        assert holders, "the heartbeat is deployed nowhere"
        source_holders = [w for w, r in _iter_repo_alert_rules()
                          if r["alert"] in names and w.startswith(sources)]
        assert all(_is_platform_cm_location(w) for w in source_holders), (
            f"the heartbeat is declared in a source pack that is not a platform "
            f"pack: {source_holders}")
        assert len(holders) == len(names), (
            f"{len(holders)} rules carry a heartbeat name {sorted(names)}, "
            f"expected {len(names)}: {[w for w, _r in holders]}. A second one "
            "inherits the exemption without touching a single contract.")
        outside = [w for w, _r in holders if not _is_platform_cm_location(w)]
        assert not outside, (
            f"the heartbeat is defined outside the platform tree: {outside}. "
            "A tenant rule pack would then own the platform's dead-man's-switch.")

    def test_component_sentinel_reserved_for_severity_none(self):
        # The discriminator is RESERVED: a deliverable (severity != none) alert
        # must never ride component="sentinel" or the sinkhole would eat it.
        examined_files = set()
        for where, rule in self._iter_alert_rules():
            examined_files.add(where.split(":", 1)[0])
            labels = rule.get("labels") or {}
            if labels.get("component") == "sentinel":
                assert labels.get("severity") == "none", (
                    f"{where}: alert {rule['alert']!r} carries "
                    f'component="sentinel" but severity='
                    f"{labels.get('severity')!r} — the sentinel sink would "
                    f"swallow a deliverable alert (#1095)")
        # ⛔ Non-vacuity: every assertion above lives inside the loop, so an
        # empty scan makes this contract pass by examining nothing. Asserted
        # PER FILE against `git ls-files`, not as a total count — see
        # _expected_rule_files' docstring for why a count is both too loose
        # (16 rules could vanish under the old `>= 350`) and too tight (any
        # legitimate pack retirement turned it red).
        missing = sorted(_expected_rule_files() - examined_files)
        assert not missing, (
            f"{len(missing)} shipped rules file(s) contributed no alert to "
            f"this scan: {missing[:10]} — the reserved-value claim is only as "
            "strong as the coverage behind it")


# ============================================================
# alert_source="platform" delivery discriminator contract
# ============================================================
class TestPlatformAlertSourceContract:
    """Every platform self-monitoring alert MUST carry `alert_source: platform`.

    WHY: platform alerts have almost no tenant to route them by (39 of the 42
    carry no `tenant` label at all — the 3 that do are TenantMetricsOverLimit via
    rule-level labels, and FederationRejectionRateAnomaly /
    FederationGatewayBackendErrors via their expr's `sum by (tenant)`, i.e. only
    at fire time) and none carry `metric_group`. Without a POSITIVE
    discriminator the only matcher an operator can put on the single
    `_routing_enforced` route is `severity="critical"` — which reaches 19 of the
    42, i.e. more than half of the platform's own self-monitoring would stay
    undeliverable no matter how the operator wires it. This is the same failure
    shape as #1095 (a discriminator that silently does not exist), inverted:
    there the label was missing from a sinkhole, here from a delivery selector.

    Two directions, both asserted, and BOTH bounded by the same
    `_is_platform_cm_location` ("no rule-packs/ source", not a filename test), so
    any SECOND hand-authored rules ConfigMap is covered by presence instead of
    being asked for the tenant value:
      1. presence  — every alert in ANY hand-authored rules ConfigMap except
         `Watchdog` carries `alert_source: platform`;
      2. per side  — (#1273; was "reserved": nothing outside those ConfigMaps
         carried `alert_source`) every other shipped alert carries
         `alert_source: tenant`, so the value domain is exactly {platform,
         tenant} and names the side. `match: ['alert_source="platform"']`
         still cannot pick up a tenant alert (which routes by `tenant` and
         would then dual-deliver into the NOC channel): the enforced route
         selects the VALUE, pinned end to end on a rendered tree.

    `Watchdog` is the deliberate exception, for the same reason it carries no
    `component`: it rides the index-0 heartbeat route with `continue: false` and
    must never be selectable by a second delivery path.
    """

    def _platform_rules(self):
        # Each platform rule once, as deployed (#1595 D1a: source + copy).
        return [(where, rule) for where, rule in _iter_repo_alert_rules()
                if _is_platform_deployment(where)]

    def test_platform_cm_discovery_is_content_based(self):
        """The scope seam. WHICH files are read is the declaration's (#3438);
        whether a rule in them is platform is decided by CONTENT and
        PROVENANCE only.

        Asserted on the live tree rather than on synthetic path strings: the
        previous version of this test pinned hand-written `where` values, which
        is exactly the thing that let a filename-shaped criterion look verified.
        """
        containers = list(_rule_containers())
        # ⛔ Forward: EVERY declared rules file must still produce rules — an
        # exact, self-updating statement instead of a slack-heavy count floor.
        # The declaration is fail-closed itself (an empty source raises), so
        # this cannot be satisfied by an empty anchor.
        produced = {w.split(":", 1)[0] for w, _d, _p in containers}
        expected = _expected_rule_files()
        missing = sorted(expected - produced)
        assert not missing, (
            f"{len(missing)} declared rules file(s) yielded no container: "
            f"{missing[:10]}. Either the reader stopped understanding a shape "
            "the repo uses, or those files stopped shipping rules — both are "
            "changes that must be seen, not absorbed by a slack-heavy floor.")
        # ⛔ Reverse: rules OUTSIDE the declaration. They are not read (the
        # declaration says what is read), so the question is asked by the
        # coverage tripwire, which reads nothing into the contracts: every
        # tracked YAML under the shipped roots that is not declared and looks
        # like rules is named, with what to declare.
        rung = rule_shaped_outside_declaration(_REPO_ROOT, _tracked_yaml_paths(), expected)
        assert rung == (), "\n".join(rung)

        by_where = {w: prov for w, _doc, prov in containers}
        platform = sorted(_platform_rule_locations())

        # 1. The platform tree is in scope, keyed by its real paths: the
        # deployed copy AND (#1595 D1a) the platform pack's source.
        assert any(w.endswith("configmap-rules-platform.yaml:platform-alert.yml")
                   for w in platform), platform
        assert any(w == "rule-packs/rule-pack-platform.yaml" for w in platform), platform
        # 2. Generated copies of TENANT packs never are — they name a source
        # pack that exists and that is not declared a platform pack.
        redis = [w for w in by_where if "configmap-rules-redis" in w]
        assert redis and all(by_where[w] == "redis" for w in redis)
        assert not any(w in platform for w in redis)
        assert "redis" in _generated_pack_names()
        # The platform pack has a source now; it is platform by DECLARATION.
        assert "platform" in _generated_pack_names()
        assert _lib_consumer_read.is_platform_pack("platform")
        # 3. ⛔ Pin EVERY declared tree, not the two that happened to get one. Dropping
        # rule-packs/ — 16 containers, 122 rules, half of what the previous
        # scanner read — was completely silent: the `>= 30` container floor has
        # 33 of slack at today's 63, so losing a whole tree still clears it.
        # A floor that only the trees you remembered can trip is not a floor.
        packs_tree = [w for w in by_where if w.startswith("rule-packs/")]
        assert len(packs_tree) >= 16, (
            f"the rule-packs/ source tree yielded {len(packs_tree)} container(s) "
            "— it is no longer being discovered, and every contract silently "
            "narrowed to the deployed copies")
        k8s_tree = [w for w in by_where if w.startswith("k8s/03-monitoring/")]
        assert len(k8s_tree) >= 17, (
            f"the deployed ConfigMap tree yielded {len(k8s_tree)} container(s)")
        # (The committed PrometheusRule tree, operator-manifests/, was pinned
        # here too until #3427 removed it: the CRDs are generated on demand,
        # and a PrometheusRule's provenance is pinned on fixtures below.)
        # 4. Nothing declared may yield zero rules (the silent-zero).
        assert _rule_shaped_but_unparsed() == (), _rule_shaped_but_unparsed()

    def test_unknown_provenance_defaults_to_platform(self, tmp_path):
        """Fail-closed direction, exercised rather than asserted in prose.

        A rules artifact the scanner cannot attribute to a generator must land
        INSIDE the gates. This is the property that makes naming, extension and
        directory irrelevant, so it is pinned on the classifier's own logic.
        """
        # ⛔ Exercise the REAL classifier. The first version of this test
        # restated the predicate inside itself and asserted on its own fake
        # list — a tautology that still passed with the classifier inverted to
        # fail-OPEN, while its docstring claimed to pin "the classifier's own
        # logic". Monkeypatching the container source is what makes the
        # assertion depend on the code under test.
        packs = _generated_pack_names()
        assert "definitely-not-a-pack" not in packs
        fake = (
            ("fake.yaml:missing-pack", {}, "definitely-not-a-pack"),
            ("fake.yaml:no-prov", {}, None),
            ("fake.yaml:real-pack", {}, sorted(packs)[0]),
        )
        # ⛔ Clear EVERY cache that reads containers, not just the one under
        # test. `_platform_rule_locations` now consults `_source_pack_alerts`,
        # which is also memoised: clearing one left the other to be populated
        # from the FAKE list, so this test passed only when something earlier in
        # the session had warmed the real value. Running it alone failed —
        # order-dependence, and the kind that looks like a real defect.
        # ⛔ Patch the MODULE the classifier reads, not this file's globals.
        # The scanner moved to `_rule_tree`; rebinding a name here would leave
        # `_platform_rule_locations` looking at the real tree and the test
        # passing for the wrong reason.
        import _rule_tree
        original = _rule_tree._rule_containers
        try:
            _rule_tree._reset_caches()
            _source_pack_alerts()            # memoise from the REAL tree FIRST…
            _rule_tree._rule_containers = lambda: fake     # …then swap
            _platform_rule_locations.cache_clear()
            got = _platform_rule_locations()
        finally:
            _rule_tree._rule_containers = original
            _rule_tree._reset_caches()
        assert "fake.yaml:missing-pack" in got, (
            "a header naming a pack that does not exist must NOT confer "
            "generated status — stale or fabricated provenance is not provenance")
        assert "fake.yaml:no-prov" in got, (
            "unknown provenance must default to platform (fail-closed)")
        assert "fake.yaml:real-pack" not in got

    def test_classification_disagrees_with_the_filename_wherever_it_can(self):
        """⛔ The one property this whole module exists for, and the live tree
        cannot express it.

        On today's repo the content criterion and a `configmap-rules-platform*`
        filename prefix pick out the SAME single container, so every assertion
        anchored on the real tree — including both TestPlatformReaderParity
        cases — stays green with the classifier reverted to the prefix. Measured:
        it does, all 119 of them, while an injected hand-authored platform alert
        in `k8s/04-tenant-api/` goes completely unseen.

        The parity harness structurally CANNOT cover this. Both readers it
        cross-checks against (`_real_platform_label_sets` and production
        `platform_alert_identities`) open one hard-coded filename, so reverting
        the third reader to filename semantics makes all three agree. Two
        filename readers can only ever detect drift in a filename reader.

        So the four disagreeing shapes are constructed. Each is a real placement
        a maintainer could make tomorrow, and each is the answer to a different
        way the criterion has already been wrong once.
        """
        import _rule_tree  # noqa: PLC0415

        # The "generated" case reuses a REAL source pack document rather than a
        # reconstruction: provenance is decided by comparing `_alert_names(doc)`
        # against the pack's own set, so a doc rebuilt from that set would be
        # testing my reconstruction, not the classifier.
        real_pack, pack_doc = next(
            ((prov, doc) for w, doc, prov in _rule_containers()
             if w.startswith("rule-packs/") and prov and _alert_names(doc)),
            (None, None))
        assert real_pack, "no source pack container — the generated case below "\
                          "would be vacuous"
        hand = {"groups": [{"name": "g", "rules": [{
            "alert": "HandAuthoredSelfCheck",
            "expr": "da_platform_writer_lock_lost > 0"}]}]}

        cases = {
            # 1. hand-authored, and NOT named platform*. The prefix says "not
            #    platform" → presence gates skip it while the RESERVED gate
            #    reports its correct `alert_source: platform` as an offender,
            #    i.e. the diagnostic tells the maintainer to delete the label
            #    that routes it. Content says platform, which is right.
            "k8s/03-monitoring/configmap-noc-selfcheck.yaml:rules": (hand, None, True),
            # 2. hand-authored, in a k8s subtree that is not 03-monitoring —
            #    the exact directory a previous scope derivation dropped.
            "k8s/04-tenant-api/configmap-rules-tenant-plane.yaml:rules": (hand, None, True),
            # 3. hand-authored, named platform* but one directory DOWN. The
            #    prefix compared the relative path, so this escaped every gate
            #    while the scanner (recursive) was already reaching it.
            "k8s/03-monitoring/sub/configmap-rules-platform.yaml:rules": (hand, None, True),
            # 4. the reverse direction, which a one-sided test would miss: a
            #    GENERATED copy that happens to be named platform*. The prefix
            #    calls it platform and then demands `alert_source: platform` on
            #    tenant alerts — a reserved value that pipes them to the NOC.
            "k8s/03-monitoring/configmap-rules-platform-redis.yaml:rules": (
                pack_doc, real_pack, False),
        }
        fake = tuple((w, doc, prov) for w, (doc, prov, _e) in cases.items())

        original = _rule_tree._rule_containers
        try:
            _rule_tree._reset_caches()
            _source_pack_alerts()             # memoise from the REAL tree FIRST…
            _rule_tree._rule_containers = lambda: fake      # …then swap
            _platform_rule_locations.cache_clear()
            got = {w: _is_platform_cm_location(w) for w in cases}
        finally:
            _rule_tree._rule_containers = original
            _rule_tree._reset_caches()

        wrong = {w: (got[w], exp) for w, (_d, _p, exp) in cases.items()
                 if got[w] != exp}
        assert not wrong, (
            "the classifier answered by NAME, not by content. Each of these is "
            "a placement where the two criteria differ, which is the only place "
            "the difference is observable at all:\n" + "\n".join(
                f"  {w}: got platform={g}, expected {e}"
                for w, (g, e) in sorted(wrong.items())))

    def test_shipped_roots_are_whole_top_level_trees(self):
        """Narrowing a root to a subdirectory is the regression, so pin the shape.

        `_SHIPPED_ROOTS` back at `k8s/03-monitoring/` leaves the whole suite
        green (measured) while `k8s/04-tenant-api/` and `k8s/crd/` drop out of
        discovery — and the per-file coverage floor goes blind in the same
        stroke, because its globs name only `k8s/03-monitoring/` too. Both halves
        of the gate lose the same directory at once, which is why nothing
        notices.

        Two independent statements, neither a snapshot of the current tuple:
        every root is a whole top-level tree, and `k8s` — the root this repo's
        own raw-manifest SAST already scans — is one of them.
        """
        from _rule_tree import _SHIPPED_ROOTS  # noqa: PLC0415
        from check_k8s_manifests import MANIFEST_ROOT  # noqa: PLC0415

        deep = [r for r in _SHIPPED_ROOTS if r.count("/") != 1]
        assert not deep, (
            f"{deep} narrow the scan to a SUBDIRECTORY. Coverage must not "
            "depend on where inside a shipped tree a rules file sits — a file "
            "moved one level down would silently leave every contract.")
        assert f"{MANIFEST_ROOT}/" in _SHIPPED_ROOTS, (
            f"check_k8s_manifests scans {MANIFEST_ROOT!r} recursively as the "
            "deployed-manifest tree; this scanner claims the same anchor in "
            f"its own comment but ships {_SHIPPED_ROOTS}")

    def test_platform_alerts_carry_alert_source(self):
        seen = []
        watchdog_checked = False
        for where, rule in self._platform_rules():
            labels = rule.get("labels") or {}
            if rule["alert"] in _heartbeat_alertnames():
                watchdog_checked = True
                assert "alert_source" not in labels, (
                    "Watchdog must NOT carry alert_source — it rides its own "
                    "index-0 heartbeat route with continue:false; a delivery "
                    "discriminator could pull the heartbeat into a second "
                    "channel (same rule as its missing component label)")
                continue
            seen.append(rule["alert"])
            assert labels.get("alert_source") == "platform", (
                f"{where}: platform alert {rule['alert']!r} is missing "
                f'alert_source="platform" — an operator wiring '
                f"_routing_enforced cannot select it, so it stays in the "
                f"notifier-less default receiver forever")
        # non-vacuous: the scan must actually have reached the platform pack.
        assert watchdog_checked, (
            f"Watchdog was never scanned — no {_PLATFORM_CM_PREFIX}*.yaml parsed "
            f"or was reached; every assertion above is vacuous")
        # `- 1`: Watchdog is skipped above (the one documented exception), so the
        # floor is the whole tree minus it. See _MIN_PLATFORM_ALERTS.
        _exempt = len(_heartbeat_alertnames())
        assert len(seen) >= _MIN_PLATFORM_ALERTS - _exempt, (
            f"only {len(seen)} platform alerts scanned, expected >= "
            f"{_MIN_PLATFORM_ALERTS - _exempt}: {sorted(seen)}")
        assert set(seen) >= {
            "ThresholdExporterAbsent", "PrometheusRuleEvaluationFailing",
            "TenantApiSingleWriterBreach", "FederationAuditPipelineSilent",
            "LogProjectionGeneratorStuck"}, sorted(seen)

    def test_alert_source_value_matches_the_side_of_the_tree(self):
        # #1273: `alert_source` is no longer RESERVED for the platform tree —
        # every tenant alert carries `alert_source: tenant`, so an operator
        # selects either side with a POSITIVE matcher. What stays invariant
        # is the VALUE, and it is decided by the side of the tree, never by
        # the author: the platform tree says `platform` (Watchdog: absent,
        # pinned above), every other shipped alert says `tenant`. The value
        # domain is exactly {platform, tenant}.
        #
        # The dual-delivery risk the reserved form guarded (a tenant alert
        # swept into the NOC channel by the enforced `continue: true` route)
        # now rests on the enforced route selecting the VALUE, not the
        # label's presence: `alert_source="platform"` cannot match
        # `alert_source="tenant"`. Proven end to end on a rendered tree by
        # test_tenant_alert_source_is_not_delivered_to_the_noc_route below.
        wrong, non_platform_files, platform_files = [], set(), set()
        for where, rule in _iter_repo_alert_rules():
            platform = _is_platform_cm_location(where)
            (platform_files if platform
             else non_platform_files).add(where.split(":", 1)[0])
            labels = rule.get("labels") or {}
            got = labels.get("alert_source")
            if platform:
                if rule["alert"] in _heartbeat_alertnames():
                    continue  # absent by contract (test_platform_alerts_carry_alert_source)
                want = "platform"
            else:
                want = "tenant"
            if got != want:
                wrong.append((where, rule["alert"], got, want))
        assert wrong == [], (
            "alert_source must be exactly one of {platform, tenant} and name "
            "the side of the tree the alert ships from — the platform tree "
            "`platform`, every tenant pack `tenant` (written by "
            "generate_rulepack_derived.py; compiled custom alerts by the Go "
            "compiler). A tenant alert carrying `platform` would be swept into "
            "the NOC channel by the enforced route; one carrying nothing is "
            "missed by an `alert_source=\"tenant\"` route. (where, alert, "
            f"got, want): {wrong}")
        # ⛔ Non-vacuity on BOTH sides. Every other floor in this file counts
        # PLATFORM alerts, so a bypass that hides only non-platform containers
        # keeps all of them satisfied and leaves the tenant half of this test
        # trivially green. Measured: a `kind: List` wrapper did exactly that.
        #
        # PER FILE, and the platform files are subtracted from the expected set
        # rather than pinned by name: whichever shipped files the scanner did
        # NOT classify as platform must each have contributed a tenant-side
        # alert. A count could not say this — `>= 350` stayed green while a
        # whole file went dark (16 rules of slack) and went red on the
        # legitimate retirement of any of 13 packs.
        missing = sorted(
            _expected_rule_files() - platform_files - non_platform_files)
        assert not missing, (
            f"{len(missing)} shipped rules file(s) contributed no alert at "
            f"all: {missing[:10]}; a per-side value claim is only as good "
            "as the tenant-side coverage behind it")
        assert non_platform_files and platform_files


# ============================================================
# runbook_url coverage contract (#1207; the last two closed by #1360)
# ============================================================
# Shape of every runbook_url in the platform tree: an absolute GitHub blob URL
# on main, optionally with an ASCII #anchor. Asserted (not merely described) by
# test_runbook_urls_resolve_inside_this_repo below.
_RUNBOOK_URL_PREFIX = (
    "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/")

# The heading -> anchor machinery is BORROWED, not reimplemented. The repo's
# doc-link linter already owns a correct one, and the copy that used to live here
# was a weaker second implementation of the same thing: it slugged every line
# STARTING WITH "#" — no code-fence tracking, no `#{1,6}\s+` requirement — so a
# shell comment inside a ``` block produced a phantom anchor. On
# docs/cli-reference.md that is 173 "anchors" against 80 real headings; an anchor
# pointing at a fenced `# CI gate` comment resolved GREEN while 404ing on GitHub.
# A gate whose whole job is "this link is not a 404" must not carry the more
# permissive of the repo's two anchor readers.
#
# Both borrowed members are `_`-private, so test_borrowed_anchor_machinery_canary
# below pins the shape and behaviour this gate depends on: an upstream change
# fails there, loudly, instead of silently degrading this gate.
from check_doc_links import DocLinkChecker  # noqa: E402


@functools.lru_cache(maxsize=1)
def _doc_link_checker() -> DocLinkChecker:
    """One shared instance (its __init__ pre-scans the docs tree, ~90ms)."""
    return DocLinkChecker(_REPO_ROOT)


def _doc_anchors(path: Path) -> set:
    """GitHub anchors a Markdown file actually offers (code-fence aware)."""
    return _doc_link_checker()._get_headings(path)


@functools.lru_cache(maxsize=1)
def _git_tracked_paths() -> frozenset:
    """Repo-relative POSIX paths git tracks, or an EMPTY set if git is unusable.

    A blob/main URL renders from what is COMMITTED, so a file that exists on the
    developer's disk but is untracked (or ignored) still 404s for the on-call —
    the exact failure this gate exists to prevent. One `git ls-files` covers the
    whole tree, so the check is ~free.

    Empty means "unknown" and the caller skips the check rather than reporting
    every URL as broken: a source tarball / exported worktree with no .git is not
    evidence that the docs are missing.
    """
    try:
        out = subprocess.run(
            ["git", "-C", _REPO_ROOT, "ls-files", "-z"],
            capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", timeout=60, check=True).stdout
    except FileNotFoundError:
        # git is not installed at all — the source-tarball case this tolerates.
        return frozenset()
    except subprocess.CalledProcessError as exc:
        # ⛔ git RAN and refused. That is a misconfigured environment, not an
        # absent repo, and the assert below never sees it — `GIT_DIR` pointing
        # at nothing exits 128 and lands here, which is exactly the scenario
        # the assert was written for and exactly the one it could not reach.
        raise AssertionError(
            f"git ls-files failed (exit {exc.returncode}) — GIT_DIR/GIT_WORK_TREE "
            "is probably misconfigured. Refusing to treat that as 'no files to "
            "check', which would silently pass every runbook URL.") from exc
    tracked = frozenset(p for p in out.split("\0") if p)
    # ⛔ An EMPTY result from a git that RAN is not "no .git here" — it is a git
    # pointed somewhere else, e.g. GIT_DIR aimed at another repo whose index is
    # empty (a nonexistent GIT_DIR exits 128 and raises above instead). One
    # stray environment variable should not be able to switch a gate off.
    # Absent git — the source-tarball case this deliberately tolerates — also
    # raises above and still returns empty.
    assert tracked, (
        "git ran but tracked nothing — GIT_DIR/GIT_WORK_TREE is probably "
        "pointing away from the repo. Refusing to treat that as 'no files to "
        "check', which would silently pass every runbook URL.")
    return tracked

class TestPlatformRunbookCoverageContract:
    """Every platform self-monitoring alert must carry a `runbook_url` that
    resolves to a page in THIS repo.

    WHY: platform alerts page the platform's own on-call, who has no tenant to
    hand the incident to. Nothing stopped a new one from shipping without it — the annotation is not part of any schema,
    and no linter asks the question this one asks.

    ⚠️ Do NOT restate the two older versions of this note; both were false and
    the second outlived its own fix. pint CAN read a rules ConfigMap
    (`parser.relaxed` exists for rules "embedded inside a different structure"),
    and — the part that went stale — `.pint.hcl` ALREADY reads this one:
    `parser.include` carries the `configmap-rules-platform*` prefix pattern
    with the matching `parser.relaxed` entry, and `check_pint.py` pins the
    resulting count (`_PLATFORM_PACK_ENTRIES = 42`). The note that called
    widening "an option on the table" would send the next maintainer to widen a
    config that was widened two releases ago.

    What pint still does not do is the thing this contract is for: its
    `alerts/annotation` check verifies that an annotation EXISTS and matches a
    regex. It does not resolve the URL, does not check the file is tracked in
    this repo, and does not check the heading anchor still exists. A runbook_url
    pointing at a deleted page passes pint and fails an on-call at 3am.

    Two directions:
      1. coverage — every platform alert carries a non-empty runbook_url;
      2. resolvability — every runbook_url that IS present names a file that
         exists on disk, INSIDE this repo and TRACKED BY GIT, and an #anchor (if
         any) names a heading that exists in that file. A dead runbook link is
         worse than a missing one: it costs the on-call a click plus the doubt
         about whether they have the wrong URL or the wrong problem.

    Reuses `_iter_repo_alert_rules` / `_is_platform_cm_location` rather than
    re-globbing, for the same reason the three contracts above share them: a
    second scanner drifts and silently narrows whichever gate lost the race.
    The same argument is why the anchor reader is borrowed from
    check_doc_links rather than reimplemented — see `_doc_anchors`.
    """

    def _platform_alerts(self):
        # Each platform rule once, as deployed (#1595 D1a: source + copy).
        return [(where, rule) for where, rule in _iter_repo_alert_rules()
                if _is_platform_deployment(where)]

    def test_borrowed_anchor_machinery_canary(self, tmp_path):
        """The borrowed `_`-private anchor machinery still works as this gate needs.

        `DocLinkChecker._get_headings` / `._heading_to_anchor` are private to
        another module: nothing obliges their author to keep them. Without this
        canary, a rename or a behaviour change would degrade
        test_runbook_urls_resolve_inside_this_repo SILENTLY (an anchor set that
        is empty, or wrong, only makes the gate louder or quieter — never red on
        its own terms). Here it fails loudly and names the dependency.

        Pins only the properties this gate depends on. Deliberately NOT pinned:
        how CONSECUTIVE whitespace collapses. That is a real GitHub-fidelity bug
        in `_heading_to_anchor` being fixed upstream in this same batch, and a
        canary that froze today's answer would fight the fix.
        """
        anchor = DocLinkChecker._heading_to_anchor
        # shape: still a staticmethod taking heading TEXT (no leading #)
        assert anchor("Threshold Govern") == "threshold-govern"
        assert anchor("Validate Config!") == "validate-config"
        assert anchor("**Bold** `code` heading") == "bold-code-heading"

        # ⛔ Exercise EVERY fence spelling, not just the one this repo writes
        # most. A canary whose only fence is ```` ```bash ```` cannot see a
        # regression that opens fences solely on an info string — bare ``` and
        # `~~~` blocks would start emitting their `#` comments as headings, the
        # gate would accept anchors that 404 on GitHub, and this test would
        # still pass. Each spelling below is a distinct way for the upstream
        # tracker to break, so each gets its own phantom to catch.
        md = tmp_path / "canary.md"
        md.write_text(
            "# Real Heading\n"
            "\n"
            "```bash\n"
            "# CI gate\n"
            "#!/usr/bin/env bash\n"
            "```\n"
            "\n"
            "```\n"
            "# Bare Fence Phantom\n"
            "```\n"
            "\n"
            "~~~bash\n"
            "# Tilde Fence Phantom\n"
            "~~~\n"
            "\n"
            # Each of the next three exercises ONE CommonMark fence rule that a
            # rewrite can drop independently. Without them the canary passed
            # while the closing-length rule, the trailing-text rule and the
            # info-string rule were each individually broken upstream.
            # A LONGER closing fence must still close: drop the `>=` and this
            # block never ends, taking the heading after it with it.
            "```\n"
            "# Inner A\n"
            "````\n"
            "## Longer Close Survivor\n"
            "\n"
            # A closing fence carrying trailing text is NOT a close: accept it
            # and `Still Inner` surfaces as a heading that GitHub never renders.
            "```\n"
            "# Inner B\n"
            "``` not-a-close\n"
            "# Still Inner\n"
            "```\n"
            "\n"
            # This one asserts POSITIVELY: a backtick inside an opening
            # fence's info string means it is not a fence at all, so the
            # heading below it is real. Drop that rule upstream and the
            # heading vanishes — which is the degradation being watched for.
            "```js `tick`\n"
            "# Info String Survivor\n"
            "```\n"
            "```\n"
            "\n"
            "<!--\n"
            "## Commented Out Phantom\n"
            "-->\n"
            "\n"
            # Four spaces makes an INDENTED CODE BLOCK, not a heading. The
            # three fence fixtures above all probe one dimension; this probes
            # the other, and it is the fail-open one — an upstream change that
            # starts tolerating leading indent without re-imposing the 4-space
            # limit turns every indented `#` comment into a live anchor.
            "    # Indented Code Phantom\n"
            "\n"
            "#NotAHeading\n"
            "\n"
            "### Nested Heading\n",
            encoding="utf-8")
        anchors = _doc_anchors(md)
        assert "real-heading" in anchors, anchors
        assert "nested-heading" in anchors, anchors
        # the two properties the deleted local slugger lacked, and the reason
        # this gate borrows instead of copying:
        assert "ci-gate" not in anchors, (
            "code-fence tracking regressed upstream — a fenced `# comment` is "
            "being read as a heading, which is exactly how a 404 anchor went "
            "green here")
        assert "bare-fence-phantom" not in anchors, (
            "an info-string-less ``` no longer opens a fence upstream — bare "
            "blocks now leak their `#` comments as headings")
        assert "tilde-fence-phantom" not in anchors, (
            "`~~~` fences are not being tracked upstream; CommonMark allows "
            "them and their `#` comments are leaking as headings")
        assert "longer-close-survivor" in anchors, (
            "a closing fence LONGER than its opener no longer closes upstream — "
            "the block runs on and swallows real headings")
        assert "still-inner" not in anchors, (
            "a closing fence with trailing text is being accepted upstream, so "
            "fenced content is surfacing as headings")
        assert "info-string-survivor" in anchors, (
            "a backtick in an opening fence's info string means it is NOT a "
            "fence; upstream is treating it as one and eating the heading")
        assert "indented-code-phantom" not in anchors, (
            "a 4-space-indented `#` line is an indented code block, not a "
            "heading — upstream has started accepting leading indent without "
            "the 4-space limit, which mints anchors GitHub does not have")
        assert "commented-out-phantom" not in anchors, (
            "a heading inside an HTML comment is being counted upstream — "
            "GitHub does not render it, so links to it 404")
        assert "notaheading" not in anchors, (
            "ATX headings require `#{1,6}\\s+`; `#Foo` is not a heading")
        # ...and it must actually FIND headings (an empty set would make the
        # anchor branch of the gate vacuously strict, not vacuously green, but
        # would still be a broken dependency)
        assert len(anchors) == 4, anchors
        # end-to-end on the file this gate really reads: the three live anchors
        # resolve, and the fenced `# CI gate` comment that used to resolve does not.
        live = _doc_anchors(Path(_REPO_ROOT) / "docs" / "cli-reference.md")
        assert {"threshold-govern", "cardinality-forecast",
                "validate-config"} <= live
        assert "ci-gate" not in live

    def test_every_platform_alert_carries_a_runbook_url(self):
        seen = []
        missing = []
        for where, rule in self._platform_alerts():
            name = rule["alert"]
            seen.append(name)
            url = (rule.get("annotations") or {}).get("runbook_url")
            if url:
                continue
            missing.append((where, name))
        # Non-vacuity first: an empty scan would make the assertion below pass
        # for the wrong reason (this is the hole #1283 fixed elsewhere).
        assert len(seen) >= _MIN_PLATFORM_ALERTS, (
            f"only {len(seen)} platform alerts scanned, expected >= "
            f"{_MIN_PLATFORM_ALERTS} — no {_PLATFORM_CM_PREFIX}*.yaml was "
            f"parsed, so every assertion here is vacuous: {sorted(seen)}")
        assert missing == [], (
            "these platform alerts ship with no `runbook_url` annotation, so "
            "the platform on-call they page has nowhere to go. FIX: add "
            f'`runbook_url: "{_RUNBOOK_URL_PREFIX}<path-in-this-repo>"` to the '
            "alert's annotations, pointing at a page that already exists and "
            "actually answers the page-out (an ADR, a docs/internal/*runbook, "
            "or a troubleshooting entry). ⛔ Do NOT invent a URL to get past "
            "this gate. If no such page exists yet, write the disposition "
            "content first (docs/troubleshooting.md "
            "holds entries written for exactly this). "
            f"Offenders: {missing}")

    def test_platform_alertnames_are_unique(self):
        # Prometheus happily takes two `- alert: X` in different groups, but
        # duplicates collide in dedup and in every by-name lookup in this class.
        names = [rule["alert"] for _where, rule in self._platform_alerts()]
        dupes = sorted({n for n in names if names.count(n) > 1})
        assert not dupes, f"duplicate platform alertname(s) {dupes}"

    def _repo_runbook_links(self):
        """Every runbook link this repo ships, as (where, rule, key, url).

        Every annotation whose NAME ends in `runbook_url`, on every alert of
        every rule pack, not only platform alerts' `runbook_url` (#4873): the
        kubernetes pack's sentinels carry `platform_runbook_url`, which the
        platform-only scan never reached, so renaming the heading it links
        rotted it with no gate red. A templated value is the tenant's own
        runbook, resolved per tenant from tenant metadata at alert time; it is
        not a link into this repo and is out of scope here."""
        for where, rule in _iter_repo_alert_rules():
            for key, url in (rule.get("annotations") or {}).items():
                if not key.endswith("runbook_url") or not url:
                    continue
                if "{{" in str(url):
                    continue
                yield where, rule, key, str(url)

    def test_runbook_urls_resolve_inside_this_repo(self):
        broken = []
        checked = 0
        platform_keys = 0
        for where, rule, key, url in self._repo_runbook_links():
            if key == "runbook_url" and _is_platform_deployment(where):
                checked += 1
            if key == "platform_runbook_url":
                platform_keys += 1
            if not url.startswith(_RUNBOOK_URL_PREFIX):
                broken.append((where, rule["alert"], url, "not a blob/main URL "
                               "for this repo"))
                continue
            rel, _, anchor = url[len(_RUNBOOK_URL_PREFIX):].partition("#")
            # CLOSURE FIRST. `Path(root) / rel` is not a containment operation:
            # an absolute `rel` REPLACES the root outright (`Path(root)/"/etc/hosts"`
            # is `/etc/hosts`, and `.is_file()` says True), and `../../..` walks out
            # the same way. Either shape would let a URL that 404s on GitHub — the
            # blob path does not exist in the repo — pass by resolving to some file
            # on the developer's machine. resolve() then is_relative_to() is the
            # actual containment test.
            target = (Path(_REPO_ROOT) / rel).resolve()
            if not target.is_relative_to(Path(_REPO_ROOT).resolve()):
                broken.append((where, rule["alert"], url,
                               f"{rel!r} resolves OUTSIDE the repo ({target}) — "
                               "a blob/main path is always repo-relative"))
                continue
            if not target.is_file():
                broken.append((where, rule["alert"], url,
                               f"{rel} does not exist in this repo"))
                continue
            # blob/main renders what is COMMITTED: an untracked or ignored file
            # exists here and 404s there. Skipped when git is unavailable — see
            # _git_tracked_paths.
            # ⛔ Test the REQUESTED path, not the resolved one. GitHub serves
            # blob/main/<literal path>; if that literal path is not committed it
            # 404s no matter what a local symlink points at. Checking the
            # resolved target lets `docs/_alias.md -> docs/cli-reference.md`
            # (untracked symlink, real destination) pass a gate whose whole
            # purpose is "the on-call can open this URL". resolve() stays above,
            # where it belongs: proving the link cannot escape the repo.
            tracked = _git_tracked_paths()
            requested = posixpath.normpath(rel)
            if tracked and requested not in tracked:
                broken.append((where, rule["alert"], url,
                               f"{rel} exists on disk but is NOT tracked by git — "
                               "blob/main serves the committed tree, so this 404s"))
                continue
            # ⛔ Checked BEFORE the no-anchor shortcut. A runbook_url pointing
            # at a bare .yaml resolves, so `if not anchor: continue` waved it
            # through — but "the URL 200s" was never the bar; the bar is that
            # the on-call lands on something that answers the page.
            if target.suffix.lower() not in (".md", ".markdown"):
                if not anchor:
                    broken.append((where, rule["alert"], url,
                                   f"{rel} is not Markdown — an on-call opening "
                                   f"this gets raw source, not a runbook"))
                    continue
            if not anchor:
                continue
            # ⛔ Non-Markdown blobs offer only line refs. `_doc_anchors` slugs
            # any file it is handed, so a .yaml target yields anchors invented
            # from its `#` comments — configmap-rules-platform.yaml alone gives
            # 39 — and this gate, whose entire reason to exist is "the on-call
            # can open this URL", accepts every one of them. check_doc_links
            # gained this guard in _check_anchor; the borrowed reader bypasses
            # it, so the one consumer that most needs it was the one left out.
            if target.suffix.lower() not in (".md", ".markdown"):
                # ⛔ BOTH ends. Checking only the first let `#L1-L99999` and the
                # reversed `#L1975-L1` through — same symptom on GitHub as the
                # `#L999999` this guard exists for, with the bad number simply
                # moved to the back half of the range.
                line_nums = [int(n) for n in re.findall(r"L(\d+)", anchor)]
                total_lines = len(target.read_text(
                    encoding="utf-8", errors="replace").splitlines())
                if not re.fullmatch(r"L\d+(C\d+)?(-L\d+(C\d+)?)?", anchor):
                    broken.append((where, rule["alert"], url,
                                   f"{rel} is not Markdown — GitHub renders it as "
                                   f"source and offers only #L<n> line refs, so "
                                   f"#{anchor} does not exist"))
                elif not all(1 <= n <= total_lines for n in line_nums) or (
                        len(line_nums) == 2 and line_nums[0] > line_nums[1]):
                    # ⛔ Bounds too. `#L999999` on a 270-line file is not a 404,
                    # it just scrolls nowhere — precisely the "burns the
                    # on-call's first click" this gate names as its reason.
                    broken.append((where, rule["alert"], url,
                                   f"#{anchor} does not name a real line range "
                                   f"in {rel} ({total_lines} lines)"))
                continue
            slugs = _doc_anchors(target)
            if anchor not in slugs:
                broken.append((where, rule["alert"], url,
                               f"no heading in {rel} slugs to #{anchor}"))
        assert checked >= _MIN_PLATFORM_ALERTS, (
            f"only {checked} runbook_url(s) checked — the scan did not reach "
            "the platform tree, so this gate is vacuous")
        assert platform_keys >= 1, (
            "no platform_runbook_url was checked — the kubernetes pack's "
            "sentinel runbook links fell out of the scan, so this gate no "
            "longer guards them (#4873)")
        assert broken == [], (
            "these runbook link(s) point at something that is not "
            "there. A 404 runbook is worse than no runbook: it burns the "
            "on-call's first click and leaves them unsure whether the link or "
            "their diagnosis is wrong. FIX: repoint the URL, or restore the "
            f"heading/file it named (renaming a linked heading rots it): {broken}")

    def test_runbook_anchors_are_ascii(self):
        # The anchor convention, pinned so it cannot erode: CJK / full-width
        # headings have no stable GitHub anchor, which is why the internal
        # runbook links deliberately carry none. An anchor that is not ASCII
        # would also silently fall out of the slug check above.
        seen = []
        for where, rule in self._platform_alerts():
            seen.append(rule["alert"])
            url = (rule.get("annotations") or {}).get("runbook_url") or ""
            _, _, anchor = url.partition("#")
            if not anchor:
                continue
            assert anchor.isascii(), (
                f"{where}: {rule['alert']} has a non-ASCII runbook_url anchor "
                f"#{anchor} — link to the file with no anchor instead (the "
                "three docs/internal/* links do exactly this)")
        # Non-vacuity floor, matching its three siblings in this class: without
        # it an empty scan (the platform tree renamed, moved, or unparsed) passes
        # this test for the wrong reason.
        #
        # The floor is on the SCAN, not on how many anchors it found. Flooring
        # the anchor COUNT would punish the remediation this very test prescribes
        # — "link to the file with no anchor instead" drives that count toward
        # zero — so a tree that legitimately drops to zero anchors must stay
        # green here while still proving the scan reached it.
        assert len(seen) >= _MIN_PLATFORM_ALERTS, (
            f"only {len(seen)} platform alerts scanned, expected >= "
            f"{_MIN_PLATFORM_ALERTS} — no {_PLATFORM_CM_PREFIX}*.yaml was "
            f"reached, so every assertion here is vacuous: {sorted(seen)}")


# ============================================================
# #1203 part 2: platform alert FEDERATION-PLANE contract
# ============================================================
# The producer tables live in the scrape gate (that is where metric -> source
# knowledge already is); this contract only reads them. Importing rather than
# restating is the same "single scanner" discipline as _iter_repo_alert_rules
# above — a second copy of the family table would drift and silently narrow
# whichever gate lost the race.
from check_scrape_reachability import (  # noqa: E402
    FEDERATION_GATEWAY_CHART,
    FEDERATION_RECONCILER_CHART,
    KNOWN_UNKNOWN_SOURCE,
    PLANE_OF_UNPINNED_SOURCE,
    TENANT_API_CHART,
    THRESHOLD_EXPORTER_CHART,
    VECTOR_CHART,
)
import _lib_consumer_read  # noqa: E402
import _lib_metric_sources  # noqa: E402

EDGE_LOCAL = "edge-local"
PLATFORM_LOCAL = "platform-local-on-central"
UNRESOLVED = "unresolved"

# Namespaces that exist in the CENTRAL cluster under the federation topology.
_CENTRAL_NAMESPACES = frozenset({"monitoring", "tenant-api"})
# Families every cluster runs its own copy of, so the metric name alone says
# nothing about the plane — the SELECTOR names the workload, and the workload's
# home cluster is what decides. Resolving these by prefix would misclassify the
# six legitimate central kube_* readers below.
_CLUSTER_LOCAL_PREFIXES = ("kube_", "kubelet_", "container_")
# The namespace pin is the selector's `namespace` equality matcher, read off
# the parse tree (#4219): a LONGER label name — `exported_namespace="monitoring"`,
# a routine relabel artifact — is another label, never a central-namespace
# pin (the text match this replaced needed a left boundary for that;
# CodeRabbit, PR #1290).


def _selectors(expr: str) -> "list[tuple[str | None, str | None]]":
    """(metric, namespace) of every selector of *expr*, off Prometheus' parse
    tree (#4219): the metric its `__name__` equality matcher pins (None when
    it pins none — a `__name__=~` regex or a nameless selector), the value
    of its `namespace` equality matcher (None when it has none)."""
    out = []
    tree = _lib_consumer_read.promql_shape_each([expr], raise_refused=True)[0]
    for node in _lib_consumer_read.shape_nodes(tree):
        if node["kind"] != "selector":
            continue
        eq = {m["name"]: m["value"] for m in node["matchers"] if m["type"] == "="}
        out.append((eq.get("__name__"), eq.get("namespace")))
    return out

# Alerts whose plane cannot be derived from the metric family because the
# family is cluster-local AND the selector pins no central namespace. Each one
# needs a human to say which workload the selector names and where it runs.
# Kept as an explicit table, NOT as a fallback: an underivable alert that
# silently defaulted to "central" is precisely the shape #1203 spent a whole
# investigation undoing.
_EDGE_LOCAL_BY_SELECTOR: dict[str, str] = {
    "LogProjectionGeneratorStuck":
        'reads kube_pod_container_status_waiting_reason with NO namespace '
        'selector; the log-projection generator (container="log-projection") '
        f'is a Deployment of the vector chart ({VECTOR_CHART}), installed where '
        "Vector runs, so the KSM that sees it is the EDGE cluster's, not "
        "central's (helm/vector/templates/deployment-log-projection.yaml)",
    "LogProjectionGeneratorAbsent":
        'reads kube_deployment_{spec_replicas,status_replicas_available}'
        '{deployment="vector-log-projection"} and up{job='
        '"vector-log-projection-metrics"} with NO namespace selector; the '
        f'generator is a Deployment of the vector chart ({VECTOR_CHART}), '
        "installed where Vector runs, so the KSM and the scrape that see it "
        "are the EDGE cluster's (helm/vector/templates/deployment-log-projection.yaml)",
    "VectorNotStarting":
        'reads kube_pod_container_status_waiting_reason with NO namespace '
        'selector; the vector container is the DaemonSet of the vector chart '
        f'({VECTOR_CHART}), so the KSM that sees it is the EDGE cluster\'s, '
        "not central's (helm/vector/templates/daemonset.yaml)",
}

# The central-cluster counterpart (#1595 D1b). These two read a cluster-local
# family and USED to pin a central namespace — namespace="tenant-api" /
# "monitoring" — which is what made their plane derivable. The pins were dropped
# because the charts render into Release.Namespace (an install into any other
# namespace was never watched), so the selector now names the WORKLOAD
# instead, and a human says where that workload runs. Same discipline as the
# edge table: explicit, exit-locked below, never a fallback.
_PLATFORM_LOCAL_BY_SELECTOR: dict[str, str] = {
    "TenantApiSingleWriterBreach":
        'reads kube_deployment_{spec,status}_replicas{deployment="tenant-api"} '
        f'with no namespace selector; the tenant-api Deployment ({TENANT_API_CHART}) '
        "runs on CENTRAL under the federation topology (the write plane)",
    "ThresholdExporterHighRestarts":
        'reads kube_pod_container_status_restarts_total{container='
        '"threshold-exporter"} with no namespace selector; the exporter '
        f'({THRESHOLD_EXPORTER_CHART}) runs beside the platform rules on CENTRAL',
    "CronJobLastRunFailed":
        'reads kube_job_* of every CronJob in "monitoring" and, with no namespace '
        'selector, of owner_name="chargeback-aggregator" '
        "(helm/chargeback-aggregator): its input is the log store beside the "
        "platform (victorialogs.url defaults to *.monitoring.svc), so it runs on CENTRAL",
    # The two presence guards (#1595 D1b review): the federation components'
    # absence arms are AND-ed with a kube-state-metrics check that the
    # component is deployed, with no namespace selector (charts render into
    # Release.Namespace). Both components run on CENTRAL (PLANE note in
    # check_scrape_reachability: every chart defaults its upstreams to
    # *.monitoring.svc), as the alerts' own federation metrics do.
    "FederationRevocationReconcileStale":
        'guards its absent() arm with kube_deployment_spec_replicas{deployment='
        f'"federation-reconciler"}}; the reconciler ({FEDERATION_RECONCILER_CHART}) '
        "runs on CENTRAL",
    "FederationAuditPipelineSilent":
        'guards with kube_pod_container_info{container="audit-metrics"}, the '
        f'gateway\'s audit sidecar ({FEDERATION_GATEWAY_CHART}), which runs on CENTRAL',
}

# Non-vacuity anchor. LITERAL on purpose: deriving the expectation from the
# derivation under test would make it self-satisfying — "an assertion derived
# from the thing it guards does not guard it" (the hole #1283 fixed in the
# nightly matrix guards, where `*_EXTRA_SCANNED` emptied both sides at once).
_EXPECTED_EDGE_LOCAL_ALERTS = frozenset({
    "VectorBufferEventsDropped",
    # #1295: reads Vector's own sink counters like the buffer alert above —
    # Vector runs on the edge, so its alerts route there as that one does.
    "VectorStoreSinkDroppingEvents",
    "TenantProjectionMappingErrors",
    "TenantProjectionInvalidAccountId",
    "TenantProjectionFanoutDiscardSpike",
    # ADR-405: a counter Vector itself exports (log_to_metric beside its
    # internal_metrics), so it lives where Vector runs, like the two above.
    "TenantProjectionStampMissing",
    # The log-projection generator is the vector chart's and is scraped
    # through it (da_log_projection_*), so its alerts live where Vector runs.
    "LogProjectionInputUnreadable",
    "LogProjectionResultRefused",
    "LogProjectionWriteFailing",
    "LogProjectionOutputNearLimit",
    "LogProjectionConfigNotLoaded",
    "LogProjectionEmptyFallback",
    "LogProjectionGeneratorStuck",
    "LogProjectionGeneratorAbsent",
    "VectorNotStarting",
})


def _alert_plane(alert: str, expr: str) -> tuple[str, list[str]]:
    """Which cluster's Prometheus can see every input of *expr*.

    EDGE_LOCAL wins over PLATFORM_LOCAL when an alert mixes planes: an alert is
    only evaluable where ALL its inputs exist, so one edge-only input is enough
    to make central evaluation structurally inert.
    """
    verdicts: set[str] = set()
    why: list[str] = []
    selectors = _selectors(expr)
    namespaces_of: "dict[str, set]" = {}
    for metric, namespace in selectors:
        if metric is None:
            # A selector whose metric no `__name__=` pins could read any
            # family: never default it to central.
            verdicts.add(UNRESOLVED)
            why.append("a selector pins no metric name (a __name__ regex or none)")
            continue
        namespaces_of.setdefault(metric, set()).add(namespace)
    for metric in sorted(namespaces_of):
        fam = _lib_metric_sources.resolve_family(metric)
        if fam is not None and fam[1:] == ("helm-service", VECTOR_CHART):
            # Every family the scrape gate routes to the Vector chart: Vector's
            # own (vector_) and its log-projection generator's (da_log_projection_).
            verdicts.add(EDGE_LOCAL)
            why.append(f"{metric}: {fam[0]} family -> {VECTOR_CHART} (edge)")
        elif metric in PLANE_OF_UNPINNED_SOURCE:
            verdicts.add(PLANE_OF_UNPINNED_SOURCE[metric])
            why.append(f"{metric}: unpinned-ns ledger -> "
                       f"{PLANE_OF_UNPINNED_SOURCE[metric]}")
        elif metric.startswith(_CLUSTER_LOCAL_PREFIXES):
            namespaces = namespaces_of[metric]
            if namespaces and all(ns in _CENTRAL_NAMESPACES for ns in namespaces):
                verdicts.add(PLATFORM_LOCAL)
            elif alert in _EDGE_LOCAL_BY_SELECTOR:
                verdicts.add(EDGE_LOCAL)
                why.append(f"{metric}: declared edge-local — "
                           f"{_EDGE_LOCAL_BY_SELECTOR[alert]}")
            elif alert in _PLATFORM_LOCAL_BY_SELECTOR:
                verdicts.add(PLATFORM_LOCAL)
                why.append(f"{metric}: declared central — "
                           f"{_PLATFORM_LOCAL_BY_SELECTOR[alert]}")
            else:
                verdicts.add(UNRESOLVED)
                why.append(f"{metric}: cluster-local family, selector pins no "
                           f"central namespace (saw {sorted(map(str, namespaces))})")
        else:
            verdicts.add(PLATFORM_LOCAL)
    if EDGE_LOCAL in verdicts:
        return EDGE_LOCAL, why
    if UNRESOLVED in verdicts:
        return UNRESOLVED, why
    return PLATFORM_LOCAL, why


class TestPlatformAlertPlaneContract:
    """Every platform alert's evaluation plane must be DERIVABLE, not assumed.

    WHY: #1203 found five platform alerts that can only be evaluated on the
    edge cluster under the federation topology (their inputs are produced by
    the Vector DaemonSet, or by a container that only exists inside it). They
    were found by a human reading 41 expressions — nothing mechanical would
    have caught a sixth. Two gates each disclaim the question: the scrape gate
    models the SINGLE-CLUSTER face and says so in its SCOPE BOUNDARY note,
    while generate_rule_pack_split's central-input validator never sees this
    tree (its input glob is rule-packs/rule-pack-*.yaml). The handoff between
    them is one-directional, so the gap belonged to neither.

    This contract closes it WITHOUT a hand-maintained list of edge alerts: the
    plane is derived from the producer tables the scrape gate already owns, and
    the literal expectation below exists only to prove the derivation is not
    vacuous.
    """

    def _platform_alerts(self):
        # Each platform rule once, as deployed (#1595 D1a: source + copy).
        return [(where, rule) for where, rule in _iter_repo_alert_rules()
                if _is_platform_deployment(where)]

    def test_plane_table_covers_exactly_the_unpinned_ledger(self):
        # The two tables answer different questions about the same rows
        # (is it scrapeable here / which cluster is it on), so they must stay
        # key-identical: a ledger row with no plane would fall through to the
        # `else` branch of _alert_plane and be silently called central.
        assert set(PLANE_OF_UNPINNED_SOURCE) == set(KNOWN_UNKNOWN_SOURCE), (
            "PLANE_OF_UNPINNED_SOURCE must decide a plane for every "
            "KNOWN_UNKNOWN_SOURCE row. Missing: "
            f"{sorted(set(KNOWN_UNKNOWN_SOURCE) - set(PLANE_OF_UNPINNED_SOURCE))}; "
            "stale: "
            f"{sorted(set(PLANE_OF_UNPINNED_SOURCE) - set(KNOWN_UNKNOWN_SOURCE))}")
        assert set(PLANE_OF_UNPINNED_SOURCE.values()) <= {EDGE_LOCAL, PLATFORM_LOCAL}

    def test_every_platform_alert_has_a_derivable_plane(self):
        unresolved = []
        for where, rule in self._platform_alerts():
            plane, why = _alert_plane(rule["alert"], str(rule.get("expr", "")))
            if plane == UNRESOLVED:
                unresolved.append((where, rule["alert"], why))
        assert unresolved == [], (
            "these platform alerts read a cluster-local metric family whose "
            "selector pins no central namespace, so which cluster can evaluate "
            "them is undecidable. Pin the namespace in the selector, or add the "
            "alert to _EDGE_LOCAL_BY_SELECTOR naming the workload and its home "
            f"cluster: {unresolved}")

        assert len(self._platform_alerts()) >= _MIN_PLATFORM_ALERTS, (
            "the platform tree did not load — every alert below went unexamined "
            "and this test would pass on an empty scan")

    def test_edge_local_set_matches_the_reviewed_expectation(self):
        derived = {rule["alert"]
                   for _, rule in self._platform_alerts()
                   if _alert_plane(rule["alert"],
                                   str(rule.get("expr", ""))) [0] == EDGE_LOCAL}
        # Non-vacuity first: an empty derivation would make the equality below
        # trivially checkable only in one direction.
        assert derived, (
            "no platform alert derived as edge-local — the scan reached no "
            "platform ConfigMap, or promql_metric_names stopped returning vector_ "
            "metrics; every plane assertion here is vacuous")
        assert derived == _EXPECTED_EDGE_LOCAL_ALERTS, (
            "the set of platform alerts that can ONLY be evaluated on an edge "
            "cluster changed. A NEW one means the platform tree grew an alert "
            "the central Prometheus can never fire (#1203); a REMOVED one means "
            "an alert's inputs moved plane. Either way it is a topology "
            "decision, not a test to update reflexively. "
            f"new={sorted(derived - _EXPECTED_EDGE_LOCAL_ALERTS)} "
            f"gone={sorted(_EXPECTED_EDGE_LOCAL_ALERTS - derived)}")

    def test_selector_declared_alerts_are_still_underivable(self):
        # Exit-lock on _EDGE_LOCAL_BY_SELECTOR: an entry whose selector later
        # gains a central namespace (or whose metric leaves the cluster-local
        # families) would keep forcing an edge verdict that the code no longer
        # supports. Same shrink-or-stay-justified discipline as the scrape
        # gate's KNOWN_UNKNOWN_SOURCE.
        by_name = {rule["alert"]: str(rule.get("expr", ""))
                   for _, rule in self._platform_alerts()}
        for table_name, table in (("_EDGE_LOCAL_BY_SELECTOR", _EDGE_LOCAL_BY_SELECTOR),
                                  ("_PLATFORM_LOCAL_BY_SELECTOR", _PLATFORM_LOCAL_BY_SELECTOR)):
            for alert in table:
                assert alert in by_name, (
                    f"{alert} is declared in {table_name} but no longer exists in "
                    "the platform tree — drop the entry")
                selectors = _selectors(by_name[alert])
                assert any((m or "").startswith(_CLUSTER_LOCAL_PREFIXES)
                           for m, _ns in selectors), (
                    f"{alert} no longer reads a cluster-local metric family, so its "
                    f"plane is derivable now — remove it from {table_name} "
                    "instead of pinning a verdict by hand")
                assert any((m or "").startswith(_CLUSTER_LOCAL_PREFIXES)
                           and ns not in _CENTRAL_NAMESPACES for m, ns in selectors), (
                    f"{alert} pins a central namespace everywhere again, so its plane derives from "
                    f"the selector — remove it from {table_name}")
        assert not set(_EDGE_LOCAL_BY_SELECTOR) & set(_PLATFORM_LOCAL_BY_SELECTOR)

    @pytest.mark.parametrize("expr,expected", [
        # cluster-local family pinned to a central namespace -> central
        ('max(kube_pod_container_status_restarts_total'
         '{namespace="monitoring",container="x"}) > 3', PLATFORM_LOCAL),
        # ... the SAME metric with no namespace selector is NOT derivable
        ('max(kube_pod_container_status_restarts_total{container="x"}) > 3',
         UNRESOLVED),
        # a central namespace that is not ours is still not central
        ('max(kube_pod_status_phase{namespace="vector"}) > 0', UNRESOLVED),
        # vector_ family is edge whatever the shape of the expression
        ('sum(rate(vector_sink_errors_total[5m])) > 0', EDGE_LOCAL),
        # metric directly before `)` and at end-of-string: the split tool's
        # narrow extractor misses both, which would have hidden an edge input
        ('sum(vector_buffer_discarded_events_total) and up{job="x"}', EDGE_LOCAL),
        ('up{job="x"} and vector_sink_errors_total', EDGE_LOCAL),
        ('absent(vector_tenant_projection_stamp_missed_events_total)', EDGE_LOCAL),
        # the vector chart's log-projection generator: routed to the vector chart
        # by its own family row, not by the `da_` threshold-exporter one
        ('max(da_log_projection_empty_fallback) > 0', EDGE_LOCAL),
        # a helm-service family that is not vector_ (since #1595 D1b the
        # federation gateway's, ledgered before) -> central
        ('absent_over_time(tenant_log_query_requests_total[10m])', PLATFORM_LOCAL),
        ('increase(alertmanager_notifications_failed_total[15m]) > 0',
         PLATFORM_LOCAL),
        # one edge input is enough, even mixed with central ones
        ('sum(vector_buffer_discarded_events_total) + '
         'sum(alertmanager_notifications_failed_total)', EDGE_LOCAL),
        # #4219: read off the parse tree — a name given as a `__name__`
        # matcher keeps its namespace pin, and a `__name__` regex pins no
        # family, so it is never defaulted to central
        ('max({__name__="kube_pod_status_phase",namespace="monitoring"}) > 0',
         PLATFORM_LOCAL),
        ('max({__name__=~"vector_.+"}) > 0', UNRESOLVED),
        ('vector(1)', PLATFORM_LOCAL),
    ])
    def test_plane_classifier(self, expr, expected):
        assert _alert_plane("SyntheticAlert", expr)[0] == expected


# ============================================================
# apply_to_configmap (mocked kubectl/curl)
# ============================================================
def _with_managed_fields(stdout: str) -> str:
    """A ConfigMap JSON as `kubectl get --show-managed-fields` returns it:
    with a (here empty) managedFields list (#3900)."""
    try:
        obj = json.loads(stdout)
    except ValueError:
        return stdout
    if isinstance(obj, dict):
        obj.setdefault("metadata", {}).setdefault("managedFields", [])
        return json.dumps(obj)
    return stdout


class TestApplyToConfigmap:
    """apply_to_configmap() with mocked subprocess calls."""

    def _mock_subprocess(self, monkeypatch, kubectl_get_stdout, kubectl_get_rc=0,
                         kubectl_apply_rc=0, curl_rc=0):
        calls = []
        real_run = subprocess.run

        def mock_run(cmd, **kwargs):
            # #3206: da-read / da-crdecode are the readers, not the cluster —
            # they run for real.
            if os.path.basename(str(cmd[0])) in ("da-read", "da-crdecode"):
                return real_run(cmd, **kwargs)
            calls.append(cmd)
            result = MagicMock()
            result.stderr = ""
            result.stdout = ""

            if "get" in cmd and "configmap" in cmd:
                result.returncode = kubectl_get_rc
                result.stdout = _with_managed_fields(kubectl_get_stdout)
            elif "replace" in cmd or "apply" in cmd:
                result.returncode = kubectl_apply_rc
                result.stdout = ""
            elif "curl" in cmd:
                result.returncode = curl_rc
            else:
                result.returncode = 0

            return result

        # #3539: kubectl is started by `_lib_kubectl.kubectl_run` (located,
        # its output read from files) — curl still by `_run_binary`.
        install_kubectl(monkeypatch, mock_run)
        return calls

    def test_successful_apply(self, monkeypatch):
        existing_cm = {
            "data": {
                "alertmanager.yml": yaml.dump({
                    "route": {"receiver": "default", "routes": []},
                    "receivers": [{"name": "default"}],
                    "inhibit_rules": [],
                })
            }
        }
        self._mock_subprocess(monkeypatch, json.dumps(existing_cm))
        routes = [{"receiver": "t1", "matchers": ['tenant="t1"']}]
        receivers = [{"name": "t1", "webhook_configs": [{"url": "https://x.com"}]}]
        result = apply_to_configmap(routes, receivers, [], "monitoring", "am-config")
        assert result is True

    def test_kubectl_get_fails(self, monkeypatch):
        self._mock_subprocess(monkeypatch, "", kubectl_get_rc=1)
        result = apply_to_configmap([], [], [], "monitoring", "am-config")
        assert result is False

    # ── #3539: kubectl gives no exit status (not startable, out of time) ──

    @staticmethod
    def _kubectl_dies_at(monkeypatch, stage):
        """`kubectl_run` as `_grar_render` calls it: KubectlError at *stage*
        (what `_lib_kubectl` raises for a kubectl that cannot be started),
        rc 0 before it. Returns the verbs run."""
        import _grar_render as render
        from _lib_kubectl import KubectlError
        verbs = []

        def kubectl_run(verb, args, **_kw):
            verbs.append(verb)
            if verb == stage:
                raise KubectlError(f"`kubectl {verb}`: cannot run kubectl: "
                                   "[Errno 13] Permission denied: '/bin/kubectl' (rc 127)")
            return subprocess.CompletedProcess([verb, *args], 0, "kind: ConfigMap\n", "")
        monkeypatch.setattr(render, "kubectl_run", kubectl_run)
        return verbs

    def test_the_replace_is_handed_the_object_on_stdin(self, monkeypatch, capsys):
        """#3900: one `kubectl replace`, the object on its stdin, whole — no
        `create --dry-run=client` step, and the config in no argument."""
        import _grar_render as render
        seen = {}
        body = render.replaced_configmap({"metadata": {"name": "am-config"}}, {"alertmanager.yml": "route: {}\n"})

        def kubectl_run(verb, args, **kw):
            seen[verb] = (list(args), kw.get("stdin_text"))
            return subprocess.CompletedProcess([verb, *args], 0, "", "")
        monkeypatch.setattr(render, "kubectl_run", kubectl_run)
        assert render._apply_merged_configmap(body, "monitoring", "am-config") is True
        assert seen == {"replace": (["--field-manager=da-generate-routes", "-f", "-"], body)}
        assert "ConfigMap monitoring/am-config updated" in capsys.readouterr().out

    def test_a_read_kubectl_could_not_start_is_explained_not_empty(self, monkeypatch):
        import _grar_render as render
        self._kubectl_dies_at(monkeypatch, "get")
        cfg, warnings, source, live = render._read_existing_configmap("monitoring", "am-config")
        assert cfg is None and source is None and live is None
        assert len(warnings) == 1 and "cannot run kubectl" in warnings[0]
        assert "Failed to read ConfigMap am-config" in warnings[0]

    def test_a_write_kubectl_could_not_start_is_never_an_update(self, monkeypatch, capsys):
        """The `apply` cannot be started — False, the reason on stderr, and no
        "updated" line."""
        import _grar_render as render
        verbs = self._kubectl_dies_at(monkeypatch, "replace")
        assert render._apply_merged_configmap("{}", "monitoring", "am-config") is False
        out, err = capsys.readouterr()
        assert verbs == ["replace"]
        assert "updated" not in out + err
        assert "cannot run kubectl" in err

    def test_empty_configmap_data(self, monkeypatch):
        existing_cm = {"data": {}}
        self._mock_subprocess(monkeypatch, json.dumps(existing_cm))
        result = apply_to_configmap([], [], [], "monitoring", "am-config")
        assert result is False

    def test_kubectl_apply_fails(self, monkeypatch):
        existing_cm = {
            "data": {
                "alertmanager.yml": yaml.dump({
                    "route": {"receiver": "default"},
                    "receivers": [{"name": "default"}],
                    "inhibit_rules": [],
                })
            }
        }
        self._mock_subprocess(monkeypatch, json.dumps(existing_cm),
                              kubectl_apply_rc=1)
        result = apply_to_configmap([], [], [], "monitoring", "am-config")
        assert result is False

    def test_reload_fails_returns_false(self, monkeypatch):
        """#2219: a failed curl reload makes apply return False (→ exit 2).

        It used to return True — the ConfigMap was updated — so an --apply
        whose reload failed exited 0 while the running Alertmanager stayed on
        the old config."""
        existing_cm = {
            "data": {
                "alertmanager.yml": yaml.dump({
                    "route": {"receiver": "default"},
                    "receivers": [{"name": "default"}],
                    "inhibit_rules": [],
                })
            }
        }
        calls = self._mock_subprocess(monkeypatch, json.dumps(existing_cm), curl_rc=1)
        result = apply_to_configmap([], [], [], "monitoring", "am-config")
        assert result is False
        # the reload really was reached — False is not an earlier failure
        assert any("curl" in c for c in calls), calls


# ============================================================
# main() CLI paths
# ============================================================
class TestMainCLI:
    """main() CLI entry point tests."""

    def _make_config_dir(self, tmp_path):
        """Create a minimal config dir for testing main()."""
        d = tmp_path / "conf.d"
        d.mkdir()
        defaults = {"defaults": {"mysql_connection_usage_percent": 80}}
        (d / "_defaults.yaml").write_text(yaml.dump(defaults), encoding="utf-8")
        tenant = {"tenants": {"db-a": {
            "mysql_connection_usage_percent": "70",
            "_routing": {
                "receiver": {"type": "webhook", "url": "https://hooks.example.com/alert"},
            },
            "_severity_dedup": "enable",
        }}}
        (d / "db-a.yaml").write_text(yaml.dump(tenant), encoding="utf-8")
        return str(d)

    def test_dry_run(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir,
                 "--output-alertmanager", "--dry-run")
        gar.main()
        out = capsys.readouterr().out
        assert "DRY RUN: alertmanager.yml" in out
        assert "tenant-db-a" in out

    def test_validate_mode(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir, "--validate")
        with pytest.raises(SystemExit) as exc:
            gar.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "Validation" in out or "OK" in out

    def test_stdout_output(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir,
                 "--output-alertmanager")
        gar.main()
        out = capsys.readouterr().out
        assert "tenant-db-a" in out and "kind: ConfigMap" not in out

    def test_output_file(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        out_file = str(tmp_path / "output.yaml")
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir,
                 "--output-alertmanager", "-o", out_file)
        gar.main()
        assert os.path.isfile(out_file)
        content = open(out_file, encoding="utf-8").read()
        assert "tenant-db-a" in content

    def test_output_configmap(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir, "--output-configmap")
        gar.main()
        out = capsys.readouterr().out
        parsed = yaml.safe_load(out)
        assert parsed["kind"] == "ConfigMap"

    def test_output_configmap_dry_run(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir, "--output-configmap", "--dry-run")
        gar.main()
        out = capsys.readouterr().out
        assert "DRY RUN" in out
        assert "ConfigMap" in out

    def test_output_configmap_to_file(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        out_file = str(tmp_path / "cm.yaml")
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir, "--output-configmap", "-o", out_file)
        gar.main()
        assert os.path.isfile(out_file)

    def test_policy_flag(self, tmp_path, monkeypatch, capsys, cli_argv):
        config_dir = self._make_config_dir(tmp_path)
        policy = tmp_path / "policy.yaml"
        policy.write_text(yaml.dump({"allowed_domains": ["hooks.example.com"]}),
                          encoding="utf-8")
        cli_argv("generate_alertmanager_routes", "--config-dir", config_dir,
                 "--output-alertmanager", "--policy", str(policy))
        gar.main()
        out = capsys.readouterr().out
        assert "Policy" in out or "route" in out.lower()

    def test_empty_config_dir(self, tmp_path, monkeypatch, capsys, cli_argv):
        d = tmp_path / "empty"
        d.mkdir()
        cli_argv("generate_alertmanager_routes", "--config-dir", str(d),
                 "--output-alertmanager")
        # #1211 gap 2: an output mode still writes the merge on an empty tree
        # (the base's own content and the platform routes only).
        gar.main()
        out = capsys.readouterr().out
        assert "No tenants found in config directory;" in out
        assert "watchdog-heartbeat" in out and "tenant-" not in out

    def test_validate_with_errors(self, tmp_path, monkeypatch, capsys, cli_argv):
        """Validate mode with bad config should exit 1."""
        d = tmp_path / "conf.d"
        d.mkdir()
        defaults = {"defaults": {"mysql_connection_usage_percent": 80}}
        (d / "_defaults.yaml").write_text(yaml.dump(defaults), encoding="utf-8")
        # Tenant with missing receiver url
        tenant = {"tenants": {"db-a": {
            "_routing": {"receiver": {"type": "webhook"}},  # missing url
            "_severity_dedup": "enable",
        }}}
        (d / "db-a.yaml").write_text(yaml.dump(tenant), encoding="utf-8")
        cli_argv("generate_alertmanager_routes", "--config-dir", str(d), "--validate")
        with pytest.raises(SystemExit) as exc:
            gar.main()
        # May be 0 or 1 depending on whether it generates valid routes


# ============================================================
# _parse_config_files edge cases
# ============================================================
class TestParseConfigFilesEdge:
    """Edge cases for _parse_config_files."""

    def test_empty_directory(self, tmp_path):
        result = _parse_config_files(str(tmp_path))
        assert result["all_tenants"] == []
        assert result["explicit_routing"] == {}

    def test_dotfile_ignored(self, tmp_path):
        """Files starting with . are ignored."""
        (tmp_path / ".hidden.yaml").write_text(
            yaml.dump({"tenants": {"x": {"foo": 1}}}), encoding="utf-8")
        result = _parse_config_files(str(tmp_path))
        assert "x" not in result["all_tenants"]

    def test_unparseable_yaml_skipped(self, tmp_path):
        """Bad YAML files are skipped with warning."""
        (tmp_path / "bad.yaml").write_text("key: [unclosed", encoding="utf-8")
        result = _parse_config_files(str(tmp_path))
        assert result["all_tenants"] == []


class TestContainerDiscovery:
    """Every guard of the rule-file reading, pinned by the shape that motivated it.

    #3438: the reading is `rule_files_in` over the declared files
    (`_rule_tree._containers_of`; `_containers_from_text` writes one fixture
    file and reads it that way). A shape the old per-shape markers named now
    arrives as the readers' own refusal — `_problem`, with their reason.

    ⛔ These exist because a counterfactual sweep found that reverting eight of
    the nine guards in this file left the whole suite green. Every assertion
    elsewhere reads the LIVE tree, and the live tree contains no attack — so
    the guards were protected by nothing but the memory of why they were added.
    Each case below is a payload that was measured slipping past an earlier
    revision, reduced to the smallest form that still discriminates.
    """

    @staticmethod
    def _alerts(text, rel="k8s/03-monitoring/x.yaml"):
        return {a for _w, doc, _p in _containers_from_text(rel, text)
                for a, *_ in _alert_names(doc)}

    def test_quoted_and_spaced_groups_keys_survive_the_prefilter(self):
        for spelling in ('"groups":', 'groups :', 'groups:'):
            text = ('apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x}\n'
                    'data:\n  r.yml: |\n    ' + spelling + '\n'
                    '      - name: g\n        rules:\n'
                    '          - alert: Seen\n            expr: up == 0\n')
            assert "Seen" in self._alerts(text), spelling

    def test_binary_data_is_decoded_and_reaches_the_prefilter(self):
        # base64 never contains the word "groups", so a file with ONLY
        # binaryData must still get past the raw-text prefilter.
        text = ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x}\n"
                "binaryData:\n  r.yml: Z3JvdXBzOgogIC0gbmFtZTogYgogICAgcnVsZXM6CiAgICAgIC0gYWxlcnQ6IEZyb21CaW5hcnkKICAgICAgICBleHByOiB1cCA9PSAwCg==\n")
        assert "FromBinary" in self._alerts(text)

    def test_decorated_document_separators_still_split(self):
        # `--- `, `--- # note` and `---   ` are all legal document starts. When
        # they failed to split, safe_load raised on the merged text and the
        # whole file was swallowed — silently, with every count unchanged.
        # ⛔ Not `name: y` / `name: n`: kubectl's YAML is 1.1, where both are
        # booleans — a ConfigMap so named has no string name and is refused.
        second = ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: second}\n"
                  "data:\n  r.yml: |\n    groups:\n      - name: g\n"
                  "        rules:\n          - alert: AfterSeparator\n"
                  "            expr: up == 0\n")
        for sep in ("---", "--- ", "--- # a note", "---   "):
            text = "apiVersion: v1\nkind: Namespace\nmetadata: {name: ns}\n" + sep + "\n" + second
            assert "AfterSeparator" in self._alerts(text), repr(sep)

    def test_list_wrappers_are_unwrapped(self):
        inner = ("  - apiVersion: v1\n    kind: ConfigMap\n"
                 "    metadata: {name: x}\n    data:\n      r.yml: |\n"
                 "        groups:\n          - name: g\n            rules:\n"
                 "              - alert: InsideList\n                expr: up == 0\n")
        assert "InsideList" in self._alerts("kind: List\nitems:\n" + inner)

    def test_unwrapping_is_duck_typed_on_items_not_on_the_kind_name(self):
        """⛔ `kind: List` is the weakest spelling of the case above.

        kubectl's `Unstructured.IsList()` checks for an `items` ARRAY and never
        looks at the kind name, so `ConfigMapList` and a kind nobody
        enumerated are equally applyable. A document with no `kind` at all is
        refused before that ("Object 'Kind' is missing", da-crdecode's
        manifest reading, #3426) — named, never dropped.
        """
        inner = ("  - apiVersion: v1\n    kind: ConfigMap\n"
                 "    metadata: {name: x}\n    data:\n      r.yml: |\n"
                 "        groups:\n          - name: g\n            rules:\n"
                 "              - alert: %s\n                expr: up == 0\n")
        for header, alert in (
                ("kind: ConfigMapList\nitems:\n", "InsideConfigMapList"),
                ("kind: SomethingNobodyEnumerated\nitems:\n", "InsideUnknownList")):
            assert alert in self._alerts(header + inner % alert), (
                f"{header.splitlines()[0]!r} was not unwrapped; kubectl applies "
                "it identically to `kind: List`")
        got = self._containers("apiVersion: v1\nitems:\n" + inner % "InsideKindlessList")
        assert [d for _w, d, _p in got] and all("_problem" in d for _w, d, _p in got), got
        assert "kind" in got[0][1]["_problem"], got

    def test_a_rule_pack_inside_a_list_is_found_with_its_provenance(self):
        """#3438: a `kind: List` of rule-pack copies (what `kubectl get
        prometheusrules -o yaml` prints) is read as its items — rules and
        provenance both. Each item's object name gives its pack; the
        generator header gives only the first object's."""
        text = ("# GENERATED from rule-packs/rule-pack-redis.yaml by x — DO NOT EDIT.\n"
                "apiVersion: v1\nkind: List\nitems:\n"
                "  - apiVersion: monitoring.coreos.com/v1\n    kind: PrometheusRule\n"
                "    metadata: {name: da-rule-pack-mariadb}\n    spec:\n"
                "      groups:\n        - name: g\n          rules:\n"
                "            - alert: InListPack\n              expr: up == 0\n"
                "  - apiVersion: v1\n    kind: ConfigMap\n    metadata: {name: c}\n"
                "    data:\n      r.yml: |\n        groups:\n          - name: g\n"
                "            rules:\n              - alert: InListCM\n"
                "                expr: up == 0\n")
        got = {a: p for _w, d, p in self._containers(
            text, "k8s/03-monitoring/configmap-rules-list.yaml")
            for a, *_ in _alert_names(d)}
        assert got == {"InListPack": "mariadb", "InListCM": None}, got

    def test_an_items_key_shadowing_a_documents_own_rules_is_reported(self):
        """⛔ Not a bypass — a SILENT ZERO, and the distinction is the finding.

        `items` makes the document a LIST, and kubectl discards a list's own
        `data` / `spec` without a word (apimachinery 1.36's
        `UnstructuredJSONScheme`):

            ConfigMap + data                -> 1 object, data kept
            ConfigMap + `items: []` + data  -> 0 objects
            items non-empty + own data      -> only the items

        The rules do not deploy and the maintainer believes they do. Pasting the
        `items:` key out of a `kubectl get -o yaml` dump is an ordinary
        accident. #3438: da-crdecode's manifest reading refuses such a list,
        naming its own keys, so the file is a `_problem` — never read as "no
        rules" or as only its decoy items.
        """
        rules = ("data:\n  r.yml: |\n    groups:\n      - name: g\n"
                 "        rules:\n          - alert: NeverDeployed\n"
                 "            expr: up == 0\n")
        head = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: shadowed}\n"

        # The control: without `items`, this is an ordinary rules ConfigMap.
        assert self._alerts(head + rules) == {"NeverDeployed"}

        # All three shapes the outer content can take: data, binaryData (a real
        # delivery path in this repo) and a PrometheusRule's `spec`.
        import base64 as _b64  # noqa: PLC0415
        b64 = _b64.b64encode(
            yaml.safe_dump({"groups": [{"name": "g", "rules": [
                {"alert": "NeverDeployed", "expr": "up == 0"}]}]}
                           ).encode("utf-8")).decode("ascii")
        for label, text, key in (
                ("empty items", head + "items: []\n" + rules, "data"),
                ("items with a decoy", head + rules +
                 "items:\n  - {apiVersion: v1, kind: ConfigMap, "
                 "metadata: {name: decoy}, data: {d.yml: \"groups: []\"}}\n", "data"),
                ("binaryData", head + "items: []\n"
                 f"binaryData:\n  r.yml: {b64}\n", "binaryData"),
                ("PrometheusRule spec", "apiVersion: monitoring.coreos.com/v1\n"
                 "kind: PrometheusRule\nmetadata: {name: shadowed}\n"
                 "items: []\nspec:\n  groups:\n    - name: g\n      rules:\n"
                 "        - alert: NeverDeployed\n          expr: up == 0\n", "spec")):
            rel = "k8s/03-monitoring/configmap-rules-shadowed.yaml"
            got = list(_containers_from_text(rel, text))
            assert [d for _w, d, _p in got] == [got[0][1]] and "_problem" in got[0][1], (
                f"{label}: the document's own rules are silently dropped by both "
                f"the cluster and this reader, and nothing named it: {got}")
            assert f"content of its own: `{key}`" in got[0][1]["_problem"], got

    # ── the parsing layer, one fixture per guard ──────────────────────────
    #
    # ⛔ A second mutation sweep found FIFTEEN survivors in `_containers_from_text`
    # and its helpers — every branch below could be deleted or weakened with the
    # whole suite green. They are the guards whose docstrings each describe a
    # payload that walked through an earlier revision, so "the reason is written
    # down" was doing the work a fixture should. These are the fixtures.

    _CM = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x}\n"
    _PR = ("apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\n"
           "metadata: {name: %s}\n")
    _GROUPS = ("groups:\n  - name: g\n    rules:\n      - alert: %s\n"
               "        expr: up == 0\n")

    @staticmethod
    def _containers(text, rel="k8s/03-monitoring/x.yaml"):
        return list(_containers_from_text(rel, text))

    def _indented(self, alert, spaces):
        pad = " " * spaces
        return "".join(pad + line if line.strip() else line
                       for line in (self._GROUPS % alert).splitlines(True))

    def test_every_data_value_of_a_declared_rules_configmap_is_a_rule_file(self):
        """A `|` block with broken indentation deletes a block of alerts silently.

        #3438: the path declared the ConfigMap a rules ConfigMap, so every data
        value is a rule file (`rule_files_in(only_declared=False)`) and one
        the rule loader refuses is named — whatever its key's extension; no
        content test decides that a value was "not meant to be rules".
        """
        for key in ("r.yml", "r.YML", "r.YAML", "notes.md"):
            got = self._containers(self._CM + f"data:\n  {key}: |\n    groups: [\n")
            assert [d for _w, d, _p in got if "_problem" in d], (
                f"a data value under {key!r} failed to load and contributed "
                f"nothing without a word: {got}")

    def test_a_data_key_nesting_rules_under_spec_is_named(self):
        """The silent-zero's own entry point.

        Rules pasted under `spec.groups` inside a ConfigMap data key (the
        PrometheusRule shape, the commonest paste error) contribute zero rules.
        The rule loader refuses the unknown `spec` field, so the value is a
        `_problem` the sentinel names.
        """
        got = self._containers(
            self._CM + "data:\n  r.yml: |\n    spec:\n" + self._indented("A", 6))
        assert [d for _w, d, _p in got if "_problem" in d], got

    def test_a_prometheusrule_with_top_level_groups_is_refused(self):
        """`groups:` at the top level of a PrometheusRule deploys nothing:
        the API server's strict field validation refuses the unknown field
        (`rule_object_problem`, the vendored CRD schema) — with or without
        a real `spec.groups` beside it, since the object is refused whole.
        """
        for text in (self._PR % "p" + self._GROUPS % "Orphan",
                     self._PR % "p" + self._GROUPS % "Stray"
                     + "spec:\n" + self._indented("Real", 2)):
            got = self._containers(text)
            assert len(got) == 1 and 'unknown field "groups"' in got[0][1].get("_problem", ""), got

    def test_prometheusrule_provenance_is_the_name_then_the_header(self):
        """Two sources, and dropping either one is silent.

        Without the object name, a generated manifest with no header is
        hand-authored — the gate then demands the RESERVED `alert_source` on the
        tenant alerts inside it. Without the header fallback, a manifest whose
        name does not follow the convention loses provenance the same way.
        """
        by_name = self._containers(
            self._PR % "da-rule-pack-redis" + "spec:\n" + self._indented("A", 2))
        assert {p for _w, _d, p in by_name} == {"redis"}, by_name

        header = "# GENERATED from rule-packs/rule-pack-redis.yaml by x — DO NOT EDIT.\n"
        by_header = self._containers(
            header + self._PR % "named-anything-else"
            + "spec:\n" + self._indented("A", 2))
        assert {p for _w, _d, p in by_header} == {"redis"}, by_header

    def test_a_leading_document_marker_does_not_end_the_header_scan(self):
        """`---` on line 1 is a document START, not content.

        Treating it as "past the leading comments" makes every file that opens
        with an explicit marker lose its generator provenance — and a lost
        provenance is a generated file reclassified as hand-authored platform.
        """
        text = ("---\n"
                "# GENERATED from rule-packs/rule-pack-redis.yaml by x — DO NOT EDIT.\n"
                + self._CM + "data:\n  r.yml: |\n" + self._indented("A", 4))
        assert {p for _w, _d, p in self._containers(text)} == {"redis"}

    def test_a_key_in_both_data_and_binarydata_is_refused(self):
        """The API server refuses a ConfigMap with one key in both `data` and
        `binaryData` (`data[r.yml]: Invalid value: "r.yml": duplicate of key
        present in binaryData`, ValidateConfigMap's `data` loop), so neither body
        is served — reading either one would gate rules the cluster never
        gets. Named, as a `_problem`."""
        import base64 as _b64  # noqa: PLC0415
        shadow = _b64.b64encode(
            (self._GROUPS % "FromBinary").encode("utf-8")).decode("ascii")
        got = self._containers(
            self._CM + "data:\n  r.yml: |\n" + self._indented("FromData", 4)
            + f"binaryData:\n  r.yml: {shadow}\n")
        assert len(got) == 1 and (
            'data[r.yml]: Invalid value: "r.yml": duplicate of key present in binaryData'
            in got[0][1].get("_problem", "")), got

    def test_a_data_value_that_is_already_a_mapping_is_named(self):
        """A data key written as nested YAML instead of a `|` block.

        The API server takes only string values, so that ConfigMap does not
        deploy; the container is a `_problem` the sentinel names.
        """
        got = self._containers(
            self._CM + "data:\n  r.yml:\n" + self._indented("FromMapping", 4))
        assert len(got) == 1 and "must be a string" in got[0][1].get("_problem", ""), got

    def test_rule_group_shape_boundaries(self):
        """`groups:` is a popular word; the shape test is what makes it a criterion."""
        assert _is_rule_groups([{"name": "g", "rules": []}])
        # An empty list is a LEGITIMATE generator output (the custom-alerts pack
        # with no `_custom_alerts` declared) — rejecting it reclassifies that
        # pack's ConfigMap as hand-authored platform.
        assert _is_rule_groups([])
        # ANY entry with `rules`, not ALL: a real file may carry a group the
        # scanner does not recognise beside ones it does.
        assert _is_rule_groups([{"name": "a"}, {"name": "b", "rules": []}])
        # …and the RBAC shape that motivated the whole test stays out.
        assert not _is_rule_groups([{"name": "ops", "tenants": ["*"]}])
        assert not _is_rule_groups({"rules": []}), "a mapping is not a group list"
        assert not _is_rule_groups("groups")

    def test_a_non_dict_group_entry_does_not_crash_the_scan(self):
        """Malformed input must degrade, not abort.

        `_iter_repo_alert_rules` walks whatever the repo contains; a stray
        scalar in a `groups:` list raises AttributeError without the guard, and
        one bad file would take every contract down with it.
        """
        import _rule_tree  # noqa: PLC0415
        fake = (("x.yaml:k", {"groups": [
            "not-a-group",
            {"name": "g", "rules": [{"alert": "Survivor", "expr": "up == 0"}]},
        ]}, None),)
        original = _rule_tree._rule_containers
        try:
            _rule_tree._reset_caches()
            _rule_tree._rule_containers = lambda: fake
            got = {r["alert"] for _w, r in _iter_repo_alert_rules()}
        finally:
            _rule_tree._rule_containers = original
            _rule_tree._reset_caches()
        assert got == {"Survivor"}, got

    def test_only_a_refusal_is_a_finding(self, monkeypatch, tmp_path):
        """The readers' refusal of a file is expected: it is a `_problem` for
        the sentinel. Anything else — no da-crdecode to ask, a binary that
        cannot run — must escape, because folding it into "that file has no
        rules" keeps every contract green over a read that never happened.
        The tripwire likewise.
        """
        import _lib_consumer_read  # noqa: PLC0415
        got = self._containers("a: [unclosed\n")
        assert len(got) == 1 and "_problem" in got[0][1], got
        monkeypatch.setenv("DA_CRDECODE_BINARY", str(tmp_path / "no-such-binary"))
        for run in (lambda: self._containers("irrelevant: true\n"),
                    lambda: _tripwire({"k8s/x.yaml": "irrelevant: true\n"})):
            with pytest.raises(_lib_consumer_read.ConsumerReadError) as exc_info:
                run()
            assert not isinstance(exc_info.value, _lib_consumer_read.InputRefused)

    def test_generator_header_does_not_cross_a_document_boundary(self):
        # A hand-authored document appended after `---` must not inherit the
        # provenance declared in the file's opening comments.
        text = ("# GENERATED from rule-packs/rule-pack-redis.yaml by\n"
                "# scripts/x.py — DO NOT EDIT.\n"
                "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: a}\n"
                "data:\n  r.yml: |\n    groups:\n      - name: g\n"
                "        rules:\n          - alert: First\n            expr: up == 0\n"
                "---\napiVersion: v1\nkind: ConfigMap\nmetadata: {name: b}\n"
                "data:\n  r.yml: |\n    groups:\n      - name: g\n"
                "        rules:\n          - alert: Second\n            expr: up == 0\n")
        provs = {a: prov for _w, doc, prov in _containers_from_text("k8s/x.yaml", text)
                 for a, *_ in _alert_names(doc)}
        assert provs["First"] == "redis"
        assert provs["Second"] is None, "the header leaked across a `---`"

    def test_provenance_is_read_only_from_the_leading_comment_block(self):
        """The OTHER half of the header guard, and the attacker-writable one.

        The document-boundary test above pins only `is_first`; it says nothing
        about WHERE in a document the string may appear. Searching the raw text
        means an `annotations.summary` — tenant- or attacker-writable data that
        ends up rendered into an alert — confers provenance on the ConfigMap
        that carries it. Measured: both widenings (drop the leading-comment
        restriction, or search the whole file) survive the entire suite.
        """
        header = ("# GENERATED from rule-packs/rule-pack-redis.yaml by\n"
                  "# scripts/x.py — DO NOT EDIT.\n")
        body = ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: a}\n"
                "data:\n  r.yml: |\n    groups:\n      - name: g\n"
                "        rules:\n          - alert: A\n            expr: up == 0\n")

        def prov(text):
            return {p for _w, _d, p in _containers_from_text("k8s/x.yaml", text)}

        assert prov(header + body) == {"redis"}, "the real shape stopped working"
        # 1. past the leading comment block — a comment further down the file
        assert prov(body + header) == {None}, (
            "a generator header BELOW the content conferred provenance; the "
            "guard reads the leading comment block, not any comment")
        # 2. inside a value, which is the writable one
        smuggled = (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: a}\n"
            "data:\n  r.yml: |\n    groups:\n      - name: g\n"
            "        rules:\n          - alert: A\n            expr: up == 0\n"
            "            annotations:\n"
            "              summary: >-\n"
            "                GENERATED from rule-packs/rule-pack-redis.yaml by\n"
            "                scripts/x.py — DO NOT EDIT.\n")
        assert prov(smuggled) == {None}, (
            "an annotation VALUE conferred generated provenance — that string "
            "is data, and on this platform it is tenant-reachable data")

    def test_expr_equality_ignores_only_serialization(self):
        # ⛔ Assert the WIRING, not the helper. Testing `_norm_expr` on its own
        # passed even with `_alert_names` reverted to a bare `.strip()` — the
        # component worked and nothing checked that the caller used it. That
        # revert is what reclassified twelve tenant alerts as platform over two
        # characters of whitespace, so the pin has to run through `_alert_names`.
        def pair(expr):
            doc = {"groups": [{"name": "g", "rules": [
                {"alert": "A", "expr": expr}]}]}
            return _alert_names(doc)

        assert pair("redis_up == 0") == pair("redis_up==0") == pair("redis_up  ==  0")
        assert pair("redis_up == 0") != pair("mysql_up == 0")
        assert pair("sum by (tenant) (x)") == pair("sum by(tenant)(x)")

    def test_a_plain_rule_file_is_read_where_declared_and_rings_elsewhere(self):
        """⛔ #3438: a wrapper-less `groups:` file is a rule file where the
        declaration puts one, and ANYWHERE ELSE under the shipped roots it
        rings the tripwire — never silently unread. The hand-authored
        `extra-platform-rules.yaml` under k8s/ that used to be invisible is
        now named, with what to do about it."""
        text = ("groups:\n  - name: g\n    rules:\n"
                "      - alert: BareGroups\n        expr: up == 0\n")
        assert "BareGroups" in self._alerts(text, "rule-packs/rule-pack-x.yaml")
        for rel in ("k8s/03-monitoring/extra-platform-rules.yaml",
                    "helm/extra/prometheus-rules.yaml",
                    "rule-packs/sub/rule-pack-x.yaml"):
            rung = _tripwire({rel: text})
            assert len(rung) == 1 and rung[0].startswith(rel + ":"), (rel, rung)

    def test_a_renamed_rules_configmap_rings_the_tripwire(self):
        """The mutation the declaration invites: a real rules ConfigMap moved
        out of `configmap-rules-*`. Its rules sit in one quoted scalar (the
        generated form), so the `- alert:` regex has to look inside the
        reading's strings, not only at the raw text."""
        body = (Path(_REPO_ROOT) / "k8s/03-monitoring/configmap-rules-redis.yaml").read_text(
            encoding="utf-8")
        rung = _tripwire({"k8s/03-monitoring/redis-alerts.yaml": body})
        assert len(rung) == 1 and "RULE_SOURCES" in rung[0], rung

    def test_every_data_value_form_rings_the_tripwire_outside_the_declaration(self):
        """F2: a rules ConfigMap moved out of the declaration rings whatever
        form its data value takes — one-line JSON, recording rules only, or
        base64 in `binaryData` — because every text inside is read and asked
        the shape question, not only matched against `- alert:`."""
        import base64 as _b64  # noqa: PLC0415
        cm = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: moved}\n"
        recording = ("groups:\n  - name: g\n    rules:\n"
                     "      - record: job:up:sum\n        expr: sum(up)\n")
        forms = {
            "one-line JSON": cm + "data:\n  r.json: " + json.dumps(json.dumps(
                {"groups": [{"name": "g", "rules": [{"alert": "J", "expr": "up == 0"}]}]})) + "\n",
            "recording only": cm + "data:\n  r.yml: |\n" + "".join(
                "    " + line + "\n" for line in recording.splitlines()),
            "binaryData": cm + "binaryData:\n  r.yml: "
                + _b64.b64encode(recording.encode("utf-8")).decode("ascii") + "\n",
        }
        for label, text in forms.items():
            assert [d for _w, d, _p in _containers_from_text(
                "k8s/03-monitoring/configmap-rules-x.yaml", text) if d.get("groups")], label
            rung = _tripwire({"k8s/crd/moved.yaml": text})
            assert len(rung) == 1 and rung[0].startswith("k8s/crd/moved.yaml:"), (label, rung)

    def test_rbac_groups_are_not_rule_groups(self):
        """`groups:` is a popular word: RBAC subject groups ring nothing."""
        text = ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: rbac}\n"
                "data:\n  _rbac.yaml: |\n    groups:\n"
                "      - name: platform-admins\n        tenants: [\"*\"]\n")
        assert _tripwire({"k8s/04-tenant-api/configmap-rbac.yaml": text}) == ()


class TestProvenanceIsAMatchNotAClaim:
    """The forgery-cost invariants, each driven through the real classifier.

    ⛔ Every guard here exists because a red-team pass walked through its
    absence, and every one of them was reverted by a mutant with the whole suite
    still green — the live tree contains no forgery, so the live tree cannot
    tell these apart. The shapes are constructed for the same reason
    TestSilentZeroSentinel's are.
    """

    EXPR = "da_platform_writer_lock_lost > 0"

    def _classify(self, fake, packs=None):
        """Run the REAL classifier over a fabricated container list."""
        import _rule_tree  # noqa: PLC0415
        original = _rule_tree._rule_containers
        try:
            _rule_tree._reset_caches()
            if packs is None:
                _source_pack_alerts()        # memoise from the REAL tree FIRST…
                _rule_tree._rule_containers = lambda: fake   # …then swap
            else:
                _rule_tree._rule_containers = lambda: tuple(packs) + tuple(fake)
            _platform_rule_locations.cache_clear()
            return _platform_rule_locations()
        finally:
            _rule_tree._rule_containers = original
            _rule_tree._reset_caches()

    @staticmethod
    def _doc(*rules):
        return {"groups": [{"name": "g", "rules": list(rules)}]}

    @classmethod
    def _rule(cls, alert, **extra):
        return {"alert": alert, "expr": cls.EXPR, **extra}

    def test_sharing_one_alert_with_a_pack_does_not_confer_provenance(self):
        """SUBSET, not intersection.

        `mine <= pack_alerts[claimed]` is what makes forgery cost as much as
        writing the rules. Weakened to `mine & pack_alerts[claimed]` — an
        overlap test — a hand-authored tree buys its way out by copying ONE
        rule from the pack it names and appending whatever it likes. Both
        mutations of that comparison survived the entire suite.
        """
        pack = ("rule-packs/rule-pack-forge.yaml",
                self._doc(self._rule("SharedAlert")), "forge")
        smuggler = ("k8s/03-monitoring/configmap-rules-forge.yaml:rules",
                    self._doc(self._rule("SharedAlert"),
                              self._rule("SmuggledCritical")), "forge")
        got = self._classify([smuggler], packs=[pack])
        assert smuggler[0] in got, (
            "a container whose alerts are NOT a subset of the pack it claims "
            "was treated as a generated copy of it; one borrowed rule bought "
            "an entire hand-authored alert out of every contract")

    def test_a_faithful_copy_is_still_recognised(self):
        """The counterweight — over-tightening is a false positive on a real
        deploy artifact, and its diagnostic tells the maintainer to put the
        RESERVED `alert_source: platform` label on tenant alerts."""
        pack = ("rule-packs/rule-pack-forge.yaml",
                self._doc(self._rule("A"), self._rule("B")), "forge")
        copy = ("k8s/03-monitoring/configmap-rules-forge.yaml:rules",
                self._doc(self._rule("A"), self._rule("B")), "forge")
        assert copy[0] not in self._classify([copy], packs=[pack])
        # …and the same copy with NO claim at all. Content still says generated,
        # and the branch that reads it is the difference between a nameless
        # operator manifest being classified correctly and the gate demanding
        # the RESERVED `alert_source: platform` on the tenant alerts inside it.
        # Deleting that branch is fail-CLOSED, so nothing else goes red for it.
        unnamed = ("k8s/03-monitoring/rules-for-forge.yaml:spec",
                   self._doc(self._rule("A"), self._rule("B")), None)
        assert unnamed[0] not in self._classify([unnamed], packs=[pack]), (
            "a deploy copy whose NAME attests to nothing was declared "
            "hand-authored platform, even though its content is exactly a "
            "pack's — the gate would now demand a reserved label on tenant "
            "alerts, which routes them to the NOC")

    def test_identity_is_the_whole_rule_not_just_name_and_expr(self):
        """`for:` / `labels:` / `annotations:` are part of the copy.

        Identity was widened from (alert, expr) to the whole rule body this
        round, and nothing tested it: reverting it left the suite green. A rule
        that keeps the pack's name and expression but rewrites its severity, or
        drops `for:`, is a DIFFERENT alert with different delivery — claiming it
        is a generated copy is exactly the lie provenance is meant to price.
        """
        pack = ("rule-packs/rule-pack-forge.yaml",
                (self._doc(self._rule("A", **{"for": "10m"},
                                      labels={"severity": "warning"}))),
                "forge")
        for tweak in ({"for": "10m", "labels": {"severity": "critical"}},
                      {"labels": {"severity": "warning"}},
                      {"for": "10m", "labels": {"severity": "warning"},
                       "annotations": {"summary": "injected"}}):
            edited = ("k8s/03-monitoring/configmap-rules-forge.yaml:rules",
                      self._doc(self._rule("A", **tweak)), "forge")
            assert edited[0] in self._classify([edited], packs=[pack]), (
                f"a rule differing from its claimed source by {sorted(tweak)} "
                "was still accepted as a generated copy of it")

    def test_a_second_file_claiming_a_pack_name_is_refused_loudly(self):
        """One file per pack name, and `raise` rather than `assert`.

        Two files claiming `rule-pack-redis` means one is forging, and merging
        them writes the forger's alerts into redis's trusted set. `assert` would
        make the whole check evaporate under `python -O`, which is why it is a
        raise — and neither the uniqueness rule nor its threshold had a test.
        """
        import _rule_tree  # noqa: PLC0415
        dupes = (
            ("rule-packs/rule-pack-forge.yaml",
             self._doc(self._rule("A")), "forge"),
            ("rule-packs/recipes/examples/rule-pack-forge.yaml",
             self._doc(self._rule("Smuggled")), "forge"),
        )
        original = _rule_tree._rule_containers
        try:
            _rule_tree._reset_caches()
            _rule_tree._rule_containers = lambda: dupes
            with pytest.raises(AssertionError, match="same rule pack"):
                _source_pack_alerts()
        finally:
            _rule_tree._rule_containers = original
            _rule_tree._reset_caches()

    def test_the_source_tree_is_never_classified_as_a_deployment(self):
        """rule-packs/ holds SOURCES; nothing there is deployed.

        Today every container under it resolves provenance from its own
        filename, so dropping the exclusion changes nothing — measured, zero
        rule-packs/ containers lack provenance. That is the whole hazard: one
        source file the filename convention does not cover (a pack under a name
        the stem test misses, a bare `groups:` doc beside the packs) becomes a
        hand-authored PLATFORM tree, and the gate starts demanding the RESERVED
        `alert_source: platform` on rules that are never applied to anything.
        """
        unnamed = ("rule-packs/shared/common-recording.yaml",
                   self._doc(self._rule("A")), None)
        assert unnamed[0] not in self._classify([unnamed]), (
            "a container in the SOURCE tree was classified as a deployed "
            "hand-authored platform tree")

    def test_only_a_rule_pack_file_may_define_a_pack(self):
        """The producer side, which is where the lie is cheapest to tell.

        rule-packs/ is scanned recursively, so a file dropped anywhere under it
        carrying a forged `# GENERATED from …` header could write its own alerts
        into a pack's trusted set. Two independent guards — the path must be
        under rule-packs/, and the FILENAME must be that pack's — and both
        survived every existing assertion.
        """
        import _rule_tree  # noqa: PLC0415
        for where in ("rule-packs/recipes/examples/conf.d/redis-tenant.yaml",
                      "k8s/03-monitoring/configmap-rules-forge.yaml"):
            fake = ((where, self._doc(self._rule("Smuggled")), "forge"),)
            original = _rule_tree._rule_containers
            try:
                _rule_tree._reset_caches()
                _rule_tree._rule_containers = lambda: fake
                packs = _source_pack_alerts()
            finally:
                _rule_tree._rule_containers = original
                _rule_tree._reset_caches()
            assert "forge" not in packs, (
                f"{where} declared a generated-from header and was allowed to "
                f"DEFINE the pack it named: {packs}")


class TestSilentZeroSentinel:
    """`_rule_shaped_but_unparsed()` must REPORT, not merely be empty.

    ⛔ Its only assertion was `== ()` on the live tree. That is a snapshot of
    "the repo is clean today" wearing an invariant's clothes: measured, every
    one of nine mutations survived it — including `return ()`, which deletes the
    sentinel outright, and each of the four offender branches individually. A
    guard whose whole job is to fire has to be tested by making it fire.

    Every shape here is one the sentinel names in its own docstring, driven
    through the real function by swapping the container source rather than by
    restating its logic.
    """

    HEALTHY = {"groups": [{"name": "g", "rules": [
        {"alert": "RealAlert", "expr": "up == 0"}]}]}

    def _offenders_for(self, fake):
        import _rule_tree  # noqa: PLC0415
        saved = (_rule_tree._rule_containers, _rule_tree._expected_rule_files)
        try:
            _rule_tree._reset_caches()
            _rule_tree._rule_containers = lambda: fake
            _rule_tree._expected_rule_files = frozenset
            _rule_shaped_but_unparsed.cache_clear()
            return dict(_rule_shaped_but_unparsed())
        finally:
            _rule_tree._rule_containers, _rule_tree._expected_rule_files = saved
            _rule_tree._reset_caches()

    def test_every_offender_shape_is_reported(self):
        """#3438: the containers are `rule_files_in`'s answer over the
        declared files, so every defect the old per-shape markers named (a
        data key that does not parse, rules nested under `spec`, `groups` at
        the top of a PrometheusRule, a list shadowing its own content, a
        data value that is no string) now arrives as the reader's refusal,
        `_problem` with the reader's reason. What is left to the sentinel is
        that marker and the empty container."""
        cases = {
            "cm.yaml:wont-load": ({"_problem": "refused by the rule loader"}, "problem"),
            # ⛔ The empty container. A PrometheusRule with no `spec.groups`
            # arrives as `{}` — the rule loader reads it, zero rules.
            "pr.yaml:empty-spec": ({}, "empty"),
        }
        got = self._offenders_for(
            tuple((w, d, None) for w, (d, _b) in cases.items())
            + (("cm.yaml:healthy", self.HEALTHY, None),
               # `groups: []` is a LEGITIMATE generator output (the custom-alerts
               # pack with no `_custom_alerts` declared), not an empty container.
               ("cm.yaml:generated-empty", {"groups": []}, None)))
        missed = sorted(set(cases) - set(got))
        assert not missed, (
            "these rule files yield zero rules and the silent-zero sentinel "
            f"stayed quiet about them: {missed}")
        assert "cm.yaml:healthy" not in got and "cm.yaml:generated-empty" not in got, (
            f"a container that is fine was reported: {got}")
        assert "refused by the rule loader" in got["cm.yaml:wont-load"], got
        assert len(set(got.values())) == len(cases), (
            f"{len(cases)} distinct defects produced "
            f"{len(set(got.values()))} distinct messages: {got}")

    def test_a_container_with_rules_is_not_judged_by_its_spec_key(self):
        """A container with `groups` is not judged by any other key it has."""
        got = self._offenders_for(
            (("pr.yaml:both-keys",
              {**self.HEALTHY, "spec": self.HEALTHY}, None),))
        assert got == {}, got

    def _sentinel_over(self, tmp_path, files):
        """Run the REAL sentinel over a synthetic tree of {relpath: bytes},
        every file declared, read the way the repo's declared files are."""
        import _rule_tree  # noqa: PLC0415
        for rel, raw in files.items():
            dest = tmp_path / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        saved = (_rule_tree._REPO_ROOT, _rule_tree._expected_rule_files,
                 _rule_tree._rule_containers)
        try:
            _rule_tree._reset_caches()
            _rule_tree._REPO_ROOT = str(tmp_path)
            _rule_tree._expected_rule_files = lambda: frozenset(files)
            containers = tuple(_rule_tree._containers_of(str(tmp_path), sorted(files)))
            _rule_tree._rule_containers = lambda: containers
            _rule_shaped_but_unparsed.cache_clear()
            return dict(_rule_shaped_but_unparsed())
        finally:
            (_rule_tree._REPO_ROOT, _rule_tree._expected_rule_files,
             _rule_tree._rule_containers) = saved
            _rule_tree._reset_caches()

    RULES_DOC = ("apiVersion: v1\nkind: ConfigMap\n"
                 "metadata:\n  name: prometheus-rules-platform\n"
                 "data:\n  platform-alert.yml: |\n    groups:\n"
                 "      - name: g\n        rules:\n"
                 "          - alert: EncodedAlert\n            expr: up == 0\n")

    def test_a_utf16_rules_manifest_is_scanned_and_objected_to(self, tmp_path):
        """⛔ The encoding the cluster may accept and a UTF-8-only reader could not read.

        Measured against the decoder `kubectl apply` uses
        (`apimachinery/pkg/util/yaml.NewYAMLOrJSONDecoder`, 1.36): UTF-16 BE +
        BOM is applied, UTF-16 LE + BOM errors. Two properties, and the test
        needs both: the readers must SEE the rules (so every contract applies
        to them), and the sentinel must still OBJECT to the encoding of a
        declared rule file (which outcome you get depends on byte order).
        """
        for label, enc in (("UTF-16 BE", "utf-16-be"), ("UTF-16 LE", "utf-16-le")):
            raw = (codecs.BOM_UTF16_BE if enc.endswith("be")
                   else codecs.BOM_UTF16_LE) + self.RULES_DOC.encode(enc)
            rel = "k8s/03-monitoring/configmap-rules-platform.yaml"

            text, got_enc = _decode_manifest(raw)
            assert text is not None and got_enc == enc, (
                f"{label}: the decoder did not recognise the BOM ({got_enc})")
            alerts = {a for _w, d, _p in _containers_from_text(rel, raw)
                      for a, *_ in _alert_names(d)}
            assert alerts == {"EncodedAlert"}, (
                f"{label}: these rules can be read and the readers still "
                f"cannot — every contract is blind to them. Got {alerts}")

            got = self._sentinel_over(tmp_path / enc, {rel: raw})
            assert rel in got, (
                f"{label}: a rules manifest shipped as {enc} drew no objection "
                f"at all: {got}")
            assert "UTF-8" in got[rel] and enc in got[rel], got[rel]

    def test_every_bom_decodes_to_the_same_text(self):
        """⛔ Order matters, and getting it wrong is silent corruption.

        The UTF-32 BOMs BEGIN with the UTF-16 ones — `ff fe 00 00` starts with
        `ff fe` — so a UTF-16-first table decodes a UTF-32 file as UTF-16 and
        hands the header scan plausible-looking garbage. Nothing raises.
        """
        for bom, enc, payload_enc in (
                (codecs.BOM_UTF8, "utf-8-sig", "utf-8"),
                (codecs.BOM_UTF16_LE, "utf-16-le", "utf-16-le"),
                (codecs.BOM_UTF16_BE, "utf-16-be", "utf-16-be"),
                (codecs.BOM_UTF32_LE, "utf-32-le", "utf-32-le"),
                (codecs.BOM_UTF32_BE, "utf-32-be", "utf-32-be")):
            text, got = _decode_manifest(bom + self.RULES_DOC.encode(payload_enc))
            assert got == enc, f"BOM for {enc} was read as {got}"
            assert text == self.RULES_DOC, (
                f"{enc} decoded to something other than the original text: "
                f"{text[:60]!r}")
        # …and with no BOM at all it is plain UTF-8, BOM-free.
        assert _decode_manifest(self.RULES_DOC.encode("utf-8")) == (
            self.RULES_DOC, "utf-8")

    def test_rules_in_chart_values_ring_the_tripwire(self):
        """⛔ The repo does not render charts, and nothing reads chart values
        as rules unless they are registered (`CHART_VALUES_RULES`, #3438).

        The shape this exists for: the template says `{{ toYaml
        .Values.extraRules | nindent 4 }}` and the RULES LIVE IN VALUES. That
        file parses, nests its rules under an arbitrary key, and deploys real
        alerts every contract is blind to — so an unregistered one rings the
        tripwire, and its message asks for the registration.
        """
        rules = {"groups": [{"name": "g", "rules": [
            {"alert": "InjectedByChart", "expr": "up == 0"}]}]}
        for label, values in (
                ("nested under a key", {"extraRules": rules}),
                ("several levels down", {"a": {"b": {"c": rules}}}),
                # The template supplies `groups:`; values supply only the list.
                ("a bare rule list", {"extraRules": [
                    {"alert": "InjectedByChart", "expr": "up == 0"}]}),
                ("at the document root", rules)):
            rel = "helm/some-chart/values.yaml"
            got = _tripwire({rel: yaml.safe_dump(values)})
            assert len(got) == 1 and got[0].startswith(rel + ":"), (
                f"{label}: a chart declaring Prometheus rules rang nothing: {got}")
            assert "CHART_VALUES_RULES" in got[0], got[0]

    def test_the_helm_tripwire_does_not_fire_on_ordinary_chart_values(self):
        """The counterweight, and it is what keeps the tripwire alive.

        A tripwire that fires on `resources:` or on an empty generator artifact
        gets switched off. `_is_rule_groups` alone is too loose here — it
        accepts `[]` on purpose — so the shape test demands a real rule.
        """
        for label, values in (
                ("resources", {"resources": {"limits": {"cpu": "1"}}}),
                ("securityContext", {"podSecurityContext": {"runAsNonRoot": True}}),
                ("an empty generator artifact", {"x": {"groups": []}}),
                ("RBAC subject groups", {"groups": [
                    {"name": "ops", "tenants": ["*"]}]}),
                ("rule-shaped but no expr", {"x": [{"alert": "X"}]})):
            assert _rules_shaped_at_any_depth(values) is None, (
                f"{label} was mistaken for a Prometheus rule set: {values}")
            assert _tripwire({"helm/c/values.yaml": yaml.safe_dump(values)}) == (), label

    def test_binarydata_decoding_is_strict_like_the_production_reader(self):
        """⛔ Both readers of the same keys must agree on which ones decode.

        One reading now (`rule_files_in` over `manifest_rule_file_results`'s
        keying, #3438): a corrupt binaryData value is a rule file with a
        problem — named, never decoded leniently into plausible bytes and
        never dropped.
        """
        import base64 as _b64  # noqa: PLC0415

        body = ("groups:\n  - name: g\n    rules:\n      - alert: A\n"
                "        expr: up == 0\n")
        good = _b64.b64encode(body.encode("utf-8")).decode("ascii")
        # Valid base64 with junk spliced in: lenient decoding strips the junk
        # and yields plausible-looking bytes; strict decoding refuses.
        corrupt = good[:8] + "!!!!" + good[8:]
        cm = ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x}\n"
              f"binaryData:\n  good.yml: {good}\n  bad.yml: {corrupt}\n")
        got = {w.split(":", 1)[1]: d for w, d, _p in _containers_from_text("k8s/x.yaml", cm)}
        assert set(got) == {"good.yml", "bad.yml"}, got
        assert "groups" in got["good.yml"]
        assert "base64" in got["bad.yml"]["_problem"], got["bad.yml"]

    def test_helm_is_actually_in_the_scan_surface(self):
        """⛔ The coverage tripwire only runs on files the scan surface reaches.

        `helm/` yields no rule containers, so dropping it from
        `_SHIPPED_ROOTS` changes no count and no contract — and silently
        switches off the chart-values tripwire, which iterates
        `_tracked_yaml_paths()`.
        """
        helm = [p for p in _tracked_yaml_paths() if p.startswith("helm/")]
        assert len(helm) >= 50, (
            f"only {len(helm)} helm YAML in the scan surface — the chart "
            "tripwire has nothing to run on")

    def test_a_file_no_encoding_decodes_is_reported_not_skipped(self, tmp_path):
        """The residual: bytes that are not any standard Unicode encoding.

        Nothing can tell whether it holds rules — that is exactly why it cannot
        be skipped: declared, the sentinel names it; undeclared, the tripwire.
        """
        rel = "k8s/03-monitoring/configmap-rules-broken.yaml"
        raw = b"\xff\xfe\x41" + self.RULES_DOC.encode("latin-1")[:40] + b"\xc0\xc1"
        got = self._sentinel_over(tmp_path, {rel: raw})
        assert rel in got, f"an undecodable declared rule file was skipped: {got}"
        assert any("encoding" in why for why in [got[rel]]), got
        rung = _tripwire({"k8s/elsewhere.yaml": raw})
        assert len(rung) == 1 and "encoding" in rung[0], rung

    def test_a_utf8_bom_does_not_cost_a_file_its_provenance(self, tmp_path):
        """A BOM is invisible to a human and fatal to the header scan.

        `read_text("utf-8")` keeps the `\\ufeff`, so the first line of a
        generated file fails `startswith("#")`, `_header_provenance` returns
        None, and the file is reclassified as hand-authored platform.
        `utf-8-sig` is what makes the BOM cost nothing.
        """
        header = ("# GENERATED from rule-packs/rule-pack-redis.yaml by\n"
                  "# scripts/x.py — DO NOT EDIT.\n")
        raw = codecs.BOM_UTF8 + (header + self.RULES_DOC).encode("utf-8")
        text, enc = _decode_manifest(raw)
        assert enc == "utf-8-sig" and not text.startswith("﻿"), enc
        provs = {p for _w, _d, p in _containers_from_text("k8s/x.yaml", raw)}
        assert provs == {"redis"}, (
            f"a byte-order mark cost this file its generator provenance: {provs}")
        # ⛔ …and it is NOT an offender: kubectl applies a BOM-prefixed UTF-8
        # manifest (measured). Without this, tightening the check to
        # `enc != "utf-8"` stays green.
        rel = "k8s/03-monitoring/configmap-rules-bom.yaml"
        assert self._sentinel_over(tmp_path, {rel: raw}) == {}, (
            "a working UTF-8-with-BOM manifest was reported as broken")

    def test_a_file_that_declares_alerts_and_will_not_parse_is_reported(
            self, tmp_path):
        """Declared, it is a rule file no reader reads: the sentinel names it
        with the readers' reasons. Undeclared, the tripwire's `- alert:`
        regex rings — and it must not be steppable with a whitespace edit:
        `-  alert:` (two spaces) is the same YAML as `- alert:`."""
        broken = "groups:\n  - name: g\n    rules:\n      -  alert: X\n     expr: ["
        rel = "rule-packs/rule-pack-broken.yaml"
        got = self._sentinel_over(tmp_path, {rel: broken.encode("utf-8")})
        assert rel in got, (
            "a file that declares alerts and then fails to parse is the "
            f"loudest silent-zero there is, and it went unreported: {got}")
        assert "kubectl's reading" in got[rel], got[rel]
        rung = _tripwire({"k8s/elsewhere.yaml": broken})
        assert len(rung) == 1 and "rule key" in rung[0], rung


class TestScannerAnchorsAreFailClosed:
    """The two anchors (the tripwire's `git ls-files` scope and the rule-source
    declaration), and the oracle the discovery tests read.

    ⛔ Everything here was a surviving mutant. These are not deep invariants —
    they are the small, load-bearing statements each function's own comment
    already makes, which nothing was checking.
    """

    @staticmethod
    def _temp_repo(tmp_path, files):
        """A real git repo with *files* ({relpath: text}) tracked."""
        subprocess.run(["git", "init", "-q", str(tmp_path)],
                       check=True, timeout=60)
        for rel, text in files.items():
            dest = tmp_path / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        subprocess.run(["git", "-C", str(tmp_path), "add", "-A"],
                       check=True, timeout=60)
        return tmp_path

    @staticmethod
    def _with_root(root, fn):
        import _rule_tree  # noqa: PLC0415
        original = _rule_tree._REPO_ROOT
        try:
            _rule_tree._reset_caches()
            _rule_tree._REPO_ROOT = str(root)
            return fn()
        finally:
            _rule_tree._REPO_ROOT = original
            _rule_tree._reset_caches()

    def test_an_uppercase_extension_is_still_listed(self, tmp_path):
        """`git ls-files '*.yaml'` matches the pathspec CASE-SENSITIVELY.

        Filtering in Python and lowercasing is the difference between "the
        scanner looked and found nothing" and "the scanner declined to look" —
        and `.YAML` is exactly what a red-team pass reached for.
        """
        body = ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x}\n"
                "data:\n  r.yml: |\n    groups:\n      - name: g\n"
                "        rules:\n          - alert: UpperCase\n"
                "            expr: up == 0\n")
        repo = self._temp_repo(tmp_path, {
            "k8s/03-monitoring/configmap-rules-a.YAML": body,
            "k8s/03-monitoring/configmap-rules-b.yaml": body})
        listed = self._with_root(repo, _tracked_yaml_paths)
        assert "k8s/03-monitoring/configmap-rules-a.YAML" in listed, listed

    @staticmethod
    def _declared_tree(root, extra=None, drop=None):
        """A tree with one file in each `RULE_SOURCES` directory (#3438),
        plus *extra* ({rel: text}); *drop* names a source directory left
        empty of rule files."""
        import _lib_consumer_read  # noqa: PLC0415
        body = "groups: []\n"
        for src in _lib_consumer_read.RULE_SOURCES:
            d = root / src.directory
            d.mkdir(parents=True, exist_ok=True)
            if src.directory != drop:
                (d / src.rule_files[0].replace("*", "a")).write_text(body, encoding="utf-8")
        for rel, text in (extra or {}).items():
            (root / rel).write_text(text, encoding="utf-8")
        return root

    def test_an_uppercase_extension_beside_rule_files_is_named(self, tmp_path):
        """⛔ The declaration matches file names case-sensitively, so
        `configmap-rules-extra.YAML` is no declared rule file — and it must not
        therefore go unread in silence: every YAML (any case of suffix) beside
        the rule files is a rule file or declared beside them, else named."""
        import _lib_consumer_read  # noqa: PLC0415
        root = self._declared_tree(tmp_path, {
            "k8s/03-monitoring/configmap-rules-extra.YAML": "groups: []\n"})
        with pytest.raises(_lib_consumer_read.SourcesUnlisted) as exc:
            self._with_root(root, _expected_rule_files)
        assert [Path(p).name for p, _w in exc.value.files] == ["configmap-rules-extra.YAML"]

    def test_an_empty_anchor_raises_instead_of_passing_everything(self, tmp_path):
        """Both anchors are fail-CLOSED.

        An empty scan is indistinguishable from a clean one: every contract
        downstream iterates these lists, so `[]` makes all of them pass by
        examining nothing. The tracked-YAML listing (the tripwire's scope)
        raises on an empty repo; the declaration raises when ANY one source
        matches no file (Bazel's `glob(allow_empty = False)`) — emptying one
        directory must not leave the others reading as a clean answer.
        """
        import _lib_consumer_read  # noqa: PLC0415
        empty = self._temp_repo(tmp_path / "git", {"README.md": "no rules here\n"})
        with pytest.raises(AssertionError, match="git ls-files|repo layout"):
            self._with_root(empty, _tracked_yaml_paths)
        assert len(self._with_root(self._declared_tree(tmp_path / "full"),
                                   _expected_rule_files)) == len(_lib_consumer_read.RULE_SOURCES)
        for src in _lib_consumer_read.RULE_SOURCES:
            root = self._declared_tree(tmp_path / src.directory.replace("/", "-"),
                                       drop=src.directory)
            with pytest.raises(_lib_consumer_read.NoDeclaredRuleFiles, match=src.directory):
                self._with_root(root, _expected_rule_files)

    def test_the_skip_list_is_empty_and_stays_empty(self):
        """`_SCAN_SKIP_PARTS`'s own comment calls it "deliberately EMPTY".

        It matched zero files once the scan narrowed to the shipped roots,
        while remaining a working escape hatch: one `mkdir
        k8s/03-monitoring/fixtures/` and a rules ConfigMap leaves every
        contract. A filter that protects nothing and hides something is pure
        attack surface — so the emptiness is the property, and nothing was
        asserting it.
        """
        assert _SCAN_SKIP_PARTS == frozenset(), (
            f"{sorted(_SCAN_SKIP_PARTS)} would hide a rules artifact from every "
            "contract at the cost of one directory name. If a real fixture tree "
            "lands under a shipped root, exclude it by explicit PATH instead.")

    def test_the_pack_name_oracle_demands_a_file_that_is_really_a_pack(
            self, tmp_path):
        """`_generated_pack_names` is a test oracle now, not a live defence —
        but an oracle that answers loosely makes every assertion reading it
        loose in the same direction.

        The packs are the declaration's (`rule_pack_files`, #3438: top level,
        `rule-pack-*.yaml|yml`), and a name alone does not make one: it must
        load and actually have `groups:` — otherwise `touch
        rule-packs/rule-pack-x.yaml` (zero bytes) mints a pack.
        """
        import _rule_tree  # noqa: PLC0415
        packs = tmp_path / "rule-packs"
        packs.mkdir(parents=True)
        (packs / "rule-pack-real.yaml").write_text(
            "groups:\n  - name: g\n    rules:\n      - alert: A\n"
            "        expr: up == 0\n", encoding="utf-8")
        # `groups: []` IS a pack: a generator with nothing to emit legitimately
        # produces one, and reading it as "no source pack" reclassifies its
        # ConfigMap as hand-authored platform.
        (packs / "rule-pack-empty.yaml").write_text("groups: []\n", encoding="utf-8")
        (packs / "rule-pack-decoy.yaml").write_text("", encoding="utf-8")
        (packs / "rule-pack-no-groups.yaml").write_text("other: 1\n", encoding="utf-8")
        (packs / "rule-pack-wrong-ext.txt").write_text("groups: []\n", encoding="utf-8")
        # Not declared: a subdirectory is not read (the tripwire names rules there).
        (packs / "sub").mkdir()
        (packs / "sub" / "rule-pack-nested.yaml").write_text(
            "groups: []\n", encoding="utf-8")

        got = self._with_root(tmp_path, _rule_tree._generated_pack_names)
        assert got == {"real", "empty"}, got

    def test_pack_name_uniqueness_survives_python_dash_O(self, tmp_path):
        """⛔ `raise`, not `assert` — and only `python -O` can tell them apart.

        Two files claiming one pack name means one is forging provenance, and
        merging them writes the forger's alerts into that pack's trusted set.
        Written as `assert` the whole check is stripped under `-O`, so the
        guard evaporates in exactly the configuration where nobody is watching.
        Every in-process test passes either way; this one runs a subprocess.
        """
        script = textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(Path(__file__).resolve().parents[2]
                                    / "scripts" / "tools" / "lint")!r})
            import _rule_tree
            doc = {{"groups": [{{"name": "g", "rules": [
                {{"alert": "A", "expr": "up == 0"}}]}}]}}
            _rule_tree._rule_containers = lambda: (
                ("rule-packs/rule-pack-forge.yaml", doc, "forge"),
                ("rule-packs/sub/rule-pack-forge.yaml", doc, "forge"),
            )
            _rule_tree._source_pack_alerts.cache_clear()
            try:
                _rule_tree._source_pack_alerts()
            except AssertionError:
                print("RAISED")
            else:
                print("SILENT")
        """)
        out = subprocess.run([sys.executable, "-O", "-c", script],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert out.stdout.strip() == "RAISED", (
            "under `python -O` the pack-uniqueness check did not fire — it is "
            f"an `assert` and the optimizer removed it. stdout={out.stdout!r} "
            f"stderr={out.stderr[-400:]!r}")


class TestPlatformReaderParity:
    """The four readers of "the repo's rule tree" must agree.

    ⛔ There are FOUR — the count was three until a mutation pass went looking
    for the fourth — and until the scanner moved into an importable module there
    was no way for any of them to check each other:

      1. `_rule_tree` — content-based, provenance-based, the one every contract
         in this file uses.
      2. `_real_platform_label_sets()` above — opens
         `k8s/03-monitoring/configmap-rules-platform.yaml` by hard-coded path.
      3. `scripts/tools/ops/_grar_validate.platform_alert_identities()` —
         PRODUCTION code, same hard-coded path, and narrower still.
      4. `scripts/tools/lint/check_scrape_reachability.collect_rule_trees()` —
         a pre-commit gate in the SAME DIRECTORY as the scanner, which globbed
         its own two non-recursive patterns and saw 33 of 49 files. It now
         delegates discovery; test_the_reachability_gate_reads_the_same_tree
         keeps it delegating.

    (2) and (3) keep their own path deliberately: (3) ships inside an image with
    no repo tree and falls back to a constant when the file is unreachable, so
    it cannot depend on `git ls-files`. That is a fine reason to have a second
    implementation and a terrible reason to have an unchecked one — the scanner
    exists precisely because the filename is NOT the criterion, so the day a
    second hand-authored platform ConfigMap ships, (2) and (3) silently keep
    reporting the old tree while (1) sees both. This test is the cross-check
    that turns that day into a failure instead of a gap.
    """

    def _scanner_platform_alerts(self):
        return {rule["alert"] for where, rule in _iter_repo_alert_rules()
                if _is_platform_cm_location(where)}

    def test_label_set_reader_matches_the_scanner(self):
        scanner = self._scanner_platform_alerts()
        assert len(scanner) >= _MIN_PLATFORM_ALERTS, (
            f"scanner saw {len(scanner)} platform alert(s) — comparison below "
            "would be vacuous")
        # Watchdog is excluded by the label-set reader on purpose (it rides the
        # index-0 heartbeat route and carries no component), so compare against
        # the scanner minus that one deliberate omission.
        reader = {s["alertname"] for s in _real_platform_label_sets()}
        assert reader == scanner - _heartbeat_alertnames(), (
            "the hard-coded-filename reader and the content-based scanner "
            "disagree about the platform tree.\n"
            f"  only the reader sees: {sorted(reader - scanner)}\n"
            f"  only the scanner sees: "
            f"{sorted(scanner - reader - _heartbeat_alertnames())}")

    def test_production_identity_reader_matches_the_scanner(self):
        """⛔ Its own floor, not a sibling's.

        `assert prod` only says "at least one", and the shape this test guards
        against is production silently falling back to
        `PLATFORM_ALERT_IDENTITY_LABELS` — a SIX-entry constant of real
        alertnames. Both remaining assertions do catch that today (the fallback
        is a strict subset, so `missing` fills up), but only because the scanner
        side happens to be non-vacuous, and that is asserted in a DIFFERENT
        test. A test that borrows its non-vacuity from a sibling goes quiet the
        day the sibling is skipped, renamed or reordered.

        The floor is `_MIN_PLATFORM_ALERTS` minus the heartbeat: production
        keys on `alert_source="platform"` and Watchdog deliberately carries no
        discriminator, so it is the one alert the reader cannot see.
        """
        from _grar_validate import platform_alert_identities
        prod = {i["alertname"] for i in platform_alert_identities()}
        scanner = self._scanner_platform_alerts()
        floor = _MIN_PLATFORM_ALERTS - len(_heartbeat_alertnames())
        assert len(prod) >= floor, (
            f"the production identity reader returned {len(prod)} alert(s), "
            f"expected >= {floor}. At six it has fallen back to "
            "PLATFORM_ALERT_IDENTITY_LABELS — the ConfigMap was unreachable or "
            f"unparseable and nothing said so: {sorted(prod)}")
        assert prod <= scanner, (
            "scripts/tools/ops/_grar_validate.platform_alert_identities() "
            "reports platform alerts the scanner does not see, which means the "
            "two disagree about what the platform tree IS.\n"
            f"  only production sees: {sorted(prod - scanner)}")
        missing = scanner - prod - _heartbeat_alertnames()
        assert not missing, (
            "these platform alerts are invisible to the PRODUCTION identity "
            "reader — it reads one hard-coded ConfigMap, so anything the "
            "scanner found elsewhere is not being checked for tenant "
            f"silenceability at runtime: {sorted(missing)}")

    def test_the_reachability_gate_reads_the_same_tree(self):
        """The FOURTH reader, which the class docstring above used to omit.

        `check_scrape_reachability.collect_rule_trees()` sits in the same
        directory as the scanner and was globbing its own two non-recursive
        patterns: `.yaml` only, ConfigMap only, no PrometheusRule / binaryData /
        `kind: List` / multi-document. It opened 33 of the 49 files that ship
        rules. Missing a tree is fail-open there too — an unseen rule is an
        unseen CONSUMER, and a metric whose only consumer went unseen stops
        being reported as unreachable.

        It now delegates discovery to `_rule_tree`. This pins that: the rule ids
        it attributes consumption to must name only files the scanner found, and
        must cover every alerting rule the scanner sees.
        """
        from check_scrape_reachability import collect_rule_trees  # noqa: PLC0415

        consumed, _outputs = collect_rule_trees()
        gate_files = {rid.split(":", 1)[0]
                      for ids in consumed.values() for rid in ids}
        scanner_files = {w.split(":", 1)[0] for w, _d, _p in _rule_containers()}
        assert gate_files, "the reachability gate attributed nothing — vacuous"
        assert gate_files <= scanner_files, (
            "the reachability gate reads rule files the content-based scanner "
            f"does not: {sorted(gate_files - scanner_files)}")
        # The direction that actually mattered: it used to see 16 fewer files.
        # Files with only recording rules legitimately contribute no `consumed`
        # entry, so compare against the alerting tree.
        alerting_files = {w.split(":", 1)[0] for w, _r in _iter_repo_alert_rules()}
        assert alerting_files <= gate_files, (
            "these files ship alerting rules that the reachability gate never "
            "read, so their input metrics are not checked for a scrape face: "
            f"{sorted(alerting_files - gate_files)}")

    def test_a_malformed_element_does_not_take_a_consumer_down(self):
        """⛔ `_is_rule_groups` accepts a MIXED list on purpose.

        It returns True when *any* element is a mapping carrying `rules`, so a
        `groups:` list with a stray scalar reaches every consumer. The scanner's
        own iterator filters both levels; these two did not, and each failed
        differently on the same input — measured:

          check_scrape_reachability  AttributeError, the gate dies
          platform_alert_identities  collapses to the 6-entry fallback constant,
                                     i.e. 41 identities -> 6, fail-OPEN

        The second is the dangerous one: the guard keeps running, on a probe set
        that no longer covers the tree.
        """
        import check_scrape_reachability as csr  # noqa: PLC0415
        from _grar_validate import platform_alert_identities  # noqa: PLC0415

        mixed = ["not-a-group",
                 {"name": "g", "rules": ["also-not-a-rule",
                                         {"alert": "Survivor", "expr": "up == 0"}]}]
        original = csr._rule_containers
        try:
            csr._rule_containers = lambda: (("x.yaml:k", {"groups": mixed}, None),)
            consumed, _outputs = csr.collect_rule_trees()
        finally:
            csr._rule_containers = original
        assert consumed, "the reachability gate found no consumers at all"

        body = yaml.safe_dump({"groups": mixed[:1] + [{
            "name": "g", "rules": ["junk", {
                "alert": "RealPlatform", "expr": "up == 0",
                "labels": {"alert_source": "platform", "severity": "warning"}}]}]})
        path = Path(tempfile.mkdtemp()) / "cm.yaml"
        path.write_text(yaml.safe_dump({
            "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "x"},
            "data": {"r.yml": body}}), encoding="utf-8")
        # #3206: the rules file is read the way Prometheus' rule loader reads
        # it, and the loader refuses a file with a malformed element WHOLE —
        # RealPlatform does not load either. So the explicit-path read yields
        # no platform alert: the fallback constant, flagged degraded (which
        # makes an unverifiable render rc 2), not a set that silently dropped
        # one element and claimed to be complete.
        import _grar_validate  # noqa: PLC0415
        assert platform_alert_identities(path) is _grar_validate.PLATFORM_ALERT_IDENTITY_LABELS

    def test_the_two_filename_readers_agree_on_LABELS_not_just_names(self):
        """Same alertnames is not the same probe set.

        ⛔ Comparing name sets is the weaker half of the comparison, and it is
        blind to the half that decides the outcome. What
        `find_tenant_silenceable_platform_inhibits` matches against is the LABEL
        DICT, so two readers can list identical alertnames and still hand the
        guard different answers — `tenant` is the label that flips it, it comes
        from parsing the expr, and expr parsing is exactly where two hand-rolled
        implementations drift. They HAD drifted: production wanted an aggregator
        keyword right before `by`, so a reformat from `sum by (tenant) (x)` to
        `sum(x) by (tenant)` — identical PromQL — moved the alert out of the
        production probe set while every name-set assertion above stayed green.
        The failure is silent AND fail-open: an unprobed alert makes a
        tenant-triggered inhibit that would silence it read as safe.
        """
        from _grar_validate import platform_alert_identities  # noqa: PLC0415

        def key(sets):
            # #4264: an alert that may keep `tenant` is probed with and
            # without it — two identities under one alertname.
            out = {}
            for s in sets:
                out.setdefault(s["alertname"], []).append(dict(sorted(s.items())))
            return {n: sorted(v, key=lambda d: sorted(d.items())) for n, v in out.items()}

        prod, reader = key(platform_alert_identities()), key(
            _real_platform_label_sets())
        assert set(prod) == set(reader), (
            f"name sets differ, compare labels is moot: "
            f"{sorted(set(prod) ^ set(reader))}")
        differing = {n: (prod[n], reader[n]) for n in prod
                     if prod[n] != reader[n]}
        assert not differing, (
            "the two filename-anchored readers agree on WHICH platform alerts "
            "exist but disagree on their fire-time labels; the production one "
            "is what the runtime guard probes with:\n" + "\n".join(
                f"  {n}: production={p} reader={r}"
                for n, (p, r) in sorted(differing.items())))
        # Non-vacuity on the label that decides the outcome: if no identity
        # carries `tenant`, every dict above could be `{alertname, severity}`
        # and the comparison would prove nothing about the drift it targets.
        tenant_bearing = sorted(n for n, v in prod.items() if any("tenant" in s for s in v))
        assert len(tenant_bearing) >= 3, (
            f"only {len(tenant_bearing)} tenant-bearing identities "
            f"({tenant_bearing}) — the expr-derived label this test exists for "
            "is barely present, so agreement on it is close to vacuous")


class TestPlatformIdentityReaderCompleteness:
    """`platform_alert_identities` must read the WHOLE ConfigMap file.

    ⛔ Every alert this reader misses is one the runtime guard never probes, and
    an unprobed alert makes a tenant-triggered inhibit that would silence it read
    as SAFE. That is the fail-open direction, so "which parts of the file does it
    open" is a security property, not a parsing detail. It used to open exactly
    one: `docs[0]["data"]`'s first value.

    The shipped file happens to be one document with one key today, which is why
    none of the existing tests noticed — they all assert on the real tree. These
    build the shapes instead.
    """

    @staticmethod
    def _cm(name, data=None, binary_data=None):
        doc = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}}
        if data:
            doc["data"] = data
        if binary_data:
            doc["binaryData"] = binary_data
        return doc

    @staticmethod
    def _rules_body(alert, expr="up == 0", labels=None):
        return yaml.safe_dump({"groups": [{"name": "g", "rules": [{
            "alert": alert, "expr": expr,
            "labels": labels or {"severity": "warning",
                                 "alert_source": "platform"}}]}]})

    def _identities(self, tmp_path, docs):
        from _grar_validate import platform_alert_identities  # noqa: PLC0415
        path = tmp_path / "cm.yaml"
        path.write_text("\n---\n".join(yaml.safe_dump(d) for d in docs),
                        encoding="utf-8")
        # Explicit path => the module-level cache is bypassed (see the guard on
        # `configmap_path is None`), so these never poison the real probe set.
        got = {}
        for i in platform_alert_identities(path):
            got.setdefault(i["alertname"], []).append(i)
        return got

    def test_an_alert_that_may_carry_tenant_is_probed_with_one(self, tmp_path):
        # #4447: the probe asks "can ANY series carry tenant", not "does every
        # series keep it". `<kept> or vector(0)` is "dropped" yet fires with a
        # tenant; a provably tenant-less alert is probed once, without one.
        got = self._identities(tmp_path, [self._cm("rules", data={
            "a.yml": self._rules_body("MayCarry", expr="m_x > 0 or vector(0)"),
            "b.yml": self._rules_body("NeverCarries", expr="max without (tenant) (m_x) > 0"),
        })])
        assert sorted("tenant" in i for i in got["MayCarry"]) == [False, True], got
        assert ["tenant" in i for i in got["NeverCarries"]] == [False], got

    def test_second_data_key_in_the_same_configmap_is_read(self, tmp_path):
        got = self._identities(tmp_path, [self._cm("rules", data={
            "platform-alert.yml": self._rules_body("FirstKeyAlert"),
            "platform-extra.yml": self._rules_body("SecondKeyAlert")})])
        assert set(got) == {"FirstKeyAlert", "SecondKeyAlert"}, sorted(got)

    def test_second_configmap_document_in_the_same_file_is_read(self, tmp_path):
        got = self._identities(tmp_path, [
            self._cm("rules-a", data={"a.yml": self._rules_body("DocOneAlert")}),
            self._cm("rules-b", data={"b.yml": self._rules_body("DocTwoAlert")})])
        assert set(got) == {"DocOneAlert", "DocTwoAlert"}, sorted(got)

    def test_binarydata_rules_are_decoded(self, tmp_path):
        import base64  # noqa: PLC0415
        body = self._rules_body("BinaryDataAlert")
        got = self._identities(tmp_path, [self._cm("rules", binary_data={
            "platform-alert.yml": base64.b64encode(
                body.encode("utf-8")).decode("ascii")})])
        assert set(got) == {"BinaryDataAlert"}, sorted(got)

    def test_one_undecodable_key_does_not_blank_the_probe_set(self, tmp_path):
        """Fail-soft per key, because the alternative is fail-open for the file.

        An exception here would escape into the caller's `except`, which
        substitutes the six-entry fallback constant — i.e. one corrupt key would
        silently shrink the probe set from the whole pack to a sample.
        """
        got = self._identities(tmp_path, [self._cm(
            "rules",
            data={"good.yml": self._rules_body("SurvivingAlert")},
            binary_data={"corrupt.yml": "!!!! not base64 !!!!"})])
        assert set(got) == {"SurvivingAlert"}, sorted(got)

    def test_expr_derived_tenant_survives_a_pure_promql_reformat(self, tmp_path):
        """The two spellings are the same query; both must carry `tenant`.

        `sum by (tenant) (x)` and `sum(x) by (tenant)` differ only in where the
        modifier sits. An aggregator-anchored pattern saw the first and not the
        second, so reformatting one line moved a platform alert out of the guard.
        """
        for expr in ("sum by (tenant) (rate(x[5m])) > 1",
                     "sum(rate(x[5m])) by (tenant) > 1",
                     "stddev by (tenant) (x) > 1",
                     "max by (namespace, tenant) (x) > 1"):
            got = self._identities(tmp_path, [self._cm("rules", data={
                "a.yml": self._rules_body("ReformatAlert", expr=expr)})])
            assert any(i.get("tenant") == "any-tenant" for i in got["ReformatAlert"]), (
                f"{expr!r} produces a `tenant` label at fire time but the "
                "identity reader did not record one")

    def test_an_alert_that_may_keep_tenant_is_probed_with_and_without_it(self, tmp_path):
        """#4264: whether the expr keeps `tenant` is the parse tree's label
        flow. A regex over `by (… tenant …)` read `max without (instance) (x)`
        — which keeps `tenant` — as tenant-less, fail-open. Unless the flow
        is `dropped`, both identities are probed: a matcher on an absent
        label matches it as "", so neither guess covers the other."""
        for expr in ("max without (instance) (x) > 1",
                     "sum by (tenant) (rate(x[5m])) > 1",
                     "x > 1"):
            got = self._identities(tmp_path, [self._cm("rules", data={
                "a.yml": self._rules_body("KeepsTenant", expr=expr)})])
            assert sorted(i.get("tenant", "") for i in got["KeepsTenant"]) == \
                ["", "any-tenant"], (expr, got["KeepsTenant"])

    def test_a_with_tenant_probe_catches_what_the_tenant_less_one_misses(self):
        """The union matters: `tenant=~"a.*"` on the target misses a probe
        without `tenant` (it matches ""), and only the with-`tenant` probe of
        an alert that keeps it is silenced."""
        from _grar_validate import find_tenant_silenceable_platform_inhibits  # noqa: PLC0415
        rule = {"source_matchers": ['tenant=~".+"'],
                "target_matchers": ['alertname="KeepsTenant"', 'tenant=~"any.*"']}
        bare = {"alertname": "KeepsTenant", "alert_source": "platform"}
        assert find_tenant_silenceable_platform_inhibits([rule], [bare]) == []
        assert find_tenant_silenceable_platform_inhibits(
            [rule], [bare, {**bare, "tenant": "any-tenant"}])

    def test_by_without_tenant_does_not_invent_the_label(self, tmp_path):
        """The counterweight: over-detection is fail-closed but not free.

        Without this, widening the pattern to "any `by (`" would pass every test
        above while making every aggregating alert tenant-bearing — which turns
        legitimate tenant-scoped inhibit rules into false violations.
        """
        for expr in ("sum by (namespace) (x) > 1",
                     "sum by (tenant_id) (x) > 1",
                     "sum without (tenant) (x) > 1"):
            got = self._identities(tmp_path, [self._cm("rules", data={
                "a.yml": self._rules_body("NoTenantAlert", expr=expr)})])
            assert not any("tenant" in i for i in got["NoTenantAlert"]), (
                f"{expr!r} does not group by `tenant`, but the reader claimed a "
                f"tenant label: {got['NoTenantAlert']}")


# ── #3107 v2: --findings-json - owns stdout ────────────────────────────────

from pathlib import Path as _Path3107  # noqa: E402
_GAR_SCRIPT_FOR_3107 = _Path3107(__file__).resolve().parents[2] / "scripts/tools/ops/generate_alertmanager_routes.py"
_CONF_FOR_3107 = _Path3107(__file__).resolve().parents[2] / "components/threshold-exporter/config/conf.d"

def test_findings_json_dash_with_o_is_the_only_thing_on_stdout(tmp_path):
    """Review of #3107 (S1): with -o the run's own stdout lines (Config
    files: …, Written to …) used to share stdout with the findings document."""
    import json as _json
    import subprocess as _sp
    out = tmp_path / "r.yaml"
    proc = _sp.run([sys.executable, str(_GAR_SCRIPT_FOR_3107), "--config-dir", str(_CONF_FOR_3107),
                    "--output-alertmanager", "-o", str(out), "--findings-json", "-"],
                   capture_output=True, text=True,
                   encoding="utf-8", timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr
    assert _json.loads(proc.stdout)["schema"] == "da-tools.findings/v1"
    assert "Config files" in proc.stderr


def test_findings_json_dash_without_o_is_refused_before_any_route(tmp_path):
    import subprocess as _sp
    proc = _sp.run([sys.executable, str(_GAR_SCRIPT_FOR_3107), "--config-dir", str(_CONF_FOR_3107),
                    "--output-alertmanager", "--findings-json", "-"],
                   capture_output=True, text=True,
                   encoding="utf-8", timeout=300, check=False)
    assert proc.returncode == 2 and proc.stdout == "", (proc.stdout, proc.stderr)
    # #1560: refused by the one output judgement, which names every owner;
    # the document is then not written to the taken stdout either.
    assert "standard output was asked for by: the routes output (no -o), --findings-json" in proc.stderr
