---
title: "把 conf.d 分成目錄"
tags: [conf.d, configuration, multi-tenant]
audience: [platform-engineer, devops]
version: v2.9.0
lang: zh
---
# 把 conf.d 分成目錄

> **Language / 語言：** **中文 (Current)** | [English](./conf-d-directories.en.md)

租戶檔可以全部放在 `conf.d/` 根目錄，也可以分目錄放。分目錄之後，每一層都能放一份 `_defaults.yaml`，讓底下的租戶共用同一組預設值。

## 需不需要分

| 情況 | 建議 |
|---|---|
| 不同團隊、地區或環境要不同的預設值 | 分 |
| 租戶檔多到不好找，或想讓不同團隊審查不同目錄 | 分 |
| 所有租戶共用一組預設值就夠 | 不分 |
| **租戶要從管理介面改自己的設定** | 不分，或只搬用 Git 管理的租戶 |

⚠️ 最後一列是主要的代價：放在子目錄的租戶，管理介面與 tenant-api 只能看，不能改（寫入回 `409`），只能改 Git。

兩種可以混用。沒搬的租戶照常運作，只套用根目錄的 `_defaults.yaml`；以後要分也隨時可以分。

## 目錄長什麼樣

```text
conf.d/
├── _defaults.yaml                  # 所有租戶
├── finance/
│   ├── _defaults.yaml              # finance 底下的租戶
│   ├── us-east/prod/shop-mysql.yaml
│   └── eu-west/prod/bank-mysql.yaml
└── log-redis.yaml                  # 沒分目錄的租戶，照常運作
```

- 層數與目錄名稱不限。`_defaults.yaml` 想放哪一層就放哪一層，沒有共用值的那層不用放。
- 目錄名稱不會變成設定。租戶的 `domain`、`region`、`environment` 仍寫在租戶檔的 `_metadata`。
- 檔名就是租戶名稱，搬目錄時不要改名。一個租戶只能有一個檔，**重複時 exporter 會拒收整份設定**。

## 值從哪一層來

由外到內逐層疊加，內層蓋過外層，租戶自己寫的最優先：

```yaml
# conf.d/finance/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 90     # 平台檔：數字，不加引號
```

```yaml
# conf.d/finance/eu-west/prod/bank-mysql.yaml
tenants:
  bank-mysql:
    mysql_connection_usage_percent: "98" # 租戶檔：加引號的字串
```

`shop-mysql` 沒有寫，所以是 90；`bank-mysql` 是 98。

三件容易弄錯的事：

- 閾值要在根目錄的 `defaults:` 有值，或平台有內建值，子目錄寫的值才會生效。
- 清單是整份取代，不會接在一起。
- 要關掉某個閾值寫 `"disable"`，不要寫 `null`。

通知設定（`_routing_defaults`）也逐層疊加，但只比對最上層的鍵：內層寫了 `receiver`，就整個換掉外層的 `receiver`。完整規則見 [conf.d 繼承與合併規格](../design/conf-d-inheritance.md)。

查一個租戶的每個值來自哪個檔：

```bash
da-tools explain-keys --config-dir conf.d --tenant shop-mysql
```

```text
shop-mysql
  key                             source                  read_by   verdict
  mysql_connection_usage_percent  finance/_defaults.yaml  exporter  read
```

（節錄。`source` 是 `—` 的鍵用平台內建值。）

⚠️ v2.9.0 映像還沒有 `explain-keys`，而且產生通知路由時只讀根目錄的租戶。分目錄前先換成更新的映像與 chart。 <!-- image-caveat: v2.9.0 -->

## 搬過去

先只搬檔案，確認結果不變，再另開一支 PR 加各層的 `_defaults.yaml`。兩件事一起做，有差異時分不出原因。

**1. 留一份搬之前的**

```bash
cp -r conf.d conf.d.before
```

**2. 用 `git mv` 搬**

```bash
mkdir -p conf.d/finance/us-east/prod
git mv conf.d/shop-mysql.yaml conf.d/finance/us-east/prod/
```

檔案很多時，repo 裡的 [`migrate_conf_d.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/dx/migrate_conf_d.py) 會照每個租戶的 `_metadata` 搬到 `<domain>/<region>/<environment>/`；先用 `--dry-run` 看它要搬哪些。

**3. 確認結果不變**

```bash
da-tools config-diff --old-dir conf.d.before --new-dir conf.d
da-tools validate-config --config-dir conf.d
```

`config-diff` 要印出 `No changes detected.`，結束碼 0。它比較的是每個租戶最後的閾值與通知，不是檔案，所以單純搬檔不算變更。

## 改一層預設值之前

改 `_defaults.yaml` 會影響底下所有租戶。用同一個指令先看影響哪些。例如在 `finance/` 加上前面那份 `_defaults.yaml`：

```text
## Threshold Changes

| Metric | Before | After | Change | Affected Alerts | Tenants |
|--------|--------|-------|--------|-----------------|---------|
| mysql_connection_usage_percent | 80 | 90 | looser | MariaDBHighConnections, MariaDBSystemBottleneck | tenant `shop-mysql` |
```

`bank-mysql` 自己寫了值，不受影響，所以不在名單裡。用 `da-tools init` 產生的 CI，會在改到設定的 PR 上附這份報告（GitLab 是附在 MR 上的檔案連結），見 [GitOps 部署](gitops-deployment.md#2-在-pr-上檢查)。

## 相關

- 為什麼這樣設計：[ADR-200](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)（目錄）、[ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)（繼承）
- [租戶上線到下架](tenant-lifecycle.md)
