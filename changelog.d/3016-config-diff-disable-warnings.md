---
section: Added
topic: da-tools
issues: [3016]
created: 2026-10-16T08:30:00+00:00
---
- **`config-diff` 列出這次變更新引入、沒有作用的 `disable`（[ADR-205](docs/adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §8）**：noop 是拿掉這個 `disable` 後 exporter 送出的值完全不變（常見原因是 key 拼錯）。Markdown 報告新增「`disable` With No Effect」一節，JSON 新增 `disable_warnings`（每筆 `key`、`disable`、`tenants`）。base 那側已經是同樣狀態的不列；這一節只是提醒，不單獨影響結束碼。
