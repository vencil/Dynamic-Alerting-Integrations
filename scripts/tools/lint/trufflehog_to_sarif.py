#!/usr/bin/env python3
"""trufflehog_to_sarif.py — convert trufflehog JSON findings to SARIF 2.1.0
and apply the L2 verified/unverified merge-block policy (#445 AC ii).

Why this exists
---------------
trufflehog has no native SARIF output (only JSON + a GitHub-Actions
annotation format). The L2 server-side scan (`secret-scan.yml`) needs
SARIF to feed GitHub Code Scanning (Security tab + alert history), so
this converter bridges the gap.

It also owns the verified/unverified POLICY so the workflow doesn't
have to hand-roll jq:

  - A "verified" finding (trufflehog confirmed the credential is live)
    → SARIF level `error` AND this script exits 1 → the workflow step
    fails → PR merge blocked. This is the L2 hard gate.
  - An "unverified" / "unknown" finding (regex/entropy match, but the
    live-check either was not attempted or failed) → SARIF level
    `warning`, script still exits 0 → surfaced in Code Scanning but
    does NOT block the PR.

Input format
------------
trufflehog `--json` emits NEWLINE-DELIMITED JSON (one finding object
per line), NOT a single JSON array. Non-JSON lines (should not occur
with `--json`, but defensive) are skipped with a stderr note.

Each finding object of interest carries:
  DetectorName       — e.g. "AWS", "GitHubToken"  → SARIF ruleId
  Verified           — bool                       → policy + level
  VerificationError  — present when a live-check was attempted+failed
  SourceMetadata.Data.{Git,Filesystem,...}.{file,line,commit}

Alert identity
--------------
A finding sits in a fixed old commit, but upload-sarif, given no fingerprint,
hashes the CURRENT checkout's text around that line number: editing the file
gave an already dismissed finding a new alert (#5250). So each result carries
its own `partialFingerprints.primaryLocationLineHash`, derived from where the
finding is (detector, commit, file, line) and never from the matched value.

Usage
-----
  trufflehog_to_sarif.py --input findings.json --output results.sarif
  trufflehog_to_sarif.py --input findings.json --output results.sarif \\
      --tool-version 3.95.3 --scan-mode pr

Exit codes
----------
  0 — converted OK; no VERIFIED findings (PR may proceed; unverified
      findings, if any, are warnings only)
  1 — converted OK; at least one VERIFIED finding → block the PR
  2 — usage / IO error (input missing, output unwritable)

Issue #445 AC ii — L2 layer of the L0/L1/L2/L3 multi-layer.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR,
    EXIT_OK,
    EXIT_VIOLATION,
    json_file_text,
)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_output import exit_on_output_write_error, write_repo_artifact  # noqa: E402  (#1789; #3981)
from _lib_validation import artifact_file_type  # noqa: E402  (#3981)

SARIF_SCHEMA = "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json"
SARIF_VERSION = "2.1.0"

# Descriptive aliases over the shared 0/1/2 contract (#452 _lib_exitcodes).
# EXIT_OK is re-exported as-is; the other two name this tool's specific
# semantics for the same codes.
EXIT_VERIFIED_FINDING = EXIT_VIOLATION  # >=1 verified secret → block the PR
EXIT_USAGE = EXIT_CALLER_ERROR          # input missing (an unwritable
                                        # --output takes the same code
                                        # through _lib_io, #1789)


def _extract_location(finding: dict[str, Any]) -> tuple[str, int]:
    """Pull (file_path, line) out of a trufflehog finding.

    trufflehog nests location data under SourceMetadata.Data.<SourceType>,
    where SourceType is Git / Filesystem / Github / etc. — each with a
    slightly different shape. Probe the known shapes; fall back to a
    sentinel so a schema surprise degrades to a still-valid SARIF result
    rather than a crash.
    """
    meta = (finding.get("SourceMetadata") or {}).get("Data") or {}
    # meta is e.g. {"Git": {"file": "...", "line": 12, "commit": "..."}}
    for payload in meta.values():
        if not isinstance(payload, dict):
            continue
        file_path = payload.get("file") or payload.get("Filename") or ""
        line = payload.get("line") or payload.get("Line") or 0
        if file_path:
            try:
                line_int = int(line)
            except (TypeError, ValueError):
                line_int = 0
            # SARIF region.startLine must be >= 1.
            return file_path, max(line_int, 1)
    return "<unknown>", 1


def _origin(finding: dict[str, Any]) -> tuple[str, str, str]:
    """(commit, file, line) exactly as trufflehog reports them, "" when absent.

    Unlike `_extract_location` nothing is clamped or replaced by a sentinel: a
    match in a commit message has no file, and there the line is all that tells
    two matches in one commit apart.
    """
    meta = (finding.get("SourceMetadata") or {}).get("Data") or {}
    for payload in meta.values():
        if isinstance(payload, dict):
            return (
                str(payload.get("commit") or ""),
                str(payload.get("file") or payload.get("Filename") or ""),
                str(payload.get("line") or payload.get("Line") or ""),
            )
    return "", "", ""


def _fingerprint(detector: str, origin: tuple[str, str, str], nth: int) -> str:
    """The alert identity of the nth finding of `detector` at `origin`.

    ⛔ Location only. The SARIF is readable by everyone who can read Code
    Scanning, and a hash of a low-entropy secret is that secret.
    `:nth` keeps two matches on one line two alerts (upload-sarif's own
    `<hash>:<n>` shape). Changing this format renumbers every alert once and
    reopens the dismissed ones.
    """
    key = "\0".join((detector, *origin)).encode("utf-8", "backslashreplace")
    return f"{hashlib.sha256(key).hexdigest()}:{nth}"


def _fingerprints(findings: list[dict[str, Any]]) -> list[str]:
    """One fingerprint per finding, in input order.

    trufflehog's output order varies between runs, so matches sharing an origin
    are numbered in order of their value: numbered as they arrive, two of them
    could swap identities and a real secret land on the dismissed alert.
    """
    keys = [(f.get("DetectorName") or "UnknownDetector", _origin(f)) for f in findings]
    by_value = sorted(range(len(findings)), key=lambda i: (
        str(findings[i].get("Raw")), str(findings[i].get("RawV2"))))
    seen: Counter[tuple[str, tuple[str, str, str]]] = Counter()
    out = [""] * len(findings)
    for i in by_value:
        seen[keys[i]] += 1
        out[i] = _fingerprint(*keys[i], seen[keys[i]])
    return out


def _classify(finding: dict[str, Any]) -> str:
    """Return 'verified' or 'unverified' for a finding.

    trufflehog has 3 internal states (verified / unverified / unknown);
    the #445 AC ii policy is 2-bucket: only a confirmed-live credential
    (Verified == true) blocks. Everything else is a warning.
    """
    return "verified" if finding.get("Verified") is True else "unverified"


def convert(findings: list[dict[str, Any]], tool_version: str) -> tuple[dict[str, Any], int]:
    """Build a SARIF document from trufflehog findings.

    Returns (sarif_dict, verified_count).
    """
    results: list[dict[str, Any]] = []
    rule_ids: dict[str, None] = {}  # ordered set of detector names
    verified_count = 0

    for finding, fingerprint in zip(findings, _fingerprints(findings)):
        detector = finding.get("DetectorName") or "UnknownDetector"
        rule_ids.setdefault(detector, None)
        kind = _classify(finding)
        if kind == "verified":
            verified_count += 1
            level = "error"
            verdict = "VERIFIED — credential confirmed live"
        else:
            level = "warning"
            verr = finding.get("VerificationError")
            verdict = (
                "unverified — live-check failed/errored"
                if verr
                else "unverified — no live-check performed"
            )

        file_path, line = _extract_location(finding)
        commit, origin_file, origin_line = _origin(finding)
        # No file: trufflehog also scans each commit's own text (author,
        # committer, message), and `<unknown>:1` alone says nothing about where.
        where = (
            f"In the message or author data of commit {commit}, not in a file "
            f"(line {origin_line or '?'} of that text). "
            if commit and not origin_file else ""
        )
        results.append({
            "ruleId": detector,
            "level": level,
            "message": {
                "text": f"Potential {detector} secret ({verdict}). "
                        f"{where}"
                        f"Rotate first if real — see "
                        f"docs/internal/secret-leak-remediation-sop.md."
            },
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": file_path},
                    "region": {"startLine": line},
                },
            }],
            "partialFingerprints": {"primaryLocationLineHash": fingerprint},
        })

    sarif = {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [{
            "tool": {
                "driver": {
                    "name": "TruffleHog",
                    "informationUri": "https://github.com/trufflesecurity/trufflehog",
                    "version": tool_version,
                    "rules": [
                        {
                            "id": rid,
                            "name": rid,
                            "shortDescription": {"text": f"{rid} secret detector"},
                        }
                        for rid in rule_ids
                    ],
                },
            },
            "results": results,
        }],
    }
    return sarif, verified_count


def parse_ndjson(raw: str) -> list[dict[str, Any]]:
    """Parse trufflehog's newline-delimited JSON. Skip blank / non-JSON
    lines defensively (with a stderr note) rather than aborting — a
    stray log line must not sink the whole conversion."""
    findings: list[dict[str, Any]] = []
    for lineno, line in enumerate(raw.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            print(f"  skip: line {lineno} is not JSON ({line[:60]}...)",
                  file=sys.stderr)
            continue
        if isinstance(obj, dict):
            findings.append(obj)
    return findings


@exit_on_output_write_error
def main() -> int:
    parser = ToolArgumentParser(
        description="Convert trufflehog JSON findings to SARIF 2.1.0 (#445 AC ii).",
    )
    parser.add_argument("--input", required=True,
                        help="trufflehog --json output file (NDJSON)")
    # #3981: an artifact — upload-sarif loads the file whole — so it is
    # replaced whole, never a stream: `-` is refused.
    parser.add_argument("--output", required=True, type=artifact_file_type(),
                        help="SARIF file to write")
    parser.add_argument("--tool-version", default="unknown",
                        help="trufflehog version string for the SARIF tool.driver")
    parser.add_argument("--scan-mode", default="pr", choices=["pr", "full"],
                        help="pr (diff scan) or full (nightly) — affects only the summary text")
    args = parser.parse_args()

    in_path = Path(args.input)
    if not in_path.is_file():
        print(f"❌ input file not found: {in_path}", file=sys.stderr)
        return EXIT_USAGE

    findings = parse_ndjson(in_path.read_text(encoding="utf-8", errors="replace"))
    sarif, verified_count = convert(findings, args.tool_version)

    # #3981 (owner 2026-11-28): an artifact — `upload-sarif` loads it whole
    # (EXTERNAL_READERS) — so it is replaced atomically: a failed run leaves
    # no half a SARIF to upload. Same bytes; 0600, as before (it lists secret
    # findings; the upload step runs as the same user). A failure is the one
    # line every tool prints, via the decorator on `main` (rc 2).
    write_repo_artifact(args.output,
                        json_file_text(sarif, flag="--output"),
                        flag="--output", mode=0o600)

    total = len(findings)
    unverified_count = total - verified_count
    print(f"▸ trufflehog {args.scan_mode}-scan: {total} finding(s) "
          f"— {verified_count} verified, {unverified_count} unverified")
    print(f"  SARIF written: {args.output}")

    if verified_count > 0:
        print(
            f"❌ {verified_count} VERIFIED secret(s) — blocking.\n"
            "   This is a confirmed-live credential. Follow the SOP NOW:\n"
            "   docs/internal/secret-leak-remediation-sop.md — ROTATE FIRST.",
            file=sys.stderr,
        )
        return EXIT_VERIFIED_FINDING

    if unverified_count > 0:
        print(f"⚠️  {unverified_count} unverified finding(s) — surfaced in "
              "Code Scanning as warnings, NOT blocking this PR. Review them; "
              "add `.trufflehogignore` / `# trufflehog:ignore` if false positive.")
    else:
        print("✅ no secrets detected.")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
