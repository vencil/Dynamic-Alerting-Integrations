---
section: Security
topic: security-supply-chain
issues: [1243]
created: 2026-12-17T23:55:56+00:00
---
- **mariadb-instance 換到 `mariadb:11.8.10` 重新推送後的 digest，gosu 的 12 月 Go 修補 CVE 附證據豁免（chart 0.1.7；[#1243](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1243)）**：新 digest 清掉 libc-bin CVE-2026-136270。映像內建的 gosu 仍是 Go 1.24.6 建置，CVE-2026-97044／-97047／-97048／-97049／-97053 經 govulncheck 與符號檢查確認 gosu 沒有連結受影響的套件（net/http、mime/multipart 等），加入豁免登記表。新增守衛：以 vulnerable_code_not_present 豁免的每筆，都必須在同目錄的 OpenVEX 證據裡判為 not_affected，第三方登記表必須寫明量測時的完整映像 digest，且要等於 nightly 掃描釘的那一個。
