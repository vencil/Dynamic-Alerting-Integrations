---
section: Changed
topic: da-tools
issues: [5208]
breaking: true
created: 2026-12-26T00:40:00+00:00
---
- **⚠️ `tools/v*` Release 的簽章換格式（[#5208](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5208)）**：改用 cosign v3，只簽 `SHA256SUMS`，產出一個 `SHA256SUMS.sigstore.json`；`SHA256SUMS` 改為列出 Release 上其他每個檔（含離線映像 tar 與 SBOM），不再列未壓縮的 binary。各檔的 `.sig`、`.cert` 與離線映像的 `.sha256` 不再產出。自己寫 `cosign verify-blob` 的 CI 要改指令，cosign 須為 v3 或 v2.6.3 以上；`da-tools`、`recipe-preview` 映像的簽章也換成新格式，舊版 cosign 驗映像會回 `no signatures found`，admission 驗章工具要支援 sigstore bundle；`verify_release.sh` 新舊兩種 Release 都能驗。離線驗章的說明改為 `--trusted-root`：原本寫的 `--insecure-ignore-tlog` 指令跑不起來。
