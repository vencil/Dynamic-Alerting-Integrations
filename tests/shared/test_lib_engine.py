"""_lib_engine: an engine run counts only when its output proves it ran (#3611).

Stand-in engines on PATH (shell scripts) drive the real subprocess path. The
outputs they print are the shapes the pinned engines were measured to print
(kube-linter v0.7.4, hadolint v2.12.0, pint 0.86.0, 2026-11-06):

* kube-linter, clean object: rc 0, ``{"Checks":[...],"Reports":null,"Summary":{...}}``
* kube-linter, empty file / dir: rc 0, empty stdout, ``Warning: no valid objects found.``
* kube-linter, missing path or config: rc 1, empty stdout, ``Error: ...``
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest


import _lib_engine as E  # noqa: E402

_KL_CLEAN = '{"Checks":[],"Reports":null,"Summary":{"ChecksStatus":"Passed"}}'
_KL_FINDING = ('{"Checks":[],"Reports":[{"Check":"host-pid"}],'
               '"Summary":{"ChecksStatus":"Failed"}}')


def _stand_in(tmp_path: Path, name: str, rc: int, stdout: str = "",
              stderr: str = "", sleep: int = 0) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / name
    exe.write_text(
        "#!/bin/sh\n"
        + (f"/bin/sleep {sleep}\n" if sleep else "")
        + f"printf '%s' '{stdout}'\nprintf '%s' '{stderr}' >&2\nexit {rc}\n",
        encoding="utf-8")
    exe.chmod(0o755)
    return bin_dir


#: The argv each proof requires (it reads the output those flags ask for).
_ARGS = {"kube-linter": ["lint", "--format", "json", "x"],
         "hadolint": ["--disable-ignore-pragma", "--no-fail", "--format", "json", "x", "-"]}


def _run(monkeypatch, bin_dir, engine, sub, *, timeout=30):
    monkeypatch.setenv("PATH", str(bin_dir))
    loc = E.locate(engine)
    assert isinstance(loc, E.Located), loc
    return E.run(loc, sub, _ARGS.get(engine, ["x"]), timeout=timeout)


# ── kube-linter: the #3611 fake success ─────────────────────────────────────

@pytest.mark.parametrize("rc, stderr", [
    (0, "Warning: no valid objects found."),     # linted nothing
    (1, 'Error: loading from path "x": no such file'),  # could not load input
], ids=["no-objects-rc0", "unloadable-rc1"])
def test_kube_linter_without_a_report_is_no_verdict(tmp_path, monkeypatch, rc, stderr):
    """Both used to be read as a clean scan ([] reports, rc 0)."""
    r = _run(monkeypatch, _stand_in(tmp_path, "kube-linter", rc, "", stderr),
             "kube-linter", "lint")
    assert isinstance(r, E.NoVerdict), r
    assert "did not run" in r.reason and stderr in r.detail


def test_kube_linter_clean_report_is_ran_with_no_findings(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "kube-linter", 0, _KL_CLEAN),
             "kube-linter", "lint")
    assert isinstance(r, E.Ran) and r.data == []


def test_kube_linter_findings_are_ran(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "kube-linter", 1, _KL_FINDING),
             "kube-linter", "lint")
    assert isinstance(r, E.Ran) and r.data == [{"Check": "host-pid"}]


@pytest.mark.parametrize("rc, stdout", [
    (0, "not json"), (0, "{}"), (0, '{"Reports":[]}'), (2, _KL_CLEAN),
    (0, '{"Reports":{},"Summary":{}}'),
], ids=["not-json", "object-without-keys", "no-summary", "rc2", "reports-not-list"])
def test_kube_linter_output_that_is_not_a_report_is_no_verdict(tmp_path, monkeypatch, rc, stdout):
    r = _run(monkeypatch, _stand_in(tmp_path, "kube-linter", rc, stdout),
             "kube-linter", "lint")
    assert isinstance(r, E.NoVerdict), r


# ── helm template ───────────────────────────────────────────────────────────

def test_helm_empty_render_is_no_verdict(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "helm", 0, "  \n"), "helm", "template")
    assert isinstance(r, E.NoVerdict) and "rendered nothing" in r.reason


def test_helm_render_failure_names_its_first_line(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "helm", 1, "", "Error: parse error\nmore"),
             "helm", "template")
    assert isinstance(r, E.NoVerdict) and "Error: parse error" in r.reason


def test_helm_render_is_ran(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "helm", 0, "kind: ConfigMap"), "helm", "template")
    assert isinstance(r, E.Ran) and r.data == "kind: ConfigMap"


# ── pint ────────────────────────────────────────────────────────────────────

def test_pint_without_entries_is_no_verdict(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "pint", 0, "", "level=ERROR msg=parse"),
             "pint", "lint")
    assert isinstance(r, E.NoVerdict) and "entries=" in r.reason


def test_pint_that_linted_no_entry_is_no_verdict(tmp_path, monkeypatch):
    """An include that matches nothing: pint 0.86.0 logs entries=0, rc 0."""
    r = _run(monkeypatch, _stand_in(tmp_path, "pint", 0, "", "entries=0"), "pint", "lint")
    assert isinstance(r, E.NoVerdict) and "entries=0" in r.reason


def test_a_proof_whose_flag_was_dropped_is_a_programming_error(tmp_path, monkeypatch):
    """hadolint without --no-fail exits 1 on a finding: read through the
    --no-fail proof that is a no-run, so the caller's slip must not pass."""
    monkeypatch.setenv("PATH", str(_stand_in(tmp_path, "hadolint", 0, "[]")))
    with pytest.raises(ValueError, match="--no-fail"):
        E.run(E.locate("hadolint"), "lint", ["--format", "json", "x"], timeout=30)


