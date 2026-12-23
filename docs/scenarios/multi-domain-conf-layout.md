---
title: "場景：多域名階層式配置 — conf.d/ 目錄結構重構（v2.7.0）"
tags: [scenario, configuration, conf.d, hierarchy, multi-domain]
audience: [platform-engineer, operator, devops]
version: v2.9.0
lang: zh
---
# 場景：多域名階層式配置 — conf.d/ 目錄結構重構（v2.7.0）

> **Language / 語言：** **中文 (Current)** | [English](./multi-domain-conf-layout.en.md)

> **v2.9.0** | 相關文件：[ADR-200（架構決策）](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)、[ADR-201（繼承機制）](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)

## 背景與問題

### 為什麼需要階層式結構？

在平台成長過程中，tenants 數量從數十增至數百。原有的**平面結構**（所有 tenant 配置檔直接放在 `conf.d/`）面臨三個核心問題：

| 問題 | 影響 | 優先級 |
|------|------|--------|
| **檔案爆炸** | 300+ tenant YAML 檔全混在一起，難以定位單一 tenant | ⭐⭐⭐ |
| **跨域名配置重複** | Finance、Infra、Ops 三個業務域各有重複的預設值、告警閾值、receiver 設定 | ⭐⭐⭐ |
| **區域合規政策** | 歐盟 GDPR 要求 EU 資料在 eu-west，美國 SOC2 要求 US 資料在 us-east，現有結構無法表達 | ⭐⭐⭐ |
| **存取控制邊界** | Infra 團隊不應該看到 Finance tenant 配置；Finance DevOps 不該改到 Ops 的預設值 | ⭐⭐ |

### 平面結構的極限

```text
# 舊：conf.d/ 平面結構
conf.d/
├── tenant-finance-a.yaml          # Finance，US-East，Prod
├── tenant-finance-b.yaml          # Finance，US-East，Staging
├── tenant-finance-c.yaml          # Finance，EU-West，Prod
├── tenant-infra-d.yaml            # Infra，US-East，Prod
├── tenant-ops-e.yaml              # Ops，Global，Prod
├── ... (300+ 個檔案混在一起)
```

**痛點**：

1. 找到 Finance 的所有 tenant 需要 `grep` 檔案名
2. Finance、Infra、Ops 各自維護一份預設值副本 → 無法同步
3. 無法清楚表達「EU-West 預設值」或「Staging 預設值」的概念

## 解決方案：階層式配置設計

### 目錄結構

```text
conf.d/
├── _defaults.yaml                        # 全局預設值（所有 tenant 繼承）
│
├── finance/
│   ├── _defaults.yaml                    # Finance 域預設值
│   │   # 覆蓋全局預設，新增 Finance 特定的告警閾值、receiver、RBAC 策略
│   │
│   ├── us-east/
│   │   ├── _defaults.yaml                # Finance US-East 區域預設（例如 timezone, webhook 域名）
│   │   ├── prod/
│   │   │   ├── tenant-a.yaml             # Finance, US-East, Prod
│   │   │   └── tenant-b.yaml
│   │   └── staging/
│   │       └── tenant-c.yaml             # Finance, US-East, Staging
│   │
│   └── eu-west/
│       ├── _defaults.yaml                # Finance EU-West 區域預設（該區特有的閾值）
│       └── prod/
│           └── tenant-d.yaml             # Finance, EU-West, Prod
│
├── infra/
│   ├── _defaults.yaml                    # Infra 域預設值
│   └── prod/
│       └── tenant-e.yaml                 # Infra, Prod (無區域分隔)
│
└── ops/
    └── tenant-f.yaml                     # Ops tenant (純平面，無域名結構)
```

### 目錄語義

| 層級 | 含義 | 例 | 責任方 |
|------|------|-----|--------|
| `conf.d/_defaults.yaml` | 全局預設（signature algo, global receiver, 基礎 routing rule） | 所有 tenant 繼承 | Platform Admin |
| `conf.d/<domain>/_defaults.yaml` | 業務域預設（Finance/Infra/Ops 特定的告警閾值、owner） | Finance 所有 tenant 繼承 | Domain Lead |
| `conf.d/<domain>/<region>/_defaults.yaml` | 區域預設（timezone, compliance 政策, 地區 webhook） | Finance US-East tenant 繼承 | Regional Ops |
| `conf.d/<domain>/<region>/<env>/tenant-*.yaml` | 單一 tenant 配置（僅此 tenant 特有覆蓋） | 無（全部繼承） | Tenant Owner |

