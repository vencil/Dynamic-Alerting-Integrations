---
title: "ADR-102: 版本感知閾值——同一個閾值以 version 標籤依版本分開，沒宣告的版本退回 default"
tags: [adr, threshold-exporter, rule-pack, alerting]
audience: [platform-engineers, contributors, sre]
version: v2.9.0
lang: zh
id: ADR-102
tracking_kind: adr
status: accepted
domain: threshold-exporter
created_at: 2026-12-22
updated_at: 2026-12-25
---

# ADR-102: 版本感知閾值——同一個閾值以 version 標籤依版本分開，沒宣告的版本退回 default

> **Language / 語言：** **中文 (Current)** | [English](./102-version-aware-thresholds-via-a-version-label.en.md)

## 狀態

**Accepted**（2026-05-30）

## 決策摘要

**租戶在閾值鍵上加 `{version="..."}`，告警依 Pod 目前實際跑的版本，比對該版本的閾值；沒宣告的版本沿用不帶版本的閾值（稱為 `default`）。** 版本取自 Pod 的 `app.kubernetes.io/version` 標籤。目前只有 kubernetes rule pack（平台出貨的一組告警規則）的 `container_cpu` 與 `container_memory` 支援。

## 背景

滾動升級時新舊版本同時在跑，而租戶常常想給新版更嚴的閾值。只有一個閾值時，升版前收緊會誤報舊版，升版後才收緊則有一段時間沒用新標準看新版。租戶需要：規則可以先寫進設定、不立即生效；生效時機與升版對齊；查問題時答得出「現在跑哪個版本、比的是哪個閾值」。

設計受兩條既有約束：租戶只在 YAML 填數字，不寫 PromQL（Prometheus 的查詢語言）；threshold-exporter 把閾值送成的 Prometheus 指標 `user_threshold`，本來就能帶額外的維度標籤。

[設定驅動設計](../design/config-driven.md) 2.6 節的排程式閾值是另一個獨立機制，兩者可以用在同一個租戶：

| | 排程式閾值 | 版本感知閾值 |
|---|---|---|
| 切換依據 | 每天重複的 UTC 時段 | 指標上的 `version` 標籤，不看時間 |
| 典型場景 | 夜間 22:00–06:00 放寬 | v2 上線後收緊 CPU 閾值 |

## 決策

版本以閾值鍵上的 `version` 標籤表達，規則逐版本比對，沒宣告的版本退回 default。先看範例，再分點說明。

### 範例

租戶設定（v2 收緊到 60，其他版本沿用 70）：

```yaml
tenants:
  db-a:
    container_cpu: "70"
    container_cpu{version="v2"}: "60"
```

threshold-exporter（把租戶設定轉成 Prometheus 指標的元件）的 `/metrics` 輸出：

```text
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a"} 70
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a",version="v2"} 60
```

三個 Pod 的結果：

| Pod 的版本 | CPU 使用率 | 比對的閾值 | 結果 |
|---|---|---|---|
| `v2` | 65% | 60 | 觸發，告警帶 `version="v2"` |
| `v1` | 65% | 70（退回 default） | 不觸發 |
| 沒有版本標籤 | 75% | 70（退回 default） | 觸發，告警帶 `version="default"` |

### 1. 多版本閾值用 `version` 維度標籤表達，不新增 schema

版本切換是自然發生的：Pod 升版後，它的指標帶上新的 `version`，規則的 join（依標籤把兩組序列配對）就對上該版本的閾值；滾動升級期間新舊 Pod 並存，各自比各自版本的閾值。租戶不需要在升版那一刻改設定。

- **照既有的維度機制走**：exporter 照閾值鍵上的標籤送出序列。哪些閾值可以帶哪些維度，由門檻登錄表（`rule-packs/threshold-registry.yaml`）的 `dimensions` 決定，並產生到根 `_defaults.yaml` 的 `dimensions:`。
- **沒宣告維度的閾值寫 `{version="..."}` 不會送出**：共用鍵判決（`da-guard key-verdict`）把它讀成 `unread`（`dimension_undeclared`；寫在 `_critical` 鍵上，或平台連這個閾值都沒宣告時是 `no_row`），tenant-api 寫入時拒收。
- **版本值要符合 `^[a-z0-9][a-z0-9._-]*$`**：空字串、大寫、含空白的值與正則比對（`=~`）都會在 tenant-api 寫入時被拒收。字面上的 `version="default"` 保留給退回分支，同樣拒收。

