---
section: Security
topic: tenant-api
issues: [5001]
created: 2026-12-19T10:05:55+00:00
---
- **tenant-api 的 `go-chi/chi/v5` 由 v5.2.5 升到 v5.5.0（[#5001](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5001)）**：清掉映像掃描回報的 GHSA-rjr7-jggh-pgcp（`middleware.RealIP` 信任可偽造的 `X-Forwarded-For`）。tenant-api 沒有掛 `middleware.RealIP`、rate limiter 讀的是 TCP 對端位址，這筆在本產品不可達；升版是為了讓掃描讀數不再長期帶著這筆已知雜訊。API 與 OpenAPI 規格不變。
