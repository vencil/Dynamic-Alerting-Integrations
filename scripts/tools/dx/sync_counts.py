#!/usr/bin/env python3
"""sync_counts.py — 把文件裡寫死的計數寫回與來源一致

README 徽章、dev-rules 與 cli-reference 裡有幾句話帶著數字（hook 數、互動工具數、
Rule Pack 數、覆蓋率下限、產生器支援的租戶數）。每個數字都有一個來源檔；本工具
由來源算出數字，改寫那幾句話。決策者指南的成熟度也歸這裡：README 是來源，整段抄過去。
規則清單見 COUNT_RULE_IDS。

用法:
  python3 scripts/tools/dx/sync_counts.py            # 寫回（make sync-counts）
  python3 scripts/tools/dx/sync_counts.py --check    # 只檢查（make version-check）
  python3 scripts/tools/dx/sync_counts.py --dry-run  # 只列出會改什麼

Exit: 0 一致／已寫回；1 計數過期（--check），或有規則失效（NO-SOURCE / MISSING /
DEAD，任何模式都算）；2 規則包來源讀不出來，或目標檔讀寫失敗。

版號不歸這裡管：原始碼只寫佔位版號，發布時由 stamp_release.py 蓋上（ADR-504）。
"""
import ast
import os
import re
import sys
import tomllib
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "lint"))
import _lib_exitcodes  # noqa: E402
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    OutputWriteError, exit_on_output_write_error, is_special_file,
    write_repo_artifacts)
from validate_docs_versions import count_rule_packs  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]


def _coverage_floor():
    """`fail_under` in pyproject.toml: the coverage CI enforces. 0 if unreadable."""
    try:
        with open(REPO_ROOT / "pyproject.toml", "rb") as f:
            return int(tomllib.load(f)["tool"]["coverage"]["report"]["fail_under"])
    except (OSError, KeyError, TypeError, ValueError):
        return 0


def _count_rule_packs():
    """Count Rule Packs with the checker's own counter (#1451).

    ``validate_docs_versions.check_rule_pack_counts`` checks the badge this
    writes, so both read one definition. It reads source YAML that every clone
    has; an empty count surfaces as NO-SOURCE.
    """
    import _lib_consumer_read  # noqa: PLC0415  (validate_docs_versions already loads it)
    try:
        return count_rule_packs()["pack_count"]
    except _lib_consumer_read.ConsumerReadError as exc:
        # #3471: an undeclared YAML among the rule packs, two files of one pack,
        # or a rule file the loader refuses — named, never a traceback and never
        # a count taken around it.
        print(f"ERROR: cannot count the rule packs: {_lib_consumer_read.error_text(exc)}",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)


def _count_jsx_tools():
    """Interactive tools registered in docs/assets/tool-registry.yaml: its
    ``- key:`` entries, nested under ``tools:`` or top-level. 0 if unreadable."""
    registry = REPO_ROOT / "docs" / "assets" / "tool-registry.yaml"
    if not registry.exists():
        return 0
    return len(re.findall(r"^[ \t]*-\s+key:", registry.read_text(encoding="utf-8"),
                          re.MULTILINE))


def _supported_tenants():
    """``generator_service.SUPPORTED_TENANTS`` (#3354), read from the source
    by its AST, not imported: the size of conf.d the generator container's
    default limits are supported for. 0 when the assignment is not a plain
    int literal (the rule then reports NO-SOURCE, never a silent pass)."""
    src = REPO_ROOT / "scripts" / "tools" / "ops" / "generator_service.py"
    if not src.exists():
        return 0
    for node in ast.parse(src.read_text(encoding="utf-8")).body:
        target = (node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1
                  else node.target if isinstance(node, ast.AnnAssign) else None)
        if (isinstance(target, ast.Name) and target.id == "SUPPORTED_TENANTS"
                and isinstance(node.value, ast.Constant) and type(node.value.value) is int):
            return node.value.value
    return 0


