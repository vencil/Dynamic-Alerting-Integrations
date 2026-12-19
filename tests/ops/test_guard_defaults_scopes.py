"""#1219：Defaults Impact Guard 的 scope 解析必須指到真的被改的那棵樹。

原本的失效是複合的：shallow clone 讓 `git diff` 取不到 base ref、`|| true`
把失敗吞掉、scope 於是退回一個 PR 從沒碰過的目錄，然後貼綠。**兩個缺陷互相
遮蔽**——scope 永遠算不出來，所以永遠踩不到「scope 落在 config-dir 之外」
那條路。本檔釘住修好後的那一步：給定改動清單，解析出來的 (config-dir, scope)
必須落在該檔自己的 conf.d 樹上。

非空虛守衛的期望值刻意寫成**字面值**：從被守護的對象推導出來的斷言不守護它
（#1283 的教訓——期望集寫成 `*_EXTRA_SCANNED` 會讓清空那個 tuple 同時清空期望）。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from _platform_fs import symlink_or_skip
from _tree import repo_files

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "scripts" / "ops"))

import guard_defaults_scopes as mod  # noqa: E402
from _workflow_steps import load_workflow  # noqa: E402

_WORKFLOW = _REPO / ".github" / "workflows" / "guard-defaults-impact.yml"

# 字面錨點：這些 conf.d 樹在 repo 內確實存在，且**沒有一棵**位於 guard 從前
# 唯一會驗的那個目錄底下。若整批消失，下面的 live-repo 測試會變成空虛通過，
# 所以它們必須寫死在這裡而不是從掃描結果推導。
_ANCHOR_ROOTS = {
    "components/threshold-exporter/config/conf.d",
    "try-local/seed/conf.d",
    "rule-packs/recipes/examples/conf.d",
}
_LEGACY_ONLY_ROOT = "components/threshold-exporter/config/conf.d"


def _discover_defaults() -> list[str]:
    """探索式，非列舉：任何新增的 `_defaults.yaml` 自動納入。

    走 `git ls-files`（tests/_tree.py）而不是 `rglob`：後者會走進
    node_modules 與 `.claude/worktrees` 底下整份 repo 的副本，把副本裡的
    `_defaults.yaml` 也當成本樹的（且原本的 skip 只認 `.git/`）。
    """
    return sorted(p.relative_to(_REPO).as_posix()
                  for p in repo_files("_defaults.yaml"))


class TestRootResolution:
    @pytest.mark.parametrize(
        "path,expected",
        [
            ("try-local/seed/conf.d/_defaults.yaml", "try-local/seed/conf.d"),
            ("a/conf.d/db/mariadb/_defaults.yaml", "a/conf.d"),
            # 巢狀 conf.d 取內層——那才是該份設定被解析時的根
            ("a/conf.d/b/conf.d/_defaults.yaml", "a/conf.d/b/conf.d"),
            ("no/such/tree/_defaults.yaml", None),
            # 目錄自己叫 conf.d 但檔案就在其下 → 根是它
            ("conf.d/_defaults.yaml", "conf.d"),
        ],
    )
    def test_conf_d_root(self, path, expected):
        assert mod.conf_d_root(path) == expected

    def test_single_dir_narrows_scope(self):
        targets, unmanaged = mod.resolve(["x/conf.d/db/_defaults.yaml"])
        assert targets == [("x/conf.d", "db")]
        assert unmanaged == []

    @pytest.mark.parametrize("changed", [
        ["x/conf.d/_defaults.yaml", "x/conf.d/db/_defaults.yaml"],
        # 兩個都不是根：只有「擴成根」會得到 "."，挑其中一個目錄則不會。
        ["x/conf.d/a/_defaults.yaml", "x/conf.d/b/_defaults.yaml"],
    ], ids=["root-and-sub", "two-subs"])
    def test_multiple_dirs_under_one_root_widen_to_root(self, changed):
        """串接編輯必須整棵重驗，否則跨層的 redundant-override 驗不出來。"""
        targets, _ = mod.resolve(changed)
        assert targets == [("x/conf.d", ".")]

    def test_independent_trees_produce_independent_targets(self):
        targets, _ = mod.resolve(
            ["a/conf.d/_defaults.yaml", "b/conf.d/_defaults.yaml"]
        )
        assert targets == [("a/conf.d", "."), ("b/conf.d", ".")]

    @pytest.mark.parametrize("changed", [
        "x/conf.d/db/_defaults.yaml",
        "x/conf.d/_defaults.yaml",
        "a/conf.d/b/conf.d/team/sub/_defaults.yaml",
    ])
    def test_scope_is_relative_to_the_config_dir(self, changed):
        """⛔ da-guard 的 `--scope` 相對路徑對 `--config-dir` 解析（#2588）。

        輸出 repo 相對的 `x/conf.d/db` 會被 da-guard 解析成 `x/conf.d/x/conf.d/db`
        ⇒ 不存在 ⇒ exit 2。所以 config-dir 接上 scope 必須回到被改檔案所在的目錄。
        """
        (root, scope), = mod.resolve([changed])[0]
        assert not scope.startswith(root), (root, scope)
        assert str(PurePosixPath(root) / scope) == str(PurePosixPath(changed).parent)

    def test_unmanaged_is_reported_not_dropped(self):
        """⛔ 靜默略過正是本票要消滅的形狀——必須回報出來讓呼叫端說明。"""
        targets, unmanaged = mod.resolve(["docs/example/_defaults.yaml"])
        assert targets == []
        assert unmanaged == ["docs/example/_defaults.yaml"]

    def test_a_leading_blank_does_not_move_the_file_to_another_tree(self):
        """⛔ 這是 TAB 缺陷的安靜版本，而且結局一樣是綠燈報錯的樹。

        ` conf.d/db/_defaults.yaml`（一個前導空格）在 Linux 上是一棵**不同**的
        樹。先前 `resolve()` 開頭寫 `raw.strip()`，於是它被改寫成
        `conf.d/db/_defaults.yaml`——**一棵確實存在的別的樹**——da-guard 去驗
        那一棵、sticky 留言貼綠。#1219 的結局，換一個入口。
        """
        targets, unmanaged = mod.resolve([" conf.d/db/_defaults.yaml"])
        assert targets == [], (
            f"a path was rewritten onto another tree: {targets}")
        assert unmanaged == [" conf.d/db/_defaults.yaml"], (
            "the leading blank must survive into the report, so the operator "
            f"sees the name that was actually changed: {unmanaged}")

    def test_a_trailing_blank_is_not_trimmed_away_either(self):
        """同一條的另一半：尾隨空白也是檔名的一部分。"""
        targets, _ = mod.resolve(["x/conf.d/db /_defaults.yaml"])
        assert targets == [("x/conf.d", "db ")], targets

    def test_a_backslash_in_a_name_is_not_a_directory_separator(self):
        """⛔ 同一類別的第三個成員，先前活在同一個函式裡。

        反斜線在 POSIX 檔名裡合法（`mkdir 'we\\ird'` 在 Linux 上直接成功），而
        `conf_d_root` / `resolve` 都對路徑做過 `replace("\\\\", "/")`。於是
        `conf.d/we\\ird/_defaults.yaml` 被改寫成 `conf.d/we/ird`——scope 指向一個
        **不存在的目錄** ⇒ da-guard exit 2 ⇒ job 紅，而訊息指著一個從沒出現在
        PR diff 裡的路徑。輸入永遠來自 Linux 的 `git diff -z`，`/` 是唯一的分隔符，
        所以那個正規化沒有任何合法輸入。
        """
        path = "conf.d/we\\ird/_defaults.yaml"
        assert mod.conf_d_root(path) == "conf.d", mod.conf_d_root(path)
        targets, unmanaged = mod.resolve([path])
        assert targets == [("conf.d", "we\\ird")], targets
        assert unmanaged == []

    def test_a_backslash_does_not_invent_a_conf_d_ancestor(self):
        """另一個方向：正規化也會**憑空生出**一層 conf.d 祖先。

        真實目錄名 `we\\conf.d` 是一個元件、不是兩層，所以這個檔案不在任何
        conf.d 樹底下（正確答案是 unmanaged、由呼叫端出聲）。改寫過後它變成
        `we/conf.d/...`，於是被當成 target 送去驗一棵不存在的樹。
        """
        path = "we\\conf.d/x/_defaults.yaml"
        assert mod.conf_d_root(path) is None
        targets, unmanaged = mod.resolve([path])
        assert targets == []
        assert unmanaged == [path]

    @pytest.mark.parametrize("entries, expect_unmanaged", [
        # 分隔符是**終止符**，所以最後一個切片一定是 ""。只有它該被跳過。
        (["x/conf.d/_defaults.yaml", ""], []),
        # ⛔ 反向：全空白的項目不是空字串，不可以被靜默丟掉——它沒有 conf.d
        # 祖先，所以該落到 unmanaged 讓呼叫端出聲說「沒有為它驗任何東西」。
        ([" "], [" "]),
    ], ids=["trailing-empty-is-skipped", "whitespace-only-is-reported"])
    def test_only_the_genuinely_empty_entry_is_skipped(self, entries,
                                                       expect_unmanaged):
        _, unmanaged = mod.resolve(entries)
        assert unmanaged == expect_unmanaged


class TestLiveRepo:
    def test_discovery_is_not_vacuous(self):
        found = _discover_defaults()
        roots = {mod.conf_d_root(f) for f in found}
        missing = _ANCHOR_ROOTS - roots
        assert not missing, (
            f"conf.d 樹 {sorted(missing)} 不見了——若是刻意移除請更新錨點，"
            "否則下面每一條斷言都會空虛通過"
        )

    def test_no_repo_defaults_file_is_silently_dropped(self):
        """⛔ 逐項對帳：每一個檔案要嘛落在某個 target 的根底下，要嘛被點名為
        unmanaged。**沒有第三種下場**——靜默消失正是 #1219 的形狀。

        ⚠️ 這一條**刻意不再斷言 `unmanaged == []`**。那個版本斷言的是 repo 的
        擺放政策（「所有 `_defaults.yaml` 都必須住在某棵 conf.d 樹裡」），不是
        guard 的正確性：`resolve()` 設計上就把樹外的檔案報成 unmanaged，那是它
        該做的事。於是任何一個新增的樹外 `_defaults.yaml`——文件範例、客戶樣板、
        測試 fixture——都會讓這條紅，而它**沒有豁免機制**，所以最省事的轉綠方式
        是在 `_discover_defaults()` 裡自己發明一份 skip list。那份清單會擴散、
        不需要理由、而且會連帶蓋掉真正該被看見的檔案。

        現在守的是可推導的那一半：`conf_d_root()` 與 `resolve()` 對每一個檔案的
        判斷必須一致。任一個檔案兩邊都沒有認領它，這裡就點名它。
        """
        found = _discover_defaults()
        targets, unmanaged = mod.resolve(found)
        roots = {root for root, _scope in targets}
        missing = []
        for path in found:
            root = mod.conf_d_root(path)
            claimed = path in unmanaged if root is None else root in roots
            if not claimed:
                missing.append((path, root))
        assert not missing, (
            f"這些 _defaults.yaml 既沒有被解析成 target、也沒有被回報為 "
            f"unmanaged，等於從 guard 的視野裡消失：{missing}"
        )

    def test_repo_spans_more_than_the_legacy_root(self):
        """#1219 的成因本身：guard 從前只驗一棵樹，而 repo 有很多棵。"""
        found = _discover_defaults()
        roots = {mod.conf_d_root(f) for f in found}
        outside = {r for r in roots if r != _LEGACY_ONLY_ROOT}
        assert len(outside) >= 2, (
            "repo 只剩一棵 conf.d 樹的話，本 guard 的多樹處理就沒有守護對象了"
        )

    def test_the_1219_regression_case(self):
        """PR #1216 的實際情境：只改 try-local 那一份。

        修好前 guard 驗的是 components/.../conf.d（該 PR 完全沒碰）並貼綠。
        """
        targets, unmanaged = mod.resolve(["try-local/seed/conf.d/_defaults.yaml"])
        assert unmanaged == []
        assert targets == [("try-local/seed/conf.d", ".")]
        assert targets[0][0] != _LEGACY_ONLY_ROOT