## 繼承與覆蓋 (Inheritance & Merge)

### 繼承鏈

每個 tenant 配置檔的 **有效配置** 是以下層級的**深度合併** (deep merge)：

```
全局預設 ← 域預設 ← 區域預設 ← 環境預設 ← Tenant 配置
```

例如 `finance/us-east/prod/tenant-a.yaml`：

```
有效配置 = merge(
  conf.d/_defaults.yaml,              # 層級 1
  conf.d/finance/_defaults.yaml,      # 層級 2
  conf.d/finance/us-east/_defaults.yaml,  # 層級 3
  conf.d/finance/us-east/prod/_defaults.yaml,  # (若存在) 層級 4
  conf.d/finance/us-east/prod/tenant-a.yaml   # 層級 5
)
```

### 深度合併語義

- **物件級** (dict)：遞迴合併，子鍵覆蓋父鍵
- **陣列級** (list)：子陣列替代父陣列（不是追加）
- **null 值**：**依欄位而定，沒有通則**——只有 `_routing` 的四個欄位是 opt-out，閾值 key 請用 `"disable"`（見本節末的說明與 [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)）
  
例：

```yaml
# 層級 2：conf.d/finance/_defaults.yaml —— 平台檔，所以閾值放在頂層 `defaults:`
# （不加引號的數字）。
defaults:
  mysql_connection_usage_percent: 90
  container_memory: 85
```

```yaml
# 層級 5：conf.d/finance/us-east/prod/tenant-a.yaml —— 租戶檔：值是加引號的字串。
tenants:
  tenant-a:
    mysql_connection_usage_percent: "95"    # 覆蓋：從 domain 的 90 提高
    # container_memory 未提 —— 繼承層級 2 的 85
```

