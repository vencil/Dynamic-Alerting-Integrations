---
title: "租戶上線到下架"
tags: [scenario, tenant-lifecycle]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---

# 租戶上線到下架

> **Language / 語言：** **中文 (Current)** | [English](./tenant-lifecycle.en.md)

給平台工程師：接一個新租戶、日常調整、最後移除。租戶自己怎麼改設定見 [Tenant 快速入門](../getting-started/for-tenants.md)；要把既有規則搬進來見[遷移指南](../migration-guide.md)。

範例租戶叫 `db-product-01`，用 PostgreSQL。

## 上線

先確認四件事：資料庫類型、所在的 namespace、對應的 exporter 是否已部署、通知要送給誰。

**1. 產生租戶檔**

```bash
da-tools scaffold --tenant db-product-01 --db postgresql \
  --namespaces ns-prod,ns-staging --routing-receiver https://hooks.example.com/db-product \
  --non-interactive --output-dir scaffold_output
cp scaffold_output/.scaffold/conf.d/db-product-01.yaml conf.d/
```

`--routing-receiver` 是通知要送到的 webhook；其他方式用 `--routing-receiver-type` 指定。不給就沿用平台預設的收件對象。

只複製租戶檔。同時產生的 `_defaults.yaml` 是範本，不要蓋掉你現有的。

有給 `--namespaces` 時，還會產生 `relabel_configs-db-product-01.txt`：加進 Prometheus 的抓取設定，這些 namespace 的指標才會帶上租戶名稱。

**2. 決定初始閾值**

不確定就先用平台預設值。上線跑滿一週後，用累積的資料看建議值：

```bash
da-tools threshold-recommend --tenant db-product-01 --config-dir conf.d/ --prometheus http://localhost:9090
```

**3. 檢查並部署**

```bash
da-tools validate-config --config-dir conf.d/
```

通過後照平常的流程開 PR、合併、部署。conf.d 怎麼送上叢集見 [GitOps 部署指南](../integration/gitops-deployment.md)。

**4. 確認生效**

```bash
da-tools diagnose db-product-01 --config-dir conf.d/ --prometheus http://localhost:9090
da-tools check-alert PostgreSQLHighConnections db-product-01 --prometheus http://localhost:9090
da-tools explain-route --config-dir conf.d/ --tenant db-product-01
```

`explain-route` 最後印出的 `receiver` 要是你在第 1 步決定的收件對象。`diagnose` 印出 JSON，看 `status`：

- `healthy`：通過。
- `error`：原因在 `issues`。
- `unchecked`：沒發現問題，但 `skipped` 列的項目沒有檢查。Pod 與 exporter 目前只有 MariaDB 會檢查，其他資料庫改在 Prometheus 查 `user_threshold{tenant="db-product-01"}` 與 `pg_up{tenant="db-product-01"}`，兩個都有結果才算接好。

## 日常調整

| 要做的事 | 指令 |
|---|---|
| 改一個閾值 | `da-tools patch-config db-product-01 <鍵> <值> --config-dir conf.d/` |
| 改之前看歷史上會多響或少響幾次 | `da-tools backtest --config-dir conf.d --baseline conf.d-old --lookback 7d` |
| 查告警為什麼沒響 | `da-tools diagnose`、`da-tools check-alert`，見[故障排查](../troubleshooting.md#告警該響沒響) |

`patch-config` 只改本機的檔案，改完一樣要部署。它寫入的數字沒有引號，先補上（`pg_connections: "70"`），否則 `validate-config` 不會通過。

靜音（告警照響、不通知）與維護（多數告警不響，整座叢集停擺這類仍會響）寫在租戶檔裡，可以設到期時間：

```yaml {.confd}
tenants:
  db-product-01:
    _silent_mode: {target: all, expires: "2099-12-31T23:59:59Z"}
```

`expires` 要寫完整的時間與時區。寫錯時**整個靜音不會生效**，部署後用 `diagnose` 確認 `operational_mode` 是 `silent:all`。維護與每週固定時段的寫法見 [Config-Driven 架構設計 §2.7](../design/config-driven.md#27-三態運營模式-operational-modes)。

## 下架

**1. 預檢**。不加 `--execute` 時只檢查、不刪檔：

```bash
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
da-tools offboard db-product-01 --config-dir conf.d --state state.json
```

`state.json` 讓工具看到群組、檢視與聯邦設定有沒有還在引用這個租戶。沒有部署 tenant-api 就改加 `--skip-state-check`。

**2. 執行並部署**

```bash
da-tools offboard db-product-01 --config-dir conf.d --state state.json --execute
```

它會刪掉租戶檔；檔案的歷史在 Git 裡，不必另外備份。接著照平常的流程部署。

**3. 清理其他東西**：Prometheus 抓取設定裡這個租戶的 relabel、它的 exporter、自訂規則檔，以及通知憑證 Secret `da-db-product-01`。第 1、2 步的輸出如果列出「state store 引用」，也照每一項附的做法清掉；`offboard` 不會替你清。

⚠️ 刪 Secret 之前，先從 Alertmanager 的掛載移除它並部署（Prometheus Operator 是 `spec.secrets`）。掛載指到不存在的 Secret 時，Alertmanager 下次重啟會起不來，**所有租戶**都收不到通知。

**4. 確認**。第 3 步都清完，而且下面的查詢沒有結果，就完成了：

```promql
user_threshold{tenant="db-product-01"}
```
