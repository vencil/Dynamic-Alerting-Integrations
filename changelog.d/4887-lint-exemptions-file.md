---
section: Added
topic: ci
issues: [4887]
breaking: false
created: 2026-12-16T17:16:59+00:00
---
- **lint 例外改寫進 repo：新增豁免檔 `lint-exemptions.toml` 與共用讀取器（lint；[#4887](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4887)）**：每筆是 `{lint, path, match, reason}`，可選 `tracking` 指向負責拿掉它的開著的票。新 hook `lint-exemptions-check` 在每次 commit 與 CI 檢查：lint 名稱真有 lint 在讀、路徑是該 lint 會掃的 tracked 檔（問 lint 自己的 `in_exemption_scope()`）、`match` 在檔內恰好出現一次；整檔讀的 lint 另對不到發現的條目即紅；`tracking` 由每日排程確認票仍開著。⚠️ breaking：PR 描述的 `bypass-lint:` 不再放行任何 lint，解析器 `parse_bypass_tag`、`--pr-body-file` 與 cmark-gfm 相依一併移除，CI 不再把 PR 描述傳給 lint，例外改寫一筆條目（iac-vibe-rules 只豁免指向 Dockerfile 某一行的 BLOCK；codename-gate 只豁免內部代號；ad-hoc-git-scripts 用不寫 `match` 的整檔條目）。`bat-ascii-purity` 不收例外；`changelog-no-tbd` 改用檔內的 `<!-- changelog-no-tbd: ignore -->` 標記。`repo-name-check` hook 的 `files:` 補上 lint 本來就掃的 `.toml`／`.cfg`／`.ini`／`.sh`／`.bash`。portal ESLint ratchet 的豁免指令改記在生成檔 `tools/portal/eslint-directive-baseline.json`（`make eslint-suppressions` 重生，兩向不一致即紅）；`ratchet-rules.json` 改為規則清單，移出規則只印說明。
