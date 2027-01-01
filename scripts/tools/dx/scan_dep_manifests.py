#!/usr/bin/env python3
"""scan_dep_manifests.py — scan the repo's dependency manifests for known vulnerabilities (#5009).

The nightly image scan sees what ends up inside an image. It does not see a
dependency that never reaches one (the CI toolchain), nor one the image only
carries compiled away (the portal's npm packages become one bundled JS file
in an nginx image). This scans the manifests themselves — go.mod,
package-lock.json, the pip pins — with the same pinned Trivy the image scans
use (`trivy fs`), so its report feeds the same summarizer and issue filer:

    --mode nightly --out <dir>    every manifest in MANIFESTS
    --mode gate --out <dir> [--changed <path> ...]
                                  only the manifests whose files changed

  1. Each manifest is copied, with the files Trivy reads beside it, into an
     empty directory of its own under the name Trivy recognises it by
     (`requirements/ci-constraints.txt` becomes `requirements.txt`: Trivy
     matches pip manifests by FILE NAME and silently skips any other). One
     directory per manifest, so a go.mod nested under another module's
     directory is not read twice.
  2. Trivy scans that directory and must prove it read the manifest
     (_lib_engine's ("trivy", "fs") proof: the report holds a Result for that
     file name of that type). A manifest Trivy did not recognise is rc 2,
     never a clean row.
  3. <dir>/<name>.json per manifest, then <dir>/scan.json last, naming them.

What counts as a finding depends on the mode, and the two filters are the
whole of the difference:
  - gate:    release_publish.SCAN_FILTER — the one filter every CI scan of our
             images uses (tests/_trivy_contract.py). A PR that changes a
             dependency is held to what would block a release.
  - nightly: NIGHTLY_FILTER — every severity, still only what a version bump
             can fix. A LOW in a CI-only package is reported, not gated.
The owner chose the split on 2026-12-19 (#5009).

MANIFESTS is the list, by hand, and split by what a finding means:
`shipped` reaches a deliverable (a binary we build, the portal bundle);
`toolchain` only runs in CI, the dev container or a test. Every tracked
manifest is in it or in NOT_SCANNED with the reason
(tests/dx/test_scan_dep_manifests.py derives the set from the tree).

Findings are not a failure here: rc 0 with findings in nightly mode; in gate
mode rc 1 when any scanned manifest has a finding.

Exit codes
    0  every manifest scanned and proven (nightly: findings or not; gate: none found)
    1  gate mode: a scanned manifest has a finding
    2  could not scan provably: a manifest missing, trivy not the pinned
       version, a report that proves nothing
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser, json_file_text  # noqa: E402
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
import release_publish as rp  # noqa: E402
import _lib_engine  # noqa: E402
from _lib_output import ensure_dir, exit_on_output_write_error, write_operator_output  # noqa: E402

CallerError = rp.CallerError

#: The nightly report's filter: every severity Trivy assigns, and only what a
#: version bump can fix (an unfixed finding has no lever; it surfaces here the
#: night a fix ships). Keys are release_publish._filter_flags()'s.
NIGHTLY_FILTER: Dict[str, object] = {
    "severity": "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
    "ignore-unfixed": True,
}
MODES = ("nightly", "gate")
SCOPES = ("shipped", "toolchain")


class Manifest(NamedTuple):
    name: str            # report / fragment name ([a-z0-9-])
    scope: str           # shipped | toolchain
    path: str            # repo-relative manifest
    kind: str            # Trivy's Result Type: gomod | npm | pip
    dev_deps: bool = False  # npm: also the devDependencies
    minus: str = ""      # a shipped manifest of the same file: its findings are not listed again


#: Every scanned manifest. Spelled out rather than globbed: the scope of each
#: is a statement about where its packages end up, which no glob knows.
MANIFESTS: Tuple[Manifest, ...] = (
    Manifest("shipped-go-da-read", "shipped", "components/da-read/go.mod", "gomod"),
    Manifest("shipped-go-rebuilt-amtool", "shipped",
             "components/da-tools/app/rebuilt/amtool/go.mod", "gomod"),
    Manifest("shipped-go-rebuilt-promtool", "shipped",
             "components/da-tools/app/rebuilt/promtool/go.mod", "gomod"),
    Manifest("shipped-go-tenant-api", "shipped", "components/tenant-api/go.mod", "gomod"),
    Manifest("shipped-go-threshold-exporter", "shipped",
             "components/threshold-exporter/app/go.mod", "gomod"),
    Manifest("shipped-npm-portal", "shipped", "tools/portal/package-lock.json", "npm"),
    # Trivy's --include-dev-deps lists the production packages as well
    # (measured, v0.74.0): without `minus` a finding in the bundle would be
    # counted twice and filed under toolchain too.
    Manifest("toolchain-npm-portal-dev", "toolchain", "tools/portal/package-lock.json", "npm",
             dev_deps=True, minus="shipped-npm-portal"),
    Manifest("toolchain-npm-e2e", "toolchain", "tests/e2e/package-lock.json", "npm", dev_deps=True),
    Manifest("toolchain-pip-ci-constraints", "toolchain", "requirements/ci-constraints.txt", "pip"),
    Manifest("toolchain-pip-federation-e2e", "toolchain",
             "tests/federation-e2e/requirements.txt", "pip"),
    Manifest("toolchain-go-ops-tools", "toolchain", "scripts/bench/go.mod", "gomod"),
    Manifest("toolchain-go-bench-canary", "toolchain",
             "scripts/bench/bench-canary/go.mod", "gomod"),
    Manifest("toolchain-go-am-inhibit", "toolchain", "tests/alertmanager-inhibit/go.mod", "gomod"),
    Manifest("toolchain-go-bench-receiver", "toolchain",
             "tests/e2e-bench/receiver/go.mod", "gomod"),
    Manifest("toolchain-go-oauth2-proxy", "toolchain", "tests/oauth2-proxy/go.mod", "gomod"),
    Manifest("toolchain-go-pss", "toolchain", "tests/pss/go.mod", "gomod"),
)

#: Tracked manifests deliberately not scanned, with the reason.
NOT_SCANNED: Dict[str, str] = {
    "components/threshold-exporter/app/third_party/yaml.v3/go.mod":
        "vendored source with no requirements; a scanner cannot see it "
        "(#2681, toolchain-versions.md) — its own README holds the manual OSV check",
    "pyproject.toml": "tool configuration only; it declares no dependencies",
    "tests/contract/requirements.txt":
        "names only; its versions are requirements/ci-constraints.txt's (scanned above, #5021 PR-4)",
}

#: The file name Trivy recognises each kind by, and the files read beside it.
_STAGE: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "gomod": ("go.mod", ("go.sum",)),
    "npm": ("package-lock.json", ("package.json",)),
    "pip": ("requirements.txt", ()),
}


def manifests_for(mode: str, changed: Sequence[str]) -> List[Manifest]:
    """The manifests a run scans: all of them nightly; in gate mode those whose
    manifest or a file read beside it is in *changed*."""
    if mode == "nightly":
        return list(MANIFESTS)
    touched = {PurePosixPath(p).as_posix() for p in changed}
    picked = []
    for m in MANIFESTS:
        parent = PurePosixPath(m.path).parent
        beside = {(parent / extra).as_posix() for extra in _STAGE[m.kind][1]}
        if m.path in touched or beside & touched:
            picked.append(m)
    return picked


def stage(m: Manifest, root: Path, into: Path) -> Path:
    """Copy *m* (and what Trivy reads beside it) into a fresh directory under *into*."""
    src = root / m.path
    if not src.is_file():
        raise CallerError(f"{m.path} ({m.name}) does not exist — MANIFESTS is out of date")
    target, extras = _STAGE[m.kind]
    d = into / m.name
    d.mkdir()
    try:
        shutil.copyfile(src, d / target)
        for extra in extras:
            beside = src.parent / extra
            if beside.is_file():
                shutil.copyfile(beside, d / extra)
    except OSError as exc:
        # A manifest that cannot be read is that manifest's failure, not the
        # run's: the caller records it and scans the rest. *into* is a private
        # temporary directory, never the operator's --out.
        raise CallerError(f"{m.path} ({m.name}) could not be staged: {exc}") from exc
    return d


def scan_one(m: Manifest, staged: Path, workdir: str, scan_filter: Dict[str, object]) -> Tuple[Path, List[str]]:
    report = Path(workdir) / f"{m.name}.report.json"
    args = ["fs", "--quiet", "--scanners", "vuln", "--exit-code", "1",
            *rp._filter_flags(scan_filter), "--format", "json", "--output", str(report)]
    if m.dev_deps:
        args.append("--include-dev-deps")
    target = _STAGE[m.kind][0]
    try:
        findings = rp._trivy("fs", [*args, str(staged)], workdir, timeout=rp._SCAN_TIMEOUT,
                             expect={"output": str(report), "dir": str(staged),
                                     "target": target, "type": m.kind})
    except CallerError as exc:
        raise CallerError(f"{m.name} ({m.path}): {exc}") from exc
    return report, findings


def _finding_key(v: dict) -> Tuple[str, str]:
    ident = v.get("PkgIdentifier") or {}
    return (str(ident.get("PURL") or f"{v.get('PkgName')}@{v.get('InstalledVersion')}"),
            str(v.get("VulnerabilityID")))


def subtract(report: dict, twin: dict) -> dict:
    """PURE. *report* without the vulnerabilities *twin* already lists (same
    package and version, same id): a dev tree's copy of a shipped finding."""
    seen = {_finding_key(v) for r in twin.get("Results") or [] if isinstance(r, dict)
            for v in r.get("Vulnerabilities") or []}
    out = dict(report)
    out["Results"] = [
        {**r, "Vulnerabilities": [v for v in r.get("Vulnerabilities") or []
                                  if _finding_key(v) not in seen]}
        if isinstance(r, dict) else r
        for r in report.get("Results") or []]
    return out


