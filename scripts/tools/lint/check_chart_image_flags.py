#!/usr/bin/env python3
"""Chart image-flag gate — the exporter image the chart pins must know every
flag the chart passes it with its default values (#4477).

WHY: `thresholdConfig.pathEncoded` defaults to true (#4266), so the chart's
default render runs the exporter with `-config-decode-dir`. The image the
chart runs is `image.tag`, or `v<Chart.yaml appVersion>` when that is empty.
An exporter built before #4266 does not register the flag, and Go's flag
package exits on a flag it does not know: every pod of a default install
crash-loops. The release job only holds Chart.yaml `version` to the
`exporter/v*` tag, not `appVersion`, so a release that bumps one and not the
other publishes a chart whose default install cannot start — and a chart
change that adds a flag while the pin still names the published image ships
the same way. Nothing in the tree is wrong until the tag is cut, so the
question belongs to `make pre-tag`.

HOW: render the chart with its default values (`helm template`, read the way
kubectl reads it), take the `threshold-exporter` container of the
Deployment, and collect the flag names of its `args` (every argument that
starts with `-`). The image it pins is `ghcr.io/vencil/threshold-exporter:vX.Y.Z`,
built by the `exporter/vX.Y.Z` tag; its flags are the ones the exporter's
main package registers at that tag (`flag.<Kind>(…, "name", …)` calls in the
non-test `.go` files directly under the app directory). No version number of
"the first exporter that decodes" is written down anywhere: the pinned
image's own source answers for every flag, `-config-decode-dir` included.

If `exporter/vX.Y.Z` is not tagged and X.Y.Z is the chart's own `version`,
the tag about to be cut builds that image from HEAD, so HEAD's source
answers — after `git ls-remote` confirms the tag is absent on origin too
(a clone without tags would otherwise read as "not released yet"). Any
other untagged pin names an image nothing will build: a finding.

Exit codes (scripts/tools/_lib_exitcodes.py): 0 clean / 1 finding /
2 caller error (no helm, a render or read refused, not a git checkout,
origin unreachable, no exporter container in the render).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib_engine  # noqa: E402
import _lib_consumer_read  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_validation import i18n_text  # noqa: E402
from check_iac_helm import locate_helm  # noqa: E402
from check_image_pin_capability import HELM_TIMEOUT_S, iter_containers, parse_image_ref  # noqa: E402
from check_init_chart_pin_published import (  # noqa: E402
    CallerError, _git, local_tag_commit, tag_on_origin,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CHART_DIR = "helm/threshold-exporter"
CONTAINER = "threshold-exporter"
IMAGE_REPO = "ghcr.io/vencil/threshold-exporter"
TAG_PREFIX = "exporter/"
APP_DIR = "components/threshold-exporter/app"
_TAG_RE = re.compile(r"^v(\d+\.\d+\.\d+)$")
_CHART_VERSION_RE = re.compile(r"""^version:\s*["']?(\d+\.\d+\.\d+)["']?\s*$""", re.MULTILINE)
#: A flag registration of the standard library's flag package:
#: `flag.StringVar(&x, "name", …)`, `flag.Bool("name", …)`, `flag.Func("name", …)`.
_FLAG_DEF_RE = re.compile(r'\bflag\.(?!NewFlagSet\b)[A-Z]\w*\(\s*(?:[^,()"]+,\s*)?"([^"]+)"')


def registered_flags(texts: list[str]) -> set[str]:
    """The flag names the Go sources *texts* register."""
    return {name for text in texts for name in _FLAG_DEF_RE.findall(text)}


def passed_flags(args: list) -> list[str]:
    """The flag names among a container's *args*, in order, once each."""
    names = []
    for arg in args:
        if isinstance(arg, str) and len(arg) > 1 and arg.startswith("-"):
            name = arg.lstrip("-").split("=", 1)[0]
            if name and name not in names:
                names.append(name)
    return names


def chart_version(root: Path) -> str:
    path = root / CHART_DIR / "Chart.yaml"
    try:
        found = _CHART_VERSION_RE.findall(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CallerError(f"cannot read {CHART_DIR}/Chart.yaml: {exc}") from exc
    if len(found) != 1:
        raise CallerError(f"expected exactly one `version: X.Y.Z` in {CHART_DIR}/Chart.yaml, "
                          f"found {len(found)}")
    return found[0]


def flags_at(root: Path, rev: str) -> set[str]:
    """The flags the exporter's main package registers at *rev*."""
    listing = _git(root, "ls-tree", "--name-only", f"{rev}:{APP_DIR}")
    if listing.returncode != 0:
        raise CallerError(f"git ls-tree {rev}:{APP_DIR} failed: {listing.stderr.strip()}")
    texts = []
    for name in listing.stdout.splitlines():
        if not name.endswith(".go") or name.endswith("_test.go"):
            continue
        shown = _git(root, "show", f"{rev}:{APP_DIR}/{name}")
        if shown.returncode != 0:
            raise CallerError(f"git show {rev}:{APP_DIR}/{name} failed: {shown.stderr.strip()}")
        texts.append(shown.stdout)
    flags = registered_flags(texts)
    if not flags:
        raise CallerError(f"no flag registration found in {APP_DIR}/*.go at {rev}")
    return flags


def source_of(root: Path, tag: str, version: str) -> tuple[str | None, str]:
    """(git revision, description) of the source the image *tag* is built
    from; the revision is None when no release builds it."""
    git_tag = TAG_PREFIX + tag
    commit = local_tag_commit(root, git_tag)
    if commit is not None:
        return commit, git_tag
    if tag == f"v{version}":
        if tag_on_origin(root, git_tag):
            raise CallerError(f"{git_tag} exists on origin but not locally: fetch tags "
                              f"(`git fetch --tags origin`) and re-run")
        return "HEAD", f"HEAD ({git_tag} is not tagged yet; the tag about to be cut builds it)"
    return None, git_tag


def check(root: Path, image: str, args: list) -> tuple[int, list[str]]:
    repo, tag, digest = parse_image_ref(image)
    if repo != IMAGE_REPO:
        return EXIT_VIOLATION, [
            f"FAIL: the chart's default render runs {image!r}, not an image of "
            f"{IMAGE_REPO}; no exporter/v* tag can show which flags it knows."]
    match = _TAG_RE.fullmatch(tag or "")
    if digest or not match:
        return EXIT_VIOLATION, [
            f"FAIL: the chart's default render runs {image!r}: not a vX.Y.Z tag, so "
            f"no exporter/v* tag names its source."]
    rev, where = source_of(root, tag, chart_version(root))
    if rev is None:
        return EXIT_VIOLATION, [
            f"FAIL: the chart's default render runs {image}, but {where} does not "
            f"exist and {tag} is not the chart's own version: no release builds "
            f"that image. Set Chart.yaml appVersion to the chart version."]
    known = flags_at(root, rev)
    passed = passed_flags(args)
    missing = [name for name in passed if name not in known]
    if missing:
        return EXIT_VIOLATION, [
            f"FAIL: the chart's default render runs {image} with flags its source "
            f"({where}) does not register; that exporter exits at startup. Point "
            f"Chart.yaml appVersion (or image.tag) at a release that has them, or "
            f"turn the value that adds them off by default.",
            *(f"  unknown flag: -{name}" for name in missing)]
    return EXIT_OK, [f"OK: {image} ({where}) registers all {len(passed)} flag(s) the "
                     f"chart passes by default."]


def rendered_container(root: Path) -> tuple[str, list]:
    """(image, args) of the exporter container in the default render."""
    located = locate_helm()
    if isinstance(located, _lib_engine.NoVerdict):
        raise CallerError(f"{CHART_DIR}: the chart was not rendered: {located.reason}")
    chart = (str(root / CHART_DIR) if located.mode == "binary" else "/repo/" + CHART_DIR)
    result = _lib_engine.run(located, "template", ["template", "image-flags", chart],
                             timeout=HELM_TIMEOUT_S,
                             docker_run=["-v", f"{root.as_posix()}:/repo"])
    if isinstance(result, _lib_engine.NoVerdict):
        raise CallerError(f"{CHART_DIR}: helm template gave no render: {result.message()}")
    try:
        docs = _lib_consumer_read.kubernetes_text_documents(result.data)
    except _lib_consumer_read.ConsumerReadError as exc:
        raise CallerError(f"{CHART_DIR}: the render cannot be read the way kubectl reads "
                          f"it ({exc})") from exc
    found = [c for doc in docs if isinstance(doc, dict) and doc.get("kind") == "Deployment"
             for c in iter_containers(doc) if c.get("name") == CONTAINER]
    if len(found) != 1:
        raise CallerError(f"{CHART_DIR}: expected one {CONTAINER!r} container in the "
                          f"default render's Deployment, found {len(found)}")
    image, args = found[0].get("image"), found[0].get("args") or []
    if not isinstance(image, str) or not isinstance(args, list):
        raise CallerError(f"{CHART_DIR}: the {CONTAINER!r} container has no image or "
                          f"its args are not a list")
    return image, args


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=i18n_text(
            "檢查 threshold-exporter chart 以預設值傳給 exporter 的每個旗標，"
            "都是它釘的映像（exporter/v* tag 的原始碼）認得的旗標",
            "Check that every flag the threshold-exporter chart passes the "
            "exporter with its default values is registered by the image it "
            "pins (the source of that exporter/v* tag)"))
    parser.add_argument("--root", type=Path, default=REPO_ROOT,
                        help=i18n_text("repo 根目錄（預設：這個 checkout）",
                                       "repository root (default: this checkout)"))
    args = parser.parse_args(argv)
    try:
        if _git(args.root, "rev-parse", "--git-dir").returncode != 0:
            raise CallerError(f"{args.root} is not a git checkout")
        image, container_args = rendered_container(args.root)
        rc, lines = check(args.root, image, container_args)
    except CallerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    print("\n".join(lines), file=sys.stderr if rc else sys.stdout)
    return rc


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
