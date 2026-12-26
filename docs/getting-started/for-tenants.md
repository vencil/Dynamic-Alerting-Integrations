---
title: "Tenant 快速入門指南"
tags: [getting-started, tenant-onboard]
audience: [tenant]
version: v2.9.0
lang: zh
---
# Tenant 快速入門指南

> **Language / 語言：** **中文 (Current)** | [English](./for-tenants.en.md)

> **v2.9.0** | 適用對象：租戶（Tenant）管理者、DBA、SRE
>
> 相關文件：[Migration Guide](../migration-guide.md) · [Architecture](../architecture-and-design.md) §2 · [Rule Packs](../rule-packs/README.md) · [告警設計入門](../alerting-design-fundamentals.md)

> 💡 **想先玩玩看？** [`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) 一鍵起一個 self-service 試玩環境（Tenant Manager UI + 2 個 demo 租戶），不必等 Platform Team 部署就能體驗閾值調整 + Saved View。

## 你的上手路徑

1. **先把整套跑起來**（看大圖像）→ [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)：`docker compose up oauth2-proxy`，開瀏覽器看 Tenant Manager。
2. **深入你的主要介面** → [da-portal QUICKSTART](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/QUICKSTART.md)（瀏覽器試算閾值、管理自訂告警 / Saved View）。
3. **實際配置你的 tenant** → 本指南下方的「30 秒快速配置」與常見操作。

## 你需要知道的三件事

**1. 你的監控已經啟用了。** 平台預載的 Rule Pack 涵蓋 MariaDB、PostgreSQL、Redis、MongoDB、Elasticsearch、Kafka 等。只要你的 exporter 在跑，alert rules 就已經生效。

**2. 你只需要管理一個 YAML 檔案（或用 Web UI）。** 你自己的自訂都在 `conf.d/<tenant>.yaml`，包括閾值調整、通知路由、維護窗口。如果 Platform Team 部署了 da-portal，可以用 [Tenant Manager](../assets/jsx-loader.html?component=tenant-manager) 在瀏覽器裡直接改閾值與自訂告警；維護／靜默模式由 UI 產生 YAML 片段，貼進你的租戶檔；路由仍然改 YAML。

**3. 有預設值的 key，你不一定需要改。** 除非你的業務場景需要更嚴格或更寬鬆的閾值，否則 `_defaults.yaml` 的預設已足夠；但有一批 key 平台刻意不給預設，不填就不告警，見下方 ⚠️。

## 30 秒快速配置

最小可用 tenant 配置只需要兩行：

```yaml
# conf.d/my-tenant.yaml
tenants:
  my-tenant: {}
```

這會讓你的 tenant 使用**平台目前供給的**預設閾值，沒有自訂路由（alert 會發到 Alertmanager 的 default receiver）。

⚠️ **「預設閾值」不等於「全部閾值」；而「設得動」也不等於「告警活了」。** 平台給值的 key 只有少數，由讀取端內建（根層 `_defaults.yaml` 不必另寫這些值）。其餘 key 分**兩類**，都不需要平台 operator 先動手：

- **平台不給值的 key**（目前 44 個）— 讀取端的內建層以 off 宣告它們：你直接在自己的 `conf.d/<tenant>.yaml` 填值就生效，根層 `_defaults.yaml` 不必寫進 `defaults:` 或列在 `optional_overrides:`（[#4163](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4163)）。但平台刻意不給它們預設值，所以**你不填就是靜默，預設也不會有任何錯誤訊息**（可以訂閱提醒，見下方的 `<Pack>ThresholdNotConfigured`）——那是設計，不是漏掉的預設：這些閾值（例如 Oracle PGA 佔 `PGA_AGGREGATE_LIMIT` 的比例、DB2 每 5 分鐘的 deadlock 次數、MariaDB 的 `mysql_threads_running`——健康的 running threads 數隨主機 CPU 核數而定，#3778）只有你自己的 baseline 校準得出來，平台替你選一個數字，**兩個方向都可能出錯**——可能對你的正常運作誤警，也可能寬到接不到真的故障。⚠️ 別把它讀成「平台的數字一律偏低」：目前量到的反例都是誤警方向，但沒量到漏抓不代表不會漏抓。平台自家參考庫實際量到反例的 key，會逐條標在該規則包標頭（`rule-packs/rule-pack-<pack>.yaml`）該 key 底下（`⚠ 參考庫實測反例`），沒有標的就是沒測過。
- **`<base>_critical`**（目前 37 個）— **你今天就設得動**，不必先寫 base：base 由內建層給平台值或 off，只寫 `<base>_critical` 也送出 critical 告警列，但 base 沒有值（平台也沒給）時，warning 告警仍然不會響。只有這些鍵有對應的 critical 告警；替平台認得的其他鍵寫 `_critical` 不會被擋，但也**不會響**（哪些鍵有，看 Tenant Manager 的「加上 critical」按鈕，或規則包標頭有沒有列出 `<base>_critical`）。基本鍵已寫成 `"90:critical"` 時不能再寫 `<base>_critical`：兩者是同一個閾值，寫入會被拒收。

第一類你沒填時：沒有閾值 series ⇒ 規則配不到 ⇒ 回空，這是 config-driven join 的機制本身。

**想知道哪些告警因此靜默，可以訂閱提醒**（[#1175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1175)，預設關閉）。前提是根層 `_defaults.yaml` 的 `state_filters:` 有 `unset_thresholds`：`scaffold-tenant` 與 `da-tools init` 產生的 conf.d 會帶，其他方式準備的 conf.d 要先請平台在根層加上，否則租戶寫了也不會生效。之後在你的租戶檔寫 `_state_unset_thresholds: "enable"`（平台若已在 `state_filters:` 把 `unset_thresholds` 設成 `default_state: "enable"`，就不必自己寫；不想收則寫 `"disable"`）。之後對平台不出貨值、而你這邊沒有送出任何門檻值的 key，若這個 pack 的 exporter 正在為你回應，30 分鐘後會發 info 告警 `<Pack>ThresholdNotConfigured`（例如 `RedisThresholdNotConfigured`），標籤 `key` 是那個 key；寫一個門檻值就會啟用，不必平台先宣告。不需要某條告警就對那個 key 寫 `"disable"`，該則提醒隨之結束。寫了但不會被送出的值（打錯字、讀不了的值）不算設定；只寫 `<key>_critical` 算設定。維護模式下不發。

訂閱之後還會收到 `ContainerMemoryLimitMissing`（[#5137](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5137)）：列出你運行中、沒設記憶體上限的容器（依容器名稱合併計數，最多列 10 個名稱；完整清單查 `tenant:containers_without_memory_limit:count{tenant="<你的租戶>"}`）。`PodContainerHighMemory` 比的是用量佔 `resources.limits.memory` 的百分比，沒設上限（或寫成 0）就沒有分母，**永遠不會響**，出事後才可能有 `ContainerOOMKilled`；節點記憶體不足時的驅逐則沒有專屬告警。替容器設上限就會納入告警。只在 Pod 層級（`spec.resources`）設的上限看不到，所以那種容器也會被列出來，而且一樣沒有記憶體用量告警。把 `container_memory` 寫成 `"disable"` 的租戶不會收到這一則；寫 `_state_unset_thresholds: "disable"` 則連 `<Pack>ThresholdNotConfigured` 一起停。

**不確定某個 key 落在哪一類？不要用眼睛判**——下面〈自助驗證 › 檢視繼承鏈〉那一行指令會直接把答案分段列出來。

`_defaults.yaml` 通常就在你編輯 `<tenant>.yaml` 的**同一個 `conf.d/` 目錄**裡（CODEOWNERS 限制的是誰能**改**它，不是誰能**讀**），所以多數情況下你自己看得到、也跑得動那行指令。只有當你的組織把平台檔放在你存取不到的來源時（例如多團隊 sharded 模式，見 [GitOps CI/CD 整合指南](../scenarios/gitops-ci-integration.md)），才需要向平台 operator 索取**整份根層 `_defaults.yaml`**（它的 `defaults:` 只放平台方的覆寫與退出；規則包的閾值內建在讀取端，不在檔裡）。

## 常見操作

### 調整閾值

**用 Tenant Manager**：在租戶卡片按「閾值」。畫面依你宣告的 exporter（`_expected_exporters`）列出每個閾值，並告訴你有幾項保護未啟用。還沒寫過的閾值在它的基本鍵旁邊加：「加上 critical」加 critical 閾值；`container_cpu`、`container_memory` 另有「加上版本閾值」，只對某個版本生效（見[版本感知閾值](../scenarios/version-aware-thresholds.md)）。改好按「儲存」，只會動到你改的鍵；平台若用 PR 模式，會開一個 PR，合併後才生效。

**直接改 YAML**：

```yaml
tenants:
  my-tenant:
    mysql_connection_usage_percent: "70"           # 連線使用率警告閾值（佔 max_connections 的 %，預設 80）
    mysql_connection_usage_percent_critical: "95"  # 連線使用率 critical 閾值（%）
    container_cpu: "60"           # 容器 CPU 警告閾值（預設 80）
```

三態設計（**限有平台預設的 key**）：每個指標可以設定 **自訂值**、**省略**（用預設）、或 `"disable"`（停用）。

⚠️ 上面第一類（平台不給值的 key）沒有平台預設可回退，**省略＝沒有值＝不產生 series**，不是「用預設」；那一格實際只有「填」與「不填（靜默）」兩態。

> 💡 **互動工具** — 想即時檢查你的 YAML 語法與結構（只查語法，值的語意以 exporter 為準）？試試 [YAML Playground](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/playground.jsx)。不確定閾值怎麼設？用 [Threshold Calculator](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/threshold-calculator.jsx) 從 p50/p90/p99 推算。

```yaml
tenants:
  my-tenant:
    mysql_connection_usage_percent: "70"       # 自訂
    # mysql_replication_lag 省略   → 用 _defaults.yaml 的預設值
    container_memory: "disable"   # 停用此 alert
```

### 加自訂告警（不寫 PromQL）

平台預設的告警之外，你可以加自己的。**最簡單的方式：用 Self-Service Portal 的 Recipe Builder**——選一個 recipe（threshold / rate / ratio / forecast …）、填參數，它會幫你產生配置，全程不寫 PromQL。

進階使用者也可在 `conf.d/<tenant>.yaml` 的 `_custom_alerts` 直接宣告，語法見 [threshold-exporter §自訂告警](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#45-自訂告警-_custom_alerts)。

> **3 個要注意的地雷**：
> 1. 你的 metric **必須帶 `tenant` label**（平台規則用 `on(tenant)` 聯接），否則規則會**靜默不觸發**——多租戶 scrape 通常靠 relabel 注入。
> 2. `absence` recipe 對**從沒出現過**的 metric 會**立即觸發**（防呆 guard 尚未 ship）；初次導入請先讓該 metric 至少出現一次。
> 3. `threshold` / `rate` 以 `max`/`sum` 聚合成每個租戶一個值（租戶跨多個叢集時是每個叢集一個值），會**吃掉 `device` / `instance` 等子 label**（alert 只說「最差的」、不說是哪一個）。

> **你的租戶跨多個叢集時**：每個叢集各自計算、各自比對閾值，告警帶 `da_cluster` 指出是哪個叢集。`rate`、`ratio`、`slo_burn_rate` 這類加總或算比值的 recipe 因此**不再把各叢集合在一起算**（行為變更：兩個叢集加起來才超過閾值的情況不再告警）。只有 `absence` 例外：任一個叢集有該指標就算存在。閾值仍是整個租戶一組。詳見 [ADR-401「多叢集同租戶」](../adr/401-multi-cluster-deployment.md)。

#### 範例：某個 RabbitMQ 佇列沒有消費者

平台沒有內建這條告警：有些佇列本來就沒有消費者（例如 dead-letter 佇列），只有你知道哪些佇列一定要有。指名佇列來宣告：

```yaml
tenants:
  my-tenant:
    _custom_alerts:
      - recipe: threshold
        name: orders_queue_no_consumer
        metric: rabbitmq_queue_consumers
        selectors: {vhost: "/", queue: orders}
        op: "<"
        window: 5m
        threshold: "1:critical"
        for: 5m
      - recipe: absence
        name: orders_queue_gone
        metric: rabbitmq_queue_consumers
        selectors: {vhost: "/", queue: orders}
        window: 5m
        threshold: "1:critical"
```

- 需要 RabbitMQ 開啟 `prometheus.return_per_object_metrics = true`，否則指標沒有 `queue` label。
- `vhost` 與 `queue` 要一起寫：不同 vhost 可以有同名的佇列，只寫 `queue` 會把它們混在一起，其中一個不見時也不會響。
- 名稱打錯，或佇列被刪掉時，第一條不會響，由第二條 `absence` 抓；整個指標停止回報時它也會響。`absence` 的 `threshold` 只用來帶嚴重度。
- 要設好 `_routing`（見下一節）才會通知到你。

### 設定 Alert 通知路由

```yaml
tenants:
  my-tenant:
    _routing:
      receiver:
        type: "slack"
        api_url: {secret: {key: slack-api-url}}
        channel: "#my-team-alerts"
      group_wait: "30s"
      repeat_interval: "4h"
```

支援的 receiver 類型：`webhook`、`email`、`slack`、`teams`、`rocketchat`、`pagerduty`。

### 使用 Profile 繼承

如果多個 tenant 有類似配置，可以使用 Profile 來避免重複：

```yaml
# conf.d/my-tenant.yaml
tenants:
  my-tenant:
    _profile: "standard-db"      # 繼承 _profiles.yaml 中的 standard-db
    mysql_connection_usage_percent: "50"       # 這會覆蓋 profile 的值
```

繼承順序：`_defaults.yaml` → `_profiles.yaml` → tenant 自訂值。Tenant 的值永遠最優先。

### Using Routing Profiles (v2.1.0)

如果 Platform Team 定義了共用的路由設定檔（`_routing_profiles.yaml`），你可以透過 `_routing_profile` 引用，無需重複寫 `_routing`：

```yaml
tenants:
  my-tenant:
    _routing_profile: "team-sre-apac"   # 使用共用的路由設定檔
    _routing:
      repeat_interval: "2h"             # 可覆蓋 profile 中的個別欄位
```

四層合併順序：`_routing_defaults` → profile → tenant `_routing` → `_routing_enforced`。你的 `_routing` 欄位永遠優先於 profile。偵錯工具：`da-tools explain-route --config-dir conf.d/ --tenant my-tenant`。

### 進入維護模式

不改 YAML 也可以：在 Portal 的租戶管理器選取租戶，按「維護模式」或「靜默模式」，就能開始（結束時間必填）、提前結束，或清除已到期的設定。直接寫 YAML 的話：

```yaml
tenants:
  my-tenant:
    _state_maintenance:
      enabled: true
      expires: "2099-03-15T06:00:00Z"   # 自動恢復
      reason: "Planned DB migration"
```

維護模式下，`maintenance: mute` 的告警不觸發（PromQL 層抑制；閾值類與自訂告警都是 `mute`）；叢集存活、exporter 缺席與單實例 critical 停機（如 `OracleDatabaseDown`）這類告警是 `page`，照常觸發，逐條見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的「維護期間」欄，範圍見 [config-driven §2.7](../design/config-driven.md#27-三態運營模式-operational-modes)。到期後自動恢復。

開關寫 `enabled: true`（YAML 布林）或 `target: enable`；要關掉就寫 `enabled: false`／`target: disable`，或整個值寫 `disable`。純量只認 `enable` 與 `disable`（及其別名）——`"yes"`、`"true"`、`"1"` 這類值**不會**開啟維護模式，exporter 會印 WARN、tenant-api 會拒收；物件只寫 `recurring:` 不寫開關時，維護模式只在每個週期窗內開啟（threshold-exporter 自己判斷，窗內 `mute` 的告警不觸發，[#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)）；不寫開關但同時寫了 `expires`，維護模式從現在開到 `expires` 為止，週期窗內也開（`expires` 不限制週期窗）。週期窗寫成 `- weekdays: [sun]` 加 `window: "02:00-06:00"`；舊的 `cron` + `duration` 寫法不再接受，整個值不被讀、維護**不開啟**。完整讀法見 [config-driven §2.7](../design/config-driven.md#27-三態運營模式-operational-modes)（[#3620](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3620)）。

> **時區：** `expires` 使用 RFC 3339 格式（含時區），排程式閾值的 `window` 和 recurring maintenance 的 `weekdays`／`window` 均使用 **UTC 時區**；跨午夜的週期窗算在開始那天。

### PostgreSQL 的 primary 不在這個叢集

`PostgreSQLNoPrimary`（critical）在一個叢集裡有回應的 PostgreSQL 全是 standby 時觸發。如果這是你的設計（primary 在另一個叢集，或在平台沒有監控的地方），開啟這個開關：

```yaml
tenants:
  my-tenant:
    _state_pg_primary_elsewhere: "enable"
```

開關對整個租戶生效：開啟後，你的每個叢集都不再檢查有沒有 primary。前提是根層 `_defaults.yaml` 的 `state_filters:` 有 `pg_primary_elsewhere`；`scaffold-tenant` 與 `da-tools init` 產生的 conf.d 會帶，既有的 conf.d 要請平台補上。這條告警需要 postgres_exporter v0.13.0 以上（更舊的版本不提供主從角色）。

### 靜默特定嚴重度

```yaml
tenants:
  my-tenant:
    _silent_mode:
      target: "warning"                  # 只靜默 warning
      expires: "2099-03-13T12:00:00Z"
      reason: "Known noisy alert during migration"
```

靜默模式下，alert 仍然會觸發（TSDB 有記錄），但 Alertmanager 不會發通知。

### 注入 Runbook / Owner / Tier

```yaml
tenants:
  my-tenant:
    _metadata:
      runbook_url: "https://wiki.example.com/my-tenant"
      owner: "dba-team"
      tier: "tier-1"
```

所有租戶告警（閾值、停機、exporter 缺席、哨兵、自訂告警）都會把這三個值帶進 annotation，出現在通知裡；沒設 `_metadata` 時三個值是空字串，告警照常觸發。

## 你會收到的通知

Alert 通知中的 `summary` 和 `description` 是為你（Tenant）撰寫的，告訴你：

- **什麼東西出了問題**（e.g., "High connections on my-tenant"）
- **具體數值**（e.g., "150 threads connected"）
- **你可以做什麼**（在 description 或 runbook 中）

> 如果你的 Platform 團隊啟用了 `_routing_enforced`，他們會同時收到 platform 視角的摘要（`platform_summary`），內容偏向容量規劃和升級判斷。你不需要關心這部分 — 你的通知不受影響。

> 💡 **互動工具** — 想知道你會收到哪些告警？用 [Self-Service Portal](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/self-service-portal.jsx) 的「告警預覽」分頁模擬。選 Rule Pack 不確定？試試 [Rule Pack Selector](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/rule-pack-selector.jsx)。

## 自助驗證

### 驗證配置

```bash
# 一站式驗證（YAML 語法 + Schema + Route + Profile）
python3 scripts/tools/ops/validate_config.py --config-dir conf.d/
```

> 直接跑 `validate_config.py` 需要 da-guard：先 `make da-guard-build` 並設 `DA_GUARD_BINARY=.build/da-guard`（da-tools 映像已內建）；詳見 [validate-config 的前置需求](../cli-reference.md#validate-config)。

### 檢視繼承鏈

```bash
# 看你的 tenant 最終解析出哪些閾值
python3 scripts/tools/ops/diagnose.py my-tenant \
  --config-dir conf.d/ --show-inheritance
```

> 同樣需要 da-guard（`DA_GUARD_BINARY`，同上）：值是 exporter 實際送出的（`/metrics`），不是 Python 讀出來的；詳見 [diagnose](../cli-reference.md#diagnose)。

輸出分兩段，對應上面〈30 秒快速配置〉講的兩類 key：

- **`resolved`** — 你這個 tenant **已經有值**的 key（不論值來自平台預設、profile 還是你自己填的）。
- **`declared`** — 平台**認得但不主張值**、你這邊還沒有值的 key（第一類：根層 `optional_overrides:` 列的，加上內建層以 off 宣告的）。這些**你填了就生效、不填就是靜默**（預設沒有錯誤訊息；要提醒就訂閱 `_state_unset_thresholds`，見上方），所以這一段實質上就是「你目前放棄了哪些保護」的清單。

⚠️ 第二類（`<base>_critical`）你沒填時**兩段都不會出現**：`_critical` 不進宣告清單，所以不在 `declared`；還沒有值，所以不在 `resolved`。這一類不用判：有 critical 告警的鍵今天都設得動（見〈30 秒快速配置〉的第二類）。

### 預覽配置變更影響

```bash
# 比較 before / after 的 blast radius
python3 scripts/tools/ops/config_diff.py \
  --old-dir conf.d.baseline --new-dir conf.d/
```

### Check Alert Quality (v2.1.0)

```bash
# 查看你的 tenant 告警是否有 noise（震盪）/ stale（閒置）等品質問題
da-tools alert-quality --prometheus http://localhost:9090 --tenant <your-tenant-id>
```

輸出：每個 tenant 的品質分數（0–100）和具體問題清單。

## 產生配置（互動式）

第一次接入？使用 scaffold 工具：

```bash
python3 scripts/tools/ops/scaffold_tenant.py
```

它會問你幾個問題（DB 類型、通知方式），然後自動產生完整的 YAML 檔案。

## 常見問題

**Q: 我修改了 YAML 後多久生效？**
A: 以 Helm chart 部署時，你的變更合併後由平台的 GitOps 流程切成新的 ConfigMap 切片並 `helm upgrade`，exporter 以 rolling restart 換上新設定，你不需要做任何事；花多久取決於那條流程。exporter 讀的是一個內容會就地更新的目錄時，它每 15 秒檢查 SHA-256 hash，偵測到變更後 hot-reload，不需重啟。

**Q: 我可以只用部分 Rule Pack 嗎？**
A: 不需要用的 Rule Pack 不會產生 alert（沒有對應的 exporter metric = 沒有數據 = 不觸發）。如果你想完全移除，Projected Volume 的 `optional: true` 機制允許安全卸載（必載的 liveness、operational、platform 除外）。

**Q: _profile 和直接設定有什麼差別？**
A: Profile 是填充（fill-in），只在 tenant 沒有設定該 key 時生效。你的直接設定永遠優先。

**Q: 我怎麼知道現在有哪些 metric key 可以設定？**
A: 跑上面〈自助驗證 › 檢視繼承鏈〉那一行——輸出的 `resolved` / `declared` 兩段就是答案，該節也說明了為什麼 `<base>_critical` 不會出現在其中任何一段。每個 key 的單位與建議起點則在各 Rule Pack YAML 的頂部註解。

> 💡 **第一次上線？** 從 [互動式入門精靈](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx) 開始：選「租戶」與你的目標，它會列出接下來該開的工具與文件，並記下你勾選完成的步驟。想在瀏覽器中觀看完整的平台運作流程？[Platform Demo](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/platform-demo.jsx) 展示真實場景。所有工具見 [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/)。企業內網環境可用 `da-portal` Docker image 自建：`docker run -p 8080:80 ghcr.io/vencil/da-portal`（[部署說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/README.md)）。

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["Tenant 快速入門指南"](for-tenants.md) | ⭐⭐⭐ |
| ["Migration Guide — 遷移指南"](../migration-guide.md) | ⭐⭐ |
| ["Domain Expert (DBA) 快速入門指南"](for-domain-experts.md) | ⭐⭐ |
| ["Platform Engineer 快速入門指南"](for-platform-engineers.md) | ⭐⭐ |
