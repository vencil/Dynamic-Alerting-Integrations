#!/usr/bin/env python3
"""The Docker Hub images CI pulls, and where CI pulls them from (#4917).

On 2026-12-16 Docker Hub refused every pull from GitHub's runners for hours
(`unauthorized: incorrect username or password`, `toomanyrequests: too many
failed login attempts`) and ~30 required jobs went red on PRs and main alike.
CI therefore pulls each Docker Hub image it needs from a copy under
ghcr.io/<owner>/ci-mirror/, made by the `Image Mirror` job of ci.yml.

There is no list of those images to keep: `refs` derives it from the files
that already pin them, every one by digest —

  rule-packs/threshold-registry.yaml   each `exporters:` entry and its `server:`
                                       (Exporter Capture)
  scripts/ops/exporter_queries_runtime.sh --images
                                       the database and query-exporter images
                                       (Lint Rule Packs, Exporter Queries Runtime)
  k8s/03-monitoring/deployment-alertmanager.yaml
                                       prom/alertmanager, for amtool (Python Tests)
  tests/federation-e2e/*compose.yml and helm/victorialogs vmauth
                                       (Federation E2E)

and a ref there that carries no digest stops the run: a tag alone could serve
other bytes from the mirror than from Docker Hub.

Subcommands:
  refs                    every Docker Hub ref above, `repo:tag@digest`, one a line
  mirror-ref REF          the ref to pull for REF: REF itself, unless
                          CI_IMAGE_MIRROR is set and REF is on Docker Hub — then
                          $CI_IMAGE_MIRROR/<path>:<tag>@<digest>, the same digest,
                          so what is pulled is still checked against the pin
  am-image                the prom/alertmanager ref of the k8s manifest
  compose-override COMPOSE OUT
                          a compose override for one federation compose file,
                          setting each of its services' image to its mirror-ref;
                          with CI_IMAGE_MIRROR unset it sets nothing (an empty
                          `services: {}`), so the caller passes it either way
  sync                    copy each ref the mirror lacks into it (crane, already
                          logged in to both registries); a ref already there is
                          one HEAD request

Exit: 0 ok / 1 a ref carries no digest / 2 could not run.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "tools"))
from _lib_registry import DOCKER_HUB, InvalidRef, parse_ref  # noqa: E402
from _lib_yaml_strict import strict_safe_load, strict_safe_load_all  # noqa: E402

REGISTRY = ROOT / "rule-packs" / "threshold-registry.yaml"
QUERIES_RUNTIME = ROOT / "scripts" / "ops" / "exporter_queries_runtime.sh"
AM_MANIFEST = ROOT / "k8s" / "03-monitoring" / "deployment-alertmanager.yaml"
FED_DIR = ROOT / "tests" / "federation-e2e"
COMPOSE_FILES = (FED_DIR / "docker-compose.yml", FED_DIR / "victorialogs-compose.yml")
VMAUTH_VALUES = ROOT / "helm" / "victorialogs" / "values.yaml"

MIRROR_ENV = "CI_IMAGE_MIRROR"


class CannotRun(Exception):
    """A source that cannot be read: exit 2, never a verdict."""


def _load(path: Path):
    try:
        with path.open(encoding="utf-8") as fh:
            return strict_safe_load(fh)
    except (OSError, ValueError) as exc:  # yaml errors are ValueErrors
        raise CannotRun(f"cannot read {path.relative_to(ROOT)}: {exc}") from exc


def _registry_refs() -> list[str]:
    refs = []
    for pack in (_load(REGISTRY).get("packs") or {}).values():
        for entry in (pack or {}).get("exporters") or []:
            for e in (entry, entry.get("server")):
                if e:
                    refs.append(f"{e['image']}:{e['tag']}@{e['digest']}")
    return refs


def _queries_runtime_refs() -> list[str]:
    try:
        out = subprocess.run(["bash", str(QUERIES_RUNTIME), "--images"], capture_output=True,
                             text=True, encoding="utf-8", timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise CannotRun(f"exporter_queries_runtime.sh --images failed: {exc}") from exc
    return out.split()


def am_image() -> str:
    try:
        docs = list(strict_safe_load_all(AM_MANIFEST.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise CannotRun(f"cannot read {AM_MANIFEST.relative_to(ROOT)}: {exc}") from exc
    found = [c["image"] for d in docs if d
             for c in (((d.get("spec") or {}).get("template") or {}).get("spec") or {}).get("containers") or []
             if c.get("image", "").startswith("prom/alertmanager:")]
    if len(found) != 1:
        raise CannotRun(f"{AM_MANIFEST.relative_to(ROOT)}: {len(found)} prom/alertmanager containers, want 1")
    return found[0]


def _compose_services() -> dict[str, dict]:
    """{(file name, service): service} of both federation compose files."""
    services = {}
    for f in COMPOSE_FILES:
        for name, svc in (_load(f).get("services") or {}).items():
            services[(f.name, name)] = svc
    return services


def vmauth_image() -> str:
    image = _load(VMAUTH_VALUES)["auth"]["image"]
    return f"{image['repository']}:{image['tag']}@{image['digest']}"


def _compose_refs() -> list[str]:
    refs = [svc["image"] for svc in _compose_services().values() if "image" in svc]
    return refs + [vmauth_image()]


def on_docker_hub(ref: str) -> bool:
    return parse_ref(ref).host == DOCKER_HUB


def refs() -> list[str]:
    every = _registry_refs() + _queries_runtime_refs() + [am_image()] + _compose_refs()
    return sorted({r for r in every if on_docker_hub(r)})


def mirror_ref(ref: str, mirror: str | None) -> str:
    """*ref* under *mirror*: the same path (``library/`` spelled out), tag and
    digest. A ref that is not on Docker Hub, or no mirror, is *ref* itself."""
    if not mirror or not on_docker_hub(ref):
        return ref
    name, _, digest = ref.partition("@")
    path = parse_ref(name).repository
    tag = name.rsplit("/", 1)[-1].partition(":")[2]
    return f"{mirror.rstrip('/')}/{path}:{tag}" + (f"@{digest}" if digest else "")


def compose_override(compose: Path, mirror: str | None) -> dict:
    """Only the services of *compose*: an override naming a service the file
    lacks would add that service to the stack."""
    services = {}
    if mirror:
        for name, svc in (_load(compose).get("services") or {}).items():
            if "image" in svc:
                services[name] = {"image": mirror_ref(svc["image"], mirror)}
    return {"services": services}


def undigested(found: list[str]) -> list[str]:
    return [r for r in found if "@" not in r]


def sync(found: list[str], mirror: str, crane: str) -> int:
    copied = 0
    for ref in found:
        target = mirror_ref(ref, mirror)
        digest = ref.partition("@")[2]
        have = subprocess.run([crane, "digest", target], capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
        if have.returncode == 0 and have.stdout.strip() == digest:
            continue
        source = f"{ref.partition('@')[0].rpartition(':')[0]}@{digest}"
        print(f"ci_image_mirror: copying {source} -> {target.partition('@')[0]}", flush=True)
        # One push at a time: on the first CI run GHCR answered DENIED to a manifest of a
        # package that did not exist yet while crane pushed its sibling manifests in
        # parallel; the package before it, whose manifests landed one by one, went through.
        done = subprocess.run([crane, "copy", source, target.partition("@")[0], "--jobs", "1"],
                              timeout=1800)
        if done.returncode != 0:
            raise CannotRun(f"crane copy {source} failed (rc {done.returncode})")
        check = subprocess.run([crane, "digest", target], capture_output=True, text=True,
                               encoding="utf-8", timeout=120)
        if check.returncode != 0 or check.stdout.strip() != digest:
            raise CannotRun(f"{target} does not resolve to {digest} after the copy")
        copied += 1
    print(f"ci_image_mirror: {len(found)} refs, {copied} copied, {len(found) - copied} already mirrored")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ci_image_mirror.py", description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("refs")
    p = sub.add_parser("mirror-ref")
    p.add_argument("ref")
    sub.add_parser("am-image")
    p = sub.add_parser("compose-override")
    p.add_argument("compose", type=Path)
    p.add_argument("out", type=Path)
    sub.add_parser("sync")
    args = ap.parse_args(argv)
    mirror = os.environ.get(MIRROR_ENV) or None
    try:
        if args.cmd == "mirror-ref":
            print(mirror_ref(args.ref, mirror))
            return 0
        if args.cmd == "am-image":
            print(am_image())
            return 0
        if args.cmd == "compose-override":
            import yaml  # noqa: PLC0415
            try:
                args.out.write_text(yaml.safe_dump(compose_override(args.compose, mirror),
                                                   sort_keys=False), encoding="utf-8", newline="\n")
            except OSError as exc:
                raise CannotRun(f"cannot write {args.out}: {exc}") from exc
            return 0
        found = refs()
        bad = undigested(found)
        if bad:
            for r in bad:
                print(f"ci_image_mirror: {r} is pulled by CI with no @sha256 digest", file=sys.stderr)
            return 1
        if args.cmd == "refs":
            print("\n".join(found))
            return 0
        if not mirror:
            raise CannotRun(f"sync needs {MIRROR_ENV}")
        crane = shutil.which("crane")
        if not crane:
            raise CannotRun("sync needs crane on PATH")
        return sync(found, mirror, crane)
    except (CannotRun, InvalidRef, KeyError, subprocess.SubprocessError) as exc:
        print(f"ci_image_mirror: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
