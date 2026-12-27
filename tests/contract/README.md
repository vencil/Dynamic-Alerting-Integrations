---
title: "tests/contract — tenant-api 契約測試"
audience: [contributors, ai-agent]
lang: zh
---

# tests/contract — tenant-api 契約測試

> 依 OpenAPI 規格自動產生大量請求打 tenant-api，確認回應和規格寫的一致。工具是 [schemathesis](https://schemathesis.io/)。

```bash
make contract-test
CONTRACT_MAX_EXAMPLES=50 make contract-test    # 每個端點多試幾次
```

需要 Go、Python 與 docker，dev container 裡都有。沒有 docker 時，用 `OAUTH2_PROXY_BIN` 指向同版本的 oauth2-proxy。

改了 handler 的標註要先執行 `make api-docs`，測試讀的是 `components/tenant-api/docs/swagger.json`。

## 檢查什麼

- 回應內容符合宣告的 schema
- 沒有回傳未宣告的 status code
- content type 正確
- 違反 domain policy 的寫入會回 `422 GENERATOR_FINDINGS`，合法的寫入會成功。這組請求是固定的，在隨機測試之前先跑

讀取與寫入都測，寫入落在用完即丟的 git repo。環境怎麼搭起來、身分與限流怎麼處理，見 [`run_contract_tests.py`](run_contract_tests.py) 開頭的說明。

## 不涵蓋

- **聯邦 token、`GET /prs`、`POST /tenants/batch`**：在這個環境啟動不了，或無法隨機產生有效的請求。原因與什麼時候該補回來，寫在同一個檔案開頭。
- **401、403、429**：測試身分有全部權限，也關掉了限流。這些由 Go 測試涵蓋。

## 失敗時

| 看到 | 怎麼處理 |
|---|---|
| `Response violates schema` | 程式與規格不一致。對照報告裡的端點，修 handler 或修標註，再 `make api-docs` |
| 未宣告的 status code | 補上 `@Failure` 標註，再 `make api-docs`。錯誤回應一律用 `WriteJSONError` 系列產生 |
| 大量 `401` | tenant-api 的開發用身分沒有生效，看 `internal/rbac/identity.go`、`devbypass.go` |
| 回應是 HTML 登入頁 | oauth2-proxy 沒有放行，看工作目錄的 `oauth2-proxy.log` |
| server 沒起來 | 看輸出裡印的 server log |

schemathesis 回報的 warning 不會讓測試失敗。

## 升版

`schemathesis` 與 `hypothesis` 都釘住版本，兩個都會影響結果是否穩定。升版改 [`requirements.txt`](requirements.txt) 指向的 `requirements/ci-constraints.txt`，並確認旗標仍然有效。
