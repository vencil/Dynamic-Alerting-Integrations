---
title: "多租戶客製化規則治理規範 (Custom Rule Governance Model)"
tags: [governance, custom-rules]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# 多租戶客製化規則治理規範 (Custom Rule Governance Model)

> **Language / 語言：** **中文 (Current)** | [English](./custom-rule-governance.en.md)

> **受眾**: Platform Engineering、Domain Experts (DBA/Infra)、Tenant Tech Leads
> **版本**: v2.9.0
> **相關文件**: [架構與設計](architecture-and-design.md)、[規則包目錄](rule-packs/README.md)、[遷移指南](migration-guide.md)

---

## 1. 目的

Dynamic Alerting 平台的核心價值在於 **O(M) 複雜度**：定義 M 種指標類型一次，所有 Tenant 透過 Config 調整閾值，不需要每個 Tenant 維護自己的 PromQL。

然而在企業實務中，部分 Tenant 的告警需求無法單靠閾值差異涵蓋，可能涉及不同的條件組合或業務場景。本規範定義三層治理模型，在保持 O(M) 效能優勢的前提下，提供結構化的客製化路徑。

---

## 2. 三層治理模型

```mermaid
flowchart TD
    A["我需要一個新的告警"] --> B{"現有指標 +<br/>不同閾值？"}
    B -- YES --> T1["Tier 1 — Standard<br/>修改 tenant.yaml<br/>覆蓋率 ~80-85%"]
    B -- NO --> C{"現有指標的<br/>複合條件？"}
    C -- YES --> D{"有對應的<br/>Pre-packaged Scenario？"}
    D -- YES --> T2a["Tier 2 — Pre-packaged<br/>啟用該 Scenario"]
    D -- NO --> E{"具共性？"}
    E -- YES --> T2b["Tier 2 — Pre-packaged<br/>Domain Expert 建立新 Scenario<br/>覆蓋率 ~10-15%"]
    E -- NO --> T3["Tier 3 — Custom<br/>Change Request 流程<br/>目標 ≤5% of rules"]
    C -- NO --> F["評估是否為<br/>平台應涵蓋的範疇"]

    style T1 fill:#d4edda,stroke:#28a745
    style T2a fill:#cce5ff,stroke:#007bff
    style T2b fill:#cce5ff,stroke:#007bff
    style T3 fill:#fff3cd,stroke:#ffc107
```

### 2.1 Tier 1 — Standard（Tenant 自助設定）

**覆蓋率**: 約 80–85% 的 Tenant 需求

Tenant 透過 `tenant.yaml` 自助管理以下設定，不接觸 PromQL：

**閾值控制**（三態）：

```yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "85"           # Custom: 自訂閾值（連線使用率，佔 max_connections 的 %）
    # container_cpu:                               # Default: 不寫這個 key，沿用上層的值——子目錄 _defaults.yaml 有設就用它，否則是根目錄的平台預設值（空字串不是合法的值）
    mysql_replication_lag: "disable"               # Disable: 關閉此告警
    mysql_connection_usage_percent_critical: "95"  # 多層嚴重度（_critical suffix）
    "mysql_connection_usage_percent{instance='db-primary:3306'}": "75"  # 維度標籤篩選（label 須在根 _defaults.yaml 的 dimensions: 為該 base 宣告；出貨的 Rule Pack 以 max by(tenant) 合成單一租戶門檻，#3475）
```

**運營模式控制**：

```yaml
    # Silent Mode — TSDB 有紀錄但不通知（支援 auto-expiry）
    _silent_mode:
      target: "warning"
      expires: "2099-04-01T00:00:00Z"
      reason: "Q1 效能調校期間"

    # Maintenance Mode — 完全不觸發 alert
    _state_maintenance: "enable"       # 或 {target, expires, reason} 結構化格式

    # Severity Dedup — warning + critical 同時存在時只通知 critical
    _severity_dedup: "enable"          # default | "enable" | "disable"
```

**Alert Routing**（自選 receiver + timing）：

```yaml
    _routing:
      receiver:
        type: slack                    # webhook | email | slack | teams | rocketchat | pagerduty
        api_url: {secret: {key: slack-api-url}}
      group_wait: "30s"                # 5s–5m，平台 guardrails 自動 clamp
      repeat_interval: "4h"            # 1m–72h
      # Per-rule override— 特定 alert 走不同 receiver
      overrides:
        - alertname: "MariaDBReplicationLag"
          receiver:
            type: pagerduty
            service_key: {secret: {key: pagerduty-service-key}}
```

`_routing` 通道現在同時遞送 custom alerts（`component="custom"`）：page-mode recipe 照租戶的 `_routing`（含 `routes` 與 per-rule overrides）分流，但沿用 custom 隔離子樹的 debounce（`group_wait` 30s／`group_interval` 5m、`group_by [tenant, alertname]`），不套用 tenant `_routing` 主層的 timing（子路由自己宣告的 timing 與 `group_by` 照樣生效）。無**有效** `_routing` 的租戶（既無顯式 `_routing`、也無適用的 `_routing_defaults`／profile 繼承），其 custom alerts 留在平台 firehose（AM UI 可見、不發通知）；要讓租戶完全不收 custom 通知，正解是 `_routing: disable`——純繼承 defaults 的租戶同樣會收到投遞。

⚠️ 出貨的 base（`k8s/03-monitoring/configmap-alertmanager.yaml`）裡 `custom-alerts-firehose` **沒有 integration**，所以落到那裡的 page-mode custom alert 實際上**不會通知任何人**。`generate-routes` 會對這種租戶報出（#1211）：租戶有 exporter 實際 serve 的 page-mode custom alert（`mode` 未寫或 `page`）、卻沒有投遞子路由時，每個租戶一行 WARN，`--findings-json` 裡是 `custom_alert_undelivered`。`--output-configmap`／`--output-alertmanager`／`--apply` 看得到要寫出的 firehose：有 integration 就不報；沒有時 `--strict` 升為 ERROR、結束碼 1、不寫檔。租戶自己寫 `_routing: disable` 是刻意退出，照報但 `--strict` 不升級；`--validate` 看不到 firehose，照報 WARN 並註明沒檢查到。修法三選一：替租戶加 `_routing`、把告警設成 `mode: silent`，或替 firehose 接上 integration（接法與 IM 限流的注意事項見該 receiver 在 base 裡的註解）。細節見 [CLI 參考](cli-reference.md)。

