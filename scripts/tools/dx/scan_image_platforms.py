#!/usr/bin/env python3
"""scan_image_platforms.py — the nightly scan of an image we pull, one platform at a time (#4657).

nightly-image-scan.yaml's third-party and customer-delivered buckets used to
hand trivy-action a multi-platform ref. Trivy given an image index scans ONE
platform (the runner's, amd64) and says nothing about the others, so arm64
was in no scan at all — the same hole release.yaml had (#3898). This runs the
release scan's own per-platform code (release_publish.py: targets_of,
scan_platform) on the ref instead:

    --ref <ref> --name <matrix name> --bucket thirdparty|delivered --out <dir>

  1. The ref (tag, or tag@digest) is read from the registry once. A digest in
     the ref is checked against the bytes (_lib_registry). A ref that does not
     resolve is rc 2 — the nightly reports it as a degraded scan, as before.
  2. Of the platforms in its index, each of release_publish.PLATFORMS (the
     platforms our own images are built for, so the only ones a deployment
     of ours runs on) must be there exactly once (`linux/arm64/v8` is
     `linux/arm64`); missing or ambiguous is rc 2. Other platforms are not
     scanned. A single-platform manifest is rc 2: its platform cannot be
     matched to the list.
  3. Each is scanned by its OWN digest, from the registry, at the pinned trivy
     version, with release_publish.SCAN_FILTER, and its report must prove it
     (_lib_engine's ("trivy", "image") proof: that digest, that os/arch, an
     exit status that is the report's verdict). Unproven is rc 2.
  4. <dir>/<os>-<arch>.json per platform, then <dir>/scan.json last:
     {"ref", "index", "register", "platforms": [{"platform", "digest",
     "report"}]}. summarize_trivy_cve.sh reads the directory; scan.json exists
     only when every platform was scanned.

Findings are not a failure here: rc 0 with findings. The nightly reports, the
release gates (#448).

The waiver register is chosen by the tool, not the workflow: bucket
`thirdparty` reads .github/trivy-waivers/<name>/.trivyignore.yaml when that
file exists; bucket `delivered` reads none, ever — it reports what a customer
holds, waived or not. scan.json names the register applied, so the summary
names exactly the register the scan used.

Docker Hub counts every manifest GET against a pull limit, per IP when
anonymous — and runners share IPs. So on Docker Hub the index is read with
$DOCKERHUB_USERNAME / $DOCKERHUB_TOKEN when both are set (the same account
the workflow's docker login uses; credentials first, sent only to Docker
Hub's own token service), anonymously otherwise (a fork). Any other registry
is read anonymously. A refusal or a 429 is rc 2, never a pass. trivy pulls
the platform images with docker's login.

Exit codes
    0  every platform scanned and proven (with or without findings)
    2  could not scan provably: no answer from the registry, a platform
       missing, trivy not the pinned version, a report that proves nothing.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser, json_file_text  # noqa: E402
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_validation import i18n_text  # noqa: E402
import release_publish as rp  # noqa: E402
from _lib_output import OutputWriteError, ensure_dir, write_operator_output  # noqa: E402

immutable = rp.immutable
registry = immutable.registry
CallerError = rp.CallerError

BUCKETS = ("thirdparty", "delivered")
#: Where a third-party image's waiver register lives: no components/ directory
#: exists for an image we do not build (#1243). The directory name is the
#: matrix name that owns it.
WAIVER_ROOT = Path(".github") / "trivy-waivers"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def repository(ref: str, timeout: float) -> Tuple["registry.Repository", str]:
    """(Repository, reference) for *ref*: Docker Hub with the Docker Hub
    account when one is given, credentials first; anything else anonymous."""
    user = os.environ.get("DOCKERHUB_USERNAME", "")
    token = os.environ.get("DOCKERHUB_TOKEN", "")
    if bool(user) != bool(token):
        raise CallerError("set both DOCKERHUB_USERNAME and DOCKERHUB_TOKEN, or neither")
    kwargs = {"transport": immutable.TRANSPORT} if immutable.TRANSPORT is not None else {}
    try:
        repo, reference = registry.Repository.of(ref, timeout=timeout, **kwargs)
    except registry.InvalidRef as exc:
        raise CallerError(str(exc)) from exc
    if user and repo.host == registry.DOCKER_HUB:
        repo.credentials = registry.Credentials(user, token)
        repo.credentials_first = True
    return repo, reference


def image_of(ref: str) -> str:
    """*ref* without its digest and tag — the name trivy is given with a digest."""
    name = ref.split("@", 1)[0]
    head, slash, last = name.rpartition("/")
    return f"{head}{slash}{last.split(':', 1)[0]}"


def register_for(bucket: str, name: str) -> Optional[Path]:
    """The waiver register this bucket's image *name* is scanned with (repo-relative)."""
    if bucket == "delivered":
        return None
    path = WAIVER_ROOT / name / ".trivyignore.yaml"
    return path if (rp._REPO_ROOT / path).is_file() else None


