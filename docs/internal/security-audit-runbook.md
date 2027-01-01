---
title: "CVE 處理 Runbook"
tags: [documentation, security, governance]
audience: [maintainer, ai-agent]
verified-at: 2026-06-09
lang: zh
---
# CVE 處理 Runbook

給處理已知漏洞（CVE）的維護者與 AI agent：掃描報出漏洞時，怎麼判斷、怎麼修、什麼時候可以豁免。

多數掃描已經自動跑。你要做的通常只有一件事：看追蹤 issue，判斷可不可達，開一支 PR 升版。

| 我要做什麼 | 看哪裡 |
|---|---|
| 夜掃開了 issue | [先看是哪一桶](#先看是哪一桶) |
| 判斷這個 CVE 要不要緊 | [可達性判斷](#可達性判斷) |
| 修掉它 | [修正的順序](#修正的順序)、[開 PR](#開-pr) |
| 真的修不掉，要豁免 | [豁免](#豁免) |
| 準備發版 | [發版前](#發版前) |
| PR 的 CodeQL 因誤報而紅 | [CodeQL 誤報](#codeql-誤報) |
| 手動做一次完整盤點 | [手動盤點](#手動盤點) |

## 先看是哪一桶

夜掃把結果分成四個追蹤 issue，**依「誰能動手」分**。每個 issue 內文都附當下的處理方向，以它為準。

| Label | 掃什麼 | 處理方向 |
|---|---|---|
| `nightly-cve` | 我們自己 build 的映像 | 重新 build，或升 base image、toolchain、相依套件 |
| `nightly-cve-thirdparty` | 我們部署、但不是我們 build 的映像 | 換 digest、升 patch tag、換 registry，或換成有人維護的替代品 |
| `nightly-cve-delivered` | `da-tools init` 寫進**客戶** repo 的映像 | 改預設值只影響之後產生的專案；既有客戶要自己改或重跑 init |
| `nightly-cve-deps` | `go.mod`、`package-lock.json`、pip 清單 | 升版。改到清單的 PR 另由 `Dependency Vulnerability Gate` 擋 |

- 映像清單在 `.github/workflows/nightly-image-scan.yaml` 的 matrix，相依清單在 `scripts/tools/dx/scan_dep_manifests.py`。
- issue 每晚靜默更新，只有出現**新的** CVE 或更多映像掃不到才留言；全部清掉會自動關閉。
- `nightly-cve-delivered` 留言「unresolvable」表示客戶會拉不到映像，要優先處理（常見原因是映像的套件還沒設成公開，或文件寫了還沒發布的版號）。

夜掃與 PR 掃描都不擋發布。真正會擋的是 `release.yaml`：發布前對每個平台掃一次，有可修的 HIGH／CRITICAL 就什麼都不發布。

## 可達性判斷

掃描報出的不等於真的會被攻擊。逐項判斷，並把**驗證方法**寫下來。

| 可以降級的理由 | 例子 | 怎麼驗證 |
|---|---|---|
| 平台不符 | 只影響 32-bit 或 BSD | 我們只出 linux/amd64 與 linux/arm64 |
| 功能沒用到 | 沒有 PostgreSQL 資料來源時的 pgx；靜態檔伺服器裡的圖片解碼庫 | 看實際設定檔，不要憑印象 |
| 執行檔裡沒有那段程式碼 | 編譯時已被移除的套件 | `govulncheck` binary 模式，加上符號檢查 |

PR 或 issue 裡用這個格式：

```markdown
| CVE | 嚴重度與類型 | 在我們的部署可達嗎？ |
|---|---|---|
| CVE-XXXX-NNNN | CRITICAL — auth bypass | ✅ 對外 Ingress |
| CVE-XXXX-NNNN | CRITICAL — pgx memory safety | ❌ 沒有 PostgreSQL 資料來源（configmap-grafana.yaml） |
```

⚠️ `govulncheck` 沒有輸出不算證據。漏洞資料庫還沒收錄時，它也會是乾淨的。

### 自己 build 的映像要掃 build 出來的結果

掃 base image 的 tag 會高估：我們的 Dockerfile 可能已經升級或移除有問題的套件。

```bash
bash scripts/ops/install_tool.sh trivy            # 裝 CI 同版
docker build -t da-portal-test -f components/da-portal/Dockerfile .
trivy image --severity HIGH,CRITICAL --ignore-unfixed da-portal-test
```

結果乾淨就不必為了數字改 Dockerfile，附上掃描輸出關掉 issue。第三方映像才直接掃 tag。

## 修正的順序

1. **先掃升級目標**，確認升上去真的會少，再決定升到哪一版。
2. 可修的 HIGH／CRITICAL 一律升版，不用豁免過關。
3. 同一個元件在 Helm chart 與 `k8s/` 都有釘版時，用同一支 PR 對齊到同一版。
4. 兩個漏洞要改同一個檔時，合併成一支 PR。
5. 上游還沒有修正版的，留在追蹤 issue 由夜掃持續看，不必另開長期 issue。

第三方映像依序檢查：同一個 tag 是否重建過（換 digest）→ 有沒有更新的 patch 版（Renovate 每週才跑一次）→ 上游是否改發到別的 registry → 換成有人維護的替代品。跳大版之前，先確認那個大版真的有修。

### 開 PR

| 項目 | 規則 |
|---|---|
| 標題 | `chore(audit): bump <image> <old> -> <new> (<原因>)`。scope 用 `audit`，`security` 不在允許清單 |
| Labels | `security`、`deps`，加上一個優先級 |
| CHANGELOG | `changelog.d/` 片段，`section: Security`，寫清掉哪些 CVE、升級前後的掃描數字、可達性 |
| 內文 | 上面的可達性表 |

優先級：

- **P0**：可達的遠端執行、認證繞過，或對外服務。
- **P1**：可達的阻斷服務、供應鏈風險、已停止維護。
- **P2**：不容易觸及、要先驗證，或在等上游。

要改寫已推送的分支歷史（force-push）時，先告知指令內容，取得 owner 對**該 PR** 的明確同意。

## 豁免

只有「我們動不了」的漏洞才豁免，例如包在上游執行檔裡、上游還沒出修正版。

修正只是換一版 Go 或 `golang.org/x/*` 時，可以改成自己重編同一版：`components/da-tools/app/rebuilt/` 目前這樣編 amtool 與 promtool。上游出了修好的版本就拿掉，條件與做法在該目錄 `build.sh` 檔頭。

- 登記位置：自建映像在 `components/<image>/.trivyignore.yaml`；第三方在 `.github/trivy-waivers/<映像>/.trivyignore.yaml`。
- 證據要求、必填欄位與理由等級，寫在 `components/da-tools/.trivyignore.yaml` 的檔頭；測試會檢查。
- 查證結果是「碰得到」的漏洞，只有 owner 能接受風險（`risk_accepted`），說明裡要寫接受日期。
- 每筆都有到期日。到期或升級該執行檔時要重新驗證。
- 掃描沒報出來的東西不要預先登記。

## 發版前

發布流程會掃描每個要發布的映像，有可修的 HIGH／CRITICAL 就停在那裡，什麼都不發布。想提早知道：看 `nightly-cve` issue 有沒有關閉，或看最近一次每週演練。被擋下時的處理見[失敗了怎麼辦](github-release-playbook.md#失敗了怎麼辦)。

只隨 chart 出貨、不單獨發布的映像（例如 `federation-audit-sidecar`）不經過 `release.yaml` 的掃描，只有夜掃、PR 掃描與 `make trivy-scan-all` 會看到。

重大漏洞公告當天也要主動查一次：對受影響的映像手動觸發 `nightly-image-scan.yaml` 或本地掃描，不必等夜掃。

## CodeQL 誤報

要關的是 **PR head 上的那一筆** alert，不是 `main` 上的舊的。程式碼搬了位置就會產生新的一筆。

```bash
gh api 'repos/<owner>/<repo>/code-scanning/alerts?ref=refs/pull/<N>/head&state=open'
gh api -X PATCH repos/<owner>/<repo>/code-scanning/alerts/<alert> \
  -f state=dismissed -f dismissed_reason='false positive' -f dismissed_comment='<理由>'
```

- `dismissed_reason` 只收 `false positive`、`won't fix`、`used in tests`。
- `dismissed_comment` 最多 280 字元，超過回 422。
- 關對之後 check 會自己重新評估，不用再推 commit。它也不能用 `gh run rerun`。

## 手動盤點

自動掃描涵蓋不到的面（GitHub Actions、pre-commit hook、測試用的 compose）要手動看時：

```bash
grep -rn "^FROM " components/ helm/ tests/ try-local/ --include="Dockerfile*"     # base image
grep -rnE "image:.*:" k8s/ --include="*.yaml"                                     # k8s manifest
grep -rnE "(repository|tag):" helm/ --include="*.yaml"                            # Helm values
grep -rnE "image:.*:" tests/ try-local/ --include="docker-compose*.y*ml"          # compose
grep -rnE "uses:" .github/                                                        # GitHub Actions
grep -E "^ +rev:" .pre-commit-config.yaml                                         # pre-commit
```

有多個項目要修時，開一個總 issue 加一項一個子 issue；只有一兩項就直接開 PR。整個元件的攻防稽核是另一件事，不在本頁範圍。