def _maturity(readme: str, heading: str) -> str:
    """The list under README's maturity heading, its links as seen from
    docs/getting-started/. "" when the list is not there."""
    path = REPO_ROOT / readme
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    found = re.search(rf"^{heading}\n\n((?:- .+\n)+)", text, re.MULTILINE)
    return found[1].replace("](docs/", "](../") if found else ""


def _count_precommit_hook_stages():
    """Return (auto_count, manual_count, pre_push_count) for hooks.

    `default_stages: [pre-commit]` makes hooks lacking explicit `stages`
    auto-run; `stages: [manual]` and `stages: [pre-push]` opt out.
    """
    config = REPO_ROOT / ".pre-commit-config.yaml"
    if not config.exists():
        return 0, 0, 0

    auto = manual = push = 0
    try:
        # local import — yaml is a transitive dep, not in core (#4111: strict)
        from _lib_yaml_strict import strict_safe_load  # noqa: PLC0415
        cfg = strict_safe_load(config.read_text(encoding="utf-8"))
    except Exception:
        return 0, 0, 0

    for repo in cfg.get("repos", []) or []:
        for hook in repo.get("hooks", []) or []:
            stages = hook.get("stages")
            if stages is None or "pre-commit" in stages:
                auto += 1
            elif "manual" in stages:
                manual += 1
            elif "pre-push" in stages:
                push += 1
            else:
                # Unknown stage — count as auto for safety.
                auto += 1
    return auto, manual, push


# The rule set is a FIXED EXPECTATION, not whatever got built: a rule whose
# source cannot be read must stay and report NO-SOURCE, never vanish.
#
# ⛔ Retiring a rule means editing THREE places: this tuple, the entry in
# `_build_count_rules()`, and PINNED_COUNT_RULE_IDS in
# tests/dx/test_sync_counts.py (#1540). The first two satisfy each other by
# construction; the third puts the edit in front of a reviewer. No message the
# tool prints names this constant: someone racing to green should not be
# pointed at deleting the rule.
COUNT_RULE_IDS = (
    "precommit-hook-breakdown",
    "dev-rules-jsx-tools",
    "readme-rule-pack-badge",
    "readme-coverage-badge",
    "readme-en-coverage-badge",
    "cli-reference-supported-tenants",
    "cli-reference-en-supported-tenants",
    "decision-makers-maturity",
    "decision-makers-en-maturity",
)