def pick(ref: str, targets: List[Tuple[Optional[str], str]]) -> List[Tuple[str, str]]:
    """(platform as the index names it, digest) for each of rp.PLATFORMS."""
    picked = []
    for want in rp.PLATFORMS:
        hits = [(p, d) for p, d in targets
                if p is not None and p.split("/")[:2] == want.split("/")[:2]]
        if not hits:
            have = ", ".join(p or "single-platform manifest" for p, _ in targets)
            raise CallerError(f"{ref} has no {want} image (it has: {have}) — "
                              f"a deployment on {want} cannot run it")
        if len(hits) > 1:
            raise CallerError(f"{ref} lists {want} {len(hits)} times "
                              f"({', '.join(p for p, _ in hits)}) — which one runs is not ours to guess")
        picked.append(hits[0])
    return picked


def scan(ref: str, name: str, bucket: str, out: Path, timeout: float) -> Dict[str, object]:
    if bucket not in BUCKETS:
        raise CallerError(f"--bucket {bucket!r} is not one of {', '.join(BUCKETS)}")
    if not _NAME.fullmatch(name):
        raise CallerError(f"--name {name!r} is not a matrix name ([a-z0-9-])")
    # The output directory first: a --out that cannot hold the reports is
    # refused before a registry is asked or a scanner run.
    ensure_dir(out, flag="--out")
    if any(out.iterdir()):
        raise CallerError(f"{out} is not empty — a report left from another run could be read as this one")
    repo, reference = repository(ref, timeout)
    found = repo.manifest(reference)
    if found is None:
        raise CallerError(f"{ref} does not resolve — nothing to scan")
    image = image_of(ref)
    picked = pick(ref, rp.targets_of(image, found))
    register = register_for(bucket, name)
    ignore = rp._REPO_ROOT / register if register else None
    platforms = []
    with tempfile.TemporaryDirectory(prefix="nightly-scan-") as workdir:
        version = rp._check_trivy_version(workdir)
        print(f"   scanning {', '.join(p for p, _ in picked)} of {ref} (index {found.digest}) "
              f"with trivy {version}" + (f", register {register.as_posix()}" if register else ""))
        for platform, digest in picked:
            findings = rp.scan_platform(image, platform, digest, workdir, ignore)
            report = "-".join(platform.split("/")[:2]) + ".json"
            proof = Path(workdir) / f"{digest.split(':', 1)[1]}.json"
            write_operator_output(str(out / report), proof.read_text(encoding="utf-8"), flag="--out")
            print(f"   {platform} {digest}: {len(findings)} finding(s)")
            platforms.append({"platform": platform, "digest": digest, "report": report})
    summary = {"ref": ref, "index": found.digest,
               "register": register.as_posix() if register else None, "platforms": platforms}
    # Last: its presence says every platform above was scanned and proven.
    write_operator_output(str(out / "scan.json"), json_file_text(summary, flag="--out"), flag="--out")
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "nightly 掃描拉取的映像：對我們支援的每個平台，各用自己的 digest 掃一次。",
        "Nightly scan of a pulled image: each platform we support, by its own digest."))
    parser.add_argument("--ref", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--bucket", required=True, choices=BUCKETS)
    parser.add_argument("--out", required=True)
    parser.add_argument("--timeout", type=float, default=30.0,
                        help=i18n_text("每個 registry 請求的逾時秒數", "seconds per registry request"))
    args = parser.parse_args(argv)
    try:
        scan(args.ref, args.name, args.bucket, Path(args.out), args.timeout)
    except CallerError as exc:
        print(f"❌ nightly scan of {args.ref} could not run: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except OutputWriteError as exc:
        print(f"❌ nightly scan of {args.ref} could not write its reports: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except registry.NoAnswer as exc:
        print(f"❌ nightly scan of {args.ref} got no answer from the registry: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
