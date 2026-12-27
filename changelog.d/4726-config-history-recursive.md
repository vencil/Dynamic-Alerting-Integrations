---
section: Changed
topic: da-tools
issues: [4726]
breaking: true
created: 2026-12-17T01:05:34+00:00
---
- **`config-history` 快照整棵 conf.d，含子目錄（da-tools；[#4726](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4726)）**：⚠️ **Breaking**：先前只記頂層，子目錄裡的變更被當成「配置未變更，跳過快照」。現在每個檔以相對於 `--config-dir` 的路徑記在索引裡（`eu/t.yaml`），副本放在 `snap-<id>/` 下同一個相對路徑（[ADR-200](docs/adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) 支援邊界表一併更新）；頂層的檔位置不變，先前的快照照樣讀，`diff` 可跨新舊快照。有子目錄的樹升級後第一份快照會把那些檔列為新增；升級後請只用新版建快照：v2.9.0 以前的 `snapshot` 只記頂層，新舊混用時它建的快照會把子目錄的檔列為移除。