class TestWorkflowContract:
    """workflow 端的三個前提——任一被改回去，這裡就轉紅。"""

    @staticmethod
    def _wf() -> dict:
        return load_workflow(_WORKFLOW)

    @staticmethod
    def _steps() -> list[dict]:
        return TestWorkflowContract._wf()["jobs"]["guard"]["steps"]

    def test_checkout_fetches_full_history(self):
        """shallow clone 沒有 origin/<base>，diff 會 fatal（#1219 第 1 步）。"""
        checkout = [s for s in self._steps() if str(s.get("uses", "")).startswith("actions/checkout")]
        assert checkout, "找不到 checkout step——本斷言會空虛通過"
        for step in checkout:
            assert (step.get("with") or {}).get("fetch-depth") == 0, (
                "checkout 必須 fetch-depth: 0，否則 scope 步驟取不到 base ref"
            )

    @staticmethod
    def _code_lines(run: str) -> list[str]:
        """只留可執行行，且把 `\\` 續行接成一條。

        兩個都是實測踩出來的，不是預防性設計：

        1. 整段字串比對會咬到解釋用的**註解**——本檔第一版說明「原本是
           `|| true`」的那行讓斷言誤報。比對法比目標寬鬆 → 假陽性。
        2. 逐行比對又會漏掉**續行**——`git diff ... \\` 換行後才接重導向，
           把 `|| true` 加在續行上就完全逃過斷言。變異測試實測證明了這個洞：
           把 `|| true` 加回去，測試照樣全綠。比對法比目標窄 → 假陰性。

        兩者是同一個病的兩個方向，所以這裡先接續行、再濾註解。
        """
        joined = run.replace("\\\n", " ")
        out = []
        for raw in joined.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            out.append(line)
        return out

    def test_scope_step_does_not_swallow_diff_failure(self):
        """`|| true` 讓 base ref 取不到看起來像『沒有檔案改動』（#1219 第 2 步）。"""
        checked = 0
        for step in self._steps():
            run = step.get("run") or ""
            # 依**角色**選 step（呼叫 scope helper 的那一支），不依內文措辭：
            # 先前的述詞是 `"_defaults.yaml" in run`，而 #2192 把那支 step 的
            # 措辭改成「_ 開頭檔」之後它就可能命中不到，本斷言隨之空虛。
            if "git diff" not in run or "guard_defaults_scopes.py" not in run:
                continue
            checked += 1
            for line in self._code_lines(run):
                if "git diff" in line:
                    assert "|| true" not in line, (
                        f"git diff 不可用 `|| true` 吞掉失敗——那是本票的根因：{line}"
                    )
        assert checked == 1, (
            f"預期恰有 1 個呼叫 scope helper 的 step 跑 git diff，實際 {checked} 個"
            "——0 表示本斷言空虛通過"
        )

    def test_zero_defaults_is_not_an_error(self):
        """觸發面有 6 條 path，其中 5 條與 `_defaults.yaml` 無關。

        本 PR 自己就是實例：它只改 workflow 與 guard 周邊，`_defaults.yaml`
        變更數為 0。若把「解析不出 `_defaults.yaml`」當成硬錯誤，任何改
        da-guard 原始碼或這支 workflow 的 PR 都會被自己擋下。第一版正是這樣
        寫的（且註解還宣稱「this workflow only runs on that path filter」，
        那句是錯的）——留下這條斷言避免再犯。
        """
        wf = self._wf()
        paths = wf["on"]["pull_request"]["paths"]
        non_defaults = [p for p in paths if "_defaults.yaml" not in p]
        assert non_defaults, (
            "觸發面只剩 _defaults.yaml 的話本斷言就沒有守護對象了；"
            "若真的改成單一 path，請一併重新考慮零結果的處置"
        )
        for step in self._steps():
            run = step.get("run") or ""
            if "guard-targets.tsv" not in run and "TARGETS" not in run:
                continue
            for line in self._code_lines(run):
                if "::error::" in line and "_defaults.yaml" in line:
                    pytest.fail(
                        f"零個 _defaults.yaml 不可當硬錯誤——{len(non_defaults)} "
                        f"條觸發 path 與它無關：{line}"
                    )

    def test_scope_step_uses_the_resolver(self):
        """避免 inline bash 重新長出一份未受測的根推導邏輯。"""
        runs = "\n".join((s.get("run") or "") for s in self._steps())
        assert "guard_defaults_scopes.py" in runs, (
            "scope 解析必須走 scripts/ops/guard_defaults_scopes.py（有單元測試釘住）"
        )


