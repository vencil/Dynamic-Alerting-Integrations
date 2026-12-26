"""The summary printed after a run: what was written, what was skipped, and
the steps left to the customer.
"""
from __future__ import annotations

import os
import re
import shlex
import sys
from typing import Optional

from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_yaml_strict import strict_safe_load  # noqa: E402
import _init_lang  # noqa: E402
from _init_pins import THRESHOLD_EXPORTER_CHART_VERSION  # noqa: E402
from _init_confd_content import _auto_enabled_rule_packs  # noqa: E402
from _init_layout import (  # noqa: E402
    _GH_WORKFLOW_REL, _GL_PIPELINE_REL, _GL_ROOT_SHELL_REL, _PRECOMMIT_SNIPPET_REL,
    _RENDERED_REL, _RENDER_CONFIG_REL, _enclosing_repo_root, _offset_path,
)
from _init_ci_common import RULES_NONE  # noqa: E402
from _init_plan import _rules  # noqa: E402
from _init_ci_gitlab import _gl_block_for, _gl_example_for  # noqa: E402
from _init_gitlab_root import (  # noqa: E402
    _GL_INCLUDE_KEY_RE, _GL_ROOT_ALREADY_WIRED, _GL_ROOT_CREATE,
    _GL_ROOT_DUPLICATE_KEY, _GL_ROOT_NEEDS_CONVERT, _GL_ROOT_NEEDS_INCLUDE,
    _GL_ROOT_UNPARSEABLE, _classify_root_file, _gitlab_root_includes,
    _gitlab_root_shell_status, _gitlab_root_snippet_for,
    _gl_duplicate_key_text,
)
from _init_precommit import _PRECOMMIT_REPO_MOUNT  # noqa: E402
from _init_confd_tree import _ConfdPlan, _plan_notice_lines  # noqa: E402
from _init_ownership import _EXIST_EDITED, _Stale, _existing_tag, _stale_lines  # noqa: E402


# Top-level directories this generator creates in the customer's repo. Used to
# recognise a root-relative path INSIDE a shell body, where no key names it.
_GENERATED_TREES = ('conf.d', 'rule-packs', 'kustomize', 'environments')

# Keys whose values BOTH platforms resolve from the repository root, never
# from the CI file's own directory.
#   GitLab — "Paths are relative to the project directory (`$CI_PROJECT_DIR`)"
#            for both `rules:changes` and `rules:exists`.
#   GitHub — `on.<event>.paths` globs are matched against repository-relative
#            changed-file paths.
# `CONFIG_DIR` joins them because the job scripts run from the checkout root.
_ROOT_RELATIVE_CI_KEYS = ('paths', 'changes', 'exists', 'CONFIG_DIR')


def _tree_prefixes(offset: str) -> tuple[str, ...]:
    """Prefixes that mark a bare token inside a shell body as a repo path.

    ⛔ Both forms, deliberately: the offset-prefixed spelling (what a
    subdirectory install now emits) AND the bare one. Recognising only the
    offset form would make a leftover root-relative path invisible to the
    extractor, and the summary's check would then report "nothing left to fix"
    because it could not SEE the thing that is broken — the failure mode issue
    1454 C exists to remove, reappearing one level up.
    """
    if not offset:
        return _GENERATED_TREES
    return _GENERATED_TREES + tuple(
        _offset_path(offset, tree) for tree in _GENERATED_TREES)


def _root_relative_ci_paths(path: Path, offset: str = '') -> list[str]:
    """Every repo-root-relative path a generated CI file resolves.

    TWO sources, because the structured keys are only half of it:
      * `paths` / `changes` / `exists` / `CONFIG_DIR` — the platform resolves
        these from the repository root by definition;
      * bare paths inside `script:` / `run:` bodies — `kustomize build
        kustomize/overlays/prod`, `helm … -f environments/prod/values.yaml`.
        The job's working directory is the checkout root, so these are
        root-relative too, and NOTHING names them as paths.

    ⛔ The first version walked the four keys only, while its docstring and the
    summary step that consumes it both claimed the list was everything left to
    fix. A customer who prefixed exactly what was printed got jobs that finally
    ran and an apply step that died on a path never mentioned.

    ⛔ Derived from the file we just wrote, never a hand-kept list. The
    generated pipelines are authored for an install AT the repository root:
    their path filters and `CONFIG_DIR` name repo-root trees — `conf.d/**`
    plus whatever else this invocation's `--deploy` / `--config-source` puts in
    the filter (`_ci_trigger_trees`); enumerating them here would be a fourth
    hand-kept copy of a list that is now derived. Written into `-o alerting/`
    and then wired up exactly as this tool instructs, every one of those
    resolves against the repository root and matches nothing — no job is ever created, so the repo goes
    permanently green having validated nothing. That is #1357's outcome
    reached by obeying our own remedy, which is why the remedy has to say it.

    Walking the parsed document (rather than listing keys per platform) means
    a job added later cannot quietly acquire a filter this warning omits.
    """
    try:
        doc = strict_safe_load(path.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError):
        return []
    found: list[str] = []

    def _collect(value) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            for item in value:
                _collect(item)
        elif isinstance(value, dict):
            # `changes:` also takes the long form {paths: [...], compare_to: …}
            _collect(value.get('paths'))

    def _walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                # ⛔ `artifacts:` names files the job's OWN script wrote, from
                # its working directory (the checkout root) — `.output/…`
                # scratch output, not a tree in the customer's repository. It
                # is root-relative on both sides of the write, so it is right
                # at any install offset; prefixing it would point the upload
                # at a directory nothing writes to.
                if key == 'artifacts':
                    continue
                if key in _ROOT_RELATIVE_CI_KEYS:
                    _collect(value)
                else:
                    _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    def _walk_scripts(node) -> None:
        """Bare `<tree>/...` tokens inside shell bodies."""
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('script', 'run', 'before_script', 'after_script'):
                    body = value if isinstance(value, list) else [value]
                    for chunk in body:
                        if not isinstance(chunk, str):
                            continue
                        # ⚠️ A `run: |` block scalar carries the step's shell
                        # COMMENTS inside the string, and those comments are
                        # prose about paths. Tokenising them yielded entries
                        # like `conf.d/_defaults.yaml.` and ``conf.d/` `` —
                        # the customer would try to prefix a sentence.
                        for line in chunk.splitlines():
                            for tok in (line.replace('"', ' ')
                                            .replace("'", ' ').split()):
                                if tok.startswith('#'):
                                    break
                                tok = tok.strip(',;()`.')
                                if tok.startswith(_tree_prefixes(offset)) \
                                        and '/' in tok:
                                    found.append(tok)
                else:
                    _walk_scripts(value)
        elif isinstance(node, list):
            for item in node:
                _walk_scripts(item)

    _walk(doc)
    _walk_scripts(doc)
    return sorted(dict.fromkeys(found))


