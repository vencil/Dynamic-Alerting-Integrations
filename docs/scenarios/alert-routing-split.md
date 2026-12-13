---
title: "場景：同一 Alert、不同語義 — Platform/NOC vs Tenant 雙視角通知"
tags: [scenario, routing, dual-perspective]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# 場景：同一 Alert、不同語義 — Platform/NOC vs Tenant 雙視角通知

> **Language / 語言：** **中文 (Current)** | [English](./alert-routing-split.en.md)

> **v2.9.0** | 相關文件：[`architecture-and-design.md` §2.9](../architecture-and-design.md)、[`byo-alertmanager-integration.md`](../integration/byo-alertmanager-integration.md)

## 問題

同一個 alert（例如 `MariaDBHighConnections`）對不同角色有不同含義：

| 角色 | 關心的問題 | 期望的通知內容 |
|------|-----------|--------------|
| **Platform / NOC** | 哪個 tenant 受影響？影響面多大？需要升級嗎？ | 簡明的容量/升級提示，含 tier 資訊 |
| **Tenant** | 我的服務怎麼了？我能做什麼？ | 具體數值 + 建議動作 |

如果只用一個 `summary`，不是對 Platform 太模糊，就是對 Tenant 太技術。

## 解決方案：Dual-Perspective Annotation

在 Rule Pack 層級為內建的閾值告警預埋兩組 annotation：

```yaml
annotations:
  # Tenant 視角（原有，保持不變）
  summary: "High connections on {{ $labels.tenant }}"
  description: "{{ $value }} threads connected (warning threshold exceeded)"
  # Platform / NOC 視角
  platform_summary: "[{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}] {{ $labels.tenant }}: connection threshold breached — review connection pool sizing"
```

`[…]` 裡那段是租戶 metadata 的查詢樣板：tier 不是告警 label，annotation 在評估時查 `tenant_metadata_info` 讀出來（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)，見下方「方法 A」）。

Alertmanager 的通知模板可以根據 receiver 選擇要引用哪個 annotation。

### 為什麼不只靠 Alertmanager 模板？

每個 receiver 可以有自己的 `title`／`text`（下方步驟 2、3 就是這樣寫的），但模板只能排版告警本身帶來的欄位：NOC 要的措辭（例如「需升級至 DBA」）若寫在模板裡，就得替每條告警各寫一段。`webhook_configs` 更是沒有模板，接收端拿到的是原始 JSON。

Dual-Perspective Annotation 把兩種措辭都寫在 Prometheus rule 的 annotation 裡：Slack／Teams 等 receiver 在模板裡選要引用哪一個，webhook 的接收端從 JSON 挑欄位。

## 實作步驟

### 步驟 1：確認 Rule Pack 已有 platform_summary

⚠️ Rule Pack 的內建告警不是每一條都帶 `platform_summary`，例如 `MariaDBDown`、`TenantExporterAbsent`、`ClickHouseHighFailedQueryRate` 就沒有。所以下面的範例在 `range .Alerts` 裡用 `{{ or .Annotations.platform_summary_zh .Annotations.platform_summary .Annotations.summary_zh .Annotations.summary }}` 補上（依序取第一個有值的），標題也不依賴它。`rule-pack-custom-alerts.yaml` 裡由 `_custom_alerts` 編譯出的 `Custom_*` 告警同樣不帶（它們也有 runbook_url／owner／tier annotation，不能拿這幾個分辨），但這個補法不是為了它們：租戶自助告警（`component="custom"`）先被另一條路由接走，不會進 `_routing_enforced` 的 route，到不了 NOC 的範例。下面的命令列出每個規則包裡 `platform_summary` 出現的行數（`0` 表示整包都沒有）：

```bash
grep -c platform_summary rule-packs/*.yaml
```

### 步驟 2：配置 `_routing_enforced` 的 receiver 模板

在 `_defaults.yaml` 或全域配置中，設定 `_routing_enforced` 的 receiver 使用 `platform_summary`：

```yaml
# _defaults.yaml 或全域 routing 配置
_routing_enforced:
  enabled: true
  receiver:
    type: "slack"
    api_url: {secret: {shared: noc-slack, key: api-url}}  # 共用 Secret：別名須列在部署 policy 的 shared_secrets
    channel: "#noc-alerts"
    # Platform 視角：引用 platform_summary
    title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }}'
    text: |-
      {{ range .Alerts -}}
      {{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }} {{ .Labels.severity }}: {{ or .Annotations.platform_summary_zh .Annotations.platform_summary .Annotations.summary_zh .Annotations.summary }}
      {{ with .Annotations.owner }}Owner: {{ . }}
      {{ end }}{{ end }}
  match:
    - 'severity=~"warning|critical"'
```

內文逐條列出（`{{ range .Alerts }}`）並讀每一條自己的 `.Annotations`：一則通知可以裝好幾條告警（好幾個 instance，或同一個租戶的好幾個叢集），`.CommonAnnotations` 只有每一條都相同的 annotation，內容不同的那一個會印成空的。`da_cluster` 是告警所在的叢集。每一行印該條告警自己的 `.Status`：有恢復通知（`send_resolved`）時，同一則裡可以有一條已恢復、另一條還在觸發。

### 步驟 3：Tenant receiver 繼續使用 summary