def _gh_glob_regex(pattern: str) -> re.Pattern[str]:
    """GitHub Actions `paths:` filter glob 的最小子集 → regex。

    ⛔ 刻意**不用** `scripts/ops/paths_filter_glob.covers()`，是為了讓這裡的判定
    獨立於那支比對器：#3756 之前它對 `[Dd]` 這種字元類別回 False，拿它來判「會不會
    觸發」等於把每一條 `[Yy]` pattern 都判成不觸發；#3756 之後它認得字元類別，
    但本檔保留自己的 regex，兩份實作互為對照。

    語意（GitHub 文件 workflow syntax 的 filter pattern cheat sheet）：
    `*` 不跨 `/`；`**` 跨目錄；`**/` 可配**零層**目錄（`**/README.md` 配到根目錄的
    `README.md`）；`[...]` 字元類別照搬。其餘字元字面比對。

    ⛔ `?` 與 `+` **不支援、遇到就 raise**。在 GitHub 的語意裡它們是**量詞**
    （`?`＝前一個字元零或一次，`+`＝一次以上），不是 fnmatch 的「任一字元」；
    照 fnmatch 翻譯會讓 `*.ya?ml` 這類 pattern 被默默比錯，而錯的方向正好是
    「以為會觸發」。要用它們就先在這裡把量詞語意做對。
    """
    out = []
    i = 0
    while i < len(pattern):
        if pattern[i] in "?+":
            raise ValueError(
                f"GitHub paths 的 {pattern[i]!r} 是量詞，本比對器未實作："
                f"{pattern!r}")
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "[":
            end = pattern.index("]", i + 1)
            out.append(pattern[i:end + 1])
            i = end + 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _gh_paths_trigger(patterns: list[str], path: str) -> bool:
    """依序套用，`!` 開頭為排除；最後一個命中者決定（GitHub 的規則）。"""
    hit = False
    for pat in patterns:
        negate = pat.startswith("!")
        if _gh_glob_regex(pat[1:] if negate else pat).match(path):
            hit = not negate
    return hit


class TestGlobMatcherControls:
    """比對器本身先過對照組，否則下面「會觸發／不觸發」的斷言沒有意義。"""

    @pytest.mark.parametrize("pattern, path, expect", [
        ("**/_[Dd]*.yaml", "conf.d/_defaults.yaml", True),
        ("**/_[Dd]*.yaml", "conf.d/_Defaults.yaml", True),
        ("**/_[Dd]*.yaml", "conf.d/_xefaults.yaml", False),
        # `**/` 配零層：GitHub 文件的 `**/README.md` 配根目錄 `README.md`。
        ("**/README.md", "README.md", True),
        ("**/README.md", "a/b/README.md", True),
        # `*` 不跨 `/`。
        ("*.yaml", "conf.d/x.yaml", False),
        ("*.yaml", "x.yaml", True),
        ("**/_*.yaml", "conf.d/_arch/tenant.yaml", False),
        ("a/**", "a/b/c.go", True),
        ("a/**", "b/a/c.go", False),
    ])
    def test_matcher(self, pattern, path, expect):
        assert bool(_gh_glob_regex(pattern).match(path)) is expect

    @pytest.mark.parametrize("pattern", ["**/*.ya?ml", "**/_+.yaml"])
    def test_quantifiers_are_refused_not_mistranslated(self, pattern):
        """`?` / `+` 在 GitHub 是量詞；比對器必須明說不支援，不可默默當 fnmatch。"""
        with pytest.raises(ValueError):
            _gh_glob_regex(pattern)

    def test_negation_is_last_match_wins(self):
        pats = ["**/*.yaml", "!conf.d/skip.yaml"]
        assert _gh_paths_trigger(pats, "conf.d/keep.yaml")
        assert not _gh_paths_trigger(pats, "conf.d/skip.yaml")


# ⛔ 字面值，不從 workflow 推導（見模組 docstring 的 #1283）。
_PLATFORM_FILES = [
    "conf.d/_platform.yaml",
    "components/threshold-exporter/config/conf.d/_platform.yml",
    "_PLATFORM.YAML",
]
_CONTROL_FILES = ["conf.d/_defaults.yaml", "conf.d/_profiles.yaml"]
_NEG_FILES = ["conf.d/acme.yaml", "conf.d/_arch/acme.yaml"]


class TestTriggerCoversEveryRootPlatformFile:
    """#2192：da-guard 從**任何** root `_` 平台檔讀 `profiles:`
    （`PlatformProfilesOf`）與 `tenants:` overlay（`platform_overlay.go`），
    所以只改 `_platform.yaml` 的 PR 也必須觸發這支 workflow。

    `tests/ops/test_ci_path_filter_coverage.py` 的 invariant 4 只問「workflow
    執行的 `scripts/**` 有沒有列在 `on.pull_request.paths`」，不問資料檔。
    """

    @staticmethod
    def _paths() -> list[str]:
        paths = TestWorkflowContract._wf()["on"]["pull_request"]["paths"]
        assert paths, "workflow 沒有 paths: ——下面每條斷言都會空虛"
        return paths

    @pytest.mark.parametrize("path", _PLATFORM_FILES)
    def test_platform_file_triggers(self, path):
        assert _gh_paths_trigger(self._paths(), path), (
            f"只改 {path} 的 PR 不會觸發 Dangling Defaults Guard——"
            "da-guard 會讀它的 profiles: / tenants: overlay（#2192）"
        )

    @pytest.mark.parametrize("path", _CONTROL_FILES)
    def test_control_defaults_and_profiles_still_trigger(self, path):
        assert _gh_paths_trigger(self._paths(), path)

    @pytest.mark.parametrize("path", _NEG_FILES)
    def test_tenant_file_does_not_trigger(self, path):
        """反向對照：放寬不可退化成「任何 YAML 都觸發」。"""
        assert not _gh_paths_trigger(self._paths(), path)


def _scope_pathspecs() -> list[str]:
    """從 workflow 取出 scope step 餵給 `git diff` 的 pathspec（`--` 之後、`>` 之前）。

    #3644 起 scope step 有兩條 `git diff --name-only`：變更清單，與
    `--diff-filter=D` 的刪除清單（給 helper 的 `--deleted`）。⛔ 兩條的 pathspec
    必須一字不差——刪除清單較窄時，整棵刪除的樹會少列一個檔而退回 target（紅），
    較寬時則多出 helper 不會用到的路徑；兩種都是兩份清單各自漂移的開始。"""
    listing, deleted = [], []
    for step in TestWorkflowContract._steps():
        run = step.get("run") or ""
        if "guard_defaults_scopes.py" not in run:
            continue
        for line in TestWorkflowContract._code_lines(run):
            if line.startswith("git diff") and "--name-only" in line:
                argv = shlex.split(line)
                tail = argv[argv.index("--") + 1:]
                spec = tail[:tail.index(">")] if ">" in tail else tail
                (deleted if "--diff-filter=D" in argv else listing).append(spec)
    assert len(listing) == 1, (
        f"預期 scope step 恰有 1 條（不帶 --diff-filter 的）`git diff --name-only`，"
        f"實際 {len(listing)} 條——0 表示下面的斷言空虛通過")
    assert len(deleted) == 1, (
        f"預期 scope step 恰有 1 條 `git diff --name-only --diff-filter=D`（#3644 的刪除清單），"
        f"實際 {len(deleted)} 條")
    assert deleted[0] == listing[0], (
        f"刪除清單的 pathspec {deleted[0]} 與變更清單 {listing[0]} 不一致")
    assert listing[0], "pathspec 為空：git diff 會列出所有檔案，本斷言失去意義"
    return listing[0]


# A git hook that runs pytest exports these; git here must not follow them
# out of the repository it is pointed at (`git add -A` in a fixture would
# stage into the caller's index).
_GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                      "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_PREFIX")
_GIT_ENV = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_VARS}


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.quotePath=true", *args], cwd=cwd, check=True,
        capture_output=True, timeout=60, env=_GIT_ENV)
    return proc.stdout.decode("utf-8", errors="surrogateescape")


_REPO_ROOT = Path(__file__).resolve().parents[2]


def _topic_paths() -> list[str]:
    """The `paths` entries that name the topic set — the `_*` files at any
    depth. The rest of the list is the tool's own code, generated from what
    the job reads (#3756, owner ruling 2026-11-28; see
    TestTheSubjectIsDeclaredAndTheCodeMeasured)."""
    paths = TestWorkflowContract._wf()["on"]["pull_request"]["paths"]
    topic = [p for p in paths if p.startswith("**/_")]
    assert topic, "no `**/_…` entry in paths: the comparison below would be empty"
    return topic


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
class TestTopicSetOverTheWholeTree:
    """#3756: the trigger's topic entries and the scope step's pathspec are
    one set written twice. The sampled cases above pin the casings no tracked
    file has; this compares the two over EVERY file the repository tracks, so
    a pathspec or an entry that drifts on any real file is red."""

    def test_the_pathspec_lists_exactly_what_the_topic_entries_trigger(self):
        tracked = [f for f in _git(_REPO_ROOT, "ls-files", "-z").split("\0") if f]
        listed = {f for f in _git(_REPO_ROOT, "ls-files", "-z", "--",
                                  *_scope_pathspecs()).split("\0") if f}
        assert listed, "the pathspec lists no tracked file: nothing was compared"
        topic = _topic_paths()
        paths = TestWorkflowContract._wf()["on"]["pull_request"]["paths"]
        triggered = {f for f in tracked if _gh_paths_trigger(topic, f)}
        assert listed - triggered == set(), (
            "listed by the scope step but not triggered by the topic entries")
        assert triggered - listed == set(), (
            "triggered by the topic entries but not listed by the scope step")
        # Every listed file starts the workflow through the WHOLE list too (a
        # later negation in `paths` could take one back).
        assert {f for f in listed if not _gh_paths_trigger(paths, f)} == set()


