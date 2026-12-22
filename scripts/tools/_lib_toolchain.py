"""Read toolchain/<tool>.env — the one place a pinned tool's version and checksum are written.

Each file is ``KEY=VALUE`` lines and ``#`` comments, so the same bytes are
sourced by bash, ``include``-d by make and read here. A value may use
``${KEY}`` of a key set above it in the same file; nothing else is
expanded, and a value is never quoted (bash, make and this reader would
disagree on quotes). docs/internal/toolchain-versions.md describes the format;
tests/shared/test_toolchain_single_source.py holds every other file to it.
"""
from __future__ import annotations

import re
from pathlib import Path

TOOLCHAIN_DIR = Path(__file__).resolve().parents[2] / "toolchain"

_LINE = re.compile(r"([A-Z][A-Z0-9_]*)=([^\s\"'\\]*)")
_REF = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")

#: The second copies the single-source guard permits, because the file that
#: holds them cannot read a pin file: tool -> ((path, regex whose group 1 is
#: the copy, the pin key the copy must equal, prefix the copy adds), ...).
#: scripts/tools/dx/toolchain_fixup.py rewrites them.
MIRRORS: "dict[str, tuple[tuple[str, str, str, str], ...]]" = {
    "actionlint": ((".pre-commit-config.yaml",
                    r"(?m)^\s*-\s*repo:\s*https://github\.com/rhysd/actionlint\s*\n\s*rev:\s*v(\S+)\s*$",
                    "ACTIONLINT_VERSION", "v"),),
    # The devcontainers go feature takes the version without `v` (it adds one).
    "golangci-lint": ((".devcontainer/devcontainer.json",
                       r'"golangciLintVersion"\s*:\s*"([^"]+)"',
                       "GOLANGCI_LINT_VERSION", ""),),
    "helm": ((".devcontainer/devcontainer.json", r'"helm"\s*:\s*"([^"]+)"', "HELM_VERSION", ""),),
}


class ToolchainError(ValueError):
    """A pin file that is missing or not in the format above."""


def parse(text: str, name: str = "<pin file>") -> "dict[str, str]":
    """The keys of one pin file's *text*, ``${KEY}`` references expanded."""
    out: "dict[str, str]" = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.fullmatch(line)
        if m is None:
            raise ToolchainError(f"{name}:{n}: not KEY=VALUE (no quotes, no spaces): {raw!r}")
        key, value = m.groups()
        if key in out:
            raise ToolchainError(f"{name}:{n}: {key} is set twice")

        def _expand(ref: "re.Match[str]", line_no: int = n) -> str:
            if ref.group(1) not in out:
                raise ToolchainError(f"{name}:{line_no}: ${{{ref.group(1)}}} is not set above it")
            return out[ref.group(1)]

        out[key] = _REF.sub(_expand, value)
    return out


def load(tool: str, directory: Path = TOOLCHAIN_DIR) -> "dict[str, str]":
    """The keys of toolchain/<tool>.env."""
    path = directory / f"{tool}.env"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ToolchainError(f"cannot read {path}: {exc}") from exc
    return parse(text, f"toolchain/{tool}.env")


def get(tool: str, key: str, directory: Path = TOOLCHAIN_DIR) -> str:
    """One key of toolchain/<tool>.env; a missing key is an error, never a default."""
    pins = load(tool, directory)
    if not pins.get(key):
        raise ToolchainError(f"toolchain/{tool}.env does not set {key}")
    return pins[key]


def tools(directory: Path = TOOLCHAIN_DIR) -> "list[str]":
    """Every tool with a pin file."""
    return sorted(p.stem for p in directory.glob("*.env"))
