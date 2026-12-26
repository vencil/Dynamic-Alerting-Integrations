---
title: "ADR-202: tenant id 合法字元集的單一來源"
tags: [adr, config, multi-tenant, dx]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-202
tracking_kind: adr
status: accepted
domain: platform
created_at: 2026-10-03
updated_at: 2026-12-25
---

# ADR-202: tenant id 合法字元集的單一來源

> **Language / 語言：** **中文 (Current)** | [English](./202-single-source-for-the-legal-tenant-id-character-set.en.md)

## 狀態

**Accepted**（2026-10-03）

## 決策摘要

什麼是合法的 tenant id，只有一條規則：DNS-1123 label（Kubernetes 物件名稱常用的格式），只寫在 tenant-config schema 一處，各語言讀它或由它產生的副本。遇到不合法的 id，路由產生器失敗、不輸出設定；exporter 照常載入，只印 WARN；tenant-api 拒絕寫入，既有的仍讀得到，除非 id 含 `..` 或路徑分隔字元。

## 背景

決定之前，repo 裡有四份互不一致的 tenant id 規則，有的接受大寫與底線，有的沒有長度上限；有些工具則幾乎不檢查。同一個 id 會被一支工具接受、被另一支拒收。

選 DNS-1123 的原因：

- **id 會進到 Kubernetes 物件名稱與 label。** 物件名稱只接受小寫英數、`-`、`.`；接受大寫或底線的規則，會讓同一個 id 在設定檔裡合法、放進 K8s 物件卻不合法。
- **它只往嚴的方向收**：合這條規則的 id，在先前每一份規則下都合法；格式也與 Kubernetes namespace 的命名一致。

## 決策

1. **規則是 DNS-1123 label**：小寫英數與 `-`，長度 1–63，首尾是英數。
2. **規則只寫一次**，在 tenant-config schema 的 `definitions.tenantId`。Python 在執行時讀它；Go 與 portal 讀從它產生的 JSON 副本。
3. **路由產生器遇到不合法的 id，任何模式都非零退出、不輸出設定。**
4. **exporter 照常載入，只印 WARN。**

### 範例：一個不合法的 id

```yaml {.confd .expect-invalid}
# conf.d/Team_A.yaml
tenants:
  Team_A:
    mysql_connection_usage_percent: "70"
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/a"
```

`generate_alertmanager_routes.py --config-dir conf.d --output-alertmanager --dry-run` 的輸出（結束碼 1；`--validate` 相同）：

```text
Config files: 1 read, 0 skipped
FAIL: 1 invalid tenant id(s) — nothing was generated, written or applied; rename the tenant(s):
  Team_A.yaml: tenant id 'Team_A' is not a valid tenant id (Tenant id (ADR-202): a DNS-1123 label — 1-63 characters of lowercase letters, digits and '-', starting and ending with a letter or digit.) — no route, receiver or inhibit rule is rendered for it
```

括號裡的那句是 schema 的 `definitions.tenantId.description`；產生器、da-guard 與 tenant-api 的錯誤訊息都引用它，不各自描述規則。改名為 `team-a` 後才會產生設定。

## 決定的細節

### 1. 規則是 DNS-1123 label

```text
^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$
```

- 含大寫、底線或超過 63 字元的 id 必須改名。
- 全數字的 id（例如 `123`）合法。
- 63 字元上限不扣前綴：id 本身就用在檔名、ConfigMap key 與 label 值。

### 2. 規則只寫一次，在 tenant-config schema

- **規則本體**：`docs/schemas/tenant-config.schema.json` 的 `definitions.tenantId`。`properties.tenants` 以 `propertyNames` 引用它，所以 schema 檢查會檢查每個租戶 key。不另寫 `maxLength`：pattern 已限制長度，重複寫只會讓一個違規出現兩條錯誤。
- **Python**：`_lib_validation.is_valid_tenant_id` 在執行時讀這個 pattern，各工具都呼叫它，不自己寫 regex。讀不到 schema 時直接報錯，不當成合法。
- **Go 與 portal**：Go binary 在執行時讀不到 repo 的 `docs/`，所以用產生的副本。`scripts/tools/dx/gen_tenant_id_json.py` 從 schema 抽出規則，各寫一份給 Go（`components/threshold-exporter/app/pkg/tenantid/tenant_id.json`，由 `tenantid.Valid` 讀）與 portal（`_common/data/tenant-id.json`，由 `isValidTenantId` 讀）。pre-commit 的 `tenant-id-json-check` 要求兩份副本都等於重新產生的結果。
- **portal 用在哪裡**：Config Lint 判定貼入設定的每個租戶 key（不合法報 `invalid-tenant-id`）；Alert Builder 與 Routing Trace 判定 `tenant` label 的值；要使用者輸入租戶 id 的頁面（例如 CI/CD Setup Wizard）判定那個輸入。
- **pattern 只能用三種語言解讀一致的寫法**：ECMA-262、Python `re`、Go RE2 都相同的字元類、`{m,n}`、`^`、`$`，不得用 lookaround（前後環視）、反向參照或 Unicode 類別。比對一律是完整比對；Python 用 `re.fullmatch`，因為它的 `$` 會放過結尾的換行。

