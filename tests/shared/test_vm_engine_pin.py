"""The VictoriaMetrics pin is one file: no workflow writes a VM value itself.

``toolchain/victoriametrics.env`` holds the engine version and the hash of
every VM engine artifact CI fetches (the vmutils tarball, the vmsingle image
digest). Each workflow sources it and builds the names from it.

This replaces two runtime guards nightly-vm-replay.yaml used to carry over
hand-synced copies (#1182): one checked the image tag against ``VICTORIAMETRICS_VERSION``,
the other the image string against vm-anchor-on-pin-change.yml's copy. With
no copy there is nothing to sync; this test keeps it so, per PR. Whether the
digest is the version's is the anchor's question
(``test_engine_version_matches_pin``, run on the PR that changes the pin file).

What it reads, in what runs (workflows, scripts, the dev container, hooks,
Makefiles; docs are prose): every reference to an engine artifact — the
``victoriametrics/victoria-metrics`` image, a ``vmutils-*`` or
``victoria-metrics-*`` release tarball — must be the one spelling built from
the pin, the image with its digest; no file assigns a pin key (``KEY=``,
``export KEY=``, ``KEY:``) or carries a pin hash. Other VictoriaMetrics
products (victoria-logs, vmauth) are pinned where they are used, not here.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

import _lib_toolchain  # (scripts/tools on sys.path: conftest)

_REPO = Path(__file__).resolve().parents[2]
_SOURCE = ". toolchain/victoriametrics.env"
_KEYS = ("VICTORIAMETRICS_VERSION", "VICTORIAMETRICS_VMUTILS_SHA256",
         "VICTORIAMETRICS_VMSINGLE_SHA256", "VICTORIAMETRICS_VMSINGLE_DIGEST")


def _var(name: str) -> str:
    return r"\$\{?" + name + r"\}?"


# An engine artifact named — the whole reference, up to a space or a quote —
# and the one spelling it may take, matched whole.
_REF_END = r"""[^\s"'`)]*"""
_REFERENCES = (
    (re.compile(r"victoriametrics/victoria-metrics([:@]" + _REF_END + ")"),
     re.compile(":v" + _var("VICTORIAMETRICS_VERSION") + "@" + _var("VICTORIAMETRICS_VMSINGLE_DIGEST"))),
    (re.compile(r"(?:vmutils|victoria-metrics)-linux-(" + _REF_END + ")"),
     re.compile(r"amd64-v" + _var("VICTORIAMETRICS_VERSION") + r"\.tar\.gz")),
)
_ASSIGNS = re.compile(r"\b(?:%s)\s*[=:]" % "|".join(_KEYS))


def _pins() -> "dict[str, str]":
    return _lib_toolchain.load("victoriametrics")


def _tracked(*globs: str) -> "list[Path]":
    out = subprocess.run(["git", "ls-files", "-z", *globs], cwd=_REPO, check=True,
                         capture_output=True, timeout=60).stdout.decode()
    return [_REPO / p for p in out.split("\0") if p]


_SCANNED = _tracked(".github/**", "scripts/**", ".devcontainer/**", ".claude/hooks/**",
                    "Makefile", "*.mk", "**/*.sh")


def problems(text: str) -> "list[str]":
    """What *text* does that only the pin file may: empty when nothing."""
    found = []
    hashes = [v.removeprefix("sha256:").lower() for k, v in _pins().items() if k != "VICTORIAMETRICS_VERSION"]
    lowered = text.lower()
    found += [f"carries the pin hash {h[:12]}…" for h in hashes if h in lowered]
    found += [f"assigns {m.group(0)!r}" for m in _ASSIGNS.finditer(text)]
    fetches = False
    for name, spelling in _REFERENCES:
        for m in name.finditer(text):
            fetches = True
            if not spelling.fullmatch(m.group(1)):
                found.append(f"names {m.group(0)!r}: build it from the pin "
                             f"({spelling.pattern})")
    if fetches and _SOURCE not in text:
        found.append(f"names a VM engine artifact without `{_SOURCE}`")
    return found


def test_the_pin_file_holds_each_value_once_in_its_shape():
    pins = _pins()
    assert set(pins) == set(_KEYS), pins
    assert re.fullmatch(r"\d+\.\d+\.\d+", pins["VICTORIAMETRICS_VERSION"])
    assert re.fullmatch(r"[0-9a-f]{64}", pins["VICTORIAMETRICS_VMUTILS_SHA256"])
    assert re.fullmatch(r"[0-9a-f]{64}", pins["VICTORIAMETRICS_VMSINGLE_SHA256"])
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", pins["VICTORIAMETRICS_VMSINGLE_DIGEST"])


def test_the_workflows_consume_the_pin():
    consumers = [p.name for p in _SCANNED if p.suffix in (".yml", ".yaml")
                 and _SOURCE in p.read_text(encoding="utf-8")]
    assert len(consumers) >= 3, f"only {consumers} source the pin: re-anchor this test"


@pytest.mark.parametrize("text", [
    'IMAGE="docker.io/victoriametrics/victoria-metrics:v1.146.0@sha256:' + "a" * 64 + '"',
    'IMAGE="victoriametrics/victoria-metrics:v${VICTORIAMETRICS_VERSION}@sha256:' + "a" * 64 + '"',
    'IMAGE="victoriametrics/victoria-metrics:v${VICTORIAMETRICS_VERSION}"',
    'IMAGE="victoriametrics/victoria-metrics:v${VICTORIAMETRICS_VERSION}@${OTHER_DIGEST}"',
    "export VICTORIAMETRICS_VMSINGLE_DIGEST=sha256:" + "b" * 64,
    "env:\n  VICTORIAMETRICS_VMUTILS_SHA256: " + "c" * 64,
    "curl https://x/v${VICTORIAMETRICS_VERSION}/vmutils-linux-arm64-v${VICTORIAMETRICS_VERSION}.tar.gz",
    "curl https://x/vmutils-linux-amd64-v1.146.0.tar.gz",
    "curl https://x/v${VICTORIAMETRICS_VERSION}/vmutils-linux-amd64-v${VICTORIAMETRICS_VERSION}.tar.gz.sig",
    'IMAGE="victoriametrics/victoria-metrics@sha256:' + "a" * 64 + '"',
    'IMAGE="victoriametrics/victoria-metrics:v${VICTORIAMETRICS_VERSION}@${VICTORIAMETRICS_VMSINGLE_DIGEST}-extra"',
], ids=["literal", "other-digest", "tag-only", "other-var", "export", "yaml-env",
        "other-arch", "literal-tarball", "suffixed-tarball", "digest-only", "suffixed-image"])
def test_each_way_of_writing_a_value_is_named(text):
    assert problems(_SOURCE + "\n" + text)


def test_a_pin_hash_copied_in_upper_case_is_named():
    assert problems(_pins()["VICTORIAMETRICS_VMUTILS_SHA256"].upper())


def test_the_spellings_the_workflows_use_pass():
    assert not problems(_SOURCE + '\nIMAGE="docker.io/victoriametrics/victoria-metrics:'
                        'v${VICTORIAMETRICS_VERSION}@${VICTORIAMETRICS_VMSINGLE_DIGEST}"\n'
                        'curl "https://x/v${VICTORIAMETRICS_VERSION}/vmutils-linux-amd64-v${VICTORIAMETRICS_VERSION}.tar.gz"')


@pytest.mark.parametrize("path", _SCANNED, ids=lambda p: str(p.relative_to(_REPO)))
def test_no_file_writes_a_vm_value_of_its_own(path):
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, IsADirectoryError):
        return
    assert not problems(text), f"{path.relative_to(_REPO)}: {problems(text)}"
