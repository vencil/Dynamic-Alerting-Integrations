"""The amtool bundled in the da-tools image is the Alertmanager production runs (#2294).

``explain-route --trace`` takes the route an alert follows from ``amtool config
routes test``, and the da-tools image carries amtool for it. The answer is only
worth anything if amtool is the SAME Alertmanager the cluster runs: another
version can route an alert differently, and the trace would show a path
production does not take. (Whether Alertmanager accepts a config is not
amtool's call: ``generate-routes`` asks da-read, which
``test_da_read_builds_with_the_amtool_alertmanager_version`` holds to the same
version.)

The version SSOT is ``k8s/03-monitoring/deployment-alertmanager.yaml``. The
Dockerfile takes that release's amtool with ``COPY --from=<that image ref>``,
and this test requires the two refs to be byte-identical — repository, tag AND
digest — not merely the same tag: a tag is mutable, the digest is what actually
ran.

The image ships that amtool REBUILT with a fixed Go (app/rebuilt/build.sh), so
"the same Alertmanager" is held in two halves: here, the module it is built from
is the deployed tag; in the image build, build.sh compares the result with the
binary copied from the ref (version, and every dependency but golang.org/x/*).

Pure file parsing — no Docker — so it runs in the standard Python Tests lane.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
_DOCKERFILE = _REPO / "components" / "da-tools" / "app" / "Dockerfile"
_AM_DEPLOYMENT = _REPO / "k8s" / "03-monitoring" / "deployment-alertmanager.yaml"
_THIRD_PARTY = _REPO / "components" / "da-tools" / "app" / "third_party" / "alertmanager"
_DA_READ_GOMOD = _REPO / "components" / "da-read" / "go.mod"
_REBUILT_GOMOD = _REPO / "components" / "da-tools" / "app" / "rebuilt" / "amtool" / "go.mod"
_INHIBIT_GOMOD = _REPO / "tests" / "alertmanager-inhibit" / "go.mod"

# `COPY --from=<ref> ...` where <ref> names the Alertmanager image. Anchored to
# the instruction (not a free-text search) so a comment quoting a ref cannot
# satisfy it.
_COPY_FROM_AM = re.compile(
    r"^\s*COPY\s+(?:--\S+\s+)*--from=(prom/alertmanager:\S+)\s+(\S+)\s+(\S+)\s*$",
    re.MULTILINE | re.IGNORECASE,
)


def _deployed_alertmanager_image() -> str:
    """The Alertmanager container's image, read STRUCTURALLY from the manifest
    (container named ``alertmanager``), so the config-reloader sidecar or a
    comment cannot be picked up instead."""
    images = []
    for doc in yaml.safe_load_all(_AM_DEPLOYMENT.read_text(encoding="utf-8")):
        spec = ((doc or {}).get("spec") or {}).get("template", {}).get("spec", {})
        for container in spec.get("containers") or []:
            image = str(container.get("image", ""))
            if image.startswith("prom/alertmanager:"):
                images.append(image)
    assert len(images) == 1, (
        f"expected exactly one prom/alertmanager container in "
        f"{_AM_DEPLOYMENT.relative_to(_REPO).as_posix()}, found {images}")
    return images[0]


def _dockerfile_amtool_copy() -> tuple[str, str, str]:
    matches = _COPY_FROM_AM.findall(_DOCKERFILE.read_text(encoding="utf-8"))
    assert len(matches) == 1, (
        f"expected exactly one `COPY --from=prom/alertmanager:...` in "
        f"{_DOCKERFILE.relative_to(_REPO).as_posix()}, found {matches}. "
        "The da-tools image must bundle amtool from the deployed Alertmanager "
        "image (#2294).")
    return matches[0]


def test_dockerfile_amtool_ref_is_the_deployed_alertmanager_ref() -> None:
    ref, _src, _dst = _dockerfile_amtool_copy()
    deployed = _deployed_alertmanager_image()
    assert ref == deployed, (
        f"da-tools Dockerfile copies amtool from {ref!r}, but "
        f"{_AM_DEPLOYMENT.relative_to(_REPO).as_posix()} deploys {deployed!r}. "
        "Copy the manifest's ref verbatim (tag AND digest) into the Dockerfile "
        "`COPY --from=` — amtool must be the parser production runs.")


def test_ref_is_digest_pinned() -> None:
    ref, _src, _dst = _dockerfile_amtool_copy()
    assert re.fullmatch(r"prom/alertmanager:v[0-9][^@\s]*@sha256:[0-9a-f]{64}", ref), (
        f"amtool source {ref!r} is not tag@sha256-pinned")


def test_the_rebuilt_amtool_is_checked_against_the_deployed_one_and_lands_on_path() -> None:
    _ref, src, dst = _dockerfile_amtool_copy()
    assert src == "/bin/amtool", f"upstream image ships amtool at /bin/amtool, not {src!r}"
    dockerfile = _DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(rf'^RUN sh /rebuilt/build\.sh amtool {re.escape(dst)} "\$\{{TARGETARCH\}}" /amtool$',
                     dockerfile, re.MULTILINE), (
        f"the amtool stage must hand the deployed release's amtool ({dst}) to "
        "rebuilt/build.sh, which proves the rebuild is that release")
    assert re.search(r"^COPY --from=amtool /amtool /usr/local/bin/amtool$", dockerfile, re.MULTILINE), (
        "amtool must land on PATH as `amtool` (explain-route --trace looks it up there)")


def test_the_rebuilt_amtool_is_built_from_the_deployed_release() -> None:
    deployed = _deployed_alertmanager_image().split(":", 1)[1].split("@", 1)[0]
    gomod = _gomod_alertmanager_version(_REBUILT_GOMOD)
    assert gomod == deployed, (
        f"{_REBUILT_GOMOD.relative_to(_REPO).as_posix()} builds amtool {gomod}, but "
        f"{_AM_DEPLOYMENT.relative_to(_REPO).as_posix()} deploys {deployed}. If the new "
        "release's own amtool passes Trivy, stop rebuilding it; the header of "
        "components/da-tools/app/rebuilt/build.sh says how. If not, bump the two together.")


def test_upstream_license_and_notice_ship_with_amtool() -> None:
    """Apache-2.0 §4(a)/(d): redistributing amtool carries its LICENSE and NOTICE.
    The upstream image has neither, so they are vendored and COPYed in.

    ⚠️ On an Alertmanager bump (Renovate moves the manifest and the Dockerfile
    ref together), re-check the vendored pair against the NEW release's tarball
    (`cmp` its LICENSE / NOTICE) and replace them if upstream changed either.
    This test only proves the files exist and are shipped — it cannot see that
    they came from the same release as the ref, and the Dockerfile deliberately
    names no version so it cannot go stale on a bump."""
    for name in ("LICENSE", "NOTICE"):
        vendored = _THIRD_PARTY / name
        assert vendored.is_file(), f"missing vendored {vendored.relative_to(_REPO).as_posix()}"
    assert "Apache License" in (_THIRD_PARTY / "LICENSE").read_text(encoding="utf-8")
    assert "Prometheus Alertmanager" in (_THIRD_PARTY / "NOTICE").read_text(encoding="utf-8")
    dockerfile = _DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(
        r"^COPY\s+third_party/alertmanager/LICENSE\s+third_party/alertmanager/NOTICE\s+"
        r"/usr/share/doc/amtool/\s*$", dockerfile, re.MULTILINE), (
        "Dockerfile must COPY the vendored LICENSE and NOTICE into /usr/share/doc/amtool/")


def _gomod_version(gomod: Path, module: str) -> str:
    """The version of *module* a go.mod requires.
    Read from the `require` directive (single-line or block form), not by a
    free-text search, so a comment naming a version cannot satisfy it."""
    text = gomod.read_text(encoding="utf-8")
    versions = []
    in_block = False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if in_block:
            if line == ")":
                in_block = False
                continue
            fields = line.split()
        elif line.startswith("require ("):
            in_block = True
            continue
        elif line.startswith("require "):
            fields = line.split()[1:]
        else:
            continue
        if len(fields) >= 2 and fields[0] == module:
            versions.append(fields[1])
    assert len(versions) == 1, (
        f"expected exactly one {module} requirement in "
        f"{gomod.relative_to(_REPO).as_posix()}, found {versions}")
    return versions[0]


def _gomod_alertmanager_version(gomod: Path) -> str:
    return _gomod_version(gomod, "github.com/prometheus/alertmanager")


def _da_read_alertmanager_version() -> str:
    return _gomod_alertmanager_version(_DA_READ_GOMOD)


def test_da_read_builds_with_the_amtool_alertmanager_version() -> None:
    """#3206 (ADR-203 §12): `da-read alertmanager` prints the config as
    Alertmanager's own loader reads it, for onboard_platform. It ships in the
    same image as amtool, so it must link the Alertmanager amtool is: a
    different loader version can read a key differently, or refuse a config
    the other accepts. The image tag and the Go module version are the same
    string upstream (`v0.34.1`)."""
    ref, _src, _dst = _dockerfile_amtool_copy()
    tag = ref.split(":", 1)[1].split("@", 1)[0]
    gomod = _da_read_alertmanager_version()
    assert gomod == tag, (
        f"{_DA_READ_GOMOD.relative_to(_REPO).as_posix()} requires "
        f"github.com/prometheus/alertmanager {gomod}, but the da-tools image "
        f"ships amtool {tag}. Bump them together (`go get "
        f"github.com/prometheus/alertmanager@{tag} && go mod tidy` in components/da-read).")


def test_inhibit_semantics_module_links_the_deployed_alertmanager() -> None:
    """#3522: tests/alertmanager-inhibit evaluates the checked-in Alertmanager
    configs with Alertmanager's own parser and matcher, and its go.mod says it
    is pinned to the version k8s deploys. Nothing held that: it sat at v0.33.1
    while the deployment moved to v0.34.1 and then v0.34.2 — across the
    v0.34.1 inhibition fixes this module exists to test, and across v0.34.2's
    switch to strict URL colons. The deployed tag (the ref the amtool COPY is
    already bound to above) must equal the module's requirement.

    Who bumps it: a human, in the Renovate PR that moves the image. Renovate
    cannot — renovate.json's global ignorePaths covers `**/tests/**`, so no
    custom manager can reach this go.mod — and that is fail-closed by design:
    this test turns that grouped PR red until the module follows."""
    deployed = _deployed_alertmanager_image().split(":", 1)[1].split("@", 1)[0]
    gomod = _gomod_alertmanager_version(_INHIBIT_GOMOD)
    assert gomod == deployed, (
        f"{_INHIBIT_GOMOD.relative_to(_REPO).as_posix()} requires "
        f"github.com/prometheus/alertmanager {gomod}, but "
        f"{_AM_DEPLOYMENT.relative_to(_REPO).as_posix()} deploys {deployed}. "
        f"Bump them together (`go get github.com/prometheus/alertmanager@{deployed} "
        f"&& go mod tidy` in tests/alertmanager-inhibit).")


# The YAML library Alertmanager's config loader decodes with.
_YAML = "go.yaml.in/yaml/v2"

# What was compared by hand, all three read at once: the deployed Alertmanager,
# the YAML version its release binary links, and da-read's.
_REVIEWED_YAML = ("v0.35.1", "v2.4.4", "v2.4.5")


def test_the_yaml_library_difference_is_the_reviewed_one() -> None:
    """#5418: the same Alertmanager version reads a config differently when it
    links another YAML library. da-read links a newer one than the deployed
    Alertmanager (Prometheus, in the same module, requires it), and what that
    changes is refused in components/da-read/quoted_null.go.

    tests/alertmanager-inhibit stands for the deployed Alertmanager there
    (its `judge`), so its YAML version is held here too."""
    found = (_gomod_alertmanager_version(_INHIBIT_GOMOD),
             _gomod_version(_INHIBIT_GOMOD, _YAML),
             _gomod_version(_DA_READ_GOMOD, _YAML))
    assert found == _REVIEWED_YAML, (
        f"(Alertmanager, its {_YAML}, da-read's {_YAML}) is {found}, reviewed was "
        f"{_REVIEWED_YAML}. 1) The second must be what the release binary links: "
        "`go version -m` on the amtool of that release. 2) Read the library's "
        "changes between the second and the third. 3) Run `go test ./...` in "
        "components/da-read: TestAgreesWithTheDeployedAlertmanager compares both on "
        "every key, and says so when quoted_null.go is no longer needed. Add what "
        "the changes touch to its cases. Then record the new versions here.")
