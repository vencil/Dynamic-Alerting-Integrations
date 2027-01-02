---
title: "設定檔 JSON Schema"
tags: [schema, validation, yaml, tooling]
audience: [platform-engineers, tenants]
lang: zh
---

# 設定檔 JSON Schema

給撰寫 `conf.d/` 的人：讓編輯器在打字時就補完與標錯。
欄位的意思寫在 schema 的 `description`，編輯器滑過就看得到，這裡不重抄。

## 哪個檔案用哪一份

| 你在寫 | schema |
|---|---|
| 租戶檔（檔名不以 `_` 開頭） | [`tenant-config.schema.json`](tenant-config.schema.json) |
| `_defaults.yaml` | [`platform-defaults.schema.json`](platform-defaults.schema.json) |
| `_routing_profiles.yaml` | [`routing-profiles.schema.json`](routing-profiles.schema.json) |
| `_domain_policy.yaml` | [`domain-policy.schema.json`](domain-policy.schema.json) |
| `_rbac.yaml` | [`rbac.schema.json`](rbac.schema.json) |
| `_tenant_orgs.yaml` | [`tenant-orgs.schema.json`](tenant-orgs.schema.json) |

這個目錄其餘的 schema 是平台維護者驗 rule pack 用的，寫設定不需要。

## 在編輯器啟用

**最快的方式**：在檔案第一行加上這行。VS Code（裝 Red Hat YAML 擴充）、Neovim 等使用 `yaml-language-server` 的編輯器都認得。

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/vencil/Dynamic-Alerting-Integrations/main/docs/schemas/tenant-config.schema.json
tenants:
  my-tenant:
    mysql_connection_usage_percent: "90"
```

網址要完整。寫相對路徑時，檔案一搬家就失效，而且沒有提示。

**整棵 conf.d 一次設定**：把 [`.devcontainer/devcontainer.json`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.devcontainer/devcontainer.json) 的 `yaml.schemas` 區塊複製到你的編輯器設定，並把其中的 `./docs/schemas/` 換成上面的網址。不要自己寫 `conf.d/*.yaml`：它會漏掉 `.yml`，還會拿租戶 schema 去檢查 `_defaults.yaml`。

確認有生效：把 `tenants` 改成 `tenant`，應該立刻出現紅線。

## 常見的錯誤

| 訊息裡有 | 原因 | 改成 |
|---|---|---|
| `does not match "^([01][0-9]…` | 時間窗沒有補零 | `01:00-09:00`（24 小時制、UTC） |
| `"2099-03-13 12:00:00" is not valid…` | 時間缺 `T` 或時區 | `2099-03-13T12:00:00Z` |
| `missing required property` | receiver 的 `type` 與欄位對不上 | 照該 `type` 補欄位 |

## schema 檢查不到的事

通過 schema 只代表形狀正確。下面三種要用工具查：

- **拼錯的指標名稱**。`mysql_conections` 的形狀是對的，但沒有人會讀它。`da-tools validate-config --config-dir conf.d/` 會報 `unread`；要看每個鍵由誰讀，用 `da-tools explain-keys --config-dir conf.d/ --tenant <租戶>`。
- **沒加引號的值**。`channel: true` 會被 YAML 讀成布林。`validate-config` 會報出來。
- **值裡有換行或其他控制字元**。例如 `owner: |` 的多行寫法。只有標 `x-multiline` 的欄位（通知模板、內嵌的憑證與私鑰）可以多行，其他的 `validate-config` 會報 `control_character`。

提交前跑 [`validate-config`](../cli-reference.md#validate-config)，它包含上面全部檢查。

## 修改 schema（平台維護者）

- 最外層的 `_` 鍵由登錄表產生，不要直接改 schema，做法見 [ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md)。
- 新欄位若需要多行，在該欄位加 `"x-multiline": true`，再跑 `python3 scripts/tools/dx/sync_schema.py --update` 產生 Go 用的清單。沒標的欄位一律不收換行。
- `platform-defaults` 與 `routing-profiles` 用 `$ref` 引用 `tenant-config` 的定義，用 `jsonschema` 驗證時要同時載入 `tenant-config`，否則會得到 `Unresolvable`。
- 要讓整個團隊的編輯器自動套用，設定方式見[編輯器 schema 驗證](../internal/editor-schema-validation.md)。
