#!/usr/bin/env python3
"""Finish a Renovate third-party image or Prometheus PR: write the follow-on edits it cannot (#3799).

Renovate's "third-party container images" group PR bumps the deploy refs
(helm/, k8s/, the nightly scan matrix) and the da-read go.mod requires. Several
copies that guards bind to those refs are out of its reach, so the PR opens red
until someone writes them by hand (#3713 was the last instance):

  1. components/da-read/go.sum — the go.mod requires are moved by a regex
     manager, which never runs `go mod tidy`; da-read then fails to build and
     takes most of CI down with it.
  2. tests/oauth2-proxy/go.mod — the oauth2-proxy library must be the version
     of the oauth2-proxy image the platform deploys (TestLibraryVersionIsTheChartImage); tests/**
     is in Renovate's ignorePaths.
  3. tests/federation-e2e/docker-compose.yml and victorialogs-compose.yml —
     `tag@digest` copies of deployed images
     (tests/ops/test_federation_e2e_mirrors_deploy_sot.py); same reason.
     try-local/docker-compose.yaml — every third-party image it pulls must be
     a `repo:tag` the nightly scan matrix carries
     (test_nightly_scan_matrix_drift.py); no Renovate manager reads compose.
  4. docs/assets/platform-data.json, the portal's hand-kept IMAGE_MIRROR in
     _common/data/images.js (images-fallback-drift.test.ts) and the committed
     docs/assets/dist bundles that embed it.
  5. the promtool pin — version and the linux-amd64 tarball
     sha256 in toolchain/promtool.env, which every promtool install reads
     (#5052) — must be the release of the deployed prom/prometheus
     (tests/preview/test_promtool_pin_parity.py, #4958). The digest is read from upstream's sha256sums.txt for that
     release; a dry run reads nothing from the network and prints only the
     version it would move to. With it, the LICENSE and NOTICE the da-tools
     image ships beside its own promtool build, from the module da-read requires
     (tests/ops/test_promtool_build.py).
  6. helm/<chart>/VALUES.md — generated from values.yaml, defaults included, so
     an image tag or digest bump there leaves it stale (chart-values-check).

The deployed refs are read the way platform-data and the nightly scan read
them: check_image_refs_resolve.discover_refs(), through da-crdecode
(DA_CRDECODE_BINARY; `make renovate-fixup` builds .build/da-crdecode).

This program writes 1-6 from the refs already on the branch (platform-data
needs a da-read that builds; 5 is written with 3). It does NOT fix an upstream API
change that the bump exposes (prometheus v0.316.0 dropping a parser option was
#3713's): once 1 is done such a change shows up as an ordinary compile error,
which is the point of running this first.

    python renovate_fixup.py              # write the edits
    python renovate_fixup.py --dry-run    # print what 2, 3 and 4's mirror would change; run nothing

Exit codes: 0 done (or nothing to change) · 2 a step could not run or its
input could not be read (no go / make on PATH, a step failed, a source file
missing or not in the shape this program reads).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)
import _lib_compat  # noqa: E402,F401  (import-time side effect; see _lib_compat)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
from _lib_prometheus import TRANSPORT_ERRORS, transport_error_text  # noqa: E402
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    check_repo_artifact, exit_on_output_write_error, is_special_file, write_repo_artifact,
    write_repo_artifacts)

DA_READ_DIR = "components/da-read"
PROXY_LIB_TESTS_DIR = "tests/oauth2-proxy"
PROXY_LIB_MODULE = "github.com/oauth2-proxy/oauth2-proxy/v7"
PROXY_IMAGE_REPO = "quay.io/oauth2-proxy/oauth2-proxy"
IMAGE_REFS_EXTRACTOR = "scripts/ops/check_image_refs_resolve.py"
FEDERATION_COMPOSE = "tests/federation-e2e/docker-compose.yml"
# The VictoriaLogs-mode stack runs the same gateway (#1243): same rule, same planner.
FEDERATION_LOGS_COMPOSE = "tests/federation-e2e/victorialogs-compose.yml"
TRY_LOCAL_COMPOSE = "try-local/docker-compose.yaml"
SCAN_WORKFLOW = ".github/workflows/nightly-image-scan.yaml"
# First-party images are the release flow's, and try-local holds them at an
# older release on purpose (the scan guard skips the same prefix).
_FIRST_PARTY_PREFIX = "ghcr.io/vencil/"
PLATFORM_DATA = "docs/assets/platform-data.json"
IMAGES_JS = "tools/portal/src/interactive/tools/_common/data/images.js"
PROMETHEUS_IMAGE = "prom/prometheus"
PROMTOOL_SUMS_URL = "https://github.com/prometheus/prometheus/releases/download/v{v}/sha256sums.txt"
_SUMS_TIMEOUT_S = 60
PROMETHEUS_MODULE = "github.com/prometheus/prometheus"
PROMTOOL_LICENCE_DIR = "components/da-tools/app/third_party/prometheus"
PROMTOOL_LICENCES = tuple(f"{PROMTOOL_LICENCE_DIR}/{name}" for name in ("LICENSE", "NOTICE"))
# The promtool pin: file -> (assignment prefix, value kind). Every prefix is
# anchored at a line start and must occur exactly once in its file. One file
# since #5052 (every promtool install reads it); kept a table so a pin a
# consumer cannot read from there would be listed here, not hand-edited.
_V, _AMD64 = "version", "linux-amd64"
PROMTOOL_PINS: dict[str, tuple[tuple[str, str], ...]] = {
    "toolchain/promtool.env": (("PROMTOOL_VERSION=", _V), ("PROMTOOL_SHA256=", _AMD64)),
}

# One `go` invocation can download a module graph; a stuck proxy must not hang
# the run forever.
_GO_TIMEOUT_S = 600
# platform-data builds da-guard / da-read / da-crdecode first; portal-build may
# run `npm ci`.
_MAKE_TIMEOUT_S = 1800

_PROXY_LIB_REQUIRE = re.compile(
    r"(?m)^(?:require\s+|\t)" + re.escape(PROXY_LIB_MODULE) + r" (v\S+)$")


class FixupError(Exception):
    """A step could not run or its input is not what this program reads: exit 2."""


def _repo_root() -> Path:
    """This tree's root, never an enclosing project's (#2852)."""
    return require_project_root(_THIS_DIR)


def _read(path: Path) -> str:
    # A FIFO would block the read; non-UTF-8 text is a ValueError (#3981).
    if is_special_file(path):
        raise FixupError(f"cannot read {path}: not a regular file")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FixupError(f"cannot read {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise FixupError(f"cannot read {path}: not UTF-8 ({exc.reason})") from exc


def _yaml(path: Path):
    try:
        return strict_safe_load(_read(path))
    except yaml.YAMLError as exc:
        raise FixupError(f"{path}: not YAML: {exc}") from exc


# ── promtool pins (#4958) ───────────────────────────────────────────────────

def _pin_line(prefix: str) -> re.Pattern:
    return re.compile(r"(?m)^([ \t]*" + re.escape(prefix) + r")(\S+)$")


def promtool_pins(text: str, rel: str) -> dict[str, str]:
    """{kind: value} of every promtool pin *rel* holds (version, sha256s)."""
    out = {}
    for prefix, kind in PROMTOOL_PINS[rel]:
        found = _pin_line(prefix).findall(text)
        if len(found) != 1:
            raise FixupError(f"{rel}: expected one `{prefix}` line, found {len(found)}")
        out[kind] = found[0][1]
    return out


def promtool_pin_version(text: str, rel: str) -> str:
    """The promtool version *rel* pins (its one version assignment)."""
    return promtool_pins(text, rel)[_V]


def parse_sha256sums(text: str, version: str) -> dict[str, str]:
    """{linux-amd64: sha256} of the prometheus tarball in a release's
    sha256sums.txt; it must be there."""
    for line in text.splitlines():
        parts = line.split()
        if (len(parts) == 2 and parts[1] == f"prometheus-{version}.{_AMD64}.tar.gz"
                and re.fullmatch(r"[0-9a-f]{64}", parts[0])):
            return {_AMD64: parts[0]}
    raise FixupError(f"sha256sums.txt of v{version} has no digest for {_AMD64}")


def fetch_sha256sums(version: str) -> dict[str, str]:
    import urllib.request  # noqa: PLC0415 — only a write run fetches
    url = PROMTOOL_SUMS_URL.format(v=version)
    if not url.startswith("https://"):
        raise FixupError(f"refusing a non-https sha256sums URL: {url}")
    try:
        with urllib.request.urlopen(url, timeout=_SUMS_TIMEOUT_S) as resp:  # nosec B310  # https-only, enforced above
            text = resp.read().decode("utf-8")
    except TRANSPORT_ERRORS as exc:  # #3519: a reply that is not HTTP too
        raise FixupError(f"cannot read {url}: {transport_error_text(exc, with_type=True)}") from exc
    return parse_sha256sums(text, version)


def set_promtool_pins(text: str, rel: str, version: str, sums: dict[str, str]) -> str:
    """*text* of *rel* with each of its promtool pins set to *version* / *sums*."""
    want = {_V: version, **sums}
    for prefix, kind in PROMTOOL_PINS[rel]:
        text, n = _pin_line(prefix).subn(lambda m, v=want[kind]: m.group(1) + v, text)
        if n != 1:
            raise FixupError(f"{rel}: expected one `{prefix}` line, found {n}")
    return text


def fix_promtool_pins(repo: Path, deployed: dict[str, str], dry_run: bool,
                      fetch=fetch_sha256sums) -> "list[tuple[Path, str]]":
    """The promtool rewrites as ``(path, text)``, none when every pin is the
    deployed Prometheus release already (or on a dry run)."""
    tag = deployed.get(PROMETHEUS_IMAGE, "")
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    if m is None:
        raise FixupError(f"{PROMETHEUS_IMAGE} is deployed at {tag!r}, not a vX.Y.Z release")
    want = m.group(1)
    pins = {rel: promtool_pins(_read(repo / rel), rel) for rel in PROMTOOL_PINS}
    # A sha256 at the right version is not judged here: without the network
    # the right one is unknown, and install_tool.sh fails on a stale one (rc 3).
    stale = sorted(rel for rel, p in pins.items() if p[_V] != want)
    if not stale:
        print(f"OK:   promtool pins: {want} is the deployed {PROMETHEUS_IMAGE}")
        return []
    for rel in stale:
        print(f"PLAN: {rel}: promtool {pins[rel][_V]} -> {want}")
    if dry_run:
        print(f"PLAN: promtool sha256 from {PROMTOOL_SUMS_URL.format(v=want)} (not read on a dry run)")
        return []
    sums = fetch(want)
    return [(repo / rel, set_promtool_pins(_read(repo / rel), rel, want, sums))
            for rel in PROMTOOL_PINS]


# ── deploy SoT ──────────────────────────────────────────────────────────────

def deployed_refs(repo: Path) -> dict[str, str]:
    """Image repo -> `tag@digest` the platform deploys (`tag` alone for a ref
    with no digest).

    The deploy refs are read by check_image_refs_resolve.discover_refs(), as
    kubectl / Helm read them (da-crdecode, ADR-203 §12) — the same reading
    platform-data's wizard images and the nightly scan matrix are bound to.
    A repo deployed at two tags is refused: no mirror can follow both.
    """
    path = repo / IMAGE_REFS_EXTRACTOR
    spec = importlib.util.spec_from_file_location("_check_image_refs_resolve", path)
    if spec is None or spec.loader is None:
        raise FixupError(f"cannot load {IMAGE_REFS_EXTRACTOR}")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        refs = mod.discover_refs(repo)
    except SystemExit as exc:  # the extractor ends at rc 2 when da-crdecode cannot read a source
        raise FixupError(f"{IMAGE_REFS_EXTRACTOR} could not read the deploy refs "
                         "(its message is above; `make renovate-fixup` builds da-crdecode)") from exc
    out: dict[str, str] = {}
    for ref in sorted(refs):
        name, at, digest = ref.partition("@")
        image, _, tag = name.rpartition(":")
        pinned = f"{tag}{at}{digest}"
        if image in out and out[image] != pinned:
            raise FixupError(f"{image} is deployed at two refs ({out[image]}, {pinned}); "
                             "reconcile helm/ and k8s/ first")
        out[image] = pinned
    return out


def proxy_chart_tag(deployed: dict[str, str]) -> str:
    """The oauth2-proxy image tag the platform deploys (tenant-api chart)."""
    if PROXY_IMAGE_REPO not in deployed:
        raise FixupError(f"{PROXY_IMAGE_REPO} is not among the deployed images")
    return deployed[PROXY_IMAGE_REPO]


def proxy_library_version(go_mod: str) -> str:
    """The oauth2-proxy version tests/oauth2-proxy/go.mod requires directly."""
    m = _PROXY_LIB_REQUIRE.search(go_mod)
    if m is None:
        raise FixupError(f"{PROXY_LIB_TESTS_DIR}/go.mod: no direct require of {PROXY_LIB_MODULE}")
    return m.group(1)


def federation_plan(compose: dict, deployed: dict[str, str]) -> dict[str, tuple[str, str]]:
    """federation-e2e service -> (old ref, new ref) for each image the platform
    also deploys, at a `tag@digest` other than the deployed one (*deployed* is
    `deployed_refs`). Images the platform does not deploy (test doubles) are
    left alone. The refs carry the deployed digest: CI pulls them from its GHCR
    mirror by digest (#4917).
    """
    plan: dict[str, tuple[str, str]] = {}
    for name, svc in (compose.get("services") or {}).items():
        if not isinstance(svc, dict) or not isinstance(svc.get("image"), str):
            continue
        ref = svc["image"].strip()
        image = ref.split("@", 1)[0].rpartition(":")[0]
        if image in deployed and ref != f"{image}:{deployed[image]}":
            plan[name] = (ref, f"{image}:{deployed[image]}")
    return plan


# ── pure rewrites ───────────────────────────────────────────────────────────

def set_compose_image(text: str, service: str, image: str,
                      label: str = FEDERATION_COMPOSE) -> tuple[str, str]:
    """Rewrite `image:` of one compose service, comments untouched.

    Returns (new text, old image). Text-level on purpose: a YAML round trip
    would drop the file's comments, which carry their rationale. The service
    is looked up inside the top-level `services:` block only, so a volume or
    network of the same name is never touched.
    """
    lines = text.splitlines(keepends=True)
    in_services = False
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^\S", line):
            in_services = line.rstrip() == "services:"
            continue
        if in_services and re.match(rf"^  {re.escape(service)}:\s*(#.*)?$", line):
            start = i
            break
    if start is None:
        raise FixupError(f"{label}: no service {service!r}")
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if re.match(r"^ {0,2}\S", line):  # next service, or the next top-level key
            break
        m = re.match(r"^(\s+image:\s*)([\"']?)([^\"'\s#]+)\2(\s*(#.*)?\n?)$", line)
        if m and len(m.group(1)) - len(m.group(1).lstrip()) == 4:
            old = m.group(3)
            lines[j] = f"{m.group(1)}{m.group(2)}{image}{m.group(2)}{m.group(4)}"
            return "".join(lines), old
    raise FixupError(f"{label}: service {service!r} has no image: line")


def scan_matrix_tags(workflow: dict) -> dict[str, set[str]]:
    """repo -> the tags the scan-thirdparty matrix carries for it (digest dropped)."""
    try:
        include = workflow["jobs"]["scan-thirdparty"]["strategy"]["matrix"]["include"]
        refs = [str(e["ref"]).split("@", 1)[0] for e in include]
    except (KeyError, TypeError) as exc:
        raise FixupError(f"{SCAN_WORKFLOW}: no scan-thirdparty matrix include refs") from exc
    tags: dict[str, set[str]] = {}
    for ref in refs:
        repo, _, tag = ref.rpartition(":")
        tags.setdefault(repo, set()).add(tag)
    return tags


def trylocal_plan(compose: dict, matrix: dict[str, set[str]]) -> dict[str, tuple[str, str]]:
    """try-local service -> (old ref, new ref) for each pulled third-party image
    whose `repo:tag` the scan matrix lacks, moved to the matrix's one tag for
    that repo.

    No matrix row for the repo, or several tags for it, is a choice this program
    does not make (the guard's other fix is a matrix row for the old tag): error.
    """
    plan: dict[str, tuple[str, str]] = {}
    for name, svc in (compose.get("services") or {}).items():
        if not isinstance(svc, dict) or "build" in svc or not isinstance(svc.get("image"), str):
            continue
        ref = svc["image"].strip().split("@", 1)[0]
        if ref.startswith(_FIRST_PARTY_PREFIX):
            continue
        repo, _, tag = ref.rpartition(":")
        if tag in matrix.get(repo, set()):
            continue
        if "${" in ref:
            raise FixupError(f"{TRY_LOCAL_COMPOSE}: {name}: {ref!r} is not in the scan "
                             "matrix and is written with ${...}; edit it by hand")
        candidates = sorted(matrix.get(repo, set()))
        if len(candidates) != 1:
            raise FixupError(f"{TRY_LOCAL_COMPOSE}: {name}: {ref!r} is not in the scan "
                             f"matrix, which carries {candidates or 'no'} tag(s) for {repo}; "
                             "align it or add a matrix row by hand")
        plan[name] = (ref, f"{repo}:{candidates[0]}")
    return plan


_MIRROR_BLOCK = re.compile(r"(const IMAGE_MIRROR = \{\n)(.*?)(\n\};)", re.S)
_MIRROR_ENTRY = re.compile(r"^(\s+)([A-Za-z0-9_]+): '([^']*)',$")


def set_image_mirror(text: str, images: dict[str, str]) -> tuple[str, dict[str, tuple[str, str]]]:
    """Rewrite IMAGE_MIRROR's values from platform-data's `images`.

    Returns (new text, {key: (old, new)} for the keys that changed). The two
    must carry the same keys: a key on one side only is a wizard change this
    program does not guess at.
    """
    m = _MIRROR_BLOCK.search(text)
    if m is None:
        raise FixupError(f"{IMAGES_JS}: no `const IMAGE_MIRROR = {{ ... }};` block")
    body = m.group(2).split("\n")
    seen: set[str] = set()
    changed: dict[str, tuple[str, str]] = {}
    for i, line in enumerate(body):
        e = _MIRROR_ENTRY.match(line)
        if e is None:
            raise FixupError(f"{IMAGES_JS}: IMAGE_MIRROR line not `key: 'ref',`: {line!r}")
        key, old = e.group(2), e.group(3)
        seen.add(key)
        if key not in images:
            raise FixupError(f"{IMAGES_JS}: IMAGE_MIRROR key {key!r} is not in {PLATFORM_DATA}")
        if images[key] != old:
            body[i] = f"{e.group(1)}{key}: '{images[key]}',"
            changed[key] = (old, images[key])
    missing = sorted(set(images) - seen)
    if missing:
        raise FixupError(f"{IMAGES_JS}: IMAGE_MIRROR lacks {missing} that {PLATFORM_DATA} carries")
    return text[:m.start(2)] + "\n".join(body) + text[m.end(2):], changed


# ── steps ───────────────────────────────────────────────────────────────────

def _run(cmd: list[str], cwd: Path, timeout: int) -> None:
    print(f"RUN:  ({cwd.name}) {' '.join(cmd)}", flush=True)
    try:
        proc = subprocess.run(cmd, cwd=cwd, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FixupError(f"`{' '.join(cmd)}` timed out after {timeout}s") from exc
    except OSError as exc:
        raise FixupError(f"`{' '.join(cmd)}` could not start: {exc}") from exc
    if proc.returncode != 0:
        raise FixupError(f"`{' '.join(cmd)}` exited {proc.returncode}")


def _prometheus_module_dir(repo: Path) -> Path:
    """Where go keeps the Prometheus module that DA_READ_DIR requires."""
    where = repo / DA_READ_DIR
    _run(["go", "mod", "download", PROMETHEUS_MODULE], where, _GO_TIMEOUT_S)
    cmd = ["go", "list", "-m", "-f", "{{.Dir}}", PROMETHEUS_MODULE]
    try:
        proc = subprocess.run(cmd, cwd=where, capture_output=True, text=True, encoding="utf-8",
                              timeout=_GO_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FixupError(f"`{' '.join(cmd)}` failed: {exc}") from exc
    found = proc.stdout.strip()
    if proc.returncode != 0 or not found:    # Path("") would be this directory
        raise FixupError(f"`{' '.join(cmd)}` named no directory: {proc.stderr.strip()}")
    return Path(found)


def fix_promtool_licences(repo: Path, dry_run: bool) -> list[tuple[Path, str]]:
    """The LICENSE / NOTICE rewrites as ``(path, text)``; a dry run plans none
    (it runs no go)."""
    if dry_run:
        return []
    module = _prometheus_module_dir(repo)
    wanted = [(repo / rel, _read(module / Path(rel).name)) for rel in PROMTOOL_LICENCES]
    writes = [(path, text) for path, text in wanted if _read(path) != text]
    for path, _ in writes:
        print(f"PLAN: {path.relative_to(repo).as_posix()}: the deployed Prometheus release's")
    return writes


def _write(path: Path, text: str) -> None:
    """Through the artifact entry (#3981): atomic, the mode a checkout gives;
    a refused or failed write is rc 2, one line, from `main`'s decorator."""
    write_repo_artifact(path, text)


def fix_proxy_library(repo: Path, deployed: dict[str, str], dry_run: bool) -> None:
    want = proxy_chart_tag(deployed)
    have = proxy_library_version(_read(repo / PROXY_LIB_TESTS_DIR / "go.mod"))
    if have == want:
        print(f"OK:   {PROXY_LIB_TESTS_DIR}: {PROXY_LIB_MODULE} {have} is the chart's tag")
        return
    print(f"PLAN: {PROXY_LIB_TESTS_DIR}: {PROXY_LIB_MODULE} {have} -> {want}")
    if not dry_run:
        _run(["go", "get", f"{PROXY_LIB_MODULE}@{want}"], repo / PROXY_LIB_TESTS_DIR, _GO_TIMEOUT_S)
        _run(["go", "mod", "tidy"], repo / PROXY_LIB_TESTS_DIR, _GO_TIMEOUT_S)


def fix_federation_compose(repo: Path, deployed: dict[str, str],
                           dry_run: bool, rel: str = FEDERATION_COMPOSE,
                           ) -> "tuple[Path, str] | None":
    """The compose rewrite of *rel* as ``(path, text)``, or None when nothing
    is to be written: `main` writes every compose file once all are computed
    (#3981)."""
    path = repo / rel
    text = _read(path)
    plan = federation_plan(_yaml(path) or {}, deployed)
    for service, (old, new) in plan.items():
        text, _ = set_compose_image(text, service, new, rel)
        print(f"PLAN: {rel}: {service} {old} -> {new}")
    if plan and not dry_run:
        return path, text
    return None


def fix_trylocal_compose(repo: Path, dry_run: bool) -> "tuple[Path, str] | None":
    path = repo / TRY_LOCAL_COMPOSE
    text = _read(path)
    plan = trylocal_plan(_yaml(path) or {}, scan_matrix_tags(_yaml(repo / SCAN_WORKFLOW)))
    for service, (old, new) in plan.items():
        text, _ = set_compose_image(text, service, new, TRY_LOCAL_COMPOSE)
        print(f"PLAN: {TRY_LOCAL_COMPOSE}: {service} {old} -> {new}")
    if plan and not dry_run:
        return path, text
    return None


def fix_image_mirror(repo: Path, dry_run: bool) -> None:
    try:
        images = json.loads(_read(repo / PLATFORM_DATA))["images"]
    except (ValueError, KeyError, TypeError) as exc:
        raise FixupError(f"{PLATFORM_DATA}: no readable `images` map: {exc}") from exc
    path = repo / IMAGES_JS
    text, changed = set_image_mirror(_read(path), images)
    for key, (old, new) in changed.items():
        print(f"PLAN: {IMAGES_JS}: {key} {old} -> {new}")
    if changed and not dry_run:
        _write(path, text)


@exit_on_output_write_error
def main() -> int:
    from _lib_exitcodes import ToolArgumentParser  # noqa: PLC0415  (#4056)
    parser = ToolArgumentParser(
        description="Write the follow-on edits a Renovate third-party image or Prometheus PR "
                    "cannot (#3799, #4958)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the edits read from files already on disk; run no go/make "
                             "(the IMAGE_MIRROR plan is against the CURRENT platform-data.json)")
    args = parser.parse_args()

    repo = _repo_root()
    if not args.dry_run:
        for tool in ("go", "make"):
            if shutil.which(tool) is None:
                print(f"ERROR: {tool} is not on PATH; run this in the dev container "
                      "(`make dc-run CMD=\"make renovate-fixup\"`).", file=sys.stderr)
                return 2
    if not args.dry_run:
        # #3981: every file this run rewrites is judged before STEP 1, so a
        # refused one (a FIFO, a directory, this process's stdout) stops the
        # run before anything is changed.
        for rel in (FEDERATION_COMPOSE, FEDERATION_LOGS_COMPOSE, TRY_LOCAL_COMPOSE, IMAGES_JS,
                    *PROMTOOL_PINS, *PROMTOOL_LICENCES):
            check_repo_artifact(repo / rel)
    try:
        print(f"STEP 1/6: {DA_READ_DIR} go mod tidy")
        if not args.dry_run:
            _run(["go", "mod", "tidy"], repo / DA_READ_DIR, _GO_TIMEOUT_S)
        refs = deployed_refs(repo)
        deployed = {image: ref.split("@", 1)[0] for image, ref in refs.items()}
        print("STEP 2/6: oauth2-proxy library = deployed oauth2-proxy image")
        fix_proxy_library(repo, deployed, args.dry_run)
        print("STEP 3/6: federation-e2e compose = deployed images; try-local = scan matrix tags; "
              "promtool pins = deployed Prometheus")
        # Both compose files are computed before either is written (#3981),
        # and both judged writable before the first is (#4250): a read-only
        # try-local compose no longer leaves the federation one rewritten.
        writes = [fix_federation_compose(repo, refs, args.dry_run),
                  fix_federation_compose(repo, refs, args.dry_run, FEDERATION_LOGS_COMPOSE),
                  fix_trylocal_compose(repo, args.dry_run)]
        writes += fix_promtool_pins(repo, deployed, args.dry_run)
        writes += fix_promtool_licences(repo, args.dry_run)
        write_repo_artifacts([w for w in writes if w is not None])
        print("STEP 4/6: make platform-data")
        if not args.dry_run:
            _run(["make", "platform-data"], repo, _MAKE_TIMEOUT_S)
        print("STEP 5/6: portal IMAGE_MIRROR = platform-data images, then make portal-build")
        fix_image_mirror(repo, args.dry_run)
        if not args.dry_run:
            _run(["make", "portal-build"], repo, _MAKE_TIMEOUT_S)
        print("STEP 6/6: make chart-values")
        if not args.dry_run:
            _run(["make", "chart-values"], repo, _MAKE_TIMEOUT_S)
    except FixupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print("DONE: review `git diff`, then commit. A compile error left after this is an "
          "upstream API change in the bumped module: fix it by hand." if not args.dry_run
          else "DONE (dry run): nothing was written.")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
