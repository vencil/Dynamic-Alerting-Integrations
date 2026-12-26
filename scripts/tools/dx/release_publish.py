#!/usr/bin/env python3
"""release_publish.py — the only way release.yaml writes to a registry or a GitHub Release (#3848).

The immutability check used to be a step of its own, with each publishing step
gated by an `if:` on its output. A gate beside the operation can be stepped
around (`|| true` on the check, a line continuation the guard does not read, a
promotion that writes one tag more than the check asked about), so the check
moved INTO the operation: each subcommand decides and then publishes, in one
process, and release.yaml calls nothing else that publishes
(tests/ops/test_release_immutable_wiring.py).

    image --image <registry>/<repo> --digest <candidate> --revision <commit>
          --tag <tag> [--tag latest] [--sign]
        Every tag except `latest` is checked (check_release_immutable.judge_image).
        All absent → scan EVERY platform of the candidate (#3898, below), then
        (with --sign) `cosign sign` the candidate digest and verify it, then
        `docker buildx imagetools create` one tag at a time, `latest` FIRST and
        the versioned tags LAST, each read back with `imagetools inspect`.
        Versioned last: a run that stops half way leaves the version absent, so
        a re-run publishes it (and moves `latest` again) — the other order
        would leave the version present and `latest` behind for good. All
        already published from <commit> → nothing is written, `latest` is not
        touched. Mixed, or published from anything else → violation.
        $GITHUB_OUTPUT gets `publish=` and `digest=` (the digest the version
        tag names after this run: the candidate, or the one already published).

        The scan (#3898). A multi-platform candidate is an image index; Trivy
        given an index scans ONE platform (the runner's, amd64) and says
        nothing about the rest, so the scan used to pass arm64 unseen. Here
        the index is read from the registry, and each platform manifest in it
        (attestations — `os: unknown` — are not images) is scanned by its OWN
        digest, from the registry (`--image-src remote`, never a daemon's
        copy). trivy is a registered engine (_lib_engine): each JSON report
        must name that digest and that os/arch, and its exit status must be
        the report's own verdict, or the scan is no evidence and the run is
        rc 2 with trivy's stderr. Any finding on any platform → violation,
        nothing signed or tagged. What counts as a finding is SCAN_FILTER.
        The workflow cannot configure the scan: trivy runs at the version
        toolchain/trivy.env pins (else rc 2), with every TRIVY_*
        variable and $GITHUB_TOKEN / $GH_TOKEN removed from its environment,
        in an empty working directory (no trivy.yaml / trivy-secret.yaml /
        .trivyignore is read), and with components/<image>/.trivyignore.yaml
        as its only ignore file, when that file exists.

    chart --tgz <packaged.tgz> --registry oci://<registry>/<path>
        check_release_immutable.judge_chart, then `helm push` only when absent,
        then the same judgement again: the registry must now hold exactly
        this package (a read-back, not helm's exit status alone).

    signing-check
        Signs and verifies a small file exactly as `assets` does. Run before a
        job publishes anything: signing works only in a real release run (the
        GitHub OIDC identity), and a version already pushed cannot be redone.

    assets --tag <git tag> --title <title> FILE...
        Uploads FILE..., SHA256SUMS (their hashes) and SHA256SUMS.sigstore.json
        (its cosign keyless signature, certificate and log proof), so one
        signature covers every file. verify_release.sh checks both.
        The GitHub Release's assets are never replaced (no `--clobber`): a
        re-run rebuilds archives whose bytes differ (mtimes), so a replaced
        asset would no longer match what was downloaded and checksummed.
        Release absent → created (`--generate-notes`). Of the names to upload:
        all present with `state: uploaded` → nothing uploaded; none present →
        all uploaded; some, or any not in state `uploaded` → violation
        (delete those with `gh release delete-asset`, then re-run).

Credentials for the registry read: $REGISTRY_USERNAME / $REGISTRY_PASSWORD
(see check_release_immutable). docker / helm / cosign use their own login.

Exit codes
    0  published, or nothing to publish
    1  violation — the version is published with other content, a platform
       of the candidate has a finding, or a Release holds part of the asset set
    2  could not decide or could not publish (registry or gh gave no usable
       answer, a command failed, a read-back did not match). Never a silent pass.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess  # nosec B404 — fixed argv, no shell
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK,
    EXIT_VIOLATION,
    EXIT_CALLER_ERROR,
)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
import _lib_engine  # noqa: E402
import check_release_immutable as immutable  # noqa: E402
from _lib_output import exit_on_output_write_error  # noqa: E402  (#3981)

CallerError, Violation = immutable.CallerError, immutable.Violation
NoAnswer = immutable.registry.NoAnswer

#: Tags that move by design; never checked, written before the versioned ones.
MUTABLE_TAGS = ("latest",)
_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}")
_IMAGE = re.compile(r"[a-z0-9.-]+(?::[0-9]+)?(?:/[a-z0-9._-]+)+")
_RELEASE_LIST_LIMIT = 1000

#: The subprocess seam (tests replace it).
RUN = subprocess.run


def _run(argv: List[str], timeout: float) -> str:
    """Run *argv*; its stdout. Anything but rc 0 is a CallerError."""
    try:
        proc = RUN(argv, capture_output=True, text=True, encoding="utf-8",  # nosec B603
                   errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CallerError(f"{' '.join(argv[:3])} failed to run: {exc}") from exc
    if proc.returncode != 0:
        raise CallerError(f"{' '.join(argv[:3])} exited {proc.returncode}: "
                          f"{(proc.stderr or '').strip()[-2000:]}")
    return proc.stdout or ""


# ── scan every platform of the candidate (#3898) ────────────────────────────

#: What counts as a finding — the one filter every CI scan of our images uses.
#: The release gate is where it decides something, so it is defined here;
#: tests/_trivy_contract.py re-exports it and holds the nightly and PR-time
#: trivy-action steps to it, so they keep predicting what blocks a release.
#: `ignore-unfixed` is a stance (see tests/_trivy_contract.py): the gate blocks
#: on what a rebuild or a bump can fix. Every key needs a flag in
#: _filter_flags(), or the scan refuses to run.
SCAN_FILTER: Dict[str, object] = {
    "severity": "CRITICAL,HIGH",
    "ignore-unfixed": True,
}

_REPO_ROOT = Path(_THIS_DIR).resolve().parents[2]
#: The Trivy pin (version + sha256 of the tarball) every trivy is installed
#: from — the dev container, the Makefile and CI (#5052).
TRIVY_PIN_FILE = _REPO_ROOT / "toolchain" / "trivy.env"
_TRIVY_PIN = re.compile(r"^TRIVY_VERSION=(\S+)\s*$", re.MULTILINE)
_SCAN_TIMEOUT = 1800.0
#: The platforms every image we release is built for — release.yaml's
#: `platforms:` on each build, held equal to this by
#: tests/ops/test_nightly_scan_platforms.py. A deployment of ours runs only
#: where our own images run, so these are also the platforms the nightly scan
#: covers for the third-party and customer-delivered images (#4657).
PLATFORMS: Tuple[str, ...] = ("linux/amd64", "linux/arm64")
#: An index entry with this os is an attestation (provenance / SBOM), not an image.
_ATTESTATION_OS = "unknown"
#: Removed from trivy's environment besides every TRIVY_*: with no docker
#: config, trivy 0.74 sends $GITHUB_TOKEN to ghcr.io as credentials (measured:
#: a public image then answers DENIED). The registry login is docker's.
_TRIVY_ENV_DROP = frozenset({"GITHUB_TOKEN", "GH_TOKEN"})


def _filter_flags(scan_filter: Optional[Dict[str, object]] = None) -> List[str]:
    """Trivy flags for *scan_filter* (default: SCAN_FILTER). The other filter
    a caller may pass is scan_dep_manifests.NIGHTLY_FILTER (#5009): the
    dependency report's, which is not a release prediction."""
    flags: List[str] = []
    for key, value in (SCAN_FILTER if scan_filter is None else scan_filter).items():
        if key == "severity" and isinstance(value, str) and value:
            flags += ["--severity", value]
        elif key == "ignore-unfixed" and value is True:
            flags.append("--ignore-unfixed")
        else:
            raise CallerError(f"scan filter {key}={value!r} has no trivy flag here")
    return flags


def _trivy(subcommand: str, args: List[str], workdir: str, timeout: float,
           expect: Optional[dict] = None):
    """trivy through _lib_engine, judged by its proof for *subcommand*; run in
    *workdir* (empty: no trivy.yaml / trivy-secret.yaml / .trivyignore to
    pick up), with no TRIVY_* and no GitHub token in its environment."""
    located = _lib_engine.locate("trivy")
    if isinstance(located, _lib_engine.NoVerdict):
        raise CallerError(located.message())
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("TRIVY_") and k not in _TRIVY_ENV_DROP}
    result = _lib_engine.run(located, subcommand, args, timeout=timeout, cwd=workdir,
                             env=env, expect=expect, no_stdin=True)
    if isinstance(result, _lib_engine.NoVerdict):
        raise CallerError(result.message())
    return result.data


