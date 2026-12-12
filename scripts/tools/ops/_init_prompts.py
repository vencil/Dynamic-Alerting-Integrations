"""The interactive questions `da-tools init` asks. Every read goes through
`_lib_prompt.prompt_line` (#3822): an unreadable stdin is rc 2, named.
"""
from __future__ import annotations

import argparse
import sys
from typing import Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_exitcodes import CallerError  # noqa: E402
from _lib_prompt import prompt_line  # noqa: E402
import _init_lang  # noqa: E402
from _init_pins import DA_TOOLS_IMAGE  # noqa: E402
from _init_confd_content import (  # noqa: E402
    RULE_PACK_CATALOG, _auto_enabled_rule_packs, _selectable_rule_packs,
)
from _init_validate import _validate_tenant_name  # noqa: E402


# ============================================================
# Interactive prompts
# ============================================================

# #3822: what an interactive run that cannot read stdin is told to do instead.
_NO_PROMPT_REMEDY = {
    'zh': '不經提示執行：--non-interactive --tenants <name>[,<name>...]'
          '（可再加 --ci / --deploy / --rule-packs）。',
    'en': 'To run without prompts: --non-interactive --tenants <name>[,<name>...] '
          '(plus --ci / --deploy / --rule-packs as needed).',
}


def _ask(prompt: str) -> str:
    """One interactive answer (#3822): `prompt_line`, naming --non-interactive."""
    lang = 'zh' if _init_lang.CLI_LANG == 'zh' else 'en'
    return prompt_line(prompt, remedy=_NO_PROMPT_REMEDY[lang], lang=lang)


def _prompt_choice(prompt_text: str, choices: list[str], default: str) -> str:
    """Prompt user to choose from a list."""
    while True:
        print(f"\n{prompt_text}")
        for i, c in enumerate(choices, 1):
            marker = ' (default)' if c == default else ''
            print(f"  {i}. {c}{marker}")
        raw = _ask(f"\n> ").strip()
        if not raw:
            return default
        if raw in choices:
            return raw
        try:
            idx = int(raw)
            if 1 <= idx <= len(choices):
                return choices[idx - 1]
        except ValueError:
            pass
        print(f"  Invalid choice. Please enter 1-{len(choices)} or a value from the list.")


def _prompt_multi(prompt_text: str, choices: list[str], defaults: Optional[list[str]] = None) -> list[str]:
    """Prompt user to select multiple items."""
    is_zh = _init_lang.CLI_LANG == 'zh'
    print(f"\n{prompt_text}")
    for idx, c in enumerate(choices, 1):
        label = RULE_PACK_CATALOG.get(c, {}).get('label', c)
        marker = ' *' if defaults and c in defaults else ''
        print(f"  {idx:2d}. {c:20s} ({label}){marker}")

    # Show auto-enabled packs as info
    auto = _auto_enabled_rule_packs()
    if auto:
        tag = "自動啟用，無需選擇" if is_zh else "auto-enabled, no selection needed"
        print(f"\n  [{tag}]")
        for a in auto:
            label = RULE_PACK_CATALOG[a]['label']
            print(f"   ✓ {a:20s} ({label})")

    if defaults:
        default_str = ','.join(defaults)
        hint = f" (default: {default_str})" if _init_lang.CLI_LANG == 'en' else f" (預設: {default_str})"
    else:
        hint = ""

    # An entry that is neither a choice nor its number is named and the
    # question asked again: it used to be dropped without a word (and an
    # answer of typos only fell back to the defaults). A choice given twice
    # is kept once, where it first appears.
    while True:
        raw = _ask(f"\nEnter numbers or names, comma-separated{hint}\n> ").strip()
        if not raw:
            return list(defaults or [])
        selected, unknown = [], []
        for token in (t.strip() for t in raw.split(',')):
            if not token:
                continue
            if token in choices:
                pick = token
            elif token.isascii() and token.isdigit() and 1 <= int(token) <= len(choices):
                pick = choices[int(token) - 1]
            else:
                unknown.append(token)
                continue
            if pick not in selected:
                selected.append(pick)
        if unknown:
            print(("  無法辨識: " if is_zh else "  Not a choice: ") + ", ".join(unknown)
                  + ("，請重新輸入。" if is_zh else "; try again."))
            continue
        if selected:
            return selected


