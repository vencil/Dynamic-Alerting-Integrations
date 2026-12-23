---
section: Changed
topic: docs
issues: [5054]
created: 2026-12-23T10:30:00+08:00
---
- **所有 ADR 改用依主題分段的編號，檔名隨標題（docs；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：`docs/adr/` 不再有 100 以下的編號，全 repo 的引用一併改寫；舊編號不留轉址，書籤與外部連結要改指新檔，找不到就從 [ADR 索引](docs/adr/README.md) 依標題找。已發布的 `CHANGELOG.md` 條目保留當時的編號。測試名、fixture 名與 Grafana dashboard 的 tag（`adr-028` 改 `adr-406`）也跟著改。⚠️ tenant-api access report 的 `completeness.not_covered[].surface` 現在是 `dev_bypass_auth (ADR-303)`，括號內的編號變了，比對整個字串的程式要跟著改；從 `main` 部署的環境要重新部署規則包，平台告警的 `runbook_url` 才會指到新檔。`check_adr_section_refs.py` 另擋下指到不存在 ADR 的 `ADR-NNN`，取代原本只擋兩份 ADR 舊草稿代號的規則；必要檢查 `Federation E2E (ADR-020 IV-2j)` 的名稱同時存在 GitHub 設定裡，維持不變。
