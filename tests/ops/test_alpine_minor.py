"""Every Alpine-based image this repo builds FROM is on one Alpine minor (#5021 PR-4).

The images had split: python / node / nginx on alpine3.23, golang and
`alpine:` on 3.25. Each tag is bumped on its own (Renovate, or by hand with a
CVE), so the split grows silently: two musl / OpenSSL / busybox generations to
patch and scan, and a binary built on one and run on the other. One minor,
except an image whose upstream has not published that minor yet — listed in
LAG with the reason, and the entry is refused once the image catches up.

Scope: every `FROM` in a tracked Dockerfile, builder stages included (a
builder's libc is what the binary links against), plus image: lines in
compose files under tests/ that pin an Alpine python.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from _tree import repo_files

REPO = Path(__file__).resolve().parents[2]

#: image name -> why it may sit on an older Alpine minor than the rest.
LAG = {
    "nginx": "upstream publishes no nginx:*-alpine3.25 tag (latest alpine3.24, "
             "checked against Docker Hub 2026-12-19); da-portal stays on its "
             "current tag until one exists",
}

_FROM = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", re.MULTILINE | re.IGNORECASE)
_IMAGE = re.compile(r"^\s*image:\s*(\S+)", re.MULTILINE)


def alpine_minor(ref: str) -> tuple[str, str] | None:
    """(image name, alpine minor) for an Alpine-based ref, else None. PURE."""
    ref = ref.split("@", 1)[0]
    name, _, tag = ref.rpartition(":")
    if not name:
        return None
    name = name.rsplit("/", 1)[-1]
    if name == "alpine":
        m = re.fullmatch(r"(\d+\.\d+)(?:\.\d+)?", tag)
        return (name, m.group(1)) if m else None
    m = re.search(r"-alpine(\d+\.\d+)(?:$|-)", tag)
    return (name, m.group(1)) if m else None


def _unquote(value: str) -> str:
    """A compose `image:` may be a quoted YAML scalar. PURE."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _sites() -> list[tuple[str, str, str]]:
    out = []
    for path in repo_files():
        rel = path.relative_to(REPO).as_posix()
        base = rel.rsplit("/", 1)[-1]
        if base.startswith("Dockerfile"):
            rx = _FROM
        elif rel.startswith("tests/") and "compose" in base and base.endswith((".yml", ".yaml")):
            rx = _IMAGE
        else:
            continue
        for ref in rx.findall((REPO / rel).read_text(encoding="utf-8")):
            hit = alpine_minor(_unquote(ref))
            if hit:
                out.append((rel, hit[0], hit[1]))
    return out


def violations(sites: list[tuple[str, str, str]], lag: dict[str, str]) -> list[str]:
    """PURE. The reference minor is the newest one any non-lagging image uses."""
    leaders = [m for _f, name, m in sites if name not in lag]
    if not leaders:
        return ["no Alpine image outside LAG — nothing to compare against"]
    ref = max(leaders, key=lambda v: tuple(int(x) for x in v.split(".")))
    out = [f"{f}: {name} on alpine{m}, the rest on alpine{ref}"
           for f, name, m in sites if name not in lag and m != ref]
    for name in lag:
        mine = [m for _f, n, m in sites if n == name]
        if not mine:
            out.append(f"LAG names {name}, which no Dockerfile uses any more — drop the entry")
        elif all(m == ref for m in mine):
            out.append(f"LAG names {name}, which is on alpine{ref} now — drop the entry")
    return out


def test_one_alpine_minor() -> None:
    sites = _sites()
    names = {n for _f, n, _m in sites}
    assert {"python", "golang", "alpine"} <= names, f"the scan lost the images: {sites}"
    problems = violations(sites, LAG)
    assert not problems, "\n".join(problems)


def test_the_rule_can_fail() -> None:
    sites = [("a/Dockerfile", "golang", "3.25"), ("b/Dockerfile", "python", "3.23"),
             ("c/Dockerfile", "nginx", "3.23")]
    assert [p.split(":")[0] for p in violations(sites, {"nginx": "x"})] == ["b/Dockerfile"]
    caught_up = [("a/Dockerfile", "golang", "3.25"), ("c/Dockerfile", "nginx", "3.25")]
    assert "drop the entry" in violations(caught_up, {"nginx": "x"})[0]
    assert "no Dockerfile" in violations(sites[:1], {"gone": "x"})[0]


def test_alpine_minor_reads_the_tag_shapes() -> None:
    assert alpine_minor("golang:1.26.12-alpine3.25") == ("golang", "3.25")
    assert alpine_minor("node:24-alpine3.25@sha256:ab") == ("node", "3.25")
    assert alpine_minor("alpine:3.25.0") == ("alpine", "3.25")
    assert alpine_minor("docker.io/library/nginx:1.31-alpine3.23-slim") == ("nginx", "3.23")
    assert alpine_minor("python:3.14.10-slim") is None
    assert alpine_minor("scratch") is None
    for quoted in ('"python:3.14.10-alpine3.23"', "'python:3.14.10-alpine3.23'"):
        assert alpine_minor(_unquote(quoted)) == ("python", "3.23")
