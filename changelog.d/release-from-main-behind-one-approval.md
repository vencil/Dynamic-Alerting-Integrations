---
section: Security
topic: release
issues: [1278, 3228, 3848, 3870, 3898, 4477]
breaking: true
created: 2026-12-27T15:00:00+00:00
---
- **⚠️ 發布改為從 main 手動啟動、owner 核准一次，內容以 digest 固定並全部簽章（[ADR-505](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/adr/505-releases-are-published-from-main-behind-one-approval.md)）**：`release.yaml` 對每個映像的每個平台掃過漏洞、把 chart 實際裝進 kind 之後才等核准，核准前 registry 上只有候選 tag；每週自動演練一次。chart 照預設值安裝時改用掃描過的 digest 拉映像。5 個映像與 3 個 chart 都有 cosign 簽章，另附列出全部 digest 的 `release.json` 與每個映像的 SBOM。已發布的版號不會有第二份內容。發布說明由變更片段組成，全文在附檔 `CHANGES.md`；變更太多的那一版，開頭是人工審過的摘要。⚠️ 遷移：Release 的 tag 由 `tools/v…` 等各線 tag 改成單一的 `v<版號>`，下載網址跟著變；自己驗章的 CI 要把簽章身分改成 `…/release.yaml@refs/heads/main`，並比對 `release.json` 的 `version`（`verify_release.sh` 已處理，v2.9.0 仍能驗）。