*取捨*：不新增 `versioned:` 之類的 YAML 區塊，就不必改動每個租戶都會走的設定解析程式；代價是同一個閾值的多個版本散在幾個相鄰的鍵。

### 2. Rule pack 的處理：注入版本、退回 default、依嚴重度拆規則

cAdvisor（kubelet 內建的容器指標來源）的 CPU 指標不帶版本。kubernetes rule pack 在 recording rule（Prometheus 預先計算並存成新序列的查詢）裡 join kube-state-metrics 的 `kube_pod_labels`，把 Pod 的版本標籤帶成 `version`；沒有標籤資料的 Pod 改由 `kube_pod_info` 補一列、不帶版本，之後每一層聚合都保留它。接著閾值與指標兩邊都把空的 `version` 補成 `default`：

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
      - record: tenant_version:alert_threshold:container_cpu
        expr: |
          label_replace(
            max by(tenant, version, severity) (
              user_threshold{component="container", metric="cpu"}
            ),
            "version", "default", "version", "^$"
          )
```

每個嚴重度一條核心規則，結構是「精確命中，或退回 default」：

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
      - record: rule_pack_kubernetes:pod_container_high_cpu_warning:core
        expr: |
          (
            (
              tenant_version:pod_weakest_cpu_percent:vlabeled
              > on(tenant, version) group_left()
                tenant_version:alert_threshold:container_cpu{severity="warning"}
            )
            or
            (
              (
                tenant_version:pod_weakest_cpu_percent:vlabeled
                unless on(tenant, version)
                  tenant_version:alert_threshold:container_cpu{severity="warning"}
              )
              > on(tenant) group_left()
                tenant_version:alert_threshold:container_cpu{version="default", severity="warning"}
            )
          )
```

- **退回 default**：租戶只在某個版本需要不同閾值時才宣告，新版上線不會出現沒有閾值在看的空窗。`group_left()` 保留指標實際的版本，所以退回時告警仍標出是哪個版本。
- **依嚴重度拆規則**：固定嚴重度後，右邊每個（租戶、版本）只有一列。若用一條規則涵蓋所有嚴重度，同一個版本會對到好幾列，join 變成多對多，整條規則評估失敗。
- **維護排除不看版本**：告警規則在核心規則後面加上 `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`，租戶進維護時所有版本一起靜音。

**metadata 走 annotation，不進告警 label。** 租戶的 `runbook_url`、`owner`、`tier` 由 threshold-exporter 送成 `tenant_metadata_info`（值恆為 1）。所有 rule pack 都不把這些值帶進告警 label，而是在 annotation 評估時用同一個查詢樣板讀出：

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
          runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
