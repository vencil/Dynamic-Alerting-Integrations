#!/usr/bin/env python3
"""check_git_only_first_party_pins.py — a chart installed from the repo pins only released first-party images (#4483).

Why this exists
---------------
The charts in `check_chart_pull_surface.GIT_ONLY` are never published: users
install them from a checkout (`helm install ./helm/<chart>`), so whatever their
defaults pin is what an install from main or from a platform tag pulls. Their
first-party images (`ghcr.io/vencil/*`) are skipped by
`check_image_refs_resolve.py` (SKIP_REPO_PREFIXES), and the release jobs check
only the charts they publish. `helm/vector` pinned
`ghcr.io/vencil/tenant-api:v2.9.25` while the newest tag of that line was
`tenant-api/v2.9.8`: an install with `logProjection.enabled` pulled an image
that did not exist, and nothing said so.

What it checks
--------------
For every GIT_ONLY chart, every first-party image it can deploy:

  values path   each `values*.yaml`, read the way Helm reads it (da-crdecode),
                every image pin (`repository:`/`tag:` pair or `image:` scalar).
                Sees pins of features the defaults leave off.
  render path   `helm template` of every render check_iac_helm.render_variants
                names (the defaults, each `values*.yaml` override, each extra
                shape), on the chart's render base (render_args), read the
                way kubectl reads it. Sees the tag a template derives (an
                empty `tag:` defaulting to `.Chart.AppVersion`).

A pin must name an image whose git tag exists — in this clone, or else on
origin (`git ls-remote`, for a shallow clone). A date-versioned image has a git
tag of the same name; an older one was built by its line's tag (OLD_LINES). A
values pin with an empty tag and no digest is no pin: the image is not chosen
there, so it is left to the render path (and, for `logProjection.generator.image`,
the template refuses to render the generator without a tag). A digest names no
git tag and is accepted as the operator's own choice.

Pinning a version no release has cut is what this refuses on purpose: leave the
tag empty until the release exists, then set it.

Exit codes: 0 every pin is released; 1 a pin names a missing tag, an unknown
first-party image or a tag that is no release tag; 2 the check could not run
(no helm, a render or a read refused, origin unreachable).
"""
from __future__ import annotations

import os
import re
import subprocess  # nosec B404 — fixed git argv
import sys
from pathlib import Path
from typing import Callable, Iterable

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
import _lib_engine  # noqa: E402
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
import _lib_consumer_read  # noqa: E402
from check_chart_pull_surface import GIT_ONLY  # noqa: E402
from check_iac_helm import (  # noqa: E402
    locate_helm, render_args, render_variants)
