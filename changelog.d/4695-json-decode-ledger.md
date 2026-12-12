---
section: Added
topic: tools
issues: [4695]
created: 2026-12-11T17:33:40+00:00
---
- **JSON 解碼端逐檔計數，鏡像編碼端的 `JSON_CALLS`（tools；[#4695](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4695)）**：`scripts/tools` 下除 `_lib_input.py` 外，每支檔案取用 `json.load`／`json.loads`／`json.JSONDecoder` 的次數（任何匯入別名、持有、傳遞都算）記在 `tests/shared/test_json_decode_ledger.py` 的 `JSON_DECODE_CALLS`：新增的裸解碼在 PR 裡轉紅，要嘛改走 `_lib_input.decode_bytes`，要嘛由該 PR 寫進計數表；計數高於實際也轉紅，移走一處就得下修。計數不分讀的是子程序輸出還是呼叫端檔案；已知讀呼叫端輸入的點列在 `DECODE_DEBT`，附它要改走的 `_lib_input` 入口，移走後該列須刪除；目前為空（generator service 的請求本文只經同 uid 的 Unix socket 由 tenant-api 送來，不算呼叫端輸入，理由註在計數旁）。編碼與解碼兩邊共用同一支 AST 計數（`tests/shared/_json_refs.py`），不各自一份。範圍只含 `scripts/tools`（owner 2026-12-11 裁決）。
