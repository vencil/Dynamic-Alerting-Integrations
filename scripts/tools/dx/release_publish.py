#!/usr/bin/env python3
"""release_publish.py — the only thing in release.yaml that publishes (ADR-505).

A release is built, scanned and installed on a kind cluster by jobs that can
write nothing but a `candidate-…` image tag. What they made reaches the one
publishing job as files, and this decides from those files:

    <dir>/digests/<image>      one line, sha256:…, written by `scan`
    <dir>/charts/<name>-<version>.tgz
    <dir>/assets/*             uploaded to the GitHub Release

    scan --image <name> --digest <candidate> --out <dir>
        Scan EVERY platform of the candidate (#3898), then write its digest
        file. That file is the only way an image reaches `publish`, so a
        candidate with a finding, or one nobody scanned, cannot be published.

    pin-charts --digests <dir>
        Write every image's digest into every chart's Chart.yaml as an
        annotation (`release.dynamic-alerting.io/<image>`). The templates use
        it for a first-party image left at the chart's own version, so the
        chart runs exactly the bytes that were scanned, whatever happens to the tag.

    publish --version <YYYY.M.N> --revision <commit> --dir <dir>
        In this order; the version exists for a user only at the last step:
          1. the set is complete, the version is newer than every release, and
             each of the eight names is either absent or already holds exactly
             these bytes (a re-run of the job after it stopped half way), and
             main still has the workflow files of this commit
          2. sign and verify a probe file, so broken signing stops here
          3. images: sign the digest, then write the version tag, read back
          4. charts: push, read back, sign the digest
          5. release.json (version, commit, every digest) and SHA256SUMS over
             every asset, signed once
          6. a draft Release with all of it
          7. `latest` on every image
          8. publish the draft: GitHub creates the git tag on the commit
        A version already released is left alone (rc 0). One that stopped half
        way and was overtaken by a newer release is refused, so `latest` never
        moves back. A new run never reuses such a number (release_plan.py).

The scan. A multi-platform candidate is an image index; Trivy given an index
scans ONE platform (the runner's, amd64) and says nothing about the rest. Here
the index is read from the registry, and each platform manifest in it
(attestations — `os: unknown` — are not images) is scanned by its OWN digest,
from the registry (`--image-src remote`, never a daemon's copy). trivy is a
registered engine (_lib_engine): each JSON report must name that digest and
that os/arch, and its exit status must be the report's own verdict, or the
scan is no evidence and the run is rc 2. What counts as a finding is
SCAN_FILTER. The workflow cannot configure the scan: trivy runs at the version
toolchain/trivy.env pins (else rc 2), with every TRIVY_* variable and
$GITHUB_TOKEN / $GH_TOKEN removed from its environment, in an empty working
directory, and with components/<image>/.trivyignore.yaml as its only ignore
file, when that file exists.

Credentials for the registry read: $REGISTRY_USERNAME / $REGISTRY_PASSWORD,
used only once the anonymous read is refused (_lib_registry). docker, helm,
cosign and gh use their own login.

Exit codes
    0  done, or this version is already released
    1  violation — a finding, an incomplete set, a name that holds other
       bytes, or a newer release exists
    2  could not decide or could not publish (no usable answer, a command
       failed, a read-back did not match). Never a silent pass.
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
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK,
    EXIT_VIOLATION,
    EXIT_CALLER_ERROR,
    encode_json,
)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import try_utf8_stdout, workflow_command  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
import _lib_engine  # noqa: E402
import _lib_registry as registry  # noqa: E402
from _lib_output import (  # noqa: E402  (#3981)
    ensure_dir, exit_on_output_write_error, write_operator_output, write_repo_artifacts)
from stamp_release import VERSION_RE  # noqa: E402

#: What one release publishes, all at one version (ADR-504).
IMAGES = ("threshold-exporter", "da-tools", "da-portal", "tenant-api", "recipe-preview")
CHARTS = ("threshold-exporter", "da-portal", "tenant-api", "rule-packs")
REGISTRY = "ghcr.io/vencil"
CHART_REGISTRY = f"{REGISTRY}/charts"
#: Chart.yaml annotation prefix; helm/*/templates/_helpers.tpl reads it.
DIGEST_ANNOTATION = "release.dynamic-alerting.io/"
CHART_LAYER = "application/vnd.cncf.helm.chart.content.v1.tar+gzip"
INDEX_TYPES = frozenset({
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
})
IMAGE_TYPES = frozenset({
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
})
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
_COMMIT_RE = re.compile(r"[0-9a-f]{40}")

#: The HTTP seam (_lib_registry.Transport); None → the library's urllib one.
TRANSPORT = None
#: The subprocess seam (tests replace it).
RUN = subprocess.run


class CallerError(Exception):
    """Something that could not be read or done — rc 2, never a decision."""


class Violation(Exception):
    """Must not be published — rc 1."""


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


def _platform(entry: dict) -> str:
    p = entry.get("platform") if isinstance(entry.get("platform"), dict) else {}
    return "/".join(str(p[k]) for k in ("os", "architecture", "variant") if p.get(k)) or "<no platform>"


def _credentials() -> Optional[registry.Credentials]:
    user, password = os.environ.get("REGISTRY_USERNAME", ""), os.environ.get("REGISTRY_PASSWORD", "")
    if bool(user) != bool(password):
        raise CallerError("set both REGISTRY_USERNAME and REGISTRY_PASSWORD, or neither")
    return registry.Credentials(user, password) if user else None


def repository(ref: str, timeout: float) -> tuple:
    """(Repository, reference) for *ref*, with $REGISTRY_* credentials."""
    kwargs = {"transport": TRANSPORT} if TRANSPORT is not None else {}
    try:
        return registry.Repository.of(ref, timeout=timeout, credentials=_credentials(), **kwargs)
    except registry.InvalidRef as exc:
        raise CallerError(str(exc)) from exc


def published_names(version: str) -> Dict[str, str]:
    """What a release writes at *version*: name → registry reference."""
    return {**{name: f"{REGISTRY}/{name}:v{version}" for name in IMAGES},
            **{f"charts/{name}": f"{CHART_REGISTRY}/{name}:{version}" for name in CHARTS}}


def manifest_at(ref: str, timeout: float) -> Optional[registry.Manifest]:
    """The manifest *ref* names now; None when the registry has none."""
    repo, reference = repository(ref, timeout)
    return repo.manifest(reference)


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
    repo, _ = repository(f"{image}@{digest}", timeout)
    found = repo.manifest(digest)
    if found is None:
        raise CallerError(f"{image}@{digest} is not in the registry — nothing to scan")
    return targets_of(image, found)


def targets_of(image: str, found: "registry.Manifest") -> List[Tuple[Optional[str], str]]:
    """platform_targets for a manifest already read (the nightly scan reads
    it once, with its own credentials: scan_image_platforms.py, #4657)."""
    digest = found.digest
    if found.media_type in IMAGE_TYPES:
        return [(None, digest)]
    if found.media_type not in INDEX_TYPES:
        raise CallerError(f"{image}@{digest} is {found.media_type}, not an image or an index")
    entries = found.document.get("manifests")
    if not isinstance(entries, list):
        raise CallerError(f"{image}@{digest}: image index has no `manifests` list")
    targets: List[Tuple[Optional[str], str]] = []
    for entry in entries:
        child = entry.get("digest") if isinstance(entry, dict) else None
        if not isinstance(child, str) or not DIGEST_RE.fullmatch(child):
            raise CallerError(f"{image}@{digest}: index entry without a sha256 digest: {entry!r}")
        platform = entry.get("platform")
        if not isinstance(platform, dict) or not all(
                isinstance(platform.get(k), str) and platform[k] for k in ("os", "architecture")):
            raise CallerError(f"{image}@{digest}: index entry {child} has no os/architecture")
        if platform["os"] == _ATTESTATION_OS:
            continue
        targets.append((_platform(entry), child))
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
MANIFEST = "release.json"
#: Written by release_notes.py, next to its notes.md.
CHANGES = "CHANGES.md"
_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
RELEASE_REF = "refs/heads/main"
IDENTITY = f"https://github.com/{GITHUB_REPO}/.github/workflows/release.yaml@{RELEASE_REF}"


def _identity() -> List[str]:
    """What a customer verifies with: this repository's release.yaml on main."""
    return ["--certificate-identity", IDENTITY, "--certificate-oidc-issuer", _OIDC_ISSUER]


def sign_file(path: Path, bundle: Path, sign_with: Tuple[str, ...] = (),
              verify_with: Optional[Tuple[str, ...]] = None) -> None:
    """Sign *path* into *bundle* and verify the result. The two flag tuples are
    how the tests use a local key; a release uses neither (keyless)."""
    verify = _identity() if verify_with is None else list(verify_with)
    _run(["cosign", "sign-blob", "--yes", *sign_with, "--bundle", str(bundle), str(path)],
         timeout=600)
    _run(["cosign", "verify-blob", *verify, "--bundle", str(bundle), str(path)], timeout=600)


def sign_digest(ref: str) -> None:
    """Sign what *ref* (…@sha256:…) names in the registry, and verify it."""
    _run(["cosign", "sign", "--yes", ref], timeout=600)
    _run(["cosign", "verify", *_identity(), ref], timeout=600)


def write_checksums(paths: List[Path], out: Path) -> None:
    lines = []
    for path in sorted(paths, key=lambda p: p.name):
        with path.open("rb") as fh:
            lines.append(f"{hashlib.file_digest(fh, 'sha256').hexdigest()}  {path.name}\n")
    out.write_text("".join(lines), encoding="utf-8", newline="\n")


# ── digests: scan → pin-charts → publish ────────────────────────────────────


def scan(name: str, digest: str, out: Path, timeout: float) -> str:
    if not DIGEST_RE.fullmatch(digest):
        raise CallerError(f"--digest {digest!r} is not sha256:<hex>")
    scan_candidate(f"{REGISTRY}/{name}", digest, timeout)
    ensure_dir(out, flag="--out")
    write_operator_output(out / name, digest + "\n", flag="--out")
    return f"{name}: every platform scanned, digest {digest}"


def read_digests(directory: Path) -> Dict[str, str]:
    """image → digest for exactly IMAGES; anything missing or extra → Violation."""
    try:
        found = {p.name: p.read_text(encoding="utf-8").strip() for p in directory.iterdir()}
    except OSError as exc:
        raise CallerError(f"cannot read the digests in {directory}: {exc}") from exc
    if set(found) != set(IMAGES):
        raise Violation(f"{directory} holds digests for {sorted(found)}, a release is "
                        f"{sorted(IMAGES)}")
    bad = {k: v for k, v in found.items() if not DIGEST_RE.fullmatch(v)}
    if bad:
        raise CallerError(f"not digests: {bad}")
    return found


def pin_charts(digests: Dict[str, str], root: Path) -> str:
    """Append the digests to each chart's Chart.yaml as annotations."""
    writes = []
    for chart in CHARTS:
        path = root / "helm" / chart / "Chart.yaml"
        text = path.read_text(encoding="utf-8")
        if re.search(r"^annotations:", text, re.MULTILINE):
            raise CallerError(f"{path} already has annotations: this tree was pinned already, "
                              "or the chart gained its own and this must learn to merge")
        block = "".join(f'  {DIGEST_ANNOTATION}{image}: "{digests[image]}"\n' for image in IMAGES)
        writes.append((path, text.rstrip("\n") + "\nannotations:\n" + block))
    write_repo_artifacts(writes)
    return f"pinned {len(IMAGES)} digests in {', '.join(CHARTS)}"


# ── publish ─────────────────────────────────────────────────────────────────


def _json(text: str, what: str):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise CallerError(f"{what} did not answer JSON: {exc}") from exc


def order(version: str) -> List[int]:
    return [int(n) for n in version.split(".")]


def released_versions() -> Dict[str, str]:
    """version → commit of every date-versioned git tag on origin. The tag is
    created by publishing the Release, so a tag is a finished release."""
    out = _run(["git", "ls-remote", "--tags", "origin", "refs/tags/v20*"], timeout=120)
    found: Dict[str, str] = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        peeled = ref.endswith("^{}")
        version = ref.removeprefix("refs/tags/v").removesuffix("^{}")
        if VERSION_RE.fullmatch(version) and (peeled or version not in found):
            found[version] = sha
    return found


def main_head() -> str:
    """The commit main is on now."""
    out = _run(["git", "ls-remote", "origin", RELEASE_REF], timeout=120).split()
    if len(out) != 2 or out[1] != RELEASE_REF or not _COMMIT_RE.fullmatch(out[0]):
        raise CallerError(f"git ls-remote did not answer one commit for {RELEASE_REF}")
    return out[0]


def _workflows_tree(revision: str) -> str:
    shown = _json(_run(["gh", "api", f"repos/{GITHUB_REPO}/contents/.github?ref={revision}"],
                       timeout=120), "gh api contents")
    found = [x.get("sha") for x in shown if isinstance(x, dict) and x.get("name") == "workflows"
             and x.get("type") == "dir"] if isinstance(shown, list) else []
    if len(found) != 1 or not isinstance(found[0], str):
        raise CallerError(f"the contents API did not name .github/workflows at {revision}")
    return found[0]


def check_workflows_unchanged(revision: str) -> None:
    """GitHub refuses GITHUB_TOKEN a Release whose commit has other workflow
    files than main ("Resource not accessible by integration"; the permission
    it wants cannot be granted). Found out at the end, eight names are already
    written, so it is asked before the first."""
    head = main_head()
    if head != revision and _workflows_tree(head) != _workflows_tree(revision):
        raise Violation(f".github/workflows changed on main since {revision[:9]}, and GitHub then "
                        "refuses to create this Release; start a new run")


def _chart_archive_digest(found: registry.Manifest, ref: str) -> str:
    layers = found.document.get("layers")
    archives = [x.get("digest") for x in layers if isinstance(x, dict)
                and x.get("mediaType") == CHART_LAYER] if isinstance(layers, list) else []
    if len(archives) != 1:
        raise CallerError(f"{ref} is not a helm chart: {len(archives)} chart layers")
    return archives[0]


def check_names(version: str, digests: Dict[str, str], charts: Dict[str, Path],
                timeout: float) -> Dict[str, bool]:
    """name → already there with exactly these bytes. Other bytes → Violation."""
    present: Dict[str, bool] = {}
    for name, ref in published_names(version).items():
        found = manifest_at(ref, timeout)
        present[name] = found is not None
        if found is None:
            continue
        if name in digests:
            want, got = digests[name], found.digest
        else:
            want = "sha256:" + hashlib.sha256(charts[name].read_bytes()).hexdigest()
            got = _chart_archive_digest(found, ref)
        if want != got:
            raise Violation(f"{ref} already holds {got}, not {want}: a published version never "
                            "changes; start a new run, which takes the next number")
    return present


def not_public(version: str, timeout: float) -> List[str]:
    """The published references a customer cannot read anonymously."""
    kwargs = {"transport": TRANSPORT} if TRANSPORT is not None else {}
    hidden = []
    for ref in published_names(version).values():
        repo, reference = registry.Repository.of(ref, timeout=timeout, credentials=None, **kwargs)
        try:
            found = repo.manifest(reference)
        except registry.NoAnswer:
            found = None
        if found is None:
            hidden.append(ref)
    return hidden


def _helm_push(tgz: Path) -> str:
    """`helm push`, through _lib_engine (helm is a registered engine)."""
    located = _lib_engine.locate("helm")
    if isinstance(located, _lib_engine.NoVerdict):
        raise CallerError(located.message())
    result = _lib_engine.run(located, "push", ["push", str(tgz), f"oci://{CHART_REGISTRY}"],
                             timeout=600)
    if isinstance(result, _lib_engine.NoVerdict):
        raise CallerError(result.message())
    return result.data


#: The seam the tests replace.
HELM_PUSH = _helm_push


def _tag_image(name: str, tag: str, digest: str) -> None:
    ref = f"{REGISTRY}/{name}"
    _run(["docker", "buildx", "imagetools", "create", "--tag", f"{ref}:{tag}",
          f"{ref}@{digest}"], timeout=600)
    got = _run(["docker", "buildx", "imagetools", "inspect", f"{ref}:{tag}",
                "--format", "{{.Manifest.Digest}}"], timeout=120).strip()
    if got != digest:
        raise CallerError(f"{ref}:{tag} reads back as {got!r}, not {digest}")
    print(f"✓ {ref}:{tag} -> {digest}")


def _publish_chart(name: str, tgz: Path, version: str, present: bool, timeout: float) -> str:
    """Push unless there, sign what the registry holds; that manifest's digest."""
    if not present:
        HELM_PUSH(tgz)
    ref = f"{CHART_REGISTRY}/{name}:{version}"
    found = manifest_at(ref, timeout)
    want = "sha256:" + hashlib.sha256(tgz.read_bytes()).hexdigest()
    if found is None or _chart_archive_digest(found, ref) != want:
        raise CallerError(f"{ref} does not read back as {tgz.name} after helm push")
    sign_digest(f"{CHART_REGISTRY}/{name}@{found.digest}")
    print(f"✓ {ref} -> {found.digest}")
    return found.digest


def release_document(version: str, revision: str, digests: Dict[str, str],
                     charts: Dict[str, str]) -> str:
    """release.json: what this version is. verify_release.sh compares its
    `version` line, so keep one key per line."""
    return encode_json({
        "version": version,
        "commit": revision,
        "images": {n: f"{REGISTRY}/{n}@{digests[n]}" for n in IMAGES},
        "charts": {n: f"{CHART_REGISTRY}/{n}@{charts[n]}" for n in CHARTS},
    }) + "\n"


def release_text(version: str, what_changed: str, digests: Dict[str, str]) -> str:
    rows = "".join(f"| `{REGISTRY}/{n}:v{version}` | `{digests[n]}` |\n" for n in IMAGES)
    return (
        what_changed.rstrip("\n") + "\n\n"
        "## 映像\n\n| 映像 | digest |\n|---|---|\n" + rows +
        "\n## Helm chart\n\n```bash\n" +
        "".join(f"helm show chart oci://{CHART_REGISTRY}/{n} --version {version}\n" for n in CHARTS) +
        "```\n\n## 驗證\n\n"
        f"映像、chart 與 `{CHECKSUMS}` 都由本 repo 的 `release.yaml` 在 main 上簽章；"
        f"`{MANIFEST}` 列出這一版全部的 digest。\n\n"
        f"```bash\nscripts/tools/dx/verify_release.sh --tag v{version} --artefact {MANIFEST}\n```\n")


def _publish_release(version: str, revision: str, notes: Path, files: List[Path],
                     move_latest) -> None:
    tag = f"v{version}"
    listed = _json(_run(["gh", "api", f"repos/{GITHUB_REPO}/releases?per_page=100"], timeout=120),
                   "gh api releases")
    if not isinstance(listed, list):
        raise CallerError("the releases API did not answer a list")
    for old in listed:
        # Left by this job stopping half way; a published one was ruled out by its tag.
        if isinstance(old, dict) and old.get("tag_name") == tag and old.get("draft") is True:
            _run(["gh", "api", "--method", "DELETE",
                  f"repos/{GITHUB_REPO}/releases/{int(old['id'])}"], timeout=120)
    _run(["gh", "release", "create", tag, "-R", GITHUB_REPO, "--draft", "--target", revision, "--title", tag,
          "--notes-file", str(notes), *map(str, files)], timeout=1800)
    move_latest()
    _run(["gh", "release", "edit", tag, "-R", GITHUB_REPO, "--draft=false", "--latest"], timeout=120)
    if released_versions().get(version) != revision:
        raise CallerError(f"git tag {tag} is not on {revision} after publishing the Release")
    shown = _json(_run(["gh", "api", f"repos/{GITHUB_REPO}/releases/tags/{tag}"], timeout=120),
                  "gh api releases/tags")
    if not (isinstance(shown, dict) and shown.get("immutable") is True):
        workflow_command("warning", f"Release {tag} is not immutable: turn on Settings → General → "
              "Releases → immutable releases")


def publish(version: str, revision: str, directory: Path, timeout: float) -> str:
    if not VERSION_RE.fullmatch(version):
        raise CallerError(f"--version {version!r} is not YYYY.M.N")
    if not _COMMIT_RE.fullmatch(revision):
        raise CallerError(f"--revision {revision!r} is not a full commit id")
    if os.environ.get("GITHUB_REF") != RELEASE_REF:
        raise CallerError(f"a release runs on {RELEASE_REF}; $GITHUB_REF is "
                          f"{os.environ.get('GITHUB_REF')!r}")
    done = released_versions()
    if version in done:
        if done[version] != revision:
            raise Violation(f"v{version} is already released from {done[version]}")
        return f"v{version} is already released from this commit; nothing to do"
    newer = [v for v in done if order(v) > order(version)]
    if newer:
        raise Violation(f"v{max(newer, key=order)} is already released, so v{version} is over; "
                        "start a new run")
    digests = read_digests(directory / "digests")
    charts = {f"charts/{n}": directory / "charts" / f"{n}-{version}.tgz" for n in CHARTS}
    assets = sorted(p for p in (directory / "assets").glob("*") if p.is_file())
    missing = [str(p) for p in charts.values() if not p.is_file()]
    what_changed = directory / "notes" / "notes.md"
    missing += [str(p) for p in (what_changed, directory / "notes" / CHANGES) if not p.is_file()]
    if missing or not assets:
        raise Violation(f"the set is not complete: missing {missing or 'every asset'}")
    clash = {p.name for p in assets} & {MANIFEST, CHECKSUMS, BUNDLE, CHANGES}
    if clash:
        raise CallerError(f"assets this writes itself: {sorted(clash)}")
    assets.append(directory / "notes" / CHANGES)
    present = check_names(version, digests, charts, timeout)
    check_workflows_unchanged(revision)
    with tempfile.TemporaryDirectory(prefix="release-") as tmp:
        work = Path(tmp)
        probe = work / "probe"
        probe.write_text("signing check\n", encoding="utf-8", newline="\n")
        sign_file(probe, work / "probe.sigstore.json")
        for name in IMAGES:
            sign_digest(f"{REGISTRY}/{name}@{digests[name]}")
            if not present[name]:
                _tag_image(name, f"v{version}", digests[name])
        chart_digests = {n: _publish_chart(n, charts[f"charts/{n}"], version,
                                           present[f"charts/{n}"], timeout) for n in CHARTS}
        manifest, sums, bundle, notes = (work / n for n in (MANIFEST, CHECKSUMS, BUNDLE, "notes.md"))
        manifest.write_text(release_document(version, revision, digests, chart_digests),
                            encoding="utf-8", newline="\n")
        notes.write_text(release_text(version, what_changed.read_text(encoding="utf-8"), digests),
                         encoding="utf-8", newline="\n")
        write_checksums([*assets, manifest], sums)
        sign_file(sums, bundle)

        def move_latest() -> None:
            for name in IMAGES:
                _tag_image(name, "latest", digests[name])
        _publish_release(version, revision, notes, [*assets, manifest, sums, bundle], move_latest)
    for ref in not_public(version, timeout):
        workflow_command("warning", f"{ref} is not readable without a login: make its package public "
              "(a new GHCR package starts private)")
    return f"released v{version} from {revision}"


# ── CLI ─────────────────────────────────────────────────────────────────────


@exit_on_output_write_error
def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "release.yaml 唯一的發布入口：掃描候選映像、把 digest 寫進 chart、簽章並發布。",
        "release.yaml's only way to publish: scan the candidate images, pin their "
        "digests in the charts, sign and publish."))
    parser.add_argument("--timeout", type=float, default=30.0,
                        help=i18n_text("每個 registry 請求的逾時秒數", "seconds per registry request"))
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("scan")
    one.add_argument("--image", required=True, choices=IMAGES)
    one.add_argument("--digest", required=True)
    one.add_argument("--out", required=True, type=Path)
    pin = sub.add_parser("pin-charts")
    pin.add_argument("--digests", required=True, type=Path)
    pub = sub.add_parser("publish")
    pub.add_argument("--version", required=True)
    pub.add_argument("--revision", required=True)
    pub.add_argument("--dir", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            message = scan(args.image, args.digest, args.out, args.timeout)
        elif args.command == "pin-charts":
            message = pin_charts(read_digests(args.digests), _REPO_ROOT)
        else:
            message = publish(args.version, args.revision, args.dir, args.timeout)
    except Violation as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_VIOLATION
    except (CallerError, registry.NoAnswer, OSError) as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_CALLER_ERROR
    print(message)
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
