"""scan_dep_manifests.py (#5009): what it scans, and with which filter.

The trivy proof itself (a manifest Trivy did not read is no proof) is tested
with the other proofs in tests/shared/test_lib_engine.py; the nightly report
call (EXPECTED == len(MANIFESTS)) in tests/ops/test_nightly_scan_matrix_drift.py.
"""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath

import pytest

import release_publish as rp
import scan_dep_manifests as sdm
from _platform_fs import symlink_or_skip
from _tree import REPO_ROOT, repo_files

#: File names that declare third-party dependencies, in any ecosystem the repo
#: could grow. Wider than what the scanner knows on purpose: a Cargo.toml or a
#: yarn.lock appearing is exactly the event that must make this test red.
_DEP_FILE = re.compile(
    r"(go\.mod|go\.work|package\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml"
    r"|pyproject\.toml|requirements[^/]*\.txt|[^/]*constraints[^/]*\.txt|Pipfile(\.lock)?"
    r"|poetry\.lock|uv\.lock|Cargo\.(toml|lock)|Gemfile(\.lock)?)")


def _tracked_dep_files() -> set[str]:
    return {p.relative_to(REPO_ROOT).as_posix() for p in repo_files()
            if _DEP_FILE.fullmatch(p.name)}


def _accounted() -> set[str]:
    out = set(sdm.NOT_SCANNED)
    for m in sdm.MANIFESTS:
        out.add(m.path)
        parent = PurePosixPath(m.path).parent
        out.update((parent / extra).as_posix() for extra in sdm._STAGE[m.kind][1])
    return out


def test_every_tracked_dependency_file_is_scanned_or_says_why_not():
    tracked = _tracked_dep_files()
    assert "requirements/ci-constraints.txt" in tracked and "components/tenant-api/go.mod" in tracked, (
        f"anti-vacuity: the enumeration lost files it must see: {sorted(tracked)}")
    unaccounted = sorted(tracked - _accounted())
    assert not unaccounted, (
        f"dependency file(s) neither in scan_dep_manifests.MANIFESTS nor in NOT_SCANNED: "
        f"{unaccounted} — add each with its scope (shipped or toolchain), or to "
        "NOT_SCANNED with the reason it carries no scannable dependency")


def test_no_entry_names_a_file_that_is_gone():
    tracked = _tracked_dep_files()
    stale = sorted(p for p in [m.path for m in sdm.MANIFESTS] + list(sdm.NOT_SCANNED)
                   if p not in tracked)
    assert not stale, f"MANIFESTS / NOT_SCANNED name untracked file(s): {stale}"


def test_manifest_entries_are_well_formed():
    names = [m.name for m in sdm.MANIFESTS]
    assert len(set(names)) == len(names), f"duplicate manifest names: {names}"
    for m in sdm.MANIFESTS:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", m.name), m.name
        assert m.name.startswith(f"{m.scope}-"), f"{m.name}: the name must start with its scope"
        assert m.scope in sdm.SCOPES, m
        assert m.kind in sdm._STAGE, m
        assert not (m.dev_deps and m.kind != "npm"), f"{m.name}: dev_deps is npm only"
        assert not set(sdm.NOT_SCANNED) & {m.path}, f"{m.path} is both scanned and NOT_SCANNED"
    # ⛔ A shipped npm tree scanned WITH its dev dependencies would count the
    # build toolchain as customer exposure: that is what the toolchain twin is for.
    assert not [m.name for m in sdm.MANIFESTS if m.scope == "shipped" and m.dev_deps]


def test_the_gate_shares_the_release_filter_and_the_nightly_counts_everything(monkeypatch, tmp_path):
    """The ruling: the PR gate blocks on CRITICAL,HIGH (release_publish.SCAN_FILTER,
    the one the release gate uses); the nightly lists every severity, fixable only."""
    assert sdm.NIGHTLY_FILTER == {"severity": "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
                                  "ignore-unfixed": True}
    seen = {}

    def fake_scan_one(m, staged, workdir, scan_filter):
        seen.setdefault(scan_filter["severity"], []).append(m.name)
        report = Path(workdir) / f"{m.name}.report.json"
        report.write_text("{}", encoding="utf-8")
        return report, []

    monkeypatch.setattr(sdm, "scan_one", fake_scan_one)
    monkeypatch.setattr(rp, "_check_trivy_version", lambda workdir: "0.0.0")
    sdm.scan("gate", tmp_path / "g", ["components/tenant-api/go.sum"])
    sdm.scan("nightly", tmp_path / "n", [])
    assert seen == {rp.SCAN_FILTER["severity"]: ["shipped-go-tenant-api"],
                    sdm.NIGHTLY_FILTER["severity"]: [m.name for m in sdm.MANIFESTS]}
    assert sdm.main(["--mode", "gate", "--print-severity"]) == 0


