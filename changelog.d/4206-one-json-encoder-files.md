---
section: Changed
topic: tools
issues: [4206]
created: 2026-12-04T11:30:00+00:00
---
- **操作者以旗標指定的 JSON 檔一律走唯一編碼器（tools；[#4206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4206)）**：`generate-alertmanager-routes --findings-json`／`--secret-mounts-out`、`trufflehog-to-sarif --output`、`pair-bench-ratio --out`、`federation-keygen --jwks-out` 改用 `json_file_text`，`describe-tenant --format json` 改用 `encode_json`，格式與 `--json` 相同。新閘門：`scripts/tools/` 每個檔案對 `json` 編碼器的參照（含別名與持有）不得超過帳本，帳本只准下修。⚠️ 行為改變：
  - 鍵不再排序（`--findings-json`、`--secret-mounts-out`、`pair-bench-ratio --out`）；非 ASCII 寫原字（`pair-bench-ratio --out`、`--jwks-out`）。解析後內容相同。
  - 經這些旗標寫檔時遇到 `NaN`／`Infinity` 等 JSON 無法表示的值：不寫檔、stderr 點名、結束碼 `2`（原本多數寫出非 JSON 的檔並回 `0`，例如 `pair-bench-ratio` 讀到溢位的 ns/op）。`describe-tenant` 在同樣情況下 crash（`2`），但它的值經 `da-guard` 以字串交來，量不到這條路徑。
  - 日期值寫成 ISO 8601；浮點數的鍵改為拒絕。
  - `describe-tenant -o`（含 `-o -`）的輸出以換行結尾。
