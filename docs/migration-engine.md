---
title: "遷移引擎"
tags: [migration, ast-engine]
audience: [platform-engineer, devops]
lang: zh
---
# 遷移引擎

> **Language / 語言：** **中文 (Current)** | [English](./migration-engine.en.md)

給要審查 `da-tools migrate` 產出、或被它拒絕後想知道原因的平台工程師。怎麼執行見[遷移指南](migration-guide.md#原樣搬規則)，全部參數與結束碼見 [CLI 參考](cli-reference.md#migrate)。

## 它改了什麼

`migrate` 不轉換規則。告警名稱、條件的意思、`for`、原有的 label 與 annotation 都保留，只做三件事：

1. **每個查詢加上租戶條件**，讓它只看到這個租戶的資料。
2. **標記**：每條規則加上 `tenant` label；告警另加 `owner`、`expiry` annotation 與 `da_migrated: "true"`，通知靠最後這個分流。
3. **附一條到期提醒** `MigratedRulesExpiring`，到期前 14 天開始響。它不帶 `da_migrated`，影子比對期間也會通知。

加條件用的是 Prometheus 自己的語法分析器，不是文字取代，所以產出的查詢可能換了排版，意思不變。

## 加什麼條件

由查詢讀的指標決定：

| 指標 | 加上的條件 |
|---|---|
| 帶 `tenant` 的指標，包括平台不認得的 | `tenant="<租戶>"` |
| 以 namespace 分租戶的：`kube_pod_*` 這類 namespace 內的物件、`container_*`、`kubelet_*` | `namespace="<租戶的 namespace>", tenant=""`。與租戶 ID 不同名時要帶 `--config-dir` |
| 分不出租戶的：`kube_node_*`、`up`、`go_*`、`ALERTS`、Prometheus 與 Alertmanager 自己的指標 | 拒絕。這是整個平台的規則 |

## 一起搬的 recording rule

告警讀到同一個檔案裡的 recording rule 時，那條也會一起搬，名稱改成 `migrated:<租戶>:<原名>`（租戶的 `-` 寫成 `_`），讀它的規則跟著改。新舊規則在同一台 Prometheus 上，不改名就會互相讀到對方的結果。

沒有告警讀到的 recording rule 不搬，報告會列出來。

## 什麼時候會拒絕

只要一條被拒，就列出所有原因、結束碼 2，**一個檔都不寫**。

| 原因 | 怎麼修 |
|---|---|
| 指標分不出租戶 | 從檔案拿掉，留在平台原本的規則裡 |
| 查詢沒有直接寫出指標名稱 | 改成寫明名稱 |
| 查詢已有不同的 `tenant` 或 `namespace` 條件 | 拿掉那個條件，或改用對的 `--tenant` |
| 讀到檔案裡沒有定義的 recording rule | 把定義它的檔案一起給 |
| recording rule 加上 `tenant` 後，運算的配對方式會改變 | 讓兩邊都帶 `tenant`（例如 `by (tenant)`），或寫 `ignoring(tenant)` |
| 已有不同值的 `tenant`、`da_migrated`、`owner`、`expiry`，或 `owner`、`expiry` 寫成 label | 拿掉它們，由工具寫入 |
| 查詢本身用到 `da_migrated` | 改用別的 label |
| 名稱和工具要寫的相同（改名後的 recording rule、到期提醒） | 換一個名稱 |

寫檔前還會用自訂規則的 [`lint`](cli-reference.md#lint) 檢查自己的產出，有錯誤也同樣不寫。

## 報告裡要看的

- **平台也有讀同一個指標的告警。** 這只是告訴你，不代表平台那條能取代你的：它的閾值鍵可能沒有預設值，條件也可能不同。切換後兩條都會通知；只要一條，就刪掉搬過來的，或把平台的閾值鍵設成 `disable`。
- **多叢集的提醒。** 查詢依 `instance`、`pod` 等分組卻沒有 `da_cluster` 時，在同時收多個叢集資料的 Prometheus 上，會把不同叢集混在一起。工具不會改，由你判斷。

## 產出的檔案

都在 `-o` 指定的目錄下：

| 檔案 | 用途 |
|---|---|
| `.migration/migrated/<租戶>/rules.yml` | 規則檔。由**抓取原始指標的那台 Prometheus** 載入；聯邦架構是邊緣那台，載入中央的話，只帶 namespace 的規則永遠不會響 |
| `.migration/mapping/<租戶>.yaml` | 每條規則加條件前後的對照，影子比對要用 |
| `migration-report-<租戶>.txt` | 報告 |

## 切換後的通知有什麼不同

租戶設定 `_routing_migrated: active` 後，搬過來的告警和他的其他告警走同一條路，有兩個例外：

- 帶 `component=custom` 的，不會送到自訂告警專用的路由。
- 搬過來的 critical 不會壓掉平台的 warning；平台的 critical 仍會壓掉搬過來的 warning。

⚠️ 你自己寫在 Alertmanager 設定裡的抑制規則，來源要排除 `da_migrated="true"`，否則影子期間的告警可能壓掉真正的通知。`generate-routes` 會警告，加 `--strict` 則直接拒絕。

操作步驟見[影子比對與切換](shadow-monitoring-sop.md)。