def _build_count_rules():
    """One rule per COUNT_RULE_IDS entry, always in that order.

    id           stable identity, pinned by the tests
    file         the document the sentence is in; desc names it to a reader
    pattern      the sentence; replacement is what it becomes
    source       which file feeds the count
    source_ok    False when the count could not be READ: apply_count_updates()
                 reports NO-SOURCE, apart from MISSING (the document is gone)
                 and DEAD (the sentence moved), because the fixes differ
    """
    coverage_floor = _coverage_floor()
    rule_packs = _count_rule_packs()
    jsx_tools = _count_jsx_tools()
    supported = _supported_tenants()
    # No pre-push term (#1689): those guards are not pre-commit hooks, so the
    # config says 0 while the repo runs them from scripts/ops/prepush_dispatch.sh.
    # The pattern still accepts the old three-term sentence and rewrites it.
    auto_n, manual_n, _push_n = _count_precommit_hook_stages()

    rules = [{
        "id": "precommit-hook-breakdown",
        "file": "docs/internal/dev-rules.md",
        "desc": f"dev-rules.md: pre-commit hook breakdown ({auto_n} auto + {manual_n} manual)",
        "pattern": (r"\d+\s+auto-run\s+\+\s+\d+\s+manual-stage"
                    r"(?:\s+\+\s+\d+\s+pre-push)?\s+hooks"),
        "replacement": f"{auto_n} auto-run + {manual_n} manual-stage hooks",
        "source": ".pre-commit-config.yaml (hook stages)",
        "source_ok": auto_n + manual_n > 0,
    }, {
        "id": "dev-rules-jsx-tools",
        "file": "docs/internal/dev-rules.md",
        "desc": f"dev-rules.md: JSX 互動工具 count ({jsx_tools} tools)",
        "pattern": r"專案有\s+\*\*\d+\s+個\s+JSX\s+互動工具\*\*",
        "replacement": f"專案有 **{jsx_tools} 個 JSX 互動工具**",
        "source": "docs/assets/tool-registry.yaml",
        "source_ok": jsx_tools > 0,
    }, {
        "id": "readme-rule-pack-badge",
        "file": "README.md",
        "desc": f"README.md: Rule Pack badge ({rule_packs} packs)",
        "pattern": r"badge/rule%20packs-(\d+)-orange",
        "replacement": f"badge/rule%20packs-{rule_packs}-orange",
        "source": "validate_docs_versions.count_rule_packs "
                  "(rule-packs/, the compiled packs left out)",
        "source_ok": rule_packs > 0,
    }]
    for id_, readme in (("readme-coverage-badge", "README.md"),
                        ("readme-en-coverage-badge", "README.en.md")):
        rules.append({
            "id": id_,
            "file": readme,
            "desc": f"{readme}: coverage badge (≥{coverage_floor}%)",
            "pattern": r"badge/coverage-%E2%89%A5\d+%25-green",
            "replacement": f"badge/coverage-%E2%89%A5{coverage_floor}%25-green",
            "source": "pyproject.toml [tool.coverage.report] fail_under",
            "source_ok": coverage_floor > 0,
        })
    # #3354: the size the generator container's default limits are measured for.
    for id_, doc, pattern, text in (
            ("cli-reference-supported-tenants", "cli-reference.md",
             r"支援的 conf\.d 規模是 \*\*\d+ 個租戶\*\*",
             f"支援的 conf.d 規模是 **{supported} 個租戶**"),
            ("cli-reference-en-supported-tenants", "cli-reference.en.md",
             r"supported for a conf\.d of \*\*\d+ tenants\*\*",
             f"supported for a conf.d of **{supported} tenants**")):
        rules.append({
            "id": id_,
            "file": f"docs/{doc}",
            "desc": f"{doc}: generator supported size ({supported} tenants)",
            "pattern": pattern,
            "replacement": text,
            "source": "scripts/tools/ops/generator_service.py SUPPORTED_TENANTS",
            "source_ok": supported > 0,
        })

    for id_, readme, heading, doc in (
            ("decision-makers-maturity", "README.md", "## 成熟度", "for-decision-makers.md"),
            ("decision-makers-en-maturity", "README.en.md", "## Maturity", "for-decision-makers.en.md")):
        maturity = _maturity(readme, heading)
        rules.append({
            "id": id_,
            "file": f"docs/getting-started/{doc}",
            "desc": f"{doc}: maturity list",
            "pattern": r"(?s)<!-- MATURITY_START -->\n.*?<!-- MATURITY_END -->",
            "replacement": f"<!-- MATURITY_START -->\n{maturity}<!-- MATURITY_END -->",
            "source": f"{readme} {heading}",
            "source_ok": bool(maturity),
        })

    built = tuple(r["id"] for r in rules)
    if built != COUNT_RULE_IDS:
        raise AssertionError(
            f"_build_count_rules() produced {built}, expected {COUNT_RULE_IDS}. "
            f"Adding or removing a count rule means updating the pinned "
            f"expectation in the same edit; see the comment above it.")
    return rules


def _read_target(path: Path) -> str:
    """A rule target's text (#3981). A file that is not regular is refused
    before the read (a FIFO would block it); a read error or non-UTF-8 text
    is ``OutputWriteError(action="read")``, rc 2 at `main`, not the crash
    handler. The stdin-tolerant test: `--check` only reads."""
    if is_special_file(path):
        raise OutputWriteError(path, OSError(None, "not a regular file"), action="read")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OutputWriteError(path, exc, action="read") from exc
    except UnicodeDecodeError as exc:  # a ValueError: the crash handler's, before
        raise OutputWriteError(path, OSError(None, f"not UTF-8 ({exc.reason})"),
                               action="read") from exc


