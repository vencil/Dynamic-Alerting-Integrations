#!/usr/bin/env python3
"""
init_project.py — Bootstrap a Dynamic Alerting integration in a customer repo.

Generates:
  1. conf.d/ directory with _defaults.yaml + tenant stubs — except a tenant
     another conf.d file may already declare (or defaults in another
     spelling), which is skipped and named; init refuses (rc 1, nothing
     written) when its own file already sits beside such a carrier (#1942)
  2. CI/CD pipeline (GitHub Actions / GitLab CI / both)
  3. Kustomize overlays for ConfigMap generation — flat: an existing conf.d
     whose subdirectories hold files the exporter reads is refused (rc 1,
     nothing written; #4266)
  4. .pre-commit-config.yaml snippet for shift-left validation
  5. .da-init.yaml marker + ownership ledger (every file init wrote and its
     sha256) — a second `init` in this directory refuses unless given
     --force, which names the files edited since; with NO marker, init owns
     no file, and refuses (rc 1, nothing written) to overwrite one already
     at a path it writes unless given --force (issue 1465)

Usage:
  da-tools init                                   # Interactive mode
  da-tools init --ci github --tenants db-a,db-b   # Non-interactive
  da-tools init --ci both --rule-packs mariadb,redis --deploy kustomize --tenants db-a
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import DEV_VERSION, try_utf8_stdout  # noqa: E402
from _lib_i18n import lookup  # noqa: E402  (the one text-table lookup)
sys.path.insert(0, str(_THIS_DIR))  # Docker flat layout
sys.path.insert(0, str(_THIS_DIR.parent))  # Repo subdir layout
from _lib_validation import output_dir_type  # noqa: E402
from _lib_exitcodes import EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_parse_cache  # noqa: E402  (ADR-203 §2, #2906)

# The tool is split by concern into `_init_*` siblings; this file is the CLI:
# argparse, turning flags (or the interactive answers) into one config dict,
# and the order of a run. Where to look:
#   _init_prompts        the interactive questions
#   _init_validate       checks on the answers before any write
#   _init_plan           ARTIFACTS (every generated file), the conf.d plan, the preview
#   _init_generate       run_init: the writes
#   _init_ci_github / _init_ci_gitlab / _init_ci_common   the CI files
#   _init_deploy / _init_precommit / _init_confd_content  the other files
#   _init_pins           image and chart pins written into the customer repo
#   _init_layout         output-relative paths and the repo-root offset
#   _init_confd_tree / _init_ownership / _init_gitlab_root  reading what is
#                        already there (conf.d/, .da-init.yaml, .gitlab-ci.yml)
#   _init_summary / _init_dry_run   what a run (or a preview) prints
import _init_lang  # noqa: E402
from _init_pins import (  # noqa: E402
    THRESHOLD_EXPORTER_CHART_VERSION,
    DA_TOOLS_IMAGE, _DA_TOOLS_REPOSITORY, _DA_TOOLS_VERSION_PROBLEMS,
)
from _init_ci_common import RULES_CONFIGMAP, RULES_NONE  # noqa: E402
from _init_validate import _GIT_MODE_REFUSAL, _validate_config  # noqa: E402
from _init_prompts import _interactive_flow, _prompt_missing_tenants  # noqa: E402
from _init_confd_tree import _refuse_conflicts, _report_plan  # noqa: E402
from _init_plan import _plan_confd, _preview_files  # noqa: E402
from _init_ownership import (  # noqa: E402
    _EXIST_UNREMOVABLE, _OWN_ABSENT, _OWN_DUPLICATE_KEY, _classify_existing,
    _existing_files, _marker_duplicate_key_text, _read_ownership,
    _refuse_unowned, _stale_files,
)
from _init_generate import _ConfdWriteRefused, run_init  # noqa: E402
from _init_summary import _print_summary  # noqa: E402
from _init_dry_run import _handle_dry_run  # noqa: E402

# ============================================================
# Bilingual help strings
# ============================================================
_HELP = {
    'description': {
        'zh': '在你的 Git repo 產生接入平台需要的檔案',
        'en': 'Generate what your Git repo needs to work with the platform',
    },
    'ci': {
        'zh': 'CI 平台（預設：both）',
        'en': 'CI platform (default: both)',
    },
    'tenants': {
        'zh': '租戶 ID，以逗號分隔。給了其他選項卻沒給它時，在終端機上會詢問，否則以錯誤結束',
        'en': 'Tenant IDs, comma-separated. When other options are given without it, a terminal is asked; otherwise the run fails',
    },
    'rule_packs': {
        'zh': '要用的規則包，以逗號分隔（預設：mariadb,kubernetes）',
        'en': 'Rule packs to use, comma-separated (default: mariadb,kubernetes)',
    },
    'deploy': {
        'zh': '部署方式（預設：kustomize）',
        'en': 'Deployment method (default: kustomize)',
    },
    'custom_alert_rules': {
        'zh': '是否產生自訂告警的規則 ConfigMap。用 Prometheus Operator，或規則放不進一個 ConfigMap 時選 none（預設：configmap）',
        'en': 'Whether to generate the ConfigMap of custom alert rules. Choose none with the Prometheus Operator, or when the rules do not fit in one ConfigMap (default: configmap)',
    },
    'output_dir': {
        'zh': '輸出目錄（預設：.）',
        'en': 'Output directory (default: .)',
    },
    'non_interactive': {
        'zh': '不詢問，缺少 --tenants 就結束',
        'en': 'Do not ask; exit when --tenants is missing',
    },
    'force': {
        'zh': '覆蓋已有的檔案，包括手動改過的租戶設定，沒有備份',
        'en': 'Overwrite existing files, hand-edited tenant config included, with no backup',
    },
    'dry_run': {
        'zh': '只列出會產生、覆蓋與刪除哪些檔案，不寫檔',
        'en': 'List the files that would be created, overwritten and removed; write nothing',
    },
    'namespace': {
        'zh': '監控元件所在的 namespace（預設：monitoring）',
        'en': 'The namespace the monitoring components run in (default: monitoring)',
    },
    'da_tools_image': {
        # `{default}` is filled from DA_TOOLS_IMAGE when the parser is built:
        # the default is this tool's own release tag, so no literal can say it.
        'zh': '產生的 CI 使用的 da-tools 映像，與執行 init 的版本相同（預設：{default}）',
        'en': 'The da-tools image the generated CI uses, the same release as the one running init (default: {default})',
    },
    'config_source': {
        'zh': '設定來源，目前只支援 configmap（預設：configmap）',
        'en': 'Where config comes from; only configmap is supported for now (default: configmap)',
    },
    'epilog': {
        'zh': '''範例:
  %(prog)s                                                    # 互動模式
  %(prog)s --ci github --tenants db-a,db-b                    # GitHub Actions
  %(prog)s --ci both --rule-packs mariadb,redis --deploy kustomize --tenants db-a
  %(prog)s --ci gitlab --tenants prod-db --deploy helm -o /path/to/repo''',
        'en': '''Examples:
  %(prog)s                                                    # Interactive mode
  %(prog)s --ci github --tenants db-a,db-b                    # GitHub Actions
  %(prog)s --ci both --rule-packs mariadb,redis --deploy kustomize --tenants db-a
  %(prog)s --ci gitlab --tenants prod-db --deploy helm -o /path/to/repo''',
    },
}

def _h(key: str) -> str:
    return lookup(_HELP, key, _init_lang.CLI_LANG)


# ============================================================
# CLI entry point
# ============================================================

# ============================================================
# Initialization & CLI Validation
# ============================================================

def _check_existing_init(output_dir: str, force: bool, parser: argparse.ArgumentParser,
                         dry_run: bool = False) -> None:
    """Check if directory is already initialized.

    #1447: this message is the only warning most people ever read — `--help`
    spells out the blast radius, but nobody opens `--help` after the CLI has
    just told them what to type.  The old two lines recommended `--force`
    with no mention of what it destroys, and offered "or remove
    .da-init.yaml manually" as an alternative — which is not an alternative
    at all: the marker is the *entire* gate, so deleting it reproduces the
    same overwrite **without** `--force` and without even this warning.

    Issue 1465 closed the hole that sentence described: deleting the marker
    now leaves init owning nothing, and `_refuse_unowned` refuses to overwrite
    any file at its paths without `--force`. `--force` stays destructive
    (`test_force_really_discards_hand_edits_in_both_files` pins that on
    purpose); what changed is that the files edited since init wrote them are
    named from the ledger. `dry_run` skips the refusal: the preview is how a
    reader sees what `--force` would replace, so it must not need `--force`.
    """
    marker_path = str(Path(output_dir) / '.da-init.yaml')
    # ⛔ Exists but is not a regular file — a directory, a fifo, a dangling
    # symlink. `.is_file()` alone answers False for all of those, so the run
    # proceeded, wrote ELEVEN files, and then died on the marker write with a
    # raw `IsADirectoryError` traceback. Half a scaffold plus a stack trace is
    # the worst of the three possible outcomes: `--force` cannot help (the
    # write fails either way), and nothing names the path that is in the way.
    #
    # ⚠️ Checked before `force`, deliberately. `--force` means "overwrite the
    # marker I wrote last time", not "unlink whatever occupies that name" —
    # this tool does not remove a directory the customer put there.
    marker = Path(marker_path)
    # ⚠️ `.exists()` FOLLOWS symlinks and answers False for a dangling one, so
    # this predicate needs `is_symlink()` beside it — otherwise a
    # `.da-init.yaml -> /tmp/elsewhere.yaml` whose target does not exist falls
    # through both branches and the writer follows the link, planting
    # the marker OUTSIDE `--output-dir` while the run reports success. The
    # sibling guard in `_classify_root_file` already spells this out; this one
    # named the case in its own docstring and then did not test for it.
    if (marker.exists() or marker.is_symlink()) and not marker.is_file():
        if _init_lang.CLI_LANG == 'zh':
            print(f"⚠️  {marker_path} 存在，但不是一般檔案（目錄？符號連結？），"
                  f"無法寫入初始化標記。", file=sys.stderr)
            print("   請自行移除或改名該路徑後再執行；--force 不會刪除它。",
                  file=sys.stderr)
        else:
            print(f"⚠️  {marker_path} exists but is not a regular file "
                  f"(a directory? a symlink?), so the init marker cannot be "
                  f"written.", file=sys.stderr)
            print("   Remove or rename that path yourself and re-run; "
                  "--force will not delete it.", file=sys.stderr)
        sys.exit(EXIT_VIOLATION)
    if marker.is_file() and not force and not dry_run:
        own = _read_ownership(output_dir)
        if own.state == _OWN_DUPLICATE_KEY:
            # #4111: the refusal is the first thing read; name the key here.
            print(_marker_duplicate_key_text(own.dup, _init_lang.CLI_LANG == 'zh'),
                  file=sys.stderr)
        if _init_lang.CLI_LANG == 'zh':
            print(f"⚠️  此目錄已初始化 ({marker_path})。", file=sys.stderr)
            print("   加上 --force 會**重新產生每一個檔案並覆寫**——包含"
                  "conf.d/_defaults.yaml 與每一份 conf.d/<tenant>.yaml，"
                  "你手動調整過的閾值會遺失，且不會有備份；.da-init.yaml 有"
                  "檔案清冊時，init 上次產生後被改過的檔會逐一點名。先用 "
                  "--dry-run 看（不需 --force）。",
                  file=sys.stderr)
            print("   先備份（或先 commit）再重跑；只想改設定的話，"
                  "直接編輯既有檔案即可，不需要重跑 init。", file=sys.stderr)
            print("   刪掉 .da-init.yaml 繞不過這道檢查：沒有它，init 就"
                  "不擁有這裡任何檔，會拒絕覆寫（rc 1），除非加 --force。",
                  file=sys.stderr)
        else:
            print(f"⚠️  This directory is already initialized ({marker_path}).", file=sys.stderr)
            print("   Adding --force REWRITES every generated file, including "
                  "conf.d/_defaults.yaml and each conf.d/<tenant>.yaml: "
                  "hand-tuned thresholds are lost, with no backup. If "
                  ".da-init.yaml has a file ledger, files edited since init "
                  "wrote them are named; preview with --dry-run (no --force "
                  "needed).",
                  file=sys.stderr)
            print("   Back up (or commit) first. To change settings you do "
                  "not need to re-run init at all — edit the existing files.",
                  file=sys.stderr)
            print("   Deleting .da-init.yaml does not get around this: "
                  "without it init owns no file here and refuses to "
                  "overwrite any (rc 1) unless given --force.",
                  file=sys.stderr)
        sys.exit(EXIT_VIOLATION)


def _stdin_is_tty() -> bool:
    """Whether stdin is an interactive terminal — the seam tests monkeypatch.

    Only stdin is asked, because stdin is what the supplementary tenant prompt
    reads (#1426); whether stdout is redirected does not change whether a
    person can answer. A closed or replaced stdin (None, a pseudo-file without
    a real fd) counts as "not a terminal" rather than raising.
    """
    try:
        return bool(sys.stdin is not None and sys.stdin.isatty())
    except (AttributeError, ValueError, OSError):
        return False


# The flags that make a run non-interactive by themselves (#1426). `--tenants`
# is one too, but it is the one this gate asks for, so it is not listed.
_GENERATING_FLAGS = (('--ci', 'ci'), ('--rule-packs', 'rule_packs'),
                     ('--deploy', 'deploy'))


def _missing_tenants_refusal(given: list[str], empty: bool = False) -> str:
    """The rc-2 message for a run with no tenant names off a TTY.

    `empty`: `--tenants` was given but names no tenant (`''`, `' , '`), which
    is said as such rather than as "without --tenants" — the reader did type
    the flag.
    """
    if empty:
        if _init_lang.CLI_LANG == 'zh':
            return ("--tenants 是空的（沒有任何租戶名稱），而 stdin 不是終端機，"
                    "無法詢問租戶名稱（未寫入任何檔案）。請寫成 --tenants "
                    "<name>[,<name>...]；init 不會自行填入範例租戶。")
        return ("--tenants is empty (it names no tenant), and stdin is not a "
                "terminal, so the tenant names cannot be asked for (nothing "
                "was written). Use --tenants <name>[,<name>...]; init does "
                "not fill in example tenants.")
    flags = ', '.join(given)
    if _init_lang.CLI_LANG == 'zh':
        return (f"給了 {flags} 但沒有 --tenants，而 stdin 不是終端機，無法詢問"
                f"租戶名稱（未寫入任何檔案）。請加上 --tenants <name>[,<name>...]"
                f"；init 不會再自行填入範例租戶。")
    return (f"{flags} given without --tenants, and stdin is not a terminal, so "
            f"the tenant names cannot be asked for (nothing was written). Add "
            f"--tenants <name>[,<name>...]; init no longer fills in example "
            f"tenants.")


# #2900: printed when DA_TOOLS_IMAGE is None (no readable VERSION — a vendored
# `scripts/` tree). Operator-facing, so English like the rest of this tool.
_NO_DA_TOOLS_VERSION_HELP = 'none: no readable da-tools VERSION, so this flag is required'
_NO_DEFAULT_IMAGE_TAIL = (
    'so there is no pinned default image to write, and init does not fall back '
    'to a floating :latest. Pass --da-tools-image <ref>, e.g. '
    f'--da-tools-image {_DA_TOOLS_REPOSITORY}:vX.Y.Z')
_EMPTY_DA_TOOLS_IMAGE_REFUSAL = (
    '--da-tools-image must not be empty: name the image the generated CI and '
    'pre-commit hooks should run, or omit the flag to use the default '
    f'({DA_TOOLS_IMAGE or "none available here"})')


def _no_da_tools_version_refusal() -> str:
    """Why there is no default image: no VERSION, or a VERSION that is not one."""
    if _DA_TOOLS_VERSION_PROBLEMS:
        found = '; '.join(f'{path} contains {text!r}'
                          for path, text in _DA_TOOLS_VERSION_PROBLEMS)
        return (f'the da-tools VERSION file is not a valid version ({found}; '
                f'expected X.Y.Z or X.Y.Z-<pre-release>), '
                + _NO_DEFAULT_IMAGE_TAIL)
    return ('cannot tell which da-tools release this is (no VERSION beside '
            'init_project.py or at components/da-tools/app/VERSION), '
            + _NO_DEFAULT_IMAGE_TAIL)


def _build_config_from_args(args, parser: argparse.ArgumentParser) -> dict:
    """Build configuration from CLI args or interactive flow.

    #1426: a generating flag (`--ci` / `--rule-packs` / `--deploy`) without
    `--tenants` used to be filled in with the demo tenants `db-a,db-b`, which
    then landed in conf.d/ and in "Next steps" as the customer's own. Now:
    on a terminal only the tenant names are asked for (every other flag is
    used as given); off a terminal it is rc 2 before anything is written —
    `--dry-run` included, since its preview would show the invented tenants.
    `--non-interactive` without `--tenants` stays rc 2 as before, and a run
    with no flags at all is still the full interactive flow.
    """
    if args.config_source == 'git' or any(
            getattr(args, a) is not None
            for a in ('git_repo', 'git_branch', 'git_path', 'git_period')):
        parser.error(_GIT_MODE_REFUSAL)

    # #2900: the default image is this release's own tag; without a readable
    # VERSION there is no default to write, and `:latest` is not one.
    # Two different mistakes, two different messages: None is "no default
    # exists here" (VERSION), a blank string is "you passed an empty flag".
    if args.da_tools_image is None:
        parser.error(_no_da_tools_version_refusal())
    if not args.da_tools_image.strip():
        parser.error(_EMPTY_DA_TOOLS_IMAGE_REFUSAL)

    # ⛔ `is not None`, not truthiness: `--tenants ''` is a flag the caller
    # GAVE. Read as falsy it fell through to the full interactive flow, where
    # Enter-Enter-Enter wrote the demo `db-a,db-b` on a terminal and a closed
    # stdin died on an EOFError traceback (rc 1).
    tenants_given = args.tenants is not None
    has_cli_args = args.ci or tenants_given or args.rule_packs or args.deploy
    if args.non_interactive or has_cli_args:
        named = [t.strip() for t in (args.tenants or '').split(',')]
        # "No tenant named" = nothing left once the blanks are dropped: `''`
        # and `' , '` alike. A list with SOME names keeps its blanks, so
        # `a,,b` still reaches `_validate_config` and is refused there.
        if not any(named):
            if args.non_interactive:
                parser.error("--non-interactive requires --tenants")
            if _stdin_is_tty():
                named = _prompt_missing_tenants(parser)
            else:
                parser.error(_missing_tenants_refusal(
                    [f for f, a in _GENERATING_FLAGS if getattr(args, a)],
                    empty=tenants_given))
        tenants = named
        return {
            'ci': args.ci or 'both',
            'deploy': args.deploy or 'kustomize',
            'custom_alert_rules': args.custom_alert_rules,
            'rule_packs': [r.strip() for r in (args.rule_packs or 'mariadb,kubernetes').split(',')],
            'tenants': tenants,
            'namespace': args.namespace,
            'da_tools_image': args.da_tools_image,
        }
    else:
        config = _interactive_flow(_parser_choices('--ci'),
                                   _parser_choices('--deploy'))
        config['da_tools_image'] = args.da_tools_image
        config['custom_alert_rules'] = args.custom_alert_rules
        return config



def _parser_choices(flag: str) -> list[str]:
    """The CLI's own `choices` for a flag, so the interactive path cannot drift.

    ⛔ These lists used to be a second, unbound copy. Nothing tied them to
    `_build_parser()`, so a deploy method added interactively-only never
    appeared in the validated `--ci` x `--deploy` matrix, while one added to
    `--deploy` only was never offered on the path this tool calls its default.
    Reading the parser makes "validated the moment it is added to the CLI" true
    instead of aspirational.

    ⚠️ It used to be worse than a missing matrix cell: both `_build_*_apply_stage`
    ended in `else:  # argocd`, so an interactively-added method shipped the
    argocd stage under that method's name. Those builders now raise for an
    unknown method (#1351), so the two failure modes are separate: this function
    keeps the lists from drifting, and the builders refuse to guess.
    """
    for action in _build_parser()._actions:
        if flag in (action.option_strings or []):
            return list(action.choices or [])
    raise SystemExit(f"init_project: no parser choices for {flag}")


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser.

    Split out of ``main()`` so the `--ci` × `--deploy` choice sets are
    readable as DATA. tests/ops/test_generated_ci_artifacts.py derives the
    combination matrix from these `choices` instead of hand-listing it, so a
    fourth deploy method is structurally validated the moment it is added
    rather than whenever someone remembers to extend a test list.
    """
    parser = ToolArgumentParser(
        description=_h('description'),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_h('epilog'),
    )
    parser.add_argument('--ci', choices=['github', 'gitlab', 'both'],
                        default=None, help=_h('ci'))
    parser.add_argument('--tenants', default=None, metavar='LIST', help=_h('tenants'))
    parser.add_argument('--rule-packs', default=None, metavar='LIST', help=_h('rule_packs'))
    parser.add_argument('--deploy', choices=['kustomize', 'helm'],
                        default=None, help=_h('deploy'))
    parser.add_argument('--custom-alert-rules', choices=[RULES_CONFIGMAP, RULES_NONE],
                        default=RULES_CONFIGMAP, help=_h('custom_alert_rules'))
    parser.add_argument('-o', '--output-dir', default='.', type=output_dir_type(), metavar='DIR',
                        help=_h('output_dir'))
    parser.add_argument('--non-interactive', action='store_true',
                        help=_h('non_interactive'))
    # ⛔ The help text used to say only ".da-init.yaml", which is the marker
    # file this flag lets you past — not the blast radius. `_write_file` has no
    # existence check, so a forced re-run rewrites conf.d/_defaults.yaml AND
    # every conf.d/<tenant>.yaml, discarding hand-tuned thresholds. That
    # understatement got worse with #1218: re-running is now the only in-tool
    # route to the corrected `_defaults.yaml`, so someone WILL reach for it.
    # ⚠️ #1357 carved out one exception, so "every generated file" is no longer
    # true: the root `.gitlab-ci.yml` is never rewritten once it exists, on any
    # run, forced or not — it is the one artifact that may be the customer's
    # own pipeline. That also means there is no in-tool route to regenerate it.
    # ⚠️ #1942 carved out the second: a tenant (or the defaults) that another
    # conf.d file already declares is skipped and named, never given a second
    # carrier — and init's own path already sitting beside such a file is
    # refused, rc 1, before any write. `--force` does not lift either.
    # The help says the blast radius; what it leaves alone is in the reference
    # page (docs/cli-reference.md, `init`).
    parser.add_argument('--force', action='store_true', help=_h('force'))
    parser.add_argument('--dry-run', action='store_true', help=_h('dry_run'))
    parser.add_argument('--namespace', default='monitoring', metavar='NS', help=_h('namespace'))
    parser.add_argument('--da-tools-image',
                        default=DA_TOOLS_IMAGE, metavar='IMAGE',
                        help=_h('da_tools_image').format(
                            default=DA_TOOLS_IMAGE or _NO_DA_TOOLS_VERSION_HELP))
    parser.add_argument('--config-source',
                        choices=['configmap', 'git'], default='configmap',
                        help=_h('config_source'))
    # issue 1349: the GitOps Native Mode flags are still PARSED (hidden from
    # --help) only so that a command copied from the old docs gets the refusal
    # below instead of argparse's bare "unrecognized arguments".
    # Literal flag names, one call each: the conf.d population walk
    # (test_confd_case_parity_across_tools) reads `add_argument` statically.
    parser.add_argument('--git-repo', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--git-branch', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--git-path', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--git-period', default=None, help=argparse.SUPPRESS)

    return parser


@_lib_parse_cache.exit_on_parse_tree_error  # ADR-203 §2: no usable da-guard → rc 2
def main():
    try_utf8_stdout()
    parser = _build_parser()

    args = parser.parse_args()

    _check_existing_init(args.output_dir, args.force, parser,
                         dry_run=args.dry_run)
    config = _build_config_from_args(args, parser)
    _validate_config(config)

    output_dir = str(Path(args.output_dir).resolve())

    # #1942: decide what conf.d/ carriers this run may write BEFORE anything is
    # written — the refusal below must leave the tree byte-identical, marker
    # and CI files included — and use that one answer for the preview, the
    # writes and the summary alike.
    plan = _plan_confd(config, output_dir)
    _report_plan(plan, config, str(Path(output_dir) / 'conf.d'))
    _refuse_conflicts(plan)

    # Issue 1465: classify, BEFORE any write, every file already at a path
    # this run writes — against the ledger the previous run left. The preview,
    # the refusal and the summary all print this one answer.
    own = _read_ownership(output_dir)
    existing = _classify_existing(_preview_files(config, output_dir, plan),
                                  output_dir, own)
    stale = _stale_files(config, output_dir, plan, own)
    if args.dry_run:
        _handle_dry_run(config, output_dir, plan, existing=existing,
                        force=args.force, own=own, stale=stale)
    if not args.force and own.state == _OWN_ABSENT:
        _refuse_unowned(existing)

    # Snapshot before generation: after the writes there is no way to tell an
    # overwrite from a fresh file (#1447).
    pre_existing = _existing_files(output_dir)
    try:
        prune_failed: dict = {}
        created = run_init(config, output_dir, plan,
                           prune=stale.remove if stale and args.force else None,
                           prune_failed=prune_failed)
        if stale and prune_failed:
            stale = stale._replace(
                remove=[r for r in stale.remove if r not in prune_failed],
                keep={**stale.keep,
                      **{r: _EXIST_UNREMOVABLE for r in prune_failed}})
            for rel, why in sorted(prune_failed.items()):
                print(f"WARN: init_project: could not remove {rel}: {why}",
                      file=sys.stderr)
    except _ConfdWriteRefused as exc:
        # ADR-203 §2 (#3206 10c-3): a conf.d file that cannot be sent to
        # `da-guard write` — rc 2, as every refusal of the batch; nothing
        # written.
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    _print_summary(created, output_dir, config, pre_existing, plan,
                   existing=existing, stale=stale)
    if THRESHOLD_EXPORTER_CHART_VERSION == DEV_VERSION:
        # ADR-504: only a source checkout gets here; a release is stamped.
        print(f'WARNING: this da-tools is an unreleased source tree ({DEV_VERSION}): '
              'no registry holds the chart version it writes, nor its default image. '
              'Run init from a released da-tools image for a project you will deploy.',
              file=sys.stderr)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
