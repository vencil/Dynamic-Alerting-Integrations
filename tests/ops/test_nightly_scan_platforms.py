"""release_publish.PLATFORMS is the platforms we ship, and the nightly scans exactly those (#4657).

The nightly scans a pulled image on PLATFORMS only (scan_image_platforms.py),
on the argument that a deployment of ours runs only where our own images run.
That holds only while PLATFORMS is what release.yaml builds and what
verify_multiarch.sh requires of each release; this pins all three together, so
adding a platform to the build without adding it to the scan reds here.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
_PUBLISH = ROOT / "scripts" / "tools" / "dx" / "release_publish.py"
_RELEASE = ROOT / ".github" / "workflows" / "release.yaml"
_VERIFY = ROOT / "scripts" / "ops" / "verify_multiarch.sh"


def _platforms() -> tuple[str, ...]:
    sys.path.insert(0, str(_PUBLISH.parent))
    spec = importlib.util.spec_from_file_location("_release_publish_platforms", _PUBLISH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return tuple(module.PLATFORMS)


def test_every_release_build_is_for_exactly_the_scanned_platforms() -> None:
    want = ",".join(_platforms())
    builds = []
    for job_name, job in (yaml.safe_load(_RELEASE.read_text(encoding="utf-8"))["jobs"]).items():
        for step in job.get("steps") or []:
            with_ = step.get("with") or {}
            if "platforms" in with_:
                builds.append((job_name, step.get("name"), str(with_["platforms"])))
    assert builds, "release.yaml builds nothing with `platforms:` — this guard went blind"
    wrong = [b for b in builds if b[2] != want]
    assert not wrong, (
        f"release builds for {wrong}, but release_publish.PLATFORMS is {want!r}. The nightly "
        "scans third-party and delivered images on PLATFORMS only; change both together.")


def test_verify_multiarch_requires_exactly_the_scanned_architectures() -> None:
    loops = re.findall(r"^for want in ([a-z0-9 ]+); do$", _VERIFY.read_text(encoding="utf-8"),
                       re.MULTILINE)
    assert len(loops) == 1, f"expected one `for want in …; do` in {_VERIFY.name}, saw {loops}"
    archs = [p.split("/")[1] for p in _platforms()]
    assert loops[0].split() == archs, (
        f"{_VERIFY.name} requires {loops[0].split()}, release_publish.PLATFORMS is {archs}")