### 3. 產生器在任何模式都非零退出

產生器遇到不合法的 id，不論 `--output-alertmanager`、`--output-configmap`、`--apply` 還是 `--validate`，加不加 `--dry-run` 或 `--strict`，都以結束碼 1 退出、不輸出設定。

產生器對部分問題只印 WARN、跳過該項，產生照樣成功。這裡不能這樣做：跳過一個租戶會丟告警。它的告警會落到 root route 的 receiver，而 repo 出貨的預設 root receiver 沒有接任何通道，等於靜默丟棄。

**tenant-api 的寫入**套用同一條規則：強制點在 `gitops.guardTenantID`，handler 層的 `confd.ValidateWritableTenantID` 提早回 400。**讀取**用較寬的規則 `confd.ValidateTenantID`：id 只要是不含路徑分隔符與 `..` 的單純檔名，且不指向 `_defaults` 這類保留的控制檔。既有的不合法租戶因此仍讀得到，只是寫不進去。tenant-api 沒有刪除或改名租戶的端點，改名一律在 git 裡做，所以這條規則不會擋住改名。

群組成員依動作分：

| 動作 | 用哪條規則 | 結果 |
|---|---|---|
| 新增成員 | 寫入規則 | `Team_A` 這種 id 被拒收 |
| 讀取已存的成員 | 讀取規則 | 只丟掉讀取規則也不收的成員（例如 `../x`、`_defaults`）與重複的成員；`Team_A` 仍是成員，刪除群組時照樣要求對它有寫入權 |
| 移除一個成員 | 讀取規則 | 對該租戶有寫入權的人可以移除 `Team_A`，移除後無法再加回去 |

### 4. exporter 照常載入、印 WARN

exporter 不拒收不合法 id 的租戶；每次載入新設定時，對每個不合法 id 印一次 WARN，引用規則的 `description`。不另外輸出 metric，也沒有告警。把關集中在 CI 與寫入端；一個 id 不合法，不會讓該租戶的 threshold metric 消失。

## 後果與已知限制

- **用了大寫或底線 id 的部署，換上這條規則後 CI 與部署會轉紅。** 只要有一個 id 不合法，所有租戶的路由設定更新都會卡住，直到改名。這段期間線上的 Alertmanager 設定維持舊版，告警照舊設定送；tenant-api 拒絕寫入該租戶；exporter 照常輸出 metric。`da-tools validate-config` 會列出所有不合法的 id。
- **改名的代價**：metric 的 `tenant` label 值改變，歷史資料不連續；Alertmanager 的 silence 與自己寫的 inhibit 規則要跟著改。
- **schema 檢查放過結尾帶換行的 key。** JSON Schema 的 `pattern` 是搜尋語意，Python 的 `$` 會放過結尾的 `\n`；編輯器（ECMAScript 的 `$`）會擋下。產生器、da-guard 與 tenant-api 的寫入都拒收這類 key，所以接受這個差異；`tests/shared/test_routing_policy_parity.py` 釘住它。
- **da-tools image 必須帶著 schema 檔**，否則 Python 端無法判定、直接報錯；`_lib_validation.py` 的 `SHIPS_WITH` 宣告它要一起出貨。

## 考慮過的替代方案

| 方案 | 不採用的理由 |
|---|---|
| 沿用較寬的 `^[A-Za-z0-9_-]+$` 並加長度上限 | 放不進 K8s 物件名稱，仍要另一份 DNS-1123 規則 |
| 兩層規則：平時用較寬的規則，進 K8s 時另外要求 DNS-1123 | 同一個 id 在不同模式下合法性不同，要維護兩層 |
| 更寬的規則（例如 Mimir／Loki 允許 `!-_.*'()`、長度 150） | 同樣放不進 K8s 物件名稱；`.`、`*` 會出現在 receiver 名稱、檔名與 URL |
| 分段上線：先 WARN，下一個 minor 版本才阻擋 | 過渡期間各工具的判定仍不一致；選擇直接阻擋，讓規則從第一天起在所有讀取端上相同 |
| 直接阻擋，但只在 `--validate` 時失敗 | 不加 `--validate` 的部署路徑會靜默丟掉該租戶的告警 |
| 每種語言各寫一份，靠測試比對 | 規則文字不止一份；portal 也要另一份與另一套比對 |
| exporter 跳過不合法 id 的租戶，另加 counter 與告警 | 需要新機制；該租戶的 metric 會消失 |
| exporter 拒收整份檔案 | 同一檔案裡的其他租戶會一起被丟棄 |

## 相關

- [#2655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2655) —— 本決定的討論
- `scripts/tools/dx/gen_recipe_contract.py` —— 同樣「產生副本供 Go 與 portal 讀、搭配漂移守衛」的前例
