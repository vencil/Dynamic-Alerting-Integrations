"""`--dry-run`: print what a run would write, and why, without writing.
"""
from __future__ import annotations

import sys
from typing import Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_exitcodes import EXIT_OK  # noqa: E402
import _init_lang  # noqa: E402
from _init_layout import _GL_ROOT_SHELL_REL, _enclosing_repo_root  # noqa: E402
from _init_dupkey import _duplicate_key_in  # noqa: E402
from _init_gitlab_root import (  # noqa: E402
    _GL_ROOT_ALREADY_WIRED, _GL_ROOT_CREATE, _GL_ROOT_DUPLICATE_KEY,
    _gitlab_root_includes, _gitlab_root_shell_status, _gl_duplicate_key_text,
)
from _init_confd_tree import _ConfdPlan, _plan_notice_lines, _refuse_conflicts  # noqa: E402
from _init_plan import _plan_confd, _preview_files  # noqa: E402
from _init_ownership import (  # noqa: E402
    _EXIST_NOT_FILE, _EXIST_UNOWNED, _OWN_ABSENT, _Ownership, _Stale,
    _classify_existing, _existing_files, _existing_tag, _read_ownership,
    _stale_lines,
)


def _handle_dry_run(config: dict, output_dir: str,
                    plan: Optional[_ConfdPlan] = None,
                    existing: Optional[dict[str, str]] = None,
                    force: bool = False,
                    own: Optional[_Ownership] = None,
                    stale: Optional[_Stale] = None) -> None:
    """Handle --dry-run mode: preview files without writing.

    #1447: this is the only non-destructive way to see what `init` will do,
    so it is the one place where "this file already exists and will be
    replaced" is still actionable — everywhere else the reader is told after
    the write. It listed the paths and nothing else, which meant
    `--dry-run --force` printed a screen of files about to be overwritten
    with no hint that any of them existed.

    #1942: the preview follows the same `_plan_confd` the real run writes
    from — a tree the real run refuses exits EXIT_VIOLATION here too, and a
    carrier left to the customer is not listed but named, with the reason.

    Issue 1465: each existing file carries its ledger classification, and a
    refusal the real run would make without `--force` (initialized directory,
    or files that are not init's) is SAID, not enacted — that refusal is
    lifted by `--force`, and seeing what `--force` would replace is the
    reason to run the preview. The #1942 conflicts above stay a hard exit:
    `--force` does not lift them either.
    """
    is_zh = _init_lang.CLI_LANG == 'zh'
    if plan is None:
        plan = _plan_confd(config, output_dir)
    _refuse_conflicts(plan)
    if own is None:
        own = _read_ownership(output_dir)
    if existing is None:
        existing = _classify_existing(_preview_files(config, output_dir, plan),
                                      output_dir, own)
    print("DRY RUN — " + ("以下檔案會被產生：" if is_zh else "The following files would be created:"))
    print()
    on_disk = _existing_files(output_dir)
    files = _preview_files(config, output_dir, plan)
    overwritten = 0
    for f in files:
        # ⛔ `as_posix()`: the skip notices below spell paths with `/` on every
        # platform, and a bare `Path` printed `conf.d\db-a.yaml` on Windows —
        # two spellings of one tree in one preview (#2558).
        rel = Path(f).relative_to(output_dir).as_posix()
        if rel in existing:
            overwritten += 1
            print(f"  {rel}" + ("（已存在，會被覆寫）" if is_zh
                                else " (exists — would be overwritten)")
                  + _existing_tag(existing[rel], is_zh))
        elif str(Path(f).resolve()) in on_disk:
            # The marker: init rewrites it on every run by definition.
            overwritten += 1
            print(f"  {rel}" + ("（已存在，會被覆寫）" if is_zh
                                else " (exists — would be overwritten)"))
        else:
            print(f"  {rel}")
    print(f"\n  {'總計' if is_zh else 'Total'}: {len(files)}")
    if overwritten:
        if is_zh:
            print(f"  ⚠️  其中 {overwritten} 個已經存在，內容會被取代且沒有備份。")
        else:
            print(f"  ⚠️  {overwritten} of them already exist and would be "
                  f"replaced, with no backup.")
    if not force:
        if own.state != _OWN_ABSENT:
            print("  ⛔ " + ("此目錄已初始化：實際執行不加 --force 會拒絕（rc 1）。"
                            if is_zh else
                            "This directory is already initialized: the real "
                            "run refuses without --force (rc 1)."))
        elif any(k in (_EXIST_UNOWNED, _EXIST_NOT_FILE)
                 for k in existing.values()):
            print("  ⛔ " + ("上列標「不是 init 產生的」或「不是一般檔案」的路徑：實際執行不加 "
                            "--force 會拒絕（rc 1），不寫任何檔。" if is_zh else
                            "Paths marked \"not written by init\" or \"not a "
                            "regular file\": the real "
                            "run refuses without --force (rc 1) and writes "
                            "nothing."))
    stale_lines = _stale_lines(stale, is_zh, done=False)
    if stale_lines:
        print()
        print("  " + ("上次由 init 產生、這次不再產生（加 --force 執行時處理）："
                      if is_zh else
                      "Generated by init before, no longer generated (handled "
                      "by a run with --force):"))
        for line in stale_lines:
            print(f"  ✗ {line}")
    skip_lines = _plan_notice_lines(plan, is_zh,
                                    str(Path(output_dir) / 'conf.d'))
    if skip_lines:
        print()
        print("  " + ("不會產生（可能已由你既有的檔案宣告，原封不動）：" if is_zh
                      else "Would NOT be generated (possibly declared by your "
                           "own files, left untouched):"))
        for line in skip_lines:
            print(f"  ↷ {line}")

    # ⛔ `--dry-run` is the flag people use to answer "what will this do to my
    # repo", and it exits before `_print_summary` — which is the only place
    # the manual-wiring instruction lives. So on a repo that already has a
    # root `.gitlab-ci.yml` the ONLY signal was an absent filename, and the
    # reader had no way to learn the GitLab leg would be inert until they
    # hand-edit their own file.
    # ⛔ The subdirectory case first: `_gitlab_root_shell_status` reads
    # `<output_dir>/.gitlab-ci.yml`, so with `-o sub/` it reports `create`
    # and this whole block stayed silent — while the REAL run warned. The
    # flag whose job is "what will this do to my repo" must not be the one
    # that hides it.
    repo_root = _enclosing_repo_root(output_dir)
    ci_sel = config.get('ci', 'both')
    # ⛔ Same question the real run asks. Warning unconditionally told a
    # customer with a correctly wired split-pipeline repo that their config
    # would not be loaded, and promised a remedy the real run never prints —
    # from the flag whose entire job is "what will this do to my repo".
    _gl_ok = (repo_root is not None
              and ci_sel in ('gitlab', 'both')
              and _gitlab_root_includes(repo_root,
                                        Path(output_dir).resolve()))
    _gh_pending = repo_root is not None and ci_sel in ('github', 'both')
    if repo_root is not None and (_gh_pending or not _gl_ok):
        rel = Path(output_dir).resolve().relative_to(repo_root)
        print()
        # ⛔ Name only the platforms this run actually selected. The text was
        # unconditionally "Both GitHub Actions and GitLab", so `--ci github`
        # — which writes no GitLab config at all — was told its
        # (non-existent) GitLab config would not load, and vice versa. The
        # real run already branches correctly; this is the one flag whose job
        # is answering "what will this do to my repo", so it must not be the
        # one that describes a platform the run never touched.
        affected = []
        if ci_sel in ('github', 'both'):
            affected.append('GitHub Actions')
        if ci_sel in ('gitlab', 'both'):
            affected.append('GitLab')
        names = ' 與 '.join(affected)
        names_en = ' and '.join(affected)
        if is_zh:
            print(f"  ⚠️ 輸出目錄是 `{rel.as_posix()}/`，不是 repo 根目錄。"
                  f"{names} 只讀 repo 根目錄，"
                  f"所以產在這裡的 CI 設定不會被載入（實跑時會印出補救步驟）。")
        else:
            print(f"  ⚠️ The output directory is `{rel.as_posix()}/`, not the "
                  f"repository root. {names_en} read"
                  f"{'' if len(affected) > 1 else 's'} only "
                  f"the repository root, so CI config generated here is not "
                  f"loaded (the real run prints the remedy).")
        if ci_sel in ('gitlab', 'both') and _duplicate_key_in(
                repo_root / _GL_ROOT_SHELL_REL) is not None:
            # #4111: the remedy the real run prints is "fix this first".
            print("  ⚠️ " + _gl_duplicate_key_text(
                repo_root / _GL_ROOT_SHELL_REL, is_zh))
    elif repo_root is not None:
        # ⛔ Subdirectory, and the include is already in place — so the block
        # above (whose text is "not loaded") would be false here and stayed
        # silent instead. Silent is worse: being wired is not being done. The
        # generated CONTENTS are still written relative to the repository
        # root, so every path filter in them misses the real files and the
        # pipeline goes green having created no jobs — #1357's outcome, from
        # the one flag whose entire job is "what will this do to my repo".
        # The real run enumerates the paths (it can read what it wrote); a
        # preview has nothing to read, so it names the work without faking a
        # list.
        rel = Path(output_dir).resolve().relative_to(repo_root)
        print()
        if is_zh:
            print(f"  ⚠️ 根目錄的 .gitlab-ci.yml 已經 include 了這次的輸出，"
                  f"所以 pipeline 會被載入 —— 但輸出目錄是 "
                  f"`{rel.as_posix()}/`，產生出來的**內容**仍以 repo 根目錄"
                  f"為基準，路徑過濾器一個都對不上，於是不會建立任何 job、"
                  f"pipeline 永遠是綠的而且什麼都沒驗到"
                  f"（實跑時會逐條列出要補 `{rel.as_posix()}/` 前綴的路徑）。")
        else:
            print(f"  ⚠️ The repository-root .gitlab-ci.yml already includes "
                  f"this output, so the pipeline IS loaded — but the output "
                  f"directory is `{rel.as_posix()}/` and the generated "
                  f"CONTENTS are still written relative to the repository "
                  f"root. Every path filter in them misses the real files, so "
                  f"no job is created and the pipeline stays green having "
                  f"validated nothing (the real run lists each path needing a "
                  f"`{rel.as_posix()}/` prefix).")
    elif ci_sel in ('gitlab', 'both'):
        status = _gitlab_root_shell_status(output_dir)
        if status == _GL_ROOT_DUPLICATE_KEY:
            # #4111: the real run prints no snippet for it either.
            print()
            print("  ⚠️ " + _gl_duplicate_key_text(
                Path(output_dir) / _GL_ROOT_SHELL_REL, is_zh))
        elif status not in (_GL_ROOT_CREATE, _GL_ROOT_ALREADY_WIRED):
            print()
            if is_zh:
                print(f"  ⚠️ 你的 repo 已有根目錄 {_GL_ROOT_SHELL_REL.as_posix()}，"
                      f"本工具不會修改它。實際執行後仍須自行接上 include:，"
                      f"否則產生的 GitLab pipeline 不會執行"
                      f"（實跑時會印出該貼的內容）。")
            else:
                print(f"  ⚠️ Your repo already has a root "
                      f"{_GL_ROOT_SHELL_REL.as_posix()}; this tool will not "
                      f"modify it. You will still have to wire in the "
                      f"include: yourself or the generated GitLab pipeline "
                      f"never runs (the real run prints what to add).")
    sys.exit(EXIT_OK)


__all__ = [
    '_handle_dry_run',
]
