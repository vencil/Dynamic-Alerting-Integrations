---
section: Changed
topic: ci
issues: [4396]
created: 2026-12-02T00:10:00+00:00
---
- **`changelog-tag-parity` 涵蓋 `CHANGELOG-archive.md`，並對帳段落日期（lint；[#4396](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4396)）**：主檔與 archive 合起來，每個正式版 `v*` tag 恰有一個段落，段落日期是 tag 所指 commit 的 UTC 日期。沒打 tag 的段落須在工具內列為附理由的例外（目前只有 v0.13.0）；收尾中尚無 tag 的只限主檔第一段、且為最新 tag 的下一版；看似版本標題但格式不符者也擋。補上 v1.0.1 段落，7 個段落日期改為 tag 日期。`make pre-tag` 新增 `changelog-release-date`：新段落日期與 HEAD 不符時提示，不擋。