def apply_count_updates(write=True):
    """Run every count rule; return a list of (status, desc, detail).

    Several rules edit one file, so each edits the text the ones before it
    left. The changed files are written together at the end:
    write_repo_artifacts judges every target writable before the first is
    written (#4250).
    """
    changes = []
    original: dict[Path, str] = {}
    texts: dict[Path, str] = {}

    for rule in _build_count_rules():
        if not rule["source_ok"]:
            changes.append((
                "NO-SOURCE", rule["desc"],
                f"count source unreadable: {rule['source']} — this rule has "
                f"no number to sync, so {rule['file']} keeps whatever it "
                f"says today. Restore the source."))
            continue
        path = REPO_ROOT / rule["file"]
        if not path.exists():
            changes.append((
                "MISSING", rule["desc"],
                f"file not found: {rule['file']} — this rule syncs no count. "
                f"Fix the \"file\" path in _build_count_rules(), or delete the "
                f"rule if its target is gone."))
            continue
        if path not in texts:
            original[path] = texts[path] = _read_target(path)
        found = [m.group(0) for m in re.finditer(rule["pattern"], texts[path])]
        if not found:
            changes.append((
                "DEAD", rule["desc"],
                f"pattern {rule['pattern']!r} matched NOTHING in {rule['file']} "
                f"— the sentence this count is embedded in changed shape, so "
                f"the count stopped being synced. Fix the \"pattern\"."))
        elif all(text == rule["replacement"] for text in found):
            changes.append(("OK", rule["desc"], "already up to date"))
        else:
            texts[path] = re.sub(rule["pattern"], lambda _m, r=rule: r["replacement"],
                                 texts[path])
            changes.append(("UPDATE", rule["desc"],
                            f"{' / '.join(sorted(set(found)))} → {rule['replacement']}"))

    if write:
        write_repo_artifacts([(p, t) for p, t in texts.items() if t != original[p]])
    return changes


_ICONS = {"UPDATE": "📝", "OK": "✅", "DEAD": "❌", "MISSING": "❌", "NO-SOURCE": "❌"}


@exit_on_output_write_error
def main(argv: "list[str] | None" = None) -> int:
    """CLI entry point: 計數同步."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="把文件裡寫死的計數寫回與來源一致（hook、互動工具、Rule Pack、"
                    "覆蓋率下限、產生器支援的租戶數）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="只檢查不寫入；計數過期時 exit 1")
    mode.add_argument("--dry-run", action="store_true",
                      help="只列出會改什麼，不寫入")
    args = parser.parse_args(argv)

    changes = apply_count_updates(write=not (args.check or args.dry_run))
    for status, desc, detail in changes:
        tag = "" if status in ("OK", "UPDATE") else f"[{status}] "
        print(f"  {_ICONS[status]} {tag}{desc}: {detail}")

    updates = sum(status == "UPDATE" for status, _, _ in changes)
    broken = sum(status not in ("OK", "UPDATE") for status, _, _ in changes)
    # A broken rule syncs nothing, so it fails in every mode: a plain run must
    # not report "done" over a sentence it never touched.
    if broken:
        print(f"\n❌ {broken} count rule(s) could not sync their sentence; "
              f"each line above says what to fix.")
    if args.check and updates:
        print(f"\n❌ {updates} count(s) are outdated. Run `make sync-counts`.")
        return EXIT_VIOLATION
    if broken:
        return EXIT_VIOLATION
    if args.dry_run:
        print(f"\n🔍 Dry run: {updates} count(s) would be updated.")
    elif args.check:
        print("\n✅ All counts are up to date.")
    else:
        print(f"\n✅ Done. {updates} count(s) updated.")
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
