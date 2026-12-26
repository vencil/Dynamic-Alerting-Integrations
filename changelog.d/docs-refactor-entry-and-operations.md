---
section: Changed
topic: docs
issues: []
created: 2026-12-26T05:15:50+00:00
---
- **對外文件整理：值班與上線頁重寫，重複的導覽頁移除（docs）**：故障排查、高可用性、租戶上線到下架、Grafana Dashboard、JSON Schema 五頁改成依任務查找的短頁。修正照做會失敗的步驟：BYO Prometheus 補上建立規則 ConfigMap、RBAC 鎖死時的查法、通知憑證改用 Secret 參照、租戶上線不再建立沒人掛載的 ConfigMap、聯邦驗證改用 `da-tools federation-check`。移除的頁：CLI 速查表（用 `da-tools <指令> --help`）、多叢集聯邦場景（併入 Federation 整合指南）、驗證場景、`docs/README.md` 與三個只有連結的導覽頁；導覽以網站首頁與選單為準。維護者工具 `make generate-nav` 移除。
