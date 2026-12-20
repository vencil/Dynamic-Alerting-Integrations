#!/usr/bin/env python3
"""AI-file reference gate — product docs do not depend on agent files (#5041).

WHY: the agent files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.agents/`,
`.claude/`, `.cursor/`, `.github/instructions/`, and `docs/internal/agents/`,
the docs written for agents alone) and the product docs have
different lifecycles and different readers. The dependency is one-way: agent
files may point at product docs, product docs do not point back. A product doc
that cites an agent file couples the two, so reorganising the agent layer
forces edits across the public docs (#5041 measured this: a version sentence in
the agent file made four version lints read it, and two public pages told
operators to keep "CLAUDE.md" in sync).

WHAT IS SCANNED: the published product surfaces — `docs/**/*.md` outside
`docs/internal/`, `rule-packs/**/*.md`, `components/*/README*.md` and the root
`README*.md`. `docs/internal/` is the maintainers' working area (the agent-only docs sit
in its `agents/` folder); changelogs are history and are not scanned.

EXEMPT: a doc whose front matter `audience:` lists `ai-agent` (or
`ai-agents`) is written FOR
agents (an ADR about how agents find the planning index, say) and may cite
agent files. The root READMEs may name `AGENTS.md` only: it is the
cross-vendor entry point the AGENTS.md standard defines, so a repo front page
pointing agents at it is the intended shape, not a coupling.

Exit codes (scripts/tools/_lib_exitcodes.py): 0 clean / 1 violation / 2 caller error.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]

# ⚠️ Must cover everything the pre-commit `files:` pattern triggers on.
SCAN_GLOBS = (
    "docs/**/*.md",
    "rule-packs/**/*.md",
    "components/*/README*.md",
    "README*.md",
)
EXCLUDED_PREFIXES = ("docs/internal/",)
_CHANGELOG_RE = re.compile(r"(?:^|/)CHANGELOG[^/]*\.md$")
ROOT_READMES = frozenset({"README.md", "README.en.md"})
# Both spellings are in use in front matter today.
AGENT_AUDIENCES = frozenset({"ai-agent", "ai-agents"})

# A reference to an agent file. The lookbehinds keep `MY-AGENTS.md` and
# `foo.claude/` out; `tools/portal/CLAUDE.md` is still a reference.
_AI_REF_RE = re.compile(
    r"(?<![\w.-])(?P<file>AGENTS|CLAUDE|GEMINI)\.md\b"
    r"|(?<![\w.-])\.(?P<dir>agents|claude|cursor)/"
    r"|(?<![\w-])\.github/instructions/"
    # docs/internal/agents/ as a path from the repo root (`docs/internal/agents`)
    # or from a doc (`internal/agents`, `./internal/agents`, `../internal/agents`).
    # The path has to start the token, so another tree's package
    # (`components/x/internal/agents/`) or another site's URL
    # (`https://example.org/docs/internal/agents/`) is not a reference.
    r"|(?<![\w./:-])(?:docs/|\./|(?:\.\./)+)?internal/agents(?![\w.-])")

_FRONT_MATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

def _strip_comment(value: str) -> str:
    return value.split("#", 1)[0].strip()


def _audience(front_matter: str) -> "list[str] | None":
    """The front matter's `audience:` items, inline `[a, b]` or a block of
    `- a` lines; comments and blank lines are ignored. None when absent."""
    lines = front_matter.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("audience:"):
            continue
        rest = _strip_comment(line[len("audience:"):])
        if rest.startswith("[") and rest.endswith("]"):
            return [a for a in rest[1:-1].split(",")]
        if rest:
            return [rest]
        items = []
        for nxt in lines[i + 1:]:
            body = _strip_comment(nxt)
            if not body:
                continue
            if not body.startswith("-"):
                break
            items.append(body[1:])
        return items
    return None


def is_for_agents(text: str) -> bool:
    """True when the front matter's `audience:` list names `ai-agent`."""
    fm = _FRONT_MATTER_RE.match(text)
    if fm is None:
        return False
    items = _audience(fm.group(1))
    if items is None:
        return False
    names = {a.strip().strip("'\"") for a in items}
    return bool(names & AGENT_AUDIENCES)


def violations_in(rel: str, text: str) -> list[tuple[int, str]]:
    """(line, text) of each agent-file reference `rel` may not make."""
    if is_for_agents(text):
        return []
    out: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in _AI_REF_RE.finditer(line):
            if rel in ROOT_READMES and m.group("file") == "AGENTS":
                continue
            out.append((lineno, line.strip()[:160]))
            break
    return out


def scan(root: Path) -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []
    seen: set[Path] = set()
    for pattern in SCAN_GLOBS:
        for path in root.glob(pattern):
            # docs/README-root*.md are symlinks to the root READMEs: judge the
            # file once, under the path it really lives at.
            real = path.resolve()
            if not real.is_file() or real in seen:
                continue
            seen.add(real)
            try:
                rel = real.relative_to(root.resolve()).as_posix()
            except ValueError:
                # A link that leaves the checkout is not a product doc of
                # this repository: never open what it points at.
                continue
            if rel.startswith(EXCLUDED_PREFIXES) or _CHANGELOG_RE.search(rel):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise SystemExit(f"ERROR: cannot read {rel}: {exc}") from exc
            findings.extend((rel, n, t) for n, t in violations_in(rel, text))
    return sorted(findings)


def main() -> "int | Report":
    parser = ToolArgumentParser(
        description=i18n_text(
            "產品文件不得引用 AI 檔（AGENTS.md、CLAUDE.md、.agents/ 等；#5041）",
            "Product docs must not reference agent files (AGENTS.md, CLAUDE.md, .agents/, ...; #5041)"))
    parser.add_argument("--json", action="store_true", dest="json_output",
                        help=i18n_text(
                            "stdout 輸出機器可讀 JSON（人類訊息一律走 stderr）",
                            "emit machine-readable JSON on stdout (human messages go to stderr)"))
    args = parser.parse_args()

    if not REPO_ROOT.is_dir():
        print(f"ERROR: repo root not found: {REPO_ROOT}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    findings = scan(REPO_ROOT)
    if not args.json_output:
        for f, n, t in findings:
            print(f"{f}:{n}: {t}", file=sys.stderr)
    if findings:
        print(i18n_text(
            f"\n{len(findings)} 處產品文件引用了 AI 檔。AI 檔可以指向產品文件，反過來不行（#5041）。\n"
            "把那句改成指向產品文件本身；若這份文件本來就是寫給 agent 的，在 front matter 的\n"
            "audience 加上 ai-agent。",
            f"\n{len(findings)} product-doc reference(s) to agent files. Agent files may point at\n"
            "product docs, not the other way round (#5041). Point the sentence at the product doc\n"
            "itself; if the doc is written for agents, add ai-agent to its front-matter audience."),
            file=sys.stderr)
    status = EXIT_VIOLATION if findings else EXIT_OK
    if args.json_output:
        return Report({
            "tool": "check-ai-file-refs",
            "violations": [{"file": f, "line": n, "text": t} for f, n, t in findings],
            "count": len(findings),
        }, status)
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