def _precommit_root_relative_paths(path: Path) -> list[str]:
    """Repo-root-relative paths the generated pre-commit snippet resolves.

    ⛔ This artifact exists in this function because it was MISSING from the
    subdirectory summary (issue 1454 C, and the comment on that issue found
    it). The old step enumerated "the CI files", so a customer who prefixed
    every path it printed got working CI and a commit-time hook that stayed
    `Skipped` forever at rc 0 — the same "green having validated nothing"
    shape, one layer left of CI.

    Two faces, and they resolve from different roots:
      * `files:` is a regex matched against repository-root-relative paths, so
        the anchored literal prefix is the repo path;
      * `--config-dir` is /src-relative, because `language: docker_image` makes
        pre-commit mount the repo root at `/src`
        (`_PRECOMMIT_REPO_MOUNT`). Stripping that mount turns it back into a
        repo path, which is the only form comparable with the other face.

    ⚠️ The regex reader handles the one shape this generator emits — `^<literal
    prefix>/` with `re.escape`-style backslashes — and returns nothing for
    anything else rather than guessing. A future `files:` this cannot read is
    reported as "no paths", so the caller sees nothing to fix; that is the
    fail-open direction, and it is why the shape is also pinned by a test
    against the generator's own output rather than left to this reader alone.
    """
    try:
        doc = strict_safe_load(path.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError):
        return []
    found: list[str] = []
    for repo_entry in (doc or {}).get('repos') or []:
        for hook in (repo_entry or {}).get('hooks') or []:
            regex = str((hook or {}).get('files') or '')
            # The LITERAL run after `^`, up to the first regex metacharacter.
            # `\.` counts as a literal dot (that is how `conf.d` is spelled
            # once `re.escape` has been through it), and a bare `.` ends the
            # run. An earlier version stopped at the first `/` instead and
            # reported `alerting` for `^alerting/conf\.d/...` — the offset
            # itself, which is always prefixed and therefore always looked
            # clean. A reader that cannot fail is not a check.
            match = re.match(r'^\^((?:[^\\.*+?()\[\]{}|^$]|\\.)+)', regex)
            if match:
                literal = re.sub(r'\\(.)', r'\1', match.group(1))
                if '/' in literal:
                    found.append(literal.rstrip('/'))
            entry = str((hook or {}).get('entry') or '')
            tokens = entry.split()
            for i, token in enumerate(tokens):
                if token == '--config-dir' and i + 1 < len(tokens):
                    value = tokens[i + 1]
                    mount = f'{_PRECOMMIT_REPO_MOUNT}/'
                    if value.startswith(mount):
                        found.append(value[len(mount):])
    return sorted(dict.fromkeys(found))


def _as_typed_here(output_dir: str, rel: str) -> str:
    """`rel` (output-relative POSIX) spelled for a reader standing where init ran.

    ⛔ The next steps used to print output-relative paths. From `-o alerting`
    the reader is still at the repository root, so the copied
    `validate-config --config-dir conf.d/` answered `config-dir not found`,
    rc=2, and "Edit conf.d/t1.yaml" opened a new, empty file. The guide's
    docker prefix mounts the current directory (`-v $(pwd):/workspace -w
    /workspace`), so the current directory is the base every printed path must
    use. Without `-o` both bases coincide and the spelling is unchanged.

    ⛔ `abspath`, not `resolve()`: a symlinked `-o alerting` must print as the
    reader typed it, not as the link's target. ⛔ Never raise: this runs after
    every file is written, so a failure here turned a finished init into rc=1.
    A deleted cwd (`getcwd` → FileNotFoundError) or a Windows cross-drive
    `-o D:\\x` from C: (`relpath` → ValueError) falls back to the `-o`
    spelling. ⚠️ A result that climbs out of the cwd (`../elsewhere/…`) is
    right for a bare invocation but is not inside the docker prefix's
    `$(pwd)` mount; that case is left as printed, not rewritten.
    """
    trail = '/' if rel.endswith('/') else ''
    target = os.path.join(output_dir, rel)
    try:
        here = os.path.relpath(os.path.abspath(target), os.getcwd())
    except (OSError, ValueError):
        here = target
    return Path(here).as_posix() + trail