Tenant 的 `_routing` 配置不需要任何變更。預設的 `summary` / `description` 本身就是 tenant 導向的：

```yaml
# conf.d/db-a.yaml — Tenant 不需改變
tenants:
  db-a:
    _routing:
      receiver:
        type: "slack"
        api_url: {secret: {key: slack-api-url}}
        channel: "#db-a-alerts"
        title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }}'
        text: |-
          {{ range .Alerts -}}
          {{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }}: {{ or .Annotations.summary_zh .Annotations.summary }}
          {{ or .Annotations.description_zh .Annotations.description }}
          {{ end }}
```

### 步驟 4：Per-Tenant Enforced Channel（進階）

若 Platform 想讓每個 tenant 的 NOC 通知走不同 channel，利用 `{{tenant}}` 佔位符：

```yaml
_routing_enforced:
  enabled: true
  receiver:
    type: "slack"
    api_url: {secret: {key: slack-api-url}}
    channel: "#noc-{{tenant}}"
    title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }}'
```

系統會自動為每個 tenant 展開成獨立的 `platform-enforced-<tenant>` receiver。

## 自訂 platform_summary

### 方法 A：透過 `_metadata` 機制

`_metadata` 只設 `runbook_url`、`owner`、`tier` 三個值，exporter 以 `tenant_metadata_info` 送出；告警不帶這三個 label，annotation 用固定的查詢樣板讀出（`check_leftouterjoin_enrichment.py` 的 `METADATA_ANNOTATIONS`）。`platform_summary` 裡的 `tier` 就來自這裡：

```yaml
tenants:
  db-a:
    _metadata:
      # 這些會透過 tenant_metadata_info + group_left 注入
      runbook_url: "https://wiki.example.com/db-a"
      owner: "dba-team"
      tier: "tier-1"
```

> 注意：`platform_summary` 本身是 Rule Pack 的 annotation，`_metadata` 改不了它的文字。要改措辭，見方法 B。

### 方法 B：自訂 Rule Pack

如果組織需要完全不同的語義，可以 fork Rule Pack 修改 `platform_summary`：

```yaml
# my-custom-mariadb-rules.yaml
- alert: MariaDBHighConnections
  # ... existing expr ...
  annotations:
    summary: "高連線數：{{ $labels.tenant }}"
    platform_summary: "NOC 注意：{{ $labels.tenant }} 連線即將飽和，tier={{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}，請評估是否需要通知客戶"
```

## 架構圖

```
                         ┌──────────────┐
                         │  Prometheus  │
                         │  Rule Pack   │
                         │              │
                         │  annotations:│
                         │   summary    │ ← tenant 視角
                         │   platform_  │ ← NOC 視角
                         │   summary    │
                         └──────┬───────┘
                                │
                       alert fires
                                │
                        ┌───────▼────────┐
                        │  Alertmanager  │
                        └───────┬────────┘
                                │
                 ┌──────────────┼──────────────┐
                 │              │              │
        ┌────────▼───────┐    ...    ┌────────▼───────┐
        │ platform-       │          │ tenant-db-a    │
        │ enforced route  │          │ route          │
        │ continue: true  │          │                │
        └────────┬───────┘          └────────┬───────┘
                 │                           │
        receiver uses:              receiver uses:
        platform_summary            summary
                 │                           │
        ┌────────▼───────┐          ┌────────▼───────┐
        │  #noc-alerts   │          │  #db-a-alerts  │
        │  (Platform)    │          │  (Tenant)      │
        └────────────────┘          └────────────────┘
```

## 注意事項

1. **向後相容**：原有只讀 `summary` 的 receiver 不受影響。`platform_summary` 是純粹的新增欄位。
2. **Sentinel alert 不含 platform_summary**：Operational Rule Pack 的 sentinel alert（如 `TenantSilentWarning`）本身就是平台級，不需要雙視角。
3. **Infrastructure alert 不含 platform_summary**：`XxxDown`、`ExporterAbsent` 等基礎設施 alert 本身已是平台觀點。
4. **Fallback**：若 receiver 模板引用 `platform_summary` 但某個 alert 沒有此 annotation，Alertmanager 會輸出空字串。建議使用 `{{ or .Annotations.platform_summary .Annotations.summary }}` 做 fallback。

## 互動工具

> 💡 **互動工具** — 下列工具可直接在 [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/) 中測試：
>
> - [Config Diff](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-diff.jsx) — 比對路由配置變更
> - [Routing Trace](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/routing-trace.jsx) — 追蹤一則告警沿路由樹走到哪個 receiver
> - [Config Lint](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-lint.jsx) — 驗證路由配置的正確性

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["場景：同一 Alert、不同語義 — Platform/NOC vs Tenant 雙視角通知"](alert-routing-split.md) | ⭐⭐⭐ |
| ["驗證場景與平台行為"](verified-scenarios.md) | ⭐⭐ |
| ["場景：多叢集聯邦架構 — 中央閾值 + 邊緣指標"](multi-cluster-federation.md) | ⭐⭐ |
| ["場景：Shadow Monitoring 全自動切換工作流"](shadow-monitoring-cutover.md) | ⭐⭐ |
| ["場景：租戶完整生命週期管理"](tenant-lifecycle.md) | ⭐⭐ |
