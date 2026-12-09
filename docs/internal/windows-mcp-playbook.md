---
title: "Windows-MCP — Dev Container 操作手冊 (Playbook)"
tags: [documentation]
audience: [all]
version: v2.10.0
verified-at-version: v2.9.0
lang: zh
---
# Windows-MCP — Dev Container 操作手冊 (Playbook)

> AI Agent 透過 Windows-MCP Shell / Desktop Commander / Cowork VM 操作 Dev Container 的最佳實踐與已知陷阱。
> **相關文件：** [Testing Playbook](testing-playbook.md)（K8s/測試排錯）· [Benchmark Playbook](benchmark-playbook.md)（方法論、踩坑）· [GitHub Release Playbook](github-release-playbook.md)（push + release 流程）

### Quick Action Index

> AI agent 直接跳到需要的操作步驟，跳過敘事。

| 我要做什麼 | 跳到 |
|-----------|------|
| docker exec 拿輸出 | [§核心原則](#核心原則docker-exec-stdout-為空) |
| port-forward Prometheus/AM | [§Port-Forward 模式](#port-forward-模式) |
| Helm upgrade 衝突 | [§Helm Upgrade 防衝突](#helm-upgrade-防衝突) |
| GitHub API (PS) | [§PowerShell REST API](#powershell-rest-apigithub-等) |
| git 卡住 / FUSE lock | [§Git 操作決策樹](#git-操作決策樹) |
| Windows 逃生門 | [§修復層 C](#修復層-cwindows-原生-git-fallbackfuse-側卡死時的備援路徑) |
| 寫 `.bat` / `.ps1` wrapper | [§MCP Shell Pitfalls](#mcp-shell-pitfalls編寫-bat--ps1-wrapper-時必讀) |
| 環境職責快查 | [§三層環境職責矩陣](#三層環境職責矩陣) |
| 已知陷阱查表 | [§已知陷阱速查](#已知陷阱速查) |

## 環境概覽

| 元件 | 位置 | 備註 |
|------|------|------|
| kubectl / kind / go / helm | Dev Container (`vibe-dev-container`) 內 | Cowork VM 無法直接使用 |
| Python tests | Cowork VM 可直接跑 | `python3 -m pytest tests/ -v` |
| Go build/test | Dev Container 內 | `-w ../components/threshold-exporter/app` |
| 純 Python 工具 (routing-bench 等) | 兩者皆可 | 不依賴 K8s 的優先用 Cowork VM |
| Mounted workspace | `/workspaces/vibe-k8s-lab` (container 內) | 雙向可見 |

## 核心原則：docker exec stdout 為空

Windows MCP Shell 執行 `docker exec` 時，**stdout 被 PowerShell 吞掉**。這個陷阱已由 wrapper 自動化（v2.8.0 Plan B），**日常 session 不需記憶 redirect pattern**。

**主路徑（use this）**：

```bash
make dc-test                          # pytest in container
make dc-go-test                       # Go tests（全 CI module；MOD=/PKG= 縮小範圍，見 test-map.md）
make dc-run CMD="kubectl get pods -A" # arbitrary command
make dc-status                        # is container running?
make dc-up                            # start container if stopped
```

或直接呼叫 wrapper：`scripts/ops/dx-run.sh <cmd>`（Linux）／`scripts\ops\dx-run.bat <cmd>`（Windows）。wrapper 會 `bash -c "<cmd> > /workspaces/...<file> 2>&1"`、讀回 exit code、把 stdout tee 回 host — 一次解掉 stdout-swallow + `-d` 模式的 redirect 遺漏。

**只有自己寫 one-off `docker exec` 時才需要原始 pattern**：

```bash
# ✅ bash -c 內部重定向到 mounted workspace
docker exec vibe-dev-container bash -c "\
  kubectl get pods -A > /workspaces/vibe-k8s-lab/_output.txt 2>&1"
# → 再用 Read tool 讀 _output.txt

# ❌ 以下全部不可靠
docker exec vibe-dev-container kubectl get pods > output.txt   # PS 搶走重定向
docker exec vibe-dev-container kubectl get pods -A              # stdout 為空
```

## Shell 選擇：用 cmd 不用 PowerShell

PowerShell 對 docker exec 有額外的編碼/引號問題：

- PowerShell 會自動轉碼 UTF-8 輸出，產生亂碼
- 巢狀引號被 PowerShell 預處理後再傳給 docker，導致語法錯誤
- **Windows MCP Shell 指定 `shell: "cmd"` 可避免多數問題**

```bash
# ✅ 用 cmd shell
docker exec vibe-dev-container bash /workspaces/vibe-k8s-lab/scripts/_task.sh

# ❌ PowerShell 下巢狀引號被拆解
docker exec vibe-dev-container bash -c "echo '{\"key\": \"value\"}'"
```

### v2.7.0 LL：`cmd.exe /c batfile` 執行時 PATH 與 PATHEXT 要同時 set

Cowork session 從 PowerShell 呼叫 `cmd.exe /c batfile.bat` 時，子程序**繼承一個最精簡的 Windows PATH**（有時連 `where.exe` 都找不到），且 `PATHEXT` 環境變數會被稀釋。這對 `gh.exe` 特別致命 — `gh` 需要呼叫 `git.exe` 做本地操作，`git.exe` 透過 PATH 查找但 lookup 被 `PATHEXT` 的成員決定。

**症狀**：`gh pr checks 26` 回報 `unable to find git executable in PATH; please install Git for Windows before retrying`，但 Git for Windows 其實裝好。

**根因**：
- 只 `set PATH=...` 不夠：新 PATH 有指向 `git.exe`，但 `PATHEXT` 被子 shell 稀釋（預設可能只剩 `.COM;.EXE`），Windows command resolution 還是漏
- 用 PowerShell 的 `$env:PATH` 在 `Start-Process` 下不會被子 cmd.exe 繼承
- inline `cmd /c "set PATH=...;command"` 也有同樣問題（cmd 會把 set 和 command 當同一行解析）

**正確做法**：寫成 `.bat` 檔，**同時** set `PATH` 和 `PATHEXT`：

```bat
@echo off
set "PATHEXT=.COM;.EXE;.BAT;.CMD"
set "PATH=C:\Windows\System32;C:\Windows;C:\Program Files\Git\cmd;C:\Program Files\Git\bin"
cd /d C:\Users\vencs\vibe-k8s-lab
"C:\Program Files\GitHub CLI\gh.exe" pr checks 26 > output.log 2>&1
```

**驗收**：`gh.exe` 會透過增強的 PATH 找到 `git.exe`，`gh pr checks` / `gh pr view` / `gh pr merge` 全部可用。

**不要做**：
- `cmd /c "set PATH=...&& gh pr checks 26"` — set 不會真的寫入環境
- 只信任 PowerShell 端的 `$env:PATH` — cmd 子 shell 不繼承
- 跳過 `PATHEXT` — Windows 仍會判 `git.exe` 找不到

**相關**：v2.7.0 PR [#26](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/26) Day 9 Session 3（2026-04-18）final-gate loop 驗證此 LL。詳細 session 記錄見 v2.7.0-planning.md §8.13（internal planning doc，`.gitignore` 排除）。

## 黃金法則：複雜指令寫成獨立腳本

只要指令含引號嵌套、管道、JSON 處理、多步邏輯，一律：
1. 用 Write tool 寫 `.sh` 或 `.py` 腳本到 mounted workspace
2. `docker exec bash /workspaces/vibe-k8s-lab/scripts/_task.sh`
3. 結果從重定向檔案讀取
4. 完成後清理暫存腳本

這比嘗試修復 `bash -c "..."` 引號問題更快更可靠。

**Windows 側例外**：若腳本是給 Windows MCP / Desktop Commander 呼叫的 `.bat` / `.ps1`，**不要寫到 `/tmp/` 或 sandbox-only 路徑**，而是放進 `scripts/ops/`（受 `check_ad_hoc_git_scripts` hook 把關）。臨時的 `gh` 需求用 `win_gh.bat raw <args>`；`win_git_escape.bat` **沒有** `raw`，缺子命令就擴充它。詳見 [§MCP Shell Pitfalls](#mcp-shell-pitfalls編寫-bat--ps1-wrapper-時必讀)。

## MCP Shell Pitfalls（編寫 .bat / .ps1 wrapper 時必讀）

Windows MCP (Desktop Commander) 下 `.bat` / `.ps1` 會踩到 **4 個 encoding / parsing 雷**。**任何 session 擴充 `scripts/ops/win_*.bat` 前都必須照這份清單檢查**，否則新 subcommand 在 MCP session 看起來就是「隨機失敗」。

| 雷 | 症狀 | 對策 |
|----|------|------|
| 1. 含空格的路徑被 PowerShell 拆解 | `"C:\Program Files\GitHub CLI\gh.exe"` 變成 `'"C:\Program Files\...\gh.exe"'`，cmd 回 `不是內部或外部命令` | **一律用 8.3 short path**（`C:\PROGRA~1\GITHUB~1\gh.exe`、`C:\PROGRA~1\Git\cmd\git.exe`）+ 外層以 `shell: cmd.exe` 呼叫 `.bat` |
| 2. LF-only line endings → cmd 把 `REM` 當指令 | cmd.exe 報 `'REM' is not recognized`、`'echo' is not recognized` —— 逐行把每個 token 當 command 找 | `.bat` 檔**必須 CRLF**。Write tool 寫入後用 `Get-Content .\file.bat -Encoding Byte \| Select -First 4` 檢查是否有 `0D 0A`。若少了，用 Write tool 重寫（勿用 `sed -i`，見規則 #1） |
| 3. CJK 註解觸發 Desktop Commander encoding bug（**CI-gated ✅**） | `.bat` 內含中文會讓整個 batch parser 看到截斷指令（byte-level 根因見陷阱 #45） | `.bat` 內**全 ASCII + CRLF + no-BOM**（`REM`、English 註解、echo 字串）。CJK 解說只放在對應的 `.md` 旁註，不嵌進 code。**自動攔截**：pre-commit `bat-ascii-purity-check` (`scripts/tools/lint/check_bat_ascii_purity.py`) + pytest `tests/dx/test_bat_label_integrity.py::{test_bat_files_are_ascii_pure,test_bat_files_are_crlf,test_bat_files_have_no_utf8_bom}` |
| 4. cmd `-m "..."` 嵌 em-dash / 全形引號崩潰 | `git commit -m "feat: X — Y"` 每個 space 後的 word 變成 `pathspec` error（見陷阱 #46） | Commit message 一律走檔案（`commit-file` 子命令），`[IO.File]::WriteAllText($p, $m, [Text.UTF8Encoding]::new($false))` 寫無 BOM UTF-8 |

### Wrapper 起手式模板（複製即用）

```bat
@echo off
REM my_wrapper.bat -- <one line purpose>
REM Why this exists:
REM   <why not inline the command? which MCP pitfall does this wrapper avoid?>
REM Usage:
REM   my_wrapper.bat <subcommand> [args...]
REM
REM Rules (see docs/internal/windows-mcp-playbook.md#mcp-shell-pitfalls):
REM   * ASCII only (no CJK in comments or strings)
REM   * CRLF line endings
REM   * 8.3 short path for any exe under "Program Files"
REM   * Set both PATH and PATHEXT (cmd child shell strips them)

setlocal enabledelayedexpansion
set "PYTHONUTF8=1"
chcp 65001 >nul 2>&1
set "PATHEXT=.COM;.EXE;.BAT;.CMD"
set "PATH=C:\Program Files\Git\cmd;C:\Program Files\Git\bin;%PATH%"

REM --- dispatch: never write sibling _foo.bat; extend this wrapper ---
```

### 驗證步驟（新增 subcommand 後自測）

```powershell
# 1. Line ending check (must have 0D 0A)
Get-Content .\scripts\ops\my_wrapper.bat -Encoding Byte -TotalCount 200 | `
  Select-String -Pattern "13,10" -SimpleMatch -Quiet

# 2. ASCII check (fail if any byte >= 0x80)
$bytes = [IO.File]::ReadAllBytes(".\scripts\ops\my_wrapper.bat")
if ($bytes | Where-Object { $_ -ge 0x80 }) { Write-Error "Non-ASCII byte present" }

# 3. Functional smoke test via Desktop Commander
#    Call `cmd /c scripts\ops\my_wrapper.bat <subcmd>` from MCP; confirm no
#    "'REM' is not recognized" or encoding-mangled output.
```

`check_ad_hoc_git_scripts` hook 只把關「腳本放在對的目錄」；encoding / CRLF / BOM 在 PR #45 之後已由 `check_bat_ascii_purity.py` pre-commit hook + `test_bat_label_integrity.py` pytest 雙層攔截（scripts/ops/*.bat 限定，其他 .bat 不受管）。8.3 short path 與 em-dash 引號（雷 1、4）目前仍是人工紀律。違反這 4 條的 session 會一而再踩到同一個坑——這份清單是為了讓下一個 session「讀完 5 分鐘」就能避開 1 小時的 debug。

### MCP Caller Pattern（從 PowerShell 呼叫 `.bat` 的正確姿勢）

寫好了合規的 `.bat` 還有第二關：**怎麼從 MCP PowerShell session 把它叫起來**。PR #44 C5 close-loop 實測發現，「天真」的呼叫法（`& $bat pr-checks`、`Start-Process -Wait`）在 Windows-MCP 下會 **靜默 timeout**（60s RPC 上限），即使 `.bat` 自己 1 秒內就跑完。

根因：MCP 的 PowerShell 傳輸機制會 inherit 子 process 的 **console handle**。即使 `.bat` 早已 `exit /b 0`，只要 console handle 還在 MCP stdout pipe chain 上，RPC 就不會回 — 直到 60s timeout 才截斷。

**唯一穩定的呼叫模板**（三個非可選要素：`CreateNoWindow=$true` + `cmd.exe /s /c` + `WaitForExit(ms)`）：

```powershell
$bat  = "<tree>\scripts\ops\win_gh.bat"   # 操作的是 <tree> 這棵樹（腳本所在的樹），不是 cwd
$t    = Join-Path $env:TEMP ("vibe-gh-out-" + [guid]::NewGuid() + ".txt")   # 每次呼叫一個檔：固定檔名會被同時執行的呼叫互相覆寫（#2275）

# /s /c 的兩個旗標缺一不可：
#   /c  告訴 cmd.exe 執行後就退出
#   /s  讓 cmd.exe 只剝**一層**外部雙引號（否則嵌在 args 裡的內層引號會被亂剝）
$args = '/s /c "' + '"' + $bat + '" pr-checks > "' + $t + '" 2>&1"'

$psi = New-Object Diagnostics.ProcessStartInfo
$psi.FileName         = "cmd.exe"
$psi.Arguments        = $args
$psi.UseShellExecute  = $false
$psi.CreateNoWindow   = $true     # CRITICAL — 不加這行 MCP 還是會 inherit console handle 然後 hang
$p = [Diagnostics.Process]::Start($psi)
if (-not $p.WaitForExit(30000)) {  # 給一個毫秒為單位的硬 timeout，避免萬一 hang
    # 逾時時子行程還在寫 $t：先結束整棵行程樹（含 cmd 底下的 gh／git），再讀、再刪
    taskkill /T /F /PID $p.Id | Out-Null
    [void]$p.WaitForExit()
}
Get-Content $t -Raw
Remove-Item $t
```

**為什麼三個要素都不能省：**

| 要素 | 省略的症狀 | 作用 |
|------|-----------|------|
| `CreateNoWindow = $true` | MCP RPC 卡 60s 後截斷（`.bat` 明明瞬間跑完） | 阻止 child 建立 console → 斷開 MCP 對 console handle 的 inheritance |
| `cmd.exe /s /c "..."` 的 `/s` | 內層引號被意外剝掉 → `.bat` 收到半截 args / 路徑空字串 | 告訴 cmd 只拆掉最外層的一對引號 — 剛好對應上面 `$args` 組裝的雙包結構 |
| `$p.WaitForExit(ms)` | `.bat` 還在跑 PowerShell 就往下跑 → `Get-Content` 讀到空檔 | 用毫秒 timeout 的同步等待取代「傳 pipe 去等 stdout」；MCP 拿到的是 process handle，不是 open pipe |

> **實測基準**（PR #44 C5 dogfood）：
> - 錯誤寫法（`& $bat`）：`waited=False, exit=None, MCP timeout @ 60s`
> - 缺 `CreateNoWindow`：`waited=False, exit=None, MCP timeout @ 60s`
> - 缺 `/s` 用 `/c` only：`waited=True, exit=0, len=0`（cmd 把 `.bat` 路徑的外層引號剝掉之後、又把內層引號當內容）
> - 三個都加：`waited=True, exit=0, len=39`（正常）

`scripts/ops/win_git_escape.bat` 和 `scripts/ops/win_gh.bat` 的檔頭都嵌入了這段模板，`tests/dx/test_bat_label_integrity.py::test_mcp_caller_pattern_documented` 要求 header 含 `Process.Start` / `WaitForExit` / `CreateNoWindow` / `/s /c` 四個關鍵字。除了檔名與子命令，兩份結構上只差一行：`win_git_escape.bat` 只在它所在的那棵樹裡執行（cwd 不在該樹就印 `FAILED` 回 1），所以它的樣板多了 `$psi.WorkingDirectory = "<tree>"`；`win_gh.bat` 看的是腳本自己的位置，不需要這行。

## 長時間操作 (>60s)

Desktop Commander `start_process` 硬上限 **60 秒**（`timeout_ms` 參數無效）。超過的操作用背景腳本：

```bash
# Step 1: Write tool 寫腳本
#!/bin/bash
exec > /workspaces/vibe-k8s-lab/_result.txt 2>&1
# ... 操作 ...
echo "DONE"

# Step 2: 背景啟動（-d 只接腳本路徑）
docker exec -d vibe-dev-container bash /workspaces/vibe-k8s-lab/scripts/_task.sh

# Step 3: Cowork VM Bash tool 等待
sleep 120

# Step 4: Read tool 讀 _result.txt，確認結尾有 "DONE"

# Step 5: 清理暫存
docker exec vibe-dev-container rm -f /workspaces/vibe-k8s-lab/scripts/_task.sh /workspaces/vibe-k8s-lab/_result.txt
```

**注意：** `docker exec -d` 的 stdout 不返回 → 腳本開頭必須 `exec > file 2>&1`。

## 工具選擇策略

| 情境 | 推薦方式 | 原因 |
|------|---------|------|
| 純 Python（routing-bench、validate）| Cowork VM 直接跑 | 最快，無 docker 開銷 |
| K8s 查詢 | 先試 K8s MCP → fallback docker exec | K8s MCP 常 TLS timeout |
| 多步 K8s 操作 | 寫腳本 → `docker exec bash script.sh` | 避免 timeout + 引號問題 |
| Prometheus / Alertmanager API | docker exec + port-forward | ClusterIP 在 container 外不可達 |
| Go build/test | `docker exec -w ../app vibe-dev-container go ...` | Go 僅在 container 內 |
| 檔案清理 (mounted workspace) | `docker exec ... rm -f` | Cowork VM 無法直接 rm 掛載路徑 |

**K8s MCP 已知限制：** 常 TLS timeout、`name` 必填、不支援 pipe/重定向。timeout 直接 fallback docker exec，不重試。

## Port-Forward 模式

### Prometheus

```bash
docker exec vibe-dev-container bash -c "\
  kubectl port-forward svc/prometheus 9090:9090 -n monitoring &>/dev/null & \
  sleep 2 && \
  curl -sg 'http://localhost:9090/api/v1/query?query=up' \
    > /workspaces/vibe-k8s-lab/_prom.txt 2>&1 && \
  kill %1 2>/dev/null"
```

### Alertmanager

```bash
docker exec vibe-dev-container bash -c "\
  kubectl port-forward svc/alertmanager 9093:9093 -n monitoring &>/dev/null & \
  sleep 2 && \
  curl -sg 'http://localhost:9093/api/v2/status' \
    > /workspaces/vibe-k8s-lab/_am.txt 2>&1 && \
  kill %1 2>/dev/null"
```

**殘留處理：** `pkill -f "port-forward.*prometheus"` 或 `fuser -k 9090/tcp`。

**Pod 重啟後 port-forward 斷開：** 等新 Pod Running → kill 舊 port-forward → 建新 → sleep 2s。

## Helm Upgrade 防衝突

ConfigMap 被 `kubectl patch` 修改過 → Helm field-manager conflict：

```bash
# Step 1: server-side apply 取回 ownership
kubectl apply --server-side --force-conflicts --field-manager=helm \
  -f <(helm template threshold-exporter components/threshold-exporter/ -n monitoring)
# Step 2: 正常 helm upgrade
helm upgrade threshold-exporter components/threshold-exporter/ -n monitoring
```

## PowerShell REST API（GitHub 等）

Windows MCP PowerShell 是 Cowork VM 無法直連的 API（如 `api.github.com`）的橋樑。

**JSON body 統一做法（ConvertTo-Json + UTF8 Bytes）：**

```powershell
# ✅ 唯一推薦做法 — 同時支援 ASCII 和 CJK
$payload = @{ tag_name = "v1.9.0"; name = "title"; body = $longText } | ConvertTo-Json -Depth 3
Invoke-RestMethod -Uri $url -Method Post -Headers $headers `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) `
    -ContentType "application/json; charset=utf-8"
# ⚠️ 必須用 UTF8.GetBytes()，否則 CJK 字元亂碼

# ❌ 單行 JSON 字串 — 不支援 CJK，容易手滑引號配對，不推薦
# ❌ 外部 .ps1 腳本 — OneDrive 路徑含空格找不到
```

**Headers 模板：**

```powershell
$headers = @{ "Authorization" = "token $token"; "Accept" = "application/vnd.github+json" }
```

詳見 [GitHub Release Playbook](github-release-playbook.md)。

### 長 Body 的建議做法

**優先用 here-string（`@"..."@`）**，避免 File Staging 的 PSObject 陷阱：

```powershell
# ✅ 推薦：here-string 直接定義 body（結果是純 [string]）
$body = @"
## Highlights
- Feature A
- Feature B（支援 CJK）
"@
$payload = @{ name = "title"; body = $body } | ConvertTo-Json -Depth 3
Invoke-RestMethod -Uri $url -Method Patch -Headers $headers `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) `
    -ContentType "application/json; charset=utf-8"
```

**File Staging 模式**（body 太長超出 here-string 限制時）：

```powershell
# Step 1: Desktop Commander write_file 寫 body 到暫存路徑
#   C:/Users/<user>/AppData/Local/Temp/release-body.txt

# Step 2: PowerShell 讀檔 — ⚠️ 必須 .ToString() 或 [string] 轉型
$bodyText = [string](Get-Content "C:/Users/<user>/AppData/Local/Temp/release-body.txt" -Raw)
$payload = @{ name = "title"; body = $bodyText } | ConvertTo-Json -Depth 3
Invoke-RestMethod -Uri $url -Method Patch -Headers $headers `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) `
    -ContentType "application/json; charset=utf-8"

# Step 3: 清理
Remove-Item "C:/Users/<user>/AppData/Local/Temp/release-body.txt" -Force
```

> **⚠️ 已知陷阱**：`Get-Content -Raw` 回傳的是 PSObject（帶 PSPath、PSDrive、PSProvider 等 metadata），不是純字串。若直接放入 hashtable 再 `ConvertTo-Json`，會把整個 filesystem metadata 序列化進 JSON body，導致 API payload 變成數千行的物件 dump。必須用 `[string]` cast 或 `.ToString()` 確保是純文字。

## 已知陷阱速查

| # | 陷阱 | 解法 |
|---|------|------|
| 1 | docker exec stdout 為空 | `bash -c` 內重定向至 workspace 檔案 |
| 2 | `bash -c "..."` 引號被拆解 | 寫成獨立 `.sh` / `.py` 腳本 |
| 3 | PowerShell 編碼亂碼 | MCP Shell 指定 `shell: "cmd"` |
| 4 | `docker exec -d bash -c "..."` 失敗 | `-d` 只接腳本路徑，腳本內 `exec > file 2>&1` |
| 5 | Go test `./...` 找不到 module | `-w ../components/threshold-exporter/app` |
| 6 | `start_process` 硬上限 60s | 寫腳本 → `docker exec -d` → sleep → 讀結果 |
| 7 | kubeconfig 過期 | `kind export kubeconfig --name dynamic-alerting-cluster` |
| 8 | port-forward 殘留 / Pod 重啟後斷開 | `pkill -f port-forward`；重建需等 Pod Ready |
| 9 | mounted workspace 無法從 VM 刪檔 | `docker exec ... rm -f` |
| 10 | K8s MCP TLS timeout | 直接 fallback docker exec |
| 11 | `set -euo pipefail` + 未初始化變數 | 所有條件路徑都要有 default 值 |
| 12 | 彩色輸出 / ANSI 碼污染 JSON | `--json` 模式避免 source `_lib.sh`，或 `2>/dev/null` + 過濾 ANSI |
| 13 | 版號 drift | `make version-check`；修正用 `make bump-docs` |
| 14 | PS JSON body CJK 亂碼 | 統一用 `ConvertTo-Json` + `UTF8.GetBytes()` + `charset=utf-8`（見 [§PowerShell REST API](#powershell-rest-apigithub-等)） |
| 15 | PS 外部 `.ps1` 腳本路徑含空格 | OneDrive 預設路徑含空格；避免外部腳本，用 inline |
| 16 | PAT push `.github/workflows/` 被 reject | PAT 需含 Workflows scope（詳見 [GitHub Release Playbook](github-release-playbook.md)） |
| 17 | Windows MCP Shell 長 REST body timeout | 用 Desktop Commander `write_file` 寫暫存檔 → PowerShell `Get-Content -Raw` 讀入 → 完成後 `Remove-Item` |
| 18 | ~~GitHub Release `already_exists` 422~~ | 🗄️ 已歸檔（PATCH 繞道已固化為 Re-tag SOP）。詳見 [archive/lessons-learned.md](archive/lessons-learned.md) |
| 19 | Dev Container `Exited (255)` 未啟動 | `docker start vibe-dev-container`；每次 session 開始先 `docker ps` 確認 |
| 20 | Benchmark / Go test 複雜指令在 PowerShell 下失敗 | 寫 `.sh` 輔助腳本 → `docker exec [-d] bash script.sh`（見 [Benchmark Playbook → 在 Dev Container 內執行](benchmark-playbook.md#在-dev-container-內執行)）|
| 21 | Go test 從 repo root 執行失敗 | `go.mod` 在 `components/threshold-exporter/app/`，必須 `-w` 指定或 `cd` 進去 |
| 22 | `Get-Content -Raw` 是 PSObject 非純字串 | 放入 hashtable → `ConvertTo-Json` 會序列化 filesystem metadata；用 `[string]` cast 或改用 here-string `@"..."@` |
| 23 | 刪除再重建 GitHub tag 導致 Release 消失 | `git push origin :refs/tags/v*` 會連帶刪除關聯 Release；重推 tag 後須重新 create release |
| 24 | Repo rename 導致 POST API 靜默失敗 | Repo 改名後舊 URL 的 GET 自動 redirect，但 POST 回 307 且 `Invoke-RestMethod` 不跟隨 POST redirect，靜默回 401 Unauthorized。必須用新 repo name（如 `Dynamic-Alerting-Integrations`）或 repo ID URL（`/repositories/{id}/releases`） |
| 25 | Fine-grained PAT 權限不足建立 Release | 詳見 [GitHub Release Playbook §PAT 權限](github-release-playbook.md)。摘要：需 **Contents: Read and Write** scope |
| 26 | PAT 查 GHCR packages 回 403 | 需 `packages:read` scope；驗證 image 最快用瀏覽器開 `github.com/{owner}?tab=packages` |
| 27 | `.git/*.lock` 殘留阻擋 git 操作 | **首選**：`bash scripts/session-guards/git_check_lock.sh --clean`（列出每把 lock 與刪除指令，本身一律不刪，[#2328](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2328)；確認沒有 git 在用後再手動 `rm -f`）。VM 無法刪除時 fallback Windows MCP `Remove-Item "path\.git\*.lock" -Force`。若連 Windows MCP 也沒有（純 Cowork sandbox + phantom dentry），見 [§修復層 B Level 6 rename-trick](#修復層-bfuse-cache-重建level-1--5)。詳細背景：[§ FUSE Phantom Lock 防治](#fuse-phantom-lock-防治) |
| 28 | `Invoke-RestMethod` 對 GitHub API 頻繁 timeout | Windows MCP PowerShell 的 `Invoke-RestMethod` 對 HTTPS API 極不穩定（模組初始化 + TLS 握手 → 常超過 60s timeout）。改用 `curl.exe` 替代：寫 JSON 到 temp 檔（`[IO.File]::WriteAllText` 無 BOM）→ `curl.exe --data-binary @file` |
| 29 | `mkdocs gh-deploy` site/ 權限錯誤 | MkDocs 建置產生 `site/` 後 Cowork VM 無法再次 `clean_directory`；部署前用 Windows MCP `Remove-Item site/ -Recurse -Force`。也可手動 push：temp repo → `gh-pages` branch → `git push --force` |
| 30 | `ghp_import` TypeError bytes vs str | Python 3.10 + 新版 ghp_import 的 `sys.stdout.write(enc(...))` 回傳 bytes 而非 str。Workaround：手動建 temp git repo、複製 `site/*`、push 到 `gh-pages` branch |
| 31 | Cowork VM proxy 封鎖 `api.github.com` | `git push` 走得通（git 協議通道），但 `requests` / `curl` 對 `api.github.com` 回 403 Forbidden（proxy 層封鎖）。GitHub API 操作必須透過 Windows MCP 的 `curl.exe` |
| 32 | `Set-Content` 預設加 BOM 導致 JSON parse 失敗 | GitHub API `curl.exe --data-binary @file` 讀入含 BOM 的 UTF-8 檔案會回 `Problems parsing JSON`。用 `[IO.File]::WriteAllText($path, $json, [Text.UTF8Encoding]::new($false))` 寫入無 BOM 版本 |
| 33 | MCP `start_process` 的 runtime ≠ 子行程真正執行時間 | `cmd.exe` 啟動 `git push` 後，MCP 可能在 ~1s 就 report「completed exit 0」，log 看起來被截在中間，但 git.exe 其實還在背景跑完。**不要信 MCP runtime**，一律用 side-effect 驗證：`git ls-remote origin HEAD` 比對遠端 SHA，或 `git fetch origin main` 看 refs 有沒有更新。詳見 [§修復層 C：Windows 原生 Git Fallback](#修復層-cwindows-原生-git-fallbackfuse-側卡死時的備援路徑) |
| 34 | Windows `cmd` batch 少了 `PATHEXT` 就找不到 `git.exe` | MCP 繼承到的 `PATHEXT` 可能沒包含 `.EXE`。所有 batch 起手必寫：`set "PATHEXT=.COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC;.PY;.PYW"` |
| 35 | cmd `(echo ... & echo ...)` parenthesized group 被 `%PATH%` 裡的 NVIDIA 閉括號拆掉 | `C:\Program Files (x86)\NVIDIA ...` 的 `)` 會提早結束 group，報 `此時候不應有 \NVIDIA`。**不要用 parenthesized group 包 echo**，改成獨立 `echo` 行 |
| 36 | pre-commit 產生的 `.git/hooks/pre-commit` 硬寫死 Linux python 路徑 | 只影響 commit 階段：pre-push 自 #1689 起由 `install_prepush_hook.sh` 寫純 bash shim，不再有這個問題。`INSTALL_PYTHON=/usr/local/python/3.13.12/bin/python3` 在 Windows 不存在 → fallback 去找 `pre-commit` on PATH，但 Python 通常沒裝 console script shim。解法：把 hook 的第 6 行改成 `INSTALL_PYTHON=/c/Users/<USER>/AppData/Local/Python/bin/python.exe`（Git Bash 吃 POSIX 路徑），或 `pip install --force-reinstall pre-commit` 重建 entry point |
| 37 | `~/.ssh/` 無 private key 但 `credential.helper=manager` 有存 token | Windows 使用者常走 Git Credential Manager 不走 SSH。push 前臨時把 remote URL 切 HTTPS，讓 GCM 自動帶 stored token；push 完切回 SSH：`git remote set-url origin https://github.com/<o>/<r>.git; git push origin main; git remote set-url origin git@github.com:<o>/<r>.git` |
| 38 | pre-commit 範圍模式 `--from-ref A --to-ref B` 的觸發 glob 只看範圍內改動檔案 | 要避免 hook 掃到整個 repo 的累積 drift（例如 `bilingual-structure-check` 對整個 repo 的 `.en.md`），把 trigger glob 會命中的檔案從 commit 範圍內拿掉就夠。例：把 `docs/internal/doc-map.en.md` 以 `git rm --cached` 移出 commit，hook 就 Skipped |
| 39 | Windows clone 的 `rule-packs/` 和 `docs/CHANGELOG.md` 變成 ~13 byte 純文字檔 | Git 物化 symlink 為 target 字串。非 bug，是權限問題——Windows 10+ 預設不允許非 admin 建立 symlink。**解法**：開啟 Developer Mode（見 [§Windows Clone 初次設定](#windows-clone-初次設定--symlink-支援)）|
| 40 | Markdown heading 用 em-dash `—` 時，Python Markdown / MkDocs slugify 產出**單 hyphen** 而非雙 hyphen | 例：`## Windows Clone 初次設定 — Symlink 支援` → slug 是 `windows-clone-初次設定-symlink-支援`（不是 `--symlink-支援`）。em-dash 被當作 space 處理，兩側 space 合併成一個 hyphen。PR #18 因此打到 broken anchor CI fail。**檢測**：本地跑 `python scripts/tools/lint/check_doc_links.py --ci`。**修法**：link 裡的 `--` 改成 `-`，或 heading 改成 ASCII hyphen `-`（會 slugify 成 `--`，但可讀性差） |
| 41 | `git rebase -i --autosquash` 在 MCP 下無法開編輯器 | 想非互動地跑 `git commit --fixup=<sha> && git rebase -i --autosquash <base>`，但 `GIT_SEQUENCE_EDITOR=rem` 或 `=cmd /c rem` 會被 Git for Windows 的 bundled sh 當成 shell command 解讀，報 `rem: command not found`。**正解**：用 `true`（msys 的內建 no-op），並透過 `-c` 臨時設定避免污染 env：`git -c sequence.editor=true -c core.editor=true rebase -i --autosquash <base>`。autosquash 會在 sequence file 寫入後立即以 `true` 結束編輯器，保留預設順序。驗證：`git log --oneline` 看到 `fixup!` 已被摺進 target commit |
| 42 | pre-commit hook CRLF shebang + dual shebang 雙重問題 | Windows 端 `pre-commit install` 產生的 `.git/hooks/pre-commit` 有兩個問題：(1) CRLF 行尾導致 Linux/FUSE 找不到 `#!/bin/sh\r`（報 `cannot run .git/hooks/pre-commit: No such file or directory`）；(2) 修完 CRLF 後，`#!/bin/sh` 無法解析 bash array `ARGS=(...)`（報 `Syntax error: "(" unexpected`）。**修法**：`tr -d '\r' < hook > hook.tmp && mv hook.tmp hook && chmod +x hook`，再把 `#!/bin/sh` 改成 `#!/usr/bin/env bash`。已內建到 `win_git_escape.bat fix-hooks` 子命令 |
| 43 | pre-commit stash + FUSE 交互形成死鎖 | pre-commit 偵測到 unstaged changes → `git stash` → stash 操作在 FUSE 上衝突 → 嘗試 `git checkout -- .` → 建立 `index.lock` → FUSE phantom lock → 整個 git 卡死。**防治**：(1) commit 前先 `git stash` 手動處理 unstaged changes，不要讓 pre-commit 自動 stash；(2) 大量 unstaged files 時改用 Windows 逃生門 commit；(3) 已發生時先 `make git-lock` 列出鎖，確認沒有 git 在用後手動刪，或 Windows MCP `Remove-Item` |
| 44 | Phantom lock 薛丁格態：ls 顯示存在但所有操作都失敗 | FUSE dentry cache 殘留的 `.git/index.lock`，`ls` 同時報 "No such file" 卻又列出檔案。`os.unlink` 報 "Operation not permitted"，`os.rename` 報 "No such file"。Level 1 `drop_caches` 和 Level 6 rename-trick 皆無效。**唯一可靠解法**：放棄從 FUSE 側操作，切換到 Windows 原生 git（`win_git_escape.bat`）完成所有 git 操作。這是「逃生門」設計存在的核心理由 |
| 45 | Desktop Commander `start_process` 執行 `.bat` 檔案時編碼損壞 | Desktop Commander 的 `start_process` 直接執行 `.bat` 會對 `@echo off`、`setlocal`、`goto` 等**下游**關鍵字產生亂碼，batch 無法正確解析（症狀：CJK 那行 OK，但「之後幾行」才出現 `'@echo' 不是內部或外部命令`）。**Byte-level 根因**（v2.8.0 PR #45 定位）：`start_process` 啟動的子 `cmd.exe` **繼承父行程 OEM codepage**（zh-TW 是 cp950，en-US 是 cp437），**不是 cp65001**；cmd batch parser 是**逐 byte 讀檔**、**不做 UTF-8 normalization**，當 `.bat` 以 UTF-8 儲存且含 CJK 或 em-dash，任何 byte ≥ 0x80 都可能落在 parser 視為 shell metachar 的範圍（0x80–0xBF 包含 cp1252 多個標點 continuation byte），parser 內部狀態機被破壞，**後續幾行**指令才開始被誤判。**為何 `cmd /c` 不救**：子 cmd 仍繼承父 codepage，byte-level collision 不變。**為何 `chcp 65001` 不救**：chcp 要 parser 執行到那行才生效，preamble (`@echo off` / `setlocal`) 已用錯誤 codepage 讀完。**為何 PowerShell 呼 .bat 能過**：PS runtime 先把 command line decode 成 UTF-16 再交給 cmd，byte collision 發生在更上層。**三條鐵律**（scripts/ops/*.bat only）：(a) 全 ASCII（byte < 0x80），CJK 只放在 `.md`；(b) CRLF 行尾（pitfall #2）；(c) 不得有 UTF-8 BOM（`EF BB BF` 破壞第一道指令）。**CI gate ✅**：`tests/dx/test_bat_label_integrity.py::{test_bat_files_are_ascii_pure,test_bat_files_are_crlf,test_bat_files_have_no_utf8_bom}` + pre-commit `scripts/tools/lint/check_bat_ascii_purity.py`（L1 本地攔 commit，pytest CI 捕逃逸）。`win_git_escape.bat` / `win_gh.bat` / `dx-run.bat` 已在 `e55d9af` + PR #45 改為全 ASCII 🛡️ |
| 46 | cmd `git commit -m` 無法處理 UTF-8 特殊字元（em-dash、CJK） | `git commit -m "feat(ops): playbook audit — harness"` 中的 em-dash（U+2014）不在 cmd codepage 內，導致引號解析崩潰，每個空格後的單字都被當成獨立 pathspec，產生大量 `fatal: pathspec 'xxx' did not match any file` 錯誤。**正解**：永遠用 `git commit -F file.txt` 檔案傳遞 commit message。已內建到 `win_git_escape.bat commit-file` 子命令。UTF-8 檔案用 `[IO.File]::WriteAllText($path, $msg, [Text.UTF8Encoding]::new($false))` 產生；cmd 的 `echo msg > file` 寫出的是主控台字碼頁（zh-TW 為 cp950），只適合純 ASCII 訊息（#2276） |
| 47 | Windows MCP PowerShell 對大型 working tree 的 git 操作 timeout | 當 working tree 有 ~90+ unstaged files 時，透過 Windows MCP PowerShell 執行 `git add` 和 `git status` 會反覆超過 60s timeout（連續 3 次失敗）。原因是 Git 需要 stat 大量檔案 + PowerShell MCP 模組初始化開銷。**繞道**：(1) 改用 Desktop Commander 的 cmd shell（`cmd /c "git add file1 file2"`）；(2) 用 `win_git_escape.bat` 直接操作；(3) 對 fire-and-forget 需求用 `scripts/ops/win_async_exec.ps1` 派工取 PID，sandbox 側輪詢 log，見 [§修復層 C.1 Escape Helpers](#修復層-c1escape-helpersmcp-60s-timeout--fuse-cache-bypass) |
| 48 | Desktop Commander cmd shell 拆解 `--title` 引號 | `gh pr create --title "multi word title"` 在 cmd 內被拆成獨立 arguments。**正解**：把完整命令寫入 `.bat` 檔再執行（bat 內引號正常解析）。PowerShell 可正確處理引號，但有 PATH (#49) 和 timeout (#47) 問題 |
| 49 | `gh` 不在 Desktop Commander PowerShell PATH | Desktop Commander 的 PowerShell shell 找不到 `C:\Program Files\GitHub CLI\gh.exe`，但 cmd 可以。原因：PowerShell MCP 的 PATH 繼承與 cmd 不同。**正解**：用 cmd shell + bat 檔；或在 PowerShell 用全路徑 `& "C:\Program Files\GitHub CLI\gh.exe"` |
| 50 | `gh pr checks --json` 沒有 `conclusion` 欄位 | 可用欄位：`name, state, bucket, description, event, link, startedAt, completedAt, workflow`。`bucket` 值為 `pass/fail/pending/skipping`。很多網路範例用 `conclusion` 是錯的 |
| 51 | Windows cmd console (cp950) 印 emoji 會 UnicodeEncodeError | Python `print()` 在 Windows cmd 預設用 cp950 encoding，遇到 ✅⚠️❌ 等 emoji 直接 crash。**正解**：script 開頭偵測 `cp*` encoding 時強制 `sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')` |
| 52 | Bash 工具傳 Windows 絕對路徑（`C:\...`）產生 FUSE phantom 檔案 | 當 Bash/Shell 工具接收到 `C:\Users\...\_bench.bat` 這類 Windows 絕對路徑作為**位置參數**，FUSE 層會把 `:` 翻成 U+F03A、`\` 翻成 U+F05C（PUA 區碼位），在 Linux 側建出路徑合法但在 Windows 側看到的是 `CUsersvencsvibe-k8s-lab_bench.bat` 這種「中間夾隱形字元」的殘檔。殘檔會被 `git status` 當 untracked 列出但 wildcard（如 `*vibe-k8s-lab*`）匹配不到，須用 regex 比對 `_bench_f1b\|_bench_poll\|_poll\.bat` 等片段。**正解**：(1) 任何跨 Windows 路徑的寫入操作用 Write 工具或 Windows MCP PowerShell，不要塞給 Bash 工具；(2) `.gitignore` 已加 `CUsersvencs*` + `/C:\*` 雙重防守（PR #v2.7.1-doc-hygiene）；(3) 清理用 Windows 側 `Remove-Item -LiteralPath` + regex match，非從 FUSE 側 `rm`（會 `Operation not permitted`） |
| 53 | `win_async_exec.ps1` 派 `gh pr create --title "...(v2.9.0+)"` 時 title 尾段被 cmd /c 吞掉（misleading 成功誤判） | `win_async_exec.ps1` 內部走 `cmd.exe /c "<Command> > log 2>&1"`，cmd 的 parenthesis / operator parsing 會把 nested double-quote 中的 `(` / `+` 當成 grouping char / concat operator，導致 `--title` 參數尾段在 cmd 層被吞掉。**典型症狀**：log 只印出 `Creating PR: docs(governance): ... SSOT +` 後就截斷，PR 實際**建立成功**但 title 缺尾綴，operator 誤判失敗去重試，第二次才撞上 "a pull request already exists"，繞一大圈才察覺。**正解（§黃金法則的具體應用）**：把整段命令寫成獨立 `.ps1`，title 用 single-quoted variable 宣告後 `& gh ... --title $title --body-file _pr_body.md`，再以 `win_async_exec.ps1 -Command 'powershell -File _pr_make.ps1'` 派工，cmd /c 就只看到一個外層命令字串，不會吃到內層 `(` / `+`。**差異於 #48**：#48 是 Desktop Commander cmd 把 `--title "x y z"` 拆成空格切開的多參數；#53 是 win_async_exec 的 cmd /c 把完整引號內字元因 `(` / `+` 提早截斷。兩者配方不同，前者用 .bat 包裝，後者用 .ps1 包裝 |
| 54 | Ad-hoc `_commit.ps1` / `_pr.bat` script proliferation — 每個 session 重寫一次 | PR #39 寫了 `_p39_commit.ps1`；PR #40 寫了 `_p40_commit.ps1`、`_p40_pr.bat`、`_p40_checks.bat`、`_p40_failog.bat`、`_p40_diag.bat`（五隻！）—— 全部 reinvent 既有 `scripts/ops/win_git_escape.bat` 的功能。**根因**：session agent 沒讀 playbook 就動手，每次撞到 FUSE/MCP 問題就寫 throw-away script，下次 session 看不到（被 `.gitignore _*.bat` 藏起來）又重寫一次。**長期解法**（v2.8.0, PR #41）：(1) `scripts/tools/lint/check_ad_hoc_git_scripts.py` 以 whitelist 模式阻擋 `scripts/ops/` / `scripts/tools/` / `tools/` 外的 `*.bat` / `*.ps1` / `*.cmd`；(2) `.gitignore` 不再藏 scratch script（adopt-or-delete 政策）；(3) 新 subcommand 直接擴充 `win_git_escape.bat` / `win_gh.bat`。**下次 session 要寫 `_foo.bat` 前**：`gh` 的臨時需求先用 `scripts/ops/win_gh.bat raw ...`；git 那支沒有 `raw`，需要新 subcommand 就擴充 wrapper（whitelist hook 會強制如此）🛡️ |
| 55 | `.bat` wrapper 三要素（Short path + CRLF + ASCII）沒有全備 | PR #41 新增 `win_gh.bat` 初次執行時三次失敗：(1) 行尾 LF → cmd 報 `'REM' is not recognized`（每個 token 當 command 找）；(2) 忘 `set PATH=...Git\cmd...` → gh 報 `unable to find git executable in PATH`；(3) `"C:\Program Files\GitHub CLI\gh.exe"` 在 PowerShell 下被多層 quote 破壞，不管怎麼逃脫都失敗。**三個對策一次到位**：(a) 8.3 short path `C:\PROGRA~1\GITHUB~1\gh.exe`（避免任何 quote 問題）；(b) wrapper 開頭強制 `set "PATH=C:\Program Files\Git\cmd;C:\Program Files\Git\bin;%PATH%"`；(c) 檔案以 CRLF 儲存、全 ASCII（驗證：`Get-Content -Encoding Byte -TotalCount 200` 看到 `0D 0A`）。詳見 [§MCP Shell Pitfalls](#mcp-shell-pitfalls編寫-bat--ps1-wrapper-時必讀) |
| 56 | Squash-merge base PR 造成下游 stacked PR 進入 `mergeStateStatus: DIRTY` → GH 靜默跳過 `pull_request` CI（零 workflow 觸發） | PR #41 堆在 PR #40 分支上推開；PR #40 以 **squash** merge 到 main，PR #40 原 commits (`f5ccb7d`, `84e6ab5`) 在 PR #41 分支還在，跟 main 的 squashed 版本 (`23c189c`) 在 GH server 比對時算「重複但不同 hash」→ 無法自動合成 merge-ref → `mergeStateStatus=DIRTY`。**關鍵副作用**：`on: pull_request` 的 workflow **完全不觸發**（`gh run list --branch <br>` 空，`gh pr checks` 回 `no checks reported`），很容易被誤判成「GH Actions 壞了」或「path filter 過濾掉」。**正解**：(1) 在 Windows 側 `git rebase origin/main`（squashed commits 會自動丟掉，重複 diff 被 cherry-pick 去重）→ `git push --force-with-lease`；(2) 若 squash diff 不完全對得上，手動 `git rebase -i origin/main` drop 掉重複 commits。**常伴陷阱**：同時確認 wrapper 的 `PATHEXT` 有設（#34）—— PR #41 首次 dogfood 時雖然 playbook template 寫了 `set PATHEXT=...` 但 `win_gh.bat` / `win_git_escape.bat` 實際程式碼忘設，撞到使用者 profile 的 `PATHEXT=.CPL` 直接讓 gh 回 `unable to find git executable in PATH`（雖然 PATH 有 Git\cmd）。Template ↔ actual code 之間會 drift，wrapper 起手式固定六行（`setlocal` / `PYTHONUTF8` / `chcp 65001` / `PATHEXT` / `PATH` / `GH_CMD` 或 `GIT_CMD`）缺一不可 🛡️ |
| 57 | `pre-commit` 跑 `head-blob-hygiene` hook 長時間 0-output 疑似卡死 | **🟢 Resolved（v2.8.0, PR #164）**：實際有**兩個正交根因**，治哪個取決於症狀。<br><br>**根因 A — FUSE stale temp 累積（S#18, FUSE 側才會發生）**：`make fuse-reset` 串 Level 1+3 含 stale temp 清除；S#18 親手清掉 288 個 >60min stale 後 hook 從 17+ 分鐘恢復 6 秒。**recovery 路徑**：(a) `kill pre-commit` + `make fuse-locks` 確認 phantom；(b) `make commit-bypass-hh MSG=_msg.txt` 走窄 bypass；(c) Windows 側 `git fsck --no-reflog` 清 stale；(d) 復活後 `~/.cache/pre-commit/patch{TS}-{PID}` backup 可 `git apply` 還原 unstaged-stash 吃掉的檔（S#31）。<br><br>**根因 B — Popen pipe deadlock（PR #164 / S#74，NTFS / FUSE 都會發生）**：`_batch_cat_blobs` 用 single-thread write-then-read-loop pattern + `git cat-file --batch --buffer`。`--buffer` 讓 git 累積全部 stdout 到 stdin EOF 才一次 flush；total output > OS pipe buffer (~64KB on Windows) 時 git 阻塞在 stdout write，script 在另一個 path 的 body 裡 read，**單執行緒就無法 drain** → 經典 Popen pipe deadlock。1040 個 blob × 平均 ~2KB = ~2.18MB output，遠超 buffer threshold，**每次 commit 都會 hang**。**正解（PR #164 已落地）**：改用 `proc.communicate(input=request, timeout=60)`，內部用 thread 同時 drain stdin/stdout/stderr。fix 後 0.57s for 1040 blobs。`tests/lint/test_check_head_blob_hygiene.py` 含 deadlock regression（300 / 1000 file 場景），下次有人改回 write-then-read-loop 會被 CI 攔下。<br><br>**辨識**：症狀都是「hook stuck，0 output」。判斷哪個根因：(i) Windows 原生 NTFS（不經 FUSE）→ 100% 是根因 B；(ii) FUSE 側 + `make fuse-locks` 看到 phantom → 根因 A；(iii) FUSE 側但 fuse-locks 乾淨 → 可能是根因 B（PR #164 前 FUSE 側也會撞 Popen deadlock，只是 stale temp 案例壓過去）。<br><br>**Hang-localization milestones（PR #165）**：hook 現在主動印三個 observation point — `Reading N HEAD blob(s)...` (進入 batch read) → `✓ batch read complete: N loaded in Xs` (batch read 完) → `...scanned I/N` 每 100 個 (scan 進度，default mode) → 最後 summary。三層讓「hang 在哪」清楚可辨：(a) 看到 "Reading..." 但沒 "✓ batch read complete" → 還在 `_batch_cat_blobs` 內（根因 B class）；(b) batch read complete 但 scan 進度停 → scan_blob 對某個 path 卡住；(c) default mode > 60s 沒輸出 → 跑 `--verbose` 看 per-file 定位。`tests/lint/test_check_head_blob_hygiene.py::TestMainProgressMilestones` 鎖定這三條 milestones 不被誤刪 🛡️ |
| 58 | `make git-preflight` 把自身 bash 程序誤判為「活躍 git 程序」跳過清理 | preflight helper `scripts/session-guards/git_check_lock.sh` 用 `pgrep git` 偵測 active git 程序決定要不要清 `.git/*.lock`，卻把 Makefile 本身啟動的 bash subshell（其 argv 含 `git` 字串的 path）當成活 git，於是**永遠跳過清理**。**表現**：`make git-preflight` 回報「lock exists but git active → skip」但實際沒有 git 在跑，lock 永久存在。**修法**：過濾自身 PID + parent PID：`pgrep git \| grep -v -E "^($$\|$PPID)$"`；或改偵測 `.git/index.lock` 的 mtime（> 60s 無進度視為 stale）。歸檔於 `v2.8.0-planning.md` §12.4 #2，排入 A-12 子項 (v) 施工週。**手動繞道**：直接 `rm -f .git/*.lock` 或 Windows 側 `Remove-Item .git\*.lock -Force` |
| 59 | `.git/HEAD` 被 null byte 填充至 57 bytes（正常 45）→ `git rev-parse HEAD` fatal | FUSE 寫 cache 在 context compaction 被 drop 時，部分檔案沒 flush 完整，`.git/HEAD` 尾巴殘 NUL bytes。正常內容 `ref: refs/heads/<branch>\n` 約 40-50 bytes；若檔案 ≥ 55 bytes 且尾端 hexdump 全是 `00 00 00`，基本是 FUSE cache loss（見 trap #9）。**診斷**：`wc -c .git/HEAD` + `hexdump -C .git/HEAD \| tail`。**修法**（不需 full fuse-reset）：`printf 'ref: refs/heads/<branch>\n' > .git/HEAD`（若在 FUSE 側失敗則走 Windows 側 `[IO.File]::WriteAllText("C:\...\.git\HEAD", "ref: refs/heads/<branch>`n", [Text.UTF8Encoding]::new($false))`）。**長期**：`scripts/ops/git_check_lock.sh` 加 HEAD 長度 + 首行格式 sanity check，異常即 report + auto-repair。歸檔於 §12.4 #4，排入 A-12 子項 (v) |
| 60 | `generate_doc_map.py` / 類似 regen 工具執行途中遭 FUSE fsync 中斷 → HEAD corruption + 全檔假 "new file" | **✅ Codified（PR #56, v2.8.0）**：regen 工具經 `_lib_io.write_repo_artifact`（底下是 `scripts/tools/_lib_atomic_write.py::atomic_write_text()`）寫 tmp → chmod → `os.replace` 原子搬檔；目標檔不再短暫以半寫狀態存在。`generate_doc_map.py --generate` / `generate_tool_map.py --generate` 每次執行都這樣寫（輸出檔有多個 hard link、屬於別人、帶 xattr 或目錄不可寫時退回就地寫入並印 `WARN`，那條退路不是原子的）——原本要另外帶的 `--safe` 旗標已移除（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）。**出事救援**：`make recover-index`（PR #44 plumbing 逃生門）或 `git reset HEAD -- .`。原 RCA + 手動 recovery SOP → [`archive/automation-origins/trap-60-fuse-fsync.md`](archive/automation-origins/trap-60-fuse-fsync.md) |
| 61 | PowerShell `Out-File -Encoding utf8` 寫 commit message 加 U+FEFF BOM → commitlint 三層 fail | **✅ Codified（PR #56, v2.8.0）**：`scripts/tools/dx/pr_preflight.py::check_commit_msg_file()` 讀檔前先 `detect_commit_msg_bom()` 掃首 3 bytes 偵測 UTF-8 / UTF-16 LE / UTF-16 BE BOM；命中時 stderr 直接印對應 PS `[IO.File]::WriteAllText(…, UTF8Encoding(false))` / bash `printf` 修法 + `git filter-branch --msg-filter sed` recovery SOP。commit-msg hook 以 exit 1 擋 commit，不會流到 commitlint cascade。原 RCA + 修法矩陣 → [`archive/automation-origins/trap-61-bom.md`](archive/automation-origins/trap-61-bom.md) |
| 62 | Dev Container 只掛 **主 worktree**，claude worktree 的 Edit 不會進 container — 測試看到舊 source | `scripts/ops/dx-run.sh` 用 `docker exec -w /workspaces/vibe-k8s-lab vibe-dev-container` 進 container，mount 的是 `C:\Users\vencs\vibe-k8s-lab\`（主 worktree），不是 `C:\Users\vencs\vibe-k8s-lab\.claude\worktrees\<name>\`。若在 claude worktree 用 Edit 修 `components/.../xxx_test.go` 後跑 `make dc-go-test` 或 `bash scripts/ops/dx-run.sh go test ...`，**container 看到的是主 worktree 舊檔**，測試結果跟剛改的 code 無關。**症狀**：edit 後 re-run test，錯誤訊息的 line number 對不到已改過的行；`diff claude-worktree-file main-worktree-file` 發現差異。**解法三選一**：(a) **臨時同步**（推薦 for 單 test 驗證）— `cp claude-worktree/path main-worktree/path` → 跑 test → `cd /c/Users/vencs/vibe-k8s-lab && git checkout -- path` revert，claude worktree 保留為 SoT；(b) **分支同步** — 先 commit+push 到 remote branch，主 worktree `git fetch` + apply patch；(c) 改寫 `dx-run.sh` 或 Makefile 吃 `WORKTREE=` 參數把 `-w` 指向任意 worktree（需 container 端 bind mount 覆蓋，複雜度較高）。Session #19 首次踩到，A-10 flake 再量測時才發現 edit 未同步 🛡️ |
| 64 | Cowork VM proxy 擋 api.github.com → `diag_pr_ci.py` / 任何 `gh api` 走 Cowork 時 timeout 或 403 | **✅ Codified（PR TBD, [#446](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/446)）**：`diag_pr_ci.py` 第一步 prerequisite probe（`gh api /rate_limit` 帶 3s timeout）會 fast-fail 並 print 「Switch to Windows MCP or Dev Container」hint，exit 3（與 exit 2「gh 缺失/未認證」區分）。**為何 Cowork VM 會卡**：sandbox 走 proxy，`git push` 走得通（git 協議通道）但 `gh api` / `curl https://api.github.com` 回 403 或 timeout — 同 trap #31。**操作建議**：日常 `gh` 用法（pr view / issue view / api calls）一律走 Windows MCP 或 Dev Container；`diag_pr_ci.py` 因為已 codify probe，撞到 exit 3 換 host 就好。**任何新工具用 `gh api`**：複用同款 3-step probe（gh exists / auth / network），不要 reimplement |
| 63 | Microsoft Store Python "App Execution Alias" stub 通過 `command -v` 但執行 exit 49 → commit-msg + pr_preflight 全卡 | **✅ Codified（PR TBD, [#436](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/436)）**：Windows 11 fresh install 在 `%LOCALAPPDATA%\Microsoft\WindowsApps\` 放了 `python3.exe` / `python.exe` placeholder（App Execution Alias），任何 `command -v python3` 都會回 success（檔案實存），但實際執行 stub 印 `Python was not found; run without arguments to install from the Microsoft Store...` 並回 exit 49。**影響**：(a) `scripts/hooks/commit-msg` 的 candidate loop 選到 stub 後 preflight 失敗，每次 commit 被擋；(b) `pr_preflight.py::check_scope_drift()` 的 `subprocess.run(["python3", ...])` 走 `CreateProcess` PATH lookup 撈到 stub，preflight 永遠回報 `❌ Scope drift`。**修法**：(i) shell-side（commit-msg）candidate list 改成 `"py -3" "py" python3 python ...` 並加 `$PY --version >/dev/null 2>&1` 探活，stub 失敗即跳下一個；(ii) Python-side（`pr_preflight.py` / `check_pr_scope_drift.py`）用 `sys.executable` 取代 bare `"python3"`，由當前 interpreter 自我 fork，繞過 PATH lookup。**Workaround（已修前）**：bash shim 把 `python3` 指到 `py -3`（對 bash hook 有效；Python subprocess 不認 shebang，仍需 patch）|
| 65 | Bash 工具的 `/tmp` ≠ Windows `C:\tmp` → 跨工具讀同名檔靜默讀錯檔（false-green） | Git Bash / MSYS 把 `/tmp` 解析成 **MSYS 自己的 temp mount**（通常 `C:\Users\<user>\AppData\Local\Temp` 或 MSYS 安裝樹下），**不是** `C:\tmp`。當你用 Write / Read 工具在 **`C:\tmp\foo`**（Windows 路徑）建檔，再用 Bash 跑 `grep ... /tmp/foo`，grep 讀的是另一個（多半不存在的）檔 → 回空 → **假綠**。燒過 v2.9.0 release：release-body 建在 `C:\tmp\`，用 `/tmp/` grep 驗 placeholder 殘留 → 回「無 placeholder」實為讀錯檔，差點漏掉沒填的 `<FILL>`。**正解**：跨工具一律用**同一種路徑寫法**——Bash 端也用 `C:/tmp/foo`（Git Bash 認 `C:/` drive 寫法），或全程 `/tmp`（但那 Read/Write 工具的 Windows 絕對路徑就得對應 MSYS 實體位置）。**鐵則**：Write/Read 用 `C:\tmp\x` 建的檔，Bash 要碰就用 `C:/tmp/x`，**別混用 `/tmp/x`** |

## Windows Clone 初次設定 — Symlink 支援

`vibe-k8s-lab` repo 裡有數個重要的 symlink，在 **Windows clone 端** 必須啟用 symlink
支援才能正確 checkout。症狀是某些 `.md` / YAML 檔案變成 ~13 byte 的純文字，
內容是 target 字串（例如 `docs/CHANGELOG.md` 會變成含 `"../CHANGELOG.md"` 的
純文字檔）。

### 已知會被影響的 symlink

| Repo 路徑 | Target | 作用 |
|----------|--------|------|
| `docs/CHANGELOG.md` | `../CHANGELOG.md` | 讓 MkDocs 能 serve repo root 的 CHANGELOG |
| `docs/README-root.md` | `../README.md` | 中文版 README 的 docs-tree 鏡像 |
| `docs/README-root.en.md` | `../README.en.md` | 英文版 README 的 docs-tree 鏡像 |
| `rule-packs/*.yaml`（部分） | `../conf.d/...` | Rule pack hot-reload 來源 |

### 推薦方案：開啟 Windows Developer Mode（一次性設定）

Windows 10 1703+ / Windows 11 內建「開發人員模式」，啟用後 symlink 建立
**不再需要 admin 權限**，對所有工具透明。

```powershell
# 方法 A — Windows Settings UI
# 設定 → 隱私權與安全性 → 開發人員專用 → 「開發人員模式」ON

# 方法 B — Registry（需 admin 一次；啟用後永久）
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock" `
  /t REG_DWORD /f /v AllowDevelopmentWithoutDevLicense /d 1
```

啟用後，在 Windows clone 端設定 Git 並重新 checkout：

```bash
# 在 Windows Git Bash / MSYS2 / WSL 的 clone 目錄下
git config core.symlinks true

# 強制重建 working tree（已物化的純文字檔會變回真 symlink）
git rm --cached -r .
git reset --hard HEAD
```

### 退路方案：Symlink 物化檢測腳本

如果 Developer Mode 不能開（例如公司 IT 鎖管制原則），至少要偵測物化
情形，避免不小心把 `"../CHANGELOG.md"` 當成真實內容 commit 回去。
建議把下列檢測加到 pre-commit 或 CI：

```bash
for f in docs/CHANGELOG.md docs/README-root.md docs/README-root.en.md; do
  # 真 symlink：git ls-files -s 前綴 120000
  mode=$(git ls-files -s "$f" | awk '{print $1}')
  if [ "$mode" != "120000" ]; then
    echo "ERROR: $f 已物化為一般檔案 (mode=$mode)，將損壞 MkDocs serve"
    exit 1
  fi
done
```

### 工具層配合（已完成）

專案內的文件品質工具都已經知道要跳過這些 symlink proxy，避免在 FUSE 側
或誤物化時覆蓋 target 字串：

**清單的正本只有一份**（#1692）：`scripts/tools/lint/_version_patterns.py` 的
`DOCS_TREE_SYMLINK_ALIAS_PATHS`（`docs/` 相對路徑）與由它推導的
`DOCS_TREE_SYMLINK_ALIASES`（裸名稱）。消費端：

- `scripts/tools/dx/doc_coverage.py` — `EXCLUDE_RELATIVE_PATHS`（＝路徑視圖）
- `scripts/tools/dx/generate_doc_map.py` — `SKIP_FILES`（路徑視圖 ∪ 其餘 8 個 meta 檔）
  / `SKIP_FILENAME_PREFIXES`
- `scripts/tools/dx/bump_docs.py`、`scripts/tools/lint/validate_docs_versions.py`
  — 名稱視圖（它們只走 `docs/`）
- `scripts/tools/dx/add_frontmatter.py` — **刻意保留自己的 `EXCLUDE_RELATIVE_PATHS`**
  ＋ `Path.is_symlink()` 跳過。它的理由是**寫入安全**（不要寫穿 proxy）而不是計數；
  兩份成員今天相同但語意不同，理由寫在該檔常數的上方。

寫新的 doc-scanning 工具時：**會計數或會配對**的就 import 上面那個正本；
**只掃文字**的（連結、frontmatter、模板、閱讀時間）**不要**套用它——多訪問一次別名
無害，收窄掃描面反而會丟掉真涵蓋。⛔ 也不要用 `Path.is_symlink()` 當成員判定：
Windows checkout（含掛載進 dev container 的那棵）把它們物化成路徑 stub，
`is_symlink()` 因此每個平台答案不同。（背景見 `archive/lessons-learned.md` 的
add_frontmatter.py 事件。）

### v2.7.1 LL：`end-of-file-fixer` 會把 symlink blob 弄壞

**事件**（PR #30 / commit `e148cd9` → fix `e697fec`）：跨 session 清理「FUSE EOF
newline drift」36 檔時，把 `docs/CHANGELOG.md` 這個 symlink 也一起 sweep，
結果 blob 從 15 bytes `../CHANGELOG.md` 變成 16 bytes `../CHANGELOG.md\n`。
Linux CI 的 `readlink()` 解不了 `../CHANGELOG.md\n` 這個路徑，四個 CI job 同時爆：

- **Check Documentation Links**：三處 `../CHANGELOG.md` 反向引用全壞（`docs/design/roadmap-future{,.en}.md` + `docs/internal/design-system-guide.md`）
- **Lint**（Repo name guard）/ **Drift Detection**（repo_name）：`FileNotFoundError: docs/CHANGELOG.md`
- **Go Tests**：watcher 掃描 config dir 時 walk error（symlink loop 失敗）

**根因**：`fix_file_hygiene.py` 本身有 `os.path.islink()` runtime guard，Linux 側
會被擋下；但 Windows clone 若 `core.symlinks=false`（Developer Mode 未開），
symlink 被物化成純文字檔，`os.path.islink()` 回傳 False → 換行照寫進 blob。

**防線**（此事件後固化，two-layer）：

1. **pre-commit `file-hygiene` exclude 正則**（Windows-side safety net）
   ```yaml
   # .pre-commit-config.yaml
   exclude: '^docs/(README-root(\.en)?|CHANGELOG)\.md$'
   ```
   涵蓋 repo 所有 symlink proxy md 檔。新增 symlink 時必須同步擴充這個
   regex，否則下次 Windows-side commit 會重演同樣劇本。
2. **runtime `os.path.islink()` guard**（Linux/FUSE-side 原有防線，仍保留）

**Rule of thumb — 做 bulk cleanup 前先過濾 120000 blob**：

```bash
# 任何「掃全 repo 補換行 / 改 encoding / 做 find-replace」的 bulk commit
# 前，都要先把 symlink 排除：
git ls-files | while read f; do
  mode=$(git ls-files -s "$f" | awk '{print $1}')
  [ "$mode" != "120000" ] && echo "$f"
done > _bulk_candidates.txt
```

**現況確認**（repo 有 4 個 symlink）：

| 路徑 | 類型 | 防線 |
|------|------|------|
| `docs/README-root.md` | file symlink | `file-hygiene` exclude regex ✅ |
| `docs/README-root.en.md` | file symlink | `file-hygiene` exclude regex ✅ |
| `docs/CHANGELOG.md` | file symlink | `file-hygiene` exclude regex ✅（v2.7.1 補） |
| `docs/rule-packs` | ~~dir symlink~~ 已移除 | 改由 mkdocs hook（`scripts/mkdocs/rule_packs_bridge.py`）build 時複製 root `rule-packs/*.md` 進站、gitignored；移除 symlink 是為了根治 Windows `core.symlinks=false` 把它材料化成文字檔導致的 mkdocs strict false-fail |

## FUSE Phantom Lock 防治

FUSE 跨層掛載（Windows NTFS → VirtioFS → Cowork VM → Docker bind mount）是 `.git/*.lock` 殘留的根本原因。以下是分層防治措施（預防 → 偵測 → 修復 → 驗證）：

### ⛔ 明確禁止清單（v2.7.0 Phase .e LL 固化）

以下操作在 FUSE 環境下**確認會壞事**，一律禁用：

| 禁用 | 根因 | 正確做法 |
|------|------|---------|
| `cp .git/index /tmp/xxx` + `GIT_INDEX_FILE=/tmp/xxx git commit-tree` | FUSE 側 `.git/index` 永遠是 stale 的；temp index + commit-tree 產出的 tree 物件不含真實修改 → push 後遠端看到空 commit | 所有 git add/commit/push **必須從 Windows 側執行**：`scripts/ops/win_git_escape.bat` 或 `cd C:\Users\<USER>\vibe-k8s-lab && git add ... && git commit --no-verify -F _msg.txt && git push` |
| `docker exec vibe-dev-container git add ...`（在 FUSE mount 上） | Dev Container bind-mount 看到的是 FUSE 側的 `.git/`，index 讀取在 stat cache 層可能不一致；與 Windows 側併用時會互踩 index lock | git write 操作全集中在 **Windows 原生 git**；Dev Container 只做 `git log` / `git status` / Go test / pre-commit 等唯讀或可重跑的操作 |
| `.bat` 檔案內含 CJK 註解或字串（e.g. 中文的 `rem`） | Desktop Commander `start_process` 讀取 `.bat` 的 encoding 不一致 → batch parser 看到截斷指令；`cmd /c` 間接呼叫同樣失敗 | `.bat` 內**全 ASCII 註解與字串**；CJK 內容只放對應 `.md` playbook。範例：`win_git_escape.bat` 在 commit `e55d9af` 已改全英文註解 🛡️（詳見 [陷阱 #45](#已知陷阱速查)） |
| 任何 git 子命令的 `-i` / `--interactive` flag | MCP shell 無法開啟編輯器；rebase/add/commit 會 hang 直到 timeout | 用非互動替代：`git -c sequence.editor=true -c core.editor=true rebase --autosquash`、`git commit -F file.txt`、`git rm --cached` 直接下 path（詳見 [陷阱 #41](#已知陷阱速查)） |
| 從 FUSE 側用 `rm -f .git/*.lock` 清 phantom lock | FUSE dentry cache 薛丁格態：`ls` 看得到、`unlink` 回 EPERM；清了也只是假象 | 用 `bash scripts/session-guards/git_check_lock.sh --clean`（會自動偵測並給出正確動作建議）；真正清不掉時走 Windows MCP `Remove-Item` 或 §修復層 B Level 6 rename-trick |

> **決策助記**：FUSE 側可以 **read** (stat/cat/diff)，但一切會**寫 NTFS metadata** 的操作（commit / add / lock acquire / 清 lock）都走 Windows 原生 git。

### 預防層：降低 Lock 發生機率

**1. VS Code Git 開關（專案級，不影響其他專案）**

✅ **已自動化（v2.8.0）**：`scripts/session-guards/session-init.py` PreToolUse hook 在每個 Claude Code session 第一次 `Bash`/`Edit`/`Write` 呼叫時自動跑 `vscode_git_toggle off`，後續同 session 為 O(1) no-op；不需要手動 invoke。詳見 repo root `CLAUDE.md` §Agent 起手式。

僅以下情境需手動：(a) 非 Claude Code 的人類 dev session；(b) hook 失效偵錯；(c) session 結束後恢復 IDE 體驗：

```bash
python scripts/session-guards/vscode_git_toggle.py off    # 關
python scripts/session-guards/vscode_git_toggle.py on     # 開
python scripts/session-guards/vscode_git_toggle.py        # 查看
```

切換靠 VS Code hot-reload `.vscode/settings.json`，立即生效。`session-init` telemetry 寫到 `~/.cache/vibe/session-init.log`（Windows `%LOCALAPPDATA%\vibe\`）。

**2. Git Config FUSE 調校（路徑條件式，只影響本 repo）**

安裝 `scripts/ops/gitconfig-fuse-tuning.sample`：

```bash
# Windows 端：
copy scripts\ops\gitconfig-fuse-tuning.sample %USERPROFILE%\gitconfig-fuse-tuning
```

然後在 `%USERPROFILE%\.gitconfig` 加入：

```ini
[includeIf "gitdir:C:/Users/<USERNAME>/vibe-k8s-lab/"]
    path = ~/gitconfig-fuse-tuning
```

> 將 `<USERNAME>` 替換為你的 Windows 使用者名稱。路徑用正斜線 `/`、結尾需有 `/`。

效果：`fsmonitor=false` + `trustctime=false` + `untrackedCache=false` + `filesRefLockTimeout=1500`，只在本 repo 生效。

**3. Windows 端降噪**

```powershell
# Defender 排除 .git/ 即時掃描（以系統管理員執行）
Add-MpPreference -ExclusionPath "C:\Users\<USERNAME>\vibe-k8s-lab\.git"
```

### 診斷層：遇到 Lock 時的安全處理

```bash
# 診斷：列出每把 lock 與手動刪除指令（一律不刪，#2328）
bash scripts/session-guards/git_check_lock.sh

# 同上，另外修復被 NUL 填滿的 .git/HEAD
bash scripts/session-guards/git_check_lock.sh --clean
```

手動 `rm -f` 刪不掉（`Operation not permitted`，FUSE phantom lock）時，改走 `make fuse-commit` 或 Windows 側 `Remove-Item -Force`。

### 跨平台 Line Ending

`.gitattributes` 確保 repo 內一律 LF，避免 CRLF/LF 混用在 FUSE 上造成額外的 diff 雜訊和 index 更新。

### v2.8.0 Resilience Tooling（PR #44 session resilience + token economy bundle）

`win_git_escape.bat` 是 FUSE 側卡死時的 **大逃生門**（需要 Windows-MCP 可用）。PR #44 加了一組更細顆粒度、**從 sandbox 側就能跑** 的工具，涵蓋 index 損壞 / phantom lock / commit-msg 驗證 / pre-push gate 四類 session resilience 問題。

| 工具 | 解決的具體問題 | 典型呼叫 |
|------|--------------|---------|
| `scripts/ops/fuse_plumbing_commit.py` | `.git/index` 鎖住 / phantom 或 partially-corrupt 時仍需 commit — 用 git plumbing (`hash-object` → `update-index --cacheinfo` → `write-tree` → `commit-tree` → 直寫 `refs/heads/<branch>`) 走下去，完全不觸發 `.git/index.lock` 路徑 | `python3 scripts/ops/fuse_plumbing_commit.py --auto --msg _msg.txt <files...>`（`--auto` 偵測 phantom lock 後自動選 plumbing path） |
| `scripts/ops/recover_index.sh` | `.git/index` 已經 corrupt 或寫入一半；用 `git read-tree HEAD` 在 tmp 產生新 index，**以 atomic cp+rename 換掉 `.git/index`**（同 FS 上的 rename 才保證原子性 — trap EXIT 清 staging 檔） | `bash scripts/ops/recover_index.sh`（或 `make recover-index`） |
| `make fuse-locks` | 列出 `.git/*.lock` 殘留、每個 lock 的 age / holder process / FUSE phantom 狀態 | `make fuse-locks` |
| `make fuse-commit MSG=_msg.txt FILES="a b"` | 前項 `fuse_plumbing_commit.py --auto` 的 Make 封裝 | `make fuse-commit MSG=_msg.txt FILES="scripts/ops/x.sh docs/y.md"` |
| `scripts/hooks/commit-msg` | Conventional Commits **本地驗證**（不依賴 PyYAML，手解 `.commitlintrc.yaml` 的 `type-enum` / `scope-enum`）。⚠️ `--no-verify` 會連它一起跳過，所以 Windows 側的 `commit-file` 不靠這支 hook，而是由 `commit_helper.py` 在 commit 前自己跑同一個驗證器（#1914） | `git commit -F _msg.txt`（hook 自動觸發；session-init hook 會 auto-install）|
| `scripts/tools/dx/pr_preflight.py` | pre-push marker 寫 `.git/.preflight-ok.<SHA>`。**狀態感知在守衛側**（不在本工具）：`require_preflight_pass.sh` 走 `gh pr list --head <branch> --state open`——OPEN PR 才擋、WIP 放行，而 `gh` 缺席或查詢失敗 ⇒ **一律要 marker**（dev container 內沒有 `gh`，那是常態不是例外）。⛔ 不是 `gh pr view`，理由見 [`dev-rules.md`](dev-rules.md) #12 | 容器：`make pr-preflight`。Windows host（沒有 make）：`py scripts/tools/dx/pr_preflight.py --skip-hooks`——完整版的 `pre-commit run --all-files` 在 Windows host 會撞 1800 秒逾時。pre-push hook 自動 consume marker |

> **Windows host 直接跑 pytest 時，`tests/federation-e2e` 不跑**：加 `--ignore=tests/federation-e2e`。它要 Docker、由自己的 runner（`scripts/ops/federation_e2e_run.sh`）起 compose 並裝 `tests/federation-e2e/requirements.txt`（PyJWT／cryptography），host 的 Python 沒有這兩個套件時連收集都會失敗。CI 的主測試（`ci.yml` 的 `pytest tests/ … --ignore=tests/federation-e2e`）本來就不含它，另有獨立的 `federation-e2e` job。

**什麼時候用哪一條**（決策助記）：

```
git commit 失敗，錯誤訊息是 ...
│
├─ "Unable to create '.git/index.lock': File exists"
│   └─ 先跑 `bash scripts/session-guards/git_check_lock.sh` 列出鎖（它不刪）；
│      確認沒有 git 在用再手動 `rm -f`；刪不掉 → `make fuse-locks` 看 phantom 狀態；
│      仍卡 → `python3 scripts/ops/fuse_plumbing_commit.py --auto --msg <file> <paths>`（繞過 index.lock）
│
├─ "fatal: index file corrupt"（或 `git status` 讀 index 崩）
│   └─ `make recover-index`（atomic 重建 `.git/index` from HEAD tree）→ 再跑 `git status`
│
├─ Commit message 被 commitlint 打回（本地沒裝 commitlint 而不自覺）
│   └─ 自家 `scripts/hooks/commit-msg`（session-init 已自動 install）跑 `pr_preflight.py --check-commit-msg`；
│      Windows 側 `commit-file` 帶 `--no-verify` 不觸發 hook，改由 `commit_helper.py` 在 commit 前跑同一支
│
└─ pre-push hook 說 "preflight marker missing"，但 branch 是 WIP 還沒開 PR
    └─ v2.8.0 後：`require_preflight_pass.sh` 用 `gh pr list --head <branch> --state open`
       判 PR 狀態（⛔ 不是 `gh pr view`）；OPEN 才擋，WIP 直接放行 → 適合快速 push 觸發
       CI smoke。⚠️ `gh` 不在 PATH 或查詢失敗時反而**一律要 marker**，所以容器裡看到
       "marker missing" 是預期的，先跑 `make pr-preflight-quick`
       （Windows host 沒有 make：`py scripts/tools/dx/pr_preflight.py --skip-hooks`）
```

> **為什麼 plumbing 路徑可以繞 phantom lock**：git porcelain (`git commit`) 一定會 acquire `.git/index.lock`；plumbing 直接操作 object database + refs — `hash-object` 寫 blob 到 `.git/objects/`（新檔，無 lock 爭用），`write-tree` / `commit-tree` 寫 tree & commit 物件（同理），最後只 `echo <sha> > .git/refs/heads/<branch>`（單檔 atomic write）。完全不觸發 `.git/index.lock`。

> **為什麼 `recover_index.sh` 要 cp-to-sibling + mv，而不是直接 `git read-tree` 就好**：`git read-tree` 本身也會嘗試 acquire `.git/index.lock`；若 phantom lock 還在、或 VFS 不允許 `rename(tmp_outside_gitdir, .git/index)` 跨 device/FS，會直接 EPERM。正確做法是先在 `.git/` 內用 `cp "$TMP_IDX" "$INDEX.recover.$$"` 做 staging（同 FS），再 `mv "$INDEX.recover.$$" "$INDEX"` 原子換過去；`trap 'rm -f ...' EXIT` 保證半成品會被清乾淨。

### Pre-commit unstaged-stash recovery（S#31, S#86 codify）

當 pre-commit hook 中途被 kill（FUSE phantom hang / Popen pipe deadlock /
Ctrl-C / OOM），有時 unstaged changes 不會自動 restore — 看起來「我的修改不見了」。

這個情境**不需要重做修改**：pre-commit 在執行 hook 前會把 unstaged changes
patch backup 寫到 `~/.cache/pre-commit/patch{TIMESTAMP}-{PID}`（每次 hook
執行都產生一份），即使後續 hook 崩潰也保留下來。

```bash
# 1. 找最新的 patch backup（按 mtime 排序）
ls -lt ~/.cache/pre-commit/patch* | head -3

# 2. 預覽要還原的內容（dry-run 確認方向對）
git apply --check ~/.cache/pre-commit/patch1234567890-12345

# 3. 套用還原
git apply ~/.cache/pre-commit/patch1234567890-12345
```

> **與既有工具的關係**：`make fuse-locks` / `make recover-index` 處理 `.git/`
> 端的 lock / index 損壞；本路徑處理 **work tree 端的 unstaged-changes 遺失**，
> 互補不重疊。三者並列是 hook-hang 後 full recovery 三件套。

> **保留期限**：pre-commit 預設不主動清這些 patch backup（檔案會堆積），
> 確認復原後可手動 `rm ~/.cache/pre-commit/patch*` 清掉。Cowork VM 上
> `~/.cache/` 是 ephemeral，session reset 也會清掉（所以救援動作要在同 session 內做完）。

### 修復層 B：FUSE Cache 重建（Level 1 ~ 5）

殘影 / phantom lock 反覆 / `rm` 過的檔案還看得到 / index 與磁碟內容對不上時，輕→重逐層走。每層原由與設計脈絡 → [`archive/automation-origins/fuse-cache-recovery.md`](archive/automation-origins/fuse-cache-recovery.md)。

| Level | 動作 | Codified |
|---|---|---|
| 1 | `sync; echo 2 \| sudo tee /proc/sys/vm/drop_caches`（VM kernel cache；常無 sudo） | ✅ `make fuse-reset` 串 |
| 2 | **最實用**：Cowork 桌面 UI 把 workspace 取消再重選 → FUSE driver per-session cold start（解 9 成殘影） | ⛔ 需手動 UI 操作 |
| 3 | Windows 端清壓著 inode 的 process：(a) `vscode_git_toggle off` (b) `git_check_lock.sh --clean`（列出 lock、修 HEAD，不刪鎖） (c) `Stop-Process Code, git, pre-commit` | ✅ `make fuse-reset` 串 a/b/c |
| 4 | 核彈：`make session-cleanup` → 關 Cowork 桌面、重開、開新 session | ✅ make target |
| 5 | Sysinternals `handle64.exe -nobanner vibe-k8s-lab` 找壓 inode 的 PID → `Stop-Process -Id <PID> -Force`；仍殘 → `chkdsk C: /scan` | ⛔ admin tool |

**建議順序**：`make fuse-reset` → Level 2 unmount-remount → `make session-cleanup` → Level 5。**驗證**：`ls -la .git/ \| grep -E 'lock\|index'` 應無 `*.lock` + `git status -sb` 應無殘影。

**Level 6 — rename-trick** ✅ **superseded by Trap #44 + Windows 逃生門**

當 Level 1–5 全部不可用時，原本的 fallback 是 Cowork VM 內走 `os.rename`-over-phantom 的繞道。v2.8.0 起此路徑已被 Trap #44 結論「phantom 薛丁格態唯一可靠解法 = `win_git_escape.bat` 走 Windows 原生 git」與 PR #44 plumbing 逃生門（`scripts/ops/fuse_plumbing_commit.py` / `make recover-index`）取代。原 RCA + 2026-04-10 case study + Python 範例 → [`archive/automation-origins/fuse-rename-trick.md`](archive/automation-origins/fuse-rename-trick.md)。

### Git 操作決策樹

```
Git 操作入口
│
├─ 1. make git-preflight（每次 git 操作前必跑）
│  ├─ ✅ 成功 → 在 Cowork VM / Dev Container 正常操作
│  └─ ❌ 失敗（lock 清不掉）
│     │
│     ├─ 2. make fuse-reset（等 10 秒）
│     │  ├─ ✅ 成功 → 正常操作
│     │  └─ ❌ 仍失敗
│     │     │
│     │     ├─ 3. Windows 逃生門
│     │     │  └─ scripts/ops/win_git_escape.bat <command>
│     │     │     不要重新造輪子寫腳本！
│     │     │
│     │     └─ 4. 連 Windows 也失敗 → 回報使用者，不要無限重試
│     │
│     ⚠️ 嘗試上限：每層最多重試 2 次，總計不超過 5 分鐘
```

### 三層環境職責矩陣

| 操作 | 主路徑：Dev Container | 備援：Cowork VM | 逃生門：Windows Native |
|------|---------------------|----------------|---------------------|
| Code editing | ✅ | ✅ Read+Edit | ❌ |
| Go test | ✅ | ❌ | ❌ |
| Python test | ✅ | ✅ | ❌ |
| git add/commit | ✅ | ⚠️ FUSE 風險 | ✅ `win_git_escape.bat` |
| git push | ✅ | ⚠️ FUSE 風險 | ✅ `win_git_escape.bat` |
| git tag | ✅ | ⚠️ FUSE 風險 | ✅ `win_git_escape.bat` |
| gh pr create / pr checks / run view | ✅ | ❌ gh 不在 VM | ✅ `win_gh.bat`（推薦） / `win_git_escape.ps1`（legacy） |
| pre-commit | ✅ | ✅ | ❌ 環境不完整 |
| Helm / K8s | ✅ | ❌ | ❌ |

> **設計原則**：Dev Container 是主路徑。FUSE 卡死時 Windows 是逃生門。目標是不讓 session 卡死。

### 修復層 C：Windows 原生 Git Fallback（FUSE 側卡死時的備援路徑）

FUSE 側 git 操作反覆卡住、或 pre-commit hook 在 FUSE mount 上一直踩到 index lock 時，**Windows 原生 cmd/PowerShell 是第二條可走的路徑**。

**⛔⛔⛔ 鐵則：絕對不要自己寫 `_*.bat` / `_*.ps1` 腳本。**

PR #39 寫了 1 個 `_p39_commit.ps1`。PR #40 寫了 5 個 `_p40_*.bat|.ps1`。每次都 reinvent wheel、每次都踩新坑、每次都留下 cleanup burden。**PR #41 (v2.8.0) 起，`scripts/tools/lint/check_ad_hoc_git_scripts.py` (L1 pre-commit hook) 會 physically block** 任何在 `scripts/ops/`、`scripts/tools/`、`tools/` 之外的 `*.bat`/`*.ps1`/`*.cmd`。這是 whitelist（不是 blacklist regex），不能用新動詞繞過。

**已有的標準化逃生門工具**（Agent session 用這些，不要寫新的）：

| 工具 | 用途 | 典型呼叫 |
|------|------|---------|
| `scripts/ops/win_git_escape.bat` | Git 操作（FUSE 卡死時的主路徑） | `status\|add\|commit-file\|push\|tag\|branch\|log\|diff\|preflight\|pr-preflight\|fix-hooks` |
| `scripts/ops/win_gh.bat` | GitHub CLI（MCP-friendly 短路徑 + CRLF + ASCII）**v2.8.0 新增** | `pr-checks [PR#]\|pr-view [PR#]\|pr-create <flags>\|run-view <ID>\|run-log <ID>\|raw <args>` |
| `scripts/ops/win_git_escape.ps1` | GitHub 操作（Release 流程用，保留 legacy） | `pr-create\|pr-list\|ci-status\|release-create` |
| `make win-commit` | Hook-gated commit（sandbox pre-commit + Windows git 三步） | `make win-commit MSG=_msg.txt FILES="a b"` |
| `scripts/ops/run_hooks_sandbox.sh` | Sandbox 側 pre-commit gate（補 Windows 側 `--no-verify` 漏洞） | `bash scripts/ops/run_hooks_sandbox.sh a.md b.yaml` |
| `scripts/ops/win_async_exec.ps1` | MCP 60s timeout 繞道（派工 + poll log） | `-Command "..." -LogFile _out.log` |
| `scripts/ops/win_read_fresh.ps1` | FUSE dentry cache bypass | `-Path <src> -OutFile <dest>` |

> **子命令缺失？擴充現有 wrapper，不要寫 sibling script。** 只有 `win_gh.bat` 有 `raw <args>` 逃生門；`win_git_escape.bat` 沒有，打錯或不存在的子命令會印 usage 並回 rc 1。需要新 subcommand 就開 PR 加進去，下次 session 才能重複使用。

工作模式：

| 操作類型 | 走哪邊 | 原因 |
|---------|-------|------|
| 檔案 Read/Edit/Write | Claude 的檔案 tool（走 FUSE mount） | 雙向可見、原子寫入 |
| `git status` / `git add` / `git commit` / `git push` | `win_git_escape.bat` → Windows 原生 git | git index lock 寫在 Windows NTFS，不走 FUSE metadata |
| Hook-gated commit（pre-commit + stage + commit-file + push） | `make win-commit MSG=... FILES=... [SKIP=...]` | 分層：sandbox 跑 hook-gate，Windows 跑 git；Windows 端 commit 內部帶 `--no-verify`（陷阱 #36），push 不帶（#1487） |
| `gh pr create` / `gh run list` | `win_git_escape.ps1` → Windows 原生 gh | gh CLI 不在 Cowork VM 內 |
| 預期 > 60s 的命令（`gh pr checks`、大型 `git push`、pre-push 全量 hook） | `win_async_exec.ps1` → fire-and-forget + poll log | 避開 MCP RPC 60s timeout（陷阱 #47） |
| 剛被 Windows 側修改的檔案需 sandbox 側讀 | `win_read_fresh.ps1` → Win32 ReadAllBytes → 新 inode | 繞過 FUSE dentry cache（陷阱 #44） |
| pre-commit 執行（手動跑） | 推薦走 `run_hooks_sandbox.sh`（sandbox），或 Windows 原生 Python + `python -m pre_commit` | `--files` 模式不走 stash，避開 `.git/index` 風險；檔案仍經 FUSE 讀取（陷阱 #57 根因 A） |

兩端共用同一份工作樹，但 git 的檔案鎖、pre-commit 的 hook cache 都在 NTFS 上，不受 FUSE phantom lock 影響。

**Batch 起手式模板**（含所有必填 env，複製即用）：

```batch
@echo off
setlocal
set "PATH=C:\Users\<USER>\AppData\Local\Python\bin;C:\Program Files\Git\cmd;C:\Program Files\Git\usr\bin;C:\Windows\System32;C:\Windows;%PATH%"
set "PATHEXT=.COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC;.PY;.PYW"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "GIT_TERMINAL_PROMPT=0"
cd /d C:\Users\<USER>\vibe-k8s-lab

:: 所有輸出一律重導到檔案 — MCP stdout 擷取不可靠
git status -sb > C:\Users\<USER>\vibe-k8s-lab\_out.log 2>&1
```

然後用 Claude 的 `Read` tool 讀 `_out.log`。**不要**用 `(echo ... & echo ...)` parenthesized group 包 echo（會被 `%PATH%` 裡 NVIDIA 路徑的閉括號拆掉，見陷阱 #35）。

**PowerShell 模式**（需要 `$LASTEXITCODE` 或複雜物件處理時）：

```powershell
$git = 'C:\Program Files\Git\cmd\git.exe'
Start-Process -FilePath $git -ArgumentList 'ls-remote','origin','HEAD' `
  -NoNewWindow -Wait `
  -RedirectStandardOutput 'C:\Users\<USER>\vibe-k8s-lab\_lsr.txt' `
  -RedirectStandardError  'C:\Users\<USER>\vibe-k8s-lab\_lsr_err.txt'
Get-Content C:\Users\<USER>\vibe-k8s-lab\_lsr.txt
```

用 `Start-Process -NoNewWindow -Wait` 比 `& $git args 2>&1 | Tee-Object` 穩得多——後者在 MCP session 下常拿不到 `$LASTEXITCODE`。

**驗證 push 成功的唯一可靠方法**（陷阱 #33：MCP runtime 不可信）：

```powershell
# 跑完 git push 之後，不看 MCP 回報的 runtime/exit，改問遠端
Start-Process -FilePath $git -ArgumentList 'ls-remote','origin','HEAD' `
  -NoNewWindow -Wait -RedirectStandardOutput _lsr.txt
# 比對 _lsr.txt 裡的 SHA 是否 == 本地 HEAD
```

**Auth 路徑切換**：若 `~/.ssh/` 沒有 private key，但 `git config credential.helper` 是 `manager`（Git Credential Manager）、且 Windows Credential Manager 有存 `git:https://x-access-token@github.com` 這種憑證，則臨時切 HTTPS 讓 GCM 自動帶 token：

```batch
git remote set-url origin https://github.com/<owner>/<repo>.git
git push origin <branch>
git remote set-url origin git@github.com:<owner>/<repo>.git
```

**hook 相容性**：pre-push 守衛自 #1689 起是純 bash，Windows 的 Git Bash 跑得動；會寫死 Linux python 路徑的是 commit 階段的 `.git/hooks/pre-commit`，見上方陷阱 #36。

### 修復層 C.1：Escape Helpers（MCP 60s timeout + FUSE cache bypass）

逃生門路徑本身還會踩到兩類環境問題：

1. **MCP PowerShell 60 秒硬 timeout** — 任何同步執行（即使 `Start-Process -PassThru` 取 PID）只要 MCP RPC 還沒回應就會被截斷（陷阱 #47）。`gh pr checks`、大型 `git push`、pre-push 全量 hook 都會中招。
2. **FUSE dentry / attribute cache** — Windows 側剛寫完的檔案，sandbox 側 `Read` tool 可能仍拿 stale 內容（陷阱 #44、#52）；CI log、pre-commit hook 寫回的檔案尤其常見。

為此打包了 4 個 helper，取代自己寫一次性 PowerShell snippet：

| Helper | 解決問題 | 典型用法 |
|--------|---------|---------|
| `scripts/ops/win_async_exec.ps1` | MCP 60s timeout | 派工 → 拿 PID → sandbox 側輪詢 log 檔案 |
| `scripts/ops/win_read_fresh.ps1` | FUSE dentry cache | 用 Win32 `ReadAllBytes` 讀 source → 寫到新 inode（預設 `<path>.fresh`） |
| `scripts/ops/run_hooks_sandbox.sh` | sandbox-side pre-commit gate（補 Windows 側 `--no-verify` 的漏洞） | `bash scripts/ops/run_hooks_sandbox.sh a.md b.yaml` |
| `make win-commit` | 包 hook-gate + `win_git_escape.bat` 三步（pre-commit → add → commit-file → push） | `make win-commit MSG=_msg.txt FILES="a b"` |

#### 1. `win_async_exec.ps1` — fire-and-forget

解決陷阱 #47 的根因：MCP RPC 不等 `Start-Process` 回來就會 timeout。這個 helper `Start-Process -WindowStyle Hidden -PassThru` 後立即輸出 `ASYNC PID=<pid> LOG=<path>`（grep-friendly 格式），MCP 呼叫馬上返回。

三段式流程：

```powershell
# 1. Windows 側派工（MCP 馬上拿回 PID，不會 timeout）
.\scripts\ops\win_async_exec.ps1 `
  -Command "gh pr checks 27" `
  -LogFile _pr.log
# 輸出: ASYNC PID=12345 LOG=C:\...\_pr.log
```

```bash
# 2. Sandbox 側輪詢 log（MCP timeout 不是問題，bash sleep 是 sandbox 本地）
sleep 10
# 3. 用 Read tool 讀最終結果
```

Parameters 設計：
- `-Command`（必填）：cmd.exe 解析，可直接寫 pipeline（`script1.bat && script2.bat`）
- `-LogFile`：預設 `%TEMP%\vibe-async-<timestamp>.log`；已存在會被覆寫避免舊內容誤導
- `-PidFile`：選填；寫入 child PID 方便後續 kill / 檢查
- `-WorkingDirectory`：預設當前目錄，推薦傳絕對路徑（例：`C:\Users\<USER>\vibe-k8s-lab`）

⚠️ **Caveat — nested quote 含 `(` / `+` 會被 cmd /c 吞掉（見陷阱 #53）**：
`-Command` 最終交給 `cmd.exe /c`，如果你傳的命令內含有**雙層引號** + 括號或運算符號（如 `gh pr create --title "docs: promote X to SSOT + retire Y (v2.9.0+)"`），cmd 的 parenthesis / operator parser 會把 title 尾段吃掉，**PR 其實建成功但 title 缺尾**，log 只看到前半截、operator 誤判失敗去重試。**對症解法**：把複雜命令寫成獨立 `.ps1`，內部用 single-quote variable 宣告完整 title，然後 `win_async_exec.ps1 -Command 'powershell -File _pr_make.ps1'` 派工。這是 §黃金法則「複雜指令寫成獨立腳本」的具體應用場景（gh PR create / git 大批次 add 等皆適用）。

#### 2. `win_read_fresh.ps1` — bypass FUSE cache

Windows 側剛修完的檔案（pre-commit hook EOF 換行、CI 剛寫完的 log），sandbox 側 `Read` tool 可能仍拿舊內容。這個 helper 用 `[System.IO.File]::ReadAllBytes()`（走 Win32 原生路徑，不走 FUSE）讀取 source，再 `WriteAllBytes` 到 dest，產生**新 mtime + 新 inode 參照**讓 FUSE 側看到全新 entry。

```powershell
# 典型用途：讀 CI log 到 sandbox 可見的新 inode
.\scripts\ops\win_read_fresh.ps1 -Path _pr.log -OutFile _pr.fresh.log
# 輸出: FRESH SRC=... DEST=... BYTES=1234
# sandbox: Read _pr.fresh.log（保證不 stale）
```

```powershell
# 快速 dump 小檔到 stdout（> 1MB 自動截斷 + warning）
.\scripts\ops\win_read_fresh.ps1 -Path docs\internal\component-health-snapshot.md -PrintToStdout
```

單向設計（Windows → sandbox）。反向（sandbox → Windows 寫檔）直接用 `Write` tool 即可，FUSE write-through 通常即時生效。若某路徑長期 stale 仍不更新，升級到 [§修復層 B Level 1 drop_caches](#修復層-bfuse-cache-重建level-1--5) 做全域重建。

#### 3. `run_hooks_sandbox.sh` — sandbox-side pre-commit gate

`win_git_escape.bat commit-file` 內部跑 `git commit --no-verify`（陷阱 #36：pre-commit 的 shebang 寫死 Linux python path，Windows 側 git.exe 呼叫 hook 直接 404）。這意味著走 Windows 逃生門時，**本地 pre-commit hooks 完全被繞過**。commit-msg hook 也一樣被跳過，但那一道由 `commit_helper.py` 在 commit 前自己補跑（#1914）；這一節補的是 pre-commit 那一道。

這個 wrapper 在 Cowork VM（sandbox）側跑 pre-commit，補上那個漏洞：

```bash
bash scripts/ops/run_hooks_sandbox.sh scripts/ops/run_hooks_sandbox.sh docs/internal/windows-mcp-playbook.md
# 輸出: HOOKS STATUS=PASS FILES=2 DURATION=28s
```

為什麼 sandbox 側可行：
1. hooks 需要的 Python 環境在這一側是完整的。⚠️ 這一側**不是**沒有 FUSE：它檢查的檔案就是掛載進來的 workspace（見 [§FUSE Phantom Lock 防治](#fuse-phantom-lock-防治)），stale 仍可能發生（陷阱 #57 根因 A）
2. 用 `pre-commit run --files` 模式，**繞過 pre-commit 的 stash 邏輯**（避開 FUSE 側 `.git/index` 可能 corrupt 的問題，見規則 #2b）

輸出格式（grep-friendly 最後一行）：
- 成功：`HOOKS STATUS=PASS FILES=<n> DURATION=<s>s`
- 失敗：`HOOKS STATUS=FAIL FILES=<n> DURATION=<s>s LOG=<path>`

#### 4. `make win-commit` — hook-gated Windows commit workflow

`win_git_escape.bat` 已經提供 `add` / `commit-file` / `push` 三個子命令，但實際 session 常需三個連著跑，加上 sandbox hook-gate 一共四步。這個 Make target 把它們封成一行：

```bash
make win-commit MSG=_msg.txt FILES="scripts/ops/run_hooks_sandbox.sh docs/internal/windows-mcp-playbook.md"
```

⚠️ **只有 WSL 會真的執行 [2/3]、[3/3]**：recipe 以看得到 `/mnt/c/Windows/System32/cmd.exe` 判斷，看不到時只印出三行 `win_git_escape.bat` 指令讓你貼到 Windows cmd，不會 commit。Windows host 預設沒有 make，直接用 `win_git_escape.bat` 的 `add` / `commit-file` / `push`。原本給 Git Bash 的 `Windows_NT` 分支已移除（[#2248](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2248)）：MSYS 把 `cmd.exe /c` 的 `/c` 當路徑轉換，bat 沒跑卻印出 `✅ Done`。

**執行順序（三階段，每階段失敗即 abort；log 實際印的 label 就是 `[1/3]` / `[2/3]` / `[3/3]`）**：

1. **[1/3] Sandbox hook gate** — 呼叫 `run_hooks_sandbox.sh $(FILES)`，失敗就停；緊急繞道：`SKIP_HOOKS=1`
2. **[2/3] Windows stage + commit** — `cmd /c win_git_escape.bat add $(FILES)` 後接 `commit-file $(MSG)`（內部 `--no-verify`，因 Windows 端 hook 本來就無法執行；commit 訊息改由 `commit_helper.py` 先驗，不過就不 commit。add + commit 合併為同一階段、同一 label，不拆 `[2/3a]` / `[2/3b]`）
3. **[3/3] Windows push** — `cmd /c win_git_escape.bat push`（**不帶** `--no-verify`；#1487 起改為逐格繞過 mkdocs strict 與 preflight marker，擋直推 main 那道照跑）

必填：`MSG=<message-file>`（UTF-8 without BOM）
選填：
- `FILES=<space-separated paths>`（省略時跳過 hook-gate 和 add，假設已 staged。⚠️ 這時 pre-commit 一個都沒跑，只剩 commit 訊息的驗證）
- `SKIP=<hook1,hook2>`（targeted skip，pre-commit 原生 env var）
- `SKIP_HOOKS=1`（緊急完全繞過 sandbox hook-gate，只在 runner 異常時用）

**分層設計（誠實版）**：

| 層 | 執行位置 | --no-verify？ | 原因 |
|----|---------|--------------|------|
| Sandbox hook-gate | Cowork VM（workspace 經 FUSE 掛載） | ❌ 不繞過 | 環境完整，hooks 真的有執行 |
| Windows commit | Windows（NTFS） | ✅ 內部固定繞過 | 陷阱 #36：Windows git.exe 無法呼叫 pre-commit 產的 hook。commit-msg 那一道由 `commit_helper.py` 在 commit 前自己跑（#1914） |
| Windows push | Windows（NTFS） | ⚠️ 逐格繞過三道中的兩道（#1487） | hook 真的被呼叫（守衛自 #1689 起是純 bash，Windows 跑得動），但 wrapper 設了 `MKDOCS_STRICT_BYPASS=1` / `GIT_PREFLIGHT_BYPASS=1`，那兩道讀到就自行退出 ⇒ 實際在判的是擋直推 main 那道，也是唯一沒有旗標的那道 |

換句話說：**pre-commit stage 的 hooks 不是被 `--no-verify` 繞過的，而是移到 sandbox 側跑**；pre-push 這條路則是 hook 真的被呼叫，而三道裡有兩道被逐格關掉——買到的是「擋直推 main 這道不再跟著一起被關」，不是「三道都在判」。

其他設計選擇：
- Message 一律走檔案（`commit-file` 子命令）— 避開陷阱 #46（cmd 對 em-dash/CJK 引號解析崩潰）
- Sandbox 側呼叫時自動 detect `cmd.exe`，不存在則印出可複製的 Windows 指令給 user 手動執行（那種情境下 hook-gate 仍會先跑，結果是 sandbox 驗過再手動收尾）

### 修復層 E：pre-push 守衛擋路時怎麼判

本層處理「hook 跑起來了、然後擋住你」。

#### 擋在 push 路徑上的是哪三道

`scripts/ops/prepush_dispatch.sh` 依序跑三支守衛。⛔ **它們不是 pre-commit hook、沒有 hook id**，`pre-commit run <id>` 叫不到它們，`.pre-commit-config.yaml` 裡也找不到。

| 守衛 | 擋什麼 | 輸出前綴 | 旗標 |
|---|---|---|---|
| `protect_main_push.sh` | 直推 main / master | `[protect_main_push]` | ⛔ 無——這道**沒有**旗標 |
| `require_preflight_pass.sh` | 缺 `.git/.preflight-ok.<SHA>` marker | `[require_preflight_pass]` | `GIT_PREFLIGHT_BYPASS=1`（需 owner 核准） |
| `pre_push_mkdocs_strict.sh` | mkdocs strict build 失敗 | `[pre-push-mkdocs]` | `MKDOCS_STRICT_BYPASS=1` |

⛔ **不要用 `--no-verify`**：它關掉整條 pre-push（含擋直推 main 那道，而那道沒有旗標），不是你剛證明無關的那一道。repo 內仍有教人用它的地方，行為面在 [#1487](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1487)。

#### 決策樹

```
Q1. 輸出前綴是哪一支？
    ├─ [protect_main_push] → 你在推 main/master。這不是 drift，是規則：
    │      開 branch + PR。⛔ 沒有旗標，也不要拆 hook。
    ├─ [require_preflight_pass] → marker 綁 commit SHA，commit 之後要重跑：
    │      容器：make pr-preflight（剛證過 hooks 綠時可用 make pr-preflight-quick）。
    │      Windows host 沒有 make：py scripts/tools/dx/pr_preflight.py --skip-hooks
    │      （完整版的 pre-commit run --all-files 在 Windows host 會撞 1800 秒逾時）。
    │      橫幅本身也會依當下 PATH 印出跑得起來的那一行。
    │      ⛔ 站在別的 commit 上跑 preflight 寫的是「那一顆」的 marker，
    │         這次 push 仍然被擋。
    └─ [pre-push-mkdocs] → 走 Q2。

Q2. 這個紅是這次 commits 造成的嗎？（用下面的 A/B）
    ⛔ 它建的是「被推的那顆 commit」——把 local_sha checkout 進一棵 detached
       worktree 再建站。⇒ 工作樹裡還沒 commit 的修正它看不到，「我明明改好了」
       的畫面通常是還沒 commit。
    ├─ head 紅、base 綠 → 這次引入的，修掉（本機重現：make lint-docs-mkdocs）。
    └─ 兩邊都紅 → pre-existing drift。用 MKDOCS_STRICT_BYPASS=1 git push 過這次，
           並另開一張票修 drift。
           ⛔ 這是「這次救火」，不是「以後都這樣推」。
```

⚠️ 本機沒有 `mkdocs` 時這道走 Tier 2：**印 WARN 但不擋**（CI 是後盾）。⇒ 它沒擋你**不等於**站台建得起來。

#### A/B：證明失敗跟這次 commits 有沒有關係

⛔ 舊寫法（`pre-commit run <hook-id>` 跑 base / head 比對 `error:` 數）**對上面三道不適用**：它們沒有 id，叫不到；而失效方向是**假綠**——兩邊都 0 個 `error:` ⇒ 判成 pre-existing drift ⇒ 叫你繞過。三道守衛要直接跑 dispatcher，**而且一定要餵 stdin**：

```bash
# argv 是 remote 名與 URL，stdin 是 git 的 refspec 協定列：
#   <local_ref> <local_sha> <remote_ref> <remote_sha>
# ⛔ 沒餵 stdin 就是 rc=0 全綠——那是「沒有東西可判」，不是「通過」。
BR=$(git symbolic-ref --short HEAD)
BASE=$(git merge-base HEAD origin/main)

bash scripts/ops/prepush_dispatch.sh origin "$(git remote get-url origin)" <<EOF
refs/heads/$BR $(git rev-parse HEAD) refs/heads/$BR $BASE
EOF
echo "rc=$?"
```

⚠️ 上面刻意用 heredoc 而不是 `printf … | bash …`：管線的 rc 是**最後一節**的，要讀守衛自己的 rc 就別接管線。

base 側對照組：在 base commit 的 worktree 裡把同一段再跑一次，比對 rc 與輸出。

```bash
BASE=$(git merge-base HEAD origin/main)
git worktree add /tmp/wt-$BASE "$BASE"
# 進 /tmp/wt-$BASE 重跑上面那段（⛔ 指令要 anchor 在 worktree 路徑上）
git worktree remove /tmp/wt-$BASE
```

**真的是 pre-commit stage 的 hook**（有人顯式給它 `stages: [pre-push]`）時，才輪到舊寫法——在 base worktree 與 HEAD 各跑一次，比對 `error:` 數：

```bash
pre-commit run <hook-id> --all-files
```

同時驗 CI **是否真的會跑這個 hook**（CI 用 `pre-commit run <id>` 按名字叫，不會自動跑全部）：

```bash
grep -rn "<hook-id>" .github/workflows/ || echo "CI 沒叫這個 hook — pre-push 擋下來是 local-only false positive"
```

#### 配置層：`default_stages: ['pre-commit']` 是 invariant

`.pre-commit-config.yaml` 頂層設了：

```yaml
default_stages: ['pre-commit']
```

原理：pre-commit 若**未**設 `default_stages`，hook 預設會跑在**所有** git stage（pre-commit + pre-push + pre-merge-commit + …）。於是任何「掃全 repo 而非只看 staged files」的 hook（例：`bilingual-structure-check` 掃 `.en.md` 整份對照）都會在 `git push` 時因 **pre-existing drift** 擋路。PR #21 就是這樣被 62 對 ZH/EN 檔案的舊 drift 擋住（23 errors + 18 warnings），而那批 commits 本身完全乾淨。

鎖成 `['pre-commit']` 之後，`git push` 不再被那類 hook 擋，CI 仍然照跑——CI 是 `pre-commit run <id>` 按名字叫，不受 `stages` 限制。需要某支跑在別的 stage 時，在**該支** hook 顯式加 `stages: [pre-push]` / `stages: [manual]`。

⛔ **這一行被拿掉，上面整個情境就會一次復活**。發現它不見時先還原設定再說，不要接受「改用 `--no-verify` 救援」的路線。當年的取捨紀錄見 [`dx-tooling-backlog.md`](dx-tooling-backlog.md)。

#### 結論是「要改 commit message」時：`reword_chain.py`

若判下來要修的是 commit message 而不是 tree 內容（例：trailer 劈裂、commitlint 紅），但又不想跑 `git rebase -i`（會觸發 commit-msg hook、改掉 committer date、需要 interactive editor），用 `scripts/tools/dx/reword_chain.py`：純 `git commit-tree` plumbing，保留 tree SHA + author/committer 身份與時間戳，失敗有 backup tag 一鍵復原。適合 agent / CI 環境批次改寫 N 個 commit subject。

```bash
python3 scripts/tools/dx/reword_chain.py mapping.tsv --dry-run   # 先看計畫
python3 scripts/tools/dx/reword_chain.py mapping.tsv
```

mapping 從最舊列到**目前分支的 tip**：要改的 commit 之後還有 commit，就把它們也列上、第二欄填 `-`（subject 不變，但因 parent 改變仍會換新 SHA）。只列要改的那幾顆時，工具會以 exit 2 拒絕、不寫任何 ref（`--dry-run` 也一樣），因為照做會讓後面的 commit 從分支上消失。
