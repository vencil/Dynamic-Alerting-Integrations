---
section: Changed
topic: da-tools
issues: [4726]
created: 2026-12-17T00:58:23+00:00
---
- **`drift-detect` 比對整棵 conf.d，含子目錄（da-tools；[#4726](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4726)）**：⚠️ **行為變更**：先前只比對頂層，子目錄的檔只在 stderr 點名，兩棵只在子目錄不同的樹回報沒有漂移、`--ci` 也過。現在依 da-guard 的列檔比對整棵樹（[ADR-200](docs/adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) 支援邊界表一併更新），以相對路徑為 key：同名檔在不同子目錄是兩個檔，跨子目錄搬移算一刪一增；`--ignore-prefix` 比對檔名，不論層級；`cp` 建議先建目標子目錄。輸出的 `filename` 因此可能帶 `/`；`--mode operator` 下子目錄的檔一律列為叢集缺少（CRD 名稱沒有路徑）。