@pytest.mark.parametrize("changed,want", [
    (["components/tenant-api/go.sum"], ["shipped-go-tenant-api"]),
    (["tools/portal/package.json"], ["shipped-npm-portal", "toolchain-npm-portal-dev"]),
    (["requirements/ci-constraints.txt"], ["toolchain-pip-ci-constraints"]),
    (["components/tenant-api/main.go", "README.md"], []),
    # ⛔ A sibling module's go.sum is not this module's: no prefix matching.
    (["scripts/tools/ops/bench-canary/go.sum"], ["toolchain-go-bench-canary"]),
])
def test_the_gate_picks_the_manifests_a_change_touches(changed, want):
    assert [m.name for m in sdm.manifests_for("gate", changed)] == want


def test_one_unscannable_manifest_does_not_cost_the_others(monkeypatch, tmp_path, capsys):
    def fake_scan_one(m, staged, workdir, scan_filter):
        if m.name == "toolchain-go-pss":
            raise rp.CallerError("trivy read no gomod manifest")
        report = Path(workdir) / f"{m.name}.report.json"
        report.write_text("{}", encoding="utf-8")
        return report, []

    monkeypatch.setattr(sdm, "scan_one", fake_scan_one)
    monkeypatch.setattr(rp, "_check_trivy_version", lambda workdir: "0.0.0")
    out = tmp_path / "out"
    assert sdm.main(["--mode", "nightly", "--out", str(out)]) == 2
    written = sorted(p.stem for p in out.glob("*.json"))
    assert "toolchain-go-pss" not in written
    assert len(written) == len(sdm.MANIFESTS)  # the others + scan.json
    assert "findings are unknown, not zero" in capsys.readouterr().err


def test_a_gate_finding_fails_and_names_the_manifest(monkeypatch, tmp_path, capsys):
    def fake_scan_one(m, staged, workdir, scan_filter):
        report = Path(workdir) / f"{m.name}.report.json"
        report.write_text("{}", encoding="utf-8")
        return report, ["HIGH CVE-1 x 1 -> 2"]

    monkeypatch.setattr(sdm, "scan_one", fake_scan_one)
    monkeypatch.setattr(rp, "_check_trivy_version", lambda workdir: "0.0.0")
    assert sdm.main(["--mode", "gate", "--out", str(tmp_path / "o"),
                     "--changed", "tests/pss/go.mod"]) == 1
    assert "tests/pss/go.mod: 1 fixable CRITICAL,HIGH" in capsys.readouterr().err
    assert sdm.main(["--mode", "gate", "--out", str(tmp_path / "p"), "--changed", "x.md"]) == 0


def test_a_dev_twin_subtracts_its_shipped_manifest():
    """Trivy's --include-dev-deps lists production packages too (measured,
    v0.74.0), so an npm tree scanned with its dev dependencies beside a
    shipped scan of the same lockfile must name that scan in `minus`, and
    the twin must be scanned first."""
    by_name = {m.name: i for i, m in enumerate(sdm.MANIFESTS)}
    for m in sdm.MANIFESTS:
        shipped_same_file = [s for s in sdm.MANIFESTS
                             if s.scope == "shipped" and s.path == m.path and s is not m]
        if m.dev_deps and shipped_same_file:
            assert m.minus == shipped_same_file[0].name, f"{m.name} lists its shipped twin again"
        if m.minus:
            twin = sdm.MANIFESTS[by_name[m.minus]]
            assert twin.path == m.path and twin.scope == "shipped", m
            assert by_name[m.minus] < by_name[m.name], f"{m.name} is scanned before its twin"


def _vuln(purl, vid):
    return {"VulnerabilityID": vid, "PkgName": purl, "InstalledVersion": "1",
            "FixedVersion": "2", "Severity": "HIGH", "PkgIdentifier": {"PURL": purl}}


def test_subtract_drops_only_what_the_twin_lists():
    dev = {"Results": [{"Target": "package-lock.json", "Type": "npm", "Vulnerabilities": [
        _vuln("pkg:npm/js-yaml@4.3.2", "CVE-1"), _vuln("pkg:npm/js-yaml@4.3.2", "CVE-2"),
        _vuln("pkg:npm/vite@7", "CVE-1")]}]}
    shipped = {"Results": [{"Target": "package-lock.json", "Type": "npm", "Vulnerabilities": [
        _vuln("pkg:npm/js-yaml@4.3.2", "CVE-1")]}]}
    kept = sdm.subtract(dev, shipped)["Results"][0]["Vulnerabilities"]
    assert [(v["PkgIdentifier"]["PURL"], v["VulnerabilityID"]) for v in kept] == [
        ("pkg:npm/js-yaml@4.3.2", "CVE-2"), ("pkg:npm/vite@7", "CVE-1")]
    assert len(dev["Results"][0]["Vulnerabilities"]) == 3  # the input is not changed


