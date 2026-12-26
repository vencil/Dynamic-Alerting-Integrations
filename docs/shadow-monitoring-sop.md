---
title: "影子比對與切換"
tags: [migration, shadow-monitoring, sop]
audience: [sre, platform-engineer]
version: v2.9.0
lang: zh
---

# 影子比對與切換

> **Language / 語言：** **中文 (Current)** | [English](./shadow-monitoring-sop.en.md)

給已經用 `da-tools migrate` 把舊規則原樣搬過來的人：確認新舊兩邊響的告警一樣，再把通知切到新的這邊。還沒決定要不要搬，先看[遷移指南](migration-guide.md)；想改用平台閾值而不是搬規則，看[漸進式遷移](scenarios/incremental-migration-playbook.md)。

⚠️ v2.9.0 映像還沒有這套流程，本頁的 `da-tools` 指令在那顆映像上不適用。下一版映像發布前，請從 repo 執行 `scripts/tools/ops/` 底下的同功能腳本，參數相同：`migrate_rule.py`、`generate_alertmanager_routes.py`、`validate_migration.py`、`shadow_verify.py`、`cutover_tenant.py`。先照[遷移指南第 4 節](migration-guide.md#4-遷移既有規則da-tools-migrate)建好它們要用的執行檔。 <!-- image-caveat: v2.9.0 -->

## 哪個階段誰會收到通知

搬過來的規則叫 migrated 規則，它的告警都帶 `da_migrated: "true"`。

| 階段 | 舊規則 | migrated 規則 |
|---|---|---|
| 比對期間 | 照常通知 | 會響，但送到不通知任何人的 `migrated-alerts-shadow` |
| 執行 `cutover` 後、重新產生路由前 | 照常通知 | 仍不通知 |
| 路由套用後、移除舊規則前 | 照常通知 | 開始通知，**同一件事會收到兩次** |
| 移除舊規則後 | 沒有了 | 照常通知 |

順序不能顛倒：先移除舊規則再切路由，中間就沒有任何人會收到通知。

## 1. 載入 migrated 規則

`migrate` 把結果寫在 `migration_output/.migration/`：

- `migrated/<租戶>/rules.yml`：規則檔。**放進 git**，切換後它就是線上規則的來源。
- `mapping/<租戶>.yaml`：新舊規則的對照，比對時要用。

把 `rules.yml` 載入**抓取原始指標的那台 Prometheus**（聯邦架構是邊緣那台）。用 Prometheus Operator 時，把內容包成 `PrometheusRule`。

**舊規則檔也留一份在 git**：回退與之後延長期限都要用。

再重新產生一次路由，讓 migrated 告警送進影子 receiver：

```bash
da-tools generate-routes --config-dir conf.d --apply --namespace monitoring
```

用 GitOps 或 Prometheus Operator 時不要加 `--apply`，做法見 [GitOps 部署指南](integration/gitops-deployment.md)與 [Operator Alertmanager 整合](integration/operator-alertmanager-integration.md)。影子路由由工具產生，不要自己手寫。

確認兩件事都生效：

```bash
da-tools shadow-verify preflight \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --alertmanager http://localhost:9093
```

`alertmanager_shadow_route` 必須通過。它顯示略過或警告時，整體仍會是 PASS，但影子路由還沒生效，比對期間會重複通知。

**聯邦架構**：`preflight` 與 `validate` 的 `--prometheus` 指向邊緣；`runtime`、`convergence`、`cutover`、`diagnose` 指向中央，因為租戶的閾值與維護狀態只在中央。

## 2. 開始比對

每個租戶跑一個，讓它持續執行。重新比對時，先刪掉上一次的 `validation_output/<租戶>/`；`cutover` 不會檢查裡面的結果是不是舊的。

```bash
mkdir -p validation_output/db-a
da-tools validate \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --watch --interval 300 --rounds 8064 \
  --auto-detect-convergence --stability-window 2017 \
  -o validation_output/db-a 2>&1 | tee -a validation_output/db-a/validate.log
```

每 5 分鐘比一次，連續 7 天都一致就寫出 `cutover-readiness.json` 並停止；最多跑 28 天。中間只要有一輪不一致或查詢失敗，7 天就重新算起。

- `--auto-detect-convergence` 不能省。沒有它就不會寫 `cutover-readiness.json`，跑完也不能切換。
- `--interval` 不能小於規則的評估間隔。
- 舊規則在另一台 Prometheus 時，加 `--legacy-prometheus <URL>`。
- 在容器或 Kubernetes Job 裡跑時，`-o` 要指到會留下來的目錄或 PVC。寫在容器內或 `emptyDir`，結束後報告就沒了。
- 用 Kubernetes Job 比對多個租戶時，Job 名稱帶上租戶（例如 `shadow-monitor-db-a`），切換後自己刪。`cutover` 只認得 `shadow-monitor` 這個名字，不分租戶，共用這個名字會停掉別人的比對。

前三天每天看一次，之後隔天看：

```bash
da-tools shadow-verify runtime \
  --report-csv validation_output/db-a/validation-report.csv \
  --prometheus http://localhost:9090
```

`validation-report.csv` 只有**最近一輪**的結果。要看進度（`Convergence: n/2017`）或之前哪一輪不一致，看 `validate.log`。

## 3. 看懂不一致

看 `validation-report.csv` 的 `Status`。`pin_selects_nothing`、`rule_not_loaded`、`window_too_short` 會讓 `validate` 直接停止，修好後要重新啟動。

| `Status` | 意思 | 怎麼辦 |
|---|---|---|
| `mismatch` | 只有一邊響 | 見下方 |
| `pin_selects_nothing` | 舊規則選得到資料，加上租戶條件後選不到；這條 migrated 規則永遠不會響 | 多半是資料沒帶對的 `tenant` 或 `namespace`。修正後重跑 `migrate` |
| `rule_not_loaded` | 某一邊的規則沒有載入 | `Migrated` 是 1：回到第 1 步。`Legacy` 是 1：檢查舊規則與 `--legacy-prometheus` |
| `window_too_short` | `--interval` 小於規則的評估間隔 | 調大 `--interval` |
| `unverifiable` | 兩邊都沒有資料、舊告警分不出是哪個租戶的，或查詢與規則評估出錯 | `Labels` 開頭是「查詢失敗」或「評估錯誤」：先修好。其他：等有資料，或由人判斷 |
| `other_tenant` | 舊規則為別的租戶響 | 正常，不用處理 |

`mismatch` 列的 `Legacy`、`Migrated` 兩欄標出是哪一邊響了：

- **同一條告警、同一輪有兩列，各響一邊**：兩邊的 label 不同。比對兩列的 `Labels`。
- **只有舊的響，而且只有部分資料**：打開對照檔，看加上租戶條件後的 `pinned` 是不是選得太窄。
- **每一輪都只有舊的響**：可能有另一條同名、沒有搬過來的舊規則。

工具本身停下來時，結束碼 2 會點名是哪個設定有問題，見 [validate](cli-reference.md#validate)。

## 4. 切換

**切換前確認**：比對期間包含業務高峰、週末與備份時段，而且租戶沒有在靜音或維護中。

```bash
da-tools shadow-verify convergence \
  --report-csv validation_output/db-a/validation-report.csv \
  --readiness-json validation_output/db-a/cutover-readiness.json \
  --prometheus http://localhost:9090
```

**執行切換**。先加 `--dry-run` 看它會做什麼，再拿掉執行：

```bash
da-tools cutover --tenant db-a --config-dir conf.d \
  --readiness-json validation_output/db-a/cutover-readiness.json \
  --prometheus http://localhost:9090 --dry-run
```

它在這個租戶的檔案寫入 `_routing_migrated: active`，停掉名為 `shadow-monitor` 的比對 Job（有的話）。**它不會套用路由，也不會移除舊規則**，接著由你依序做：

1. 重新產生並套用路由，指令 `cutover` 會印出來。用 GitOps 就先 commit。⚠️ 用 Prometheus Operator 時不要照印出的指令，改照 [Operator Alertmanager 整合](integration/operator-alertmanager-integration.md)更新 Secret。
2. 確認有一則 migrated 告警送到租戶的 receiver。
3. 從你原本放舊規則的地方，移除**這個租戶**的舊規則。還沒切換的租戶共用同一份檔案時，只拿掉這個租戶的部分。一條規則涵蓋所有租戶時，先在條件加上 `tenant!="db-a"` 排除它，等全部租戶都切完再刪整條。

如果只有最後的 `Verify tenant health` 失敗，設定其實已經寫入。它是說 Prometheus 查不到這個租戶的閾值；查明原因後接著做上面三件事，不需要回退。

最後檢查：

```bash
da-tools diagnose db-a --config-dir conf.d/ --prometheus http://localhost:9090
```

**`--force`** 跳過「已經一致」的檢查，適合測試環境，或有 `unverifiable` 而你已經自己確認過。它仍然需要 `--readiness-json`；還沒有這個檔時，把第 2 步的指令改成 `--rounds 1` 跑一次就會產生。

一次切一個租戶，每個租戶用自己的 `cutover-readiness.json`。

## 5. 回退

順序與切換相反，先讓舊規則回來：

1. 把舊規則加回去，確認它已載入。
2. 把租戶檔的 `_routing_migrated: active` 改成 `shadow`，或刪掉這一行。
3. 重新產生並套用路由。

之後刪掉 `validation_output/<租戶>/`，回到第 2 步重新比對。

## 6. 切換之後

**到期前決定規則的去留。** `migrate` 要求每條規則寫 `--expiry`，到期前 14 天起 `MigratedRulesExpiring` 會響。規則到期不會自己停掉，由你選一個：

| 選擇 | 做法 |
|---|---|
| 改用平台規則 | 先確認平台告警的條件、閾值與你的規則相當（`migrate` 的報告列出讀同一個指標的平台告警），設好閾值，再移除 migrated 規則。兩邊並存時會各自通知 |
| 繼續用 | 用**原本的舊規則檔**與新的 `--expiry` 重跑 `migrate`。它會整份覆寫 `rules.yml`，你手動刪過的規則會回來，套用前先看 `git diff` |
| 不需要了 | 從 `rules.yml` 移除 |

**可以刪的**：`validation_output/`，以及已經放進 git 的規則檔以外的 `migration_output/`。⚠️ 不要在規則檔進 git 之前刪 `migration_output/`，那是線上規則唯一的來源。

`migrate` 怎麼改寫規則，見[遷移引擎](migration-engine.md)。