```

理由是告警身分要穩定：exporter 的幾個副本各自重新載入設定，租戶改 metadata 後的一兩分鐘內送出的值可能不同。join 進 label 的話，告警的 label 會在兩個值之間跳動，`for:`（條件要持續多久才觸發）就重新計時。放在 annotation，最多只是顯示到其中一個副本的值；租戶沒有 metadata 時顯示空字串，告警照常觸發。寫法由 `check_metadata_annotations.py` 鎖定，細節見 [HA 設計](../design/high-availability.md) 的 4.3 節。

### 3. 部署前提：kube-state-metrics 要開 Pod 標籤

**kube-state-metrics 必須設 `--metric-labels-allowlist=pods=[app.kubernetes.io/version]`。** 它預設不送任何 Pod 標籤。兩種設錯的後果相同，但偵測的方式不同：

- **完全沒設**：`kube_pod_labels` 一列都沒有，Pod 由 `kube_pod_info` 取得，都沒有版本，全部比 `default`。版本閾值不生效，不帶版本的閾值照常。
- **設了，但沒列版本標籤**：後果一樣，但 `kube_pod_labels` 有資料，執行期告警看不出來。

三道防護：

- **執行期告警 `VersionAwareThresholdInert`**：有租戶宣告了 CPU 的版本閾值、它的 Pod 在跑，而該叢集完全沒有 `kube_pod_labels`，10 分鐘後觸發。
- **CI 檢查 `check_ksm_version_allowlist.py`**：repo 的 `k8s/` 底下每個 kube-state-metrics Deployment 的 allowlist 都要含 `app.kubernetes.io/version`，補上執行期告警看不到的第二種情況。
- **repo 自帶的部署已設好**（`k8s/03-monitoring/deployment-kube-state-metrics.yaml`）。

租戶可以用 tenant-api 的 `GET /api/v1/tenants/{id}/versions` 自查：哪些版本閾值真的送出、Pod 現在跑哪些版本、版本資料在不在。

## 後果與已知限制

- **打錯版本號會靜默退回 default。** 把 `v2` 寫成 `v22`，格式合法、照樣送出，只是沒有 Pod 對得上。`/versions` 把這種沒有 Pod 在跑的版本列在 `orphaned`。
- **範圍只有 `container_cpu` 與 `container_memory`。** 其他 rule pack 的規則不依 `version` 分組。`container_cpu_throttle` 的規則已是同樣的結構，但沒有宣告 `version` 維度，一律比 `default`。要開放它：在門檻登錄表為它加上 `dimensions: [version]`、跑 `python3 scripts/tools/lint/check_threshold_registry.py --regen`，並刪掉 `tests/shared/test_dimension_registry.py` 裡 `_KEPT_BUT_NOT_SERVED` 的對應例外。
- **`VersionAwareThresholdInert` 只看 CPU。** 只對記憶體宣告版本閾值、或完全沒宣告版本閾值時，kube-state-metrics 漏設不會有這條告警。
- **序列數截斷的順序是固定的。** 租戶超過 `max_metrics_per_tenant`（每租戶的閾值列數上限）時，exporter 先排序再截斷：不帶版本的閾值排前面、優先保留，帶版本的依標籤字典序從尾端截。每次抓取截掉同一組，告警才不會忽隱忽現。
- **儀表板與查詢要考慮 `version`。** 租戶開始寫版本鍵後，沒有聚合的 `user_threshold` 查詢會多出帶 `version` 的序列。
- **告警不帶 runbook_url、owner、tier label。** Alertmanager 要依租戶路由或抑制時用 `tenant`。

守住這些行為的測試：`tests/rulepacks/rule-pack-kubernetes_test.yaml`（沒有版本標籤的 Pod 比 default）、`tests/rulepacks/rule-pack-kubernetes-version-aware_test.yaml`（新舊版本並存與退回）、`TestResolveAtWithStats_DeterministicTruncation`（固定截斷）。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 閾值帶生效日期（`from`／`until`） | YAML 會累積早已過期的日期；時間也對不上漸進發佈的實際進度 |
| 提供寫入「目前版本」的 API | 多出第二個狀態來源，滾動升級中途呼叫會短暫不一致；指標帶的版本就是事實 |
| 升版時合併一支改閾值的 PR | 合併是瞬間的切換，對不上滾動升級的漸進過程；helm rollback 也不會反向 revert PR |
| 以 `or on() vector(0)` 補值 | 影響下游聚合，對「值為 0 就告警」的規則造成誤報；改為把空的 `version` 補成 `default` |
| 以 join 把 metadata 帶進告警 label | 可以直接依 owner、tier 路由，但副本不一致時告警身分會跳動、`for:` 重來 |

## 相關

- [ADR-103: 通知層抑制](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) — 同一組 warning／critical 的去重
- [ADR-201: `_defaults.yaml` 繼承](201-conf-d-defaults-are-inherited-level-by-level.md) — 閾值的目錄樹繼承
- [ADR-105: 自訂告警引擎](105-custom-alert-engine.md) — 自訂告警的閾值也走 `user_threshold`，但不帶 `version`
- [ADR-205: 沒有讀取端讀的鍵](205-keys-no-reader-reads-are-judged-by-measurement.md) — `unread` 的判定
- [版本感知閾值使用攻略](../scenarios/version-aware-thresholds.md) — 宣告、自查與 kube-state-metrics 的修復步驟
- [#423](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/423) — 功能追蹤
