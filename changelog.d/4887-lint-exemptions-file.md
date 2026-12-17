---
section: Added
topic: ci
issues: [4887]
created: 2026-12-16T17:16:59+00:00
---
- **lint 例外改寫進 repo：新增豁免檔 `lint-exemptions.toml` 與共用讀取器（lint；[#4887](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4887)）**：每筆是 `{lint, path, match, reason}`，可選 `tracking` 指向負責拿掉它的開著的票；lint 以 `LintExemptions(name, scope=..., whole_file=...)` 宣告自己。新 hook `lint-exemptions-check` 在每次 commit 與 CI 檢查：lint 名稱真有 lint 在讀、路徑是 tracked 檔、`match` 在檔內恰好出現一次、整檔條目只給宣告 `whole_file` 的 lint；掃全樹的 lint 另對不到發現的條目即紅；`tracking` 由每日的 blocker-tracking-open 排程確認票仍開著。⚠️ breaking：`codename-gate`、`codename-leak`、`iac-vibe-rules` 已改讀這份檔，PR 描述的 `bypass-lint:` 對它們不再放行（`--pr-body-file` 旗標一併移除），例外改寫一筆條目；iac-vibe-rules 只有指向 Dockerfile 某一行的 BLOCK（hadolint、V2、V4）能豁免，`match` 比對的是該行原文；codename-gate 只豁免內部代號，未登記的形狀詞要登記進詞彙表。其餘 lint 會在後續 PR 逐支改讀這份檔，屆時 `bypass-lint:` 整個移除。