def trivy_pin() -> str:
    try:
        found = _TRIVY_PIN.findall(TRIVY_PIN_FILE.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CallerError(f"cannot read the trivy pin {TRIVY_PIN_FILE}: {exc}") from exc
    if len(found) != 1:
        raise CallerError(f"{TRIVY_PIN_FILE} pins TRIVY_VERSION {len(found)} times, not once")
    return found[0]


def _check_trivy_version(workdir: str) -> str:
    want = trivy_pin()
    got = _trivy("version", ["--version"], workdir, timeout=120)
    if got != want:
        raise CallerError(f"trivy on PATH is {got}, not the pinned {want} — install it with "
                          f"{TRIVY_PIN_FILE.relative_to(_REPO_ROOT)}")
    return want


def platform_targets(image: str, digest: str, timeout: float) -> List[Tuple[Optional[str], str]]:
    """(platform, manifest digest) of every image the candidate *digest* stands
    for; platform None for a single-platform manifest."""
    repo, _ = immutable.repository(f"{image}@{digest}", timeout)
    found = repo.manifest(digest)
    if found is None:
        raise CallerError(f"{image}@{digest} is not in the registry — nothing to scan")
    return targets_of(image, found)


def targets_of(image: str, found: "immutable.registry.Manifest") -> List[Tuple[Optional[str], str]]:
    """platform_targets for a manifest already read (the nightly scan reads
    it once, with its own credentials: scan_image_platforms.py, #4657)."""
    digest = found.digest
    if found.media_type in immutable.IMAGE_TYPES:
        return [(None, digest)]
    if found.media_type not in immutable.INDEX_TYPES:
        raise CallerError(f"{image}@{digest} is {found.media_type}, not an image or an index")
    entries = found.document.get("manifests")
    if not isinstance(entries, list):
        raise CallerError(f"{image}@{digest}: image index has no `manifests` list")
    targets: List[Tuple[Optional[str], str]] = []
    for entry in entries:
        child = entry.get("digest") if isinstance(entry, dict) else None
        if not isinstance(child, str) or not immutable._DIGEST.fullmatch(child):
            raise CallerError(f"{image}@{digest}: index entry without a sha256 digest: {entry!r}")
        platform = entry.get("platform")
        if not isinstance(platform, dict) or not all(
                isinstance(platform.get(k), str) and platform[k] for k in ("os", "architecture")):
            raise CallerError(f"{image}@{digest}: index entry {child} has no os/architecture")
        if platform["os"] == _ATTESTATION_OS:
            continue
        targets.append((immutable._platform(entry), child))
    if not targets:
        raise CallerError(f"{image}@{digest}: the index lists no platform image")
    return targets


def scan_platform(image: str, platform: Optional[str], digest: str, workdir: str,
                  ignorefile: Optional[Path]) -> List[str]:
    """Scan one platform manifest by its digest; its findings. Unprovable → CallerError."""
    ref = f"{image}@{digest}"
    report = Path(workdir) / f"{digest.split(':', 1)[1]}.json"
    # --image-src remote: the registry's manifest, never a copy a daemon on the
    # runner holds (the da-tools smoke pulls the candidate before this runs).
    args = ["image", "--quiet", "--image-src", "remote", "--exit-code", "1", *_filter_flags(),
            "--format", "json", "--output", str(report)]
    if ignorefile is not None:
        args += ["--ignorefile", str(ignorefile)]
    try:
        return _trivy("image", [*args, ref], workdir, timeout=_SCAN_TIMEOUT,
                      expect={"output": str(report), "ref": ref, "platform": platform})
    except CallerError as exc:
        raise CallerError(f"{platform or 'single-platform manifest'} {ref}: {exc}") from exc


def scan_candidate(image: str, digest: str, timeout: float) -> None:
    """Scan every platform of the candidate; Violation if any has a finding."""
    targets = platform_targets(image, digest, timeout)
    ignorefile = _REPO_ROOT / "components" / image.rsplit("/", 1)[1] / ".trivyignore.yaml"
    ignore = ignorefile if ignorefile.is_file() else None
    with tempfile.TemporaryDirectory(prefix="release-scan-") as workdir:
        version = _check_trivy_version(workdir)
        print(f"   scanning {len(targets)} platform(s) of {image}@{digest} with trivy {version}"
              + (f", ignore file {ignore.relative_to(_REPO_ROOT)}" if ignore else ""))
        failed: Dict[str, List[str]] = {}
        for platform, child in targets:
            findings = scan_platform(image, platform, child, workdir, ignore)
            print(f"   {'✗' if findings else '✓'} {platform or 'single-platform manifest'} "
                  f"{child}: {len(findings)} finding(s)")
            for line in findings:
                print(f"       {line}")
            if findings:
                failed[platform or child] = findings
    if failed:
        raise Violation(f"{image}@{digest}: {sum(map(len, failed.values()))} fixable "
                        f"{SCAN_FILTER['severity']} finding(s) on {', '.join(sorted(failed))} "
                        f"— nothing is signed or tagged")


# ── signing (cosign keyless; docs/internal/release-signing-runbook.md) ──────

CHECKSUMS = "SHA256SUMS"
BUNDLE = CHECKSUMS + ".sigstore.json"
_OIDC_ISSUER = "https://token.actions.githubusercontent.com"


def _identity() -> List[str]:
    """What a customer verifies with: this repository's release.yaml, at this tag."""
    ref = os.environ.get("GITHUB_REF", "")
    if not ref.startswith("refs/tags/"):
        raise CallerError(f"signing needs a tag run of release.yaml; $GITHUB_REF is {ref!r}")
    return ["--certificate-identity",
            f"https://github.com/{GITHUB_REPO}/.github/workflows/release.yaml@{ref}",
            "--certificate-oidc-issuer", _OIDC_ISSUER]


def sign_file(path: Path, bundle: Path, sign_with: Tuple[str, ...] = (),
              verify_with: Optional[Tuple[str, ...]] = None) -> None:
    """Sign *path* into *bundle* and verify the result. The two flag tuples are
    how the tests use a local key; a release uses neither (keyless)."""
    verify = _identity() if verify_with is None else list(verify_with)
    _run(["cosign", "sign-blob", "--yes", *sign_with, "--bundle", str(bundle), str(path)],
         timeout=600)
    _run(["cosign", "verify-blob", *verify, "--bundle", str(bundle), str(path)], timeout=600)


def check_signing() -> immutable.Decision:
    with tempfile.TemporaryDirectory(prefix="signing-check-") as workdir:
        probe = Path(workdir) / "probe"
        probe.write_text("signing check\n", encoding="utf-8", newline="\n")
        sign_file(probe, Path(workdir) / "probe.sigstore.json")
    return immutable.Decision(False, "signing works: a probe file was signed and verified")


def write_checksums(paths: List[Path], out: Path) -> None:
    lines = []
    for path in sorted(paths, key=lambda p: p.name):
        with path.open("rb") as fh:
            lines.append(f"{hashlib.file_digest(fh, 'sha256').hexdigest()}  {path.name}\n")
    out.write_text("".join(lines), encoding="utf-8", newline="\n")


# ── image ───────────────────────────────────────────────────────────────────


def publish_image(image: str, digest: str, revision: str, tags: List[str], sign: bool,
                  timeout: float) -> immutable.Decision:
    if not _IMAGE.fullmatch(image):
        raise CallerError(f"--image {image!r} is not <registry>/<repository> (no tag, no digest)")
    bad = [t for t in tags if not _TAG.fullmatch(t)]
    if bad or len(set(tags)) != len(tags):
        raise CallerError(f"--tag values must be distinct tags: {tags}")
    versioned = [t for t in tags if t not in MUTABLE_TAGS]
    if not versioned:
        raise CallerError("at least one --tag other than `latest` is required: "
                          "it is the version this run publishes")
    decisions = [immutable.decide_image(f"{image}:{t}", revision, digest, timeout)
                 for t in versioned]
    for d in decisions:
        print(f"   {'publish' if d.publish else 'skip'}: {d.message}")
    if all(not d.publish for d in decisions):
        digests = {d.digest for d in decisions}
        if len(digests) != 1:
            raise Violation(f"{image}: {', '.join(versioned)} are published on different "
                            f"digests {sorted(digests)}")
        return immutable.Decision(False, f"{image}: already published from {revision}; "
                                         f"nothing written, `latest` not moved", digests.pop())
    if any(not d.publish for d in decisions):
        raise Violation(f"{image}: some of {versioned} are already published and some are "
                        f"not — a version is published whole or not at all; ship a new version")
    scan_candidate(image, digest, timeout)
    if sign:
        verify = _identity()
        print(_run(["cosign", "sign", "--yes", f"{image}@{digest}"], timeout=600), end="")
        _run(["cosign", "verify", *verify, f"{image}@{digest}"], timeout=600)
    ordered = [t for t in tags if t in MUTABLE_TAGS] + versioned
    for tag in ordered:
        print(_run(["docker", "buildx", "imagetools", "create", "--tag", f"{image}:{tag}",
                    f"{image}@{digest}"], timeout=600), end="")
        got = _run(["docker", "buildx", "imagetools", "inspect", f"{image}:{tag}",
                    "--format", "{{.Manifest.Digest}}"], timeout=120).strip()
        if got != digest:
            raise CallerError(f"{image}:{tag} reads back as {got!r}, not {digest}")
        print(f"✓ {image}:{tag} -> {digest}")
    return immutable.Decision(True, f"{image}: published {', '.join(ordered)} at {digest}", digest)


# ── chart ───────────────────────────────────────────────────────────────────


def _helm_push(tgz: str, oci_registry: str) -> str:
    """`helm push`, through _lib_engine (helm is a registered engine)."""
    located = _lib_engine.locate("helm")
    if isinstance(located, _lib_engine.NoVerdict):
        raise CallerError(located.message())
    result = _lib_engine.run(located, "push", ["push", tgz, oci_registry], timeout=600)
    if isinstance(result, _lib_engine.NoVerdict):
        raise CallerError(result.message())
    return result.data


#: The seam the tests replace.
HELM_PUSH = _helm_push


def publish_chart(tgz: str, oci_registry: str, timeout: float) -> immutable.Decision:
    decision = immutable.decide_chart(tgz, oci_registry, timeout)
    if not decision.publish:
        return decision
    print(HELM_PUSH(tgz, oci_registry), end="")
    # Read back: the registry must now hold exactly this package.
    after = immutable.decide_chart(tgz, oci_registry, timeout)
    if after.publish:
        raise CallerError(f"helm push exited 0 but the registry still has no {tgz}")
    print(f"✓ read back: {after.message}")
    return decision


# ── GitHub Release assets ───────────────────────────────────────────────────


def _json(text: str, what: str):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise CallerError(f"{what} did not answer JSON: {exc}") from exc


def publish_assets(tag: str, title: str, files: List[str]) -> immutable.Decision:
    paths = [Path(f) for f in files]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise CallerError(f"not files: {missing}")
    names = [p.name for p in paths] + [CHECKSUMS, BUNDLE]
    if len(set(names)) != len(names):
        raise CallerError(f"two files share a name: {sorted(n for n in names if names.count(n) > 1)}")
    listed = _json(_run(["gh", "release", "list", "--limit", str(_RELEASE_LIST_LIMIT),
                         "--json", "tagName"], timeout=120), "gh release list")
    if not isinstance(listed, list) or len(listed) >= _RELEASE_LIST_LIMIT:
        raise CallerError(f"gh release list answered {type(listed).__name__} of "
                          f"{len(listed) if isinstance(listed, list) else '?'} — cannot tell "
                          f"whether {tag} exists")
    exists = any(isinstance(r, dict) and r.get("tagName") == tag for r in listed)
    if exists:
        view = _json(_run(["gh", "release", "view", tag, "--json", "assets"], timeout=120),
                     "gh release view")
        assets = view.get("assets") if isinstance(view, dict) else None
        if not isinstance(assets, list):
            raise CallerError(f"gh release view {tag} has no assets list")
        # Only an asset whose upload completed counts; `state` is in gh's
        # asset JSON (verified on this repo's releases: "uploaded"). One still
        # "starter" (an interrupted upload) leaves the set partial.
        present = {a.get("name") for a in assets if isinstance(a, dict)}
        stale = sorted(a.get("name") for a in assets if isinstance(a, dict)
                       and a.get("name") in names and a.get("state") != "uploaded")
        if stale:
            raise Violation(f"Release {tag}: {stale} are not fully uploaded (state is not "
                            f"`uploaded`) — delete them (gh release delete-asset {tag} "
                            f"<name> -R {GITHUB_REPO}), then re-run.")
    else:
        present = set()
    have = sorted(set(names) & present)
    if len(have) == len(names):
        return immutable.Decision(False, f"Release {tag} already has all {len(names)} assets; "
                                         f"none replaced")
    if have:
        lacking = sorted(set(names) - present)
        raise Violation(
            f"Release {tag} holds {len(have)} of the {len(names)} assets (present: {have}; "
            f"missing: {lacking}). Assets are never replaced, and a partial set cannot be "
            f"completed from a rebuild whose bytes differ: delete the present ones "
            f"(gh release delete-asset {tag} <name> -R {GITHUB_REPO}), then re-run.")
    with tempfile.TemporaryDirectory(prefix="release-assets-") as workdir:
        sums, bundle = Path(workdir) / CHECKSUMS, Path(workdir) / BUNDLE
        write_checksums(paths, sums)
        sign_file(sums, bundle)
        if not exists:
            print(_run(["gh", "release", "create", tag, "--title", title, "--generate-notes"],
                       timeout=120), end="")
        print(_run(["gh", "release", "upload", tag, *map(str, [*paths, sums, bundle])],
                   timeout=1800), end="")
    return immutable.Decision(True, f"Release {tag}: uploaded {len(names)} assets")


# ── CLI ─────────────────────────────────────────────────────────────────────


# #3981: the decision goes to $GITHUB_OUTPUT through immutable.write_output,
# the operator entry; an unwritable one is rc 2, one line.
@exit_on_output_write_error
def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "release.yaml 唯一的發布入口：先確認版號不可變，再發布映像、chart 或 Release 資產。",
        "release.yaml's only way to publish: check the version is immutable, then "
        "publish the image, the chart or the Release assets."))
    parser.add_argument("--timeout", type=float, default=30.0,
                        help=i18n_text("每個 registry 請求的逾時秒數", "seconds per registry request"))
    sub = parser.add_subparsers(dest="command", required=True)
    image = sub.add_parser("image")
    image.add_argument("--image", required=True)
    image.add_argument("--digest", required=True)
    image.add_argument("--revision", required=True)
    image.add_argument("--tag", action="append", required=True)
    image.add_argument("--sign", action="store_true")
    chart = sub.add_parser("chart")
    chart.add_argument("--tgz", required=True)
    chart.add_argument("--registry", required=True)
    sub.add_parser("signing-check")
    assets = sub.add_parser("assets")
    assets.add_argument("--tag", required=True)
    assets.add_argument("--title", required=True)
    assets.add_argument("files", nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "image":
            if not immutable._DIGEST.fullmatch(args.digest):
                raise CallerError(f"--digest {args.digest!r} is not sha256:<hex>")
            decision = publish_image(args.image, args.digest, args.revision, args.tag,
                                     args.sign, args.timeout)
            outputs = {"digest": decision.digest}
        elif args.command == "chart":
            decision, outputs = publish_chart(args.tgz, args.registry, args.timeout), {}
        elif args.command == "signing-check":
            decision, outputs = check_signing(), {}
        else:
            decision, outputs = publish_assets(args.tag, args.title, args.files), {}
    except CallerError as exc:
        print(f"❌ release publish could not run: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except NoAnswer as exc:
        print(f"❌ release publish got no answer from the registry: {exc}", file=sys.stderr)
        print("   This is 'could not ask', not 'not published' — nothing was published.",
              file=sys.stderr)
        return EXIT_CALLER_ERROR
    except Violation as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return EXIT_VIOLATION
    immutable.write_output(publish="true" if decision.publish else "false", **outputs)
    label = ("✅ ok" if args.command == "signing-check"
             else "✅ published" if decision.publish else "⏭️  skipped")
    print(f"{label}: {decision.message}")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