class TestTheSubjectIsDeclaredAndTheCodeMeasured:
    """#3756, owner ruling 2026-11-28: the workflow is traced. Its subject is
    declared — the hand-written `paths` entries (the topic set above) and the
    `data=` globs (the conf.d trees the job reads but is not started by) —
    and everything else in `paths` is generated from a measurement. Both
    declarations are pinned here to what the scope helper does, so neither
    can grow tool code or lose a tree."""

    @staticmethod
    def _traced():
        import workflow_path_filter as wpf  # noqa: PLC0415  (scripts/ops, on sys.path)
        return wpf, wpf.Traced(_REPO_ROOT, _WORKFLOW, wpf.tracked_files(_REPO_ROOT))

    def test_the_hand_written_entries_are_exactly_the_topic_entries(self):
        _wpf, traced = self._traced()
        assert traced.manual == _topic_paths(), (
            "a hand-written `paths` entry that is not the topic set: tool code "
            "belongs in the generated region (re-record the trace instead)")

    def test_data_is_every_tree_the_scope_step_can_validate_and_nothing_else(self):
        wpf, traced = self._traced()
        tracked = [f for f in _git(_REPO_ROOT, "ls-files", "-z").split("\0") if f]
        module = "components/threshold-exporter/app/"
        validated = {f for f in tracked if mod.conf_d_root(f) is not None
                     and mod.excluded_reason(f) is None and not f.startswith(module)}
        assert validated, "no tracked file in a conf.d tree: nothing was compared"
        missing = sorted(f for f in validated if not wpf.in_data(traced.data, f))
        assert missing == [], (
            "files of a tree da-guard validates that `data=` does not declare — "
            f"a run over that tree fails its read assertion: {missing[:5]}")
        beyond = sorted(f for f in tracked if wpf.in_data(traced.data, f)
                        and mod.conf_d_root(f) is None)
        assert beyond == [], f"`data=` declares files outside every conf.d tree: {beyond[:5]}"
        # The tree inside the Go module is compiled in (`//go:embed`): code.
        assert not wpf.in_data(
            traced.data, f"{module}cmd/da-guard/selfcheck/conf.d/team/t1.yaml")


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
class TestScopeListingPlacesPlatformFiles:
    """#2192：只改 `_platform.yaml` 時，targets 必須指到它所在的樹。

    舊 pathspec 只列 `_defaults`，於是清單為空、走 zero-target 分支、只驗
    自動偵測到的 `CONF_D`——改的若是 try-local 那棵，就驗到錯的樹。這裡用
    **workflow 裡那一行實際的 pathspec** 在真 git repo 上跑 `git diff -z`，
    再交給 `guard_defaults_scopes.resolve()`，量的是兩者接起來的結果。
    """

    @staticmethod
    def _listing(tmp_path: Path, changed: str) -> list[str]:
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init", "-q", ".")
        _git(repo, "config", "user.email", "t@example.invalid")
        _git(repo, "config", "user.name", "t")
        (repo / "README.md").write_text("base\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "base")
        base = _git(repo, "rev-parse", "HEAD").strip()
        target = repo / changed
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("profiles: {}\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "pr")
        out = _git(repo, "diff", "-z", "--name-only", f"{base}...HEAD", "--",
                   *_scope_pathspecs())
        return [p for p in out.split("\0") if p]

    @pytest.mark.parametrize("changed, root", [
        ("try-local/seed/conf.d/_platform.yaml", "try-local/seed/conf.d"),
        ("components/threshold-exporter/config/conf.d/_platform.yml",
         "components/threshold-exporter/config/conf.d"),
        ("conf.d/_PLATFORM.YAML", "conf.d"),
        ("try-local/seed/conf.d/_profiles.yaml", "try-local/seed/conf.d"),
        ("try-local/seed/conf.d/_defaults.yaml", "try-local/seed/conf.d"),
    ])
    def test_platform_file_resolves_to_its_own_tree(self, tmp_path, changed,
                                                    root):
        listing = self._listing(tmp_path, changed)
        assert listing == [changed], (
            f"scope step 的 git diff 沒列出 {changed}（實得 {listing}）——"
            "清單為空會走 zero-target，驗的是自動偵測的樹而不是這棵")
        targets, unmanaged = mod.resolve(listing)
        assert targets == [(root, ".")]
        assert unmanaged == []

    @pytest.mark.parametrize("changed", _NEG_FILES)
    def test_tenant_file_is_not_listed(self, tmp_path, changed):
        """反向對照：pathspec 沒有退化成「全列」，也沒有讓 `*` 跨 `/`。"""
        assert self._listing(tmp_path, changed) == []

    @pytest.mark.parametrize("changed", _PLATFORM_FILES + _CONTROL_FILES
                             + _NEG_FILES)
    def test_listing_agrees_with_the_trigger(self, tmp_path, changed):
        """觸發面與 scope 清單是同一個集合的兩種寫法，必須一致。

        觸發了卻列不出來 = 驗錯樹；列得出來卻不觸發 = 根本不跑。
        """
        paths = TestWorkflowContract._wf()["on"]["pull_request"]["paths"]
        listed = bool(self._listing(tmp_path, changed))
        assert listed is _gh_paths_trigger(paths, changed)


class TestNonAsciiPathsAreNotSilentlyMisplaced:
    """git 預設會編碼非 ASCII 路徑，而本腳本無法安全解碼它。

    ⛔ 這一類**兩個方向都壞、其中一個是靜默的**（皆為實測，#1419 第七輪）：
    conf.d 根在上層時解析成一個不存在的目錄（da-guard exit 2 → 紅，訊息指著
    da-guard）；根在下層時被歸成 `unmanaged` → WORST 維持 0 → **job 綠**，
    而留言斷言「此檔不在任何 conf.d 樹底下」——它就在底下。

    因此正解是**拒絕評分**而不是加一個反跳脫器：判準是「git 只有在編碼過時
    才會產生開頭的 `"`」，對兩個方向都封閉，不需要列舉跳脫序列的形狀。
    """

    _QUOTED_ABOVE_ROOT = '"\\347\\222\\260\\345\\242\\203-prod/conf.d/_defaults.yaml"'
    _QUOTED_BELOW_ROOT = '"conf.d/\\347\\247\\237\\346\\210\\266-a/_defaults.yaml"'

    @pytest.mark.parametrize("line", [_QUOTED_ABOVE_ROOT, _QUOTED_BELOW_ROOT])
    def test_c_quoted_input_is_refused_not_scored(self, line, capsys,
                                                  monkeypatch):
        """⛔ Newline 模式才拒絕——這一半的封閉性是實測過的。

        git 對「本來就以引號開頭的檔名」會再包一層引號，所以 newline 模式下
        每一個 `"` 開頭的行都是編碼過的輸出，拒絕是唯一安全的答案。
        （NUL 模式相反，見下一支測試。）
        """
        monkeypatch.setattr("sys.stdin", _Stdin(line + "\n"))
        rc = mod.main(["-"])
        captured = capsys.readouterr()
        # ⛔ 字面值，不是 `mod.EXIT_QUOTED_INPUT`。從產物抄期望值只證明它等於
        # 自己：把那個常數改成 0 之後「拒絕評分」變成印一段 stderr 然後回 0，
        # 呼叫端在 `bash -e` 下看不到失敗、TSV 是空檔、workflow 落到 whole-tree
        # 分支——綠燈，而那個檔從頭到尾沒被評分。整份測試仍全綠。
        assert rc == 2, (
            f"C-quoted input was scored instead of refused (rc={rc}); "
            f"stdout={captured.out!r}")
        assert mod.EXIT_QUOTED_INPUT == 2, (
            "the caller-visible contract is a non-zero exit; changing the "
            "constant is a behaviour change, not a rename")
        assert not captured.out, (
            f"a refused run still emitted rows: {captured.out!r} — the caller "
            f"writes stdout to guard-targets.tsv, so a partial answer here is "
            f"worse than none")
        assert "-z" in captured.err and "--null" in captured.err, (
            f"the refusal must name the fix on the producer side: {captured.err!r}")

    def test_the_refusal_message_does_not_advise_dropping_the_paths(self, capsys,
                                                                    monkeypatch):
        """守衛的錯誤訊息也是一條繳械路徑。

        「照做之後系統會變好還是變壞」——教人剝掉引號或略過這些列，就是把這個
        缺陷原樣留下並且從此不再出聲。
        """
        monkeypatch.setattr("sys.stdin", _Stdin(self._QUOTED_ABOVE_ROOT + "\n"))
        mod.main(["-"])
        err = capsys.readouterr().err
        assert "Do NOT drop" in err and "do NOT strip" in err, err

    def test_null_separated_input_is_read_verbatim(self, capsys, monkeypatch):
        """`-z` 之後路徑是原始位元組，非 ASCII 必須原封不動落到 target。"""
        payload = "conf.d/租戶-a/_defaults.yaml\0conf.d/租戶-b/_defaults.yaml\0"
        monkeypatch.setattr("sys.stdin", _Stdin(payload))
        rc = mod.main(["--null", "-"])
        out = capsys.readouterr().out
        assert rc == 0, out
        # 兩個目錄同根 → scope 收窄到根（既有規則），且完全沒有 unmanaged。
        assert "unmanaged" not in out, (
            f"a real conf.d tree was reported as outside every tree: {out!r}")
        assert out.splitlines() == ["target\tconf.d\t."], out

    def test_ascii_input_still_works_without_the_flag(self, capsys, monkeypatch):
        """反向樣本：拒絕規則不可以朝『見人就咬』漂移。"""
        monkeypatch.setattr("sys.stdin", _Stdin("conf.d/a/_defaults.yaml\n"))
        rc = mod.main(["-"])
        out = capsys.readouterr().out
        assert rc == 0, out
        assert out.splitlines() == ["target\tconf.d\ta"], out

    def test_a_leading_quote_is_a_legal_name_under_null_mode(self, capsys,
                                                             monkeypatch):
        """⛔ 反向樣本：`-z` 之下開頭的 `"` 是檔名本身，不是編碼。

        實測（`git mktree -z` 建出名為 `"quoted-dir` 的目錄）：
          git diff --name-only     -> "\\"quoted-dir/conf.d/_defaults.yaml"
          git diff -z --name-only  -> "quoted-dir/conf.d/_defaults.yaml\\0
        先前把拒絕擴到 NUL 模式，就是對這個合法名字硬失敗（`set -euo pipefail`
        之下整個 step 死掉），而訊息叫操作者「改用 -z + --null」——那正是他
        已經在做的事。一個走不通的補救配一個誤紅。
        """
        monkeypatch.setattr(
            "sys.stdin", _Stdin('"quoted-dir/conf.d/_defaults.yaml\0'))
        rc = mod.main(["--null", "-"])
        out = capsys.readouterr()
        assert rc == 0, f"a legal directory name was refused: {out.err!r}"
        assert out.out.splitlines() == [
            'target\t"quoted-dir/conf.d\t.'], out.out

    @pytest.mark.parametrize("bad", ["conf.d/we\tird/_defaults.yaml",
                                     "conf.d/we\nird/_defaults.yaml"])
    def test_a_path_carrying_the_output_delimiters_is_refused(self, bad, capsys,
                                                              monkeypatch):
        """⛔ 控制字元不可能出現在欄位裡，而理由有兩層。

        實測：路徑內含 TAB 時輸出 `unmanaged\\twe\\tird/…`，呼叫端的
        `IFS=$'\\t' read -r kind a b` 把欄位整個位移，列形狀檢查照過（兩欄都
        非空），最後 sticky 留言寫 `### \\`we\\` — NOT CHECKED`——**綠燈，而且
        指著一個不存在的檔案**。這一層封閉在**輸出格式**上。

        ⚠️ 但 `\\r` 過得了那一層而仍然是缺陷：`read` 把它留在欄位裡、da-guard
        拿到一個不存在的目錄 ⇒ 紅燈，**而那則 `::error::` 被終端機重畫**，操作
        者讀到的是另一個路徑。所以判準取兩個來源的聯集（格式的分隔符＋ASCII
        C0），不是「TAB 與 newline」這兩個字。
        """
        monkeypatch.setattr("sys.stdin", _Stdin(bad + "\0"))
        rc = mod.main(["--null", "-"])
        out = capsys.readouterr()
        assert rc == mod.EXIT_UNREPRESENTABLE_PATH == 1, f"an unrepresentable path was emitted: {out.out!r}"
        assert not out.out, out.out
        assert "control character" in out.err, out.err
        # ⛔ 訊息要指名是哪一個字元。第一版只說「TAB or newline」，而現在被拒的
        # 集合更大——一則說不出兇手的拒絕，操作者無從照做（訊息教人 rename）。
        assert repr(next(c for c in bad if c in mod.UNREPRESENTABLE)) in out.err, \
            out.err

    @pytest.mark.parametrize("sep", ['\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e'],
                             ids=["cr", "vtab", "ff", "fs", "gs", "rs"])
    def test_a_c0_separator_is_refused_rather_than_splitting_the_path(
            self, sep, capsys, monkeypatch):
        """⛔ 切分器只准斷在真正的換行上 —— 而這條先前零覆蓋。

        `splitlines()` 在**十一**個字元上斷行。實測：把它放回去，
        `conf.d/we<SEP>ird/_defaults.yaml` 會被腰斬成兩列——一列 target 把驗證
        範圍擴到整棵根，一列 unmanaged 指著一個**不存在的檔案**——而 rc=0 全綠。
        下面那道拒絕看的是切完之後的碎片，所以它完全不會醒：切分器在它上游。
        """
        monkeypatch.setattr(
            "sys.stdin", _Stdin("conf.d/we" + sep + "ird/_defaults.yaml\n"))
        rc = mod.main(["-"])
        out = capsys.readouterr()
        assert rc == mod.EXIT_UNREPRESENTABLE_PATH == 1, (
            f"{sep!r} split the path instead of being refused: {out.out!r}")
        assert not out.out, out.out

    @pytest.mark.parametrize("sep", ['\x85', '\u2028', '\u2029'],
                             ids=["nel", "ls", "ps"])
    def test_a_non_c0_line_separator_survives_whole(self, sep, capsys,
                                                    monkeypatch):
        """⛔ 同一條規則的另一半，而且這一半才抓得住剩下的三種切法。

        `splitlines()` 的十一個字元裡有三個**不在** C0（NEL 是 C1，LS/PS 是
        Unicode），所以拒絕集合對它們沉默——換回 `splitlines()` 之後它們照樣把
        路徑腰斬，而上面那六格全部照過。這裡要的不是「被拒絕」而是「**原封不動
        穿過**」：它們在 TSV 裡可表示（消費端的 `read` 只斷換行），所以正確行為
        是逐字保留。
        """
        path = "conf.d/we" + sep + "ird/_defaults.yaml"
        monkeypatch.setattr("sys.stdin", _Stdin(path + "\n"))
        rc = mod.main(["-"])
        out = capsys.readouterr()
        assert rc == 0, out.err
        expected = "target\tconf.d\twe" + sep + "ird\n"
        assert out.out == expected, (
            f"{sep!r} split the path: {out.out!r}")
    def test_a_row_is_not_rewritten_by_the_output_filter(self):
        """#4626：列交給 script 讀，輸出過濾不得改寫它——GitHub Actions 上
        `##[` 前插 U+200B、NEL 印成 `?`，scope 就指向不存在的目錄。"""
        env = {**os.environ, "GITHUB_ACTIONS": "true"}
        for scope in ("##[x", "t\x85n"):
            proc = subprocess.run(
                [sys.executable, str(_REPO / "scripts" / "ops" / "guard_defaults_scopes.py"),
                 "--null", "-"], input=f"conf.d/{scope}/_defaults.yaml\0".encode("utf-8"),
                capture_output=True, env=env, timeout=60, check=False)
            assert proc.returncode == 0, proc.stderr
            assert proc.stdout.decode("utf-8") == f"target\tconf.d\t{scope}\n"

    def test_the_newline_splitter_still_accepts_ordinary_lines(self, capsys,
                                                               monkeypatch):
        """反向樣本：真正的換行仍然是分隔符，兩筆就是兩筆。"""
        monkeypatch.setattr("sys.stdin", _Stdin(
            "a/conf.d/x/_defaults.yaml\nb/conf.d/y/_defaults.yaml\n"))
        rc = mod.main(["-"])
        out = capsys.readouterr()
        assert rc == 0, out.err
        assert out.out.splitlines() == ["target\ta/conf.d\tx",
                                        "target\tb/conf.d\ty"], out.out

    @pytest.mark.parametrize("suffix", ["\r", "\v", "\x85"],
                             ids=["cr", "vtab", "nel"])
    def test_both_modes_give_the_same_answer_for_the_same_bytes(
            self, suffix, capsys, monkeypatch):
        """⛔ 同一串位元組，兩個模式必須同一個答案。

        newline 模式先前在切分後做 `p[:-1] if p.endswith("\\r")`，也就是把一個
        已經被 UNREPRESENTABLE 判死的字元**在拒絕之前**剝掉。實測 `conf.d/db` 尾隨
        一個 CR：`--null` rc=3 拒絕，newline 模式 rc=0 且輸出 `target\\tconf.d\\tconf.d`
        ——同一個輸入、相反的結局，而剝除那半正是同檔 `resolve()` 判死的 `strip()`。

        ⚠️ 誠實揭露鑑別力：這三格裡真正動過的只有 `[cr]`（CR 剝除那個回歸）與
        `[vtab]`（切分器換回 `splitlines()`）；`[nel]` 在本輪四個相關變異裡**一次
        都沒開火**。它是冗餘而不是覆蓋——絕對值那一面由上面兩支（C0 必拒／非 C0
        必須原封穿過）釘住，這一支釘的只是「兩個模式必須給同一個答案」這個差分
        性質。留著是因為那個性質本身值得釘，但不要把它讀成三種輸入都被證明過。
        """
        payload = f"conf.d/db{suffix}"
        monkeypatch.setattr("sys.stdin", _Stdin(payload + "\n"))
        newline_rc = mod.main(["-"])
        capsys.readouterr()
        monkeypatch.setattr("sys.stdin", _Stdin(payload + "\0"))
        null_rc = mod.main(["--null", "-"])
        capsys.readouterr()
        assert newline_rc == null_rc, (
            f"{payload!r} was refused in one mode and scored in the other: "
            f"newline={newline_rc} null={null_rc}")

    def test_the_two_refusals_do_not_share_one_exit_code(self, capsys,
                                                          monkeypatch):
        """⛔ 兩個拒絕的補救動作相反，退出碼不可以同一個。

        `EXIT_QUOTED_INPUT` 說的是「生產端沒給 `-z`」（去改 producer），
        unrepresentable 說的是「這個檔名不能被表示」（去 rename）。先前兩者共用
        一個常數，於是一個名叫 QUOTED_INPUT 的碼被回給一個含 TAB 的路徑——
        斷言了一個從未成立的成因。
        ⚠️ 呼叫端目前**不**分辨兩者（`set -euo pipefail` 之下都是死），這條釘的
        是日誌與這支測試分得出來，不是行為差異。
        """
        assert mod.EXIT_QUOTED_INPUT != mod.EXIT_UNREPRESENTABLE_PATH
        monkeypatch.setattr("sys.stdin", _Stdin(self._QUOTED_ABOVE_ROOT + "\n"))
        quoted_rc = mod.main(["-"])
        capsys.readouterr()
        monkeypatch.setattr(
            "sys.stdin", _Stdin("conf.d/we\tird/_defaults.yaml\0"))
        tab_rc = mod.main(["--null", "-"])
        capsys.readouterr()
        assert quoted_rc != tab_rc, (
            "the C-quoted refusal and the unrepresentable-path refusal are "
            "indistinguishable from the outside")

    @pytest.mark.parametrize("path, refused", [
        # 必須被拒：格式層（兩個分隔符）
        ("conf.d/we\tird/_defaults.yaml", True),
        ("conf.d/we\nird/_defaults.yaml", True),
        # 必須被拒：訊息層（C0，先前整批放行）
        ("conf.d/we\rird/_defaults.yaml", True),
        ("conf.d/we\vird/_defaults.yaml", True),
        ("conf.d/we\x1eird/_defaults.yaml", True),
        ("conf.d/we\x7fird/_defaults.yaml", True),
        # ⛔ 反向樣本：規則不可朝「見人就咬」漂移。這些都是 Linux 上合法且
        # 完全可表示的名字，被擋掉的話最省事的轉綠方式是刪掉這道拒絕。
        ("conf.d/we ird/_defaults.yaml", False),
        ("conf.d/ leading/_defaults.yaml", False),
        ("conf.d/trailing /_defaults.yaml", False),
        ("conf.d/租戶-a/_defaults.yaml", False),
        ('conf.d/"quoted/_defaults.yaml', False),
    ], ids=["tab", "newline", "cr", "vtab", "rs", "del",
            "interior-space", "leading-space", "trailing-space",
            "non-ascii", "quote-under-null"])
    def test_the_refusal_set_is_two_sided(self, path, refused, capsys,
                                          monkeypatch):
        """正反兩組樣本。只釘「該拒的被拒」的話，全部拒絕也能通過那一半。"""
        monkeypatch.setattr("sys.stdin", _Stdin(path + "\0"))
        rc = mod.main(["--null", "-"])
        out = capsys.readouterr()
        if refused:
            assert rc == mod.EXIT_UNREPRESENTABLE_PATH == 1, f"{path!r} was emitted anyway: {out.out!r}"
            assert not out.out, out.out
        else:
            assert rc == 0, f"a legal path was refused: {out.err!r}"
            # 輸出的是 scope（父目錄），所以逐位元組比對的對象是父目錄——這正
            # 是「別把期望值從產物抄下來」的相反面：期望值由**輸入**推導。
            # scope 相對於 config-dir 輸出（#2588），所以去掉 `conf.d/` 前綴。
            scope = path.rsplit("/", 1)[0].removeprefix("conf.d/")
            assert out.out == f"target\tconf.d\t{scope}\n", (
                f"{scope!r} did not reach the output verbatim: {out.out!r}")

    def test_non_utf8_path_bytes_survive_verbatim(self, capsysbinary,
                                                  monkeypatch):
        """⛔ `-z` 只解掉 C-quoting，不解掉「位元組不是 UTF-8」。

        盲審實測：Big5 位元組在預設 reader 下被讀成 `??`，於是又落到一個不存在
        的目錄 ⇒ da-guard exit 2 ⇒ 紅燈怪罪 da-guard——正是 `-z` 宣稱已消除的那
        個結果。stdin 讀 bytes + surrogateescape、輸出同樣編回去，才是真的解掉。
        """
        raw = b"conf.d/\xb4\xfa-prod/_defaults.yaml\0"
        stdin = _Stdin("")
        stdin.buffer = _StdinBuffer(raw)
        monkeypatch.setattr("sys.stdin", stdin)
        rc = mod.main(["--null", "-"])
        out = capsysbinary.readouterr().out
        assert rc == 0, out
        # 逐位元組原封不動——不是 `??`，也不是任何 replacement 字元。
        assert out == b"target\tconf.d\t\xb4\xfa-prod\n", out
        assert b"?" not in out


class TestGoldenFixturesAreExcludedOutLoud:
    """#3341：`tests/golden/fixtures/**` 刻意寫壞（root `defaults:` 放 mapping、字串），
    釘住的只有每棵樹 `da-guard served-values` 的結束碼（not_served.json +
    golden_served_test.go），主檢查的結果刻意不判，所以 guard 不驗它——但要**點名**（`excluded` 列），不可靜默消失。前綴只在 helper 定義。"""

    _GOLDEN = "tests/golden/fixtures/reserved-null/conf.d/_defaults.yaml"

    def _run(self, payload: str, capsys, monkeypatch) -> tuple[int, list[str]]:
        monkeypatch.setattr("sys.stdin", _Stdin(payload))
        rc = mod.main(["--null", "-"])
        return rc, capsys.readouterr().out.splitlines()

    def test_a_golden_fixture_path_is_an_excluded_row(self, capsys, monkeypatch):
        rc, rows = self._run(self._GOLDEN + "\0", capsys, monkeypatch)
        assert rc == 0, rows
        assert rows == [f"excluded\t{self._GOLDEN}\t{mod.EXCLUDED_PREFIXES['tests/golden/fixtures/']}"], rows

    def test_a_real_tree_beside_it_is_still_targeted(self, capsys, monkeypatch):
        """混在一起時，真的樹照樣解析成 target；golden 那一份也不會把那棵樹的 scope 撐大。"""
        rc, rows = self._run(self._GOLDEN + "\0try-local/seed/conf.d/_defaults.yaml\0",
                             capsys, monkeypatch)
        assert rc == 0, rows
        assert rows == ["target\ttry-local/seed/conf.d\t.",
                        f"excluded\t{self._GOLDEN}\ttest fixture (main check not judged; served-values exit pinned by golden_served_test.go)"], rows

    def test_the_prefix_is_matched_verbatim(self):
        """看起來像的路徑不算：前綴只認字面。"""
        assert mod.excluded_reason("./tests/golden/fixtures/x/conf.d/_defaults.yaml") is None
        assert mod.excluded_reason("tests/golden/fixtures-old/conf.d/_defaults.yaml") is None

    def test_every_excluded_tree_in_the_repo_is_pinned_by_its_exit_code(self):
        """排除的理由是「另有東西釘住它」：每棵 golden fixture 樹都要被
        golden_served_test.go 掃到——它掃 tests/golden/fixtures/*/conf.d 全部。"""
        served_test = (_REPO / "components" / "threshold-exporter" / "app" / "cmd" / "da-guard"
                       / "golden_served_test.go").read_text(encoding="utf-8")
        assert "not_served.json" in served_test, "golden_served_test.go no longer reads not_served.json"
        assert '"fixtures", "*", "conf.d"' in served_test, (
            "golden_served_test.go no longer globs every tests/golden/fixtures/*/conf.d — "
            "the guard's exclusion would then leave a tree unpinned")
        trees = sorted(d.name for d in (_REPO / "tests" / "golden" / "fixtures").iterdir()
                       if (d / "conf.d").is_dir())
        assert trees, "no golden fixture tree found — this assertion is vacuous"

    @staticmethod
    def _run_step() -> str:
        steps = TestWorkflowContract._steps()
        runs = [s.get("run") or "" for s in steps if "RAN_TARGET" in (s.get("run") or "")]
        assert len(runs) == 1, "expected exactly one step that dispatches the TSV rows"
        return runs[0]

    def test_the_workflow_reports_excluded_rows_and_does_not_count_them_as_a_run(self):
        """`excluded` 列寫進 PR 留言（NOT CHECKED + 原因），不設 RAN_TARGET——所以
        只動 golden fixture 的 PR 會走整棵樹 smoke，而不是什麼都沒驗；也不設 WORST。"""
        run = self._run_step()
        branch = run.split("excluded)", 1)
        assert len(branch) == 2, "the dispatch has no `excluded)` branch"
        body = branch[1].split(";;", 1)[0]
        assert "NOT CHECKED" in body and "$b" in body and ">> \"$REPORT\"" in body, body
        assert "RAN_TARGET" not in body and "WORST" not in body, body
        assert 'run_one "${CONF_D}" "."' in run, "the no-target fallback smoke is gone"

    def test_the_prefix_lives_only_in_the_helper(self):
        """SSOT：workflow 的可執行行不自己比對 golden 前綴。"""
        for step in TestWorkflowContract._steps():
            for line in TestWorkflowContract._code_lines(step.get("run") or ""):
                assert "tests/golden/fixtures" not in line, line


class TestRemovedTreesAreNamedNotGuarded:
    """#3644：整棵 conf.d 樹被刪掉的 PR，不該對不存在的目錄跑 da-guard（exit 2 → 紅）。

    `removed` 要兩個條件**都**成立：該樹在變更清單裡的路徑全在 `--deleted` 裡，
    且根目錄在 checkout 裡不存在。每個案例各自釘住其中一半——拿掉任一半，
    就有一個案例轉紅。"""

    _GONE = "gone/conf.d/_defaults.yaml"

    @staticmethod
    def _run(tmp_path, monkeypatch, capsys, changed: list[str],
             deleted: list[str] | None) -> tuple[int, list[str]]:
        monkeypatch.chdir(tmp_path)
        argv = ["--null"]
        if deleted is not None:
            listing = tmp_path / "deleted.bin"
            listing.write_bytes("".join(p + "\0" for p in deleted).encode(
                "utf-8", errors="surrogateescape"))
            argv += ["--deleted", str(listing)]
        monkeypatch.setattr("sys.stdin", _Stdin("".join(p + "\0" for p in changed)))
        rc = mod.main([*argv, "-"])
        return rc, capsys.readouterr().out.splitlines()

    def test_a_whole_tree_deletion_is_a_removed_row(self, tmp_path, monkeypatch, capsys):
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._GONE], [self._GONE])
        assert rc == 0, rows
        assert rows == ["removed\tgone/conf.d"], rows

    def test_deleting_defaults_from_a_tree_that_remains_is_still_a_target(
            self, tmp_path, monkeypatch, capsys):
        """條件 2：樹還在（還有別的檔）＝ 還有東西可驗，必須照驗。"""
        (tmp_path / "gone" / "conf.d" / "db").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._GONE], [self._GONE])
        assert rc == 0, rows
        assert rows == ["target\tgone/conf.d\t."], rows

    def test_a_missing_directory_that_was_not_deleted_stays_a_red_target(
            self, tmp_path, monkeypatch, capsys):
        """條件 1：目錄不存在但不是刪除（例如路徑在途中被改寫過）→ 維持 target，
        讓 da-guard 的 exit 2 照樣轉紅。只看目錄的話這裡會被洗成綠燈。"""
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._GONE], [])
        assert rc == 0, rows
        assert rows == ["target\tgone/conf.d\t."], rows

    def test_one_surviving_change_under_the_tree_keeps_it_a_target(
            self, tmp_path, monkeypatch, capsys):
        """「全是刪除」是全稱：同一棵樹裡只要有一個不是刪除，就不是 removed。"""
        other = "gone/conf.d/_profiles.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._GONE, other],
                             [self._GONE])
        assert rc == 0, rows
        assert rows == ["target\tgone/conf.d\t."], rows

    def test_without_deletion_facts_nothing_is_removed(self, tmp_path, monkeypatch, capsys):
        """沒給 `--deleted` ＝ 舊行為：失敗方向是多驗而紅，不是少驗而綠。"""
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._GONE], None)
        assert rc == 0, rows
        assert rows == ["target\tgone/conf.d\t."], rows

    def test_a_removed_tree_does_not_hide_a_surviving_one(self, tmp_path, monkeypatch, capsys):
        (tmp_path / "kept" / "conf.d").mkdir(parents=True)
        kept = "kept/conf.d/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._GONE, kept], [self._GONE])
        assert rc == 0, rows
        assert rows == ["target\tkept/conf.d\t.", "removed\tgone/conf.d"], rows

    # ── #3694：巢狀樹只刪內層時，外層樹被改了，必須成為 target ──────────────
    _INNER = "a/conf.d/b/conf.d/_defaults.yaml"

    def test_removing_a_nested_tree_targets_the_surviving_outer_tree(
            self, tmp_path, monkeypatch, capsys):
        """內層的檔本來就算外層的（da-guard 走所有非隱藏子目錄），刪內層＝改外層。
        #3664 之後這裡只剩 removed 列、外層沒被點名也沒被驗——留言轉綠。"""
        (tmp_path / "a" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._INNER], [self._INNER])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d\t.", "removed\ta/conf.d/b/conf.d"], rows

    def test_the_outer_scope_is_the_deepest_surviving_directory(
            self, tmp_path, monkeypatch, capsys):
        """`a/conf.d/b` 還在 → scope 收窄到 `b`；不存在的目錄永遠不當 scope。"""
        (tmp_path / "a" / "conf.d" / "b").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._INNER], [self._INNER])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d\tb", "removed\ta/conf.d/b/conf.d"], rows

    def test_removing_both_trees_leaves_no_target(self, tmp_path, monkeypatch, capsys):
        """外層也整棵刪掉 → 兩棵都 removed，沒有東西可驗，也就沒有 target。"""
        outer = "a/conf.d/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [outer, self._INNER],
                             [outer, self._INNER])
        assert rc == 0, rows
        assert rows == ["removed\ta/conf.d", "removed\ta/conf.d/b/conf.d"], rows

    def test_a_gone_middle_tree_is_skipped_for_the_nearest_surviving_one(
            self, tmp_path, monkeypatch, capsys):
        """三層：中層與內層都不在了、最外層還在 → 最外層是 target（最近的**存在**祖先）。

        ⛔ 中層刻意**沒有**自己的變更檔（它被刪的只有非 `_` 開頭的檔，不在清單裡）。
        中層若也有一列被刪的 `_defaults.yaml`，它自己會成為 removed 根、自己往上找到
        最外層，於是「祖先必須存在」這一條拿掉也照樣綠（突變實測）。這裡唯一的 removed
        根是內層，它往上第一個 conf.d 是不存在的中層——不跳過就會對不存在的目錄出 target。"""
        (tmp_path / "x" / "conf.d").mkdir(parents=True)
        inner = "x/conf.d/a/conf.d/b/conf.d/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [inner], [inner])
        assert rc == 0, rows
        assert rows == ["target\tx/conf.d\t.",
                        "removed\tx/conf.d/a/conf.d/b/conf.d"], rows

    def test_two_removed_subtrees_widen_the_outer_scope_to_the_root(
            self, tmp_path, monkeypatch, capsys):
        """同一個外層底下兩個不同的仍存在目錄 → 照 resolve() 的規則放寬到根。"""
        for d in ("b", "c"):
            (tmp_path / "a" / "conf.d" / d).mkdir(parents=True)
        other = "a/conf.d/c/conf.d/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._INNER, other],
                             [self._INNER, other])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d\t.", "removed\ta/conf.d/b/conf.d",
                        "removed\ta/conf.d/c/conf.d"], rows

    def test_an_outer_edit_and_an_inner_removal_merge_into_one_target(
            self, tmp_path, monkeypatch, capsys):
        """外層自己也有變更檔（另一個目錄）→ 合併成同一列、放寬到根，不出兩列。"""
        (tmp_path / "a" / "conf.d" / "db").mkdir(parents=True)
        edited = "a/conf.d/db/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [edited, self._INNER],
                             [self._INNER])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d\t.", "removed\ta/conf.d/b/conf.d"], rows

    # ── #3694 後續：巢狀 conf.d 一律拒絕（判定看 HEAD 的 checkout）────────────
    def test_editing_a_nested_inner_tree_is_refused(self, tmp_path, monkeypatch, capsys):
        """兩層都還在：以哪一層當 --config-dir 決定有效設定，推不出來 ⇒ nested（紅）。
        先前只輸出內層 target，外層（walker 會走進內層）被改了卻沒被驗。"""
        (tmp_path / "a" / "conf.d" / "b" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._INNER], [])
        assert rc == 0, rows
        assert rows == ["nested\ta/conf.d/b/conf.d\ta/conf.d"], rows

    def test_editing_only_the_outer_tree_still_names_the_nesting(
            self, tmp_path, monkeypatch, capsys):
        """只改外層的檔：外層照驗，但它的有效設定含著內層 ⇒ 另出一列 nested。"""
        (tmp_path / "a" / "conf.d" / "b" / "conf.d").mkdir(parents=True)
        outer = "a/conf.d/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [outer], [])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d\t.",
                        "nested\ta/conf.d/b/conf.d\ta/conf.d"], rows

    def test_a_hidden_conf_d_below_a_root_is_not_nesting(
            self, tmp_path, monkeypatch, capsys):
        """walker 跳過 `.` 開頭的目錄，這裡同樣跳過——那裡的 conf.d 不會被載入。"""
        (tmp_path / "a" / "conf.d" / ".git" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys,
                             ["a/conf.d/_defaults.yaml"], [])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d\t."], rows

    def test_a_missing_inner_root_that_was_not_deleted_stays_its_own_red_target(
            self, tmp_path, monkeypatch, capsys):
        """內層不存在但不在刪除清單（路徑被改寫）⇒ 維持內層 target（da-guard exit 2）。
        ⛔ 不可改掛到碰巧存在的外層樹上：那會把紅燈洗成驗了另一棵樹的綠燈。"""
        (tmp_path / "a" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._INNER], [])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d/b/conf.d\t."], rows

    def test_nesting_is_refused_without_deletion_facts_too(
            self, tmp_path, monkeypatch, capsys):
        (tmp_path / "a" / "conf.d" / "b" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [self._INNER], None)
        assert rc == 0, rows
        assert rows == ["nested\ta/conf.d/b/conf.d\ta/conf.d"], rows

    def test_a_conf_d_the_walker_never_enters_is_not_nesting(
            self, tmp_path, monkeypatch, capsys):
        """walker 不進 `.` 開頭的目錄：改到隱藏目錄底下的 conf.d 時，它只是自己的根。
        同一佈局不論改哪個檔，判決都要一致（盲審：曾因改的檔不同而一邊 nested 一邊不是）。"""
        (tmp_path / "a" / "conf.d" / ".h" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys,
                             ["a/conf.d/.h/conf.d/_defaults.yaml"], [])
        assert rc == 0, rows
        assert rows == ["target\ta/conf.d/.h/conf.d\t."], rows

    def test_a_symlinked_conf_d_below_a_root_is_not_nesting(
            self, tmp_path, monkeypatch, capsys):
        """walker 不跟隨目錄 symlink（#1972），那裡的 conf.d 不屬於外層的有效設定。"""
        (tmp_path / "x" / "conf.d").mkdir(parents=True)
        (tmp_path / "b" / "conf.d").mkdir(parents=True)
        symlink_or_skip("../../x/conf.d", tmp_path / "b" / "conf.d" / "conf.d",
                        target_is_directory=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, ["b/conf.d/_defaults.yaml"], [])
        assert rc == 0, rows
        assert rows == ["target\tb/conf.d\t."], rows

    def test_a_nested_name_off_the_disk_is_refused_when_unrepresentable(
            self, tmp_path, monkeypatch, capsys):
        """nested 的名稱來自磁碟、沒經過輸入端的拒絕；TAB 會讓消費端錯欄 ⇒ 一樣拒絕。"""
        (tmp_path / "a" / "conf.d" / "we\tird" / "conf.d").mkdir(parents=True)
        rc, rows = self._run(tmp_path, monkeypatch, capsys, ["a/conf.d/_defaults.yaml"], [])
        assert rc == mod.EXIT_UNREPRESENTABLE_PATH, rows
        assert rows == [], rows

    def test_removing_a_hidden_inner_tree_does_not_target_the_outer_one(
            self, tmp_path, monkeypatch, capsys):
        """walker 不進 `.h`，那棵內層從來不屬於外層的有效設定 ⇒ 刪它不改外層，
        只點名 removed（CodeRabbit on #3722：先前會把外層列為 target）。"""
        (tmp_path / "a" / "conf.d").mkdir(parents=True)
        hidden = "a/conf.d/.h/conf.d/_defaults.yaml"
        rc, rows = self._run(tmp_path, monkeypatch, capsys, [hidden], [hidden])
        assert rc == 0, rows
        assert rows == ["removed\ta/conf.d/.h/conf.d"], rows

    def test_deleted_without_its_file_is_a_caller_error(self, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdin", _Stdin(self._GONE + "\0"))
        assert mod.main(["--null", "-", "--deleted"]) == 2
        assert "--deleted needs a file" in capsys.readouterr().err


class _Stdin:
    """⛔ Exposes `.buffer`, because the script reads BYTES.

    A text-only stub would have made the surrogateescape path — added so that
    non-UTF-8 path bytes survive instead of decoding to `??` and pointing at a
    directory that does not exist — untestable, and the stub raising
    AttributeError is the only reason that was noticed.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        self.buffer = _StdinBuffer(text.encode("utf-8", errors="surrogateescape"))

    def read(self) -> str:
        return self._text


class _StdinBuffer:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data


# ── #3579：客戶複製的是三支檔案 ─────────────────────────────────────────
# 這支經 _lib_exitcodes.run() 結束；客戶照 guard-defaults-impact.yml 的說明
# 把它與 _lib_exitcodes.py、_lib_compat.py 放進同一個 scripts/ops/。repo 內
# 則從 scripts/tools/ 找到後兩支（append 進 sys.path，同目錄的副本優先）。

_THREE = ("scripts/ops/guard_defaults_scopes.py", "scripts/tools/_lib_exitcodes.py",
          "scripts/tools/_lib_compat.py")


@pytest.mark.parametrize("copied", [_THREE, _THREE[:1]], ids=["all-three", "helper-only"])
def test_a_customer_copy_needs_all_three_files(tmp_path, copied):
    ops = tmp_path / "scripts" / "ops"
    ops.mkdir(parents=True)
    for rel in copied:
        shutil.copy(_REPO / rel, ops / Path(rel).name)
    # The customer's environment, not ours: no PYTHONPATH that could reach
    # this repo's scripts/tools and stand in for the missing copies.
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run([sys.executable, "scripts/ops/guard_defaults_scopes.py", "--null", "-"],
                          input=b"a/_defaults.yaml\0", cwd=tmp_path, capture_output=True,
                          timeout=60, env=env)
    if len(copied) == 3:
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.startswith(b"unmanaged\ta/_defaults.yaml"), proc.stdout
    else:
        assert proc.returncode != 0
        assert b"_lib_exitcodes" in proc.stderr, proc.stderr


def test_the_workflow_note_names_all_three_files():
    note = _WORKFLOW.read_text(encoding="utf-8")
    for rel in _THREE:
        assert Path(rel).name in note, rel


def test_echo_shows_the_rows_filtered_and_leaves_the_document_alone():
    """#4626: `--echo` writes the same rows to stderr through the output
    filter (a person reads them in the CI log); stdout stays the document,
    byte for byte what it is without the flag (`##[` and NEL are TSV)."""
    path = "x##[error]forged\u0085/_defaults.yaml"
    env = {**os.environ, "GITHUB_ACTIONS": "true", "PYTHONIOENCODING": "utf-8"}
    runs = [subprocess.run([sys.executable, str(_REPO / "scripts" / "ops" / "guard_defaults_scopes.py"),
                            *flags, "--null", "-"],
                           input=(path + "\0").encode("utf-8"), capture_output=True,
                           env=env, timeout=60, check=False)
            for flags in ((), ("--echo",))]
    plain, echoed = runs
    assert plain.returncode == echoed.returncode == 0, (plain.stderr, echoed.stderr)
    assert echoed.stdout == plain.stdout == f"unmanaged\t{path}\n".encode("utf-8")
    assert plain.stderr == b""
    shown = echoed.stderr.decode("utf-8")
    assert shown == "unmanaged\tx##​[error]forged?/_defaults.yaml\n", shown
