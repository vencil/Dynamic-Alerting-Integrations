---
section: Changed
topic: rule-packs
issues: [5089]
created: 2026-12-23T12:00:00+00:00
---
- **每個 rule pack 的 exporter 文件連結改由目錄產生（rule-packs；[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：`pack-catalog.yaml` 新增 `exporter_docs`，`rule-packs/README.md` 的 exporter 表由它產生，補上原本漏列的 PostgreSQL、JVM、Nginx、Blackbox、cAdvisor。Federation 指南 §3.3 改連到這張表，不再手抄。pre-commit hook `leftouterjoin-enrichment` 改名為 `metadata-annotations`（`check_metadata_annotations.py`），與它檢查的事一致。`benchmark.sh --scaling-curve` 三個點的規則包數改由 Prometheus 讀出，原本固定標成 3／6／9。