def _prompt_text(prompt_text: str, default: str = '') -> str:
    """Prompt for free-text input."""
    hint = f" [{default}]" if default else ""
    raw = _ask(f"\n{prompt_text}{hint}\n> ").strip()
    return raw or default


def _interactive_flow(ci_choices: list[str], deploy_choices: list[str]) -> dict:
    """Run interactive prompts and return config dict.

    `ci_choices` / `deploy_choices` are the parser's own `choices` for
    `--ci` / `--deploy` (`init_project._parser_choices`), so the interactive
    path offers exactly what the CLI validates.
    """
    is_zh = _init_lang.CLI_LANG == 'zh'

    print("=" * 60)
    print("  da-tools init — Dynamic Alerting 整合初始化" if is_zh
          else "  da-tools init — Dynamic Alerting Integration Setup")
    print("=" * 60)

    ci = _prompt_choice(
        "選擇 CI/CD 平台:" if is_zh else "Select CI/CD platform:",
        ci_choices,
        'both',
    )

    deploy = _prompt_choice(
        "選擇部署方式:" if is_zh else "Select deployment method:",
        deploy_choices,
        'kustomize',
    )

    rule_packs = _prompt_multi(
        "選擇 Rule Packs (你的監控對象):" if is_zh else "Select Rule Packs (what you're monitoring):",
        _selectable_rule_packs(),
        ['mariadb', 'kubernetes'],
    )

    tenant_str = _prompt_text(
        "輸入租戶名稱 (逗號分隔):" if is_zh else "Enter tenant names (comma-separated):",
        'db-a,db-b',
    )
    tenants = [t.strip() for t in tenant_str.split(',') if t.strip()]

    # Validate tenant names
    invalid_names = [t for t in tenants if not _validate_tenant_name(t)]
    if invalid_names:
        warn = "⚠️  以下租戶名稱不符合 K8s 命名規範" if is_zh else "⚠️  Invalid tenant names (K8s convention: lowercase, alphanumeric, hyphens)"
        print(f"\n  {warn}: {', '.join(invalid_names)}")

    namespace = _prompt_text(
        "Kubernetes monitoring namespace:" if is_zh else "Kubernetes monitoring namespace:",
        'monitoring',
    )

    return {
        'ci': ci,
        'deploy': deploy,
        'rule_packs': rule_packs,
        'tenants': tenants,
        'namespace': namespace,
        'da_tools_image': DA_TOOLS_IMAGE,
    }


def _prompt_missing_tenants(parser: argparse.ArgumentParser) -> list[str]:
    """Ask for the tenant names only — the one input a flagged run lacks (#1426).

    ⛔ No default, on purpose: the bug this replaces was a silent
    `db-a,db-b` landing in the customer's conf.d/ as if it were theirs. An
    empty answer yields `[]`, which `_validate_config` refuses (rc 2, "at
    least one tenant name is required") — no loop. EOF / Ctrl-C is rc 2 too;
    nothing has been written at this point.

    The answer is split exactly like `--tenants`: an answer that names no
    tenant is empty, but one with SOME names keeps its blanks, so `a,,b` is
    refused by `_validate_config` here as it is on the flag — one pre-write
    contract for both inputs, not a prompt that quietly repairs what the flag
    rejects.
    """
    if _init_lang.CLI_LANG == 'zh':
        text = "輸入租戶名稱（逗號分隔；下次可直接用 --tenants 帶入）:"
    else:
        text = "Enter tenant names (comma-separated; you can pass --tenants next time):"
    try:
        raw = prompt_line(f"\n{text}\n> ", remedy="pass --tenants")
    except (CallerError, KeyboardInterrupt):
        # #3822: the read is `prompt_line`'s; the message stays this prompt's
        # own, which names the one flag a flagged run lacks.
        print(file=sys.stderr)
        parser.error("未讀到租戶名稱；請用 --tenants 帶入（未寫入任何檔案）"
                     if _init_lang.CLI_LANG == 'zh' else
                     "no tenant names were read; pass --tenants "
                     "(nothing was written)")
    named = [t.strip() for t in raw.split(',')]
    return named if any(named) else []


__all__ = [
    '_interactive_flow',
    '_prompt_missing_tenants',
]