def test_the_scan_files_a_shared_finding_under_shipped_only(monkeypatch, tmp_path):
    shared = _vuln("pkg:npm/js-yaml@4.3.2", "CVE-1")

    def fake_scan_one(m, staged, workdir, scan_filter):
        vulns = [shared] + ([_vuln("pkg:npm/vite@7", "CVE-9")] if m.dev_deps else [])
        report = Path(workdir) / f"{m.name}.report.json"
        report.write_text(json.dumps({"Results": [{"Target": "package-lock.json", "Type": "npm",
                                                   "Vulnerabilities": vulns}]}), encoding="utf-8")
        return report, [str(v) for v in vulns]

    monkeypatch.setattr(sdm, "scan_one", fake_scan_one)
    monkeypatch.setattr(rp, "_check_trivy_version", lambda workdir: "0.0.0")
    rows = {r["name"]: r["findings"] for r in
            sdm.scan("gate", tmp_path / "o", ["tools/portal/package-lock.json"])["manifests"]}
    assert rows == {"shipped-npm-portal": 1, "toolchain-npm-portal-dev": 1}
    dev = json.loads((tmp_path / "o" / "toolchain-npm-portal-dev.json").read_text(encoding="utf-8"))
    assert [v["VulnerabilityID"] for v in dev["Results"][0]["Vulnerabilities"]] == ["CVE-9"]


@pytest.mark.parametrize("fail_on", ["toolchain-go-pss.json", "scan.json"])
def test_a_report_that_cannot_be_written_is_rc2_naming_out(monkeypatch, tmp_path, capsys, fail_on):
    """The writes a scan with trivy reaches — one report per manifest, then
    scan.json — which the offline write-failure row (gate mode, nothing
    changed) does not: an unusable path is rc 2, one line naming --out."""
    from _lib_output import OutputWriteError  # noqa: PLC0415

    def fake_scan_one(m, staged, workdir, scan_filter):
        report = Path(workdir) / f"{m.name}.report.json"
        report.write_text("{}", encoding="utf-8")
        return report, []

    real = sdm.write_operator_output

    def refusing(path, text, *, flag):
        if Path(path).name == fail_on:
            raise OutputWriteError(path, OSError(13, "Permission denied"), flag=flag)
        return real(path, text, flag=flag)

    monkeypatch.setattr(sdm, "scan_one", fake_scan_one)
    monkeypatch.setattr(sdm, "write_operator_output", refusing)
    monkeypatch.setattr(rp, "_check_trivy_version", lambda workdir: "0.0.0")
    with pytest.raises(SystemExit) as exc:
        sdm.main(["--mode", "gate", "--out", str(tmp_path / "o"), "--changed", "tests/pss/go.mod"])
    assert exc.value.code == 2
    err = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("ERROR: ")]
    assert len(err) == 1 and fail_on in err[0] and "--out" in err[0], err


_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "nightly-dep-scan.yaml"


def _workflow_steps() -> list[dict]:
    import yaml  # noqa: PLC0415
    doc = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    return [s for job in doc["jobs"].values() for s in job["steps"]]


def _workflow_invocations() -> list[list[str]]:
    """Every argument list the workflow passes this script, as the shell
    would split it (the command ends at the first `)`, `;`, `|` or newline)."""
    import shlex  # noqa: PLC0415
    out = []
    for step in _workflow_steps():
        for m in re.finditer(r"python3 scripts/tools/dx/scan_dep_manifests\.py([^)\n;|]*)", step.get("run", "")):
            out.append(shlex.split(m.group(1)))
    return out


def test_every_workflow_invocation_parses(capsys):
    """The workflow's own command lines, run as written. `--print-severity`
    once required `--out` the workflow does not pass: rc 2, under set -e, so
    the nightly summarized nothing and filed nothing (CodeRabbit on #5016).
    A test that added `--out` itself could not see that."""
    calls = _workflow_invocations()
    severity = [a for a in calls if "--print-severity" in a]
    assert len(severity) == 2 and len(calls) == 3, calls
    for args in severity:
        assert sdm.main(args) == 0, args
    printed = capsys.readouterr().out.split()
    assert printed == [sdm.NIGHTLY_FILTER["severity"]] * 2
    # Scanning still requires --out.
    with pytest.raises(SystemExit) as exc:
        sdm.main(["--mode", "nightly"])
    assert exc.value.code == 2


