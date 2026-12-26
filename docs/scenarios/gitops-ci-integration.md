---
title: "場景：GitOps CI/CD 整合指南"
tags: [scenario, gitops, ci-cd, adoption]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# 場景：GitOps CI/CD 整合指南

> **Language / 語言：** **中文 (Current)** | [English](./gitops-ci-integration.en.md)

> **v2.9.0** | 相關文件：[`architecture-and-design.md`](../architecture-and-design.md)、[`for-platform-engineers.md`](../getting-started/for-platform-engineers.md)、[`cli-reference.md`](../cli-reference.md) · 互動工具：[CI/CD Setup Wizard](../assets/jsx-loader.html?component=../interactive/tools/cicd-setup-wizard.jsx)

## 概述

本指南說明如何將 Dynamic Alerting 平台整合到你的既有 CI/CD 流程中。涵蓋從零開始的完整路徑：

- **快速初始化**：`da-tools init` 一鍵產生所有整合檔案
- **三階段 Pipeline**：Validate → Generate → Apply（GitHub Actions；GitLab 為 Validate → Apply 兩階段，見 §1）
- **部署模式**：`--deploy kustomize`、`--deploy helm`，加上你自己接的 ArgoCD（指向 kustomize 樹）。GitOps Native（git-sync sidecar）暫不支援，見 §3.4
- **兩大 CI 平台**：GitHub Actions、GitLab CI

## 前置條件

- 一個可以放 threshold YAML 配置的 Git 倉庫
- 可以拉取 `ghcr.io/vencil/da-tools` Docker image 的 CI 環境
- 目標 Kubernetes 叢集中已部署 Prometheus + Alertmanager
- （推薦）已部署 threshold-exporter（[Helm chart](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/threshold-exporter)）

## Docker 使用模式

--8<-- "docs/includes/docker-usage-pattern.md"

> 取得映像的完整方式（含 air-gapped `docker load`）見
> [Migration Toolkit 安裝指南](../migration-toolkit-installation.md)。