# ── hadolint: ran, and ran with the caller's levels (#3643) ─────────────────

_HL_ARGS = ("hadolint", "--disable-ignore-pragma", "--no-fail", "--format", "json", "x", "-")
_HL_EXPECT = {"canary": {"DL3007": ["error"], "DL3026": ["error"]}}


def _hl(*findings):
    """hadolint's JSON for (file, code, level) triples (shape measured on v2.12.0)."""
    return json.dumps([{"file": f, "line": 1, "column": 1, "code": c, "level": lv,
                        "message": "m"} for f, c, lv in findings])


_HL_CANARY = (("-", "DL3007", "error"), ("-", "DL3026", "error"))


def test_hadolint_canary_at_the_registered_levels_is_ran_without_it():
    """The canary's findings prove the run and are not findings of the caller's
    files; an unregistered code on stdin (DL3059) is not read either way."""
    proof = E.PROOFS[("hadolint", "lint")]
    out = _hl(("x", "DL3018", "warning"), *_HL_CANARY, ("-", "DL3059", "info"))
    assert proof(_cp(0, out, args=_HL_ARGS), _HL_EXPECT) == [
        {"file": "x", "line": 1, "column": 1, "code": "DL3018", "level": "warning",
         "message": "m"}]
    assert proof(_cp(0, _hl(*_HL_CANARY), args=_HL_ARGS), _HL_EXPECT) == []


@pytest.mark.parametrize("stdin_findings", [
    (),                                                        # stdin never arrived / all ignored
    (("-", "DL3007", "warning"), ("-", "DL3026", "error")),    # default level: flags not applied
    (("-", "DL3026", "error"),),                               # one rule ignored
    (("-", "DL3007", "error"),),                               # no trusted registry applied
    (*_HL_CANARY, ("-", "DL3026", "error")),                   # a trusted registry not applied
    (("x", "DL3007", "error"), ("x", "DL3026", "error")),      # right findings, wrong file
], ids=["no-canary", "default-level", "rule-missing", "dl3026-missing", "dl3026-twice",
        "not-on-stdin"])
def test_hadolint_canary_that_came_back_otherwise_is_no_proof(stdin_findings):
    """#3643: a well-formed array at exit 0 is what hadolint prints when it
    dropped the config, so the array alone proves nothing about the levels."""
    proof = E.PROOFS[("hadolint", "lint")]
    out = _hl(("x", "DL3018", "warning"), *stdin_findings)
    with pytest.raises(E.NoProof, match="canary"):
        proof(_cp(0, out, args=_HL_ARGS), _HL_EXPECT)


@pytest.mark.parametrize("drop", ["--disable-ignore-pragma", "-"])
def test_hadolint_without_the_canary_s_argv_is_a_programming_error(drop):
    args = tuple(a for a in _HL_ARGS if a != drop)
    with pytest.raises(ValueError, match="proof needs"):
        E.PROOFS[("hadolint", "lint")](_cp(0, _hl(*_HL_CANARY), args=args), _HL_EXPECT)


@pytest.mark.parametrize("expect", [{}, {"canary": {}}])
def test_hadolint_without_a_canary_expectation_is_a_programming_error(expect):
    """A caller that sends no expectation would get the pre-#3643 proof back."""
    with pytest.raises(ValueError, match="canary"):
        E.PROOFS[("hadolint", "lint")](_cp(0, "[]", args=_HL_ARGS), expect)


def test_pint_entries_and_rc_are_returned(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "pint", 1, "", "entries=400"), "pint", "lint")
    assert isinstance(r, E.Ran) and r.data == (400, 1)


# ── the run itself ──────────────────────────────────────────────────────────

def test_a_timeout_is_no_verdict(tmp_path, monkeypatch):
    r = _run(monkeypatch, _stand_in(tmp_path, "helm", 0, "kind: x", sleep=5),
             "helm", "template", timeout=1)
    assert isinstance(r, E.NoVerdict) and "did not finish" in r.reason


