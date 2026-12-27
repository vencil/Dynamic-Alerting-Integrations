---
title: "遷移指南"
tags: [migration, getting-started]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: zh
---
# 遷移指南

> **Language / 語言：** **中文 (Current)** | [English](./migration-guide.en.md)

給手上已經有 Prometheus 告警、要搬到這個平台的平台工程師。這頁幫你選路線，每條路線的步驟在各自的頁面。

沒有舊告警要搬，只是接一個新租戶：直接看[租戶上線到下架](integration/tenant-lifecycle.md)。

## 先選路線

| 你想要 | 路線 |
|---|---|
| 規則一條都不改，先搬過來再說 | [原樣搬規則](#原樣搬規則) |
| 改用平台附的規則，自己只管閾值 | [改用平台閾值](#改用平台閾值) |
| 連 Prometheus 的儲存也要換成 VictoriaMetrics | [連儲存一起換](#連儲存一起換) |

前兩條的差別：

| | 原樣搬規則 | 改用平台閾值 |
|---|---|---|
| 適合 | 自己寫的規則、平台規則包沒有涵蓋的服務 | 資料庫等[平台規則包](rule-packs/README.md)已涵蓋的服務 |
| 告警條件 | 和原本相同 | 用平台的，搬之前要確認意思相當 |
| 之後誰調整 | 改規則檔的人 | 租戶改自己的 YAML，不用碰 PromQL |
| 確認方法 | 工具逐條比對新舊告警 | 新舊並行一段時間，由人比對 |
| 要記得的事 | 每條規則有到期日，到期前要決定去留 | 規則包沒涵蓋的條件要另外處理 |

兩條可以混用。例如先全部原樣搬，到期前再把規則包有涵蓋的逐條換掉。

## 搬之前

1. **清掉不值得搬的告警。** 找出長期亂響或從沒響過的：

    ```bash
    da-tools alert-quality --prometheus http://localhost:9090 --period 30d
    ```

2. **盤點現有設定。** [`onboard`](cli-reference.md#onboard) 讀你的 Alertmanager、規則與抓取設定，產出遷移計畫，不改動任何東西。
3. **確認資料分得出租戶。** 每個租戶的指標都要帶 `tenant` label，見 [BYO Prometheus 整合](integration/byo-prometheus-integration.md)。
4. **告警有接自動化動作（webhook）的**，先讀[告警設計的 §4–§5](alerting-best-practices.md)。新舊並行時，同一件事可能通知兩次，動作也就會執行兩次。

指令的執行方式見 [CLI 參考的 Docker 使用模式](cli-reference.md#docker-使用模式)，安裝與驗章見 [Migration Toolkit 安裝](migration-toolkit-installation.md)。

## 原樣搬規則

`da-tools migrate` 一次處理一個租戶：告警名稱、條件與等待時間都不變，只在每個查詢加上租戶條件，並標上負責人與到期日。它改了什麼、什麼情況會拒絕，見[遷移引擎](migration-engine.md)。

⚠️ v2.9.0 映像的 `migrate` 還是舊版，做法不同。下一版映像發布前，從 repo 執行，並先建好它需要的執行檔（要有 Go）： <!-- image-caveat: v2.9.0 -->

```bash
make da-read-build da-guard-build da-crdecode-build
export DA_READ_BINARY="$PWD/.build/da-read" DA_GUARD_BINARY="$PWD/.build/da-guard" \
       DA_CRDECODE_BINARY="$PWD/.build/da-crdecode"
```

先預覽，再產出：

```bash
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o migration_output
```

**只要有一條被拒，整批都不會產出。** 預覽會逐條說明原因。最常見的是看節點、或看 `up` 這類不分租戶的規則：它們屬於整個平台，從檔案拿掉，另外保留在原處。

接著照[影子比對與切換](shadow-monitoring-sop.md)做：載入、比對、切換、移除舊規則。切換之前，搬過來的規則不會通知任何人，舊規則照常通知。

## 改用平台閾值

不搬規則。部署平台的規則包，把舊規則裡的數字寫成租戶的閾值：

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "80"
```

⚠️ **單位可能不同，不能照抄數字。** 舊規則寫「超過 100 條連線」，平台的鍵卻是「用掉幾 % 的連線上限」；上限是 125 時，100 條等於 80。每條告警比的是什麼，見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)。

步驟見[漸進式遷移](scenarios/incremental-migration-playbook.md)：先挑一個服務試做，新舊並行，確認後再切換，之後逐個擴展。平台沒有的指標，由平台團隊[加進規則包](getting-started/for-domain-experts.md)，或由租戶寫成[自訂告警](getting-started/for-tenants.md)。

`da-tools cutover` 只用於原樣搬規則，這條路線用不到。

## 連儲存一起換

儲存、規則、通知同時換，任何一處出錯都很難判斷原因。能分開就分開：先照[從現有的 Prometheus 換過來](integration/victoriametrics-integration.md#從現有的-prometheus-換過來)換儲存，穩定後再走上面兩條路線之一。

## 遇到問題

| 狀況 | 看哪裡 |
|---|---|
| `migrate` 拒絕我的規則 | [遷移引擎：什麼時候會拒絕](migration-engine.md#什麼時候會拒絕) |
| 新舊告警比對不一致 | [看懂不一致](shadow-monitoring-sop.md#3-看懂不一致) |
| 切換後要退回 | [影子比對與切換：回退](shadow-monitoring-sop.md#5-回退) |
| 規則或閾值改了沒生效、告警沒響 | [故障排查](troubleshooting.md) |
| 從舊版 chart 的 `thresholdConfig.tenants` 升級 | [GitOps 部署：從舊版 chart 搬到切片](integration/gitops-deployment.md#從舊版-chart-搬到切片) |
| VictoriaMetrics 本身的問題 | [VictoriaMetrics 官方文件](https://docs.victoriametrics.com/) |
