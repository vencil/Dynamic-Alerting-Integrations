"""The promtool the da-tools and recipe-preview images ship is Prometheus' own.

Both images compile it from the Prometheus module components/da-read requires
(the `tool` line of its go.mod, built by scripts/ops/go_build.sh), so a fix in
Go or in a dependency does not wait for an upstream release. What keeps it the
deployed Prometheus' promtool is asked of the built binary here:

  * `--version` is the deployed release. The version is a linker variable, and
    a wrong variable name builds fine and prints an empty one;
  * the dependencies are the release's own, except the families named in
    _MAY_BE_NEWER. This module also requires Alertmanager, whose requirements
    can raise a shared dependency; one that decides how a rule is read or
    evaluated must not move that way unnoticed;
  * the LICENSE and NOTICE shipped next to it are that release's.

That the module is the deployed release is
tests/ops/test_da_read_prometheus_pin_parity.py's.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from _go_build import go_build_argv  # noqa: E402  (tests/ on sys.path: conftest)
import _lib_toolchain  # noqa: E402  (scripts/tools on sys.path: conftest)

_REPO = Path(__file__).resolve().parents[2]
_DA_READ = _REPO / "components" / "da-read"
_THIRD_PARTY = _REPO / "components" / "da-tools" / "app" / "third_party" / "prometheus"
_MODULE = "github.com/prometheus/prometheus"
_PACKAGE = f"{_MODULE}/cmd/promtool"

#: May be newer than Prometheus' own go.mod asks for: telemetry and transport,
#: none of which parses or evaluates a rule. Not all of golang.org/x/: label
#: matching uses x/text.
_MAY_BE_NEWER = ("go.opentelemetry.io/", "google.golang.org/genproto/",
                 "golang.org/x/crypto", "golang.org/x/net")


def _go(*args: str) -> str:
    proc = subprocess.run(["go", *args], cwd=_DA_READ, capture_output=True, text=True,
                          encoding="utf-8", timeout=600)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@pytest.fixture(scope="module")
def promtool(tmp_path_factory) -> str:
    if shutil.which("go") is None:
        pytest.fail("`go` is not on PATH: the promtool the images ship cannot be built")
    out = tmp_path_factory.mktemp("promtool") / "promtool"
    proc = subprocess.run(go_build_argv(str(_DA_READ), _PACKAGE, str(out)),
                          capture_output=True, text=True, encoding="utf-8", timeout=900)
    assert proc.returncode == 0, proc.stderr
    return str(out)


@pytest.fixture(scope="module")
def release() -> "dict[str, str]":
    """The Prometheus module, in the module cache: its go.mod and its directory."""
    return json.loads(_go("mod", "download", "-json", _MODULE))


def test_it_reports_the_deployed_release(promtool):
    out = subprocess.run([promtool, "--version"], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    want = _lib_toolchain.load("promtool")["PROMTOOL_VERSION"]
    assert f"version {want} " in out.stdout + out.stderr


def moved(built: str, required: str) -> "dict[str, str]":
    """{module: 'built, required'} where the binary's dependency is not the one
    the release's go.mod requires, outside _MAY_BE_NEWER. PURE."""
    want = dict(re.findall(r"^(?:require )?\s*([^\s/]+\.[^\s]+) (v\S+)", required, re.M))
    have = re.findall(r"^\tdep\t(\S+)\t(\S+)", built, re.M)
    assert have and want, "read no dependency: the format changed"
    return {m: f"{v}, {want.get(m)}" for m, v in have
            if want.get(m) != v and not m.startswith(_MAY_BE_NEWER)}


def test_its_dependencies_are_the_releases_own(promtool, release):
    got = moved(_go("version", "-m", promtool), Path(release["GoMod"]).read_text(encoding="utf-8"))
    assert not got, (
        f"built with other versions than Prometheus {release['Version']} asks for: {got}. "
        "Another requirement of components/da-read/go.mod raised them.")


def test_a_moved_dependency_is_reported():
    required = "require (\n\tgithub.com/a/b v1.0.0\n\tgolang.org/x/net v0.1.0\n)\n"
    built = "\tdep\tgithub.com/a/b\tv1.1.0\th1:x\n\tdep\tgolang.org/x/net\tv0.2.0\th1:y\n"
    assert moved(built, required) == {"github.com/a/b": "v1.1.0, v1.0.0"}


@pytest.mark.parametrize("name", ["LICENSE", "NOTICE"])
def test_the_shipped_licence_is_the_releases(name, release):
    assert (_THIRD_PARTY / name).read_bytes() == (Path(release["Dir"]) / name).read_bytes(), (
        f"{name} is not the one of Prometheus {release['Version']}: run `make renovate-fixup`")


@pytest.mark.parametrize("dockerfile, line", [
    ("components/da-tools/app/Dockerfile",
     "COPY third_party/prometheus/LICENSE third_party/prometheus/NOTICE /usr/share/doc/promtool/"),
    # its build stage takes them from the module itself
    ("components/recipe-preview/Dockerfile",
     "COPY --from=promtoolbuild /licenses/ /usr/share/doc/promtool/"),
])
def test_both_images_ship_the_licence(dockerfile, line):
    assert line in (_REPO / dockerfile).read_text(encoding="utf-8").splitlines()
