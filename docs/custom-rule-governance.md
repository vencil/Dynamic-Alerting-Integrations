---
title: "自訂規則治理"
tags: [governance, custom-rules]
audience: [platform-engineer, domain-expert]
lang: zh
---
# 自訂規則治理

> **Language / 語言：** **中文（當前）** | [English](./custom-rule-governance.en.md)
>
> 給平台團隊與領域專家：租戶需要新的告警時，該用哪一種做法、誰負責，以及自己寫的規則怎麼審查與淘汰。

## 先選做法

由上往下選，**用第一個做得到的**。越往下，之後要維護的東西越多。

| 需求 | 做法 | 誰來做 | 規則數怎麼增加 |
|---|---|---|---|
| 平台已有的告警，換個數字、關掉或改通知 | [改租戶設定](getting-started/for-tenants.md) | 租戶 | 不增加 |
| 平台沒有的告警，看一個指標、比值或趨勢 | [自訂告警 `_custom_alerts`](integration/custom-alert-patterns.md)，不用寫 PromQL | 租戶 | 相同寫法的租戶共用 |
| 好幾個租戶都需要的複合條件 | [加進 Rule Pack](getting-started/for-domain-experts.md) | 領域專家 | 全部租戶共用 |
| 只有一個租戶需要，以上都做不到 | [自己寫規則](#自己寫規則) | 領域專家代寫 | 每個租戶各自增加 |

複合條件的例子是 `MariaDBSystemBottleneck`：連線使用率與執行中的查詢數**同時**超標才響。它沒有另外的開關，用到的閾值都有設定才會運作；把其中一個設成 `"disable"` 就關掉。

## 自己寫規則

每多一條，就多一份只服務一個租戶的維護工作，所以要先說明為什麼前三種做不到。

### 1. 寫規則檔

放在 `<目錄>/<租戶>/` 底下，目錄名就是租戶 ID：

```yaml
# rule-packs/custom/shop-a/special-tablespace.yaml
groups:
  - name: custom_shop_a
    interval: 30s                 # 自己一個 group，跑得慢也不影響平台的規則
    rules:
      - alert: ShopASpecialTablespaceFull
        expr: custom_tablespace_usage{tenant="shop-a", tablespace="SPECIAL_APP"} > 95
        for: 5m
        labels:
          tenant: shop-a
          severity: warning
        annotations:
          summary: "特殊 tablespace 使用率超過 95%"
          owner: team-shop-a      # 找誰
          expiry: "2099-06-30"    # 什麼時候要重新檢討
          justification: "只有這個 tablespace 要用不同的上限"
```

`owner` 與 `expiry` 要寫在 `annotations`，不要寫在 `labels`。label 是告警身分的一部分，改了會讓正在響的告警先恢復、再重新通知一次。

### 2. 檢查

```bash
da-tools lint rule-packs/custom/ --ci
```

檢查項目見 [CLI 參考的 lint](cli-reference.md#lint)。容易寫錯的地方：

| 被擋下的寫法 | 為什麼 | 改成 |
|---|---|---|
| selector 沒有寫 `tenant="shop-a"`，或用正規式、不等於 | 會讀到其他租戶的資料 | 用等號寫租戶 ID |
| kube-state-metrics、cAdvisor 的指標寫 `tenant="shop-a"` | 這些指標沒有 `tenant`，規則永遠不會響 | `namespace="shop-a", tenant=""`（填租戶的 namespace） |
| `labels` 沒有寫 `tenant` | 通知送不到租戶 | `tenant: shop-a` |
| 查詢範圍很長，或用了禁止的函式 | 拖慢所有人的規則 | 縮短範圍，或改用 [`forecast`](integration/custom-alert-patterns.md) |

租戶的 namespace 名稱和租戶 ID 不同時，先[在 conf.d 宣告](integration/byo-prometheus-integration.md)，再讓 `lint` 帶 `--config-dir <conf.d>`，它才知道哪些 namespace 是這個租戶的。`da-tools init` 產生的 CI 已經帶了。⚠️ v2.9.0 映像沒有這個選項 <!-- image-caveat: v2.9.0 -->。

⚠️ 這項檢查防的是失誤，不是安全邊界。能改 CI 的人可以拿掉它，Prometheus 不會替你擋。

### 3. 載入

`lint` 只檢查，不部署。通過之後，由平台團隊把檔案做成 ConfigMap：

```bash
kubectl create configmap prometheus-rules-custom-shop-a -n monitoring \
  --from-file=special-tablespace.yml=rule-packs/custom/shop-a/special-tablespace.yaml \
  --dry-run=client -o yaml | kubectl apply -f -
```

第一次還要把 `prometheus-rules-custom-shop-a` 加進 Prometheus 掛載的 `projected.sources`，再重新載入，做法和[載入 Rule Pack](integration/byo-prometheus-integration.md) 相同。ConfigMap 裡的檔名要用 `.yml` 結尾，那一頁的 `rule_files` 只讀這種檔。

### 檢查的政策

預設政策如下。查詢範圍連同外層的子查詢一起算，所以 `max_over_time(rate(x[5m])[1h:1m])` 是 1 小時 5 分，超過上限。

```yaml
--8<-- ".github/custom-rule-policy.yaml:rules"
```

要改就複製[整份政策檔](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/custom-rule-policy.yaml)，用 `--policy <檔>` 指定；沒寫的鍵沿用預設。鍵名、函式名或時間寫錯時，`lint` 會說明原因並以結束碼 2 結束，不會略過。

政策限制的是每條規則的計算量，不限制條數：拖慢 Prometheus 的多半是少數幾條很重的規則。

## 誰負責什麼

一個人可以身兼數職，重點是每件事都有人負責。

| 發生的事 | 誰處理 |
|---|---|
| Prometheus 或通知停擺 | 平台團隊 |
| 閾值設得太低，一直誤報 | 租戶 |
| 共用的規則邏輯有錯 | 領域專家 |
| 自己寫的規則誤報或漏報 | 該租戶（`owner`）。就算是別人代寫的也一樣 |
| 自己寫的規則拖慢 Prometheus | 平台團隊先下架，修好再重新提交 |

## 定期檢討

⚠️ 規則到期**不會自動停用，也不會提醒**。`lint` 只檢查 `expiry` 是不是日期，不看過期了沒。建議每季檢討一次自己寫的規則：

| 情況 | 怎麼做 |
|---|---|
| 好幾個租戶有類似的規則 | 由領域專家做成 Rule Pack 裡的共用規則，再移除各自的 |
| 已經過了 `expiry` | 找 `owner`，決定續期或移除 |
| 計算時間一直偏高 | 請 `owner` 改寫；限期內沒改就下架 |
| 其他 | 留到下次 |

## 確認載入的規則和 Git 一致

規則可能在部署後才走樣，例如重新載入失敗，或有人直接改了 ConfigMap。Git 是唯一的來源，發現不一致就改 Git 再部署。

**Rule Pack**：用 [`da-tools runtime-audit`](cli-reference.md#runtime-audit) 比對。它只看指定目錄下的 `rule-pack-*.yaml`，比對規則有沒有載入、執行是否正常，不比對運算式。它只回報，不會自動修正。

**自己寫的規則**：直接向 Prometheus 查，再和 Git 裡的 `expr` 比對。沒有輸出就是沒有載入。

```bash
curl -s http://localhost:9090/api/v1/rules | jq '.data.groups[].rules[] | select(.name == "ShopASpecialTablespaceFull") | {query, health}'
```

## 相關

- [CLI 參考的 lint](cli-reference.md#lint)：全部選項、檢查項目與結束碼
- [治理與安全](governance-security.md)：誰能改什麼、怎麼查是誰改的
- [ADR-105](adr/105-custom-alert-engine.md)：為什麼用填參數的方式取代 PromQL
