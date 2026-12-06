---
section: Fixed
topic: tenant-api
issues: [3354]
created: 2026-12-03T18:30:00+00:00
---
- **`measure_judgement_budget.py` 量的是產生器容器真正跑的那段判定，不再是一份會漂的複本（[#3354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3354)）**：工具原本自己重寫了判定的後半段，已經跟容器漂開兩處：鍵的判決仍用 `served-values --tenant`（容器早已改用 `key-verdict`，且平台檔不在寫入時判），產生器呼叫也沒帶 `credential_scope`。結果是 5000 租戶的量測一律「未量到」，或量到容器根本不會跑的工作。現在容器把「產生器＋鍵的判決」收成 `_gsvc_child.run_judgement`（與 `written_base`），容器與量測工具呼叫同一個函式。另外 `generate_tenant_fixture.py` 產的 synthetic-v2 樹改用 Secret 參照，不再寫出明文憑證（產生器 `--validate` 會擋），並加守衛：產生的樹必須通過產生器的 `--validate --strict`。