def test_a_manifest_that_cannot_be_read_costs_only_itself(monkeypatch, tmp_path, capsys):
    """An OSError while staging one manifest is that manifest's failure: the
    rest are scanned and scan.json names it (CodeRabbit on #5016)."""
    import shutil  # noqa: PLC0415
    real_copy = shutil.copyfile

    def copy(src, dst, *a, **k):
        if str(src).endswith("tests/pss/go.mod"):
            raise PermissionError(13, "Permission denied", str(src))
        return real_copy(src, dst, *a, **k)

    def fake_scan_one(m, staged, workdir, scan_filter):
        report = Path(workdir) / f"{m.name}.report.json"
        report.write_text("{}", encoding="utf-8")
        return report, []

    monkeypatch.setattr(sdm.shutil, "copyfile", copy)
    monkeypatch.setattr(sdm, "scan_one", fake_scan_one)
    monkeypatch.setattr(rp, "_check_trivy_version", lambda workdir: "0.0.0")
    out = tmp_path / "out"
    assert sdm.main(["--mode", "nightly", "--out", str(out)]) == 2
    summary = json.loads((out / "scan.json").read_text(encoding="utf-8"))
    assert [f["name"] for f in summary["failed"]] == ["toolchain-go-pss"]
    assert "could not be staged" in summary["failed"][0]["error"]
    assert len(summary["manifests"]) == len(sdm.MANIFESTS) - 1


def test_only_a_run_on_main_files_the_issue():
    """The issue describes main: a manual run on another ref with file_issue
    checked must not overwrite or close it (CodeRabbit on #5016)."""
    do_file = [s["env"]["DO_FILE"] for s in _workflow_steps() if "DO_FILE" in s.get("env", {})]
    assert len(do_file) == 1
    assert re.fullmatch(r"\$\{\{ github\.ref == 'refs/heads/main' && \(.+\) \}\}", do_file[0]), do_file


def test_the_summary_reads_only_what_scan_json_lists(tmp_path):
    """The Summarize step summarizes the reports scan.json lists, not every
    *.json in the directory: a report the scan left unfinished is skipped,
    and one summary that fails does not stop the others."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    run = next(s["run"] for s in _workflow_steps() if s.get("name") == "Summarize")
    symlink_or_skip(REPO_ROOT / "scripts", tmp_path / "scripts")
    scan = tmp_path / "dep-scan"
    scan.mkdir()
    report = {"ArtifactType": "filesystem", "Results": [{"Target": "go.mod", "Type": "gomod"}]}
    for name in ("shipped-go-da-read", "toolchain-go-pss"):
        (scan / f"{name}.json").write_text(json.dumps(report), encoding="utf-8")
    (scan / "shipped-go-tenant-api.json").write_text('{"Results": [', encoding="utf-8")
    (scan / "scan.json").write_text(json.dumps({"manifests": [
        {"name": "shipped-go-da-read"}, {"name": "toolchain-go-pss"}]}), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    import shutil  # noqa: PLC0415
    bash = shutil.which("bash")
    assert bash, "bash is required to run the workflow step"
    proc = subprocess.run([bash, "-c", run], cwd=tmp_path, env=env, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(p.name for p in (tmp_path / "frags-dep").iterdir()) == [
        "frag-shipped-go-da-read.txt", "frag-toolchain-go-pss.txt"]


def test_picked_prints_what_the_gate_would_scan(capsys):
    assert sdm.main(["--mode", "gate", "--picked",
                     "--changed", "components/tenant-api/go.sum", "README.md"]) == 0
    assert capsys.readouterr().out.split() == ["shipped-go-tenant-api"]


def test_the_ci_gate_scans_changed_manifests_in_gate_mode():
    """ci.yml's Dependency Vulnerability Gate (#5009) runs on every PR (#3756:
    no `if:`), asks the script what changed, and scans in GATE mode — the
    nightly filter would block on a LOW."""
    import yaml  # noqa: PLC0415

    ci = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = [j for j in ci["jobs"].values() if j.get("name") == "Dependency Vulnerability Gate"]
    assert len(jobs) == 1, "ci.yml has no single 'Dependency Vulnerability Gate' job"
    job = jobs[0]
    assert "if" not in job and "needs" not in job and "strategy" not in job, job
    runs = "\n".join(st.get("run") or "" for st in job["steps"])
    # Every line that RUNS the script (by path or through $tool), in any
    # argument order, must carry exactly `--mode gate`.
    calls = [ln for ln in runs.splitlines()
             if re.search(r"python3\s+(\"\$tool\"|\S*scan_dep_manifests\.py)", ln)]
    assert len(calls) == 2, f"expected the --picked call and the scan, got {calls}"
    for ln in calls:
        modes = re.findall(r"--mode\s+(\S+)", ln)
        assert modes == ["gate"], f"the gate must scan in gate mode only: {ln.strip()}"
    assert "--picked" in runs and "git diff --name-only HEAD^1 HEAD" in runs
    checkout = next(st for st in job["steps"] if str(st.get("uses", "")).startswith("actions/checkout"))
    assert checkout.get("with", {}).get("fetch-depth") == 2, "HEAD^1 needs a depth-2 checkout"
