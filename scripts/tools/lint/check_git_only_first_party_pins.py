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
  render path   `helm template` with the default values and each
                `values*.yaml` override (check_iac_helm's RENDER_BASE_SETS and
                RENDER_BASE_VALUES applied), read the
                way kubectl reads it. Sees the tag a template derives (an
                empty `tag:` defaulting to `.Chart.AppVersion`).

A pin must name a tag of its image's release line (LINES) that exists — in
this clone, or else on origin (`git ls-remote`, as
check_init_chart_pin_published.py does for a shallow clone). A values pin with
an empty tag and no digest is no pin: the image is not chosen there, so it is
left to the render path (and, for `logProjection.generator.image`, the
template refuses to render the generator without a tag). A digest names no
line tag and is accepted as the operator's own choice.

Pinning a version no release is about to cut is what this refuses on purpose:
leave the tag empty until the release exists, then set it (the release
wrap-up step in docs/internal/github-release-playbook.md). The one version
accepted untagged is the line's own in-tree version (LINE_VERSION_SOURCES):
the wrap-up sets it and its tag is pushed as soon as the wrap-up merges.

Exit codes: 0 every pin is released; 1 a pin names a missing tag, an unknown
first-party image or a tag that is no release tag; 2 the check could not run
(no helm, a render or a read refused, origin unreachable).
"""
from __future__ import annotations

import argparse
import os
import re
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
from _lib_validation import i18n_text  # noqa: E402
import _lib_consumer_read  # noqa: E402
from check_chart_pull_surface import GIT_ONLY  # noqa: E402
from check_iac_helm import RENDER_BASE_SETS, RENDER_BASE_VALUES, locate_helm  # noqa: E402
from check_image_pin_capability import (  # noqa: E402
    HELM_TIMEOUT_S, find_image_pins, iter_containers, parse_image_ref, read_values,
)
from check_init_chart_pin_published import (  # noqa: E402
    CallerError, local_tag_commit, tag_on_origin,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FIRST_PARTY = "ghcr.io/vencil/"

#: First-party image -> the git tag prefix of the release line that builds it
#: (release.yaml `on.push.tags`; recipe-preview is built by tools/v*, #1040).
#: An image not listed here is an error: its line is unknown, so no tag can
#: prove it was released.
LINES: dict[str, str] = {
    "da-tools": "tools/",
    "recipe-preview": "tools/",
    "da-portal": "portal/",
    "threshold-exporter": "exporter/",
    "tenant-api": "tenant-api/",
}
_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")

TagExists = Callable[[str], bool]


def tag_exists_here_or_on_origin(root: Path) -> TagExists:
    seen: dict[str, bool] = {}

    def exists(tag: str) -> bool:
        if tag not in seen:
            seen[tag] = (local_tag_commit(root, tag) is not None
                         or tag_on_origin(root, tag))
        return seen[tag]
    return exists


#: Where each release line's IN-TREE version lives: what the release wrap-up
#: sets (bump_docs.py) and the tag pushed right after the wrap-up merges
#: (each release job verifies this same source against its tag). A pin on
#: exactly that version is accepted although its tag does not exist yet:
#: bump_docs moves git-only pins to it (helm/federation-reconciler's da-tools
#: pin is a registered rule there), so refusing it made the wrap-up PR choose
#: between this gate and version-check. Any OTHER missing tag — the #4483
#: shape, a pin on a version no release will ever cut — is still refused.
LINE_VERSION_SOURCES: dict[str, str] = {
    "tools/": "components/da-tools/app/VERSION",
    "exporter/": "helm/threshold-exporter/Chart.yaml",
    "portal/": "helm/da-portal/Chart.yaml",
    "tenant-api/": "helm/tenant-api/Chart.yaml",
}
_CHART_VERSION_RE = re.compile(r'^version:[ \t]*"?(\d+\.\d+\.\d+)"?[ \t]*$', re.M)


def pending_release_tags(root: Path) -> set[str]:
    """`<line>v<in-tree version>` for every line whose version source reads."""
    tags: set[str] = set()
    for line, rel in LINE_VERSION_SOURCES.items():
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        if rel.endswith("Chart.yaml"):
            m = _CHART_VERSION_RE.search(text)
            version = m.group(1) if m else ""
        else:
            version = text.strip()
        if re.fullmatch(r"\d+\.\d+\.\d+", version):
            tags.add(f"{line}v{version}")
    return tags


def with_pending_release(exists: TagExists, pending: set[str],
                         notes: list[str] | None = None) -> TagExists:
    """*exists*, also accepting a tag of *pending* (noted when it is untagged)."""
    def accept(tag: str) -> bool:
        if exists(tag):
            return True
        if tag in pending:
            if notes is not None and tag not in notes:
                notes.append(tag)
            return True
        return False
    return accept


def judge(where: str, repo: str, tag: str | None, digest: str | None,
          exists: TagExists) -> str | None:
    """None when *repo*:*tag* is a released first-party image (or not
    first-party, or digest-pinned); else the finding."""
    if not repo.startswith(FIRST_PARTY) or digest:
        return None
    name = repo[len(FIRST_PARTY):]
    line = LINES.get(name)
    if line is None:
        return (f"{where}: {repo} is a first-party image of no known release line "
                f"(LINES in {Path(__file__).name}), so no tag can show it was released")
    if not tag or not _TAG_RE.fullmatch(tag):
        return f"{where}: {repo} tag {tag!r} is not a vX.Y.Z release tag"
    if not exists(f"{line}{tag}"):
        return (f"{where}: {repo}:{tag} is not released — git tag {line}{tag} exists "
                f"neither here nor on origin. A chart installed from the repo must pin "
                f"a released image: leave the tag empty until {line}{tag} is out")
    return None


def _values_files(chart: Path) -> list[Path]:
    return sorted(p for p in chart.glob("values*.yaml") if p.is_file())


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
    at = (lambda p: str(p)) if located.mode == "binary" else (
        lambda p: "/repo/" + Path(p).relative_to(root).as_posix())
    variants: list[Path | None] = [None] + [v for v in _values_files(chart)
                                            if v.stem != "values"]
    for variant in variants:
        label = f"-f {variant.relative_to(root).as_posix()}" if variant else "default values"
        args = ["template", "first-party-pins", at(chart)]
        for kv in RENDER_BASE_SETS.get(chart.name, []):
            args += ["--set", kv]
        if chart.name in RENDER_BASE_VALUES:  # before the variant, which still overrides it
            args += ["-f", at(root / RENDER_BASE_VALUES[chart.name])]
        if variant is not None:
            args += ["-f", at(variant)]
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
    parser = argparse.ArgumentParser(description=i18n_text(
        "只從 repo 安裝的 chart（GIT_ONLY）所部署的第一方映像，tag 必須已經發布。",
        "Every first-party image a GIT_ONLY chart (installed from the repo) "
        "deploys must be a released tag of its line."))
    parser.parse_args(argv)
    try:
        notes: list[str] = []
        exists = with_pending_release(tag_exists_here_or_on_origin(REPO_ROOT),
                                      pending_release_tags(REPO_ROOT), notes)
        findings, errors = check(REPO_ROOT, GIT_ONLY, exists)
    except CallerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    for tag in notes:
        print(f"NOTE: {tag} is this tree's own release version and is not tagged "
              f"yet; accepted (it is pushed when the wrap-up merges).", file=sys.stderr)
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
