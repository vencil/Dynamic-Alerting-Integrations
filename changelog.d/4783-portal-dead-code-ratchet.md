---
section: Added
topic: portal
issues: [4783]
created: 2026-12-13T08:41:21+00:00
---
- **portal 死碼棘輪（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：pre-commit `portal-dead-code`（CI Lint job 與 `make lint-portal` 同跑）以釘版的 knip 掃 portal 的 `src/` 與 `entries/`，入口取 build 實際打包的 entry，Vitest spec 只算消費端；分「完全沒用到」與「只被測試用到」兩類，結果須與 `tools/portal/dead-code-allowlist.json`（每條附理由）完全一致，新增死碼或清單殘留都擋，清單只減不增。順手拿掉四個零消費的 export（`remedyMessage`、`viewFiltersToApply`、`RESERVED_KEYS`、`RESERVED_PREFIXES`，檔內仍使用）。
