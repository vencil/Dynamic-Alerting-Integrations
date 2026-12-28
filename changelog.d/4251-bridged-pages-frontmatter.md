---
section: Fixed
topic: docs
issues: [4251]
created: 2026-11-28T06:58:18+00:00
---
- **建站失敗不再留下 rule-pack 頁面的暫存複本（docs；[#4251](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4251)）**：`rule-packs/README.md`、`ALERT-REFERENCE.md`、`ALERT-REFERENCE.en.md` 由 mkdocs hook 在建站時複製進 `docs/rule-packs/`。hook 現在在建站失敗時也會刪掉這份複本，每次建站前先清掉上一次留下的。