def test_a_binary_that_cannot_start_is_no_verdict(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "helm"
    exe.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
    exe.chmod(0o755)
    r = _run(monkeypatch, bin_dir, "helm", "template")
    assert isinstance(r, E.NoVerdict) and "cannot run helm" in r.reason


def test_docker_without_a_daemon_is_no_verdict(tmp_path, monkeypatch):
    """docker on PATH is not proof the fallback runs (#3607)."""
    bin_dir = _stand_in(tmp_path, "docker", 125, "",
                        "Cannot connect to the Docker daemon")
    monkeypatch.setenv("PATH", str(bin_dir))
    loc = E.locate("kube-linter", docker_image="img@sha256:x")
    assert (loc.mode, loc.image) == ("docker", "img@sha256:x")
    r = E.run(loc, "lint", _ARGS["kube-linter"], timeout=30)
    assert isinstance(r, E.NoVerdict) and "(docker)" in r.reason
    assert "Docker daemon" in r.detail


def test_absent_engine_is_no_verdict_naming_both_ways_out(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    nv = E.locate("pint", docker_image="img")
    assert isinstance(nv, E.NoVerdict)
    assert "install the pint binary" in nv.reason and "Docker" in nv.reason
    assert "Docker" not in E.locate("pint").reason   # no fallback, none offered


def test_docker_argv_shape():
    loc = E.Located("pint", "docker", image="img")
    assert E.argv(loc, ["lint", "a"], docker_run=["-v", "r:/w"], entrypoint="pint") == [
        "docker", "run", "--rm", "-v", "r:/w", "--entrypoint", "pint", "img", "lint", "a"]
    assert E.argv(E.Located("pint", "binary", path="/b/pint"), ["lint"],
                  entrypoint="pint") == ["/b/pint", "lint"]


def test_an_unregistered_subcommand_is_a_programming_error():
    """No proof registered is not a silent pass."""
    with pytest.raises(KeyError):
        E.run(E.Located("helm", "binary", path="/bin/true"), "package", [], timeout=5)


def test_proofs_name_registered_engines_only():
    assert {engine for engine, _ in E.PROOFS} <= set(E.ENGINES)


# ── node / mmdc proofs (#3611 PR 2) ─────────────────────────────────────────

def _cp(rc, out="", err="", args=("x",)):
    return subprocess.CompletedProcess(list(args), rc, out, err)


def test_esbuild_parse_needs_one_result_per_input():
    proof = E.PROOFS[("node", "esbuild-parse")]
    two = '[{"path":"a","ok":true},{"path":"b","ok":false}]'
    assert len(proof(_cp(0, two), {"paths": ["b", "a"]})) == 2
    doubled = '[{"path":"a","ok":true},{"path":"a","ok":true}]'
    for rc, out, paths in [(0, two, ["a", "b", "c"]), (1, two, ["a", "b"]),
                           (0, "[]", ["a"]), (0, '[{"path":"a"}]', ["a"]),
                           (0, "nope", ["a"]), (0, doubled, ["a", "b"])]:
        with pytest.raises(E.NoProof):
            proof(_cp(rc, out), {"paths": paths})


def test_visible_text_needs_one_result_per_input_with_well_formed_nodes():
    """#4369: check_codename_leak's portal driver; #4465: and what it reports
    for the runtime data files (fetches, definitions, modules, computed,
    bindings, exports, uses)."""
    import json as _json
    proof = E.PROOFS[("node", "visible-text")]

    def res(path="a", **over):
        r = {"path": path, "nodes": [], "fetches": [], "definitions": [], "modules": [],
             "computed": [], "bindings": [], "exports": [], "uses": []}
        r.update(over)
        return {k: v for k, v in r.items() if v is not _DROP}

    def out(*results):
        return _json.dumps(list(results))

    two = out(res(nodes=[{"start": 1, "end": 2, "text": "x"}]),
              res("b", fetches=[{"line": 3, "name": "d.json", "text": "f()"},
                                {"line": 4, "name": None, "text": "f(x)"}],
                  definitions=[{"line": 1}],
                  modules=[{"kind": "import", "spec": "./x.js"}, {"kind": "reexport", "spec": None}],
                  computed=[{"line": 2, "text": "a[k]()"}],
                  bindings=[{"local": "ns", "spec": "./x.js", "imported": "*"},
                            {"local": "d", "spec": None, "imported": "default"}],
                  exports=[{"spec": None, "imported": "ns", "exported": "ns"},
                           {"spec": "./x.js", "imported": "*all", "exported": None}],
                  uses=[{"line": 5, "local": "ns", "member": None, "text": "f(ns)"},
                        {"line": 6, "local": "ns", "member": "a", "text": "ns.a"}]))
    assert len(proof(_cp(0, two), {"paths": ["b", "a"]})) == 2
    gated = out(res(nodes=[{"start": 3, "end": 3, "text": "x", "gate": [1, 3]}]))
    assert proof(_cp(0, gated), {"paths": ["a"]})[0]["nodes"][0]["gate"] == [1, 3]
    bad = [
        out(res(nodes=[{"start": "1", "end": 2, "text": "x"}])),
        out(res(nodes=_DROP)),
        out(res(nodes=[{"start": 3, "end": 3, "text": "x", "gate": [1]}])),
        out(res(fetches=_DROP)),
        out(res(fetches=[{"line": 1, "text": "f()"}])),
        out(res(fetches=[{"line": 1, "name": 2, "text": "f()"}])),
        out(res(definitions=_DROP)),
        out(res(definitions=[{"line": "1"}])),
        out(res(modules=_DROP)),
        out(res(modules=[{"kind": "require", "spec": "x"}])),
        out(res(modules=[{"kind": "import"}])),
        out(res(computed=_DROP)),
        out(res(computed=[{"line": 1}])),
        out(res(modules=[{"kind": "dynamic", "spec": 1}])),
        out(res(bindings=_DROP)),
        out(res(bindings=[{"local": "ns", "spec": "./x.js"}])),
        out(res(exports=_DROP)),
        out(res(exports=[{"spec": None, "imported": "ns"}])),
        out(res(uses=_DROP)),
        out(res(uses=[{"line": 1, "local": "ns", "text": "f(ns)"}])),
        "[]", "nope",
    ]
    for o in bad:
        with pytest.raises(E.NoProof):
            proof(_cp(0, o), {"paths": ["a"]})
    for rc, o, paths in [(0, two, ["a", "b", "c"]), (3, two, ["a", "b"]),
                         (0, out(res(), res()), ["a", "b"])]:
        with pytest.raises(E.NoProof):
            proof(_cp(rc, o), {"paths": paths})


_DROP = object()


def test_bundle_inputs_needs_a_non_empty_list_of_paths():
    """#4402: build.mjs --inputs, read by _lib_portal_bundle. An empty list is
    an unknown scope, not an empty one."""
    proof = E.PROOFS[("node", "bundle-inputs")]
    assert proof(_cp(0, '["/p/a.jsx","lucide-virtual:x"]'), {}) == ["/p/a.jsx", "lucide-virtual:x"]
    for rc, out in [(0, "[]"), (1, '["/p/a.jsx"]'), (0, '[""]'), (0, '[1]'),
                    (0, '{"a": 1}'), (0, ""), (0, "nope")]:
        with pytest.raises(E.NoProof):
            proof(_cp(rc, out), {})


def test_published_registry_needs_a_file_and_published_tools():
    """#4850: check_codename_leak's registry driver. A registry with no tool
    is one the build refuses, so it is a driver that read nothing."""
    proof = E.PROOFS[("node", "published-registry")]
    ok = '{"file": "/r/t.yaml", "published": {"tools": [{"key": "k"}], "roles": []}}'
    assert proof(_cp(0, ok), {})["published"]["tools"] == [{"key": "k"}]
    for rc, out in [(1, ok), (0, '{"file": "", "published": {"tools": [{}]}}'),
                    (0, '{"file": "/r", "published": {"tools": []}}'),
                    (0, '{"file": "/r", "published": []}'), (0, '{"published": {"tools": [{}]}}'),
                    (0, ""), (0, "[]")]:
        with pytest.raises(E.NoProof):
            proof(_cp(rc, out), {})


def test_cli_playground_needs_a_non_empty_catalog():
    proof = E.PROOFS[("node", "cli-playground")]
    row = '[{"key":"k","kind":"bare","cmd":"da-tools x"}]'
    assert proof(_cp(0, row), {}) == [{"key": "k", "kind": "bare", "cmd": "da-tools x"}]
    for rc, out in [(0, "[]"), (3, row), (0, '[{"key":"k"}]')]:
        with pytest.raises(E.NoProof):
            proof(_cp(rc, out), {})


def test_mmdc_render_exit_1_is_undecided_not_a_verdict(tmp_path):
    """Exit 1 comes back as False for the caller's canary to decide — it is
    neither a NoVerdict nor a pass."""
    proof = E.PROOFS[("mmdc", "render")]
    png = tmp_path / "o.png"
    assert proof(_cp(1), {"output": str(png)}) is False
    with pytest.raises(E.NoProof, match="no image"):
        proof(_cp(0), {"output": str(png)})
    png.write_bytes(b"PNG")
    assert proof(_cp(0), {"output": str(png)}) is True
    with pytest.raises(E.NoProof):
        proof(_cp(2), {"output": str(png)})


# ── promtool proofs (#3611 PR 5) ────────────────────────────────────────────

_JUNIT_ARGS = ("promtool", "test", "rules", "--junit", "r.xml", "t.yaml")
_CASES = {"fires", "quiet"}


def _case(name, body=""):
    return f'<testcase name="{name}">{body}</testcase>'


def _report(*cases, errors=0):
    fails = sum("<failure" in c for c in cases)
    return (f'<testsuites><testsuite name="t.yaml" tests="{len(cases)}" failures="{fails}" '
            f'errors="{errors}">{"".join(cases)}</testsuite></testsuites>')


def _junit(tmp_path, text, cases=_CASES):
    path = tmp_path / "r.xml"
    path.write_text(text, encoding="utf-8")
    return {"junit": str(path), "cases": cases}


_FAIL = "<failure>x</failure>"


def test_test_rules_returns_each_group_s_pass_fail_from_the_report(tmp_path):
    """Shapes measured on promtool 3.15.1: one testcase per group, named after
    it; a failed group carries a <failure>; rc 1 when any group failed."""
    proof = E.PROOFS[("promtool", "test-rules")]
    one_fails = _junit(tmp_path, _report(_case("fires"), _case("quiet", _FAIL)))
    assert proof(_cp(1, "  FAILED:", args=_JUNIT_ARGS), one_fails) == {"fires": True, "quiet": False}
    none_fail = _junit(tmp_path, _report(_case("fires"), _case("quiet")))
    assert proof(_cp(0, args=_JUNIT_ARGS), none_fail) == {"fires": True, "quiet": True}


def test_a_failure_is_returned_as_failed_whatever_caused_it(tmp_path):
    """⛔ The proof does not read a <failure> as "the assertion did not hold":
    promtool writes an unparseable series the same way. It only reports it."""
    proof = E.PROOFS[("promtool", "test-rules")]
    parse_error = '<failure>2:10: parse error: unexpected identifier "Truex5"</failure>'
    both = _junit(tmp_path, _report(_case("fires", parse_error), _case("quiet", parse_error)))
    assert proof(_cp(1, args=_JUNIT_ARGS), both) == {"fires": False, "quiet": False}


@pytest.mark.parametrize("rc, report", [
    (1, _report('<testcase name="unknown"><error>yaml: line 1</error></testcase>', errors=1)),
    (1, None),
    (1, "not xml"),
    (0, _report(_case("fires"))),                                         # a group missing
    (1, _report(_case("fires"), _case("quiet", _FAIL), _case("other"))),  # an extra group
    (1, _report(_case("fires"), _case("fires", _FAIL))),                  # a name twice
    (0, _report(_case("fires"), _case("quiet", _FAIL))),                  # rc 0 with a failure
    (1, _report(_case("fires"), _case("quiet"))),                         # rc 1, all passed
    (0, _report(_case("fires"), _case("quiet", "<skipped/>"))),
    (1, _report(_case("fires"), "<testcase><failure>x</failure></testcase>")),  # a nameless case
    (137, _report(_case("fires"), _case("quiet", _FAIL))),               # killed after writing
    (0, "<testsuites>" + _report(_case("fires"), _case("quiet"))[12:-13] * 2 + "</testsuites>"),
], ids=["error", "no-report", "not-xml", "missing-group", "extra-group", "duplicate-group",
        "rc0-failure", "rc1-all-passed", "skipped", "nameless-case", "killed-rc137", "two-suites"])
def test_test_rules_without_the_report_of_this_run_is_no_proof(tmp_path, rc, report):
    proof = E.PROOFS[("promtool", "test-rules")]
    expect = ({"junit": str(tmp_path / "absent.xml"), "cases": _CASES} if report is None
              else _junit(tmp_path, report))
    with pytest.raises(E.NoProof):
        proof(_cp(rc, "  FAILED:\n got:[", args=_JUNIT_ARGS), expect)


def test_an_error_in_the_report_is_no_proof_whatever_the_exit_status(tmp_path):
    """The <error> itself decides — not only the rc it usually comes with — and
    its text is the reason shown (the test file promtool could not run)."""
    proof = E.PROOFS[("promtool", "test-rules")]
    report = _junit(tmp_path, _report('<testcase name="unknown"><error>yaml: line 1</error></testcase>',
                                      errors=1))
    for rc in (0, 1):
        with pytest.raises(E.NoProof, match="could not run the test: yaml: line 1"):
            proof(_cp(rc, args=_JUNIT_ARGS), report)


def test_test_rules_without_junit_in_argv_is_a_programming_error(tmp_path):
    with pytest.raises(ValueError, match="--junit"):
        E.PROOFS[("promtool", "test-rules")](
            _cp(0, args=("promtool", "test", "rules", "t.yaml")),
            _junit(tmp_path, _report(_case("fires"), _case("quiet"))))


def test_check_rules_is_proven_by_exit_0_alone():
    proof = E.PROOFS[("promtool", "check-rules")]
    assert proof(_cp(0, "  SUCCESS: 0 rules found"), {}) is True
    with pytest.raises(E.NoProof):
        proof(_cp(1, "", "  FAILED:"), {})


def test_set_matcher_is_proven_by_the_matcher_in_the_output():
    proof = E.PROOFS[("promtool", "set-matcher")]
    assert proof(_cp(0, 'up{tenant="t"}\n'), {"value": "t\""}) == 'up{tenant="t"}'
    for rc, out in ((1, ""), (0, "vector(1)\n")):
        with pytest.raises(E.NoProof):
            proof(_cp(rc, out), {"value": "TENANT"})


# ── helm show chart / helm push (#3848) ─────────────────────────────────────

def _proc(rc, out="", err=""):
    import subprocess as sp
    return sp.CompletedProcess(["helm"], rc, out, err)


def test_helm_show_chart_is_proven_only_by_a_name_and_a_version():
    proof = E.PROOFS[("helm", "show-chart")]
    out = "apiVersion: v2\nname: demo\nversion: 1.2.3\n"
    assert proof(_proc(0, out), {}) == out
    for bad in (_proc(0, ""), _proc(0, "apiVersion: v2\n"), _proc(0, "  name: x\n  version: 1\n"),
                _proc(1, out, "Error: file does not exist")):
        with pytest.raises(E.NoProof):
            proof(bad, {})


def test_helm_push_is_proven_by_its_exit_status_only():
    proof = E.PROOFS[("helm", "push")]
    assert "Pushed" in proof(_proc(0, "Pushed: x\n"), {})
    with pytest.raises(E.NoProof, match="denied"):
        proof(_proc(1, "", "Error: denied"), {})


@pytest.mark.parametrize("key", [("helm", "template"), ("helm", "show-chart"), ("helm", "push")])
def test_helm_s_first_line_is_shown_cut(key):
    """helm's first stderr line is the peer's text: one line, bounded, its
    control characters replaced (``peer_text``), not shown as it came (#4626)."""
    assert key in E.PROOFS, f"{key} is not a registered proof"
    said = "Error: \x1b[31m" + "x" * 5000 + "\n second line"
    with pytest.raises(E.NoProof) as caught:
        E.PROOFS[key](_proc(1, "", said), {})
    shown = str(caught.value)
    assert "\x1b" not in shown and "\n" not in shown and len(shown) < 300, shown[:80]


# ── #3539: found but not startable; output read from files ──────────────────

def test_an_engine_on_path_without_execute_permission_is_not_called_absent(tmp_path, monkeypatch):
    """`which` skips a file nothing may execute, and "install the pint
    binary" sends the operator after a binary they have: the lookup names
    the file and what is wrong with it. An executable one later on PATH is
    still found (as the kernel's own search does)."""
    first = tmp_path / "first"
    first.mkdir()
    (first / "pint").write_text("#!/bin/sh\n", encoding="utf-8")
    (first / "pint").chmod(0o644)
    monkeypatch.setenv("PATH", str(first))
    nv = E.locate("pint")
    assert isinstance(nv, E.NoVerdict)
    assert nv.reason == (f"cannot run pint: {first / 'pint'} is on PATH but is not "
                         "executable (no execute permission)")
    assert "install" not in nv.reason

    second = tmp_path / "second"
    second.mkdir()
    (second / "pint").write_text("#!/bin/sh\n", encoding="utf-8")
    (second / "pint").chmod(0o755)
    monkeypatch.setenv("PATH", f"{first}{os.pathsep}{second}")
    assert E.locate("pint").path == str(second / "pint")


@pytest.mark.skipif(os.name == "nt", reason="POSIX `#!` lines")
def test_a_missing_interpreter_is_told_apart_from_a_missing_engine(tmp_path, monkeypatch):
    exe = tmp_path / "kubectl"
    exe.write_text("#!/no/such/interp\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    r = E.run(E.locate("kubectl"), "get", ["pods"], timeout=10)
    assert isinstance(r, E.NoVerdict)
    assert "cannot run kubectl" in r.reason and "interpreter" in r.reason
    assert str(exe) in r.reason


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell and background job")
@pytest.mark.parametrize("capture, answered", [("file", True), ("pipe", False)])
def test_file_capture_reads_the_output_when_the_engine_exits(tmp_path, monkeypatch,
                                                              capture, answered):
    """#3349 review, now the engine layer's (`capture="file"`): the engine
    answers and exits, leaving a child that still holds its stdout. Read from
    files, the answer is there when the engine exits; read through pipes
    (the control), the read waits for the child and the budget runs out."""
    import signal
    pidfile = tmp_path / "child.pid"
    exe = tmp_path / "kubectl"
    exe.write_text(f"#!/bin/sh\necho answer\nsleep 30 &\necho $! > {pidfile}\nexit 0\n",
                   encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    try:
        r = E.run(E.locate("kubectl"), "get", ["pods"], timeout=3, capture=capture)
        if answered:
            assert isinstance(r, E.Ran) and r.proc.stdout == "answer\n"
        else:
            assert isinstance(r, E.NoVerdict) and "did not finish within 3s" in r.reason
    finally:
        try:
            os.kill(int(pidfile.read_text().strip()), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def test_capture_is_pipe_or_file(tmp_path, monkeypatch):
    exe = tmp_path / "kubectl"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ValueError, match="capture"):
        E.run(E.locate("kubectl"), "get", [], timeout=3, capture="tty")


def test_every_kubectl_verb_shares_the_one_proof():
    """kubectl's exit status is its answer, the caller's to judge
    (`_lib_kubectl`); the proof only refuses a run that has none."""
    import subprocess as sp
    verbs = sorted(sub for engine, sub in E.PROOFS if engine == "kubectl")
    assert verbs == ["apply", "create", "delete", "get", "label", "logs", "patch", "replace"]
    for verb in verbs:
        proof = E.PROOFS[("kubectl", verb)]
        done = sp.CompletedProcess(["kubectl", verb], 1, "", "refused")
        assert proof(done, {}) is done


# ── review of #3539: killed by a signal, a missing cwd, no temporary directory ──

@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("engine, subcommand, capture", [
    ("kubectl", "apply", "file"), ("kubectl", "get", "pipe"), ("helm", "template", "pipe"),
])
def test_an_engine_killed_by_a_signal_is_not_said_to_have_not_run(tmp_path, monkeypatch,
                                                                  engine, subcommand, capture):
    """It ran until the signal, and what it had done by then is unknown — a
    kubectl write may have reached the cluster. The reason says "was killed
    by signal N" for every engine, never "did not run" (which is what the
    proof's generic sentence said)."""
    exe = tmp_path / engine
    exe.write_text("#!/bin/sh\necho partial >&2\nkill -KILL $$\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    r = E.run(E.locate(engine), subcommand, ["x"], timeout=10, capture=capture)
    assert isinstance(r, E.NoVerdict)
    assert r.reason == f"{engine} {subcommand} was killed by signal 9"
    assert r.detail == "partial"


@pytest.mark.skipif(os.name == "nt", reason="POSIX `#!` lines")
def test_a_missing_cwd_is_not_blamed_on_the_interpreter(tmp_path, monkeypatch):
    """ENOENT is also what a working directory that does not exist gives;
    the `#!` hint is for a file that is there and a cwd that is too."""
    exe = tmp_path / "kubectl"
    exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    r = E.run(E.locate("kubectl"), "get", [], timeout=10, cwd=str(tmp_path / "gone"))
    assert isinstance(r, E.NoVerdict)
    assert "cannot run kubectl" in r.reason and "interpreter" not in r.reason
    assert isinstance(E.run(E.locate("kubectl"), "get", [], timeout=10, cwd=str(tmp_path)), E.Ran)


def test_no_temporary_directory_is_named_as_that(tmp_path, monkeypatch):
    """`capture="file"` needs a writable temporary directory. Without one the
    engine was never started, and the reason is about the temporary file —
    not "cannot run kubectl … interpreter"."""
    started = tmp_path / "started"
    exe = tmp_path / "kubectl"
    exe.write_text(f"#!/bin/sh\ntouch {started}\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def no_tmp(*a, **kw):
        raise FileNotFoundError(2, "No usable temporary directory found")
    monkeypatch.setattr(E.tempfile, "TemporaryFile", no_tmp)
    r = E.run(E.locate("kubectl"), "apply", ["-f", "-"], timeout=10, capture="file",
              stdin_text="x")
    assert isinstance(r, E.NoVerdict)
    assert r.reason.startswith("cannot capture the output of kubectl: no temporary file")
    assert "interpreter" not in r.reason and "cannot run" not in r.reason
    assert not started.exists()
    # the pipe path needs none
    assert isinstance(E.run(E.locate("kubectl"), "apply", [], timeout=10), E.Ran)


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell")
def test_stdin_text_that_utf8_cannot_encode_is_sent_not_a_crash(tmp_path, monkeypatch):
    """A lone surrogate (text decoded with surrogateescape upstream) reaches
    the engine as `?`; it used to be an uncaught UnicodeEncodeError."""
    exe = tmp_path / "kubectl"
    exe.write_text("#!/bin/sh\ncat\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    r = E.run(E.locate("kubectl"), "apply", ["-f", "-"], timeout=10, capture="file",
              stdin_text="a\udc80b\n")
    assert isinstance(r, E.Ran) and r.proc.stdout == "a?b\n"


# ── trivy (#3898: the release scan, release_publish.py image) ───────────────

_TRIVY_ARGS = ("trivy", "image", "--format", "json", "--output", "r.json", "--exit-code", "1")


def _trivy_report(tmp_path, report, rc, ref="r@sha256:1", platform="linux/arm64"):
    out = tmp_path / "r.json"
    out.write_text(json.dumps(report), encoding="utf-8")
    return E.PROOFS[("trivy", "image")](
        _cp(rc, args=_TRIVY_ARGS), {"output": str(out), "ref": ref, "platform": platform})


def _meta(ref="r@sha256:1", arch="arm64"):
    return {"RepoDigests": [ref], "ImageConfig": {"os": "linux", "architecture": arch}}


def test_trivy_version_needs_rc_0_and_a_version_line():
    proof = E.PROOFS[("trivy", "version")]
    assert proof(_cp(0, "Version: 0.74.0\nVulnerability DB:\n  Version: 2\n"), {}) == "0.74.0"
    for proc in (_cp(1, "Version: 0.74.0\n"), _cp(0, "trivy 0.74.0\n")):
        with pytest.raises(E.NoProof):
            proof(proc, {})


def test_a_secret_in_the_report_is_a_finding(tmp_path):
    """`trivy image` scans vuln AND secret by default: a secret must fail the
    gate the same as a CVE, and rc 1 with only a secret is consistent."""
    report = {"Metadata": _meta(), "Results": [
        {"Target": "/etc/key", "Secrets": [{"Severity": "HIGH", "RuleID": "private-key"}]}]}
    assert _trivy_report(tmp_path, report, 1) == ["HIGH secret private-key in /etc/key"]
    with pytest.raises(E.NoProof, match="disagree"):
        _trivy_report(tmp_path, report, 0)


def test_a_trivy_report_of_another_digest_or_platform_is_no_proof(tmp_path):
    with pytest.raises(E.NoProof, match="names"):
        _trivy_report(tmp_path, {"Metadata": _meta(ref="r@sha256:index"), "Results": []}, 0)
    with pytest.raises(E.NoProof, match="asked for"):
        _trivy_report(tmp_path, {"Metadata": _meta(arch="amd64"), "Results": []}, 0)
    # A variant the report does not carry (arm/v7 → ImageConfig arm) still matches.
    assert _trivy_report(tmp_path, {"Metadata": _meta(arch="arm"), "Results": []}, 0,
                         platform="linux/arm/v7") == []
    # None: a single-platform manifest, nothing to compare against.
    assert _trivy_report(tmp_path, {"Metadata": _meta(arch="s390x"), "Results": []}, 0,
                         platform=None) == []


def test_trivy_image_proof_needs_its_flags():
    with pytest.raises(ValueError, match="--output"):
        E.PROOFS[("trivy", "image")](_cp(0, args=("trivy", "image", "--format", "json")),
                                      {"output": "x", "ref": "r"})


# ── trivy fs (#5009: scan_dep_manifests.py) ──────────────────────────────────

_TRIVY_FS_ARGS = ("trivy", "fs", "--format", "json", "--output", "r.json", "--exit-code", "1")


def _trivy_fs_report(tmp_path, report, rc, target="go.mod", kind="gomod", d="/s/m"):
    out = tmp_path / "r.json"
    out.write_text(json.dumps(report), encoding="utf-8")
    return E.PROOFS[("trivy", "fs")](
        _cp(rc, args=_TRIVY_FS_ARGS),
        {"output": str(out), "dir": d, "target": target, "type": kind})


def _fs(results, d="/s/m"):
    return {"ArtifactType": "filesystem", "ArtifactName": d, "Results": results}


def test_a_manifest_trivy_did_not_read_is_no_proof(tmp_path):
    """Trivy knows a manifest by its file name; one it does not recognise is
    absent from Results, and that report is byte-for-byte a clean one."""
    with pytest.raises(E.NoProof, match="read no gomod manifest"):
        _trivy_fs_report(tmp_path, _fs([]), 0)
    with pytest.raises(E.NoProof, match="read no pip manifest"):
        _trivy_fs_report(tmp_path, _fs([{"Target": "go.mod", "Type": "gomod"}]), 0,
                         target="requirements.txt", kind="pip")
    assert _trivy_fs_report(tmp_path, _fs([{"Target": "go.mod", "Type": "gomod"}]), 0) == []


def test_a_trivy_fs_report_of_another_dir_or_artifact_is_no_proof(tmp_path):
    read = [{"Target": "go.mod", "Type": "gomod"}]
    with pytest.raises(E.NoProof, match="not filesystem"):
        _trivy_fs_report(tmp_path, _fs(read, d="/s/other"), 0)
    with pytest.raises(E.NoProof, match="not filesystem"):
        _trivy_fs_report(tmp_path, {**_fs(read), "ArtifactType": "container_image"}, 0)


def test_trivy_fs_findings_must_agree_with_the_exit_code(tmp_path):
    vuln = {"VulnerabilityID": "CVE-1", "PkgName": "x", "InstalledVersion": "1",
            "FixedVersion": "2", "Severity": "HIGH"}
    report = _fs([{"Target": "go.mod", "Type": "gomod", "Vulnerabilities": [vuln]}])
    assert len(_trivy_fs_report(tmp_path, report, 1)) == 1
    with pytest.raises(E.NoProof, match="disagree"):
        _trivy_fs_report(tmp_path, report, 0)
    with pytest.raises(E.NoProof, match="exited 2"):
        _trivy_fs_report(tmp_path, report, 2)


def test_trivy_fs_proof_needs_its_flags():
    with pytest.raises(ValueError, match="--exit-code"):
        E.PROOFS[("trivy", "fs")](_cp(0, args=("trivy", "fs", "--format", "json", "--output", "x")),
                                   {"output": "x", "dir": "d", "target": "go.mod", "type": "gomod"})