def scan(mode: str, out: Path, changed: Sequence[str], root: Path = rp._REPO_ROOT) -> Dict[str, object]:
    if mode not in MODES:
        raise CallerError(f"--mode {mode!r} is not one of {', '.join(MODES)}")
    scan_filter = NIGHTLY_FILTER if mode == "nightly" else rp.SCAN_FILTER
    ensure_dir(out, flag="--out")
    if any(out.iterdir()):
        raise CallerError(f"{out} is not empty — a report left from another run could be read as this one")
    picked = manifests_for(mode, changed)
    rows = []
    failed = []
    reports: Dict[str, dict] = {}
    if not picked:
        # Gate mode on a change that touches no manifest: nothing to prove, so
        # no trivy is needed (the CI gate does not install it then).
        print(f"   {mode}: no manifest to scan")
        summary = {"mode": mode, "severity": scan_filter["severity"], "manifests": [],
                   "failed": []}
        write_operator_output(str(out / "scan.json"), json_file_text(summary, flag="--out"),
                              flag="--out")
        return summary
    with tempfile.TemporaryDirectory(prefix="dep-scan-") as workdir:
        version = rp._check_trivy_version(workdir)
        print(f"   {mode}: {len(picked)} manifest(s) with trivy {version}, "
              f"severity {scan_filter['severity']}")
        staging = Path(workdir) / "staged"
        staging.mkdir()
        for m in picked:
            # One manifest that cannot be scanned does not cost the others their
            # reading: it writes no report, the run ends EXIT_CALLER_ERROR, and
            # the nightly report counts it as unscanned against its EXPECTED.
            try:
                report, findings = scan_one(m, stage(m, root, staging), workdir, scan_filter)
            except CallerError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                failed.append({"name": m.name, "path": m.path, "error": str(exc)})
                continue
            text = report.read_text(encoding="utf-8")
            parsed = json.loads(text)
            if m.minus:
                twin = reports.get(m.minus)
                if twin is None:
                    # The twin was not scanned (failed, or gate mode did not
                    # pick it): nothing proves which findings are its, so none
                    # are dropped — a double count, never a missed one.
                    print(f"   {m.name}: {m.minus} not scanned in this run, nothing subtracted")
                else:
                    parsed = subtract(parsed, twin)
                    findings = _lib_engine._trivy_findings(parsed)
                    text = json_file_text(parsed, flag="--out")
            reports[m.name] = parsed
            write_operator_output(str(out / f"{m.name}.json"), text, flag="--out")
            print(f"   {m.name} ({m.path}): {len(findings)} finding(s)")
            rows.append({"name": m.name, "scope": m.scope, "path": m.path,
                         "report": f"{m.name}.json", "findings": len(findings)})
    summary = {"mode": mode, "severity": scan_filter["severity"], "manifests": rows,
               "failed": failed}
    # Last: its presence says the run finished; "failed" names what it could not prove.
    write_operator_output(str(out / "scan.json"), json_file_text(summary, flag="--out"), flag="--out")
    return summary