> **工具支援**：`da-tools scaffold --tenant <name> --db <types>` 提供互動式引導，產出完整的 tenant.yaml（含 routing、silent mode、severity dedup 選項）。

**Rule 複雜度**: O(M)，不隨 Tenant 數成長。

### 2.2 Tier 2 — Pre-packaged Scenarios（預製複合場景）

**覆蓋率**: 約 10–15% 的 Tenant 需求

由 Domain Expert 預先定義具備明確業務語義的複合告警場景。Tenant 不需要撰寫 PromQL，僅決定是否啟用並調整參數。

**範例 — `MariaDBSystemBottleneck`**（連線使用率與執行緒飽和同時超標 = 真實負載瓶頸）：

```yaml
- alert: MariaDBSystemBottleneck
  expr: |
    (
      tenant:mysql_connection_usage:percent
      > on(tenant) group_left
      tenant:alert_threshold:mysql_connection_usage_percent
    )
    and on(tenant)
    (
      tenant:mysql_threads_running:avg1m
      > on(tenant) group_left
      tenant:alert_threshold:mysql_threads_running
    )
    unless on(tenant)
    (user_state_filter{filter="maintenance"} == 1)
  labels:
    severity: warning
    maintenance: mute
```

**啟停機制**：Tier 2 場景的啟停透過既有三態控制間接實現，不需要額外的開關 key：

