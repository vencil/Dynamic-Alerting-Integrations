---
title: "ADR-302: Multi-Tenant Grouping Architecture"
tags: [adr, architecture, groups, tenant-management]
audience: [platform-engineers, developers]
version: v2.9.0
lang: zh
id: ADR-302
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-04-06
updated_at: 2026-12-25
---
# ADR-302: Multi-Tenant Grouping Architecture

> **Language / 語言：** **中文 (Current)** | [English](./302-multi-tenant-grouping-architecture.en.md)

## 狀態

**Accepted**（2026-04-06）

## 決策摘要

**租戶的分類寫在租戶設定的 `_metadata` 欄位；要一起操作的一批租戶做成有名字的自訂群組，成員是明列的租戶 ID 清單，不由 metadata 推導。** 群組與這裡新增的 metadata 欄位都不影響閾值與告警。

## 背景

列出租戶的 API 回傳一份扁平清單。租戶一多，管理者就遇到兩個問題：

- 沒有辦法依業務維度（環境、業務領域）縮小清單。
- 要對「我負責的這批租戶」一起改設定，每次都得重新列出所有租戶 ID；選好的範圍也沒有名字、存不下來。

## 決策

**`_metadata` 描述一個租戶。** 除了原有的 owner、tier、runbook_url，加上 environment、region、domain、tags、groups，全部選填。

- 租戶搜尋可依 environment、tier、domain、tags 篩選；region 目前只顯示在回應裡，不能篩選。
- environment 與 domain 也是權限條件：`_rbac.yaml` 的規則可用 `environments`、`domains` 限定涵蓋哪些租戶。它們不限制以 id 直接讀取某個租戶，要限制讀取用 `tenants`（[ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）。
- 新增的欄位不成為 `tenant_metadata_info`（threshold-exporter 對每個租戶輸出、值固定為 1 的資訊指標）的標籤。標籤的值越多，Prometheus 要存的時間序列越多，而這些欄位是給 API、UI 與 UI 讀的租戶資料檔用的，告警規則不需要。
- 租戶跑哪些 exporter 不放在這裡，由租戶頂層的 `_expected_exporters` 宣告：它會打開「該有的 exporter 不見了」的告警，不只是分類（見 [ADR-401](./401-multi-cluster-deployment.md)）。

**自訂群組是一份可重用的操作對象。** 群組有 ID、名稱、說明與成員，可以用來篩選租戶清單，也可以對全部成員套用同一筆設定修改。

- 成員一次增刪一個，不整份取代，所以兩個人同時改不同成員不會互相覆蓋。群組至少要有一個成員。
- 權限跟著成員走：讀得到至少一個成員才看得到群組，而且只看得到自己讀得到的成員；建立與刪除群組要對每個成員都有寫入權，增刪成員要看得到這個群組，並對那個租戶有寫入權，改名稱或說明只要對其中一個成員有寫入權。
- 群組紀錄放在 tenant-api 的 state store（`_groups.yaml`），不進 Git，理由與代價見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)。對成員批次修改的是租戶設定檔，仍照 [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md) 的模式寫回 Git。

### 範例

兩個租戶都是 production／finance，其中只有 `db-a` 在 `_metadata.groups` 寫了群組名：

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "70"
    _metadata:
      owner: "team-dba"
      tier: "tier-1"
      environment: "production"
      domain: "finance"
      tags: ["pci"]
      groups: ["production-dba"]
```

```yaml
# conf.d/db-b.yaml
tenants:
  db-b:
    mysql_connection_usage_percent: "70"
    _metadata:
      environment: "production"
      domain: "finance"
```

群組紀錄的成員只列 `db-b`：

```yaml
# _groups.yaml
groups:
  production-dba:
    label: "Production DBA"
    filters: {environment: "production", domain: "finance"}
    members: [db-b]
```

`GET /api/v1/groups/production-dba` 回：

```json
{"id":"production-dba","label":"Production DBA","filters":{"domain":"finance","environment":"production"},"members":["db-b"],"source_hash":"dcf3c0de765377cd"}
```

`db-a` 不在群組裡：符合 `filters` 或在 `_metadata.groups` 寫了群組名，都不會讓它成為成員。threshold-exporter 對 `db-a` 輸出的資訊指標也只有原本的三個欄位：

```text
tenant_metadata_info{owner="team-dba",runbook_url="",tenant="db-a",tier="tier-1"} 1
```

## 後果與已知限制

- **群組歸屬有兩個來源，哪一個是正本尚未決定。** 租戶可以在 `_metadata.groups` 寫自己屬於哪些群組，群組紀錄另有自己的成員清單。群組 API、批次修改與 UI 的群組篩選只看群組紀錄；`_metadata.groups` 只隨租戶資料回傳。兩者不一致時不會有提示（如上例）。
- **成員清單要人維護。** 新租戶不會自動進入群組。群組紀錄可以存 `filters`，但它不影響成員。
- **不檢查成員是否存在。** 加入成員只驗 ID 格式與權限；租戶下線後 ID 仍留在群組裡，批次修改會略過它。
- **不合法或重複的成員在讀取時略過**，只留一行日誌，API 回應看不出來；下一次寫入群組紀錄時就從紀錄中消失。成員因此全空的群組，只有不受限的平台管理者看得到、刪得掉。
- **換掉一整批成員要逐一呼叫。**
- **不能巢狀**：群組的成員只能是租戶，不能是另一個群組。
- **欄位值沒有固定選項**：設定的 schema 只要求 environment、domain 是字串，不列舉合法值；權限規則與這兩欄的篩選都是完全比對，拼法不同就對不上。

## 考慮過的替代方案

- **依標籤或 metadata 自動分組**：不必維護清單，但改一個租戶的 metadata 就會改變群組成員，下一次批次修改便會動到沒人點名的租戶。明列成員讓操作對象只在有人刻意增刪時改變。
- **只用 `tags` 自由標籤，不加結構化欄位**：彈性最大，但一串標籤看不出哪個是環境、哪個是業務領域，無法各做一個下拉選單，也無法讓權限規則指名「環境是 production」。`tags` 保留給結構化欄位涵蓋不到的分類。

## 相關

- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)：tenant-api 的權限與寫回 Git 的模式
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)：群組紀錄存放的位置
- [`components/tenant-api/REFERENCE.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md)：群組 API 的端點、權限與錯誤碼
- 實作位置：`components/tenant-api/internal/groups/`（群組紀錄）、`components/tenant-api/internal/handler/group.go`（API）、`tools/portal/src/interactive/tools/tenant-manager/`（UI）
