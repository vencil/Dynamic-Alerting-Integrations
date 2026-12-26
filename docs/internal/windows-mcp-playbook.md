---
title: "Windows／Dev Container 操作手冊"
tags: [documentation]
audience: [all]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# Windows／Dev Container 操作手冊

給在 Windows 主機上操作本 repo 的人與 AI agent：指令沒有輸出、git 卡在鎖上、commit 訊息變亂碼、push 被守衛擋下時，來這裡查怎麼做。

平常所有事都在 Dev Container 裡做（`make dc-*`）。只有掛載層（FUSE）讓 git 卡死時，才改用 Windows 原生 git。

| 我要做什麼 | 看哪裡 |
|---|---|
| 在容器裡跑指令、拿到輸出 | [核心原則](#核心原則docker-exec-stdout-為空) |
| 跑超過 60 秒的指令 | [長時間操作](#長時間操作-60s) |
| 查 Prometheus／Alertmanager API | [Port-Forward 模式](#port-forward-模式) |
| Helm upgrade 報 field-manager conflict | [Helm Upgrade 防衝突](#helm-upgrade-防衝突) |
| git 卡住、出現 `.lock` | [Git 操作決策樹](#git-操作決策樹) |
| 從 Windows 側 commit／push | [修復層 C](#修復層-cwindows-逃生門) |
| push 被擋 | [修復層 E](#修復層-epre-push-守衛擋路時怎麼判) |
| 改 `scripts/ops/*.bat` | [MCP Shell Pitfalls](#mcp-shell-pitfalls) |
| 第一次在 Windows clone 本 repo | [Symlink 設定](#windows-clone-初次設定symlink) |
| 看到程式註解寫「陷阱 #NN」「LL #NN」 | [已知陷阱速查](#已知陷阱速查) |

相關：[Testing Playbook](testing-playbook.md)（K8s 與測試排錯）、[Benchmark Playbook](benchmark-playbook.md)、[GitHub Release Playbook](github-release-playbook.md)。

## 核心原則：docker exec stdout 為空

從 Windows 的 MCP／PowerShell shell 直接跑 `docker exec`，**輸出常常是空的**，但指令其實跑了。用包好的入口就不會遇到：

```bash
make dc-up                            # 容器停著就啟動
make dc-status                        # 容器狀態
make dc-test                          # Python 測試
make dc-go-test                       # Go 測試（MOD= / PKG= 縮小範圍，見 test-map.md）
make dc-run CMD="kubectl get pods -A" # 任意指令
```

Windows host 沒有 `make` 時，直接跑 `scripts\ops\dx-run.bat <cmd>`（Linux／Git Bash 用 `scripts/ops/dx-run.sh`）。它把輸出寫進檔案再印回來，並回傳原指令的 exit code。

一定要自己寫 `docker exec` 時，重導向必須放在**容器內**：

```bash
docker exec vibe-dev-container bash -c "\
  kubectl get pods -A > /workspaces/vibe-k8s-lab/_output.txt 2>&1"
# 再讀 _output.txt
```

- 用 `cmd`，不要用 PowerShell：PowerShell 會轉碼輸出、拆掉巢狀引號。
- 指令含巢狀引號、管線、JSON 或多個步驟時，寫成 `.sh`／`.py` 放在掛載的 workspace，再 `docker exec ... bash <腳本>`，用完刪掉。
- ⚠️ 容器只掛載**主 worktree**。在其他 worktree 改的檔，`make dc-*` 看不到（陷阱 #62）。
- K8s MCP 常 TLS timeout，也不支援管線；timeout 就直接改用上面的方式，不要重試。

### 長時間操作 (>60s)

MCP 的 shell 工具最多等 60 秒，調參數也沒用。改成背景執行、輸出寫檔：

```bash
# 1. 腳本開頭先重導向（-d 模式不回傳 stdout），結尾印 DONE
#!/bin/bash
exec > /workspaces/vibe-k8s-lab/_result.txt 2>&1
# ... 操作 ...
echo "DONE"

# 2. 背景啟動；-d 後面只接腳本路徑，不接 bash -c "..."
docker exec -d vibe-dev-container bash /workspaces/vibe-k8s-lab/scripts/_task.sh

# 3. 等待後讀 _result.txt，看到 DONE 才算跑完

# 4. 清掉暫存
docker exec vibe-dev-container rm -f /workspaces/vibe-k8s-lab/scripts/_task.sh /workspaces/vibe-k8s-lab/_result.txt
```

## Port-Forward 模式

Prometheus 與 Alertmanager 是叢集內部位址，要在容器裡開 port-forward 才連得到：

```bash
docker exec vibe-dev-container bash -c "\
  kubectl port-forward svc/prometheus 9090:9090 -n monitoring &>/dev/null & \
  sleep 2 && \
  curl -sg 'http://localhost:9090/api/v1/query?query=up' \
    > /workspaces/vibe-k8s-lab/_prom.txt 2>&1 && \
  kill %1 2>/dev/null"
```

Alertmanager 換成 `svc/alertmanager 9093:9093` 與 `http://localhost:9093/api/v2/status`。

- 端口被上次的殘留佔住：`pkill -f "port-forward.*prometheus"`、`fuser -k 9090/tcp`，或 `make session-cleanup`。
- Pod 重啟後 port-forward 會斷：等新 Pod Running → 關掉舊的 → 重開 → 等 2 秒。

## Helm Upgrade 防衝突

ConfigMap 被 `kubectl patch` 改過之後，`helm upgrade` 會報 field-manager conflict。先把欄位擁有權拿回給 Helm，再升級：

```bash
# 1. server-side apply 取回 ownership
kubectl apply --server-side --force-conflicts --field-manager=helm \
  -f <(helm template threshold-exporter helm/threshold-exporter/ -n monitoring)
# 2. 正常升級
helm upgrade threshold-exporter helm/threshold-exporter/ -n monitoring
```

⚠️ 步驟 1 會覆蓋先前手動 patch 的內容，要留的先記下來。原本的 release 有帶 values（`-f`／`--set`）時，兩步都要帶同一組。

## FUSE Phantom Lock 防治

Windows 檔案系統掛進容器時，中間有一層 FUSE。它會快取檔案狀態，於是偶爾出現「看得到、刪不掉」的 `.git/*.lock`，或 Windows 剛寫的檔案在容器裡還是舊內容。

### 預防

- VS Code 的 Git 背景操作會搶鎖。Claude Code 的本機 session 會自動關掉；其他情況手動切換：`python scripts/ops/vscode_git_toggle.py off`（`on` 打開、不帶參數查看）。
- Windows Defender 排除 `.git/`（系統管理員 PowerShell）：

  ```powershell
  Add-MpPreference -ExclusionPath "C:\Users\<USER>\vibe-k8s-lab\.git"
  ```

- 有很多未暫存的修改時，commit 前先自己 `git stash`，不要讓 pre-commit 自動 stash（陷阱 #43）。

### 卡住時不要做的事

| 不要 | 為什麼 | 改做 |
|---|---|---|
| 用 `GIT_INDEX_FILE=/tmp/xxx` 配 `git commit-tree` 繞過鎖 | 掛載側的 index 是舊的，push 出去的 commit 不含你的修改 | [修復層 C](#修復層-cwindows-逃生門) |
| 容器與 Windows 同時對同一個工作樹做 git 寫入 | 兩邊互搶 index lock | 一次只用一邊 |
| 會開編輯器的 git 指令（`rebase -i`、不帶訊息的 `commit`） | MCP shell 開不了編輯器，會一直等到逾時 | `commit -F <檔>`；rebase 見陷阱 #41 |

### Git 操作決策樹

```
make git-preflight          ← 列出鎖、修復壞掉的 .git/HEAD；不會刪鎖
├─ 沒有鎖 → 在 Dev Container 正常操作
└─ 有鎖 → 確認沒有 git 正在跑，再手動 rm -f 那個檔
   ├─ 刪掉了 → 正常操作
   └─ 刪不掉（Operation not permitted）→ 改走修復層 C
      └─ Windows 側也失敗 → 停下來回報，不要一直重試
每層最多試 2 次，總共不超過 5 分鐘。
```

其他錯誤訊息：

| 訊息／症狀 | 做法 |
|---|---|
| `fatal: index file corrupt` | `make recover-index`（從 HEAD 重建 index；已 `git add` 的內容要重新 add，工作樹的檔案不動） |
| `git rev-parse HEAD` fatal、`.git/HEAD` 尾端是 NUL | `bash scripts/ops/git_check_lock.sh --clean`（陷阱 #59） |
| pre-commit 中途被中斷，未暫存的修改不見了 | [從 patch 備份還原](#pre-commit-中斷後修改不見了) |
| commit 訊息被打回 | 照訊息改；規則見 [Commit 規範](commit-convention.md) |
| `preflight marker missing` | [修復層 E](#修復層-epre-push-守衛擋路時怎麼判) |

### pre-commit 中斷後修改不見了

不用重寫。pre-commit 執行前會把未暫存的修改備份成 patch：

```bash
ls -lt ~/.cache/pre-commit/patch* | head -3                       # 找最新的
git apply --check ~/.cache/pre-commit/patch1234567890-12345       # 先確認套得上
git apply ~/.cache/pre-commit/patch1234567890-12345               # 還原
```

雲端 session 的 `~/.cache` 會隨 session 消失，要在同一個 session 內救。

## 修復層 C：Windows 逃生門

容器側的 git 反覆卡死時，改由 Windows 原生 git 操作同一個工作樹。用現成的 wrapper，**不要自己寫 `_foo.bat`／`_foo.ps1`**——`check_ad_hoc_git_scripts` 會擋下 commit。

| 工具 | 用途 |
|---|---|
| `make win-commit MSG=_msg.txt FILES="a b"` | 一次做完：跑 hooks → add → commit → push |
| `scripts/ops/win_git_escape.bat` | git 操作：`status`／`add`／`commit-file`／`push`／`tag`／`branch`／`log`／`diff`／`preflight`／`pr-preflight`／`fix-hooks` |
| `scripts/ops/win_gh.bat` | GitHub CLI：`pr-checks`／`pr-view`／`pr-create`／`run-view`／`run-log`／`raw <任意 gh 參數>` |
| `scripts/ops/run_hooks_sandbox.sh <檔...>` | 在 Linux 側對指定檔案跑 pre-commit |
| `scripts/ops/win_async_exec.ps1` | 背景執行超過 60 秒的 Windows 指令 |
| `scripts/ops/win_read_fresh.ps1` | 複製一份 Windows 剛寫的檔，讓容器讀到新內容 |

`win_git_escape.bat` 沒有 `raw`。缺子命令就擴充 wrapper，不要另寫腳本。從 MCP 的 PowerShell 呼叫 `.bat` 要照固定寫法，見 [MCP Shell Pitfalls](#mcp-shell-pitfalls)。

### `make win-commit` 做了什麼

| 階段 | 動作 | 要知道的事 |
|---|---|---|
| `[1/3]` | 在 Linux 側對 `FILES` 跑 pre-commit | 失敗就停。`SKIP=<hook1,hook2>` 跳過個別 hook；`SKIP_HOOKS=1` 全跳過，只在執行環境本身壞掉時用 |
| `[2/3]` | Windows 側 add＋commit | 內部帶 `--no-verify`（陷阱 #36），所以 hooks 才移到 `[1/3]` 跑。commit 訊息另由 `commit_helper.py` 驗證，不過就不 commit |
| `[3/3]` | Windows 側 push | mkdocs 與 preflight marker 兩道守衛被關掉，只剩「擋直推 main」在判 |

- 只有 WSL 會真的執行 `[2/3]`、`[3/3]`；其他環境只印出三行指令讓你貼到 Windows cmd。Windows host 沒有 make，直接依序跑 `win_git_escape.bat` 的 `add`、`commit-file`、`push`。
- `MSG` 必填，是 UTF-8、無 BOM 的檔案（產生方式見陷阱 #61）。
- 省略 `FILES` 會同時跳過 hooks 與 add，等於 pre-commit 一個都沒跑。

### Escape Helpers

**指令超過 60 秒**：派到背景，馬上拿回 PID，再讀 log。

```powershell
.\scripts\ops\win_async_exec.ps1 -Command "gh pr checks 27" -LogFile _pr.log
# 輸出：ASYNC PID=12345 LOG=C:\...\_pr.log
```

`-Command` 會交給 `cmd.exe /c`。內容含引號加 `(` 或 `+` 時會被截斷（陷阱 #53）。

**容器讀到舊內容**：

```powershell
.\scripts\ops\win_read_fresh.ps1 -Path _pr.log -OutFile _pr.fresh.log
```

再從容器讀 `_pr.fresh.log`。

### 確認 push 真的成功

MCP 回報的「completed exit 0」不可信（陷阱 #33）。直接問遠端，比對 SHA：

```bash
git ls-remote origin refs/heads/<branch>
git rev-parse HEAD
```

### 沒有 SSH key 時

Windows 使用者常把 token 存在 Git Credential Manager。`~/.ssh/` 沒有 private key 時，push 前暫時切到 HTTPS，推完切回來：

```batch
git remote set-url origin https://github.com/<owner>/<repo>.git
git push origin <branch>
git remote set-url origin git@github.com:<owner>/<repo>.git
```

## 修復層 E：pre-push 守衛擋路時怎麼判

`git push` 前會依序跑三支守衛（`scripts/ops/prepush_dispatch.sh`）。它們不是 pre-commit hook，`pre-commit run <id>` 叫不到。看輸出前綴就知道是哪一支：

| 輸出前綴 | 擋什麼 | 怎麼做 | 略過旗標 |
|---|---|---|---|
| `[protect_main_push]` | 直推 main／master | 開 branch 與 PR | 沒有 |
| `[require_preflight_pass]` | 有開著的 PR，但這顆 commit 沒跑過 preflight | `make pr-preflight`；剛證實 hooks 綠可用 `make pr-preflight-quick` | `GIT_PREFLIGHT_BYPASS=1`（需 owner 核准） |
| `[pre-push-mkdocs]` | mkdocs strict 建站失敗 | 先判是不是這次造成的（見下） | `MKDOCS_STRICT_BYPASS=1` |

⛔ **不要用 `--no-verify`**：它把三道一起關掉，包括擋直推 main 那道。

**`[require_preflight_pass]`**
- marker 綁 commit SHA，每次 commit 後都要重跑，而且要站在要推的那顆 commit 上跑。
- 還沒開 PR 的分支會放行。但 `gh` 不在 PATH 或查詢失敗時，一律要求 marker。
- Windows host 沒有 make：`py scripts/tools/dx/pr_preflight.py --skip-hooks`（完整版在 Windows host 會撞 1800 秒逾時）。

**`[pre-push-mkdocs]`**
- 它建的是**被推的那顆 commit**，不是工作樹。「明明改好了還是紅」通常是還沒 commit。
- 本機重現：`make lint-docs-mkdocs`。
- 本機沒有 `mkdocs` 時只印 WARN、不擋，所以沒被擋不代表站台建得起來。

### 是不是這次 commits 造成的

在 HEAD 與 base 各跑一次同一組守衛，比較結果。**一定要餵 stdin**，沒餵就什麼都不判、直接回 0：

```bash
BR=$(git symbolic-ref --short HEAD)
BASE=$(git merge-base HEAD origin/main)

# stdin 格式：<local_ref> <local_sha> <remote_ref> <remote_sha>
bash scripts/ops/prepush_dispatch.sh origin "$(git remote get-url origin)" <<EOT
refs/heads/$BR $(git rev-parse HEAD) refs/heads/$BR $BASE
EOT
echo "rc=$?"          # 不要接管線，否則讀到的是最後一節的 rc

git worktree add /tmp/wt-$BASE "$BASE"      # 對照組：進這個目錄把上面那段再跑一次
git worktree remove /tmp/wt-$BASE
```

- HEAD 紅、base 綠：這次引入的，修掉。
- 兩邊都紅：原本就壞了。用 `MKDOCS_STRICT_BYPASS=1 git push` 過這一次，並另開一張票修它。

### `default_stages: [pre-commit]` 不能拿掉

`.pre-commit-config.yaml` 頂層的這一行讓一般 hook 不在 `git push` 時跑。拿掉它，掃全 repo 的 hook 會因為跟你無關的舊問題擋住每一次 push。發現它不見時，先還原設定。

### 只需要改 commit 訊息時

`reword_chain.py` 不開編輯器，保留檔案內容、作者與時間戳，並留備份 tag：

```bash
python3 scripts/tools/dx/reword_chain.py mapping.tsv --dry-run   # 先看計畫
python3 scripts/tools/dx/reword_chain.py mapping.tsv
```

mapping 要從最舊的 commit 一路列到分支頂端；不改的那幾顆第二欄填 `-`。只列要改的會被拒絕（exit 2），不會動到任何 ref。

## MCP Shell Pitfalls

擴充 `scripts/ops/win_*.bat` 之前先看這張表。從現有的 wrapper 複製開頭那幾行，再用 `cmd /c scripts\ops\<wrapper>.bat <子命令>` 實跑一次。

| 規則 | 違反時的症狀 | 誰在擋 |
|---|---|---|
| 只用 ASCII、CRLF 行尾、不帶 BOM | 後面幾行被當成指令：`'REM' is not recognized`（陷阱 #45） | `check_bat_ascii_purity.py`、`tests/dx/test_bat_label_integrity.py` |
| 「Program Files」底下的執行檔用短路徑（`C:\PROGRA~1\GITHUB~1\gh.exe`） | `不是內部或外部命令` | 人工 |
| 同時設 `PATH` 與 `PATHEXT` | `gh` 回 `unable to find git executable in PATH`（陷阱 #34） | 人工 |
| commit 訊息、PR 內文走檔案，不走 `-m "..."` | 每個字變成 `pathspec` 錯誤（陷阱 #46） | 人工 |

### 從 PowerShell 呼叫 `.bat`

直接 `& $bat` 或 `Start-Process -Wait` 會卡滿 60 秒，即使 `.bat` 一秒就跑完。可直接複製的範本在 `win_gh.bat` 與 `win_git_escape.bat` 的檔頭，有三件事不能省：

| 要素 | 省略會怎樣 |
|---|---|
| `CreateNoWindow = $true` | MCP 抓著子行程的 console 不放，等到逾時 |
| `cmd.exe /s /c "..."` 的 `/s` | 內層引號被剝掉，拿到空輸出 |
| `$p.WaitForExit(毫秒)` | 還沒跑完就去讀輸出檔，讀到空檔 |

`win_git_escape.bat` 只在它自己所在的工作樹執行，呼叫時還要設 `WorkingDirectory`。每次呼叫用不同的暫存檔名，固定檔名會被同時執行的呼叫互相覆寫。

## Windows Clone 初次設定：Symlink

`docs/` 裡有幾個 symlink（`git ls-files -s | grep ^120000` 可列出，都指向 repo 根目錄的 CHANGELOG 與 README）。Windows 預設不讓一般使用者建 symlink，clone 後它們會變成十幾 bytes、內容是路徑的文字檔，commit 回去就會弄壞網站與 CI。

一次性設定：

1. 開啟「開發人員模式」：設定 → 隱私權與安全性 → 開發人員專用。或用系統管理員執行：

   ```powershell
   reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock" `
     /t REG_DWORD /f /v AllowDevelopmentWithoutDevLicense /d 1
   ```

2. 在 clone 目錄重新 checkout。⚠️ 第三行會丟掉所有未 commit 的修改：

   ```bash
   git config core.symlinks true
   git rm --cached -r .
   git reset --hard HEAD
   ```

不能開開發人員模式時，不要把這幾個檔加進 commit。

**做全 repo 批次改寫（補換行、改編碼、取代字串）時，先排除 symlink**。多一個換行就會讓連結指向不存在的路徑：

```bash
git ls-files -s | awk -F'\t' '$1 !~ /^120000/ {print $2}'
```

新增 symlink 時，要同步擴充 `.pre-commit-config.yaml` 裡 `file-hygiene` 的 `exclude`，以及 `scripts/tools/lint/_version_patterns.py` 的 `DOCS_TREE_SYMLINK_ALIAS_PATHS`。寫會計數或配對文件的工具時，直接 import 後者，不要用 `Path.is_symlink()` 判斷（在 Windows checkout 上答案不同）。

## 已知陷阱速查

程式註解、錯誤訊息與其他文件用編號引用這張表，所以**編號固定、不重用**；缺號是已移除的。新陷阱接在最大的編號後面。

### 指令與輸出

| # | 症狀 | 做法 |
|---|---|---|
| 1 | `docker exec` 沒有輸出 | 見[核心原則](#核心原則docker-exec-stdout-為空) |
| 7 | kubectl 連不上 kind 叢集（kubeconfig 過期） | `kind export kubeconfig --name dynamic-alerting-cluster` |
| 12 | `--json` 輸出混進顏色碼，解析失敗 | `--json` 模式不要 source `scripts/_lib.sh` |
| 19 | Dev Container 是 `Exited (255)` | `make dc-up` |
| 21 | Go 測試報找不到 module | repo 根目錄沒有 go.work；用 `make dc-go-test`，或 `-w` 進到該 module 的目錄 |
| 33 | MCP 說指令跑完了，log 卻只有一半 | 子行程可能還在跑；用結果驗證，見[確認 push 真的成功](#確認-push-真的成功) |
| 47 | 工作樹有大量未暫存檔時，git 透過 PowerShell MCP 逾時 | 改用 `win_git_escape.bat`，或用 `win_async_exec.ps1` 派到背景 |
| 50 | `gh pr checks --json conclusion` 報錯 | 沒有這個欄位；用 `bucket`（`pass`／`fail`／`pending`／`skipping`） |
| 51 | Python 印 emoji 時 `UnicodeEncodeError` | 在 `main()` 呼叫 `_lib_compat.try_utf8_stdout()` |
| 62 | 在其他 worktree 改完，`make dc-*` 測到的是舊程式碼 | 容器只掛主 worktree。把該檔複製到主 worktree → 跑 → 在主 worktree `git checkout -- <path>` 還原。做之前先確認主 worktree 的那個檔沒有未 commit 的修改 |
| 65 | `C:\tmp\x` 寫的檔，Git Bash 用 `/tmp/x` 找不到，`grep` 回空而被當成通過 | Git Bash 的 `/tmp` 是另一個目錄；兩邊都寫 `C:/tmp/x` |

### 引號、編碼與 `.bat`

| # | 症狀 | 做法 |
|---|---|---|
| 34 | batch 裡找不到 `git.exe` | 繼承到的 `PATHEXT` 可能沒有 `.EXE`；開頭寫 `set "PATHEXT=.COM;.EXE;.BAT;.CMD"` |
| 35 | `此時候不應有 \NVIDIA` | `%PATH%` 裡 `Program Files (x86)` 的 `)` 提早結束 `( ... )` 區塊；不要用括號包 echo，分行寫 |
| 45 | `.bat` 含中文時，**後面幾行**變成 `'@echo' 不是內部或外部命令` | cmd 用系統字碼頁逐 byte 讀檔，`chcp 65001` 救不了。`.bat` 只放 ASCII，中文說明寫在 `.md` |
| 46 | `git commit -m` 含中文或 `—` 時，出現一串 `pathspec` 錯誤 | 訊息寫成檔案：`win_git_escape.bat commit-file <檔>`。不要用 cmd 的 `echo msg > file` 產生，它寫的是 cp950 |
| 48 | cmd 把 `--title "多個 字"` 拆成好幾個參數 | 用 `win_gh.bat pr-create`，內文用 `--body-file` |
| 53 | `win_async_exec.ps1` 派 `gh pr create`，標題在 `(` 或 `+` 處被截斷 | PR 其實已經建好，**不要重試**；先查 PR 再改標題。要避免就把指令寫進獨立的 `.ps1`，標題用單引號變數 |
| 55 | `.bat` 在 checkout 後變成 LF | `.gitattributes` 已強制 CRLF；仍發生就重新 checkout 該檔 |
| 61 | PowerShell 產生的 commit 訊息被拒，說有 BOM | `[IO.File]::WriteAllText($path, $msg, [Text.UTF8Encoding]::new($false))` |

### git 與 hooks

| # | 症狀 | 做法 |
|---|---|---|
| 27 | `.git/*.lock` 擋住 git | 見[決策樹](#git-操作決策樹) |
| 36 | Windows 側 commit 時，pre-commit hook 找不到 Python | `.git/hooks/pre-commit` 寫死了安裝當時的 Python 路徑（通常是容器裡的）。所以逃生門的 commit 一律 `--no-verify`，hooks 改在 Linux 側跑。只影響 commit，不影響 pre-push |
| 40 | 標題含 `—` 時，連結錨點對不上 | 用 `python3 scripts/tools/lint/check_doc_links.py --ci` 檢查；標題盡量不用 `—` |
| 41 | `rebase -i --autosquash` 開不了編輯器 | `git -c sequence.editor=true -c core.editor=true rebase -i --autosquash <base>` |
| 42 | `cannot run .git/hooks/pre-commit` | hook 檔變成 CRLF；`win_git_escape.bat fix-hooks` |
| 43 | pre-commit 自動 stash 時整個 git 卡死 | stash 撞上 FUSE 的鎖。事後照決策樹處理；事前先自己 `git stash` |
| 44 | `.git/index.lock` 列得出來，但刪不掉、也改不了名 | FUSE 的快取殘影，容器側無解；改走[修復層 C](#修復層-cwindows-逃生門) |
| 52 | 出現名稱像 `CUsers…` 的未追蹤檔 | 把 `C:\...` 路徑傳給了 Linux 的 Bash 工具。用 Windows 側 `Remove-Item -LiteralPath` 刪；跨側寫檔改用 Write 工具 |
| 54 | 想寫一次性的 `_commit.ps1`／`_pr.bat` | 用現有 wrapper；缺子命令就擴充 |
| 56 | stacked PR 的 base 被 squash 合併後，CI 完全不觸發 | 狀態變成 `DIRTY`，GitHub 不跑 `pull_request` workflow。`git rebase origin/main` 後 `git push --force-with-lease` |
| 57 | `head-blob-hygiene` 很久沒有輸出 | 先看它印到哪一步：停在 `Reading N HEAD blob(s)...` 是讀取卡住，停在 `...scanned I/N` 是某個檔卡住（`--verbose` 可看是哪個）。FUSE 掛載側的可能原因（原因 A）是鎖或暫存檔殘留：結束 pre-commit → `make git-lock` → Windows 側 `git fsck --no-reflog`。未暫存的修改可[從備份還原](#pre-commit-中斷後修改不見了) |
| 58 | `make git-preflight` 說 git 還在跑，其實沒有 | 確認沒有 git 行程後，手動 `rm -f .git/*.lock` |
| 59 | `.git/HEAD` 尾端被 NUL 填滿 | `make git-preflight` 會修。仍失敗時手動：`printf 'ref: refs/heads/<branch>\n' > .git/HEAD` |
| 60 | 產生器寫到一半被中斷，檔案只剩一半 | 產生器已改成原子寫入（`_lib_atomic_write.py`）；若印出 `WARN` 表示退回就地寫入，重跑一次。index 壞了用 `make recover-index` |
| 63 | commit hook 或 preflight 失敗，訊息說 `Python was not found`（exit 49） | Windows 的 `python3.exe` 是 Microsoft Store 的空殼。裝真正的 Python，或在「應用程式執行別名」關掉它；腳本裡用 `sys.executable`，不要寫死 `python3` |
| 64 | `gh api` 逾時或 403，`diag_pr_ci.py` 回 exit 3 | 這台機器連不到 `api.github.com`（代理或網路限制），換一台跑。exit 2 才是 `gh` 沒裝或沒登入 |