from check_image_pin_capability import (  # noqa: E402
    HELM_TIMEOUT_S, find_image_pins, git_tag_of, iter_containers, parse_image_ref, read_values,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FIRST_PARTY = "ghcr.io/vencil/"

#: First-party image -> the git tag prefix its images had before the
#: date-versioned releases. An image not listed here is an error: no tag can
#: prove it was released.
OLD_LINES: dict[str, str] = {
    "da-tools": "tools/",
    "recipe-preview": "tools/",
    "da-portal": "portal/",
    "threshold-exporter": "exporter/",
    "tenant-api": "tenant-api/",
}
_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")

TagExists = Callable[[str], bool]


class CallerError(Exception):
    """The gate cannot answer; never read as clean."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True,  # nosec B603 B607
                              text=True, encoding="utf-8", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CallerError(f"git {' '.join(args)}: {exc}") from exc


def tag_here(root: Path, tag: str) -> bool:
    if _git(root, "rev-parse", "--verify", "-q", f"refs/tags/{tag}^{{commit}}").returncode == 0:
        return True
    if _git(root, "rev-parse", "--git-dir").returncode != 0:
        raise CallerError(f"{root} is not a git checkout")
    return False


def tag_on_origin(root: Path, tag: str) -> bool:
    proc = _git(root, "ls-remote", "--tags", "--exit-code", "origin", f"refs/tags/{tag}")
    if proc.returncode == 0:
        return True
    if proc.returncode == 2:  # --exit-code: reachable, no matching ref
        return False
    raise CallerError(f"git ls-remote origin failed (rc {proc.returncode}): "
                      f"{proc.stderr.strip()}")


def tag_exists_here_or_on_origin(root: Path) -> TagExists:
    seen: dict[str, bool] = {}

    def exists(tag: str) -> bool:
        if tag not in seen:
            seen[tag] = tag_here(root, tag) or tag_on_origin(root, tag)
        return seen[tag]
    return exists


def judge(where: str, repo: str, tag: str | None, digest: str | None,
          exists: TagExists) -> str | None:
    """None when *repo*:*tag* is a released first-party image (or not
    first-party, or digest-pinned); else the finding."""
    if not repo.startswith(FIRST_PARTY) or digest:
        return None
    name = repo[len(FIRST_PARTY):]
    line = OLD_LINES.get(name)
    if line is None:
        return (f"{where}: {repo} is a first-party image nothing releases "
                f"(OLD_LINES in {Path(__file__).name}), so no tag can show it was released")
    if not tag or not _TAG_RE.fullmatch(tag):
        return f"{where}: {repo} tag {tag!r} is not a vX.Y.Z release tag"
    git_tag = git_tag_of(tag, line)
    if not exists(git_tag):
        return (f"{where}: {repo}:{tag} is not released — git tag {git_tag} exists "
                f"neither here nor on origin. A chart installed from the repo must pin "
                f"a released image: leave the tag empty until it is out")
    return None


def _values_files(chart: Path) -> list[Path]:
    # Both extensions, as check_iac_helm.values_variants: the values path and
    # the render path read the same variants.
    found = {p for ext in ("yaml", "yml") for p in chart.glob(f"values*.{ext}")}
    return sorted(p for p in found if p.is_file())


def values_findings(chart: Path, root: Path, exists: TagExists,
                    errors: list[str]) -> list[str]:
    found: list[str] = []
    for values in _values_files(chart):
        rel = values.relative_to(root).as_posix()
        try:
            doc = read_values(values)
        except _lib_consumer_read.ConsumerReadError as exc:
            errors.append(f"{rel}: cannot be read the way Helm reads it ({exc})")
            continue
        for trail, pin in find_image_pins(doc):
            repo = pin.get("repository")
            if not isinstance(repo, str):
                continue
            tag = pin.get("tag")
            digest = pin.get("digest")
            if (tag is None or tag == "") and not digest:
                continue  # no pin here: the render path sees what is deployed
            finding = judge(f"{rel} {trail}", repo, str(tag), digest or None, exists)
            if finding:
                found.append(finding)
    return found


def rendered_images(chart: Path, root: Path, errors: list[str]) -> Iterable[tuple[str, str]]:
    """(where, image) for every container `helm template` renders."""
    rel = chart.relative_to(root).as_posix()
    located = locate_helm()
    if isinstance(located, _lib_engine.NoVerdict):
        errors.append(f"{rel}: the chart was not rendered: {located.reason}")
        return
    # The docker fallback sees the repo at /repo (check_iac_helm.helm_render).
    at = (lambda r: (root / r).as_posix()) if located.mode == "binary" else (
        lambda r: "/repo/" + r)
    for values_rel, extra_sets in render_variants(rel, root):
        label = (f"-f {values_rel}" if values_rel else "default values") + "".join(
            f" --set {kv}" for kv in extra_sets)
        args = ["template", "first-party-pins", at(rel),
                *render_args(rel, values_rel, extra_sets, at=at)]
        result = _lib_engine.run(located, "template", args, timeout=HELM_TIMEOUT_S,
                                 docker_run=["-v", f"{root.as_posix()}:/repo"])
        if isinstance(result, _lib_engine.NoVerdict):
            errors.append(f"{rel} ({label}): helm template gave no render: {result.message()}")
            continue
        try:
            docs = _lib_consumer_read.kubernetes_text_documents(result.data)
        except _lib_consumer_read.ConsumerReadError as exc:
            errors.append(f"{rel} ({label}): the render cannot be read the way kubectl "
                          f"reads it ({exc})")
            continue
        for doc in docs:
            for container in iter_containers(doc):
                image = container.get("image")
                if isinstance(image, str):
                    yield (f"{rel} rendered with {label} (container "
                           f"{container.get('name', '<unnamed>')})", image)


def check(root: Path, charts: Iterable[str], exists: TagExists,
          render: bool = True) -> tuple[list[str], list[str]]:
    """(findings, errors) over the named chart directories under helm/."""
    findings: list[str] = []
    errors: list[str] = []
    for name in sorted(charts):
        chart = root / "helm" / name
        if not chart.is_dir():
            errors.append(f"helm/{name}: listed in GIT_ONLY but there is no such chart")
            continue
        findings += values_findings(chart, root, exists, errors)
        if render:
            for where, image in rendered_images(chart, root, errors):
                repo, tag, digest = parse_image_ref(image)
                finding = judge(where, repo, tag, digest, exists)
                if finding:
                    findings.append(finding)
    return list(dict.fromkeys(findings)), errors


def main(argv: list[str] | None = None) -> int:
    try_utf8_stdout()
    parser = _lib_exitcodes.ToolArgumentParser(description=i18n_text(
        "只從 repo 安裝的 chart（GIT_ONLY）所部署的第一方映像，tag 必須已經發布。",
        "Every first-party image a GIT_ONLY chart (installed from the repo) "
        "deploys must be a released tag."))
    parser.parse_args(argv)
    try:
        findings, errors = check(REPO_ROOT, GIT_ONLY, tag_exists_here_or_on_origin(REPO_ROOT))
    except CallerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    for line in findings:
        print(f"FAIL: {line}")
    for line in errors:
        print(f"ERROR: {line}", file=sys.stderr)
    if findings:
        return EXIT_VIOLATION
    if errors:
        return EXIT_CALLER_ERROR
    print(f"OK: the first-party images of {len(GIT_ONLY)} GIT_ONLY chart(s) are released tags")
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