- **啟用**：只要場景依賴的各指標閾值均為有效值（Custom 或 Default），場景自動生效。⚠️ `mysql_threads_running` 平台不給預設（健康值隨主機 CPU 核數而定，要依主機給值；#3778）；租戶檔或部署方的 defaults 皆可設定，所以 `MariaDBSystemBottleneck` 在租戶或部署方設了這個 key 之前不會觸發。
- **停用某一指標**：將該指標設為 `"disable"`，recording rule 不產出值，條件不成立，場景不觸發。
- **全域維護模式**：透過 `_state_maintenance` 設為 `"enable"`，場景中的 `unless` 子句生效。`recurring:` 週期窗在窗內以同一個子句生效（[#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)）。告警要帶 `maintenance: mute` label，標明它帶有這個子句（[#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309)）。

> **設計考量**：PromQL 不支援動態開關。透過「閾值缺失 → recording rule 無值 → 條件不成立」的傳遞效應實現隱式啟停，避免為每個場景引入額外 config key。

**設計原則**：Tier 2 場景由 Domain Expert 定義，不是由 Tenant 自行拼裝。「平台提供精選套餐，Tenant 決定要不要點」。每個場景必須有明確的業務語義文件（回答什麼業務問題、為什麼這個組合有意義），閾值仍然是 Config-driven。

**Rule 複雜度**: O(場景數)，不隨 Tenant 數成長。

### 2.3 Tier 3 — True Custom（嚴格治理的客製化區）

**覆蓋率**: 不超過全部 Rule 的 5%

用於 Tier 1 + Tier 2 無法滿足的例外需求。必須經過正式的 Change Request 流程。

**准入條件**：

1. 提交者必須說明為什麼 Tier 1（閾值調整）和 Tier 2（預製場景）無法滿足需求
2. Domain Expert 審查後判斷是否值得抽象為新的 Tier 2 場景
3. 通過 CI deny-list linting（見 §4）
4. 寫上 `owner` 與 `expiry` 兩個 annotation（不是 label，見 §4.2）

**架構隔離**：

Tier 3 規則放置於獨立的 Prometheus Rule Group，可設定較長的 `evaluation_interval`（例如 30s 而非預設 15s），確保 Custom Rule 的效能影響被隔離，不影響 Tier 1/2 的告警時效性。

```yaml
# rule-packs/custom/db-a/special-tablespace.yaml（目錄名 db-a 就是這份規則所屬的租戶；目錄於首個 Tier 3 Rule 提交時建立）
groups:
  - name: custom_tenant_rules
    interval: 30s   # 獨立 evaluation interval
    rules:
      - alert: CustomAlert_db-a_special_tablespace
        expr: |
          custom_tablespace_usage{tenant="db-a", tablespace="SPECIAL_APP"} > 95
        labels:
          tenant: "db-a"
          tier: "custom"
        annotations:
          owner: "team-db-a"
          expiry: "2026-06-30"
          ticket: "REQ-12345"
          justification: "Tier 2 無對應場景：單一特殊 tablespace 的獨立閾值"
```

**Rule 複雜度**: O(Custom Rule 數)。管理目標是控制在全部 Rule 的 5% 以內。

---

## 3. 權責定義 (RnR)

本平台定義三種職責角色。在小型團隊中同一人可能身兼數職——重點是理解每個動作的責任歸屬，而非要求三個獨立部門。

| | Platform Engineering | Domain Expert | Tenant |
|---|---|---|---|
| **定位** | 基礎設施 + 護欄 | 黃金標準制定者 | 業務系統負責人 |
| **Tier 1** | 保證引擎運作 | 定義預設閾值、指標語義 | 自助設定閾值、routing、silent/maintenance mode |
| **Tier 2** | 保證引擎運作 | 設計場景、撰寫業務語義文件 | 決定是否啟用場景、調整參數 |
| **Tier 3** | 效能監控 + 強制下架權 | 審查需求、判斷晉升 Tier 2 | You build it, you run it（SLA 不保證） |
| **CI/CD** | 維護 deny-list + 結構驗證 | 維護所屬 Rule Pack | — |
| **SLA** | 告警引擎正常運作 | Tier 1/2 業務正確性 | Tier 3 品質自負 |

> **實務補充**: Tenant 通常不具備撰寫 PromQL 的能力。Tier 3 的實際流程是 Tenant 提出需求，Domain Expert 代為撰寫，但 SLA 歸屬回到 Tenant — 即「幫你寫，但品質由你負責」。

**責任歸屬速查**：

| 情境 | 責任歸屬 |
|------|---------|
| Prometheus 掛掉，所有告警失效 | Platform Engineering |
| Tier 1 閾值太低導致誤報 | Tenant（閾值由 Tenant 自行設定） |
| Tier 2 場景邏輯設計不當，導致全域漏報 | Domain Expert |
| Tier 3 Custom Rule 拖慢 evaluation | Platform Engineering 強制下架 → Tenant 修正後重新提交 |
| Tier 3 Custom Rule 誤報 | Tenant |

---

## 4. CI 護欄：Deny-list Linting

所有提交至 `rule-packs/custom/` 的 Rule 必須通過自動化檢查。

### 4.1 Deny-list 規則

lint 工具的內建政策**就是**下面這份檔（`.github/custom-rule-policy.yaml`，da-tools 映像內附），這裡直接引入原檔，不另抄一份（[#4099](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4099)）。`--policy` 給的檔逐鍵蓋過它：

```yaml
--8<-- ".github/custom-rule-policy.yaml"
```

- **每個值在載入政策時判定**（[#4061](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4061)），不符即結束碼 `2`、點名鍵與原因：`denied_functions`／`preserved_labels`／`required_labels` 是清單（可為空），每項是非空字串（寫成單一字串會被拒，不再逐字元比對）；兩個時長是正的 Prometheus 時長，語法同 Prometheus 的 `ParseDuration`（`90m`、`1h30m`、`2w` 可；`1.5h`、不加引號的 `5` 不可）。group 的 `interval` 也照這個語法讀。
- **`denied_functions` 的每個名字必須是規則叫得到的**（[#4099](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4099)）：Prometheus 載入 rule file 的 parser 認得、且已啟用的函式或聚合運算子（由 `da-read promql-names` 回答。部署的 Prometheus 不開任何改變 rule parser 的 `--enable-feature`；哪些選項會改變它由 `da-read prometheus-features` 回答，da-read 的 parser 與部署值不一致時測試會擋（[#4151](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4151)））。打錯字、Prometheus 3 已不存在的 `holt_winters`、未啟用的 experimental 函式（例如 `double_exponential_smoothing`；寫了的規則本來就會被 rule loader 拒收），都是開始 lint 前的結束碼 `2`——那樣的條目什麼也沒禁。
- 這份只給 lint（`lint --policy`、`validate-config --lint-policy`）；webhook 網域白名單 `allowed_domains` 在部署端 policy（另一份檔，給 `generate-routes`／`validate-config` 的 `--policy`）。兩份各自拒收對方的鍵（[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)）。

> **範圍與函式照 Prometheus 的讀法判定**（[#4080](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4080)）：運算式由 Prometheus 的 PromQL parser 讀，不比對文字。
> `max_range_duration` 比的是每個 selector 讀取的時間窗寬度：自身 range 加上外層每個子查詢的
> range（`[1w]`、`[1h30m]`、`[(30d)]` 這類運算式都以實際時長計），所以在 1h 上限下
> `max_over_time(rate(x[5m])[1h:1m])` 讀 1h5m，會被擋。`offset` 只平移時間窗，不計入；
> 帶 `@` 的 selector 只計自身 range，帶 `@` 的子查詢不計它外層的子查詢（同 Prometheus）；lookback delta 是伺服器設定，也不計入。多個 selector
> 的總查詢量不在此檢查範圍，由 Prometheus 的 `--query.max-samples` 限制。
> `denied_functions` 以名字比對函式與聚合運算子：`topk by (a) (…)` 是 `topk`；標籤值、
> 註解、指標名裡出現同名文字都不算。Prometheus 無法求值的運算式（如 `rate(x[step()])`）是 ERROR。

> **租戶隔離看的是結果，不是寫法**（[#4098](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4098)）：
> 每條 alert 都寫 `tenant: "{{ $labels.tenant }}"`，所以運算式的結果一旦丟掉 `tenant`，告警的 tenant 就是空的、
> 送不到租戶。`preserved_labels` 列的每個 label，都依 Prometheus 的語法樹判定 alert 的結果是否保留它
> （`da-read promql-label-flow`）：`without(tenant)`、`without(tenant, b)`、`sum by (a)`、不帶分組的 `sum(x)`、
> 不以 tenant 配對的一對一運算（`ignoring(tenant)`、`on(a)`）、`vector(…)` 都是丟掉；
> `label_replace`／`label_join` 寫入 tenant、`group_left(tenant)` 從不以 tenant 配對的另一側抄值、
> 名稱含冒號卻既不在本次 lint 的檔案、也不在工具內附的 rule pack 裡的 recording rule、以正規式比對的指標名，
> 都是「無法證明」，同樣是 ERROR。讀 recording rule 時會追進它的運算式與 `labels:`（含 group 的 `labels:`）；
> 可追的 record 是本次 lint 的檔案加上工具內附的租戶 rule pack（da-tools 映像內附、repo 裡是 `rule-packs/`），
> 所以只 lint `rule-packs/custom/` 時，讀 `tenant:…` 這類 pack record 的規則照樣判定。
>
> 依 alert 自己的 `tenant`（rule 的 `labels:` 蓋過 group 的 `labels:`，同 Prometheus）怎麼寫來分流：沒寫，或寫 `{{ $labels.tenant }}`（照抄 series 的值）時才判定；
> 寫字面值（單一租戶的規則寫 `tenant: db-a`，刻意不帶 tenant 的平台訊號寫 `tenant: ""`）時告警自己定了值，
> 不判定；其他模板（例如 `{{ $labels.namespace }}`）是 ERROR。
>
> 原始指標有沒有 `tenant` 是 scrape 決定的，判定時依平台的 scrape 設定（[#4137](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4137)）：
> kube-state-metrics、Prometheus、Alertmanager 自己的指標不帶 tenant，直接讀就是丟掉（KSM 要用
> `label_replace(…, "tenant", "$1", "namespace", "(.+)")` 從 namespace 補）；`up`、`scrape_*`、`go_*`、`process_*`
> 這類每個抓取目標都有的 series，只有 `job="tenant-exporters"` 時帶 tenant，寫別的 job 或沒寫 job 是丟掉，
> `job` 用正規式或不等式是無法證明；`ALERTS` 是無法證明。讀原始指標的 selector 自己帶有不比對空字串的
> tenant matcher（`tenant="db-a"`、`tenant=~".+"`、`tenant!=""`）時算保留，`tenant=""` 則是丟掉；
> recording rule 的引用不適用這條，照樣追進它的運算式判定。
>
> ⚠️ 判定不到的事：上述以外的原始指標一律當作帶 tenant（租戶 exporter 經 tenant-exporters job 抓取時都會帶）；
> 平台元件自己吐的指標（threshold-exporter、tenant-api、Vector 等）帶不帶 tenant 依指標而定，同樣當作帶。
> 只依 Prometheus 的語意判定，vmalert 的行為沒有另外驗證。
> 名稱不含冒號、又不在可追範圍內的 recording rule，會被當成原始指標（Prometheus 不強制 record 名稱帶冒號）：
> 規則讀自己寫的 record 時，把定義它的檔一起列進路徑。
>
> 舊鍵 `denied_patterns` 已移除（breaking）：它比對文字，`=~'.*'`、`without(tenant, b)` 就繞過了。
> 其中 `=~".*"` 選到的 series 和拿掉這個 matcher 完全相同（比對空字串的 matcher 也會選到沒有該 label 的 series），
> 所以那一條什麼也沒擋。政策檔還寫著它時結束碼 `2`，訊息指向 `preserved_labels`。

> **租戶的規則檔只讀、只寫自己的租戶**（[#4136](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4136)）：掃描路徑下的規則檔放在 `<掃描目錄>/<租戶>/`，
> 目錄名就是這份規則所屬的租戶（直接把檔案當路徑傳入時，取它所在的目錄名）；直接放在掃描目錄底下，
> 或目錄名不是合法的租戶 id，都是 ERROR。政策鍵 `isolated_label` 指名要隔離的 label（內建是 `tenant`），
> 以下都是 ERROR：
>
> - selector 沒有以等號寫 `tenant="<租戶>"`（alert 與 recording rule 都算）。正規式（連 `=~"db-a"` 也算）、
>   不等式、沒寫 matcher 都會讀到每個租戶的 series；寫成別的租戶就是讀別人的。KSM 這類只有 namespace
>   的指標寫 `namespace="<租戶>", tenant=""`（只寫 namespace 時，同時帶兩個 label 而值不同的 series 也會被選到）。
>   讀 pack 的 record 也要寫，例如 `tenant:mysql_up:max{tenant="db-a"}`。
>   反過來，series 本身不帶 `tenant` 的指標（kube-state-metrics、cAdvisor、kubelet volume stats、Prometheus 與 Alertmanager 自己的指標：
>   抓取它們的 job 不寫 tenant）寫成 `tenant="<租戶>"` 也是 ERROR：它選不到任何 series，規則永遠不響
>   （包在 `absent()` 裡則永遠在響）。series 帶該租戶 namespace 的（kube-state-metrics 的 namespaced 物件、cAdvisor、kubelet volume stats）改寫成
>   `namespace="<租戶>", tenant=""`；不帶的（Prometheus、Alertmanager 自己的指標、以節點為單位的 `kube_node_*`）不是任何
>   租戶的資料，租戶規則讀不到。⚠️ lint 不知道哪些指標帶 namespace，所以寫成 namespace 形式卻選不到東西的情況它看不出來。哪些指標屬於這類，依
>   `_lib_metric_sources.tenant_presence()` 判定（cAdvisor 與 kubelet volume stats 也在此列：抓取時不寫 tenant，[#4178](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4178)）；
>   名稱帶冒號的（recording rule，Prometheus 的命名規則）與同一檔定義的 record 不判（[#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)）。
> - alert、recording rule 與 group 的 `labels:` 把 `tenant`（或 `namespace`）寫成該租戶以外的值。alert 可以寫該租戶，
>   或照抄 series 的 `{{ $labels.tenant }}`；recording rule 的 labels 不展開模板（Prometheus 照字面寫入），只能寫該租戶。
> - 從別處寫入 `tenant` 或 `namespace`：`label_replace`／`label_join` 寫入、`count_values("tenant", …)`、
>   `group_left(tenant)`／`group_right(tenant)`。寫入 `namespace` 也算，因為別的租戶以 `namespace="<租戶>", tenant=""` 讀它。
>
> recording rule 的結果不帶 tenant 時是 WARN：釘住租戶的引用選不到任何 series，讀它的 alert 永遠不會響。
> 跨租戶的規則不收：依 §2.3，Tier 3 是單一租戶的例外，跨租戶的需求應升級成 Tier 2。`--rule-pack-dir`
> 讀的是平台出貨的 rule pack（每個租戶都讀），不做這項判定。
>
> ⚠️ 這支 lint 是防失誤，不是安全邊界：租戶 repo 的 CI 由客戶自己控制，可以拿掉這一步。要在 Prometheus
> 端強制，得在規則載入時替每個 selector 注入 tenant matcher（prom-label-proxy 的做法），本平台目前沒有。

> **豁免不是跳過（四層護欄）**：(1) `path` 錨在掃描樹頂層（精確路徑、非
> suffix），巢狀 `rule-packs/*/rule-packs/<file>` 不取得豁免；(2) 須帶
> GENERATED 檔頭，否則 ERROR + 全檢（`require_generated_marker` 省略或為
> `true` 時檢查；明寫 `false` 才不檢查）；(3) 只有 `denied_functions` /
> `max_range_duration` 可被放寬（白名單），列其他 key（如清空
> `required_labels`）在載入政策時即結束碼 `2`；(4) 未覆寫的檢查照跑。
> entry 的格式在載入時判定，不論有沒有檔案匹配（[#3977](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3977)）：
> `file_overrides` 是清單；每筆只有 `path`（必填、不重複，也不能有兩筆可能匹配
> 同一個檔，例如 `a.yaml` 與 `sub/a.yaml`）、`require_generated_marker`（布林）、
> `policy`；`denied_functions` 是清單（可為空），每項是非空字串；
> `max_range_duration` 是正的時長。不符即結束碼 `2`、點名第幾筆與原因。CI 另以
> `compile_custom_alerts.py --check` drift gate 防止手寫檔冒充 compiled pack。

### 4.2 Linting 工具

```bash
# CI 中執行
python3 scripts/tools/ops/lint_custom_rules.py rule-packs/custom/

# 使用自訂 policy
python3 scripts/tools/ops/lint_custom_rules.py rule-packs/custom/ --policy .github/custom-rule-policy.yaml

# 透過 da-tools 容器執行（不需 clone 專案）
docker run --rm \
  -v $(pwd)/my-custom-rules:/data/rules:ro \
  ghcr.io/vencil/da-tools:v2.9.0 \
  lint /data/rules --ci

# 輸出範例
# PASS: custom_tenant_rules.yaml - 2 rules checked
# FAIL: bad_rule.yaml:15 - denied function 'predict_linear' in expr
# FAIL: bad_rule.yaml:22 - missing required label 'tenant'
```

**owner 與 expiry**（[#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)）：租戶規則檔（`<掃描目錄>/<租戶>/` 下的檔）裡每條 alert 都要有 `owner` 與 `expiry`
兩個 annotation，缺一個、值是空的，或寫在 labels 裡都是 ERROR。放 annotation 而不是 label，是因為 label 是告警身分的一部分：
續期改 expiry、或換 owner，都會讓正在響的告警先 resolve 再重發，`for:` 重新計時。`expiry` 要寫成存在的日期 `YYYY-MM-DD`。
⚠️ lint **不拿 expiry 跟今天比**：否則同一個 commit 今天綠、明天紅，而跑這支 lint 的 CI 只在規則檔有改動時才跑——到期那天
沒有東西會紅，下一個不相干的改動才會。⚠️ 目前沒有任何機制在到期時自動處理（Tier 3 的到期下架見 §5，尚未實作）。group 的 `labels:` 也算（Prometheus 會把它寫到告警上）。
rule pack（含 `--rule-pack-dir` 選到的）與不在租戶目錄下的檔不做這項檢查。Tier 3 告警的 `owner` 指這條規則的負責人；平台 rule pack 的同名 annotation 填的是租戶的 owner（取自租戶 metadata），兩者都是「該找誰」。

> **一站式驗證**：`make validate-config` 或 `validate_config.py --rule-packs rule-packs/` 會自動將 deny-list linting 納入整體驗證報告，與 YAML syntax、schema、route 檢查一併執行。直接跑 `validate_config.py` 需要 da-guard（`make validate-config` 會自己建），見 [validate-config 的前置需求](cli-reference.md#validate-config)。
>
> **變更影響分析**：閾值或配置變更時，可用 `da-tools config-diff --old-dir <base> --new-dir <pr>` 產出 blast radius 報告（每筆變更標記 tighter/looser/added/removed），適合作為 PR review 的輔助決策資訊。詳見 [GitOps 部署指南](integration/gitops-deployment.md)。

### 4.3 為什麼限制「重量」而非「數量」

Deny-list 限制的是每條 Rule 的「計算重量」（禁止高成本函式、限制 range 長度），而非 Rule 數量。搭配獨立 Rule Group 隔離和 evaluation duration 監控，能在不設硬上限的情況下防止效能劣化。

---

## 5. 收編與晉升機制 (Assimilation Cycle)

每季進行一次 Custom Rule Review（建議與季度 SLA Review 合併）。

```mermaid
flowchart TD
    A["Tier 3 Custom Rule<br/>季度 Review"] --> B{"多個 Tenant<br/>提出相似需求？"}
    B -- YES --> C["Domain Expert 評估<br/>抽象為 Tier 2 Scenario"]
    C --> C1["撰寫業務語義文件"]
    C1 --> C2["移入對應 Rule Pack"]
    C2 --> C3["原 Tier 3 標記 deprecated<br/>設定 expiry"]
    B -- NO --> D{"已過<br/>expiry date？"}
    D -- YES --> E["通知 Tenant owner"]
    E --> E1["14 天未回應<br/>→ 自動停用"]
    D -- NO --> F{"evaluation duration<br/>持續偏高？"}
    F -- YES --> G["Platform Engineering 通知 Tenant"]
    G --> G1["30 天未優化<br/>→ 強制下架"]
    F -- NO --> H["保留至下次 Review"]
```

**已實作的平台監控**：Grafana Platform Dashboard 已包含租戶三態狀態（silent/maintenance/severity dedup）、reload 活動追蹤、cardinality 監控面板，可觀察平台整體健康度。`TenantSilentMode` / `TenantSeverityDedupEnabled` sentinel alerts 提供即時狀態可視化。

**規劃中**：Custom Rule 數量分佈追蹤（`da_custom_rule_count{tier="3"}`）、Tier 3 佔比自動告警（目標 ≤5%）。待首批 Tier 3 Rule 上線後啟動。

---

## 6. 快速參考

### Tier 對照表

| | Tier 1 (Standard) | Tier 2 (Pre-packaged) | Tier 3 (Custom) |
|---|---|---|---|
| **控制方式** | tenant.yaml（閾值 + routing + 運營模式） | 閾值三態間接啟停 + 參數 | 完整 PromQL |
| **撰寫者** | Tenant 自行設定 | Domain Expert 預製 | Domain Expert 代寫 |
| **SLA** | 平台保證 | 平台保證 | 不保證 |
| **Rule 複雜度** | O(M) | O(場景數) | O(Custom 數) |
| **CI 檢查** | Schema 驗證 + Route 驗證 | Rule Pack CI | Deny-list linting |
| **生命週期** | 永久 | 永久 | 帶 expiry date |
| **工具** | `scaffold` / `patch_config` | Rule Pack YAML | `lint` / `validate-config` |

## 7. 規則生命週期治理（全 tier 生命週期視圖）

> **給誰**：從既有系統遷入、要評估「一條規則能不能被管一輩子」的 platform / domain 負責人。§1–§6 按**治理層級**組織；本節按**規則的一生**橫切。每階段給：平台保證、⚠️ 已知限制、how-to 連結。

規則在本平台不是單一實體——依 tier（平台 Rule Pack / 租戶閾值 Tier 1 / Tier 3 Custom）不同，生命週期機制不同。下表按「生 → 老 → 病 → 死」橫切：

| 階段 | 平台 Rule Pack | 租戶閾值（Tier 1） | Tier 3 Custom | how-to |
|---|---|---|---|---|
| **生** 訂定 | 平台寫 PromQL pack | `tenant.yaml` 填純數字 | Domain Expert 代寫 + deny-list lint | [Domain Expert 入門](getting-started/for-domain-experts.md) · 本文 §2 |
| **老** 切版（V2） | 改 pack（CI gate） | **version-aware 閾值**：同租戶多版本並存、升版 emergent cutover、動態降級 | 隨 pack 演進 | [Version-Aware 使用攻略](scenarios/version-aware-thresholds.md) · [ADR-102](adr/102-version-aware-thresholds-via-a-version-label.md) |
| **病** 修錯 | 改 pack + promtool | 改數字 + shadow 數值 diff 驗證 | 改 PromQL + lint | [故障排查](troubleshooting.md) · [Shadow Monitoring 切換](scenarios/shadow-monitoring-cutover.md) |
| **死** 退役 | 移除 pack rule（Projected Volume `optional`，零 PR 衝突） | 移除 key → series 消失；宣告了但沒有 Pod 在跑的版本 = 孤兒，由 tenant-api `GET /api/v1/tenants/{id}/versions` 的 `orphaned` 列出（[版本感知閾值 §5](scenarios/version-aware-thresholds.md)） | deprecate + expiry + 14d 未回應自動停用 + 30d 強制下架（見本文 §5） | 本文 §5 · [ADR-102](adr/102-version-aware-thresholds-via-a-version-label.md) |

**⚠️ 誠實的成熟度與限制（遷入評估前必讀）**：

- **切版**：version-aware 閾值目前僅 **kubernetes pilot（container_cpu / memory）**；其餘 pack 寫 `version` key 會被 da-guard 拒（非-k8s 版本對齊列 future）。
- **退役**：租戶閾值 / 版本的退役今天是 **detect-only**（tenant-api `/versions` 端點按需列出孤兒版本，沒有常駐的告警或儀表板訊號），**auto-GC PR bot 尚未實作**（需人工清）；只有 Tier 3 custom 有 expiry-based 自動下架（§5）。
- **租戶自訂告警**：參數化 recipe（threshold / rate / ratio / absence / p99_latency / forecast **已隨 v2.9.0 落地**，epic #741，[ADR-024](adr/024-version-aware-threshold-via-dimensional-label.md) §3；slo_burn_rate 依 [ADR-024](adr/024-version-aware-threshold-via-dimensional-label.md) §11、gauge_ratio 依 [ADR-100](adr/100-gauge-ratio-recipe.md)、change 依 [ADR-101](adr/101-change-recipe.md) 新增）+ 生命週期（`status: active / deprecated / eol`）。**仍為 future**：Level 2 bounded-DSL / Level 3 raw-PromQL 逃生門、全域 rule-count budget（規劃中）。
- **爆炸半徑**：平台規則靠 O(M) 向量化（一條規則蓋全租戶，改一處影響全部）→ CI promtool gate + shadow 數值 diff 為安全網；per-tenant / version 維度受 Cardinality Guard（per-tenant 500）封頂。

**存取治理**（誰能在各階段改什麼、稽核、break-glass）見 [governance-security.md](governance-security.md)；**Tier 模型與晉升機制**見本文 §2 / §5。

### 7.1 Runtime 對帳邊界（#747）— 偵測-only，不自癒

規則狀態橫跨**三層 source-of-truth**，兩兩會漂移：(1) Git（宣告意圖）→ (2) K8s ConfigMap / projected volume（部署物）→ (3) Prometheus runtime（實際載入的規則）。

- **(1)↔(2) 已有 HARD gate**：CI 的「Rule-pack configmap drift」HARD gate 於 **PR 期**從 rule-pack 原始檔重建 configmap，逐條規則比對已提交的副本（缺副本、孤兒副本都擋）（`tests/ops/test_operator_generate_rule_copies.py` 守複本產生器）。
- **(1)/(2)↔(3) 是唯一沒蓋到的 runtime 腿**：reload 失敗、projected-volume lag、手改 configmap、孤兒規則殘留——PR 期 gate 全看不到。由 `da-tools runtime-audit`（**唯讀**，查 `/api/v1/rules` 的 rule identity + health）補上，分類 MISSING / UNHEALTHY / ORPHAN（用法見 [CLI Reference](cli-reference.md#runtime-audit)）。
- **threshold-exporter 副本之間不一致**：自訂告警的閾值紀錄只在各副本送出相同的 name 與 mode 時產生，name 或 mode 不同時那一條告警暫停、不觸發。其他差異不會暫停告警，也不會觸發下述平台告警：一個副本已設 `disable`（不送該序列）時，照另一個副本的設定評估；閾值數字不同時取較大的那個。正常 reload 約一兩分鐘內收斂；不一致持續 10 分鐘，平台告警 `CustomAlertReplicasDisagree` 觸發，同樣只偵測、不自癒（機制見 [ADR-024](adr/024-version-aware-threshold-via-dimensional-label.md) 與 [VictoriaMetrics 整合](integration/victoriametrics-integration.md) 的 3.1 節）。

**邊界決策（locked）**：runtime 對帳一律 **偵測 → 報告（exit code / 指標）→ 由人決定**，對齊平台既有 silent-failure 範式（#631 phantom reload / #643 silent parse / #652 cardinality truncation）。

- ⛔ **Reject 自癒 / 常駐 reconciliation Operator**：機器回寫人類平面（GitOps 下 Git 須為唯一且有強制力的真理）+ 常駐器自身成為第 4 個會漂移 / OOM 的 SoT（觀測者悖論遞迴一層）。
- 版本層的孤兒偵測走 tenant-api `/versions`（按需、唯讀、回原因碼），與 runtime-audit 同屬「偵測 → 報告 → 由人決定」；兩者都不寫回任何一層。

**Defer-with-trigger（heavier 持續形態）**：把 runtime-audit 包成 in-cluster 排程 CronJob、或新增 per-layer-pair drift 指標 → 待下列 trigger 才做：(1) 首次「Git 乾淨但叢集殘留 stale / orphan 規則」的 runtime drift incident；(2) 車隊規模使「`--check`-at-PR」不足以保證 runtime 一致。詳見 [#747](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/747)。

## 8. 撰寫實務：以指標值表達的狀態／錯誤代碼（value-form codes）

> **給誰**：要為「指標的**值**本身就是狀態碼／錯誤碼」設告警的 domain expert / tenant。典型案例：MariaDB semi-sync replication 中止的 `mysql_semisync_master_last_errno`，其**值** 1236 代表「binlog 位置遺失」。

平台 recipe 的閾值比對作用在指標的**值**上。值是連續量（CPU%、queue depth）時 `>`/`<` 很自然；但當值是一個**離散代碼**時，會遇到兩種表達形式：

- **label-form**：代碼在標籤裡，值是累計次數（counter）或存在旗標 —— `mysql_errno_total{errno="1236"}`。
- **value-form**：代碼**就是**值 —— `mysql_semisync_master_last_errno` = 1236。

**首選：把代碼變成標籤（value → label，#810 option 1）**

只要做得到，**優先讓代碼以標籤呈現**，再用 `selectors` 精確過濾。`mysql_errno_total` 是 counter（該 errno 的累計出現次數），所以用 `rate` recipe，窗內有新的出現（每秒增率 `> 0`）時觸發：

```yaml
- recipe: rate
  name: semisync_err_1236
  metric: mysql_errno_total      # counter：該 errno 的累計出現次數；errno 在標籤
  selectors: {errno: "1236"}
  op: ">"
  window: 5m
  threshold: "0:critical"        # 最近 5 分鐘內又出現即觸發
```

⚠️ 不要對 counter 用 `threshold` recipe 比 `> 0`：`threshold` 讀的是當下的累計值，第一次出現之後它就一直大於 0，告警會一直響到 exporter 重啟。`rate` 只在窗內有增加時越線，問題停止一個窗之後自動解除。邊界：若 exporter 等到某個 errno 第一次出現才建立那條序列（起始值就是 1），`rate` 看不到這第一次，要第二次出現才響；exporter 一開始就對各 errno 輸出 0 則沒有這個落差。

為何首選：(1) 基數低且穩定（一條 series，標籤值有限）；(2) **多代碼**可用一條 regex 解決（見下）；(3) 不必為每個代碼開一條 `==` recipe（每條吃一個 shape + cap 額度）。

**何時用 `==`（value-form fallback）**

當你**無法**把指標重塑成 label-form（用現成 exporter、無權改來源）時，用 `threshold` recipe 的 `==`：

```yaml
- recipe: threshold
  name: semisync_errno_1236
  metric: mysql_semisync_master_last_errno   # 值=errno 本身
  op: "=="
  window: 5m
  threshold: "1236:critical"
```

`==` 為 **threshold recipe 限定**（其他 recipe 兩側 validator 一律拒絕：計算出來的值做浮點等值很脆弱，absence 則根本不比數值）。語意是 **any-match**：逐 replica 的原始值先比代碼再聚合，**任一**實例等於該碼即觸發，多副本持不同碼不會互相掩蓋。

其他 op 的多實例語意由 recipe 決定，宣告在 [`recipe_contract.json`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/pkg/config/recipe_contract.json) 的 `instances`（[#4276](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4276)）：

- **`per_instance_any`**（`threshold`、`forecast` 不帶 `capacity_metric` 的 raw 模式、`gauge_ratio` 的預設、`change` 寫 `instances: per_instance_any` 時）：同一組（租戶、叢集、`group_by` 維度）的實例中**任一**越線即觸發。`>`／`>=` 以 `max` 聚合、`<`／`<=` 以 `min` 聚合——單一閾值下兩者恰好等於「任一實例越線」。raw 模式 `forecast` 是**先逐實例預測**（各自過 cold-start gate）、再取預測值的 `max`／`min`：若先聚合再預測，追的是「當下值」最極端的那個實例，一個平穩的實例就會遮住正朝閾值下降（或上升）、但當下還不是最極端的實例。
- **`tenant_total`**（`rate`、`ratio`、`p99_latency`、`forecast` 的 ratio 模式、`slo_burn_rate`、`absence`、`gauge_ratio` 寫 `instances: tenant_total` 時、`change` 的預設）：比的是租戶的總量（加總、加總後的比值、合併後直方圖的分位數、存在與否），不看單一實例。

`gauge_ratio`（兩個 gauge 當下值相除，例如 PVC 已用／容量、連線池 active／max，[ADR-100](adr/100-gauge-ratio-recipe.md)）讓租戶自己選語意（下面的 `change` 也是）：`instances` 欄位寫 `per_instance_any`（預設）或 `tenant_total`，值進 recipe_id（`inst_<值>`），兩種是兩條規則。逐實例模式把分子每條序列除以**標籤完全相同**的分母序列，所以只配得上同一個 exporter 成對送出的 gauge；標籤不同的組合（`pg_stat_activity_count` 對 `pg_settings_max_connections`）逐實例會**配不到、靜默不響**——判斷連線是否用滿請用平台 rule pack（`rule-pack-postgresql.yaml` 的 `tenant:pg_connection_usage:ratio`，逐台 server 判斷）；`tenant_total` 比的是租戶總用量，會遮住單一已滿的 server。cAdvisor 的 working set 對 kube-state-metrics 的 limit 兩種模式都不適用：limit 用 `resource` 標籤分 cpu、memory，`tenant_total` 會把不同資源加在一起，算出錯的比值而且不報錯；這組用平台的 `rule-pack-kubernetes.yaml`。名稱以 `_total`、`_bucket`、`_created` 結尾的指標（counter 與 histogram）會被拒收，請改用 `ratio`。這道檢查只看名稱，沒照慣例命名的 counter 會通過。

`change`（gauge 現在的值對比 `window` 前的值，[ADR-101](adr/101-change-recipe.md)）同樣用 `instances` 選語意，但預設是 `tenant_total`：先加總再相減，pod 改名不受影響，擴縮容會被讀成變化（三個實例縮成一個是 −67%）；`per_instance_any` 逐條序列與自己的過去相比，擴縮容不受影響，`window` 內改名的序列則看不到。`measure: delta`（預設）比差值，`measure: percent` 比比例（閾值寫分數，`-0.3` 是掉 30%）；`window` 前的值為 0 或以下時不產生值，`min_base` 可再擋掉過小的基數。`window` 只收 `15m`、`30m`、`1h`、`6h`、`24h`，`for` 必須短於 `window`；指標剛出現的前 `window` 沒有值、不會觸發。名稱以 `_total`、`_bucket`、`_created` 結尾的同樣被拒收（請改用 `rate`）；沒照慣例命名的 counter 檢查不出來。

⚠️ 在此之前 `threshold` 與 raw 模式 `forecast` 不論 op 一律 `max`：寫 `<`／`<=` 時要**全部**實例都低於才響，raw 模式 `forecast` 也是預測那個 `max` 而非逐實例預測。舊工具編出的規則包維持舊語意，要用含此修正的 da-tools／da-guard 重新編譯。raw 模式 `forecast` 的逐實例 base 改用新的 record 名稱 `custom:fcinst:<id>`（原本是聚合後的 `custom:fcbase:<id>`），所以重編後歷史從零開始：每個實例累積超過 3 個樣本前 cold-start gate 讓告警保持靜默，之後一個 lookback（2 × horizon，至少 1h）內斜率以較短的歷史擬合，與新加的告警相同；不會跨到舊的聚合序列，舊 `max` 到新序列之間的落差不會被讀成斜率。base 由每組一條序列變成每個實例一條。

**`threshold` 的 `reduce`：每個實例讀哪個值**（[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）

`threshold` 在上面的實例聚合**之前**，先決定每個實例的序列讀成哪個值：

| `reduce` | 每個實例讀成 | `window` 的作用 |
|---|---|---|
| `last`（預設，不寫也是它） | 評估當下的瞬時值 | 只作識別：進 recipe_id，不影響讀到的值 |
| `avg` | `avg_over_time(<metric>[<window>])` | 評估窗：窗內平均越線才響，濾掉短暫尖峰 |
| `max` | `max_over_time(<metric>[<window>])` | 評估窗：窗內任一樣本越過 `>`／`>=` 即響，評估當下已消失的尖峰也抓得到 |
| `min` | `min_over_time(<metric>[<window>])` | 評估窗：搭 `>`／`>=` 表示「窗內已取得的每個樣本都在閾值之上」（不保證樣本涵蓋整個窗：新序列只有一個樣本時就會成立）；搭 `<`／`<=` 則窗內任一樣本低於即響 |

非 `last` 時 recipe_id 在 window 段後多一段 `reduce_<值>`，例如 `threshold__order_queue_depth__gt__w5m__reduce_avg__for1m`；明寫 `reduce: last` 與不寫是同一條規則、同一個 recipe_id。`op: "=="` 只接受 `last`：代碼比對比的是原始值，對窗內平均做等值比較很脆弱，兩側 validator 都會拒收。其他 recipe 不收 `reduce`，寫了會被忽略（如同 `forecast` 寫了 `window`）；`gauge_ratio` 例外，寫了 `reduce` 或 `window` 會被拒收；`change` 也拒收 `reduce`，`window` 只收它的列舉值。

**決策樹**

1. 能否讓 exporter／relabel 把代碼放進**標籤**？→ 能：用 **label-form**（首選）。
2. 不能、且只比**單一**代碼？→ 用 **`==`**。
3. 不能、但要比**多個**代碼？→ 仍盡量回到 label-form + `selectors_re` regex（見下）；真的回不去才開多條 `==`。

**多個代碼的比對**

label-form 一條 regex 即涵蓋多碼：

```yaml
  selectors_re: {errno: "1236|1032|1156"}
```

value-form 的 `==` 只能比**單一**代碼；多碼需多條 recipe（各吃一個 shape + cap 額度）——這是偏好 label-form 的又一理由。

**重塑不了 exporter 時的退路（SRE-mediated）**

若租戶無權改 exporter，value→label 的重塑可在**抓取階段**用 Prometheus `metric_relabel_configs` 完成。⚠️ 本平台的 scrape 設定由**平台／SRE 持有**（`k8s/03-monitoring/configmap-prometheus.yaml`），**非租戶自助**——租戶面只有 `conf.d/` 閾值。故此退路是「向平台／SRE 申請一條 relabel 規則」，不是租戶能單獨完成的動作。

**Exporter 存活性（通用於所有 value-based 告警，不只 `==`）**

value-form 比對有個共同盲點：**exporter 死掉 → series 消失 → 沒有任何東西觸發 → 看起來健康**。這**不是 `==` 獨有**——`>`／`<` 同樣盲。要補存活性偵測，配一條 `absence` recipe：

```yaml
- recipe: absence
  name: errno_exporter_gone
  metric: mysql_semisync_master_last_errno
  window: 10m
  threshold: "0:critical"
```

但**要不要配，取決於 exporter 的 shape**：

- **連續型（健康時 emit 0）**：series 消失 = exporter 死 → **配 absence** 有意義。
- **稀疏型（只在出錯時 emit）**：缺席 = 正常狀態 → **不要配**，否則健康時反而誤報。

兩個 `absence` 的性質要先知道：(1) **respect maintenance**（維護模式會抑制）；(2) **tenant 聚合**——它偵測的是該租戶**全副本**缺席，**不抓單副本死亡**；要 per-replica 存活性，用 `selectors` 釘穩定實例名（適用 StatefulSet 穩定名，**不適用** Deployment 隨機 pod 名）。

**⚠️ absence 的評估成本（高基數慎用）**

`absence` 的底層是 `count_over_time(<metric><selectors>[<window>])`——每次評估會掃 `<metric>` 在窗內**所有符合 selectors 的 series**。**高基數指標不給 `selectors`** = 掃全部 series → 記憶體／CPU 峰值（在 VictoriaMetrics 等後端尤其明顯）。務必用**拓撲維度 selector**（`instance`／`pod` 等）限到具體實例。⚠️ **只給事件維度 selector 不夠**：對一個 N-pod 資源池，`{errno="1236"}` 仍會配出 N 條 series（每 pod 一條）→ 一樣昂貴；真正限縮掃描量的是**拓撲** selector。label-form 的價值正在於**鼓勵用 selector 精確定位目標實例**、從源頭壓低 TSDB 掃描量。

**Staleness（值過期）**

exporter 活著、但值是數小時前的 stale 值時，`==` 會對舊代碼觸發。用 recipe 的 `for:` 要求條件**持續**一段時間，過濾瞬時／陳舊讀數。

可執行的安全配對範例見 `rule-packs/recipes/examples/conf.d/shop-a.yaml`（`semisync_errno_1236` 案例 + `process_status_code` 的 Shape-X 配對）。

---

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["Multi-Tenant Custom Rule Governance Model"] | ⭐⭐⭐ |
| ["治理、稽核與安全合規"](./governance-security.md) | ⭐⭐ |