⚠️ **有一件事不是掛載造成的，換掛法也不會好**：§2.3 那類 `generate-routes ... -o .output/xxx.yaml
--validate` 在 v2.10.0 之前**會印 `OK: all configs valid` 並 exit 0，而 `-o` 指定的檔案不會出現**——
`--validate` 在用到 `-o` 之前就結束了（[#1423](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1423)）。
**v2.10.0 起這個組合直接被拒絕：結束碼 2，訊息點名 `-o` 與 `--validate` 並給出補救**
（[#1650](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1650)）。拿掉 `--validate`
之後，`.output/` 目錄不存在同樣是結束碼 2 加一行指名 `-o` 的訊息，在那之前是未攔的
`FileNotFoundError` traceback 加結束碼 1
（[#1617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1617)）。⚠️ 若你的 CI 靠
grep `FileNotFoundError` 判斷這一格，那個字串不會再出現。工具仍然不會自己建目錄：要拿到檔案就先
`mkdir -p .output` 並且不要同時給 `--validate`。

## 1. 快速初始化

### 1.1 Using da-tools init

最快的方式是執行 `da-tools init`，它會在你的 repo 中自動產生完整的整合骨架。

**互動模式（推薦）：**

```bash
# 使用 Docker 執行（無需安裝）
docker run --rm -it \
  --user $(id -u):$(id -g) \
  -v $(pwd):/workspace -w /workspace \
  ghcr.io/vencil/da-tools:latest \
  init
```

CLI 會引導你選擇：CI/CD 平台、部署方式、Rule Pack 組合、租戶名稱。

**產生的設定固定 da-tools 版本**：GitHub workflow 的 `env`、GitLab 的 `variables` 與 `.pre-commit-config.da.yaml` 裡的 `DA_TOOLS_IMAGE`，預設是**執行 `init` 的那一版** da-tools 的版號 tag（`ghcr.io/vencil/da-tools:v<版號>`），不是 `:latest`——同一個 commit 在你的 CI 永遠用同一版產生器判定，也才能和 tenant-api chart 固定的 da-tools 版本對齊（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §6）。只升映像時，直接改產生物裡那一行 `DA_TOOLS_IMAGE`（建議做法）；對已初始化的專案重跑 `init` 會被拒絕，除非帶 `--force`，而 `--force` 會覆寫你改過的檔案（會在摘要逐一點名；先用不需 `--force` 的 `--dry-run` 看哪些被改過；產生時要指定別的映像就帶 `--da-tools-image`）。⚠️ v2.9.0 映像的 `init` 仍寫 `:latest`，下一版映像起才固定版號。 <!-- image-caveat: v2.9.0 -->

**非互動模式（CI 友好）：**

```bash
da-tools init \
  --ci both \
  --tenants prod-mariadb,prod-redis \
  --rule-packs mariadb,redis,kubernetes \
  --deploy kustomize \
  --non-interactive
```

### 1.2 產出的檔案結構

```
your-repo/
├── conf.d/
│   ├── _defaults.yaml           # 平台層設定（閾值內建在讀取端，這裡只放覆寫與退出）
│   ├── prod-mariadb.yaml        # 租戶 A 覆寫
│   └── prod-redis.yaml          # 租戶 B 覆寫
├── .github/workflows/
│   └── dynamic-alerting.yaml    # GitHub Actions pipeline
├── .gitlab-ci.d/
│   └── dynamic-alerting.yml     # GitLab CI pipeline（真正的 stages / jobs）
├── .gitlab-ci.yml               # GitLab 根 pipeline 外殼（只有一行 include）
├── environments/prod/
│   └── values.yaml              # 其他 chart 設定（不放租戶設定）
├── kustomize/
│   ├── base/
│   │   ├── kustomization.yaml   # resources：rendered/ 的分片與自訂告警規則
│   │   ├── README.md
│   │   └── rendered/            # conf.d 切成的 ConfigMap 分片，提交進 repo（§3.1）
│   │       ├── configmaps.yaml
│   │       ├── custom-alert-rules.yaml  # 自訂告警的 Prometheus 規則（§3.1）
│   │       └── values.yaml      # 分片名稱清單，給 chart 的 thresholdConfig.configMaps
│   └── overlays/
│       ├── dev/
│       └── prod/
├── .pre-commit-config.da.yaml   # Pre-commit hooks 片段
└── .da-init.yaml                # 初始化標記＋檔案清冊（init 產生的檔與其 sha256；存在時再跑 init 會被擋，除非加 --force）
```

⚠️ **在已有 `conf.d/` 的 repo 上**：上圖是全新 repo 的樣子。可能已由你既有檔案宣告的租戶（依內容判斷，刻意寬鬆——`db-c.yml`、`DB-C.YAML`、多租戶檔、子目錄都算）與其他拼法的根 defaults（如 `_defaults.yml`），init 不會再產生 `<tenant>.yaml`／`_defaults.yaml`，會跳過並列出；init 不檢查 exporter 能否讀取那些檔，請用 `da-tools guard defaults-impact` 對你的 conf.d 確認（用法見下方連結）。init 自己的檔案已與具體提到同一租戶的檔並存時則拒絕（rc 1、不寫任何檔案）。詳見 [CLI 參考 `init`](../cli-reference.md#init)。

#### GitLab 為什麼是兩個檔案

GitHub Actions 會自動載入 `.github/workflows/` 底下**所有** workflow，所以那一份
檔案放好就會跑。GitLab 不是：一個專案只會自動載入**根目錄的 `.gitlab-ci.yml`**
這一個路徑，其他位置的 pipeline 檔案在被 `include:` 之前完全不會執行——而且不會
有任何錯誤訊息，因為對 GitLab 來說那只是一個普通檔案。

所以 `da-tools init` 會多產生一份根目錄外殼，內容就只有這樣：

```yaml
# .gitlab-ci.yml
include:
  - local: .gitlab-ci.d/dynamic-alerting.yml
```

被 `include:` 進來的檔案裡的 `stages:` 與 `variables:` 會併入這條 pipeline，所以
外殼不需要重述任何東西。真正的 pipeline 仍然留在 `.gitlab-ci.d/`，方便你把它跟
自己的 CI 設定分開管理、也方便日後升級時整份覆蓋。

**如果你的 repo 已經有根目錄 `.gitlab-ci.yml`**：`da-tools init` **不會**改動它
（覆寫會刪掉你所有的 job，而在一份沒被解析過的 YAML 後面追加內容同樣不安全）。
它會在結束訊息裡把該貼的內容印出來，請自行貼進你既有的 `.gitlab-ci.yml`。
沒貼的話，產生出來的 pipeline 檔案語法完全正確，但一次也不會執行。

⚠️ **請照工具實際印出來的那一段做，不要照這裡的範例硬貼。** 下面是接好線之後
應該長成的**結果**，不是可以直接貼的片段：

```yaml
include:
  - local: .gitlab-ci.d/security.yml           # ← 你原本就有的
  - local: .gitlab-ci.d/dynamic-alerting.yml   # ← 這一行是新增的
```

理由是既有檔案的形狀不只一種，而每一種的安全編輯方式都不同。`include:` 是
top-level key，再寫第二個是重複 key、YAML 只保留其中一個，所以**整段貼上會靜默
刪掉你原本的 include**；但反過來，`include:` 也接受純量（`include: 'a.yml'`）、
flow 序列（`include: ['a.yml']`）與單一 mapping，在這三種底下**加一個清單項目
是語法錯誤，會讓你整份 root pipeline 停止載入**——比沒接線更糟。

`da-tools init` 會分辨這些形狀（含「有 `include:` 但無法安全附加」與「檔案解析
不了」），並針對你的檔案印出對應的指示：能安全附加時給現成區塊，其餘一律給上面
這種**端狀態範例**，請你自己對照著改。工具唯一不會做的事，是在沒看過你的檔案時
遞給你一段「貼上就好」的內容。

#### GitLab 腿的 blast-radius

GitLab 那一份也有 blast-radius 那一步（`generate` stage 的 `blast-radius` job），
但與 GitHub 那一份有三處不同：

- **只在 merge request pipeline 跑**，比較基準是該 MR 的 base commit
  （`CI_MERGE_REQUEST_DIFF_BASE_SHA`）。job 設了 `GIT_DEPTH: "0"`：GitLab 新專案
  預設只 clone 20 個 commit，MR 稍長就取不到 base commit。base commit 不在 clone
  裡、或 `conf.d` 在 base 是 submodule／symlink 時，job 會以 `ERROR:` 失敗，不會
  拿空目錄當基準；base 還沒有 `conf.d` 才算首次匯入，報告會把每個租戶列為新增。
- **報告不貼成 MR comment**（那需要一把有寫入權限的 token）。它印在 job log 裡，
  也以 artifact 上傳，MR 頁面會出現名為「blast radius」的連結（`artifacts:expose_as`）。
  job 失敗時不上傳報告，所以看得到的報告一定是那次 MR pipeline 算出來的。
- **它在 `$DA_TOOLS_IMAGE` 裡面跑 `git`。** da-tools 映像從 issue 1444 起才帶 git；
  v2.9.0 與更早的映像沒有 git，用它們跑 `da-tools init` 產出的 GitLab pipeline 也
  沒有這一步。若 `DA_TOOLS_IMAGE` 仍釘在沒有 git 的舊版，job 第一步就會印出一行 `ERROR:`，
  說明映像裡沒有 git，然後失敗；把 `DA_TOOLS_IMAGE` 換成較新的版本即可。

config-diff 比較的是兩側渲染出來的結果（exporter 送出的值與 Alertmanager 設定，
[ADR-204](../adr/204-config-diff-compares-rendered-output.md)），所以 `conf.d/_defaults.yaml`
這類平台檔的變更會報出它影響的租戶。`_` 開頭檔裡值變了的鍵另在「Platform Settings」列出；
兩支渲染程式都讀不到、或渲染結果沒有差異的，結束碼為 1，要人工審。GitHub 那一份也一樣。
⚠️ v2.9.0 映像仍只比較頂層租戶檔：平台檔只列檔名，不列受影響的租戶。 <!-- image-caveat: v2.9.0 -->

## 2. 三階段 CI/CD Pipeline

### 2.1 架構概覽

```mermaid
graph LR
    subgraph "Stage 1: Validate"
        V1["YAML Schema<br/>檢查"]
        V2["Routing<br/>Guardrails"]
        V3["Domain<br/>Policy"]
    end
    subgraph "Stage 2: Generate"
        G1["檢查<br/>Alertmanager Routes"]
        G2["Blast Radius<br/>Diff"]
        G3["PR Comment"]
    end
    subgraph "Stage 3: Apply"
        A1["Dry-run"]
        A2["kubectl apply<br/>或 Helm upgrade"]
        A3["Reload"]
    end
    V1 --> V2 --> V3 --> G1 --> G2 --> G3 --> A1 --> A2 --> A3
```

> ℹ️ 上圖是 **GitHub Actions** 那一份的形狀。GitLab 那一份同樣是三個 stage，
> 但 Stage 2 只在 merge request pipeline 跑，報告以 artifact 呈現而不是 comment
> （見 §1「GitLab 腿的 blast-radius」）。

### 2.2 Stage 1: Validate

在每個 PR 和 push 時自動執行。GitLab 的 `validate-config` 在預設分支的每一次 pipeline 都跑，其他分支與 merge request 則只在改到 conf.d 等部署相關路徑時跑；apply 那幾個 job 一律等它通過才會開始。⚠️ v2.9.0 映像的 `init` 產生的 GitLab `apply` 只有 `when: manual`：任何分支與 merge request 的 pipeline 都能手動按，也不等 `validate-config`，而 `validate-config` 只在改到 conf.d／rule-packs 時才建立。只補一行規則補不完，請用新版映像重跑 `init --force`（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）。 <!-- image-caveat: v2.9.0 -->

驗證項目：

| 檢查 | 工具 | 說明 | 違規時會擋下嗎 |
|------|------|------|------|
| YAML Schema | `da-tools validate-config` | 租戶 key 合法性 | **FAIL、exit 1**：沒有讀取端讀的 key 由 `routes` 那列擋（它報共用鍵判決），例如 `db-a.yaml: error: unread … (no_row)`；只有 `disable` 沒關到東西（`warning`）這類是 WARN、exit 0（[#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)）。⚠️ v2.9.0 映像沒有共用鍵判決：它改在 `schema` 列報 unknown key，等級是 WARN（`tools/v2.9.0` 原始碼的 `check_schema`；見下方「故障排查」） <!-- image-caveat: v2.9.0 -->。⚠️ 另外，`_` 開頭但不是保留鍵的拼法（`_silense_mode`、租戶層的 `_routing_defaults`）：schema 已關閉 `_` 命名空間，`json_schema` 那列 **FAIL、exit 1**（#3016；⚠️ v2.9.0 映像沒有這一列 <!-- image-caveat: v2.9.0 -->）。⛔ **值**只擋 exporter 讀不了的：`mysql_connection_usage_percent: 'not-a-number'` 是 `guard_errors` 那列 **FAIL、exit 1**（da-guard 的 `value_not_served`）；讀得了但不合理的值（例如負數）照樣全綠。da-guard 判為 error 的其他情形也是這一列 **FAIL、exit 1**，例如子目錄 `_defaults.yaml` 寫了根目錄沒宣告的閾值鍵（`subtree_default_undeliverable`；先前 exit 0，[#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)）——這份範本不另跑 da-guard，這一列就是它在 Stage 1 的閘門。⚠️ v2.9.0 映像沒有 `guard_errors` 這列，上述都是全綠 <!-- image-caveat: v2.9.0 --> |
| Routing Guardrails | `da-tools validate-config` | group_wait 5s–5m、group_interval 5s–5m、repeat_interval 1m–72h | 超上界／低下界是 **WARN**，且**照常產出**（3 個參數 × 2＝6 種情境 exit 0）；**Alertmanager 讀不了的寫法**（`banana`、`1.5h`、`30m1h`，#2490）在 v2.9.0 之後是 **FAIL、exit 1**——那份設定 Alertmanager 會整份拒收。⚠️ 前提是值寫成加引號的字串：未加引號的數字（如 `repeat_interval: 999999`）會讓 `yaml_quoting` 那列 FAIL、exit 1。⚠️ 替代值分兩種、不是一種：超上界／低下界會 **clamp 成邊界值**，而**無法解析**（如 `repeat_interval: banana`）拿的是**平台預設值**、不是邊界值（`_grar_merge.py` 的 `_apply_timing_params`）。⚠️ v2.9.0 映像對無法解析的值也只有 WARN、exit 0，且把 `1h30m` 當成無法解析、把 `1.5h` 原樣輸出。⚠️ **不要照這句加 `--strict`**：那個旗標是 v2.9.0 之後才進 `validate-config` 的，**你手上這顆映像不接受**——實測 `rc=2`、`unrecognized arguments: --strict`、stdout 零位元組。等到映像有它之後也不影響本列：`--strict` 管的是 domain policy，不改變上述結束碼（原始碼實測） <!-- image-caveat: v2.9.0 --> |
| Domain Policy | `da-tools evaluate-policy` | 業務域約束（如金融禁止 Slack） | ⚠️ **`da-tools init` 產出的 pre-commit hook 與 CI 都沒有呼叫這支命令**。同一套規則以 `policy_dsl` 的形式內嵌在 `validate-config` 裡，但它需要 `_defaults.yaml` 有 `_policies:` 區段，而 `init` 產出的那份沒有 ⇒ 新 repo 會直接印 `No _policies defined — skipped` |
| Custom Rule Lint | `da-tools lint` | 自訂規則禁止列表檢查 | ⚠️ 不在 pre-commit hook 裡。產出的 GitHub workflow 有這一步，但它被 `if [ -d "rule-packs/custom" ]` 包住，而 `init` **不建立 `rule-packs/`** ⇒ 在新 repo 是 no-op，直到你自己建立那個目錄為止 |
| 切片試切 | `da-tools guard confd-split` | conf.d 以 ConfigMap 切片部署（§3.1、§3.2）；這裡以同一個命令切進暫存目錄、不套用。`--deploy kustomize` 另以 pre-commit hook 同一個命令（`--render-config da-render.yaml`）切一份副本，與 `kustomize/base/rendered/`（固定位置，da-guard 定義的慣例）裡提交的切片逐檔比對 | **FAIL、exit 1**：路徑做不成 ConfigMap key、或單一檔案超過 512 KiB，點名該檔；kustomize 下提交的切片與重切結果不同（改了 conf.d 沒重切、或手改了 `rendered/`）也是，印出差異與該跑的指令。`DA_TOOLS_IMAGE` 的 da-guard 沒有 `confd-split` 時也是 FAIL、exit 1，並點名映像（v2.9.0 映像就沒有） <!-- image-caveat: v2.9.0 --> |

⛔ **這張表列的是「有沒有人在看」，不是「壞的東西過不去」。** 上面五列裡，會讓驗證 FAIL 的
只有語法錯、讀不了租戶樹（例如找不到 da-guard，這時是 exit 2），以及表裡明寫「FAIL、exit 1」的那幾種；其他都是 WARN，而 **WARN 不影響 exit code**。
閾值被 clamp、閾值填成負數——這些都會安靜地通過 commit 與 CI；租戶 key 打錯字、沒有讀取端讀時，`routes` 列 FAIL（exit 1；v2.9.0 之後的版本，見上表）。

```bash
# 本地驗證（與 pre-commit hook 相同的命令；第二支是 §2.3 的 generate-routes）
# ⚠️ 只有 FAIL 會讓 exit code 非零。上表標成「只有 WARN」的情況一律 exit 0，
#    而 pre-commit 只在 hook 失敗時才把 hook 的輸出印出來——所以那些 WARN
#    在 `git commit` 當下你一個字都看不到。要看到它們，自己跑一次：
da-tools validate-config --config-dir conf.d/
```

### 2.3 Stage 2: Generate

僅在 PR 時執行。產出合併後的 Alertmanager 設定並計算變更影響範圍。⚠️ 下方註解說的「da-tools 映像內含 da-read」不適用於 v2.9.0 映像：它沒有 `da-read`；v2.9.0 映像也還是舊的產生器（不帶模式旗標時輸出片段、`--output-configmap` 整個取代 `route.routes`） <!-- image-caveat: v2.9.0 -->

```bash
# 把租戶路由合併進你的 Alertmanager base，產出完整 ConfigMap
# （非 K8s 的 Alertmanager 改用 --output-alertmanager，輸出純 alertmanager.yml）
mkdir -p .output
da-tools generate-routes --config-dir conf.d/ --output-configmap \
  --base-config alertmanager-base.yaml -o .output/alertmanager-configmap.yaml
# ⛔ 一定要帶一個模式旗標：只帶 -o 是結束碼 2（片段模式已移除，#1211）。
# ⛔ 不要在同一次呼叫加 --validate：它會在用到 -o 之前就結束（#1423），
# 而工具現在會直接拒絕這個組合（結束碼 2；#1650）。要驗證就另外跑一次
# （--validate 也不讀 --dry-run，同樣結束碼 2）：
da-tools generate-routes --config-dir conf.d/ --validate
# ⚠️ --validate 會把設定組進「內建預設 base」交給 Alertmanager 的設定載入器（da-read，#2260、#3689），不是你的 base；
#    上面的 --output-configmap --base-config 則驗你自己的 base 組出來的那份（#2219）。
#    alertmanager-base.yaml 是來源（你自己的設定，進 git），.output/ 是產物；
#    base 裡你自己的路由與 receiver 原樣保留。別拿產物當 base：含 tenant-*
#    receiver 會被拒收（結束碼 1）。
#    da-tools 映像內含 da-read，在映像裡跑這兩道驗證預設就會執行。

# 計算 blast radius（影響哪些 tenant、哪些 metric）
# CI 中先把 base branch 的 conf.d/ 取出到 conf.d.base/
#
# ⚠️ config-diff 用「結束碼」回報有沒有變更：0=無變更、1=偵測到變更、2=錯誤。
#    所以裸呼叫會在它**正常運作**（真的找到變更）的時候讓這個步驟失敗——
#    而這種 job 通常只在 conf.d 有變更時才觸發，等於每次都失敗。
set +e
da-tools config-diff --old-dir conf.d.base/ --new-dir conf.d/ \
  --format markdown > .output/blast-radius.md
rc=$?
set -e
if [ "$rc" -gt 1 ]; then
  echo "config-diff 以 $rc 結束（預期 0 或 1）" >&2
  exit "$rc"
fi
```

步驟成功結束（`rc` 為 0 或 1）之後，產出的 blast-radius.md 才會被貼成 PR comment，
讓 reviewer 快速判斷影響範圍。

⚠️ **`da-tools init` 產生的 GitHub workflow 是否已帶這段處理，取決於你用的映像。**
產生的 workflow 用的是你執行 `init` 那一版的 da-tools（見 §1.1），而映像只在
`tools/v*` 線發版時更新——本文件會在 merge 當下更新，映像則不會。**判斷方式不要看版號，直接看產物**：
產出的 `.github/workflows/dynamic-alerting.yaml` 裡 `Config diff (blast radius)`
那一步有沒有 `set +e` / `rc=$?`。沒有就照上面自己補。

完整的結束碼契約見 [GitOps 部署整合](../integration/gitops-deployment.md)。

### 2.4 Stage 3: Apply

手動觸發（`workflow_dispatch`），需要 `production` environment 審批。各部署路徑的具體操作見下方 §3。

**這一步不部署路由。** 管線只檢查 `_routing*` 寫得對不對；`generate-routes` 產出的是整份 Alertmanager 設定，要不要覆寫線上那份由你決定。路由的變更要等你[產生 ConfigMap、套用並重新載入 Alertmanager](../integration/byo-alertmanager-integration.md#step-5-merge-into-alertmanager-configmap) 後才生效。

<!-- da-tools init 產出的 CI 在提示訊息裡連到這個錨點（_init_ci_common.py 的 _POLICY_DOCS_URL）；改名要一起改。 -->
<a id="deployment-policy"></a>

### 2.5 帶入部署端 policy 檔（`DA_TOOLS_POLICY`）

部署端 policy 檔裡的 `allowed_domains` 限制 webhook 網址能指向哪些網域。這是防 SSRF 的控制，刻意放在租戶 repo 之外（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §5），所以 `da-tools init` 產出的 CI 只能從 CI 變數拿到它。設了之後，Stage 1 的 `validate-config` 與 Stage 2 的 `generate-routes --validate --strict` 會帶 `--policy`，客戶 CI 判的就和 tenant-api 判的是同一份規則；webhook 網域不在清單內時，`generate-routes` 結束碼 1，PR 轉紅。

⚠️ CI 這一側**不是**安全控制：有 repo 寫入權限的人本來就能改 workflow。它的用處是讓你在 PR 上提早看到 tenant-api 會給的答案。

**沒設時**：兩個步驟照常執行、不帶 `--policy`，webhook 網域不檢查，並印一行提示（GitHub 是 `::notice::`，GitLab 是 job log 裡的 `NOTICE:`）。不會因此失敗。

**GitHub Actions**：在 repository 或 organization 層建立 **variable**（Settings → Secrets and variables → Actions → Variables），名稱 `DA_TOOLS_POLICY`，值是 policy 檔的 **YAML 內容本身**（不是路徑），例如：

```yaml
allowed_domains:
  - hooks.example.com
  - "*.chat.example.com"
```

workflow 經由 step 的 `env:` 讀它（不會把值直接展開進 `run:` 腳本），寫到 `$RUNNER_TEMP/da-tools-policy.yaml`（權限 0644，容器以非 root 身分讀），再唯讀掛進容器。單一 variable 上限 48 KB。⚠️ 從 fork 開的 PR 拿不拿得到 `vars` 我們沒有實測；拿不到時會走「沒設」那條路：印提示，不失敗。

**GitLab CI**：在 Settings → CI/CD → Variables 建立 `DA_TOOLS_POLICY`，**Type 選 File**，值貼 policy 的 YAML 內容。runner 會把內容寫成暫存檔，變數本身是那個檔的路徑，pipeline 直接把路徑傳給 `--policy`。

- ⛔ **不要勾 Protected**：Protected 變數不會傳給從未保護分支開的 merge request pipeline，那些 pipeline 會變成「沒設」，只印提示。
- policy 不是機密，不需要勾 Masked。
- 變數非空、但不是檔案時，`validate-config` 與 `blast-radius` 兩個 job 都會失敗並說明原因。最常見的原因是 Type 選成 Variable：這時變數的值就是 YAML 內容，不是路徑。改成 File 型即可。

**pre-commit hook 不帶 `--policy`**：`language: docker_image` 的 hook 只掛 repo 本身，掛不進 repo 外的檔。webhook 網域的閘門在 CI。

⚠️ 內容是空的、不是 mapping（例如誤把路徑字串當內容貼進 GitHub variable），或沒有 `allowed_domains` 這個鍵，`generate-routes` 會結束碼 2，job 失敗。`allowed_domains: []` 的意思是「不限制」，不是「全部擋掉」。清單項目是 fnmatch 樣式，所以可以寫 `*.chat.example.com`。

**最低產生器版本（選填）**：policy 檔可以加 `min_generator_version: "X.Y.Z"`（加引號的三段數字），宣告這份 policy 至少要哪一版 da-tools 的產生器來判（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §6，[#2901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2901)）。執行的 da-tools 比它舊（或讀不到自己的版本）時，`generate-routes` 結束碼 2 並說明修法：把 da-tools 映像版本調到它以上。值不是 `X.Y.Z` 形式時，整份 policy 視為不可用（同樣結束碼 2）。這個鍵只從 `--policy` 指定的部署端 policy 檔讀；寫在 conf.d 裡的 policy 檔不會生效，否則任何能寫 repo 的人都能讓 tenant-api 的產生器容器拒收所有寫入。

## 3. 部署模式

### 3.1 Kustomize（推薦入門）

適合：已經使用 Kustomize 管理 K8s 資源、或以 Argo CD／Flux 同步 repo 的團隊。

**概念**：`conf.d/` 切成內容雜湊命名、`immutable: true` 的 ConfigMap 分片（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)），**切好的結果提交進 repo**：`kustomize/base/rendered/configmaps.yaml` 是分片，`rendered/custom-alert-rules.yaml` 是同一棵 conf.d 的自訂告警規則，`rendered/values.yaml` 是分片名稱清單（`thresholdConfig.configMaps`）。base 的 resource 就是前兩個檔，所以 `kustomize build` 不需要任何旗標，GitOps 控制器同步的也正是 review 看過的內容。

**每次改完 conf.d 都要重切並一起提交：**

```bash
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml
```

切片帶哪個 namespace（`namespace`）、名稱前綴（`name`）與要不要產出自訂告警規則（`custom_alert_rules`）寫在 `init` 輸出目錄（與 `conf.d/` 同層；`-o` 指向 repo 內子目錄時就在該子目錄）的 `da-render.yaml`（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）。pre-commit hook、CI 的比對、apply 階段都從這個檔讀，產生的 workflow、pipeline 與 hook 都不寫這些值。切到哪裡**不是設定**：da-guard 一律寫進該檔所在目錄下的 `kustomize/base/rendered/`，這是固定慣例（`--print out_dir` 印出它），所以 `kustomize/base/kustomization.yaml` 列出的 `rendered/` 檔案也不會與它分歧：

```yaml
namespace: monitoring
name: threshold-config
custom_alert_rules: configmap
```

`namespace` 與 `name` 必填；`custom_alert_rules` 選填，值是 `configmap` 或 `none`（沒寫等於 `none`）；不接受其他鍵。缺鍵、多鍵、重複鍵、型別不是字串時 `confd-split` 以 exit 2 拒絕並點名檔案與鍵。寫了 `out_dir` 鍵也一樣以 exit 2 拒絕，訊息說明輸出目錄是固定慣例。`--render-config` 不能與 `--out-dir`／`--namespace`／`--name`／`--custom-alert-rules` 同時給。

- 切法是決定性的：同一份 `conf.d/` 永遠切出逐位元組相同的檔案（CRLF 與 LF 的 `conf.d/` 切出相同結果）；改一個租戶通常只換掉它所在的那一片。
- `init` 產出的 pre-commit hook `da-render-shards` 每個 commit 都會重切（只刪掉 conf.d 檔的 commit 也是：pre-commit 的 `files:` 篩選看不到刪除）；檔案有變時 commit 會停下，把變更 `git add` 後再 commit 一次。切片一律寫成 LF：同時設了 `core.autocrlf=true` 與 `core.safecrlf=true` 的 clone 會拒絕 `git add` 任何 LF 檔（`LF would be replaced by CRLF`），包括切片與 `init` 產出的其他檔，所以這種 clone 要把 `core.safecrlf` 關掉（只想放行切片時，在 `init` 的輸出目錄（`da-render.yaml` 旁）的 `.gitattributes` 寫 `/kustomize/base/rendered/** -text`——開頭的 `/` 相對於該 `.gitattributes` 所在的目錄；結尾是 `/` 的目錄樣式不會套到其中的檔案）。
- CI 的 validate 階段重切一次並與提交的 `rendered/` 比對（涵蓋其下每個檔，多出或少了檔也算不同；比對前先去掉提交那一側行尾的 CR，所以 `core.autocrlf=true` 或 `eol=crlf` 的 CRLF checkout 不會誤判——切片本身從不含 CR 位元組；行中間的 CR 不去掉，YAML 會把它讀成換行，所以仍算不同），不同就 FAIL（見 §2.2）。所以 `rendered/` 不要手改，沒重切的 conf.d 變更也合不進去。檢查用的暫存目錄由一個 EXIT trap 清掉；GitLab 的 `before_script` 與 `script` 在同一個 shell 裡跑，你自己在 `before_script` 設的 EXIT trap 會被它取代。
- **namespace 的保證在 apply**：GitHub 的 apply job 與 GitLab 的 `apply-shards` 在 `kustomize build`／`kubectl kustomize` 之後，先對建出的全部物件做一次 server-side dry-run（`kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml`），通過才正式套用，正式套用也帶 `-n "$DA_RENDER_NAMESPACE"`。物件自己的 `metadata.namespace` 與 `-n` 不同時 kubectl 會拒絕（`the namespace from the provided object ... does not match`），dry-run 就失敗、什麼都不套用——這就是切片一定落在 chart 掛載的那個 namespace 的保證。GitLab 的 `apply-shards` 因此 `needs: render-config`（只為了 `-n`）。
- 不需要任何對 repo 的寫入權限：重切是作者在自己的分支上做，CI 只比對。
- 改 namespace 或名稱前綴：只改 `da-render.yaml`，再重切並提交（hook 會做）。`kustomize/base/kustomization.yaml` 與 overlay **不寫 `namespace:`**——切片自己的 `metadata.namespace` 就是 `da-render.yaml` 的值，kustomize 的 namespace transformer 會把它覆寫成第二份值。
- tenant-api 寫入 `conf.d/` 時會一起重切（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）：產生器容器依 base commit 的 `da-render.yaml` 切出判定的那棵樹，tenant-api 把切片與 conf.d 的變更放進同一個 commit（直寫與 PR 模式、單筆與批次皆同），上面的比對不會因它的寫入轉紅。chart 要設 `confDir.configSubdir`（如 `conf.d`），產生器映像要支援 `render`（否則 tenant-api 不就緒，見 [tenant-api 硬化 §3.9](../api/tenant-api-hardening.md)）。租戶檔沒有變更的寫入不產生 commit，也不會補切。

**CI 中 apply**（GitHub 在同一個 job；GitLab 拆成 `check-chart` → `apply-shards` → `apply`，namespace 與輸出目錄由 `render-config` job 讀 `da-render.yaml` 後以 dotenv report 傳下去）。namespace 放在 `DA_RENDER_NAMESPACE`，**不用 `MONITORING_NS`**：GitLab 的 dotenv 變數優先序低於 project／group／pipeline 變數，你自己設的同名變數會默默蓋掉檔案的值。舊版 `init` 則是把 `MONITORING_NS` 寫進產生檔的 `variables:`／`env:`，手動遷移時可能殘留。不論是手動遷移殘留在產生檔裡的 `env:`／`variables:`，還是你在 GitLab 設的 project／group／pipeline 變數，只要 `MONITORING_NS` 有值且與 `da-render.yaml` 的 namespace 不同，apply 前就 FAIL 並點名；移除那個設定即可。GitHub 的 `vars.*`（repository／organization variables）不會進入 shell 環境，不在這道檢查範圍內：

```bash
# namespace 與輸出目錄取自 da-render.yaml，不寫在 pipeline 裡
DA_RENDER_NAMESPACE="$(da-tools guard confd-split --render-config da-render.yaml --print namespace)"
DA_RENDERED_DIR="$(da-tools guard confd-split --render-config da-render.yaml --print out_dir)"
# 釘住的 chart 必須認得 thresholdConfig.configMaps，見 §3.2 的 ⛔
kustomize build kustomize/overlays/prod > /tmp/manifests.yaml
# 全部物件先 dry-run；namespace 與 -n 不同就在這裡失敗、什麼都不套用
kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
kubectl apply --server-side --force-conflicts -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -f environments/prod/values.yaml \
  -f "$DA_RENDERED_DIR/values.yaml" \
  -n "$DA_RENDER_NAMESPACE" --wait --timeout 5m
```

`--print KEY`（`namespace`、`out_dir`、`name`、`custom_alert_rules`）只能與 `--render-config` 並用，印出該值一行就結束、不寫任何檔；`out_dir` 印的是固定慣例 `kustomize/base/rendered` 接在該檔所在目錄之後、以目前工作目錄解析的路徑。GitHub apply job 的 `concurrency.group` 因為不能在執行時取值，改成不含 namespace 的固定值 `dynamic-alerting-apply`（一個 repo 只有一份 `da-render.yaml`，也就只有一個 namespace）。

⛔ **分片名稱跟著內容變，所以每次改 conf.d 都要升級 chart**，讓 chart 改掛新的那幾片。這也是 kustomize 模式現在也寫 `environments/prod/values.yaml`、apply 也跑 `helm upgrade` 的原因；chart 不再渲染自己的 ConfigMap，`thresholdConfig` 的 `tenants`、`defaults`、`existingConfigMap` 等鍵已移除、schema 拒收（從舊 values 遷移見[從舊版 chart 搬到切片](../integration/gitops-deployment.md#從舊版-chart-搬到切片)）。以 GitOps 控制器部署時同理，分兩部分：

- **Argo CD**：一個 Application 指向 `kustomize/overlays/prod`（分片），另一個 Application 部署 chart，`valueFiles` 為 `environments/prod/values.yaml` 與 `kustomize/base/rendered/values.yaml`（multi-source Application，`ref: values`），destination namespace 用 `da-render.yaml` 的 `namespace`。
- **Flux**：一個 Kustomization 指向 `kustomize/overlays/prod`，一個 HelmRelease 帶同樣兩個 values 檔。

分片已帶好控制器需要的設定，不必在 overlay 另加：server-side apply（分片可達 512 KiB，超過 client-side apply 的 256 KiB annotation 上限）、Argo CD `Prune=false` 與 Flux `prune: disabled`（還在跑舊版的 Pod 仍掛著舊分片；舊分片由 Kubernetes 垃圾回收在沒有 ReplicaSet 參照時移除，見 §3.2 末段）、Argo CD sync-wave `-1`。先後順序不是必要條件：Pod 會等到它掛載的 ConfigMap 存在才啟動，舊的 Pod 照常服務。

#### 自訂告警規則

Exporter 只送出 `_custom_alerts` 的閾值，告警要等 Prometheus 載入規則才會響。`custom_alert_rules: configmap` 讓每次重切同時從同一棵 conf.d 編出規則，寫成 ConfigMap `prometheus-rules-custom-alerts`（鍵 `custom-alerts.yml`；名稱固定、原地更新，沒有自訂告警時是空的規則檔），所以閾值與規則一定一起變。（[#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097)）

- **你要做的一次性設定**：在 Prometheus 掛載這個 ConfigMap 並讓 `rule_files` 讀到它。init 看不到你的 Prometheus，不會替你做；沒載入時，平台 pack 的 `CustomAlertRulesNotLoaded` 會在 15 分鐘後告警。
- **Prometheus 在別的 namespace 或叢集**：從 `kustomize/base/kustomization.yaml` 拿掉 `rendered/custom-alert-rules.yaml`，把該檔另外套用到 Prometheus 掛載它的地方（檔裡的 `metadata.namespace` 是切片的 namespace，套用前要改）。
- **用 Prometheus Operator**：Operator 讀 `PrometheusRule`，不讀這個 ConfigMap。init 時給 `--custom-alert-rules none`（kustomize 與 helm 都適用），規則改走 `da-tools compile-custom-alerts` 與 `da-tools operator-generate`。
- **之後才改成 `none`**：同一個變更裡改鍵、並從 base 的 `resources` 拿掉該檔；只改鍵時 CI 的比對會過，`kustomize build` 才失敗。apply 不會刪除叢集上舊的 ConfigMap：先從 Prometheus 拿掉掛載，再刪它（Argo CD／Flux 開了 prune 會自己刪，所以掛載要先拿掉）。
- **規則編不出來時整次切分都不寫檔**，CI 轉紅，tenant-api 也拒絕所有租戶的寫入（`unshippable`）。原因有兩種：規則超過一個 ConfigMap 的 1 MiB（約 360 種 shape；shape 是配方、指標、比較、視窗等的組合，只有閾值不同的租戶共用同一種），或這棵樹會讓 exporter 的 `/metrics` 收集失敗。後者可能沒人改檔也發生，例如某個覆寫的 `expires` 到期。單一條目被 exporter 拒收則只少那條規則並印出警告。
- **版本要一致**：規則文字由 da-guard 產生，換版可能改變它。hook、CI 的 `DA_TOOLS_IMAGE` 與 tenant-api 的產生器容器要用同一版；升版後重切一次並提交，否則比對會轉紅。
- **舊版 init 產生的 repo**：沒有這個鍵就不產出，行為不變。要啟用時先把三處升到支援的版本，加上這一行、把 `rendered/custom-alert-rules.yaml` 加進 base 的 `resources`，再重切，並把新檔 `git add` 後提交（pre-commit 不會攔下未追蹤的新檔）。

### 3.2 Helm

適合：已經使用 threshold-exporter Helm chart 的團隊。

**概念**：租戶設定只寫在 `conf.d/`。apply 階段把 `conf.d/` 切成內容雜湊命名、`immutable: true` 的 ConfigMap 分片（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)），先套用分片，再帶著分片清單 `helm upgrade`；chart 掛載清單裡的每一片，不再渲染自己的 ConfigMap。`environments/prod/values.yaml` 只放其他 chart 設定（資源、副本數等），產生時是空的 mapping：

```yaml
# environments/prod/values.yaml
{}
```

產生出來的 apply 依序做這幾件事（以預設的 `CONFIG_DIR: conf.d`、`MONITORING_NS: monitoring` 為例）：

```bash
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config --namespace monitoring --custom-alert-rules configmap
# 釘住的 chart 必須認得 thresholdConfig.configMaps，見下方 ⛔
kubectl apply --server-side --force-conflicts -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -f environments/prod/values.yaml \
  -f .build/threshold-config/values.yaml \
  -n monitoring --wait --timeout 5m
```

`custom-alert-rules.yaml` 是 `_custom_alerts` 的 Prometheus 規則，掛載方式與限制同 [§3.1 的自訂告警規則](#自訂告警規則)。helm 模式沒有 `da-render.yaml`：Prometheus 在別的 namespace 時直接改管線裡套用該檔的那一步；不要產出時用 `init --deploy helm --custom-alert-rules none`。

第二個 `-f` 是切分片時寫出的 `thresholdConfig.configMaps`。GitHub workflow 在同一個 apply job 裡做完（切分片那一步以 `docker run` 執行 `DA_TOOLS_IMAGE`）。GitLab pipeline 拆成四個 job，因為沒有一個映像同時帶 da-tools、kubectl 與 helm：`split-config`（`DA_TOOLS_IMAGE`，不碰叢集，預設分支上自動跑）與 `check-chart`（`DA_HELM_IMAGE`，只渲染 chart、不碰叢集，見下方 ⛔）→ `apply-shards`（`DA_KUBECTL_IMAGE`，你手動按的那一個，兩者都過了才能按）→ `apply`（`DA_HELM_IMAGE`，接在 `apply-shards` 之後自動跑）。切片是 `split-config` 的 artifacts，`expire_in` 設一週（專案開著「保留最近一次成功 job 的 artifacts」時，每個分支最新那輪不受此限）。artifacts 過期後才按 `apply-shards`，GitLab 會讓它無法啟動並顯示 `could not retrieve the needed artifacts`：在預設分支重跑 pipeline，再從新的那輪按。

PR（GitLab 的 merge request）階段的驗證也以同一個 `confd-split` 試切一次，輸出寫到暫存目錄、不套用：路徑做不成 ConfigMap key、或單一檔案超過 512 KiB 的 conf.d，在 merge 之前就擋下。

⛔ **pipeline 釘住的 chart 必須認得 `thresholdConfig.configMaps`。** 已發布的 chart 2.9.0 沒有 values schema，也不認得這個 key：它會默默忽略清單，改從 `thresholdConfig.tenants` 渲染自己的 ConfigMap，而那裡現在是空的——所有租戶的門檻值都會消失，且不報錯。所以在寫入任何切片之前，先用 `helm template` 試渲染（GitHub 在 apply job 裡、GitLab 是 `check-chart`）：chart 沒有掛上清單裡的名稱，就以 exit 1 失敗並點名 chart 版本。下一個 chart 發布之前，釘住的 2.9.0 會被這一步擋下。 <!-- image-caveat: v2.9.0 -->

⚠️ `DA_TOOLS_IMAGE` 的 da-guard 沒有 `confd-split`（v2.9.0 映像就沒有）時，PR 階段的試切與 apply 的切分片都失敗並點名映像。 <!-- image-caveat: v2.9.0 -->

被換掉的分片由 Kubernetes 的垃圾回收移除：exporter chart（`shardOwner.enabled`，預設開）把每片掛在掛載它的 ReplicaSet 下，最後一個這樣的 ReplicaSet 被 Deployment 的 `revisionHistoryLimit` 清掉時分片跟著消失。保留多久（與 `helm rollback` 的 release 歷史不同）、刪除或重建 Deployment 時怎麼處理切片、哪些切片不會被回收，以及怎麼安全地手動清理，見 [conf.d 切片規格](../design/conf-d-configmap-shards.md) §7 與 [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)「後果與已知限制」。

**chart 版本是固定的**：`--deploy helm` 產生的 GitHub workflow 與 GitLab pipeline 裡，`helm upgrade --install` 一律帶 `--version`，值是**執行 `init` 那一版**對應的 threshold-exporter chart 版本（chart 自己的 `exporter/v*` 版號線，以 `helm/threshold-exporter/Chart.yaml` 的 `version` 為準，與 da-tools 映像的版號是兩回事）。少了 `--version`，helm 會在 job 執行當下抓 registry 上最新的 chart，你的部署會在你沒改任何東西的情況下換版。要升 chart，直接改產生物裡那一行的 `--version`（與升 `DA_TOOLS_IMAGE` 同一個做法）。⚠️ v2.9.0 映像的 `init` 產生的 helm 指令仍沒有 `--version`，下一版映像起才固定；用它產生的專案請自行在那一行補上 `--version`。 <!-- image-caveat: v2.9.0 -->

**helm 本身的版本也是固定的**：GitLab pipeline 以 `DA_HELM_IMAGE` 執行（`alpine/helm` 映像，版本由 `da-tools init` 寫進產生的 pipeline）；GitHub workflow 的 apply job 在 `helm upgrade` 前用 `azure/setup-helm` 安裝同一版。runner 預裝的 helm 會跟著 runner 映像換版：`ubuntu-latest` 正從 Ubuntu 24.04（Helm 3.22.1）分批換成 26.04（Helm 4.3.1），2026-10-19 開始、GitHub 預定 2026-11-19 完成；被換到的 runner 上，沒有這一步的 workflow 會在你沒改任何東西的情況下跨到 Helm 4。⚠️ v2.9.0 映像的 `init` 產生的 GitHub workflow 沒有這一步；用它產生的專案請在 apply job 的 `actions/checkout` 之後自行加上 `- uses: azure/setup-helm@v5` 與 `with: {version: v3.22.1}`。 <!-- image-caveat: v2.9.0 -->

**GitLab 的 kubectl／helm 映像以 digest 釘住**：`DA_KUBECTL_IMAGE` 與 `DA_HELM_IMAGE` 寫成 `<映像>:<tag>@sha256:<digest>`，digest 是 multi-arch index 的 digest，所以 amd64 與 arm64 的 runner 拉到同一份。拉取一律依 digest，tag 只是標示：上游把 tag 改指到別的內容，pipeline 照樣跑原本那份映像，不會在你沒察覺時換掉 production job 裡的映像；只有那份 digest 從 registry 刪除時才會拉不到。⚠️ 你若把映像搬進自己的 registry（mirror 或 air-gapped 環境），用 `docker pull`／`docker tag`／`docker push` 搬會產生**不同的** index digest，原本的 ref 在你的 registry 裡拉不到。兩種做法擇一：依 digest 搬，`skopeo copy --all --preserve-digests docker://<映像>@<digest> docker://<你的 registry>/<映像>:<tag>`（`--all` 保留 multi-arch index；`--preserve-digests` 在 digest 保不住時直接失敗，不會默默改寫），再把變數的 registry 前綴換成你的；或把變數改成只帶 tag（`<你的 registry>/<映像>:<tag>`），代價是失去上面的改指保護。⚠️ v2.9.0 映像的 `init` 寫的仍是只帶 tag 的 ref，下一版映像起才帶 digest。 <!-- image-caveat: v2.9.0 -->

### 3.3 ArgoCD（你自己的 Application，不是 `--deploy` 的一個值）

適合：已經使用 ArgoCD 做 GitOps 的團隊。

⛔ **`da-tools init` 沒有 `--deploy argocd`。** 它曾經有，而它產不出任何 ArgoCD
Application，卻在 apply 階段 `argocd app sync dynamic-alerting` ——交出去的
pipeline 以出貨狀態不可能成功，而唯一能讓它成功的做法是由我們替你決定 ArgoCD
的慣例（project、目標 namespace、`syncPolicy`、`targetRevision`）。那不是我們
該決定的，所以該選項退役了（[#1351](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1351)）。

**做法**：用 `--deploy kustomize` 產生要被 sync 的那棵樹，然後把**你自己的**
Application 指向它。下面是一份起手參考，`repoURL` 與 ArgoCD 慣例請照你的環境填。
⚠️ 它只同步分片；chart 要由第二個 Application 部署，帶上 `rendered/values.yaml`（見 §3.1）：

```yaml
# 這個檔案由你維護——da-tools init 不會產生它
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/your-repo.git
    targetRevision: main
    # `--deploy kustomize` 產生的 overlay。⚠️ 先前這裡寫的路徑對
    # `--deploy argocd` 的產出而言不存在（那個模式不產 kustomize 樹），
    # 於是照抄的人會拿到一個 ComparisonError。
    path: kustomize/overlays/prod
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

⚠️ 開了上面的 `syncPolicy.automated` 之後，**同步就由 ArgoCD 自己做**，CI 裡不需要
再有一個 `argocd app sync` 步驟——那也是為什麼退役那個模式並沒有少掉任何能力。

### 3.4 GitOps Native Mode（git-sync sidecar）

⚠️ **暫不支援**（[#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349)）。`da-tools init --config-source git` 現在會以 exit 2 拒絕，不產生任何檔案。

撤下的原因：它產生的 `kustomize/overlays/gitops/` 以 `Deployment/threshold-exporter` 為 patch 目標，但 threshold-exporter 的 Deployment 由 Helm chart 部署，產出的 kustomize 樹裡只有 ConfigMap。kustomize 把打不到目標的 patch 當成 no-op，所以照原本步驟 `kubectl apply -k kustomize/overlays/gitops/` 只會套用 ConfigMap，沒有任何 git-sync container。

在它重新支援之前，請使用預設的 `--config-source configmap`，搭配 §3.1 或 §3.2 的部署方式。

## 4. Shift-Left：Pre-commit Hooks

`da-tools init` 會產出 `.pre-commit-config.da.yaml`，將配置驗證推到開發者本機。

**合併到你的 `.pre-commit-config.yaml`：**

⛔ **「合併」是指把下面的 `- repo: local` 這一項，接進你既有 `.pre-commit-config.yaml` 的 `repos:` 清單底下。** 下面整段是一份完整檔案（第一行就是 `repos:`），**整份附加在既有設定後面會多出第二個頂層 `repos:` 鍵，YAML 只留最後一個、而且不報錯**——實測 `pre-commit validate-config` 仍回 exit 0，你原本的 hook 全數消失。你若還沒有 `.pre-commit-config.yaml`，才可以整份採用。

⚠️ 下面這段是 `--deploy kustomize`、**預設 image**（執行 `init` 那一版的版號 tag，本頁對應 `ghcr.io/vencil/da-tools:v2.9.0`）下的產出內容。⚠️ v2.9.0 映像的 `init` 實際寫的是 `ghcr.io/vencil/da-tools:latest`，下一版映像起才是下面的版號 tag。 <!-- image-caveat: v2.9.0 -->你若跑 `init` 時帶了 `--da-tools-image`，每個 `entry` 的第一個 token 都會是你指定的那顆——**以你 repo 根目錄那份 `.pre-commit-config.da.yaml` 為準**，不要照抄下面的 image。

<!-- mirrors-artifact: .pre-commit-config.da.yaml deploy=kustomize -->
<!-- merge-mode: merge-items -->
<!-- ⛔ 上面那一行是機器讀的。tests/ops/test_generated_ci_artifacts.py 會拿
     `da-tools init` 真的寫出來的那個檔，與下面這個區塊做整份結構比對（兩側都讀產物）。
     不要手改這裡——要改請改 scripts/tools/ops/_init_precommit.py 的
     _gen_precommit_snippet()，這一段會跟著被要求同步。 -->

```yaml
repos:
  - repo: local
    hooks:
      - id: da-validate-config
        name: Validate Dynamic Alerting config
        entry: >-
          ghcr.io/vencil/da-tools:v2.9.0
          validate-config --config-dir "/src/conf.d"
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-generate-routes
        name: Check Alertmanager routes
        entry: >-
          ghcr.io/vencil/da-tools:v2.9.0
          generate-routes --config-dir "/src/conf.d" --validate --strict
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-render-shards
        name: Split conf.d into the committed ConfigMap shards
        entry: >-
          ghcr.io/vencil/da-tools:v2.9.0
          guard confd-split --config-dir "/src/conf.d"
          --render-config "/src/da-render.yaml"
        language: docker_image
        always_run: true
        pass_filenames: false
```

`da-render-shards` 只在 `--deploy kustomize` 產生（§3.1）：它依 `da-render.yaml` 把 `conf.d/` 重切進該檔旁的 `kustomize/base/rendered/`，有變更時讓 commit 停下、留下改好的檔案給你 `git add`。它每個 commit 都跑（`always_run`），所以只改 `da-render.yaml` 的 commit 也會重切。

⚠️ **`language: docker_image` 與 `/src` 開頭的路徑是綁在一起的，不要拆開改。** pre-commit 用 `shlex` 切開 `entry` 之後**不經 shell** 直接 exec，所以寫成 `language: system` + `docker run -v ${PWD}/conf.d:...` 的形式會把字面字串 `${PWD}` 交給 docker，每一個動到 `conf.d/` 的 commit 都失敗。`docker_image` 讓 pre-commit 自己組 `docker run`，並把你的工作樹掛在 `/src`（`-v <cwd>:/src:rw,Z --workdir /src`）——所以 `--config-dir` 必須是 `/src` 相對路徑。⚠️ 那個路徑**加了引號**，而引號不是裝飾：`shlex` 會把未加引號的空白切成兩個參數，所以 `-o "alerting app/"` 這種含空白的安裝位置在沒有引號時會讓 `--config-dir` 只收到 `/src/alerting`。

代價講明白：那個掛載是**整個 repo 可讀寫**，比手寫的唯讀 `conf.d` 掛載寬。這是 pre-commit 自己的機制，而跑不起來的 hook 保護不了任何東西。

每次 commit 修改 `conf.d/` 下的檔案時，自動在本機執行驗證（`da-validate-config`）並對路由做一次只讀驗證（`da-generate-routes`，`--validate --strict`）。

## 5. 完整流程示例

以下展示一個租戶新增閾值覆寫的完整 GitOps 流程：

```bash
# 1. 編輯租戶配置
vi conf.d/prod-mariadb.yaml
# 將 mysql_connection_usage_percent 從 80 改為 70

# 2. 本機驗證
da-tools validate-config --config-dir conf.d/

# 3. Commit（pre-commit hook 自動驗證）
git add conf.d/prod-mariadb.yaml
git commit -m "feat(db-a): lower connection threshold to 70"

# 4. Push + 開 PR
git push origin feature/lower-connections
# → CI Stage 1 (Validate) 自動跑
# → CI Stage 2 (Generate) 自動算 blast radius、貼 PR comment

# 5. Reviewer 審核 blast radius → Approve → Merge

# 6. 手動觸發 Apply（或 ArgoCD 自動 sync）
# → ConfigMap 更新 → threshold-exporter hot-reload → Prometheus 使用新閾值
```

> ⚠️ **上面第 2 步的 validate 不會提醒你「漏設了什麼」。** 平台有一批 key 是**認得但不主張值**的（沒有平台值的 key；`validate-config` 的 `platform_defaults` 列逐個列出、附設了值的租戶數，但那一列一律是 PASS）：你不填，對應告警就永遠不會觸發，而且**驗證與 CI 全程綠燈、不會有任何錯誤訊息**——那是設計，不是漏掉的預設值（這些閾值只有你自己的 baseline 校準得出來）。執行期想收到提醒，可以訂閱 `_state_unset_thresholds`（預設關閉，見 [for-tenants](../getting-started/for-tenants.md)）。要看某個 tenant 目前漏了哪些，跑：
>
> ```bash
> da-tools diagnose <tenant> --config-dir conf.d/ --show-inheritance
> ```
>
> 輸出的 `declared` 段就是「你目前放棄了哪些保護」。⚠️ **你手上這顆映像（v2.9.0）的 `diagnose` 沒有這個段**——實測輸出只有 `chain` / `resolved` / `profile_name`，而且 rc=0、不會有任何提示。下一版映像起才有。完整的三類 key 判讀見[租戶快速入門指南](../getting-started/for-tenants.md)。 <!-- image-caveat: v2.9.0 -->

## 6. 多團隊 Sharded 模式

大型組織中，不同團隊可能各自維護自己的 `conf.d/` 目錄。合併多個來源用的是
`assemble_config_dir.py`。

⛔ **這一節目前只有本專案的維護者做得到。** 與本頁其他命令不同，`assemble_config_dir.py`
**沒有對應的 `da-tools` 子命令**，也沒有被打包進 `ghcr.io/vencil/da-tools` 映像——下面那行需要
一份本專案的原始碼 checkout，而本頁開頭的「前置條件」並沒有要求你有。若你需要這個能力，請開一張
issue；在那之前，可行的替代是在你自己的 CI 裡把各團隊的 `conf.d/` 複製到同一個目錄再跑
`da-tools validate-config`。⚠️ **失去的不是下面那個整棵樹的風險**：跨檔重複租戶 `validate-config` 照樣會報（實測 rc 1、`tenant_uniqueness` FAIL）。失去的是**同檔名跨來源**的偵測——而複製那一步會**靜默覆寫**其中一份，兩隊各給一份 `db-a.yaml` 時合併目錄只剩一個檔、`validate-config` 回 0。

本專案原始碼 checkout 裡的命令長這樣：

```bash
# 合併多團隊的 conf.d/ 到統一輸出
# （不需要也沒有 --validate：da-guard 驗證會點名的檔在組裝前一律拒絕、結束碼 2，#3206）
python3 scripts/tools/ops/assemble_config_dir.py \
  --sources team-dba/conf.d,team-app/conf.d,team-infra/conf.d \
  --output build/merged-config-dir
```

⚠️ **需要 da-guard**（[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）：租戶唯一性檢查經 `validate-config` 讀 conf.d，來源與輸出目錄也都經 `da-guard parse-tree` 讀（與 exporter 同一種讀法；有 da-guard 驗證會點名的路徑時在組裝前拒絕，#3206）。先 `make da-guard-build`、設 `DA_GUARD_BINARY=$PWD/.build/da-guard`（或改用 `make sharded-assemble`，它會自己建）；沒有時結束碼 2。

搭配 CI pipeline，各團隊只修改自己的 conf.d/，合併階段自動偵測衝突（如同一 tenant 出現在多個來源）。⛔ **偵測到就拒絕組裝**：同一個租戶 id 被兩個檔宣告時 exporter 會拒絕**整棵** config-dir，所以這一步非零退出、**不寫本輪的產物**，由你決定哪一個檔擁有那個租戶（[#1794](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1794)）。

**來源可以是分層的**：每個來源子目錄裡的檔放到輸出的相同相對路徑，根目錄與子目錄的 `_defaults.yaml` 照原樣繼承（[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）。根目錄的平台檔（`_defaults`、`_profiles`）兩個來源都有時第一個來源勝出（照舊）；其他同一路徑兩個來源內容不同（子目錄 `_defaults.yaml` 也算）就是衝突、結束碼 1。輸出是一個目錄；要部署成 ConfigMap，再對它跑 `make configmap-assemble`，子目錄檔會以路徑編碼的 key 出貨，由 exporter 解碼（chart 值 `thresholdConfig.pathEncoded`，預設開啟）（見 [GitOps 部署 §3](../integration/gitops-deployment.md#3-configmap-assembly)）。不要把同一棵 conf.d 的子目錄拆成多個來源：那樣會丟掉根目錄的 `_defaults.yaml`，子目錄的 `_defaults.yaml` 變成同層每個租戶的預設值。

⚠️ **這支工具不會清空 `--output`。** 它只複製進去，所以在 CI 裡反覆寫同一個目錄時，上一輪的載體會留著——**exporter 也會讀它們**。後果有兩種：來源端下架的租戶不會從產物消失（工具會列出這些殘留並把它們算進租戶唯一性的判定，`--output` 子目錄裡的也算——輸出是一棵樹、`configmap-assemble` 整棵出貨——但仍然組裝並回 0）；而拒絕的那一輪雖然不寫新東西，上一輪那份**完整、可 apply 的產物仍在原地**。建議每輪先清空輸出目錄，或把它視為只增不減。

## 7. 故障排查

| 問題 | 診斷 | 解法 |
|------|------|------|
| `da-tools: command not found`（rc 127） | `da-tools` 不是可安裝的執行檔，只是映像裡的進入點 | 加上 `docker run` 前綴或自建 alias，見本頁開頭的「Docker 使用模式」一節；取得映像見 [Migration Toolkit 安裝指南](../migration-toolkit-installation.md) |
| CI validate 失敗 | `da-tools validate-config --config-dir conf.d/` | 每個非 PASS 的檢查會附 `-> Suggested action:` 與 `-> See:`；加 `--json` 可得同樣資訊的機器可讀版。⚠️ **你手上這顆映像（v2.9.0）**只要 `conf.d/` 裡有**任何一個它處理不下去的檔案**，就是丟出 Python traceback 而不是報告（兩種模式皆然、stdout 零位元組）。⛔ **不要照著 traceback 找檔名**：只有 YAML 語法錯那一種的末尾會指出檔名與行號，其餘（存成非 UTF-8、頂層不是 mapping、`tenants:` 底下全被註解掉…）指的是 codec、位元組位移或**我們映像裡的路徑**——這裡不列窮舉，因為每次都會有沒列到的第 N 種。可靠的做法是二分法：把 `conf.d/` 的檔案分兩半各跑一次，縮到單一檔案為止。[#1448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1448) 已修，**下一版映像起**會照常印出報告，並在 `yaml_syntax` 那一列指名讀不到的檔案 <!-- image-caveat: v2.9.0 --> |
| 報告叫我「Remove unknown keys」，但那些 key 我還在用 | `da-tools validate-config --config-dir conf.d/` 的 `routes` 那一列（v2.9.0 映像是 `schema` 列） | ⛔ **先不要刪**。若你的 `_defaults.yaml` **沒有 `defaults:` 區塊**、是 `defaults: {}`，**或這棵樹根本沒有 `_defaults.yaml`**（最後這一種最常見），而且也沒有用 `optional_overrides:` 宣告任何 key，平台就沒有宣告任何 key，於是**每一個**租戶 override 都會被報成 `unknown key`——問題在平台側，不是你的租戶檔打錯字。⚠️ 上述三種形狀**不包含**寫成 `defaults:` 這個裸 key（值為 null）的那一種：你手上這顆映像對它是丟 `AttributeError`、rc=1、stdout 零位元組，走的是上一列、根本印不出任何建議（同樣到不了這一列的還有存成非 UTF-8 、頂層不是 mapping 的 `_defaults.yaml`）。**上述那三種形狀**才會走到這一列，而**你手上這顆映像（v2.9.0）對這三種印的建議是錯的**（照做會刪掉正在生效的閾值，且該次執行 exit 0）。修法是補上 `defaults:` 區塊——**這棵樹沒有 `_defaults.yaml` 就建一個**，被清空的才是「補回去」。下一版映像起這一列的建議改成：拼錯就改拼字，平台該提供的鍵在根層宣告，兩者都不是才刪（[#1448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1448)） <!-- image-caveat: v2.9.0 --> |
| 驗證全 PASS，但你改的東西沒生效 | `da-tools validate-config --config-dir conf.d/`（自己跑，不要只看 commit 時的綠勾） | 多數問題只會產生 **WARN**，而 WARN 不影響 exit code、也不會在 `git commit` 時顯示（pre-commit 只印失敗 hook 的輸出）。逐項對照 §2.2 的「違規時會擋下嗎」欄 |
| ConfigMap 更新後 exporter 沒反應 | 確認 `reloadInterval` 設定、檢查 exporter logs | `kubectl logs -l app=threshold-exporter -n monitoring` |
| Alertmanager 路由不生效 | `da-tools explain-route --tenant <name> --config-dir conf.d/` | 檢查四層合併順序 |
| CI validate 失敗：`kustomize/base/rendered is not the split of conf.d` | 改了 conf.d 卻沒重切，或手改了 `rendered/`；上方的 diff 是提交的版本（`-`）與重切結果（`+`）的差異 | 照訊息裡的指令重切並提交：`da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml`（裝了 pre-commit hook `da-render-shards` 就不會再發生） |
| 配置全綠、告警卻從來不觸發 | `da-tools diagnose <tenant> --config-dir conf.d/ --show-inheritance` | 該 key 若出現在 `declared` 段，代表平台認得它但不主張值（⚠️ v2.9.0 映像不印該段，見 §5）——**你不填就是靜默且無錯誤訊息**，填上你自己 baseline 校準出的值即可 <!-- image-caveat: v2.9.0 --> |

## 相關文件

- [架構與設計](../architecture-and-design.md) — 核心概念深入
- [CLI 參考](../cli-reference.md) — 所有 da-tools 命令
- [BYO Prometheus 整合](../integration/byo-prometheus-integration.md) — 帶入既有 Prometheus
- [BYO Alertmanager 整合](../integration/byo-alertmanager-integration.md) — 帶入既有 Alertmanager
- [租戶生命週期](tenant-lifecycle.md) — 上線到下架完整流程

---

**文件版本：** v2.9.0
**維護者：** Platform Engineering Team