def _print_summary(created: list[str], output_dir: str, config: dict,
                   pre_existing: set[str] | None = None,
                   plan: Optional[_ConfdPlan] = None,
                   existing: Optional[dict[str, str]] = None,
                   stale: Optional[_Stale] = None) -> None:
    """Print post-init summary.

    `plan` is the `_plan_confd` result the run wrote from; `None` means the
    run left nothing to the customer (every tenant and `_defaults.yaml`
    generated). It is never re-derived here: after the writes the tree no
    longer shows what the run found (#1942).
    """
    is_zh = _init_lang.CLI_LANG == 'zh'
    if plan is None:
        plan = _ConfdPlan(list(config['tenants']), {}, [], [], {})

    print()
    print("=" * 60)
    print("  初始化完成！" if is_zh else "  Initialization complete!")
    print("=" * 60)
    print()
    print(f"  {'產生的檔案' if is_zh else 'Generated files'}: {len(created)}")
    print(f"  {'輸出目錄' if is_zh else 'Output directory'}: {output_dir}")
    print()

    overwritten = []
    for f in created:
        # POSIX separators, like every other path this summary prints.
        rel = Path(f).relative_to(output_dir).as_posix()
        if pre_existing and str(Path(f).resolve()) in pre_existing:
            overwritten.append(rel)
            # Issue 1465: the ledger class, taken before the writes.
            tag = _existing_tag(existing[rel], is_zh) if existing and rel in existing else ''
            print(f"  ✓ {rel}" + ("（已覆寫）" if is_zh else " (overwritten)") + tag)
        else:
            print(f"  ✓ {rel}")

    if overwritten:
        print()
        if is_zh:
            print(f"  ⚠️  上列 {len(overwritten)} 個檔案在此之前就存在，"
                  f"內容已被取代，沒有備份。")
            print("     若其中有你手動調整過的閾值，請從版本控制取回"
                  f"（例如 git checkout -- {_as_typed_here(output_dir, 'conf.d/')}）。")
        else:
            print(f"  ⚠️  {len(overwritten)} of the files above already "
                  f"existed and were replaced. No backup was made.")
            print("     If any held hand-tuned thresholds, recover them from "
                  f"version control (e.g. git checkout -- "
                  f"{_as_typed_here(output_dir, 'conf.d/')}).")
        edited = sorted(r for r in overwritten
                        if existing and existing.get(r) == _EXIST_EDITED)
        if edited:
            print("     " + ("其中這些是 init 上次產生後被改過的：" if is_zh else
                             "Of those, edited since init wrote them:")
                  + " " + ", ".join(edited))

    # Issue 1462: what init wrote before and this run no longer generates.
    stale_lines = _stale_lines(stale, is_zh, done=True)
    if stale_lines:
        print()
        print("  " + ("上次由 init 產生、這次不再產生：" if is_zh else
                      "Generated by init before, no longer generated:"))
        for line in stale_lines:
            print(f"  ✗ {line}")

    # #1942: what the run did NOT write, and why — the receipt for the skip
    # notices already printed on stderr.
    skip_lines = _plan_notice_lines(plan, is_zh,
                                    str(Path(output_dir) / 'conf.d'))
    if skip_lines:
        print()
        print("  " + ("未產生（可能已由你既有的檔案宣告，原封不動）：" if is_zh else
                      "Not generated (possibly declared by your own files, "
                      "left untouched):"))
        for line in skip_lines:
            print(f"  ↷ {line}")

    # Show auto-enabled packs
    auto = _auto_enabled_rule_packs()
    if auto:
        print()
        tag = "自動啟用的 Rule Pack" if is_zh else "Auto-enabled Rule Packs"
        print(f"  {tag}: {', '.join(auto)}")

    print()
    print("─" * 60)
    print("  " + ("下一步：" if is_zh else "Next steps:"))
    print()

    step = 1
    if config['deploy'] == 'kustomize':
        # #4477 (ADR-207): rendered/ is conf.d's split, committed; the CI
        # validate job fails when it is not.
        rendered_rel = _as_typed_here(output_dir, _RENDERED_REL + '/')
        if is_zh:
            print(f"  {step}. 每次改完 conf.d/ 都重新切片並把 {rendered_rel} 一起 commit"
                  f"（pre-commit hook da-render-shards 會自動做；CI 會重切並比對，"
                  f"不一致就擋）：")
        else:
            print(f"  {step}. After every conf.d/ change, re-split it and commit "
                  f"{rendered_rel} with it (the pre-commit hook da-render-shards "
                  f"does this; CI re-splits and fails on any difference):")
        print(f"     da-tools guard confd-split --config-dir "
              f"{shlex.quote(_as_typed_here(output_dir, 'conf.d'))} --render-config "
              f"{shlex.quote(_as_typed_here(output_dir, _RENDER_CONFIG_REL))}")
        step += 1

    # #5097: the pipeline ships the rules; which Prometheus loads them is not
    # something init can see.
    if _rules(config) == RULES_NONE:
        if is_zh:
            print(f"  {step}. 管線不產出自訂告警的規則（--custom-alert-rules none）：用 `da-tools compile-custom-alerts` 產生並自行載入 Prometheus；沒載入時自訂告警不會響")
        else:
            print(f"  {step}. The pipeline ships no custom-alert rules (--custom-alert-rules none): write them with `da-tools compile-custom-alerts` and load them into your Prometheus; until then, no custom alert fires")
    elif is_zh:
        print(f"  {step}. 在你的 Prometheus 掛載 ConfigMap `prometheus-rules-custom-alerts`"
              f"（管線從 conf.d 的 _custom_alerts 產出並套用），放進它的 rule_files；"
              f"沒載入時自訂告警不會響")
    else:
        print(f"  {step}. Mount the ConfigMap `prometheus-rules-custom-alerts` (the "
              f"pipeline writes and applies it from conf.d's _custom_alerts) among your "
              f"Prometheus' rule_files; until it is loaded, no custom alert fires")
    step += 1

    # The pipeline checks _routing* and never loads it: generate-routes writes
    # the whole Alertmanager config, so shipping it is the operator's choice.
    if is_zh:
        print(f"  {step}. 管線只檢查路由（_routing），不會載入 Alertmanager：用 "
              f"`da-tools generate-routes --config-dir "
              f"{shlex.quote(_as_typed_here(output_dir, 'conf.d'))} --output-configmap "
              f"--base-config alertmanager-base.yaml -o alertmanager-configmap.yaml` "
              f"產生（alertmanager-base.yaml 換成你現有的 Alertmanager 設定），再自行套用；沒套用時路由的變更不會生效")
    else:
        print(f"  {step}. The pipeline only checks routing (_routing), it does not load it "
              f"into Alertmanager: write the config with `da-tools generate-routes "
              f"--config-dir "
              f"{shlex.quote(_as_typed_here(output_dir, 'conf.d'))} --output-configmap "
              f"--base-config alertmanager-base.yaml -o alertmanager-configmap.yaml` "
              f"(your existing Alertmanager config as the base) and apply it yourself; until then, no routing change takes effect")
    step += 1

    # ⛔ Point at the file that carries the defaults. When the run skipped
    # `_defaults.yaml` (#1942) that is the customer's own carrier; naming the
    # init spelling would send them to a file that does not exist — or,
    # created by hand, one that silently shadows theirs.
    defaults_rel = _as_typed_here(
        output_dir, plan.defaults_carriers[0] if plan.defaults_carriers
        else 'conf.d/_defaults.yaml')
    if is_zh:
        print(f"  {step}. 編輯 {defaults_rel} — 調整平台預設閾值")
    else:
        print(f"  {step}. Edit {defaults_rel} — adjust platform default thresholds")
    step += 1

    # Only the tenants this run generated: a skipped tenant's carrier is the
    # customer's own file, already listed above.
    for t in plan.generate:
        tenant_rel = _as_typed_here(output_dir, f'conf.d/{t}.yaml')
        if is_zh:
            print(f"  {step}. 編輯 {tenant_rel} — 設定租戶覆寫閾值與路由")
        else:
            print(f"  {step}. Edit {tenant_rel} — set tenant override thresholds and routing")
        step += 1

    precommit_rel = _as_typed_here(output_dir, _PRECOMMIT_SNIPPET_REL)
    if is_zh:
        print(f"  {step}. 把 {precommit_rel} 裡的 `- repo: local` 這一項，"
              f"接進你既有 .pre-commit-config.yaml 的 repos: 清單（整份貼上會覆蓋掉原有 hook）")
    else:
        print(f"  {step}. Copy the `- repo: local` item from {precommit_rel} "
              f"into your existing repos: list (pasting the file whole drops your hooks)")
    step += 1

    # ⛔ The apply stage cannot succeed as delivered and NOTHING said so. Every
    # deploy method's apply job talks to a cluster (or to an Argo CD server),
    # and the generator emits no `KUBECONFIG`, no secret reference, no login
    # step — by design, because those are the customer's own credentials. But
    # "by design" was only ever true inside this file: the summary listed
    # thresholds, pre-commit and CI wiring, then said "commit and push",
    # leaving the first manual deploy to fail with `connection refused` (or
    # `argocd: not logged in`) and nothing to connect that to a missing step.
    #
    # ⚠️ Deliberately named as a step rather than half-wired: a guessed secret
    # name is a wrong answer that looks like an answer, and credentials are the
    # one thing this tool must not invent.
    # ⛔ The third element exists because the first version of this step said
    # "or the first manual deploy fails on connection" — asserting credentials
    # were the LAST thing missing. For `--deploy helm` the first failure was
    # `open environments/prod/values.yaml: no such file` (a file this generator
    # now writes as a skeleton, #1454 B), i.e. BEFORE any connection is
    # attempted. `--deploy argocd` was the extreme case — the prerequisite was
    # an ArgoCD Application this generator never created — and it is why that
    # method is retired rather than patched (#1351).
    _apply_needs = {
        'kustomize': ('kubectl / helm', 'KUBECONFIG',
                      f'pipeline 裡釘的 threshold-exporter chart（{THRESHOLD_EXPORTER_CHART_VERSION}）'
                      '認得 thresholdConfig.configMaps（含 issue 4477 的版本）；'
                      '不認得時 apply 階段會直接拒絕',
                      f'the threshold-exporter chart the pipeline pins '
                      f'({THRESHOLD_EXPORTER_CHART_VERSION}) to mount '
                      'thresholdConfig.configMaps (a release that includes issue '
                      '4477); the apply stage refuses one that does not'),
        # #4477: conf.d/ deploys as ConfigMap shards, so the target needs a
        # chart that mounts them — the pinned one, until the next release
        # cuts one that does, does not; the apply stage refuses it by name.
        'helm': ('kubectl / helm', 'KUBECONFIG',
                 f'pipeline 裡釘的 threshold-exporter chart（{THRESHOLD_EXPORTER_CHART_VERSION}）'
                 '認得 thresholdConfig.configMaps（含 issue 4477 的版本）；'
                 '不認得時 apply 階段會直接拒絕',
                 f'the threshold-exporter chart the pipeline pins '
                 f'({THRESHOLD_EXPORTER_CHART_VERSION}) to mount '
                 'thresholdConfig.configMaps (a release that includes issue '
                 '4477); the apply stage refuses one that does not'),
    }.get(config.get('deploy'),
          ('kubectl', 'KUBECONFIG', '目標叢集可連線', 'a reachable cluster'))
    if is_zh:
        print(f"  {step}. ⚠️ Apply 階段需要你自己提供叢集憑證——產生出來的 "
              f"pipeline 刻意不含任何憑證。請在你的 CI 設定 "
              f"{_apply_needs[1]}（{_apply_needs[0]} 會用到）。"
              f"⚠️ 憑證是**必要條件之一**，不保證 apply 就能跑：這一步還需要"
              f"目標端已備妥（{_apply_needs[2]}）")
    else:
        print(f"  {step}. ⚠️ The apply stage needs cluster credentials you "
              f"supply — the generated pipeline deliberately contains none. "
              f"Set {_apply_needs[1]} in your CI (that is what "
              f"{_apply_needs[0]} uses). ⚠️ Credentials are ONE prerequisite, "
              f"not a guarantee the apply runs: it also needs "
              f"{_apply_needs[3]}")
    step += 1

    # ── CI wiring (#1357) ──────────────────────────────────
    # ⛔ "Did we write it" comes from `created`, never from the disk: by the
    # time this runs the file exists either way, so a second existence check
    # here would report our own shell as the customer's pre-existing pipeline.
    # Only the remaining question — is a file we did NOT write already wired —
    # is answered by reading, and then only to choose a sentence.
    ci_sel = config.get('ci', 'both')
    gl_root_written = str(Path(output_dir) / _GL_ROOT_SHELL_REL) in created
    gl_status = (_GL_ROOT_CREATE if gl_root_written
                 else _gitlab_root_shell_status(output_dir))
    # Does the customer's root file actually carry an `include:` key? Only
    # used to choose a sentence — never to claim the pipeline is wired.
    gl_has_key = False
    if not gl_root_written:
        try:
            _body = (Path(output_dir) / _GL_ROOT_SHELL_REL).read_text(
                encoding='utf-8', errors='replace')
        except OSError:
            _body = ''
        gl_has_key = bool(_GL_INCLUDE_KEY_RE.search(_body))
    # ⛔ Every state except "we wrote it" and "already wired" leaves the
    # customer with work to do, so this list must be the complement of those
    # two — enumerating the needs-work states instead is how NEEDS_CONVERT got
    # added later and silently inherited "CI will automatically validate".
    # ⛔ Complement, not an enumeration of needs-work states — enumerating is
    # how NEEDS_CONVERT silently inherited "CI will automatically validate".
    # The subdirectory case is unfinished work too: whatever we wrote, the
    # repository root does not include it yet.
    repo_root = _enclosing_repo_root(output_dir)
    gl_in_subdir = repo_root is not None
    gl_subdir_wired = (gl_in_subdir and _gitlab_root_includes(
        repo_root, Path(output_dir).resolve()))
    # ⛔ In a subdirectory the LOCAL status is meaningless — `gl_status` reads
    # `<output_dir>/.gitlab-ci.yml`, a path GitLab never looks at. The only
    # question that matters there is whether the REPOSITORY root includes us.
    # Mixing the two made a correctly-wired subdir repo get "nothing to do"
    # on one line and "you still have work" on the next.
    if gl_in_subdir:
        # ⛔ GitHub is unconditionally unfinished in a subdirectory: its
        # workflow must be MOVED to the repository root and there is no
        # `include:` indirection to rescue it. Deriving this solely from the
        # GitLab question meant a run could warn "GitHub is NOT wired" and
        # then close with "will automatically validate your config" — the
        # contradiction the non-subdir path was fixed for, still live here.
        gh_selected = ci_sel in ('github', 'both')
        gl_selected = ci_sel in ('gitlab', 'both')
        gl_needs_manual = gh_selected or (gl_selected and not gl_subdir_wired)
    else:
        gl_needs_manual = (ci_sel in ('gitlab', 'both')
                           and not gl_root_written
                           and gl_status != _GL_ROOT_ALREADY_WIRED)

    if ci_sel in ('github', 'both'):
        # ⛔ GitHub needs this warning MORE than GitLab, not less. GitLab at
        # least has `include:`, so a pipeline in a subdirectory can be
        # rescued from the root; GitHub Actions loads
        # `<repo-root>/.github/workflows/` and nothing else, with no
        # indirection to recover it. A workflow written one level down is
        # simply inert, so "GitHub wiring done" there is a clean bill of
        # health for something that will never run — #1357's shape, on the
        # leg that has no remedy.
        if repo_root is not None:
            rel = Path(output_dir).resolve().relative_to(repo_root)
            if is_zh:
                print(f"  {step}. ⚠️ GitHub 尚未接線：workflow 產在 "
                      f"`{rel.as_posix()}/` 底下，而 GitHub Actions 只會載入 "
                      f"**repo 根目錄**的 `.github/workflows/`。請把 "
                      f"`{(rel / _GH_WORKFLOW_REL).as_posix()}` 移到 "
                      f"`{_GH_WORKFLOW_REL.as_posix()}`"
                      f"（GitHub 沒有 include 機制可以繞過這件事）")
            else:
                print(f"  {step}. ⚠️ GitHub is NOT wired: the workflow was "
                      f"written under `{rel.as_posix()}/`, and GitHub Actions "
                      f"loads only the **repository root** "
                      f"`.github/workflows/`. Move "
                      f"`{(rel / _GH_WORKFLOW_REL).as_posix()}` to "
                      f"`{_GH_WORKFLOW_REL.as_posix()}` — GitHub has no "
                      f"`include:` mechanism to work around this.")
        elif is_zh:
            print(f"  {step}. GitHub 接線已完成：{_GH_WORKFLOW_REL.as_posix()} "
                  f"位於 GitHub Actions 會自動載入的目錄")
        else:
            print(f"  {step}. GitHub wiring done: {_GH_WORKFLOW_REL.as_posix()} "
                  f"sits where GitHub Actions auto-loads it")
        step += 1

    if ci_sel in ('gitlab', 'both'):
        # ⛔ Every GitLab claim below is about the REPOSITORY root, which is
        # the only path GitLab auto-loads. If we were pointed at a
        # subdirectory, none of them is true of the repo — say so instead of
        # asserting wiring we did not do.
        if repo_root is not None and _gitlab_root_includes(
                repo_root, Path(output_dir).resolve()):
            # ⛔ Check the REAL root file before instructing. The subdir
            # branch used to take precedence over every other state and
            # never looked at the repository root at all, so a customer who
            # had already wired the subdirectory path correctly was told to
            # add a line their file already contains.
            rel = Path(output_dir).resolve().relative_to(repo_root)
            if is_zh:
                print(f"  {step}. GitLab 接線已就緒：repo 根目錄的 "
                      f"{_GL_ROOT_SHELL_REL.as_posix()} 已經 include 了 "
                      f"`{(rel / _GL_PIPELINE_REL).as_posix()}`（未修改），"
                      f"無需額外動作")
            else:
                print(f"  {step}. GitLab wiring already in place: the "
                      f"repository-root {_GL_ROOT_SHELL_REL.as_posix()} "
                      f"already includes "
                      f"`{(rel / _GL_PIPELINE_REL).as_posix()}` "
                      f"(left untouched) — nothing to do")
        elif repo_root is not None:
            rel = Path(output_dir).resolve().relative_to(repo_root)
            want = (rel / _GL_PIPELINE_REL).as_posix()
            # ⛔ Same machinery as the non-subdir leg. This branch used to
            # print an unconditional bare list item without looking at the
            # file at all — which is the destructive fragment this module was
            # rewritten twice to eliminate, reintroduced for the subdirectory
            # case. Measured: on a repo with NO root pipeline it produced a
            # top-level sequence (GitLab requires a hash, so the pipeline
            # still never ran), and on a root file whose `include:` is a
            # scalar / flow list / single mapping it was a syntax error that
            # took the customer's ENTIRE root pipeline down.
            root_status = _classify_root_file(
                repo_root / _GL_ROOT_SHELL_REL, want)
            if root_status == _GL_ROOT_DUPLICATE_KEY:
                # #4111: no snippet for a file GitLab reads differently from
                # how it looks — say where the output went, name the key, stop.
                lead = (f"這次的輸出目錄是 `{rel.as_posix()}/`，要由 repo 根目錄的 "
                        f"`.gitlab-ci.yml` include 它，但" if is_zh else
                        f"This run wrote into `{rel.as_posix()}/`, which the "
                        f"repository-root `.gitlab-ci.yml` has to include, but: ")
                print(f"  {step}. ⚠️ {lead}"
                      + _gl_duplicate_key_text(repo_root / _GL_ROOT_SHELL_REL, is_zh))
            else:
                # CREATE (there is no repo-root pipeline at all) takes the block
                # too: the customer is writing a brand-new file whose entire
                # content is what we print, so there is no existing style to
                # collide with. NEEDS_INCLUDE is the append-at-EOF case the
                # post-condition already proved safe.
                snippet = (_gl_block_for(want)
                           if root_status in (_GL_ROOT_CREATE,
                                              _GL_ROOT_NEEDS_INCLUDE)
                           else _gl_example_for(want))
                if is_zh:
                    print(f"  {step}. ⚠️ 這次的輸出目錄是 `{rel.as_posix()}/`，"
                          f"不是 repo 根目錄。GitLab 只會自動載入 **repo 根目錄** 的 "
                          f"`.gitlab-ci.yml`，所以產在這個子目錄裡的那一份不會被讀到。"
                          f"請讓 repo 根目錄的 `.gitlab-ci.yml` 最後長成這樣"
                          f"（保留你原本的項目，照你檔案既有的縮排）：")
                else:
                    print(f"  {step}. ⚠️ This run wrote into `{rel.as_posix()}/`, "
                          f"not the repository root. GitLab auto-loads only the "
                          f"**repository root** `.gitlab-ci.yml`, so the one "
                          f"generated here is not read. Make your "
                          f"repository-root `.gitlab-ci.yml` end up like this "
                          f"(keep your own entries, match its indentation):")
                print()
                for line in snippet.rstrip('\n').splitlines():
                    print(f"       {line}")
                print()
        elif gl_root_written:
            if is_zh:
                print(f"  {step}. GitLab 接線已完成：已產生根目錄 "
                      f"{_GL_ROOT_SHELL_REL.as_posix()}（GitLab 只會自動載入這個路徑），"
                      f"它 include 了 {_GL_PIPELINE_REL.as_posix()}")
            else:
                print(f"  {step}. GitLab wiring done: generated "
                      f"{_GL_ROOT_SHELL_REL.as_posix()} (the only path GitLab "
                      f"auto-loads), which includes {_GL_PIPELINE_REL.as_posix()}")
        elif gl_status == _GL_ROOT_ALREADY_WIRED:
            if is_zh:
                print(f"  {step}. GitLab 接線已就緒：你既有的根目錄 "
                      f"{_GL_ROOT_SHELL_REL.as_posix()} 已經 include "
                      f"{_GL_PIPELINE_REL.as_posix()}（未修改），無需額外動作")
            else:
                print(f"  {step}. GitLab wiring already in place: your existing "
                      f"root {_GL_ROOT_SHELL_REL.as_posix()} already includes "
                      f"{_GL_PIPELINE_REL.as_posix()} (left untouched) — "
                      f"nothing to do")
        else:
            # ⛔ The one place this tool asks the customer to edit a file
            # itself refused to touch. Print the literal snippet: "add an
            # include" is an instruction they have to translate, and this is
            # the point at which a wrong translation leaves the whole pipeline
            # inert with nothing red anywhere.
            # ⛔ Three states, one safe instruction. NEEDS_APPEND,
            # NEEDS_CONVERT and UNPARSEABLE differ in what we know about
            # their file, but not in what we can safely tell them: show the
            # end state, never a fragment whose indentation and block/flow
            # style we cannot see. (An earlier version printed a ready-made
            # list item for NEEDS_APPEND; flow sequences, aliases and
            # non-2-space indentation all made that a syntax error that took
            # the customer's whole pipeline down.)
            if gl_status == _GL_ROOT_DUPLICATE_KEY:
                # #4111: no snippet — see `_gl_duplicate_key_text`.
                print(f"  {step}. ⚠️ " + _gl_duplicate_key_text(
                    Path(output_dir) / _GL_ROOT_SHELL_REL, is_zh))
            elif gl_status == _GL_ROOT_NEEDS_INCLUDE:
                if is_zh:
                    print(f"  {step}. ⚠️ 你的 repo 已有根目錄 "
                          f"{_GL_ROOT_SHELL_REL.as_posix()}，但裡面沒有 "
                          f"`include:` — 未修改。請把下列這段**加在檔案最後**，"
                          f"否則產生的 pipeline 不會執行：")
                else:
                    print(f"  {step}. ⚠️ Your repo has a root "
                          f"{_GL_ROOT_SHELL_REL.as_posix()} with no "
                          f"`include:` — left untouched. Append the block below "
                          f"AT THE END of that file, or the generated "
                          f"pipeline never runs:")
            else:
                if gl_status == _GL_ROOT_UNPARSEABLE:
                    lead_zh = (f"你的 repo 已有根目錄 "
                               f"{_GL_ROOT_SHELL_REL.as_posix()}，但無法解析它")
                    lead_en = (f"Your repo has a root "
                               f"{_GL_ROOT_SHELL_REL.as_posix()} that could "
                               f"not be parsed")
                elif gl_status == _GL_ROOT_NEEDS_CONVERT and not gl_has_key:
                    # ⛔ NEEDS_CONVERT has TWO causes and only one of them
                    # involves an existing `include:`. The other is a file
                    # whose SHAPE (a `...` document-end marker, a JSON/flow
                    # root) makes the append post-condition fail even though
                    # there is no `include:` key at all. Telling that owner
                    # their file "already has an `include:`" — and warning
                    # them not to add a second one — sends them looking for a
                    # key that is not there, and the likeliest reaction is to
                    # doubt the tool rather than follow the example below.
                    lead_zh = (f"你的 repo 已有根目錄 "
                               f"{_GL_ROOT_SHELL_REL.as_posix()}，"
                               f"而它的格式讓我們無法安全地直接附加")
                    lead_en = (f"Your repo's root "
                               f"{_GL_ROOT_SHELL_REL.as_posix()} has a shape "
                               f"we cannot safely append to")
                else:
                    lead_zh = (f"你的 repo 已有根目錄 "
                               f"{_GL_ROOT_SHELL_REL.as_posix()}，且已經有 "
                               f"`include:`")
                    lead_en = (f"Your repo's root "
                               f"{_GL_ROOT_SHELL_REL.as_posix()} already has "
                               f"an `include:`")
                if is_zh:
                    print(f"  {step}. ⚠️ {lead_zh} — 未修改。請自行編輯它，"
                          f"讓 `include:` 最後長成下面這樣（保留你原本的項目，"
                          f"照你檔案既有的縮排來寫；不要另外再開一個 "
                          f"`include:`，那會蓋掉你原本的）：")
                else:
                    print(f"  {step}. ⚠️ {lead_en} — left untouched. Edit it "
                          f"so the `include:` ends up like this (keep your "
                          f"own entries, and match your file's existing "
                          f"indentation; do not add a second `include:` key "
                          f"— it would drop what you have):")
            if gl_status != _GL_ROOT_DUPLICATE_KEY:
                print()
                for line in _gitlab_root_snippet_for(gl_status).rstrip('\n').splitlines():
                    print(f"       {line}")
                print()
        step += 1

    # ⛔ Placement is not wiring. The two steps above say where to PUT the
    # generated files; they say nothing about what is INSIDE them, and the
    # contents are authored for an install at the repository root. Follow the
    # instructions to the letter from `-o alerting/` and the result is a
    # pipeline that is loaded, valid, and matches nothing — no job is ever
    # created, so the repo goes permanently green having validated nothing.
    # That is #1357's outcome reached by obeying our own remedy, so the remedy
    # has to carry this half too.
    #
    # ⛔ issue 1454 C CHANGED WHAT THIS STEP IS. The contents are parameterised
    # on the offset now, so the honest step is no longer "here is your
    # homework" but "here is the check". It lists the paths that are STILL
    # root-relative — which should be none — and says so in one line when the
    # list is empty. Keeping the step rather than deleting it is the point: a
    # future site that forgets `_offset_path` shows up here instead of shipping
    # a filter that matches nothing, and `_tree_prefixes` recognises BOTH
    # spellings precisely so a missed one stays visible.
    #
    # ⚠️ Still not a paste-ready patch for anything it does find: rewriting a
    # customer's own edits is the class of change the `include:` work spent
    # three rounds learning not to hand out blind. What this tool wrote, it
    # now writes correctly; what it finds beyond that, it names.
    # ⛔ Whether this step PRINTED is the only honest input to the closing
    # line. `gl_needs_manual` answers "is the include still to be pasted",
    # which is a different question: on `--ci gitlab` into a subdirectory of
    # an already-wired repo the include is done, so it is False — and the
    # closing line then promised "GitLab CI will automatically validate your
    # config" two lines under a step that says "otherwise no job is ever
    # created, and the pipeline stays green forever having validated
    # nothing". Derived from what was actually emitted rather than by adding
    # another term to the boolean, so a future step that also leaves work
    # behind cannot forget to enrol itself.
    subdir_work_pending = False
    if gl_in_subdir:
        rel = Path(output_dir).resolve().relative_to(repo_root)
        offset = rel.as_posix()
        targets = []
        if ci_sel in ('github', 'both'):
            targets.append(_GH_WORKFLOW_REL)
        if ci_sel in ('gitlab', 'both'):
            targets.append(_GL_PIPELINE_REL)
        # The generated artifacts are not the only ones carrying repo-root
        # paths — `.pre-commit-config.da.yaml` was the one the old enumeration
        # missed, and the whole reason that summary could be obeyed to the
        # letter and still leave a hook permanently Skipped. It is derived here
        # from its own file rather than re-listed, same as the CI pair.
        precommit_paths = _precommit_root_relative_paths(
            Path(output_dir) / _PRECOMMIT_SNIPPET_REL)
        listed = []
        for rel_path in targets:
            values = [
                v for v in _root_relative_ci_paths(
                    Path(output_dir) / rel_path, offset)
                if not v.startswith(f'{offset}/')
            ]
            if values:
                listed.append(((rel / rel_path).as_posix(), values))
        stale_precommit = [
            v for v in precommit_paths if not v.startswith(f'{offset}/')
        ]
        if stale_precommit:
            listed.append((
                (rel / _PRECOMMIT_SNIPPET_REL).as_posix(),
                stale_precommit,
            ))
        if not listed:
            if is_zh:
                print(f"  {step}. ✅ 產生出來的內容已經以 `{offset}/` 為基準"
                      f"寫好了（path filter、`CONFIG_DIR`、docker mount、"
                      f"apply 路徑、pre-commit 的 `files:` 與 `--config-dir`"
                      f"），沒有需要你自己補前綴的路徑。")
            else:
                print(f"  {step}. ✅ The generated CONTENTS are already written "
                      f"relative to `{offset}/` (path filters, `CONFIG_DIR`, "
                      f"the docker mounts, the apply paths, and pre-commit's "
                      f"`files:` / `--config-dir`). Nothing left for you to "
                      f"prefix.")
            print()
            step += 1
        if listed:
            if is_zh:
                print(f"  {step}. ⚠️ 還沒完：產生出來的 pipeline **內容**是以 "
                      f"repo 根目錄為基準寫的，而這次寫到 `{rel.as_posix()}/`。"
                      f"接好線之後，下列路徑仍指向 repo 根目錄下不存在的位置，"
                      f"每一個都要自己補上 `{rel.as_posix()}/` 前綴 —— 否則 "
                      f"job 根本不會被建立，pipeline 會永遠是綠的、而且什麼都"
                      f"沒驗到：")
            else:
                print(f"  {step}. ⚠️ Not done yet: the generated pipeline's "
                      f"CONTENTS are written relative to the repository root, "
                      f"but this run wrote into `{rel.as_posix()}/`. Once "
                      f"wired, the paths below still point at places that do "
                      f"not exist at the repository root. Prefix each of them "
                      f"with `{rel.as_posix()}/` yourself — otherwise no job "
                      f"is ever created, and the pipeline stays green forever "
                      f"having validated nothing:")
            print()
            for shown, values in listed:
                print(f"       {shown}")
                for value in values:
                    print(f"         {value}  →  {rel.as_posix()}/{value}")
            print()
            step += 1
            subdir_work_pending = True

    # ⛔ Was an unconditional "CI will automatically validate your config".
    # False on every `--ci gitlab` run — nothing loaded the pipeline — and it
    # is still false on the brownfield GitLab path until the include is
    # pasted. The claim now names the platform it is true for.
    #
    # ⛔ `gl_needs_manual` is a GitLab-only condition, so on `--ci both` it must
    # not be spoken over the combined platform name: GitHub Actions auto-loads
    # `.github/workflows/` and validates on push no matter what the customer
    # does about the GitLab include. Saying "only then does GitHub Actions +
    # GitLab CI validate" contradicts the GitHub wiring line printed two steps
    # earlier, and teaches the reader that the two legs are coupled.
    platform = {
        'github': 'GitHub Actions',
        'gitlab': 'GitLab CI',
        'both': 'GitHub Actions + GitLab CI',
    }.get(ci_sel, 'CI')
    if gl_needs_manual or subdir_work_pending:
        if gl_in_subdir:
            # ⛔ In a subdirectory the hardcoded `both` sentence is backwards:
            # it says GitHub validates automatically, but GitHub is the leg
            # that cannot be rescued from the root. Say the generic thing.
            if is_zh:
                print(f"  {step}. 依上面的說明處理完之後提交並推送 — "
                      f"CI 才會讀到這些設定")
            else:
                print(f"  {step}. Complete the step(s) above, then commit and "
                      f"push — only then does CI see this config")
        elif ci_sel == 'both':
            if is_zh:
                print(f"  {step}. 提交並推送 — GitHub Actions 會自動驗證；"
                      f"GitLab CI 要等你依上面的說明處理完之後才會")
            else:
                print(f"  {step}. Commit and push — GitHub Actions validates "
                      f"automatically; GitLab CI only after you complete the "
                      f"step above")
        elif is_zh:
            print(f"  {step}. 依上面的說明處理完之後提交並推送 — "
                  f"{platform} 才會驗證你的配置")
        else:
            print(f"  {step}. Complete the step above, then commit and push — "
                  f"only then does {platform} validate your config")
    else:
        if is_zh:
            print(f"  {step}. 提交並推送 — {platform} 會自動驗證你的配置")
        else:
            print(f"  {step}. Commit and push — {platform} will automatically "
                  f"validate your config")
    step += 1

    # shlex.quote: this line is a command, so `-o "alerting app"` must not
    # split into two arguments (rc=2) when copied. Plain paths stay unquoted.
    confd_rel = shlex.quote(_as_typed_here(output_dir, 'conf.d/'))
    print()
    if is_zh:
        print("  📖 完整指南: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/")
        print(f"  🛠️  驗證: da-tools validate-config --config-dir {confd_rel}")
        # #1447: `da-tools` is the entry point *inside the image*; there is no
        # binary of that name to install, so a bare copy-paste ends in
        # `command not found`. The guide declares the docker prefix once — say
        # here that one is needed, rather than leaving the reader to find out.
        print("     （`da-tools` 是映像裡的進入點，不是可安裝的執行檔；"
              "本機執行請加上指南裡的 docker run 前綴）")
    else:
        print("  📖 Full guide: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/")
        print(f"  🛠️  Validate: da-tools validate-config --config-dir {confd_rel}")
        print("     (`da-tools` is the entry point inside the image, not an "
              "installable binary — prefix it with the docker run line from "
              "the guide)")
    print()


__all__ = [
    '_print_summary',
]
