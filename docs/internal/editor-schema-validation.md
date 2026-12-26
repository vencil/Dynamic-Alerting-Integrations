---
title: "編輯器 Schema 驗證設定（conf.d YAML）"
tags: [schema, editor, conf.d, authoring, internal]
audience: [maintainers, ai-agent, contributors]
version: v2.9.0
lang: zh
---

# 編輯器 Schema 驗證設定（conf.d YAML）

讓編輯器在你打字時就標出 `conf.d/` YAML 的錯誤，並提供自動完成。用 Dev Container 的話不必設定；其他情況照下表。

| 你用 | 做法 |
|---|---|
| Dev Container 裡的 VS Code | 什麼都不用做 |
| 本機 VS Code | [加一段設定](#本機-vs-code) |
| Neovim | [加同一段設定](#neovim) |
| JetBrains | [圖形介面設定](#jetbrains) |
| 只想驗某一個檔 | [檔頭加一行](#單一檔案) |

**裝好後怎麼確認**：打開任一租戶檔，把 `tenants` 改成 `tenant`，應該立刻出現紅色波浪線。

## 哪些檔會被檢查

| 檔案 | 編輯器用的 schema |
|---|---|
| 租戶檔（檔名不以 `_` 或 `.` 開頭） | [`tenant-config.schema.json`](../schemas/tenant-config.schema.json) |
| `_defaults*` | [`platform-defaults.schema.json`](../schemas/platform-defaults.schema.json) |
| 其他 `_*`（`_profiles`、`_routing_profiles`、`_rbac` 等） | 不檢查，結構不同，各有自己的驗證工具 |
| `.` 開頭的隱藏檔 | 不檢查，exporter 也不讀 |

`.yaml` 與 `.yml`、大小寫、扁平與巢狀目錄都算。編輯器綁哪些檔，由 `tests/lint/test_editor_schema_glob_parity.py` 跟 CI 的 `check_confd_schema.py` 對帳。

schema 允許的保留鍵與 Go、Python 驗證器用的是同一份登錄表產生的（[ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md)），所以編輯器說合法，CI 不會因為保留鍵說不合法。

### 編輯器看不到、只有 CI 會擋的

- **`_defaults*` 內層的錯字**。schema 只嚴格檢查最外層的 key（例如把 `defaults` 拼成 `defalts`，整塊設定會被靜默忽略）；`_state_*`、`_routing*` 開頭的 key 與巢狀內容放行。
- **根目錄平台檔的 `tenants:` 區塊**。它會合併進該租戶的設定，CI 用租戶 schema 檢查，錯誤長這樣：`_defaults.yaml: … @ /tenants/<id>/…`。編輯器分不出檔案在不在根目錄，所以不檢查。
- **根目錄平台檔 `profiles:` 裡的 `_custom_alerts`**。

提交前跑 `python3 scripts/tools/lint/check_confd_schema.py`，pre-commit 也會跑。

## 本機 VS Code

1. 打開 repo 時，VS Code 會推薦安裝 `redhat.vscode-yaml`，裝起來。**要 1.24 以上**，更舊的版本不認這組路徑，會一個檔都不檢查，而且沒有任何提示。
2. 把 [`.devcontainer/devcontainer.json`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.devcontainer/devcontainer.json) 裡的 `yaml.schemas` 整塊複製到你自己的 `.vscode/settings.json` 或使用者設定。

`.vscode/settings.json` 在 `.gitignore` 裡，不能提交，所以設定的正本放在 devcontainer.json。

## Neovim

- **coc.nvim ＋ coc-yaml**：`:CocConfig` 加入同一塊 `yaml.schemas`。
- **內建 LSP ＋ nvim-lspconfig**：同一塊放進 `yamlls` 的 `settings.yaml.schemas`。

內附的 `yaml-language-server` 也要 1.24 以上。

## JetBrains

*Settings → Languages & Frameworks → Schemas and DTDs → JSON Schema Mappings* → 新增，Schema file 選 `docs/schemas/tenant-config.schema.json`，File path pattern 加 `conf.d/*.yaml` 與 `conf.d/*.yml`。

它不能用路徑樣式排除平台檔，所以 `_*.yaml` 會出現誤報的紅線。逐檔在右下角的 *JSON schema* 選 "No mapping"，或忽略。

## 單一檔案

在檔案最上面加一行，任何用 `yaml-language-server` 的編輯器都認：

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/vencil/Dynamic-Alerting-Integrations/main/docs/schemas/tenant-config.schema.json
tenants:
  my-tenant:
    mysql_connection_usage_percent: "90"
```

⚠️ **要用完整網址，不要用相對路徑。** 相對路徑是從那個檔案的位置算起，檔案一搬到別層目錄就失效，而且**沒有任何提示**。這行會寫進檔案內容，所以只當臨時手段，不要全面鋪。

## 要改路徑樣式時

正本在 devcontainer.json，每一段為什麼這樣寫，註解在同一處。改完跑 `python3 -m pytest tests/lint/test_editor_schema_glob_parity.py`。最容易踩的三件事：

- 裸 `*` 會跨過 `/`，所以檔名部分要用 `*([^/])`。寫成 `[^_]*.yaml` 會讓 `conf.d/sub/_other.yaml` 也套到租戶 schema。
- 開頭的 `[^_.]` 一定要包含 `.`，否則隱藏檔會被綁進來。
- repo 本身若放在 `.` 開頭的目錄底下（例如 `.claude/worktrees/…`），整棵樹一個檔都不會被檢查；conf.d 裡 `.` 開頭的子目錄，編輯器與 CI 的結果也不同。

schema 本身的產生與保留鍵登錄表：`scripts/tools/dx/sync_schema.py`（`--update` 產生、`--check` 比對）、`components/threshold-exporter/app/pkg/config/reserved_keys.json`。