> ✅ **路由面也走同一套目錄階層**（[#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)）：
> `generate-routes` 讀整棵樹，任何深度的租戶都有路由（da-guard 自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 起不判路由，樹上有路由時回 exit 4）。各層 `_defaults.yaml`
> **頂層**的 `_routing_defaults` 逐鍵淺合併（深層勝，`null` 沿用 ADR-201 既有的逐欄位規則；
> 子目錄把 `receiver` / `overrides` 寫成 `null` 是阻擋錯誤）；`_routing_enforced` 只認根目錄；
> `_routing_profiles.yaml` 與 `_domain_policy.yaml` 可放在子目錄、只作用於所在子樹；同一個
> 租戶 id 在多個檔案宣告是阻擋錯誤。完整語意見
> [ADR-201 §9](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#9-路由設定沿目錄逐層繼承)。
> ⚠️ 寫在 `defaults:` 區塊**裡**的 `_routing*` 仍不會被讀。v2.9.0 映像的路由面只讀頂層 <!-- image-caveat: v2.9.0 -->
>
> ✅ **`validate_config.py` 已於 [PR #1343](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1343)
> 改為遞迴**（conf.d 家族票 [#1911](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1911)）——它先前對階層目錄回報 `PASS / exit 0` 卻掃到 **0 個租戶**（不是擋下來，
> 是對從未讀過的目錄報綠燈）。其餘仍是平面的工具**不再靜默**：偵測到子目錄裡有設定檔時
> 會列出被跳過的檔案，所以「零租戶」不會再看起來像「沒問題」。支援面邊界見
> [ADR-200 §支援面邊界](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)。

### Null 值 Opt-Out（進階）

若 tenant-a 想「停用繼承來的 finance-channel receiver」（路由面只支援平面目錄，
所以以下路徑是平面的）：

```yaml
# conf.d/tenant-a.yaml
tenants:
  tenant-a:
    _routing:                    # 租戶覆蓋 _routing_defaults，對它
      receiver:                  # 指名的每個 key 生效 —— 這裡整個 receiver 被
        type: webhook            # **取代**（通知照送，只是換了目的地）
        url: "https://hooks.tenant-a.example.com/alerts"
```

> ℹ️ **顯式 `null` 退出繼承是分欄位的**（#1339、#2521）：schema 只允許 `_routing`
> 底下的 `group_by` / `group_wait` / `group_interval` / `repeat_interval` /
> `overrides` / `routes` 六個欄位寫 `null`。前四個的效果是產出的 route 省略該欄位；
> `overrides: ~`／`routes: ~` 等同 `[]`，清掉從 `_routing_defaults`／routing profile
> 繼承來的整串子路由。⚠️ 這是租戶層的寫法：子目錄層 `_routing_defaults` 的
> `overrides` 寫成 null，產生器照舊拒收（結束碼 2）。`_routing.receiver: ~`
> **仍被拒絕**——它會讓該租戶整條 route 消失、告警落到 catch-all。
> **閾值 key 一律用 `"disable"`**，不要用 `null`：`mysql_connection_usage_percent: ~` 與打到
> 一半的 `mysql_connection_usage_percent:` 對 YAML 完全相同，所以 schema 擋掉它。詳見
> [ADR-201 §4](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#4-閾值寫-null-等於這一層沒寫)。

## 操作指南

### 情景 1：從平面遷移到階層式

**前置**：確認現有 `conf.d/*.yaml` 結構

#### 步驟 A：乾跑 (Dry Run)

```bash
python scripts/tools/dx/migrate_conf_d.py --conf-d conf.d/ --dry-run \
  --infer-from metadata
```

輸出範例：

```
[DRY RUN] Processing 250 tenants...

Would move:
  conf.d/db-a.yaml → conf.d/finance/us-east/prod/tenant-a.yaml
  conf.d/db-c.yaml → conf.d/finance/eu-west/prod/tenant-c.yaml
  conf.d/ops-e.yaml → conf.d/ops/tenant-e.yaml

Would extract domain defaults into:
  conf.d/finance/_defaults.yaml (common keys: defaults.mysql_connection_usage_percent, _routing_defaults)
  conf.d/infra/_defaults.yaml

No changes made. Rerun with --apply to proceed.
```

#### 步驟 B：應用 (Apply)

```bash
python scripts/tools/dx/migrate_conf_d.py --conf-d conf.d/ --apply \
  --infer-from metadata
```

工具會自動：

1. 掃描所有 tenant，依 tenant YAML 內的 `_metadata.domain` 推斷域名
2. 依 `_metadata.region` / `_metadata.environment` 分組
3. 萃取共同鍵值到各層 `_defaults.yaml`
4. 移動 tenant 檔案到新目錄結構

遷移後執行 `da-tools validate-config` 驗證配置完整性。

#### 步驟 C：驗證

```bash
# 逐 tenant 檢查繼承鏈
python scripts/tools/dx/describe_tenant.py tenant-a --show-sources

# 輸出
tenant-a (finance/us-east/prod/tenant-a.yaml)
═════════════════════════════════════════════
Configuration sources (order of merge):
  1. conf.d/_defaults.yaml (global)
  2. conf.d/finance/_defaults.yaml (domain: finance)
  3. conf.d/finance/us-east/_defaults.yaml (region: us-east)
  4. conf.d/finance/us-east/prod/_defaults.yaml (environment: prod)
  5. conf.d/finance/us-east/prod/tenant-a.yaml (tenant-specific)

Effective configuration:
  mysql_connection_usage_percent: 90 (from: domain)
  container_memory: 85 (from: domain)
  ...
```

### 情景 2：加入新 Tenant（hierarchy-ready）

**1.** 建立目錄結構（若不存在）：

```bash
mkdir -p conf.d/finance/ap-south/prod
```

**2.** 建立 tenant 配置：把下面這份存成 `conf.d/finance/ap-south/prod/tenant-new.yaml`。

```yaml {.confd}
# conf.d/finance/ap-south/prod/tenant-new.yaml
tenants:
  tenant-new:
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
        channel: "#new-alerts"
    # 其他 tenant-specific 設定
```

**3.** 驗證（自動應用繼承）：

```bash
python scripts/tools/dx/describe_tenant.py tenant-new --show-sources
```

系統自動尋找：

- `conf.d/finance/ap-south/prod/_defaults.yaml` (若不存在，跳過)
- `conf.d/finance/ap-south/_defaults.yaml` (若不存在，跳過)
- `conf.d/finance/_defaults.yaml`
- `conf.d/_defaults.yaml`

### 情景 3：更新區域預設（bulk）

例：所有 EU-West tenant 需要更緊的 PostgreSQL 連線預算

把下面這份存成 `conf.d/finance/eu-west/_defaults.yaml`：

```yaml {.confd}
# conf.d/finance/eu-west/_defaults.yaml
defaults:
  pg_connections: 70          # EU-West 的連線預算較緊
  pg_replication_lag: 20
```

```bash
# 驗證：抽一個 eu-west tenant，確認已繼承 region 層預設
# （describe_tenant 無 region filter；逐 tenant 或 --all 檢視）
python scripts/tools/dx/describe_tenant.py tenant-d --show-sources
```

### 情景 4：混合模式（平面 + 階層）

遷移可以**漸進式進行**，新 tenant 用階層式，舊 tenant 保持平面：

```bash
conf.d/
├── _defaults.yaml
├── finance/                        # ← 新域名結構
│   ├── _defaults.yaml
│   └── us-east/prod/tenant-a.yaml
├── tenant-legacy-b.yaml            # ← 舊平面（仍支援）
└── ops/
    ├── _defaults.yaml
    └── tenant-e.yaml
```

系統同時支援：

- 純平面檔名：`conf.d/tenant-*.yaml`
- 階層式路徑：`conf.d/<domain>/.../<env>/tenant-*.yaml`
- 域名目錄但平面檔：`conf.d/<domain>/tenant-*.yaml`

## 工具支援

### 核心工具

| 工具 | 用途 | 版本 |
|------|------|------|
| `migrate_conf_d.py` | 平面→階層遷移，乾跑/應用 | v2.7.0+ |
| `describe_tenant.py` | 顯示 tenant 有效配置 + 繼承鏈 | v2.7.0+ |
| `da-tools validate-config` | 檢查配置正確性、重複、衝突 | v2.7.0+ |

### 使用範例

```bash
# 1. 快速檢查某 tenant 的有效值（JSON 輸出 + jq 取單一鍵）
python scripts/tools/dx/describe_tenant.py tenant-a --format json | jq '.effective_config'

# 2. 找到所有 Finance tenant（階層式佈局下 finance tenant 在 conf.d/finance/ 下）
find conf.d/finance -name 'tenant-*.yaml'

# 3. 驗證配置無誤
da-tools validate-config --config-dir conf.d/

# 4. 生成 configuration report（用於審計；--all 匯出所有租戶有效配置）
python scripts/tools/dx/describe_tenant.py --all --format json --output audit.json
```

## 注意事項

### ✅ 支援的特性

- ✅ 目錄可以任意深：exporter 與 `da-tools` 掃描 `conf.d/` 都沒有層數上限
- ✅ 平面與階層可混用：直接放在 `conf.d/` 根目錄的舊 tenant 檔照常載入，只繼承根目錄的 `_defaults.yaml`

### ⚠️ 限制與陷阱

1. **`_` 開頭的檔案是平台檔，不是 tenant 檔**：tenant 由檔案內 `tenants:` 的 key 決定，不看檔名。子目錄裡的 `_defaults.yaml` 若寫了 `tenants:`，那段不會載入，exporter 會印 `WARN: tenants: block in nested platform file ... ignored`
2. **陣列只替代、不追加**：子層寫了 list 就整個取代父層的。要多加一個 receiver，得把父層的也一起列出
3. **目錄 symlink 不會跟進**：例如 ConfigMap `items[].path` 帶 `/` 時 kubelet 建的 `team-a -> ..data/team-a`，底下的檔案不會載入，exporter 會 WARN。做法見[疑難排解](../troubleshooting.md#sha-256-熱重新加載延遲)

### 🛡️ 能接上的檢查（要自己接，不是預設就有）

這個目錄布局本身不帶任何自動檢查。能擋錯的是 `da-tools validate-config`，要接到你自己的 CI 或 pre-commit：

- 它實際驗什麼、哪些只給 WARN 不擋：見 [GitOps CI 整合 §2.2](gitops-ci-integration.md#22-stage-1-validate)
- 每次改 `conf.d/` 就在本機跑：見 [§4 Pre-commit Hooks](gitops-ci-integration.md#4-shift-leftpre-commit-hooks)

## 相關資源

| 資源 | 相關性 |
|------|--------|
| [ADR-200：階層式 conf.d 設計決策](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) | ⭐⭐⭐ |
| [ADR-201：繼承機制與雙重雜湊](../adr/201-conf-d-defaults-are-inherited-level-by-level.md) | ⭐⭐⭐ |
| [`da-tools` CLI 參考](../cli-reference.md) | ⭐⭐ |
| ["場景：租戶完整生命週期管理"](tenant-lifecycle.md) | ⭐⭐ |
| ["場景：多叢集聯邦架構"](multi-cluster-federation.md) | ⭐ |