@exit_on_output_write_error
def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "掃描 repo 的依賴清單（go.mod、package-lock.json、pip 釘版）已知漏洞。",
        "Scan the repo's dependency manifests (go.mod, package-lock.json, pip pins) for known vulnerabilities."))
    parser.add_argument("--mode", required=True, choices=MODES)
    parser.add_argument("--out", help=i18n_text("報告目錄（掃描時必填；--print-severity 不需要）",
                                              "report directory (required to scan; not with --print-severity)"))
    parser.add_argument("--changed", nargs="*", default=[],
                        help=i18n_text("gate 模式：PR 改到的檔案（repo 相對路徑）",
                                       "gate mode: files the PR changed (repo-relative)"))
    parser.add_argument("--picked", action="store_true",
                        help=i18n_text("只印出這次會掃的清單名稱（每行一個）後結束；不需要 trivy",
                                       "print the names of the manifests this run would scan, "
                                       "one per line, and exit; needs no trivy"))
    parser.add_argument("--print-severity", action="store_true",
                        help=i18n_text("只印出這個模式的嚴重度清單後結束",
                                       "print this mode's severity list and exit"))
    args = parser.parse_args(argv)
    if args.picked:
        for m in manifests_for(args.mode, args.changed):
            print(m.name)
        return EXIT_OK
    if args.print_severity:
        print((NIGHTLY_FILTER if args.mode == "nightly" else rp.SCAN_FILTER)["severity"])
        return EXIT_OK
    if args.out is None:
        parser.error("the following arguments are required: --out")
    try:
        summary = scan(args.mode, Path(args.out), args.changed)
    except CallerError as exc:
        print(f"❌ dependency scan could not run: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if summary["failed"]:
        print(f"❌ {len(summary['failed'])} manifest(s) could not be scanned — "
              "their findings are unknown, not zero", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if args.mode == "gate":
        hit = [r for r in summary["manifests"] if r["findings"]]
        if hit:
            for r in hit:
                print(f"❌ {r['path']}: {r['findings']} fixable {summary['severity']} finding(s) "
                      f"— see {r['report']}", file=sys.stderr)
            return EXIT_VIOLATION
        if not summary["manifests"]:
            print("   no dependency manifest changed — nothing to gate")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
